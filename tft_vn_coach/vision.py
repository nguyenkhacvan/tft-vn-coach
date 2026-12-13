"""Screen capture, region calibration, and OCR parsing for TFT VN (1920x1080)."""
from __future__ import annotations

import difflib
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

from PIL import Image

from .metatft import MetaTFTStore, normalize_trait_key, strip_accents

# Default 1920x1080 borderless window regions — calibrated on real VN standalone
# TFT client (TFTClient-Win64-Shipping.exe, 1920x1080, DPI 100%, 12/12/2026),
# including real Stage 4-2 augment cards (augment_1..3 at y=528, h=36).
DEFAULT_REGIONS_1920x1080: dict[str, list[int]] = {
    "shop_1": [550, 1044, 145, 28],
    "shop_2": [751, 1044, 145, 28],
    "shop_3": [953, 1044, 145, 28],
    "shop_4": [1155, 1044, 145, 28],
    "shop_5": [1357, 1044, 145, 28],
    "gold": [1005, 882, 65, 30],
    "level": [336, 878, 86, 36],
    "xp": [458, 880, 72, 30],
    # Player HP badge sits on the right scoreboard and moves vertically with
    # placement (1st y~188 .. 8th y~748); detect_player_hp_rect() tracks the
    # gold avatar ring dynamically and falls back to this rect when unavailable.
    "hp": [1780, 188, 54, 30],
    # Wide enough to cover Stage 1 (4 icons, text x~826) and Stage 2+ (7 icons, text x~767).
    "stage": [745, 4, 130, 28],
    "augment_1": [390, 528, 285, 36],
    "augment_2": [820, 528, 285, 36],
    "augment_3": [1250, 528, 285, 36],
    # Shop card ART regions (calibrated on standalone TFT VN 1920x1080; live
    # measured NCC 0.85-0.93 with margins 0.31-0.57 including pair-glow).
    "shop_art_1": [548, 928, 192, 114],
    "shop_art_2": [750, 928, 192, 114],
    "shop_art_3": [952, 928, 192, 114],
    "shop_art_4": [1154, 928, 192, 114],
    "shop_art_5": [1356, 928, 192, 114],
}

# Regions at/below this size count as "not configured" (auto sentinel pattern):
# skipped with a raw_log note instead of captured/OCR'd as garbage.
MIN_CONFIGURED_SIZE = 10

NUMERIC_REGIONS = ("gold", "level", "xp", "hp", "stage")
SHOP_REGIONS = ("shop_1", "shop_2", "shop_3", "shop_4", "shop_5")
SHOP_ART_REGIONS = ("shop_art_1", "shop_art_2", "shop_art_3", "shop_art_4", "shop_art_5")
AUGMENT_REGIONS = ("augment_1", "augment_2", "augment_3")

# Left-side Trait Panel (1920x1080 standalone TFT VN client, calibrated on real
# Stages 1-2..4-2 including dimmed 4-2 augment screen): up to 9 uniform rows
# spaced 53px apart. Active traits show a leading count digit ("3 Pentakill",
# "2 Dũng Sĩ") inside the name row; inactive traits show the count ("1/2") in
# the sub-line 20px below. Read-only, contains no player names.
TRAIT_PANEL_RECT = (111, 264, 121, 480)
TRAIT_SLOT_STEP = 53
TRAIT_MAX_SLOTS = 9
TRAIT_SLOT_MIN_STD = 4.5


def otsu_threshold(gray: Any) -> int:
    """Otsu's method, implemented by hand with numpy (no new dependency).

    Returns the threshold (0-255) that maximizes between-class variance.
    RapidOCR has no whitelist/digit-only API (verified against the 1.4.4
    wheel), so binarization + post-OCR digit filtering is the way numbers
    are read reliably.
    """
    import numpy as np

    hist = np.bincount(np.asarray(gray, dtype=np.uint8).ravel(), minlength=256).astype(float)
    total = hist.sum()
    if total == 0:
        return 127
    bin_centers = np.arange(256)
    w0 = np.cumsum(hist)
    w1 = total - w0
    mean_total = float((hist * bin_centers).sum())
    mean0 = np.cumsum(hist * bin_centers)
    with np.errstate(divide="ignore", invalid="ignore"):
        m0 = np.divide(mean0, w0, out=np.zeros_like(mean0), where=w0 > 0)
        m1 = np.divide(mean_total - mean0, w1, out=np.zeros_like(mean0), where=w1 > 0)
    between = w0 * w1 * (m0 - m1) ** 2
    between[(w0 == 0) | (w1 == 0)] = -1
    # Ties (e.g. a pure 0/255 image) are a plateau: take its middle so the
    # threshold lands between the two modes instead of on an edge.
    best = between.max()
    candidates = np.flatnonzero(between == best)
    return int(round(float(candidates.mean()))) if len(candidates) else 127


def preprocess_otsu(img: Image.Image) -> Image.Image:
    """Grayscale + OTSU binarization. Output is a binary ("L") image with
    pixels only 0/255; dark text on light background and inverted (light text
    on dark background) both survive as long as the text/background contrast
    is bimodal."""
    import numpy as np

    gray = np.asarray(img.convert("L"))
    thr = otsu_threshold(gray)
    binary = np.where(gray > thr, 255, 0).astype("uint8")
    return Image.fromarray(binary, mode="L")


def preprocess_inverted_contrast(img: Image.Image) -> Image.Image:
    """Variant-2 accuracy rescue for glowing/uneven backgrounds & thin Vietnamese
    diacritics (ported from `reference-repos/iWorkers_TFT_auto_pick/src-tauri/src/ocr.rs:335-344`).

    PaddleOCR / RapidOCR models are trained primarily on black text over white
    backgrounds. Inverting white game text -> dark text and linearly stretching
    [10, 245] -> [0, 255] WITHOUT harsh binarization preserves anti-aliasing and
    diacritics (`ê/ộ/ư/ă`) when global OTSU breaks thin strokes.
    """
    import numpy as np

    gray = img.convert("L")
    up = gray.resize((max(1, gray.width * 2), max(1, gray.height * 2)), Image.Resampling.LANCZOS)
    inv = 255.0 - np.asarray(up, dtype=np.float32)
    lo = max(10.0, float(np.percentile(inv, 2))) if inv.size else 10.0
    hi = min(245.0, float(np.percentile(inv, 98))) if inv.size else 245.0
    if hi - lo < 20.0:
        lo, hi = 10.0, 245.0
    stretched = np.clip((inv - lo) * (255.0 / (hi - lo)), 0.0, 255.0).astype(np.uint8)
    return Image.fromarray(stretched, mode="L").convert("RGB")


