"""v1.5 Settle-Window auto-updater (read-only foreground polling, Spec §4.4).

Polls a lightweight dHash every 250-300 ms ONLY while the TFT client window is
foreground (game not foreground -> sleeps with zero grabs/OCR). When the screen
changes, waits until 2 consecutive frames spaced ~250 ms apart stabilize
(Hamming diff <= 2 bits) before triggering OCR, naturally skipping 0.5-0.8 s
shop slide animations. Enforces a 0.5 s minimum OCR cooldown; F9 force-refresh
bypasses cooldown and settle delay immediately.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from PIL import Image

from .capture import has_tft_game_window, setup_capture_platform, win32_foreground_info
from .vision import DEFAULT_REGIONS_1920x1080

# Calibrated on 51 real 1920x1080 standalone TFT VN screenshots (12-13/12/2026):
# Normal shop: Refresh button ("Đổi lại 2v") at (335, 998, 530, 1068) has
# ~165 warm gold pixels over a >=0.80 dark surface.
# Free-reroll shop ("Đổi lại 0 · N", e.g. augments/orbs): the button border &
# coin turn bright silver/white (gold_px drops to ~49, dark_bg ~0.85), while
# the center Gold Pill (960, 878, 1095, 916) retains its dark capsule + warm
# gold coin (gold_px 163-430, dark_bg 0.80-0.89 vs augment/carousel/arena).
# Combined rule: 51/51 (33/33 shop True incl. free rolls, 18/18 non-shop False).
REFRESH_BUTTON_RECT = (335, 998, 530, 1068)
GOLD_PILL_RECT = (960, 878, 1095, 916)
AUGMENT_TEXT_BAND = (390, 528, 1535, 564)
AUGMENT_STAGES = frozenset({"2-1", "3-2", "4-2"})
# Section 7.2 (from reference-repos/iWorkers_TFT_auto_pick/src-tauri/src/pick_engine.rs:32):
# Single-slot aHash Hamming threshold — compare MAX distance across the 5 shop
# slots (not sum), so buying a single champion out of 5 is never missed.
# Verified on real match frames: static shop = 0, round roll = 23, 1-slot buy = 26.
SHOP_SLOT_AHASH_THRESHOLD = 6


def should_watch_augment_band(stage: str | None, augment_done: bool = False) -> bool:
    """True ONLY during augment stages (2-1/3-2/4-2) before augment selection
    completes. Outside those stages, y=528..564 is the 3D combat board where
    spell VFX would otherwise flip the dHash every tick (Wave 1.3)."""
    return (stage in AUGMENT_STAGES) and not augment_done


def shop_slot_card_boxes(
    regions: dict[str, list[int]] | None = None,
) -> list[tuple[int, int, int, int]]:
    """Return the 5 individual shop-card (x0, y0, x1, y1) boxes covering art +
    name strip for per-slot aHash change detection (Section 7.2)."""
    reg = regions or DEFAULT_REGIONS_1920x1080
    out: list[tuple[int, int, int, int]] = []
    for idx in range(1, 6):
        s = reg.get(f"shop_{idx}", DEFAULT_REGIONS_1920x1080[f"shop_{idx}"])
        x0 = int(s[0])
        y0 = max(0, int(s[1]) - 116)
        # Card width ~190px (shop_1..4 spacing is 201px); clip slot 5 to shop_5 right edge.
        w_card = 190 if idx < 5 else max(int(s[2]), 145)
        x1 = x0 + w_card
        y1 = int(s[1]) + int(s[3])
        out.append((x0, y0, x1, y1))
    return out


def watch_roi_boxes(
    regions: dict[str, list[int]] | None = None,
    include_augment_band: bool = False,
) -> dict[str, tuple[int, int, int, int]]:
    """Return small (x0, y0, x1, y1) ROIs polled by Settle-Window each tick."""
    reg = regions or DEFAULT_REGIONS_1920x1080
    s1 = reg.get("shop_1", DEFAULT_REGIONS_1920x1080["shop_1"])
    s5 = reg.get("shop_5", DEFAULT_REGIONS_1920x1080["shop_5"])
    st = reg.get("stage", DEFAULT_REGIONS_1920x1080["stage"])
    boxes = {
        "shop": (s1[0], max(0, s1[1] - 116), s5[0] + s5[2], s5[1] + s5[3]),
        "stage": (st[0], st[1], st[0] + st[2], st[1] + st[3]),
    }
    if include_augment_band:
        boxes["augment"] = AUGMENT_TEXT_BAND
    return boxes


class MssRoiGrabber:
    """Lightweight mss grabber for small (x0, y0, x1, y1) ROIs only — avoids
    grabbing 1920x1080 full frames on every 200 ms poll tick (Wave 1.3)."""

    def __init__(self) -> None:
        self._sct: Any = None
        self._offset: tuple[int, int] = (0, 0)

    def _ensure_open(self) -> Any:
        if self._sct is None:
            import mss  # type: ignore

            self._sct = getattr(mss, "MSS", mss.mss)()
            mons = list(self._sct.monitors)
            primary = None
            for m in mons[1:]:
                if m["left"] <= 0 < m["left"] + m["width"] and m["top"] <= 0 < m["top"] + m["height"]:
                    primary = m
                    break
            if primary is None and len(mons) > 1:
                primary = mons[1]
            if primary is not None:
                self._offset = (int(primary["left"]), int(primary["top"]))
        return self._sct

    def __call__(self, box: tuple[int, int, int, int]) -> Image.Image | None:
        try:
            sct = self._ensure_open()
            ox, oy = self._offset
            x0, y0, x1, y1 = box
            raw = sct.grab({"left": ox + x0, "top": oy + y0, "width": max(1, x1 - x0), "height": max(1, y1 - y0)})
            return Image.frombytes("RGB", raw.size, raw.rgb)
        except Exception:
            return None

    def close(self) -> None:
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:
                pass
            self._sct = None


def detect_shop_ui(frame: Image.Image) -> bool:
    """Fast (~0.2 ms) read-only check for whether TFT's shop bar is visible.

    Returns True when the bottom-left Refresh button (`Đổi lại 2v`) shows its
    characteristic dark button surface + warm-gold coin pixels, OR when free
    rerolls turn the Refresh button silver/white (`Đổi lại 0`) while the dark
    Refresh frame + center Gold Pill coin are both present (51/51 real frames).
    """
    import numpy as np

    if frame is None or frame.width < GOLD_PILL_RECT[2] or frame.height < REFRESH_BUTTON_RECT[3]:
        return False

    def _gold_and_dark(rect: tuple[int, int, int, int]) -> tuple[int, float]:
        arr = np.asarray(frame.crop(rect).convert("RGB"))
        r = arr[:, :, 0].astype(np.int16)
        g = arr[:, :, 1].astype(np.int16)
        b = arr[:, :, 2].astype(np.int16)
        gpx = int(((r >= 140) & (g >= 100) & (b <= 110) & ((r - b) >= 50)).sum())
        dbg = float((arr.mean(axis=2) < 85).mean())
        return gpx, dbg

    ref_gold, ref_dark = _gold_and_dark(REFRESH_BUTTON_RECT)
    if (80 <= ref_gold <= 450) and (ref_dark >= 0.80):
        return True
    # Free-reroll fallback ("Đổi lại 0" glowing silver border): verify BOTH the
    # dark Refresh button box AND the dark Gold Pill capsule with warm coin.
    if (30 <= ref_gold <= 450) and (ref_dark >= 0.80):
        pill_gold, pill_dark = _gold_and_dark(GOLD_PILL_RECT)
        return (130 <= pill_gold <= 550) and (0.75 <= pill_dark <= 0.92)
    return False


def detect_augment_ui(frame: Image.Image) -> bool:
    """Fast (~0.3 ms) read-only check for TFT's 3-card augment pick screen.

    Calibrated on 16 real 1920x1080 frames (12/12/2026): all 3 augment title
    rects show dark card interiors (median <= 55) with bright white titles
    (98th percentile >= 180) — 1/1 True on Stage 4-2, 15/15 False elsewhere.
    """
    import numpy as np

    if frame is None or frame.width < 1535 or frame.height < 564:
        return False
    boxes = ((390, 528, 675, 564), (820, 528, 1105, 564), (1250, 528, 1535, 564))
    for bx in boxes:
        g = np.asarray(frame.crop(bx).convert("L"))
        if float(np.percentile(g, 98)) < 180.0 or float(np.median(g)) > 55.0:
            return False
    return True


def detect_shop_or_augment_ui(frame: Image.Image) -> bool:
    """True when either TFT's shop bar or 3-card augment screen is visible;
    False on carousel, loading screens, and lobby (16/16 on real frames)."""
    return detect_shop_ui(frame) or detect_augment_ui(frame)


def ahash_64(img: Image.Image) -> int:
    """Fast 64-bit average hash (8x8 NEAREST grayscale, mean-thresholded).

    Ported from `reference-repos/iWorkers_TFT_auto_pick/src-tauri/src/pick_engine.rs:527-543`
    for per-slot shop change detection (Section 7.2).
    """
    import numpy as np

    if img is None or img.width <= 0 or img.height <= 0:
        return 0
    small = np.asarray(img.convert("L").resize((8, 8), Image.Resampling.NEAREST), dtype=np.uint32)
    mean = int(small.sum()) // 64
    bits = 0
    for i, v in enumerate(small.ravel()):
        if int(v) > mean:
            bits |= (1 << i)
    return bits


def _dhash_64(img: Image.Image) -> int:
    """Fast 64-bit horizontal gradient hash (~0.3 ms)."""
    import numpy as np

    small = np.asarray(img.convert("L").resize((9, 8), Image.Resampling.BILINEAR), dtype=np.int16)
    diff = small[:, 1:] > small[:, :-1]
    bits = 0
    for v in diff.ravel():
        bits = (bits << 1) | (1 if v else 0)
    return bits


def hamming_distance(a: int, b: int) -> int:
    """Bit-level Hamming distance between two integer hashes."""
    return bin(a ^ b).count("1")


@dataclass(frozen=True)
class WatchSignature:
    """Section 7.2 composite watch signature: 5 per-slot shop aHashes + stage
    dHash + optional augment-band dHash (only during 2-1/3-2/4-2 before pick)."""

    shop_slots: tuple[int, int, int, int, int]
    stage_hash: int
    augment_hash: int = 0


def watch_signature_distance(a: WatchSignature, b: WatchSignature) -> int:
    """Per-slot maximum Hamming distance across all 5 shop slots, stage, and
    augment band (ported from `iWorkers_TFT_auto_pick` — using MAX across slots
    rather than sum ensures a single purchased card is never missed)."""
    max_shop = max(hamming_distance(x, y) for x, y in zip(a.shop_slots, b.shop_slots))
    d_stage = hamming_distance(a.stage_hash, b.stage_hash)
    d_aug = hamming_distance(a.augment_hash, b.augment_hash)
    return max(max_shop, d_stage, d_aug)


def _per_slot_shop_ahashes(
    shop_strip_im: Image.Image,
    shop_strip_box: tuple[int, int, int, int],
    regions: dict[str, list[int]] | None = None,
) -> tuple[int, int, int, int, int]:
    """Slice 5 individual shop slots in RAM from ONE grabbed shop-strip ROI
    and compute an independent 64-bit aHash per slot (zero extra mss grabs)."""
    ox, oy = shop_strip_box[0], shop_strip_box[1]
    sw, sh = shop_strip_im.size
    slot_hashes: list[int] = []
    for bx0, by0, bx1, by1 in shop_slot_card_boxes(regions):
        lx0 = max(0, min(sw - 1, bx0 - ox))
        ly0 = max(0, min(sh - 1, by0 - oy))
        lx1 = max(lx0 + 1, min(sw, bx1 - ox))
        ly1 = max(ly0 + 1, min(sh, by1 - oy))
        slot_hashes.append(ahash_64(shop_strip_im.crop((lx0, ly0, lx1, ly1))))
    return (slot_hashes[0], slot_hashes[1], slot_hashes[2], slot_hashes[3], slot_hashes[4])


def compute_watch_signature(
    frame: Image.Image,
    regions: dict[str, list[int]] | None = None,
    include_augment_band: bool = False,
) -> WatchSignature:
    """Compute Section 7.2 per-slot shop aHash + stage (+ optional augment band)
    from an in-memory full frame."""
    boxes = watch_roi_boxes(regions, include_augment_band=include_augment_band)
    w, h = frame.size

    def _safe_crop(box: tuple[int, int, int, int]) -> Image.Image:
        x0 = max(0, min(w - 1, box[0]))
        y0 = max(0, min(h - 1, box[1]))
        x1 = max(x0 + 1, min(w, box[2]))
        y1 = max(y0 + 1, min(h, box[3]))
        return frame.crop((x0, y0, x1, y1))

    shop_im = _safe_crop(boxes["shop"])
    slot_hashes = _per_slot_shop_ahashes(shop_im, boxes["shop"], regions)
    h_stage = _dhash_64(_safe_crop(boxes["stage"]))
    h_aug = _dhash_64(_safe_crop(boxes["augment"])) if "augment" in boxes else 0
    return WatchSignature(shop_slots=slot_hashes, stage_hash=h_stage, augment_hash=h_aug)


def compute_watch_signature_from_rois(
    roi_grabber: Callable[[tuple[int, int, int, int]], Image.Image | None],
    regions: dict[str, list[int]] | None = None,
    include_augment_band: bool = False,
) -> WatchSignature | None:
    """Compute Section 7.2 per-slot shop aHash by grabbing ONLY 2 small ROIs
    (`shop` strip + `stage`; + `augment` only in 2-1/3-2/4-2), slicing all 5
    shop slots in memory so Windows DWM BitBlt count stays minimal."""
    boxes = watch_roi_boxes(regions, include_augment_band=include_augment_band)
    shop_im = roi_grabber(boxes["shop"])
    stage_im = roi_grabber(boxes["stage"])
    if shop_im is None or stage_im is None:
        return None
    slot_hashes = _per_slot_shop_ahashes(shop_im, boxes["shop"], regions)
    h_stage = _dhash_64(stage_im)
    h_aug = 0
    if "augment" in boxes:
        aug_im = roi_grabber(boxes["augment"])
        if aug_im is not None:
            h_aug = _dhash_64(aug_im)
    return WatchSignature(shop_slots=slot_hashes, stage_hash=h_stage, augment_hash=h_aug)


def compute_watch_dhash(
    frame: Image.Image,
    regions: dict[str, list[int]] | None = None,
    include_augment_band: bool = False,
) -> int:
    """Compute a combined dHash over shop strip + stage (+ augment band ONLY
    during 2-1/3-2/4-2 before augment pick finishes, Wave 1.3)."""
    boxes = watch_roi_boxes(regions, include_augment_band=include_augment_band)
    w, h = frame.size

    def _safe_crop(box: tuple[int, int, int, int]) -> Image.Image:
        x0 = max(0, min(w - 1, box[0]))
        y0 = max(0, min(h - 1, box[1]))
        x1 = max(x0 + 1, min(w, box[2]))
        y1 = max(y0 + 1, min(h, box[3]))
        return frame.crop((x0, y0, x1, y1))

    h_shop = _dhash_64(_safe_crop(boxes["shop"]))
    h_stage = _dhash_64(_safe_crop(boxes["stage"]))
    h_aug = _dhash_64(_safe_crop(boxes["augment"])) if "augment" in boxes else 0
    return (h_shop << 128) | (h_stage << 64) | h_aug


def compute_watch_dhash_from_rois(
    roi_grabber: Callable[[tuple[int, int, int, int]], Image.Image | None],
    regions: dict[str, list[int]] | None = None,
    include_augment_band: bool = False,
) -> int | None:
    """Compute watch dHash by grabbing ONLY small ROIs (~0.4 MB total instead
    of a 6 MB full 1920x1080 frame on every 200 ms poll tick, Wave 1.3)."""
    boxes = watch_roi_boxes(regions, include_augment_band=include_augment_band)
    shop_im = roi_grabber(boxes["shop"])
    stage_im = roi_grabber(boxes["stage"])
    if shop_im is None or stage_im is None:
        return None
    h_shop = _dhash_64(shop_im)
    h_stage = _dhash_64(stage_im)
    h_aug = 0
    if "augment" in boxes:
        aug_im = roi_grabber(boxes["augment"])
        if aug_im is not None:
            h_aug = _dhash_64(aug_im)
    return (h_shop << 128) | (h_stage << 64) | h_aug


def default_is_tft_foreground() -> bool:
    """True only when the standalone TFT VN or League client is foreground."""
    try:
        info = win32_foreground_info()
        return bool(info.get("is_game"))
    except Exception:
        return False


class SettleWindowWatcher:
    """Read-only foreground-gated Settle-Window auto-updater (Spec §4.4)."""

    def __init__(
        self,
        frame_provider: Callable[[], Image.Image | None],
        on_settled_frame: Callable[[Image.Image, bool], None],
        foreground_provider: Callable[[], bool] | None = None,
        shop_gate: Callable[[Image.Image], bool] | None = None,
        regions: dict[str, list[int]] | None = None,
        poll_interval_s: float = 0.20,
        fast_poll_interval_s: float = 0.065,
        settle_frames: int = 2,
        settle_max_bits: int = 2,
        shop_slot_threshold: int = SHOP_SLOT_AHASH_THRESHOLD,
        cooldown_s: float = 0.20,
        clock: Callable[[], float] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        ocr_lock: threading.Lock | None = None,
        roi_grabber: Callable[[tuple[int, int, int, int]], Image.Image | None] | None = None,
        on_shop_changing: Callable[[], None] | None = None,
    ):
        self.frame_provider = frame_provider
        self.on_settled_frame = on_settled_frame
        self.foreground_provider = foreground_provider or default_is_tft_foreground
        self.shop_gate = shop_gate
        self.regions = regions or DEFAULT_REGIONS_1920x1080
        self.poll_interval_s = max(0.05, float(poll_interval_s))
        self.fast_poll_interval_s = max(0.04, min(self.poll_interval_s, float(fast_poll_interval_s)))
        self.settle_frames = max(1, int(settle_frames))
        self.settle_max_bits = max(0, int(settle_max_bits))
        self.shop_slot_threshold = max(1, int(shop_slot_threshold))
        self.cooldown_s = max(0.0, float(cooldown_s))
        self.clock = clock or time.monotonic
        self.sleep_fn = sleep_fn or time.sleep
        self.ocr_lock = ocr_lock or threading.Lock()
        self.roi_grabber = roi_grabber
        self.on_shop_changing = on_shop_changing

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._prev_poll_hash: WatchSignature | None = None
        self._stable_count: int = 0
        self._last_triggered_hash: WatchSignature | None = None
        self._last_ocr_ts: float = -1e9
        self._burst_until_ts: float = -1e9
        self._notified_changing: bool = False
        self._current_stage: str | None = None
        self._augment_done_stages: set[str] = set()
        self.trigger_count: int = 0
        self.skip_counts: dict[str, int] = {}
        self.last_result: Any = None

    def set_stage_context(self, stage: str | None, augment_done: bool = False) -> None:
        """Update stage context so AUGMENT_TEXT_BAND is only hashed on
        2-1/3-2/4-2 before augment pick finishes (Wave 1.3)."""
        with self._lock:
            self._current_stage = stage
            if augment_done and stage in AUGMENT_STAGES:
                self._augment_done_stages.add(stage)

    def _include_aug_band(self) -> bool:
        st = self._current_stage
        return should_watch_augment_band(st, augment_done=(st in self._augment_done_stages))

    def _note_skip(self, reason: str) -> str:
        self.skip_counts[reason] = self.skip_counts.get(reason, 0) + 1
        return reason

    def step(self) -> str:
        """Run one poll cycle. Purely synchronous and headless-testable."""
        try:
            in_fg = bool(self.foreground_provider())
        except Exception:
            in_fg = False
        if not in_fg:
            # Game not foreground -> sleep with zero grabs/OCR; reset pending animation.
            self._prev_poll_hash = None
            self._stable_count = 0
            return self._note_skip("not_foreground")

        inc_aug = self._include_aug_band()
        frame: Image.Image | None = None
        if self.roi_grabber is not None:
            sig = compute_watch_signature_from_rois(
                self.roi_grabber, self.regions, include_augment_band=inc_aug
            )
            if sig is None:
                return self._note_skip("no_frame")
        else:
            frame = self.frame_provider()
            if frame is None:
                return self._note_skip("no_frame")
            sig = compute_watch_signature(frame, self.regions, include_augment_band=inc_aug)
        now = self.clock()

        notify_changing = False
        with self._lock:
            if (
                self._last_triggered_hash is not None
                and watch_signature_distance(sig, self._last_triggered_hash) < self.shop_slot_threshold
            ):
                self._prev_poll_hash = sig
                self._stable_count = self.settle_frames
                self._notified_changing = False
                return self._note_skip("settled_unchanged")

            # Shop/stage differs from last settled state -> enter fast-settle burst mode!
            self._burst_until_ts = max(self._burst_until_ts, now + 2.0)
            if self._last_triggered_hash is not None and not self._notified_changing:
                self._notified_changing = True
                notify_changing = True

            if self._prev_poll_hash is None:
                self._prev_poll_hash = sig
                self._stable_count = 1
                if self._stable_count < self.settle_frames:
                    if notify_changing and self.on_shop_changing is not None:
                        try:
                            self.on_shop_changing()
                        except Exception:
                            pass
                    return self._note_skip("settling")
            elif watch_signature_distance(sig, self._prev_poll_hash) > self.settle_max_bits:
                # Still animating (e.g. shop card slide): restart settle window.
                self._prev_poll_hash = sig
                self._stable_count = 1
                if notify_changing and self.on_shop_changing is not None:
                    try:
                        self.on_shop_changing()
                    except Exception:
                        pass
                return self._note_skip("animating")
            else:
                self._prev_poll_hash = sig
                self._stable_count += 1
                if self._stable_count < self.settle_frames:
                    if notify_changing and self.on_shop_changing is not None:
                        try:
                            self.on_shop_changing()
                        except Exception:
                            pass
                    return self._note_skip("settling")

            # Two consecutive stable frames reached — enforce OCR cooldown.
            if (now - self._last_ocr_ts) < self.cooldown_s:
                if notify_changing and self.on_shop_changing is not None:
                    try:
                        self.on_shop_changing()
                    except Exception:
                        pass
                return self._note_skip("cooldown")

        if notify_changing and self.on_shop_changing is not None:
            try:
                self.on_shop_changing()
            except Exception:
                pass

        # Only grab full frame AFTER settle + cooldown pass (Wave 1.3).
        if frame is None:
            frame = self.frame_provider()
            if frame is None:
                return self._note_skip("no_frame")

        with self._lock:
            if self.shop_gate is not None:
                try:
                    gate_ok = bool(self.shop_gate(frame))
                except Exception:
                    gate_ok = True
                if not gate_ok:
                    self._last_triggered_hash = sig
                    return self._note_skip("skipped_gate")

            self._last_triggered_hash = sig
            self._last_ocr_ts = now
            self._notified_changing = False
            self.trigger_count += 1

        with self.ocr_lock:
            self.last_result = self.on_settled_frame(frame, False)
        # If on_settled_frame updated stage context (e.g. entered/left 2-1/3-2/4-2),
        # re-sync baseline hash under the new augment-band inclusion mode so the
        # next tick does not double-trigger on the exact same frame.
        new_inc_aug = self._include_aug_band()
        if new_inc_aug != inc_aug:
            sig_new = compute_watch_signature(frame, self.regions, include_augment_band=new_inc_aug)
            with self._lock:
                self._prev_poll_hash = sig_new
                self._last_triggered_hash = sig_new
        return "triggered"

    def sync_frame_state(self, frame: Image.Image) -> None:
        """Record an externally processed frame (e.g. F9/F8) into the watcher's
        baseline so the next auto-poll does not double-trigger on the same frame."""
        sig = compute_watch_signature(frame, self.regions, include_augment_band=self._include_aug_band())
        now = self.clock()
        with self._lock:
            self._prev_poll_hash = sig
            self._stable_count = self.settle_frames
            self._last_triggered_hash = sig
            self._last_ocr_ts = now

    def force_refresh(self) -> bool:
        """Immediate refresh (F9): acquires shared ocr_lock, bypasses cooldown,
        settle delay, and gate, and syncs watcher hash/ts to prevent re-trigger."""
        with self.ocr_lock:
            frame = self.frame_provider()
            if frame is None:
                return False
            inc_aug = self._include_aug_band()
            sig = compute_watch_signature(frame, self.regions, include_augment_band=inc_aug)
            now = self.clock()
            with self._lock:
                self._prev_poll_hash = sig
                self._stable_count = self.settle_frames
                self._last_triggered_hash = sig
                self._last_ocr_ts = now
                self.trigger_count += 1
            self.last_result = self.on_settled_frame(frame, True)
            new_inc_aug = self._include_aug_band()
            if new_inc_aug != inc_aug:
                sig_new = compute_watch_signature(frame, self.regions, include_augment_band=new_inc_aug)
                with self._lock:
                    self._prev_poll_hash = sig_new
                    self._last_triggered_hash = sig_new
        return True

    def start(self) -> None:
        """Start the background Settle-Window polling daemon (BELOW_NORMAL)."""
        if self._thread is not None and self._thread.is_alive():
            return
        setup_capture_platform()
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.is_set():
                status = "settled_unchanged"
                try:
                    status = self.step()
                except Exception:
                    pass
                now_t = self.clock()
                in_burst = (
                    status in ("animating", "settling", "cooldown", "triggered")
                    or now_t < self._burst_until_ts
                )
                self.sleep_fn(self.fast_poll_interval_s if in_burst else self.poll_interval_s)

        self._thread = threading.Thread(target=_loop, daemon=True, name="v15-settle-watcher")
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)


class GameExitMonitor:
    """Auto-exit monitor that detects when the TFT client closes and invokes
    `on_game_closed()` cleanly (pure Win32 EnumWindows window inspection,
    never opens a handle to the game process).

    Never exits prematurely if the user launches the coach BEFORE opening TFT:
    waits until the TFT window has been seen alive at least once, then requires
    `miss_threshold` consecutive missing polls (default 3 x 5 s = 15 s grace
    period across lobby/loading transitions) before triggering shutdown.
    """

    def __init__(
        self,
        on_game_closed: Callable[[], None],
        game_running_provider: Callable[[], bool | None] | None = None,
        poll_interval_s: float = 5.0,
        miss_threshold: int = 3,
        sleep_fn: Callable[[float], None] | None = None,
    ):
        self.on_game_closed = on_game_closed
        self.game_running_provider = game_running_provider or has_tft_game_window
        self.poll_interval_s = max(0.5, float(poll_interval_s))
        self.miss_threshold = max(1, int(miss_threshold))
        self.sleep_fn = sleep_fn or time.sleep

        self._seen_game: bool = False
        self._miss_count: int = 0
        self._closed_fired: bool = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def step(self) -> str:
        """Run one synchronous check (headless-testable)."""
        if self._closed_fired:
            return "already_closed"
        try:
            running = self.game_running_provider()
        except Exception:
            return "unavailable"
        if running is None:
            return "unavailable"
        if running:
            first = not self._seen_game
            self._seen_game = True
            self._miss_count = 0
            return "game_seen" if first else "game_running"
        if not self._seen_game:
            return "waiting_for_game"
        self._miss_count += 1
        if self._miss_count >= self.miss_threshold:
            self._closed_fired = True
            try:
                self.on_game_closed()
            except Exception:
                pass
            return "game_closed"
        return "missing_grace"

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.is_set():
                st = self.step()
                if st == "game_closed":
                    break
                if self._stop_event.wait(self.poll_interval_s):
                    break

        self._thread = threading.Thread(target=_loop, daemon=True, name="v15-game-exit-monitor")
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