def same_pixels(a: Any, b: Any) -> bool:
    """Adaptive dimming-aware pixel-equality check (ported from
    `reference-repos/fancy1026_tft-harness/tft_player/screen.py:212-224`).

    Two crops match when <0.4% of pixels differ by more than `min(40, max(8, rng // 3))`.
    Scaling the threshold by brightness range avoids false matches on dimmed crops.
    """
    import numpy as np

    if a.shape != b.shape:
        return False
    a16 = a.astype(np.int16, copy=False)
    b16 = b.astype(np.int16, copy=False)
    rng = int(max(int(a16.max()), int(b16.max())) - min(int(a16.min()), int(b16.min())))
    thr = min(40, max(8, rng // 3))
    diff = np.abs(a16 - b16)
    if diff.ndim == 3:
        diff = diff.max(axis=2)
    return float((diff > thr).mean()) < 0.004


class InMemoryOcrMemo:
    """Bounded in-memory pixel-exact OCR memo (adapted from
    `reference-repos/fancy1026_tft-harness/tft_player/screen.py:226-304`).

    Fixed HUD numbers (`gold`, `xp`, `stage`, `hp`) and shop card names render
    identically whenever they reappear across rolls. Looking up a seen crop via
    coarse `[::3, ::3]` L1 distance + `same_pixels` takes ~0.08 ms instead of
    ~16-22 ms of ONNX CRNN inference, with <1.5 MB RAM cap and zero disk I/O.
    """

    NO_MEMO_KEYS = frozenset({"level"})

    def __init__(self, max_per_key: int = 160):
        self.max_per_key = max(16, int(max_per_key))
        self._crops: dict[str, list[Any]] = {}
        self._sigs: dict[str, Any] = {}
        self._vals: dict[str, list[tuple[str, Any]]] = {}
        self.hits: int = 0
        self.misses: int = 0

    @staticmethod
    def _sig(arr: Any) -> Any:
        import numpy as np

        sub = arr[::3, ::3].astype(np.int16)
        return sub.sum(axis=2) if sub.ndim == 3 else sub

    def get(self, key: str, img: Image.Image) -> tuple[str, Any] | None:
        if key in self.NO_MEMO_KEYS:
            return None
        crops = self._crops.get(key)
        if not crops:
            self.misses += 1
            return None
        import numpy as np

        arr = np.asarray(img.convert("RGB"), dtype=np.uint8)
        if crops[0].shape != arr.shape:
            self.misses += 1
            return None
        sigs = self._sigs[key]
        d = np.abs(sigs - self._sig(arr)).mean(axis=(1, 2))
        idx = int(d.argmin())
        if float(d[idx]) <= 12.0 and same_pixels(crops[idx], arr):
            self.hits += 1
            return self._vals[key][idx]
        self.misses += 1
        return None

    def put(self, key: str, img: Image.Image, text: str, details: Any, min_conf: float = 0.85) -> None:
        if key in self.NO_MEMO_KEYS or not (text or "").strip():
            return
        if details:
            confs = [
                float(d["confidence"])
                for d in details
                if isinstance(d, dict) and d.get("confidence") is not None
            ]
            if confs and min(confs) < min_conf:
                return
        import numpy as np

        arr = np.asarray(img.convert("RGB"), dtype=np.uint8)
        crops = self._crops.get(key)
        if crops and crops[0].shape != arr.shape:
            return
        sig = self._sig(arr)[None]
        if not crops:
            self._crops[key] = [arr.copy()]
            self._sigs[key] = sig
            self._vals[key] = [(text, details)]
            return
        # Deduplicate before appending
        sigs = self._sigs[key]
        d = np.abs(sigs - sig[0]).mean(axis=(1, 2))
        idx = int(d.argmin())
        if float(d[idx]) <= 12.0 and same_pixels(crops[idx], arr):
            self._vals[key][idx] = (text, details)
            return
        if len(crops) >= self.max_per_key:
            crops.pop(0)
            self._vals[key].pop(0)
            sigs = sigs[1:]
        crops.append(arr.copy())
        self._vals[key].append((text, details))
        self._sigs[key] = np.concatenate([sigs, sig], axis=0)


def _tune_rapidocr_onnx() -> None:
    """Pin ONNXRuntime CPU threads to physical cores and disable spin-waiting
    (ported from `reference-repos/fancy1026_tft-harness/tft_player/screen.py:327-344`).

    Prevents ORT from spawning 8+ threads and busy-waiting alongside TFT and
    llama-server (measured on i5-9300H 4c/8t: 2.2x faster 5-slot OCR, 0 idle spin).
    """
    try:
        from rapidocr_onnxruntime.utils import infer_engine  # type: ignore
    except Exception:
        return
    if getattr(infer_engine.OrtInferSession, "_tft_vn_tuned", False):
        return
    orig = infer_engine.OrtInferSession._init_sess_opts
    phys = max(2, min(4, (os.cpu_count() or 4) // 2 or 2))

    def _tuned(cfg: dict[str, Any]) -> Any:
        opts = orig(cfg)
        opts.intra_op_num_threads = phys
        opts.inter_op_num_threads = 1
        try:
            opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        except Exception:
            pass
        return opts

    infer_engine.OrtInferSession._init_sess_opts = staticmethod(_tuned)
    infer_engine.OrtInferSession._tft_vn_tuned = True


def _build_rec_only_ocr() -> Any:
    """Load ONLY the PP-OCR recognition ONNX model (skipping unused det & cls
    sessions -> -19 MB RAM and 2.5x faster startup on Windows), with ORT thread
    pinning & allow_spinning=0. Falls back to RapidOCR(use_det=False, use_cls=False)."""
    _tune_rapidocr_onnx()
    try:
        import yaml  # type: ignore
        import rapidocr_onnxruntime as _rmod  # type: ignore
        from rapidocr_onnxruntime.ch_ppocr_rec import TextRecognizer  # type: ignore

        pkg_dir = os.path.dirname(os.path.abspath(_rmod.__file__))
        with open(os.path.join(pkg_dir, "config.yaml"), encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        rec_cfg = dict(cfg.get("Rec") or {})
        rel_model = rec_cfg.get("model_path", "")
        if rel_model and not os.path.isabs(rel_model):
            rec_cfg["model_path"] = os.path.join(pkg_dir, rel_model)
        phys = max(2, min(4, (os.cpu_count() or 4) // 2 or 2))
        rec_cfg["intra_op_num_threads"] = phys
        rec_cfg["inter_op_num_threads"] = 1
        recognizer = TextRecognizer(rec_cfg)

        def _call_rec_only(img_arr: Any) -> tuple[list[tuple[str, float]], float]:
            import numpy as _np_r

            arr = _np_r.asarray(img_arr)
            if arr.ndim == 2:
                arr = _np_r.repeat(arr[:, :, None], 3, axis=2)
            elif arr.ndim == 3 and arr.shape[2] == 4:
                arr = arr[:, :, :3]
            return recognizer([_np_r.ascontiguousarray(arr)])

        _call_rec_only.text_rec = recognizer  # type: ignore[attr-defined]
        return _call_rec_only
    except Exception:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore

        return RapidOCR(use_det=False, use_cls=False, use_rec=True)


def preprocess_gold_digits(img: Image.Image) -> Image.Image:
    """Isolate white gold digits while suppressing the warm-yellow coin icon.

    TFT centers `[coin] [digits]` inside the gold pill: on 1-digit gold (e.g.
    `4`), the yellow coin sits at the left edge of `regions['gold']` and raw
    OTSU misreads the coin as `'9'` (`4` -> `94`). Filtering out warm pixels
    (`R - B >= 55`) removes the yellow coin while keeping 1-, 2-, and 3-digit
    white numbers (`4`, `29`, `105`) crisp at 0.994-0.999 OCR confidence.
    """
    import numpy as np

    arr = np.asarray(img.convert("RGB"))
    r = arr[:, :, 0].astype(np.int16)
    b = arr[:, :, 2].astype(np.int16)
    neutral = np.where((r - b) < 55, b, 0).astype(np.uint8)
    thr = max(110, otsu_threshold(neutral))
    mask = neutral > thr
    cols = np.where(mask.any(axis=0))[0]
    if len(cols) < 2:
        return Image.fromarray(np.where(mask, 255, 0).astype(np.uint8), mode="L")
    x0 = max(0, int(cols[0]) - 6)
    x1 = min(arr.shape[1], int(cols[-1]) + 7)
    sub = np.where(mask[:, x0:x1], 255, 0).astype(np.uint8)
    return Image.fromarray(sub, mode="L")


def dhash_image(img: Image.Image) -> tuple[int, tuple[int, int]]:
    """Hardened keyframe hash (v1.3 fix round, P1-1).

    The old 8x8 gradient hash was too coarse: the review probe got only 5
    distinct hashes for 16 rendered shop names, and every uniform crop
    hashed to 0 — so a roll that changed 1-2 shop slots could hash-collide
    and the coach would reuse the previous (stale) shop. The new hash is a
    tuple of three independent signals:

    1. a 16x16 gradient hash (256 bits) of the OTSU-binarised 3x-upscaled
       crop — binarisation makes the hash follow the text shape, not the
       card-art background;
    2. a cheap pixel checksum of the original crop: (sum of grey values,
       sum of squared grey values) — this alone separates uniform crops
       (black vs white vs grey) that all have a zero gradient hash.

    Two crops are "the same shop slot" only when the gradient hashes are
    within the strict Hamming threshold (dhash_same, v1.3.1) AND the pixel
    checksums match exactly.
    """
    import numpy as np

    up = img.resize((img.width * 3, img.height * 3), Image.Resampling.BICUBIC)
    binary = preprocess_otsu(up)
    small = np.asarray(binary.resize((17, 16), Image.Resampling.BILINEAR), dtype=int)
    diff = small[:, 1:] > small[:, :-1]
    bits = 0
    for v in diff.ravel():
        bits = (bits << 1) | (1 if v else 0)
    gray = np.asarray(img.convert("L"), dtype=np.int64)
    checksum = (int(gray.sum()), int((gray * gray).sum()))
    return (bits, checksum)


# dHash hardening (v1.3.1, Q5): two crops are "the same shop slot" only
# when the 256-bit gradient hashes are within a STRICT Hamming distance AND
# the pixel checksums match exactly. A 1-2 bit difference is rendering
# noise (anti-aliasing shimmer); anything more is a different shop. No
# second checksum is added — Gemini's review is explicit that another
# checksum does not fix perceptual similarity.
DHASH_MAX_HAMMING = 4
# Debounce: after a shop change, the new hash must be seen in this many
# consecutive captures before it becomes the trusted baseline (a single
# mid-animation frame must not become the baseline).
DHASH_DEBOUNCE_CAPTURES = 2


def dhash_distance(a: tuple[int, tuple[int, int]], b: tuple[int, tuple[int, int]]) -> int:
    """Hamming distance between two dHash gradient bit-strings (0-256)."""
    return bin(a[0] ^ b[0]).count("1")


def dhash_same(a: tuple[int, tuple[int, int]], b: tuple[int, tuple[int, int]]) -> bool:
    """True when two shop-slot crops are the same slot content."""
    return dhash_distance(a, b) <= DHASH_MAX_HAMMING and a[1] == b[1]


def parse_single_int(text: str, min_val: int, max_val: int) -> int | None:
    """Post-OCR digit filter: strip non-digits, then range-check. RapidOCR
    has no digit-whitelist API, so filtering happens here. Unreadable text
    returns None — never guess 0."""
    digits = "".join(ch for ch in (text or "") if ch.isdigit())
    if not digits:
        return None
    val = int(digits)
    return val if min_val <= val <= max_val else None


def parse_pair(text: str, min1: int, max1: int, min2: int, max2: int) -> tuple[int | None, int | None]:
    parts = [p for p in re.split(r"\D+", text or "") if p]
    if len(parts) != 2:
        return None, None
    a, b = int(parts[0]), int(parts[1])
    if not (min1 <= a <= max1 and min2 <= b <= max2):
        return None, None
    return a, b


def parse_stage(text: str) -> tuple[int | None, int | None]:
    """Extract TFT stage-round pair (e.g. '1-4', '2-3') tolerating adjacent icon noise."""
    m = re.search(r"([1-9])\s*[-–—]\s*([1-9])", text or "")
    if m:
        return int(m.group(1)), int(m.group(2))
    return parse_pair(text, 1, 9, 1, 9)


# Right scoreboard player HP pill scan band for standalone TFT client (1920x1080).
# Scans x=1780..1830 (left of ALL opponent avatars at x>=1855, so golden winstreak
# rings / chibi portraits can never false-match). Only the player's own HP pill has
# metallic-gold top & bottom horizontal border lines separated by ~34px enclosing a
# dark interior (verified 8/8 real match frames across placements 1st-8th, 0.98-0.996 OCR).
_SCOREBOARD_RING_RECT = (1780, 160, 50, 680)  # x=1780..1830, y=160..840


def detect_player_hp_rect(
    img: Image.Image,
    *,
    is_ring_strip: bool = False,
) -> list[int] | None:
    """Locate the player's moving HP pill on the standalone TFT scoreboard.

    The player's row moves vertically (1st y~187 .. 8th y~747) as placement
    changes. Detects the player pill's unique metallic-gold top+bottom
    horizontal borders at x=1780..1830 (immune to opponent winstreak flame
    rings on the avatar column). Returns [x, y, w, h] in 1920x1080 coords,
    or None when not found (caller falls back to static regions['hp'])."""
    import numpy as np

    rx, ry, rw, rh = _SCOREBOARD_RING_RECT
    if is_ring_strip:
        strip = img.convert("RGB")
    else:
        if img.width < rx + rw or img.height < ry + rh:
            return None
        strip = img.crop((rx, ry, rx + rw, ry + rh)).convert("RGB")
    arr = np.asarray(strip, dtype=np.int16)
    if arr.shape[0] < 38 or arr.shape[1] < 45:
        return None
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    # Strict metallic-gold border mask calibrated across both dark and bright
    # sand/gold arena skins (12/12 real frames): metallic pill border has low
    # blue (B<=72) and strong warm saturation (R-B>=75), rejecting pale sand
    # arena floor (~170,121,78) around opponent rows.
    gold = (
        (r >= 120) & (r <= 220)
        & (g >= 85) & (g <= 175)
        & (b >= 15) & (b <= 72)
        & ((r - b) >= 75)
    )
    row_gold = gold.sum(axis=1)
    gray = arr.mean(axis=2)
    best_score = -1
    best_y = None
    h = arr.shape[0]
    for y in range(0, h - 37):
        top_g = int(row_gold[y:y + 3].max())
        bot_g = int(row_gold[y + 33:y + 36].max())
        if top_g >= 25 and bot_g >= 25:
            if float(np.median(gray[y + 5:y + 30, 5:45])) < 65:
                score = top_g + bot_g
                if score > best_score:
                    best_score = score
                    best_y = ry + y + 2
    if best_y is None:
        return None
    return [1780, best_y, 54, 30]


def fuzzy_match_champion_en(raw: str, store: MetaTFTStore, cutoff: float = 0.72) -> str | None:
    """Match noisy OCR text from TFT VN shop (English names) to canonical English name.

    Non-shop summons (Drum, Golem, ...) are excluded: they never appear in the
    shop, so an OCR read resolving to one of them is treated as no match."""
    norm = strip_accents(re.sub(r"[^A-Za-z0-9'\s.-]", "", raw or ""))
    if not norm:
        return None
    if norm in store.unit_norm_to_en:
        name = store.unit_norm_to_en[norm]
        return name if store.is_shop_unit(name) else None
    matches = difflib.get_close_matches(norm, store.unit_norm_to_en.keys(), n=1, cutoff=cutoff)
    if not matches:
        return None
    name = store.unit_norm_to_en[matches[0]]
    return name if store.is_shop_unit(name) else None


def _jaro_winkler(s1: str, s2: str) -> float:
    """Pure-Python Jaro-Winkler similarity in [0.0, 1.0] (zero extra deps).

    Ported to mirror `strsim::jaro_winkler` used in
    `reference-repos-cu/hungp1601_TFT-Companion/src-tauri/src/meta_data/matcher.rs:237`.
    """
    if s1 == s2:
        return 1.0
    len1, len2 = len(s1), len(s2)
    if len1 == 0 or len2 == 0:
        return 0.0
    match_dist = max(0, max(len1, len2) // 2 - 1)
    s1_matches = [False] * len1
    s2_matches = [False] * len2
    matches = 0
    for i in range(len1):
        start = max(0, i - match_dist)
        end = min(i + match_dist + 1, len2)
        for j in range(start, end):
            if s2_matches[j] or s1[i] != s2[j]:
                continue
            s1_matches[i] = True
            s2_matches[j] = True
            matches += 1
            break
    if matches == 0:
        return 0.0
    t = 0
    k = 0
    for i in range(len1):
        if not s1_matches[i]:
            continue
        while not s2_matches[k]:
            k += 1
        if s1[i] != s2[k]:
            t += 1
        k += 1
    jaro = (matches / len1 + matches / len2 + (matches - t / 2.0) / matches) / 3.0
    prefix = 0
    for a, b in zip(s1, s2):
        if a == b and prefix < 4:
            prefix += 1
        else:
            break
    return jaro + prefix * 0.1 * (1.0 - jaro)


def _normalize_augment_ocr(raw: str) -> str:
    """Normalize Vietnamese/English augment OCR text for resilient matching.

    Combines:
    - Vietnamese diacritic stripping + punctuation cleanup from
      `reference-repos-cu/hungp1601_TFT-Companion/src-tauri/src/meta_data/matcher.rs:97-116`
    - Fullwidth/Roman-numeral OCR typo normalization (`11` -> `ii`, `111` -> `iii`,
      `Ⅰ/Ⅱ/Ⅲ` -> `i/ii/iii`, preserving trailing `+`/`++`) from
      `reference-repos/noahacgn_hexlens/src-tauri/src/ocr/matcher.rs:16-60`.
    """
    if not raw:
        return ""
    # Normalize trailing Chinese '十' (frequently OCR'd from '+' / '++') and
    # fullwidth plus signs (from `reference-repos-cu/ZhongliangGuo_TFT-Copilot/vision/hud/hud_ocr.py:135-140`).
    s = re.sub(r"[+＋﹢十]+$", lambda m: "+" * len(m.group(0)), raw.strip())
    s = (
        s.replace("＋", "+")
        .replace("﹢", "+")
        .replace("Ⅲ", " III")
        .replace("Ⅱ", " II")
        .replace("Ⅰ", " I")
    )
    norm = strip_accents(s)
    # Keep alphanumerics, spaces, and '+' so '+' / '++' stage variants stay distinct.
    cleaned = re.sub(r"[^a-z0-9+\s]", " ", norm)
    cleaned = " ".join(cleaned.split())
    if not cleaned:
        return ""
    # Preserve trailing '+' / '++' while fixing trailing Roman OCR typos ("11" -> "ii", "111" -> "iii").
    plus = ""
    body = cleaned
    for suf in ("++", "+"):
        if body.endswith(suf) and len(body) > len(suf) + 1:
            plus = suf
            body = body[: -len(suf)].rstrip()
            break
    for typo, repl in ((" 111", " iii"), (" 11", " ii"), (" lll", " iii"), (" ll", " ii")):
        if body.endswith(typo) and len(body) > len(typo) + 1:
            body = body[: -len(typo)] + repl
            break
    return (body + plus).strip()


def _augment_set_priority(api_name: str) -> int:
    """Set 19 tie-breaker (`DA_*` = 200 > `TFT19_*` = 190 > `TFT_Augment_*` = 100),
    ported from `reference-repos-cu/hungp1601_TFT-Companion/src-tauri/src/meta_data/matcher.rs:292-309`."""
    if api_name.startswith("DA_"):
        return 200
    if api_name.startswith("TFT19_"):
        return 190
    if api_name.startswith("TFT_Augment_"):
        return 100
    m = re.match(r"^TFT(\d+)_", api_name)
    if m:
        return int(m.group(1))
    return 0


def _dice_similarity(a: str, b: str) -> float:
    """Character-bigram Dice coefficient in [0.0, 1.0] (ported from
    `reference-repos/Glmstar746383_BrickComp/src-tauri/src/augment_scanner.rs:39-73`)."""
    sa = "".join(ch for ch in a if not ch.isspace())
    sb = "".join(ch for ch in b if not ch.isspace())
    if not sa or not sb:
        return 0.0
    if sa == sb:
        return 1.0
    if len(sa) < 2 or len(sb) < 2:
        return 0.0
    bg_a = [sa[i : i + 2] for i in range(len(sa) - 1)]
    bg_b = [sb[i : i + 2] for i in range(len(sb) - 1)]
    counts: dict[str, int] = {}
    for g in bg_a:
        counts[g] = counts.get(g, 0) + 1
    hits = 0
    for g in bg_b:
        c = counts.get(g, 0)
        if c > 0:
            hits += 1
            counts[g] = c - 1
    return (2.0 * hits) / (len(bg_a) + len(bg_b))


def _score_augment_pair(norm_query: str, norm_cand: str) -> float:
    """Multi-stage normalized augment name similarity score in [0.0, 1.0].

    Combines `hungp1601_TFT-Companion` (prefix/substring/Jaro-Winkler),
    `SequenceMatcher`, and `BrickComp` character-bigram Dice similarity so
    noisy/transposed Vietnamese OCR still resolves accurately.
    """
    if not norm_cand:
        return 0.0
    if norm_query == norm_cand:
        return 1.0
    min_len = min(len(norm_query), len(norm_cand))
    max_len = max(len(norm_query), len(norm_cand))
    ratio = min_len / max_len if max_len else 0.0
    if norm_query.startswith(norm_cand) and len(norm_cand) >= 5 and ratio >= 0.60:
        return 0.88 + 0.10 * ratio
    if (norm_query in norm_cand or norm_cand in norm_query) and min_len >= 5 and ratio >= 0.55:
        return 0.82 + 0.12 * ratio
    jw = _jaro_winkler(norm_query, norm_cand)
    sm = difflib.SequenceMatcher(None, norm_query, norm_cand).ratio()
    dc = _dice_similarity(norm_query, norm_cand)
    return max(jw, sm, dc)


def fuzzy_match_augment(raw: str, store: MetaTFTStore, cutoff: float = 0.68) -> dict[str, str] | None:
    """Match noisy Vietnamese (even missing diacritics / Roman numeral OCR typos)
    or English augment text to a MetaTFT Set 19 augment record.

    Section 7.1 upgrade combining `hungp1601_TFT-Companion` (reference-repos-cu)
    prefix/substring/Jaro-Winkler + Set-19 `DA_*` priority with `noahacgn_hexlens`
    (reference-repos) Roman-numeral & `+` normalization.
    """
    norm_raw = strip_accents(raw or "")
    norm_q = _normalize_augment_ocr(raw or "")
    if not norm_q and not norm_raw:
        return None
    if norm_raw in store.augment_norm_vi_to_en:
        return store.augment_norm_vi_to_en[norm_raw]
    if norm_raw in store.augment_norm_en_to_en:
        return store.augment_norm_en_to_en[norm_raw]
    if norm_q in store.augment_norm_vi_to_en:
        return store.augment_norm_vi_to_en[norm_q]
    if norm_q in store.augment_norm_en_to_en:
        return store.augment_norm_en_to_en[norm_q]
    if len(norm_q) < 3:
        return None

    best_rec: dict[str, str] | None = None
    best_score = 0.0
    best_prio = -1
    seen_ids: set[int] = set()
    # Search across all indexed Vietnamese + English candidates with Set-19 tie-break.
    for mapping in (store.augment_norm_vi_to_en, store.augment_norm_en_to_en):
        for cand_key, rec in mapping.items():
            cand_norm = _normalize_augment_ocr(cand_key)
            score = _score_augment_pair(norm_q, cand_norm)
            if score < cutoff:
                continue
            prio = _augment_set_priority(str(rec.get("apiName") or ""))
            if score > best_score + 0.001 or (abs(score - best_score) <= 0.001 and prio > best_prio):
                best_score = score
                best_prio = prio
                best_rec = rec
            seen_ids.add(id(rec))
    return best_rec


def parse_trait_slot_text(
    raw: str, store: MetaTFTStore, cutoff: float = 0.68
) -> tuple[str | None, int | None]:
    """Parse one left-panel trait name line into (canonical_en_trait, active_count_or_None).

    Active traits include a leading count digit ("3Pentakill", "2 Dung Si",
    "1 8-Bit"); inactive traits have no leading count ("Phap Su", "K/DA", "8-Bit")
    so count returns None and the caller reads the sub-line ("1/2", "2/3").
    """
    s = re.sub(r"[\s\-_.,;:\[\]\(\)\"'•·|]+$", "", (raw or "").strip())
    if not s:
        return None, None
    # 1) Exact match first so trait names starting with digits ("8-Bit") do not
    #    lose their leading digit.
    exact = store.trait_norm_to_en.get(normalize_trait_key(s))
    if exact:
        return exact, None
    # 2) Leading count digit(s) for active traits ("3Pentakill", "2 Dung Si").
    m = re.match(r"^\s*(\d{1,2})\s*(.+)$", s)
    if m:
        cnt = int(m.group(1))
        rest = re.sub(r"[\s\d\-_.,;:\[\]\(\)\"'•·|]+$", "", m.group(2).strip())
        if 1 <= cnt <= 12 and rest:
            matched = store.resolve_trait_name(rest, cutoff=cutoff)
            if matched:
                return matched, cnt
    # 3) Inactive trait name with optional trailing OCR noise ("D6 Te 11", "Phap Sur").
    body = re.sub(r"[\s\d\-_.,;:\[\]\(\)\"'•·|]+$", "", s)
    matched = store.resolve_trait_name(body, cutoff=cutoff)
    if matched:
        return matched, None
    return None, None


# Top progress-bar inner track (`x=820..1100, y=42..48`) inside BOTH narrow
# Stage 1 and wide Stage 2+ TFT VN top bars: cyan = planning, red or empty dark
# track (0s timer) = combat active -> auto-hide 28-hex arena overlay.
_COMBAT_BAR_RECT = (820, 42, 280, 6)
_DAMAGE_METER_RECT = (1740, 280, 165, 240)
_ARENA_COMBAT_RECT = (420, 110, 1080, 590)


def count_enemy_hp_bar_rows(
    img: Image.Image | None,
    *,
    is_arena_crop: bool = False,
) -> int:
    """Count strided (::2, ::2) rows containing a dark-bordered crimson enemy
    unit HP bar inside the arena (`x=420..1500, y=110..700`).

    Measured across 56 real 1920x1080 VN screenshots (5 games, multiple arena skins):
    - Planning phase: 0/17 false positives (every planning frame == 0)
    - Active PvP/PvE combat (even with Damage Meter closed!): 2..5 rows (100%)
    - Runtime: ~3-8 ms (pure uint8, zero int16 allocation).
    """
    if img is None:
        return 0
    import numpy as np

    if is_arena_crop:
        crop = img.convert("RGB")
    else:
        if img.width < 1500 or img.height < 700:
            return 0
        ax, ay, aw, ah = _ARENA_COMBAT_RECT
        crop = img.crop((ax, ay, ax + aw, ay + ah)).convert("RGB")
    a = np.asarray(crop)[::2, ::2]
    if a.shape[0] < 4 or a.shape[1] < 12:
        return 0
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    red = (r > 150) & (g < 65) & (b < 65)
    if not red.any():
        return 0
    dark = (r < 55) & (g < 55) & (b < 55)
    dark_above = np.zeros_like(dark)
    dark_above[1:] = dark[:-1]
    dark_above[2:] |= dark[:-2]
    valid = red & dark_above
    cs = np.cumsum(valid, axis=1, dtype=np.int16)
    win = cs[:, 10:] - cs[:, :-10]
    return int((win >= 7).any(axis=1).sum())


def detect_combat_phase(
    img: Image.Image | None,
    *,
    is_bar_strip: bool = False,
    dm_strip: Image.Image | None = None,
    arena_strip: Image.Image | None = None,
) -> bool:
    """Fast planning-vs-combat phase detector on 1920x1080 TFT VN (56/56 = 100%).

    Returns True when any of three orthogonal signals fires:
      1. Top progress bar (`x=820..1100, y=42..48`) shows red overtime combat OR
         dark timer track depleted to 0s with no cyan planning pixels.
      2. Right Damage Meter panel (`x=1740..1905, y=280..520`) is open (uniform
         dark teal >= 0.65, cleanly separated from scoreboard ~0.18 & Inspector ~0.44).
      3. Dark-bordered crimson enemy unit HP bars are present in the arena
         (`count_enemy_hp_bar_rows >= 2`) — works even when Damage Meter is closed!
    Returns False on planning frames and non-game screens.
    """
    if img is None:
        return False
    import numpy as np

    if is_bar_strip:
        bar = img.convert("RGB")
    else:
        if img.width < 1100 or img.height < 50:
            return False
        bx, by, bw, bh = _COMBAT_BAR_RECT
        bar = img.crop((bx, by, bx + bw, by + bh)).convert("RGB")
    arr = np.asarray(bar, dtype=np.int16)
    if arr.size == 0:
        return False
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    dark = int((arr.max(axis=2) < 35).sum())
    cyan = int(((b - r > 22) & (b > 80) & (g > 75)).sum())
    red = int(((r - b > 45) & (r > 140) & (g < 110)).sum())
    if cyan < 15:
        if red >= 30 or dark >= 600:
            return True
        return False

    # Secondary check: open Damage Meter panel during active PvP/PvE combat
    dm_im = dm_strip
    if dm_im is None and not is_bar_strip and img.width >= 1905 and img.height >= 520:
        dx, dy, dw, dh = _DAMAGE_METER_RECT
        dm_im = img.crop((dx, dy, dx + dw, dy + dh)).convert("RGB")
    if dm_im is not None:
        dm = np.asarray(dm_im.convert("RGB"), dtype=np.int16)
        if dm.size > 0:
            dm_dark = float(((dm[:, :, 0] < 32) & (dm[:, :, 1] < 48) & (dm[:, :, 2] < 52)).mean())
            dm_orange = int(
                ((dm[:, :, 0] > 180) & (dm[:, :, 1] > 70) & (dm[:, :, 1] < 165) & (dm[:, :, 2] < 60)).sum()
            )
            if dm_dark >= 0.65 or (dm_dark >= 0.58 and dm_orange >= 120):
                return True

    # Tertiary check: dark-bordered crimson enemy unit HP bars inside arena
    if arena_strip is not None:
        if count_enemy_hp_bar_rows(arena_strip, is_arena_crop=True) >= 2:
            return True
    elif not is_bar_strip and img.width >= 1500 and img.height >= 700:
        if count_enemy_hp_bar_rows(img, is_arena_crop=False) >= 2:
            return True
    return False


@dataclass
class HudSnapshot:
    gold: int | None = None
    level: int | None = None
    xp: int | None = None
    xp_max: int | None = None
    hp: int | None = None
    stage: str | None = None
    shop: list[dict] = field(default_factory=list)
    traits: dict[str, int] = field(default_factory=dict)
    bench_items: list[dict[str, Any]] = field(default_factory=list)
    in_combat: bool = False
    # v1.4.1 capture metadata: every shop slot (including OCR misses),
    # plus raw OCR text per region. Downstream advice ignores these.
    shop_slots: list[dict] = field(default_factory=list)
    raw_texts: dict[str, str] = field(default_factory=dict)
    # v1.4.2 capture fidelity: RapidOCR boxes/confidences per region when
    # the engine provides them (None for custom OCR / unavailable), plus
    # wall-clock segment timings. Advice ignores both.
    ocr_details: dict[str, list[dict] | None] = field(default_factory=dict)
    timings_ms: dict[str, float] = field(default_factory=dict)
    augments: list[dict[str, str]] = field(default_factory=list)
    raw_log: list[str] = field(default_factory=list)

    @property
    def is_hud_complete(self) -> bool:
        return all(x is not None for x in (self.gold, self.level, self.hp, self.stage))


class ScreenVisionReader:
    """Captures 1920x1080 TFT VN regions via mss and parses shop/HUD/augments."""

    def __init__(
        self,
        store: MetaTFTStore,
        regions_path: str = "config_regions.json",
        ocr_fn: Callable[[Image.Image], str] | None = None,
        debug_dir: str | None = None,
        max_debug_images: int = 50,
        preprocess: bool = True,
        calibrate_mode: bool = False,
        templates: Any = None,
        item_bench: Any = None,
    ):
        self.store = store
        self.regions = self._load_regions(regions_path)
        # v1.4: optional TemplateLibrary (shop-card cross-check). None or
        # unavailable -> capture behaves exactly as v1.3.2 (OCR only).
        self.templates = templates
        # v1.6.5: optional ItemBenchLibrary (left-side Set 19 item bench vision).
        # None or unavailable -> item bench stays empty with zero overhead.
        self.item_bench = item_bench
        self._ocr_fn = ocr_fn
        self._rapid_ocr = None
        self._rapid_rec_only = False
        self.debug_dir = debug_dir
        self.max_debug_images = max_debug_images
        self.calibrate_mode = calibrate_mode
        # OTSU preprocessing on by default for numeric regions + shop names;
        # toggle off if the VN client renders text the binarizer hurts.
        self.preprocess = preprocess
        # dHash keyframe state for the shop strip (v1.3).
        self._last_shop_hash: tuple[tuple[int, tuple[int, int]], ...] | None = None
        self._last_shop_result: list[dict] | None = None
        self._last_shop_slots: list[dict] | None = None
        # dHash debounce (v1.3.1, Q5): a changed hash must repeat before it
        # becomes the baseline; the first-ever baseline is set immediately
        # (there is no prior state to protect).
        self._pending_shop_hash: tuple[tuple[int, tuple[int, int]], ...] | None = None
        self._pending_shop_count = 0
        # Last HUD values, to force a full re-OCR when the round/gold/level
        # changes even if the shop hash barely moved (v1.3.1, Q5).
        self._last_hud: dict[str, Any] = {"stage": None, "gold": None, "level": None}
        # v1.5 fast-path cache for the left Trait Panel (traits stay unchanged
        # across shop rerolls, cutting hot-path update latency under 0.5s).
        self._last_trait_hash: Any = None
        self._last_trait_active_rows: int = 0
        self._last_traits_result: dict[str, int] | None = None
        self._last_valid_hp: int | None = None
        self._last_valid_hp_stage: str | None = None
        self._trait_row_cache: dict[int, tuple[tuple[int, int, int], str | None, int | None]] = {}
        self._hud_region_cache: dict[str, tuple[tuple[int, int, int], str, Any]] = {}
        self._slot_ocr_cache: dict[int, tuple[tuple[int, tuple[int, int]], str, Any]] = {}
        self._slot_template_cache: dict[int, tuple[tuple[int, int, int], dict[str, Any], bool, float | None, float | None]] = {}
        self._ocr_memo = InMemoryOcrMemo(max_per_key=160)
        self._last_bench_arr: Any = None
        self._last_bench_items: list[dict[str, Any]] = []

    @staticmethod
    def _load_regions(path: str) -> dict[str, list[int]]:
        """Load user regions; a malformed config_regions.json (bad JSON or a
        non-dict top level) must never crash startup (P2-3): warn, back the
        bad file up to `<path>.bad`, and fall back to the defaults. Per-region
        bad values are still handled by the <=10x10 sentinel."""
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    raise ValueError(f"top-level JSON is {type(data).__name__}, not an object")
                return {**DEFAULT_REGIONS_1920x1080, **data}
            except (OSError, ValueError) as ex:
                backup = path + ".bad"
                try:
                    with open(path, "rb") as src, open(backup, "wb") as dst:
                        dst.write(src.read())
                    note = f" — đã sao lưu file hỏng thành {backup}"
                except OSError:
                    note = " — không sao lưu được file hỏng"
                print(
                    f"[regions] config_regions.json hỏng ({ex}) — dùng tọa độ mặc định{note}. "
                    "Sửa lại file rồi chạy lại --calibrate."
                )
                return dict(DEFAULT_REGIONS_1920x1080)
        return dict(DEFAULT_REGIONS_1920x1080)

    def save_default_regions(self, path: str = "config_regions.json") -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.regions, f, ensure_ascii=False, indent=2)

    def _run_ocr_detailed(
        self, img: Image.Image, otsu: bool | None = None
    ) -> tuple[str, list[dict] | None, float]:
        """OCR one crop, returning text + RapidOCR boxes/confidences.

        Real RapidOCR runs rec-only (use_det=False, use_cls=False) at 1x on
        tight single-line HUD/shop crops (~19 ms/crop vs ~1,200 ms with det+3x
        measured on real TFT VN 1920x1080 frames, 64x faster). Custom ocr_fn
        and monkeypatched _rapid_ocr keep the 3x upscale for test compatibility.
        """
        started = time.perf_counter()
        use_otsu = self.preprocess if otsu is None else otsu
        work = preprocess_otsu(img) if use_otsu else img
        if self._ocr_fn is not None:
            up = work.resize((work.width * 3, work.height * 3), Image.Resampling.BICUBIC)
            # A custom ocr_fn may return a non-str (the built-in RapidOCR
            # path always returns str); coerce to "" so fuzzy_match_*/
            # parse_* downstream never crash on a non-str result.
            result = self._ocr_fn(up)
            text = result if isinstance(result, str) else ""
            return text, None, (time.perf_counter() - started) * 1000.0
        if self._rapid_ocr is None:
            self._rapid_ocr = _build_rec_only_ocr()
            self._rapid_rec_only = True
        import numpy as np  # type: ignore

        if self._rapid_rec_only:
            scale = 1.0
            ocr_img = work
        else:
            scale = 3.0
            ocr_img = work.resize((work.width * 3, work.height * 3), Image.Resampling.BICUBIC)
        result, _ = self._rapid_ocr(np.array(ocr_img))
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        if not result:
            return "", [], elapsed_ms
        details: list[dict] = []
        texts: list[str] = []
        for line in result:
            if not isinstance(line, (list, tuple)) or len(line) < 2:
                continue
            # Rec-only RapidOCR yields (text, confidence); det+rec yields [box, text, conf].
            if isinstance(line[0], str):
                text = line[0]
                box = None
                try:
                    confidence = float(line[1])
                except (TypeError, ValueError):
                    confidence = None
            else:
                text = line[1] if isinstance(line[1], str) else str(line[1])
                box = None
                try:
                    box = [
                        [round(float(point[0]) / scale, 2), round(float(point[1]) / scale, 2)]
                        for point in line[0]
                    ]
                except Exception:
                    box = None
                confidence = None
                if len(line) >= 3:
                    try:
                        confidence = float(line[2])
                    except (TypeError, ValueError):
                        confidence = None
            texts.append(text)
            details.append({
                "box": box,
                "text": text,
                "confidence": confidence,
                "coordinate_space": "region_crop_px",
            })
        return " ".join(texts), details, elapsed_ms

    def _run_ocr(self, img: Image.Image, otsu: bool | None = None) -> str:
        """Preprocess (grayscale + OTSU, optional) + 3x upscale, then OCR.

        RapidOCR has no whitelist API, so numeric regions rely on the
        post-OCR digit filter in parse_single_int/parse_pair instead.
        The RapidOCR import stays lazy so tests/demo run without it."""
        text, _details, _elapsed_ms = self._run_ocr_detailed(img, otsu=otsu)
        return text

    def _region_configured(self, name: str) -> bool:
        """Sentinel: a region <= 10x10 counts as "not configured".

        Round-3 fix (P2): the size comparison now lives INSIDE the try —
        a hand-edited config_regions.json with string values (e.g.
        "gold": ["x", "y", "w", "h"]) used to raise TypeError on every
        capture because the comparison sat outside it. A non-numeric
        region now counts as unconfigured instead of crashing.
        """
        try:
            _, _, w, h = self.regions[name]
            return w > MIN_CONFIGURED_SIZE and h > MIN_CONFIGURED_SIZE
        except (KeyError, ValueError, TypeError):
            return False

    def _capture_region(
        self, sct, name: str, frame: Image.Image | None = None
    ) -> Image.Image | None:
        if not self._region_configured(name):
            return None
        x, y, w, h = [int(v) for v in self.regions[name]]
        if frame is not None:
            # v1.4.1 --capture: crop from the already-grabbed full frame so
            # OCR/template metadata describe exactly the saved screenshot.
            left = min(max(x, 0), frame.width)
            top = min(max(y, 0), frame.height)
            right = min(max(x + w, left), frame.width)
            bottom = min(max(y + h, top), frame.height)
            if right <= left or bottom <= top:
                return None
            img = frame.crop((left, top, right, bottom)).convert("RGB")
        else:
            raw = sct.grab({"left": x, "top": y, "width": w, "height": h})
            img = Image.frombytes("RGB", raw.size, raw.rgb)
        if self.debug_dir:
            self._save_debug(name, img)
        return img

    def warm_up_ocr(self) -> bool:
        """Construct the RapidOCR engine once (v1.3.1 review round, P2-8).

        The detection/recognition/classification models are bundled inside
        the rapidocr-onnxruntime wheel (3 .onnx files, ~16 MB) — there is
        no download on first use, and model_path resolves to the package
        directory. Warm-up only constructs the engine locally, at startup
        with a printed message, instead of on the first F9 mid-game, where
        the stall looks like a hang. Returns True when the engine is ready;
        False (with a printed warning) when construction/import failed —
        later OCR calls will still try per region and log their own errors.
        Never raises.
        """
        try:
            self._run_ocr(Image.new("RGB", (10, 10), "white"))
            return True
        except Exception as ex:  # noqa: BLE001 - warm-up must not block startup
            print(f"[OCR] Không khởi động được engine OCR lần đầu ({ex}) — F9 đầu tiên có thể chậm hoặc lỗi OCR.")
            return False

    def _save_debug(self, name: str, img: Image.Image) -> None:
        # Save the crop at 1x (native pixels). The old code saved a 3x
        # upscale, which is nicer for OCR diagnosis but traps calibration:
        # a user measuring positions inside debug_crops/*.png would get 3x
        # pixel values and write them into config_regions.json as absolute
        # coordinates (review round P1-3). OCR still gets its own 3x upscale
        # inside _run_ocr; the saved file is for measuring, so it must be 1x.
        # A per-save sequence number prevents two crops in the same
        # millisecond from overwriting each other.
        os.makedirs(self.debug_dir, exist_ok=True)
        self._debug_seq = getattr(self, "_debug_seq", 0) + 1
        fname = os.path.join(
            self.debug_dir, f"{name}_{int(time.time() * 1000)}_{self._debug_seq}.png"
        )
        img.save(fname)
        if self.max_debug_images > 0:
            files = sorted(
                (os.path.join(self.debug_dir, f) for f in os.listdir(self.debug_dir) if f.endswith(".png")),
                key=os.path.getmtime,
                reverse=True,
            )
            for old in files[self.max_debug_images :]:
                try:
                    os.remove(old)
                except OSError:
                    pass

    def _read_shop_slots(
        self,
        crops: list[Image.Image | None],
        errors: list[str] | None = None,
        details: list[dict] | None = None,
        shop_hashes: tuple[tuple[int, tuple[int, int]], ...] | None = None,
    ) -> list[dict]:
        """OCR the 5 shop crops in parallel (one screenshot's crops, read via
        ThreadPoolExecutor) and fuzzy-match each to a shop champion.

        P1-2: one slot's OCR failure must not kill the whole capture — each
        slot's _run_ocr is wrapped in try/except inside the worker; a failed
        slot yields "" (no match) and the error is reported via `errors` so
        the caller can log it to raw_log instead of discarding the snapshot.
        """
        indexed = [(i, c) for i, c in enumerate(crops) if c is not None]
        if not indexed:
            return []

        def _safe_ocr(
            slot: tuple[int, Image.Image],
        ) -> tuple[str, list[dict] | None]:
            i, crop = slot
            try:
                # 1) Cross-slot InMemoryOcrMemo + precomputed per-slot dHash cache
                # (real OCR only): once "Swain" is seen in slot 1, seeing "Swain" in
                # slot 4 on any later roll hits OcrMemo in ~0.08 ms instead of 16 ms!
                sh = None
                if self._ocr_fn is None:
                    memo_hit = self._ocr_memo.get("shop", crop)
                    if memo_hit is not None:
                        return memo_hit[0], memo_hit[1]
                    sh = (
                        shop_hashes[i]
                        if (shop_hashes is not None and i < len(shop_hashes))
                        else dhash_image(crop)
                    )
                    sc = self._slot_ocr_cache.get(i)
                    if sc is not None and dhash_same(sh, sc[0]):
                        return sc[1], sc[2]
                text, ocr_det, _elapsed_ms = self._run_ocr_detailed(crop)
                # 2) Lazy Variant-2 accuracy rescue (iWorkers inverted contrast stretch)
                # ONLY when primary OTSU fails to match a valid champion on a slot that
                # actually contains bright champion text (skips dark empty bought slots!).
                if self._ocr_fn is None and not fuzzy_match_champion_en(text, self.store):
                    import numpy as _np_s
                    _sg = _np_s.asarray(crop.convert("L"), dtype=_np_s.float32)
                    if _sg.size and float(_sg.std()) >= 22.0 and float(_sg.max()) >= 145.0:
                        v2_img = preprocess_inverted_contrast(crop)
                        t2, d2, _ = self._run_ocr_detailed(v2_img, otsu=False)
                        if fuzzy_match_champion_en(t2, self.store):
                            text, ocr_det = t2, d2
                if self._ocr_fn is None:
                    if sh is None:
                        sh = dhash_image(crop)
                    self._slot_ocr_cache[i] = (sh, text, ocr_det)
                    if fuzzy_match_champion_en(text, self.store):
                        self._ocr_memo.put("shop", crop, text, ocr_det, min_conf=0.82)
                return text, ocr_det
            except Exception as ex:  # noqa: BLE001 - one bad slot, not a dead capture
                if errors is not None:
                    errors.append(f"shop_{i + 1}: OCR lỗi ({ex}) — ô này bỏ qua.")
                return "", None

        ocr_started = time.perf_counter()
        if self._ocr_fn is None and (self._rapid_rec_only or self._rapid_ocr is None):
            # Sequential tuned rec-only ONNX (intra_op=4, allow_spinning=0) avoids
            # 5-thread CPU oversubscription & per-frame thread pool spawn overhead.
            results = [_safe_ocr(slot) for slot in indexed]
        else:
            with ThreadPoolExecutor(max_workers=5) as pool:
                results = list(pool.map(_safe_ocr, indexed))
        self._last_shop_ocr_ms = (time.perf_counter() - ocr_started) * 1000.0
        shop: list[dict] = []
        for (i, _), (raw, ocr_details) in zip(indexed, results):
            champ = fuzzy_match_champion_en(raw, self.store)
            if details is not None:
                while len(details) <= i:
                    details.append({
                        "slot": len(details), "ocr_raw": "", "name": None,
                        "cost": None, "template": None, "grayed": None,
                        "grayed_metric": None, "grayed_ratio": None,
                        "variant": None,
                    })
                details[i].update({
                    "slot": i, "ocr_raw": raw, "name": champ,
                    "cost": self.store.unit_en_to_cost.get(champ) if champ else None,
                    "ocr_details": ocr_details,
                })
            if champ:
                # "slot" (0-4, screen order) lets the v1.4 template
                # cross-check attach per-slot results to the right entry;
                # downstream code keys shop entries by name and ignores it.
                shop.append({"name": champ, "cost": self.store.unit_en_to_cost.get(champ), "slot": i})
            elif raw.strip() and sum(ch.isalpha() for ch in raw) >= 2:
                # Round-3 fix (P2): log readable text that failed fuzzy-match,
                # ignoring punctuation/single-digit artifacts (e.g. '！', '1' on hidden shop).
                note = (
                    f"shop_{i + 1}: đọc được nhưng không nhận diện — "
                    f"kiểm tra rect: '{raw.strip()}'"
                )
                if errors is not None:
                    errors.append(note)
        return shop

    def _enrich_shop_templates(
        self, snap: HudSnapshot, art_crops: list[Image.Image | None]
    ) -> None:
        """v1.4 template cross-check + grayed signal on shop entries.

        Template results NEVER override an OCR name (disagreements are
        logged); the one decision they may make is which Akali variant is
        in the slot (OCR reads both as "Akali"). Grayed is a secondary
        signal only — the primary unaffordable check is gold < cost in
        coach.py. Per-slot failures log and skip, never kill the capture."""
        from .templates import AKALI_KEYS, slot_is_grayed

        template_started = time.perf_counter()
        if self.templates is None or not getattr(self.templates, "available", False):
            snap.timings_ms["template_ms"] = 0.0
            return
        by_slot = {s.get("slot"): s for s in snap.shop}

        def _art_sig(im: Image.Image) -> tuple[int, int, int]:
            import numpy as _np

            arr = _np.asarray(im.resize((24, 14), Image.Resampling.NEAREST).convert("L"), dtype=_np.int64)
            return (int(arr.sum()), int((arr * arr).sum()), int(arr[7, 12]))

        matched_rows: list[tuple[int, Any, Any, Any, Any, str | None]] = []
        miss_slots: list[tuple[int, Image.Image, tuple[int, int, int]]] = []
        for i_slot, art_im in enumerate(art_crops):
            if art_im is None:
                continue
            sig = _art_sig(art_im)
            cached = self._slot_template_cache.get(i_slot)
            if cached is not None and cached[0] == sig:
                matched_rows.append((i_slot, cached[1], cached[2], cached[3], cached[4], None))
            else:
                miss_slots.append((i_slot, art_im, sig))

        if miss_slots:
            batch_fn = getattr(self.templates, "match_shop_slots_batch", None)
            if callable(batch_fn) and len(miss_slots) > 1:
                try:
                    batch_matches = batch_fn([m[1] for m in miss_slots])
                except Exception:
                    batch_matches = None
            else:
                batch_matches = None

            for idx_m, (i_slot, art_im, sig) in enumerate(miss_slots):
                err_note: str | None = None
                if batch_matches is not None and idx_m < len(batch_matches):
                    match = batch_matches[idx_m]
                else:
                    try:
                        match = self.templates.match_shop_slot(art_im)
                    except Exception as ex:  # noqa: BLE001 - per-slot guard, see P1-2
                        match = None
                        err_note = f"shop_art_{i_slot + 1}: template lỗi ({ex}) — bỏ qua ô này."
                if match is None:
                    matched_rows.append((i_slot, None, False, None, None, err_note))
                    continue
                ref = match["ref_saturation"] if match["zone"] in ("high", "ambiguous") else None
                try:
                    grayed, metric, ratio = slot_is_grayed(art_im, ref)
                except Exception:  # noqa: BLE001 - secondary signal, never fatal
                    grayed, metric, ratio = False, None, None
                self._slot_template_cache[i_slot] = (sig, match, grayed, metric, ratio)
                matched_rows.append((i_slot, match, grayed, metric, ratio, None))

        matched_rows.sort(key=lambda row: row[0])

        for i, match, grayed, metric, ratio, err_note in matched_rows:
            if err_note:
                snap.raw_log.append(err_note)
                continue
            if match is None:
                continue
            entry = by_slot.get(i)
            template_info = {
                "key": match["key"],
                "name": match["name"],
                "cost": match.get("cost"),
                "score": match["score"],
                "margin": match["margin"],
                "zone": match["zone"],
                "is_empty": match["is_empty"],
                "mean": match.get("mean"),
                "std": match.get("std"),
                "ref_saturation": match.get("ref_saturation"),
            }
            # Capture metadata for every slot, including OCR misses.
            while len(snap.shop_slots) <= i:
                snap.shop_slots.append({
                    "slot": len(snap.shop_slots), "ocr_raw": "", "name": None,
                    "cost": None, "template": None, "grayed": None,
                    "grayed_metric": None, "grayed_ratio": None, "variant": None,
                })
            snap.shop_slots[i].update({
                "template": template_info, "grayed": grayed,
                "grayed_metric": metric, "grayed_ratio": ratio,
            })
            if entry is None:
                # OCR read nothing here. Template stays log-only: adding a
                # shop entry from template alone would make it a primary
                # source, which the design forbids.
                if match["zone"] == "high" and not match["is_empty"]:
                    snap.raw_log.append(
                        f"shop_{i + 1}: OCR không đọc được, template thấy "
                        f"{match['name']} (điểm {match['score']:.2f}) — chỉ ghi log, "
                        "không tự thêm vào shop."
                    )
                continue
            entry["template"] = template_info
            entry["grayed"] = grayed
            entry["grayed_metric"] = metric
            entry["grayed_ratio"] = ratio
            if entry.get("name") == "Akali" and match["key"] in AKALI_KEYS \
                    and match["zone"] in ("high", "ambiguous"):
                entry["variant"] = match["key"]
                snap.shop_slots[i]["variant"] = match["key"]
                snap.raw_log.append(
                    f"shop_{i + 1}: Akali — template xác định biến thể "
                    f"{match['key']} (điểm {match['score']:.2f}, {match['zone']})."
                )
            elif match["is_empty"]:
                snap.raw_log.append(
                    f"shop_{i + 1}: OCR đọc {entry.get('name')} nhưng template "
                    "thấy ô trống/xám tối — giữ OCR, kiểm tra rect shop_art."
                )
            elif match["zone"] == "high" and match["name"] != entry.get("name"):
                snap.raw_log.append(
                    f"shop_{i + 1}: template thấy {match['name']} "
                    f"(điểm {match['score']:.2f}) khác OCR {entry.get('name')} — "
                    "giữ OCR, kiểm tra rect shop_art."
                )
        snap.timings_ms["template_ms"] = (
            time.perf_counter() - template_started
        ) * 1000.0

    def _read_traits(
        self, sct: Any, frame: Image.Image | None = None
    ) -> tuple[dict[str, int], float]:
        """Read active + inactive traits from the fixed left-side Trait Panel.

        Uses fast contrast gating (std >= TRAIT_SLOT_MIN_STD) so blank/synthetic
        frames make 0 OCR calls and real matches skip empty trailing rows.
        Returns (traits_dict, elapsed_ms). Never raises.
        """
        import numpy as np

        started = time.perf_counter()
        traits: dict[str, int] = {}
        if not getattr(self.store, "trait_norm_to_en", None):
            return traits, 0.0
        px, py, pw, ph = TRAIT_PANEL_RECT
        try:
            if frame is not None:
                if frame.width < px + pw or frame.height < py + ph:
                    return traits, 0.0
                panel = frame.crop((px, py, px + pw, py + ph)).convert("RGB")
            else:
                raw_img = sct.grab({"left": px, "top": py, "width": pw, "height": ph})
                panel = Image.frombytes("RGB", raw_img.size, raw_img.rgb)
        except Exception:
            return traits, 0.0

        # Fast-path per-row bright-neutral text-mask cache (v1.6.3):
        # Computes each row's signature strictly inside the trait name band
        # (y0:y0+25, x=0..118) and only validates active rows + 1 guard row so
        # empty bright arena water below the last trait NEVER causes 150-200ms
        # false cache misses. Also survives dimmed crops (e.g. semi-transparent
        # overlay parked over the left edge) via auto contrast stretch.
        panel_rgb = np.asarray(panel, dtype=np.int16)
        panel_gray = panel_rgb.mean(axis=2)
        neutral_white = (panel_gray >= 145) & (np.abs(panel_rgb[:, :, 0] - panel_rgb[:, :, 2]) <= 55)
        bright_mask = (neutral_white.astype(np.uint8) * 255)
        sig_w = min(bright_mask.shape[1], 118)
        row_sigs: list[tuple[int, int, int]] = []
        for i in range(TRAIT_MAX_SLOTS):
            y0 = i * TRAIT_SLOT_STEP
            if y0 + 44 > bright_mask.shape[0]:
                break
            rm = bright_mask[y0:y0 + 25, :sig_w]
            cnt = int((rm > 0).sum())
            row_mean = int(panel_gray[y0:y0 + 25, :sig_w].mean())
            small = np.asarray(
                Image.fromarray(rm).resize((8, 4), Image.Resampling.BOX),
                dtype=np.uint32,
            )
            mean = int(small.sum()) // 32
            rbits = 0
            for idx_b, val_b in enumerate(small.ravel()):
                if int(val_b) > mean:
                    rbits |= (1 << idx_b)
            row_sigs.append((rbits, cnt, row_mean))

        def _row_sig_same(a: tuple[int, int, int], b: tuple[int, int, int]) -> bool:
            # Compare neutral-white text mask bits + relative count ONLY (ignore
            # raw background row_mean so combat lighting flashes behind the
            # semi-transparent trait box never cause 250ms false cache misses!).
            tol_cnt = max(85, int(0.18 * max(a[1], b[1])))
            return (
                bin(a[0] ^ b[0]).count("1") <= 5
                and abs(a[1] - b[1]) <= tol_cnt
            )

        panel_sig = tuple(row_sigs)
        check_rows = min(len(panel_sig), max(2, self._last_trait_active_rows + 1))
        if (
            self._last_trait_hash is not None
            and self._last_traits_result is not None
            and isinstance(self._last_trait_hash, tuple)
            and len(panel_sig) == len(self._last_trait_hash)
            and all(
                _row_sig_same(a, b)
                for a, b in zip(panel_sig[:check_rows], self._last_trait_hash[:check_rows])
            )
        ):
            return dict(self._last_traits_result), (time.perf_counter() - started) * 1000.0

        def _boost_if_dim(im_crop: Image.Image) -> Image.Image:
            arr_g = np.asarray(im_crop.convert("L"), dtype=np.float32)
            mx = float(arr_g.max()) if arr_g.size else 0.0
            mn = float(arr_g.min()) if arr_g.size else 0.0
            if 10.0 < mx < 120.0 and (mx - mn) >= 12.0:
                scaled = np.clip((arr_g - mn) * (255.0 / (mx - mn)), 0.0, 255.0).astype(np.uint8)
                return Image.fromarray(scaled, mode="L").convert("RGB")
            return im_crop

        misses = 0
        last_matched_idx = -1
        for i in range(TRAIT_MAX_SLOTS):
            y0 = i * TRAIT_SLOT_STEP
            if y0 + 44 > panel.height:
                break
            rsig = row_sigs[i] if i < len(row_sigs) else (0, 0, 0)
            rcached = self._trait_row_cache.get(i)
            if (
                self._ocr_fn is None
                and rcached is not None
                and _row_sig_same(rsig, rcached[0])
            ):
                c_matched, c_count = rcached[1], rcached[2]
                if c_matched and c_count is not None:
                    misses = 0
                    last_matched_idx = i
                    traits[c_matched] = max(traits.get(c_matched, 0), c_count)
                else:
                    misses += 1
                    if misses >= 2:
                        break
                continue
            name_crop = panel.crop((0, y0, pw, y0 + 25))
            if float(np.asarray(name_crop.convert("L")).std()) < TRAIT_SLOT_MIN_STD:
                self._trait_row_cache[i] = (rsig, None, None)
                misses += 1
                if misses >= 2:
                    break
                continue
            ocr_input = _boost_if_dim(name_crop) if self._ocr_fn is None else name_crop
            memo_tr = self._ocr_memo.get("trait", name_crop) if self._ocr_fn is None else None
            if memo_tr is not None:
                raw, details = memo_tr[0], memo_tr[1]
            else:
                try:
                    raw, details, _ms = self._run_ocr_detailed(ocr_input)
                except Exception:
                    misses += 1
                    if misses >= 2:
                        break
                    continue
                if self._ocr_fn is None and raw.strip():
                    self._ocr_memo.put("trait", name_crop, raw, details, min_conf=0.85)
            if details:
                confs = [
                    float(d["confidence"])
                    for d in details
                    if isinstance(d, dict) and d.get("confidence") is not None
                ]
                if confs and max(confs) < 0.45:
                    self._trait_row_cache[i] = (rsig, None, None)
                    misses += 1
                    if misses >= 2:
                        break
                    continue
            matched, count = parse_trait_slot_text(raw, self.store)
            if not matched:
                self._trait_row_cache[i] = (rsig, None, None)
                misses += 1
                if misses >= 2:
                    break
                continue
            misses = 0
            last_matched_idx = i
            if count is None:
                # Inactive trait: read sub-line ("1/2", "2/3") for unit count.
                sub_crop = panel.crop((0, y0 + 22, min(pw, 65), y0 + 44))
                sub_in = _boost_if_dim(sub_crop) if self._ocr_fn is None else sub_crop
                try:
                    sub_raw, _sub_det, _sub_ms = self._run_ocr_detailed(sub_in)
                except Exception:
                    sub_raw = ""
                m_cnt = re.search(r"(\d+)", sub_raw or "")
                parsed_cnt = int(m_cnt.group(1)) if m_cnt else 1
                count = parsed_cnt if 1 <= parsed_cnt <= 12 else 1
            self._trait_row_cache[i] = (rsig, matched, count)
            traits[matched] = max(traits.get(matched, 0), count)

        self._last_trait_hash = panel_sig
        self._last_trait_active_rows = max(0, last_matched_idx + 1)
        self._last_traits_result = dict(traits)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return traits, elapsed_ms

    def capture_and_read(
        self,
        frame: Image.Image | None = None,
        *,
        skip_augments: bool = False,
    ) -> HudSnapshot:
        """Capture regions once and parse them into a HudSnapshot.

        With ``frame`` (v1.4.1 --capture), every region is cropped from that
        exact full screenshot; without it, regions are grabbed via mss as
        before. Read-only either way."""
        from contextlib import nullcontext

        total_started = time.perf_counter()
        if frame is None:
            import mss  # type: ignore

            ctx = getattr(mss, "MSS", mss.mss)()
        else:
            ctx = nullcontext(None)
        snap = HudSnapshot()
        snap.shop_slots = [{
            "slot": i, "ocr_raw": "", "name": None, "cost": None,
            "template": None, "grayed": None, "grayed_metric": None,
            "grayed_ratio": None, "variant": None,
        } for i in range(5)]
        with ctx as sct:
            # 1. HUD numbers (skipped with a log note when not configured).
            # P1-2: one bad region's OCR error must not discard the whole
            # snapshot (and the already-read numbers) — catch per region.
            ocr_ms = 0.0

            dyn_hp_found = False

            def _capture_dynamic_hp() -> Image.Image | None:
                """Track the player's moving gold-ring HP badge on the right
                scoreboard; fall back to static regions['hp'] when not found."""
                nonlocal dyn_hp_found
                try:
                    if frame is not None:
                        dyn = detect_player_hp_rect(frame)
                    else:
                        rx, ry, rw, rh = _SCOREBOARD_RING_RECT
                        raw_ring = sct.grab({"left": rx, "top": ry, "width": rw, "height": rh})
                        ring_img = Image.frombytes("RGB", raw_ring.size, raw_ring.rgb)
                        dyn = detect_player_hp_rect(ring_img, is_ring_strip=True)
                    if dyn is not None:
                        dyn_hp_found = True
                        dx, dy, dw, dh = dyn
                        if frame is not None:
                            img_hp = frame.crop((dx, dy, dx + dw, dy + dh)).convert("RGB")
                        else:
                            raw_hp = sct.grab({"left": dx, "top": dy, "width": dw, "height": dh})
                            img_hp = Image.frombytes("RGB", raw_hp.size, raw_hp.rgb)
                        if self.debug_dir:
                            self._save_debug("hp", img_hp)
                        return img_hp
                except Exception:
                    pass
                return self._capture_region(sct, "hp", frame=frame)

            def read_number(name: str) -> str:
                nonlocal ocr_ms
                if name == "hp" and self._region_configured("hp"):
                    img = _capture_dynamic_hp()
                else:
                    img = self._capture_region(sct, name, frame=frame)
                if img is None:
                    snap.raw_log.append(f"{name}: region <=10x10 — chưa cấu hình, bỏ qua.")
                    snap.ocr_details[name] = None
                    return ""
                # Fast-path unchanged HUD pixel cache (`same_pixels`, ~0.04 ms) +
                # InMemoryOcrMemo (real OCR only). Pixel-exact comparison avoids
                # coarse 8x4 hash collisions like '2-3' vs '3-2' or 'Cấp 4' vs 'Cấp 5'.
                hud_arr = None
                if self._ocr_fn is None and name in ("stage", "level", "xp", "hp", "gold"):
                    import numpy as _np_hud

                    hud_arr = _np_hud.asarray(img.convert("RGB"), dtype=_np_hud.uint8)
                    hc = self._hud_region_cache.get(name)
                    if hc is not None and hc[1] and same_pixels(hud_arr, hc[0]):
                        snap.raw_texts[name] = hc[1]
                        snap.ocr_details[name] = hc[2]
                        return hc[1]
                    memo_hud = self._ocr_memo.get(name, img)
                    if memo_hud is not None:
                        snap.raw_texts[name] = memo_hud[0]
                        snap.ocr_details[name] = memo_hud[1]
                        self._hud_region_cache[name] = (hud_arr.copy(), memo_hud[0], memo_hud[1])
                        return memo_hud[0]
                try:
                    if name == "gold" and self.preprocess and self._ocr_fn is None:
                        gold_img = preprocess_gold_digits(img)
                        raw, details, elapsed_ms = self._run_ocr_detailed(gold_img, otsu=False)
                        if details:
                            confs = [
                                float(d["confidence"])
                                for d in details
                                if isinstance(d, dict) and d.get("confidence") is not None
                            ]
                            if confs and max(confs) < 0.50:
                                raw = ""
                    else:
                        raw, details, elapsed_ms = self._run_ocr_detailed(img)
                    ocr_ms += elapsed_ms
                    snap.raw_texts[name] = raw
                    snap.ocr_details[name] = details
                    if hud_arr is not None and raw:
                        self._hud_region_cache[name] = (hud_arr.copy(), raw, details)
                        self._ocr_memo.put(name, img, raw, details, min_conf=0.88)
                    return raw
                except Exception as ex:  # noqa: BLE001 - per-region guard, see P1-2
                    snap.raw_texts[name] = ""
                    snap.ocr_details[name] = None
                    snap.raw_log.append(f"{name}: OCR lỗi ({ex}) — bỏ qua số này.")
                    return ""

            snap.gold = parse_single_int(read_number("gold"), 0, 999)
            snap.level = parse_single_int(read_number("level"), 1, 11)
            snap.xp, snap.xp_max = parse_pair(read_number("xp"), 0, 200, 1, 200)
            snap.hp = parse_single_int(read_number("hp"), 0, 100)
            st, rd = parse_stage(read_number("stage"))
            snap.stage = f"{st}-{rd}" if (st is not None and rd is not None) else None
            # v1.6.3 live-match fix: right-clicking a champion opens the Champion
            # Inspector panel directly over the right-hand HP scoreboard. Keep
            # the last valid HP ONLY within the exact same stage when the gold
            # scoreboard ring is temporarily hidden (resets immediately on stage change).
            if self._ocr_fn is None:
                if snap.hp is not None and 1 <= snap.hp <= 100:
                    self._last_valid_hp = snap.hp
                    self._last_valid_hp_stage = snap.stage
                elif (
                    snap.hp is None
                    and not dyn_hp_found
                    and snap.stage is not None
                    and snap.stage == self._last_valid_hp_stage
                    and self._last_valid_hp is not None
                ):
                    snap.hp = self._last_valid_hp
                    snap.raw_log.append("hp: bảng điểm bị che (đang xem tướng) — giữ tạm HP cùng vòng.")

            # 2. 5 shop slots: capture all crops first, then OCR in parallel.
            # dHash keyframe (v1.3.1, Q5): reuse the last shop result only
            # when every slot is within the strict Hamming threshold AND the
            # checksums match, the hash has survived the debounce, and the
            # round/gold/level did not change since the last capture (a
            # round/gold/level change forces a full re-OCR even if the shop
            # hash barely moved — the shop could have refreshed under us).
            shop_crops: list[Image.Image | None] = []
            for name in SHOP_REGIONS:
                img = self._capture_region(sct, name, frame=frame)
                if img is None:
                    snap.raw_log.append(f"{name}: region <=10x10 — chưa cấu hình, bỏ qua.")
                shop_crops.append(img)
            shop_hash = tuple(
                dhash_image(c) if c is not None else (0, (0, 0)) for c in shop_crops
            )
            hud_changed = any(
                old is not None and new is not None and old != new
                for old, new in (
                    (self._last_hud["stage"], snap.stage),
                    (self._last_hud["gold"], snap.gold),
                    (self._last_hud["level"], snap.level),
                )
            )
            # Review round (P2-2): None means "unread", not "changed" — a
            # flaky gold/stage read used to force a full re-OCR on every
            # capture (None != 44, then 44 != None), defeating the keyframe
            # skip permanently. Only a change between two real values counts.
            hash_same = (
                self._last_shop_hash is not None
                and len(shop_hash) == len(self._last_shop_hash)
                and all(dhash_same(a, b) for a, b in zip(shop_hash, self._last_shop_hash))
            )
            if hash_same and not hud_changed and self._last_shop_result:
                snap.shop = list(self._last_shop_result)
                if self._last_shop_slots is not None:
                    snap.shop_slots = [dict(x) for x in self._last_shop_slots]
                for slot in snap.shop_slots:
                    snap.ocr_details[f"shop_{int(slot.get('slot', 0)) + 1}"] = (
                        slot.get("ocr_details")
                    )
                snap.timings_ms["template_ms"] = 0.0
                snap.raw_log.append("shop không đổi (dHash) — dùng lại kết quả OCR trước.")
            else:
                if hud_changed and hash_same:
                    snap.raw_log.append(
                        "vòng/vàng/cấp đổi — OCR lại shop dù dHash gần như không đổi."
                    )
                # Debounce the baseline: a changed hash must repeat in
                # DHASH_DEBOUNCE_CAPTURES consecutive captures before it is
                # trusted; the first-ever baseline is set immediately (there
                # is no prior state to protect).
                # v1.6.3 critical fix: keep `_last_shop_result` strictly paired
                # with `_last_shop_hash` (`baseline_aligned == True`). Otherwise
                # a 1-frame Sell Bar while dragging a unit overwrote
                # `_last_shop_result = []` while `_last_shop_hash` stayed on the
                # open shop, poisoning the next open-shop frame with `[]`!
                baseline_aligned = bool(hash_same)
                if self._last_shop_hash is None:
                    self._last_shop_hash = shop_hash
                    self._pending_shop_hash = None
                    self._pending_shop_count = 0
                    baseline_aligned = True
                elif hash_same:
                    self._pending_shop_hash = None
                    self._pending_shop_count = 0
                    baseline_aligned = True
                elif (
                    self._pending_shop_hash is not None
                    and len(shop_hash) == len(self._pending_shop_hash)
                    and all(dhash_same(a, b) for a, b in zip(shop_hash, self._pending_shop_hash))
                ):
                    self._pending_shop_count += 1
                    if self._pending_shop_count >= DHASH_DEBOUNCE_CAPTURES:
                        self._last_shop_hash = shop_hash
                        self._pending_shop_hash = None
                        self._pending_shop_count = 0
                        baseline_aligned = True
                else:
                    self._pending_shop_hash = shop_hash
                    self._pending_shop_count = 1
                shop_errors: list[str] = []
                self._last_shop_ocr_ms = 0.0
                snap.shop = self._read_shop_slots(
                    shop_crops, errors=shop_errors, details=snap.shop_slots, shop_hashes=shop_hash
                )
                ocr_ms += float(getattr(self, "_last_shop_ocr_ms", 0.0) or 0.0)
                for slot in snap.shop_slots:
                    snap.ocr_details[f"shop_{int(slot.get('slot', 0)) + 1}"] = (
                        slot.get("ocr_details")
                    )
                snap.raw_log.extend(shop_errors)
                if self.calibrate_mode or (
                    self.templates is not None
                    and getattr(self.templates, "available", False)
                ):
                    art_crops: list[Image.Image | None] = []
                    for name in SHOP_ART_REGIONS:
                        img = self._capture_region(sct, name, frame=frame)
                        if img is None:
                            snap.raw_log.append(
                                f"{name}: region <=10x10 — chưa cấu hình, bỏ qua."
                            )
                        art_crops.append(img)
                    self._enrich_shop_templates(snap, art_crops)
                snap.timings_ms.setdefault("template_ms", 0.0)
                if baseline_aligned:
                    self._last_shop_result = list(snap.shop)
                    self._last_shop_slots = [dict(x) for x in snap.shop_slots]
            # Preserve last known non-None HUD values across a single flaky
            # None read (e.g. gold 44 -> None -> 40 still detects 44 != 40).
            if snap.stage is not None:
                self._last_hud["stage"] = snap.stage
            if snap.gold is not None:
                self._last_hud["gold"] = snap.gold
            if snap.level is not None:
                self._last_hud["level"] = snap.level

            # 3. Augments: read whenever the stage is an augment stage,
            # regardless of shop state (P2-13). The old code skipped this
            # when a (possibly stale, dHash-reused) shop was non-empty, so
            # an augment round could pass with no augment read at all.
            # v1.3.1 review round (P1-4): in --calibrate mode the three
            # augment crops are ALSO captured on non-augment stages, so the
            # user can measure the rects from debug_crops/ without waiting
            # for a 2-1/3-2/4-2 window. On a non-augment stage the cards are
            # not on screen, so only the crop is saved (no OCR/match — the
            # slots are placeholders and a raw_log note says to re-run
            # --calibrate during an augment round to check the text).
            if (not skip_augments and snap.stage in ("2-1", "3-2", "4-2")) or self.calibrate_mode:
                for i, name in enumerate(AUGMENT_REGIONS, 1):
                    # One entry per slot, in screen order — even for slots
                    # that were not recognised (placeholder {"apiName": ""}).
                    # v1.3.1 (Q8): the partial-fallback path needs to know
                    # WHICH slot is unknown, so the pick index still points
                    # at the right on-screen augment.
                    img = self._capture_region(sct, name, frame=frame)
                    if img is None:
                        snap.raw_log.append(f"{name}: region <=10x10 — chưa cấu hình, bỏ qua.")
                        snap.ocr_details[name] = None
                        snap.augments.append({"apiName": "", "name_en": "?", "name_vi": "?", "desc": ""})
                        continue
                    if self.calibrate_mode and snap.stage not in ("2-1", "3-2", "4-2"):
                        snap.ocr_details[name] = None
                        snap.augments.append({"apiName": "", "name_en": "?", "name_vi": "?", "desc": ""})
                        snap.raw_log.append(
                            f"{name}: không phải vòng lõi — chỉ lưu ảnh để đo tọa độ, "
                            "chạy lại --calibrate ở 2-1/3-2/4-2 để kiểm tra chữ lõi."
                        )
                        continue
                    try:
                        aug_in = img
                        if self._ocr_fn is None:
                            import numpy as _np_aug
                            _ag = _np_aug.asarray(img.convert("L"), dtype=_np_aug.float32)
                            _amx = float(_ag.max()) if _ag.size else 0.0
                            _amn = float(_ag.min()) if _ag.size else 0.0
                            if 15.0 < _amx < 130.0 and (_amx - _amn) >= 15.0:
                                _asc = _np_aug.clip((_ag - _amn) * (255.0 / (_amx - _amn)), 0.0, 255.0).astype(_np_aug.uint8)
                                aug_in = Image.fromarray(_asc, mode="L").convert("RGB")
                        raw, details, elapsed_ms = self._run_ocr_detailed(aug_in)
                        ocr_ms += elapsed_ms
                        snap.raw_texts[name] = raw
                        snap.ocr_details[name] = details
                    except Exception as ex:  # noqa: BLE001 - per-region guard, see P1-2
                        snap.raw_texts[name] = ""
                        snap.ocr_details[name] = None
                        snap.raw_log.append(f"{name}: OCR lỗi ({ex}) — bỏ qua.")
                        snap.augments.append({"apiName": "", "name_en": "?", "name_vi": "?", "desc": ""})
                        continue
                    aug = fuzzy_match_augment(raw, self.store)
                    # Lazy Variant-2 accuracy rescue (iWorkers inverted contrast stretch)
                    # ONLY when OTSU missed an augment name on real OCR (e.g. prismatic glow/thin diacritics).
                    if aug is None and self._ocr_fn is None:
                        try:
                            v2_aug = preprocess_inverted_contrast(img)
                            raw2, det2, ms2 = self._run_ocr_detailed(v2_aug, otsu=False)
                            ocr_ms += ms2
                            aug2 = fuzzy_match_augment(raw2, self.store)
                            if aug2 is not None:
                                aug = aug2
                                raw = raw2
                                snap.raw_texts[name] = raw2
                                snap.ocr_details[name] = det2
                        except Exception:
                            pass
                    if aug:
                        snap.augments.append(aug)
                    else:
                        if raw.strip():
                            snap.raw_log.append(
                                f"{name}: đọc được nhưng không nhận diện — kiểm tra rect: '{raw.strip()}'"
                            )
                        snap.augments.append({"apiName": "", "name_en": "?", "name_vi": "?", "desc": ""})
            # 4. Left Trait Panel (active + inactive synergies on board).
            # Works on both shop rounds and dimmed 2-1/3-2/4-2 augment screens.
            traits, traits_ms = self._read_traits(sct, frame=frame)
            snap.traits = traits
            snap.timings_ms["traits_ms"] = round(traits_ms, 3)
            ocr_ms += traits_ms

            # 5. Left Item Bench (v1.6.5 Set 19 icon recognition, cached by pixel
            # equality on the tiny 46x536 strip -> <0.15 ms when unchanged, ~6 ms on change).
            bench_ms = 0.0
            if self.item_bench is not None and getattr(self.item_bench, "available", False):
                tb0 = time.perf_counter()
                try:
                    import numpy as _np_ib
                    from .item_bench import item_bench_strip_rect

                    f_size = frame.size if frame is not None else (1920, 1080)
                    sx0, sy0, sx1, sy1 = item_bench_strip_rect(f_size, self.regions)
                    if frame is not None:
                        if sx1 <= frame.width and sy1 <= frame.height:
                            strip_im = frame.crop((sx0, sy0, sx1, sy1)).convert("RGB")
                        else:
                            strip_im = None
                    elif sct is not None:
                        raw_ib = sct.grab({"left": sx0, "top": sy0, "width": sx1 - sx0, "height": sy1 - sy0})
                        strip_im = Image.frombytes("RGB", raw_ib.size, raw_ib.rgb)
                    else:
                        strip_im = None
                    if strip_im is not None:
                        cur_arr = _np_ib.asarray(strip_im, dtype=_np_ib.uint8)
                        if (
                            self._last_bench_arr is not None
                            and same_pixels(cur_arr, self._last_bench_arr)
                        ):
                            snap.bench_items = [dict(x) for x in self._last_bench_items]
                        else:
                            items_found = self.item_bench.read_item_bench(
                                strip_im,
                                regions=self.regions,
                                strip_origin=(sx0, sy0),
                                frame_size=f_size,
                            )
                            self._last_bench_arr = cur_arr.copy()
                            self._last_bench_items = [dict(x) for x in items_found]
                            snap.bench_items = items_found
                except Exception:
                    snap.bench_items = []
                bench_ms = (time.perf_counter() - tb0) * 1000.0
            snap.timings_ms["bench_ms"] = round(bench_ms, 3)

            # 6. Top progress bar + Damage Meter + enemy HP bar combat-phase check for 28-hex auto-hide.
            try:
                if frame is not None:
                    snap.in_combat = detect_combat_phase(frame, is_bar_strip=False)
                elif sct is not None and self._ocr_fn is None:
                    bx, by, bw, bh = _COMBAT_BAR_RECT
                    raw_cb = sct.grab({"left": bx, "top": by, "width": bw, "height": bh})
                    cb_im = Image.frombytes("RGB", raw_cb.size, raw_cb.rgb)
                    dx, dy, dw, dh = _DAMAGE_METER_RECT
                    raw_dm = sct.grab({"left": dx, "top": dy, "width": dw, "height": dh})
                    dm_im = Image.frombytes("RGB", raw_dm.size, raw_dm.rgb)
                    ax, ay, aw, ah = _ARENA_COMBAT_RECT
                    raw_ar = sct.grab({"left": ax, "top": ay, "width": aw, "height": ah})
                    ar_im = Image.frombytes("RGB", raw_ar.size, raw_ar.rgb)
                    snap.in_combat = detect_combat_phase(
                        cb_im, is_bar_strip=True, dm_strip=dm_im, arena_strip=ar_im
                    )
            except Exception:
                snap.in_combat = False
        snap.timings_ms["ocr_ms"] = round(ocr_ms, 3)
        snap.timings_ms.setdefault("template_ms", 0.0)
        snap.timings_ms["template_ms"] = round(
            float(snap.timings_ms.get("template_ms") or 0.0), 3
        )
        snap.timings_ms["total_ms"] = round(
            (time.perf_counter() - total_started) * 1000.0, 3
        )
        return snap


# -- regions_reference.json + --calibrate comparison (v1.3) --------------------
def load_regions_reference(path: str | None = None) -> dict[str, Any]:
    """Load regions_reference.json (sits next to this package in build-v1.3)."""
    if path is None:
        path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "regions_reference.json",
        )
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def format_calibration_table(
    coach_regions: dict[str, list[int]], reference: dict[str, Any] | None = None
) -> str:
    """Comparison table: coach region vs each reference source, marking
    agreements and disagreements. Never overwrites coach regions — the table
    exists so --calibrate on the real PC can resolve the disagreements."""
    if reference is None:
        try:
            reference = load_regions_reference()
        except (OSError, ValueError):
            return "regions_reference.json không đọc được — bỏ qua bảng đối chiếu."
    lines = ["=== Đối chiếu tọa độ (coach vs các nguồn tham khảo, 1920x1080) ==="]
    regions_ref = reference.get("regions", {})
    for name, entry in regions_ref.items():
        coach = coach_regions.get(name)
        coach_txt = f"coach {coach}" if coach else "coach: (không có)"
        lines.append(f"\n{name}: {coach_txt}  — {entry.get('note', '')}")
        for src, ref in (entry.get("references") or {}).items():
            rect = ref.get("rect")
            status = ref.get("status", "")
            src_note = ref.get("note", "")
            agree = ""
            if coach and rect and len(rect) == 4 and len(coach) == 4:
                dx = rect[0] - coach[0]
                dy = rect[1] - coach[1]
                if dx == 0 and dy == 0:
                    agree = "KHỚP"
                else:
                    agree = f"lệch dx={dx:+d} dy={dy:+d}"
            lines.append(f"  - {src}: {rect} [{status}] {agree} {src_note}".rstrip())
            # P2-7: next to each disagreement, print the candidate rect to
            # try (e.g. the JinChanChanTool current-template shop x), so the
            # user measures against a concrete proposal instead of guessing
            # new [x, y, w, h] numbers by eye from the debug crops.
            if agree.startswith("lệch") and rect:
                lines.append(
                    f"    → ứng viên thử: {rect} (từ {src}) — chỉ thử sau khi "
                    "xem debug_crops/ xác nhận tên bị cắt/lệch đúng hướng đó."
                )
    lines.append(
        "\nKiểm tra trước khi chỉnh số: màn hình phải là 1920x1080 và Windows "
        "Display scaling phải là 100% — nếu khác, mọi tọa độ đều lệch và bảng "
        "trên không còn ý nghĩa (xem cảnh báo kích thước màn hình khi chạy "
        "--calibrate). Coach không tự đo được scaling, người dùng tự xác nhận."
    )
    lines.append(
        "\nQuy tắc: KHÔNG tự đè tọa độ coach bằng số tham khảo. Chạy --calibrate "
        "trên máy thật, xem debug_crops/, rồi chỉnh config_regions.json."
    )
    return "\n".join(lines)
