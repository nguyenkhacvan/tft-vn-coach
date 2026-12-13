#!/usr/bin/env python3
"""Entry point for TFT VN AI Coach (read-only MetaTFT + LLM_TFT overlay)."""
from __future__ import annotations

import argparse
import inspect
import json
import os
import sys
import time
from pathlib import Path

from tft_vn_coach.capture import (
    CaptureSession,
    _windows_dpi_scale,
    has_tft_game_window,
    mss_frame_provider,
    win32_foreground_info,
)
from tft_vn_coach.coach import (
    DEFAULT_SERVER,
    CompPinManager,
    HybridTFTCoach,
    compute_state_hash,
    evaluate_pivot_warnings,
)
from tft_vn_coach.item_bench import BASE_CRAFT_COMPONENTS_EN, ItemBenchLibrary
from tft_vn_coach.metatft import MetaTFTStore
from tft_vn_coach.overlay import format_advice_text, format_v15_overlay, run_overlay
from tft_vn_coach.overlay_v16 import run_v16_overlay
from tft_vn_coach.templates import TemplateLibrary
from tft_vn_coach.vision import (
    HudSnapshot,
    ScreenVisionReader,
    _ARENA_COMBAT_RECT,
    _COMBAT_BAR_RECT,
    _DAMAGE_METER_RECT,
    detect_combat_phase,
    format_calibration_table,
)
from tft_vn_coach.watcher import (
    GameExitMonitor,
    MssRoiGrabber,
    SettleWindowWatcher,
    detect_shop_or_augment_ui,
    detect_shop_ui,
)

# v1.3.1 review round (P2-6): cache/config/debug paths resolve against this
# file's directory, NOT the working directory — running `python C:\path\main.py`
# from elsewhere used to split cache/config into two locations.
BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "data" / "cache"
TEMPLATES_DIR = BASE_DIR / "data" / "templates"
CONFIG_PATH = BASE_DIR / "config_regions.json"
LAYOUT_PATH = BASE_DIR / "overlay_layout.json"
DEBUG_DIR = BASE_DIR / "debug_crops"
LOCK_PATH = BASE_DIR / "data" / ".coach.lock"


class _SingleInstanceLockError:
    """Returned by acquire_single_instance_lock when the lock could NOT be
    created for a reason other than another instance holding it (e.g. a
    read-only data dir). Distinct from None (held by another instance) so
    main can print an accurate message instead of claiming the coach is
    already running. Carries the underlying reason as text."""

    def __init__(self, reason: str) -> None:
        self.reason = reason


def _ensure_utf8_stdio() -> None:
    """Reconfigure stdout/stderr to UTF-8 on Windows so redirected Vietnamese
    output (e.g. run.bat's `2>> coach_error.log`) never raises
    UnicodeEncodeError under a legacy cp1252 console codepage."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


_ensure_utf8_stdio()


def acquire_single_instance_lock(path: Path | None = None) -> object | None:
    """Single-instance guard (v1.3.1 review round, P2-10).

    Two launches used to mean two overlays + two hotkey registrations, both
    answering F9. A lock file held for the process lifetime (fcntl on POSIX,
    msvcrt on Windows) makes the second launch exit with a clear message
    instead. Returns the lock handle to keep alive, None when another
    instance already holds it, or a _SingleInstanceLockError when the lock
    file itself could not be created (round-4 fix, P2-9: e.g. an unwritable
    data dir — previously misreported as "already running"). Never raises.
    `path` is injectable for tests.
    """
    lock_path = LOCK_PATH if path is None else Path(path)
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        # Use "a+" (never "w"): truncating a byte-locked file on Windows fails
        # inside open() before msvcrt.locking runs and would be misclassified as
        # a lock-creation error instead of "already running".
        fh = open(lock_path, "a+", encoding="utf-8")
        try:
            fh.seek(0)
            if os.name == "nt":
                import msvcrt  # type: ignore

                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl  # type: ignore

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return None
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        return fh
    except Exception as ex:
        return _SingleInstanceLockError(str(ex) or ex.__class__.__name__)


def _single_instance_lock_message(lock: object | None) -> str | None:
    """stderr text for a failed single-instance lock, or None when `lock`
    is a live handle. Distinguishes 'another instance holds it' (None)
    from 'the lock file could not be created' (error object with reason)
    — the old code printed the already-running message for both
    (round-4 fix, P2-9)."""
    if lock is None:
        return (
            "Coach đã chạy rồi (đang mở ở cửa sổ khác) — đóng cửa sổ kia trước "
            "rồi chạy lại."
        )
    if isinstance(lock, _SingleInstanceLockError):
        return (
            f"Không tạo được khóa phiên đơn ({lock.reason}) — kiểm tra quyền "
            f"ghi thư mục {LOCK_PATH.parent} rồi chạy lại."
        )
    return None


def _format_prefetch_line(n) -> str:
    """Prefetch summary line (v1.3.1 fix round 4, P2-6).

    Comps that already had a frontline before this call count in .warmed
    but in neither split — append how many were already warm so the line
    never implies they were downloaded or read from cache in this run.
    `.already` is added to PrefetchResult by agent D; getattr keeps this
    working if that change has not landed yet (then the old sentence is
    printed unchanged). When fetched + from_cache == 0 and already > 0
    the counts are literally 0, so no download/cache read is claimed.
    """
    already = getattr(n, "already", 0) or 0
    # Round-5 fix (P2-7, PC): the old sentence ("tổng N đội hình top có
    # frontline") over-claimed — prefetch only warms cache files; the
    # frontline is assigned later by enrich_comp_with_details.
    line = (
        f"[MetaTFT] Vị trí hàng trước: {n.from_cache} đội hình đọc từ cache, "
        f"{n.fetched} tải mới — tổng {n.warmed} đội hình top đã có dữ liệu hàng trước trong cache."
    )
    if already > 0:
        line += f" (+ {already} đã có sẵn)"
    return line


def ocr_status_line(
    snap: HudSnapshot,
    augment_mode: bool = False,
    recognised_augments: int = 0,
) -> str:
    """One short OCR-status line for the overlay (P2-11): the first raw_log
    note when there is one (e.g. a region not configured, or a slot OCR
    failure), else how many shop (or augment) slots and board traits were read."""
    if snap.raw_log:
        return snap.raw_log[0]
    traits_suffix = f" · Tộc/hệ: {len(snap.traits)}" if getattr(snap, "traits", None) else ""
    if augment_mode:
        return f"Lõi đọc được {recognised_augments}/3 ô{traits_suffix}"
    return f"Shop đọc được {len(snap.shop)}/5 ô{traits_suffix}"


PARTIAL_AUGMENT_LABEL = (
    "Chỉ nhận diện được 2/3 lõi — ô thứ 3 chưa rõ, tự đối chiếu thêm trên màn hình."
)


def sanity_check_snapshot(snap: HudSnapshot, store: MetaTFTStore) -> list[str]:
    """OCR sanity checks before any OCR value is used in reasoning (v1.3.1,
    Q15 + review round P2-3/P2-5). Returns warnings; never raises. Shop/augment
    names are already fuzzy-matched to valid lists by the vision layer, so
    this checks the numeric ranges and drops anything that is not a known unit.

    A value that fails its check is SANITISED, not just warned about: bad
    gold/level/stage become None (treated as unknown downstream) and unknown
    shop names are removed from the snapshot, so a misread number can never
    authorise buys/level the player cannot afford. The level/stage checks
    are defence-in-depth — the vision parsers already clamp those ranges, so
    they should never fire on real OCR output; they exist for snapshots built
    by other paths.
    """
    warns: list[str] = []
    if snap.gold is None:
        warns.append("Vàng chưa đọc được — gợi ý dùng vàng mặc định 0.")
    elif snap.gold > 300:
        warns.append(f"Vàng đọc được {snap.gold}v — bất thường, có thể OCR sai (đã bỏ, coi như chưa đọc được).")
        snap.gold = None
    if snap.level is None:
        warns.append("Cấp chưa đọc được — gợi ý dùng cấp mặc định 1.")
    elif not 1 <= snap.level <= 11:
        warns.append(f"Cấp đọc được {snap.level} — ngoài khoảng 1–11, có thể OCR sai (đã bỏ).")
        snap.level = None
    if snap.hp is not None and (isinstance(snap.hp, bool) or not 1 <= snap.hp <= 100):
        warns.append(f"Máu đọc được {snap.hp} — ngoài khoảng 1–100, có thể OCR sai (đã bỏ).")
        snap.hp = None
    if snap.stage is not None:
        import re as _re

        if not _re.match(r"^[1-9]-[1-9]$", snap.stage):
            warns.append(f"Vòng đọc được '{snap.stage}' — sai định dạng (kỳ vọng dạng 4-2, đã bỏ).")
            snap.stage = None
    unknown = [s for s in snap.shop if not store.is_shop_unit(s.get("name", ""))]
    for s in unknown:
        warns.append(f"Shop có tên lạ '{s.get('name')}' — bỏ khỏi gợi ý.")
    if unknown:
        snap.shop = [s for s in snap.shop if store.is_shop_unit(s.get("name", ""))]
    return warns


def advice_for_snapshot(coach: HybridTFTCoach, snap: HudSnapshot) -> dict:
    """Decide what advice one snapshot produces (P1-5 wiring, testable).

    Augment rounds first: when the stage is 2-1/3-2/4-2 and all 3 augments
    were read AND recognised, show the augment pick INSTEAD of round advice
    — during the augment screen there is no shop to advise on, and the
    augment choice is the only decision that matters in that ~30 s window.
    v1.3.1 (Q8): with exactly 2/3 recognised, still show the pick among the
    two known augments, labelled clearly — the player gets the pick among
    the two known augments instead of nothing. Below 2/3 there is no augment
    advice (general round advice only — never guess augment names).
    The augment gate (once per stage) means a repeated F9 in the same stage
    falls through to normal round advice. Every other snapshot gets
    advise_round as before. The one-line OCR status (P2-11) is attached to
    either kind of advice.

    v1.3.1 fix round 3 (P1, PC): the sanity check MUST run BEFORE the
    `state` dict is built — sanity_check_snapshot mutates `snap` (bad gold
    becomes None, unknown shop names are dropped), and a state built from
    the raw snapshot would already contain the bad values (e.g. gold=500
    authorising a 5g buy) even though the warning was printed.
    """
    sanity = sanity_check_snapshot(snap, coach.store)
    status = ocr_status_line(snap)
    state = {
        "stage": snap.stage or "?",
        "level": snap.level or 1,
        "xp": snap.xp,
        "xp_max": snap.xp_max,
        "gold": snap.gold or 0,
        "hp": snap.hp or 100,
        "board_max": snap.level or 1,
        "board": [],
        "bench": [],
        "waiting_items": [],
        "shop": [s for s in snap.shop if coach.store.is_shop_unit(s.get("name", ""))],
        "active_traits": dict(getattr(snap, "traits", None) or {}),
    }
    if snap.stage in HybridTFTCoach.AUGMENT_STAGES:
        recognised = [a for a in snap.augments if a.get("apiName")]
        # On the augment selection screen, the bottom shop/gold/level bar is
        # hidden by Riot's UI, so missing gold/level warnings are noise here.
        aug_sanity = [
            w for w in sanity
            if not (w.startswith("Vàng chưa đọc được") or w.startswith("Cấp chưa đọc được"))
        ]
        aug_status = ocr_status_line(snap, augment_mode=True, recognised_augments=len(recognised))
        if len(recognised) == 3:
            comp = coach.store.match_best_comp([], active_traits=getattr(snap, "traits", None))
            picked = coach.advise_augment(snap.stage, snap.augments, comp)
            if picked is not None:
                aug_eval = coach.evaluate_augments_v15(snap.augments, comp)
                return {
                    "mode": "augment_pick",
                    "stage": snap.stage,
                    "comp": comp.name if comp else "",
                    "comp_avg": comp.avg_place if comp else None,
                    "augments": snap.augments,
                    "pick": aug_eval["pick"],
                    "augment_tier": aug_eval["tier"],
                    "augment_matches": aug_eval["matched_slots"],
                    "augment_slot_tiers": aug_eval.get("slot_tiers") or {},
                    "augment_tier_author": aug_eval.get("tier_author") or "",
                    "prompt": picked["prompt"],
                    "evidence": coach.store.evidence_summary(),
                    "warnings": aug_sanity,
                    "ocr_status": aug_status,
                    "xp": snap.xp,
                    "xp_max": snap.xp_max,
                    "gold": snap.gold,
                    "gold_known": isinstance(snap.gold, int) and not isinstance(snap.gold, bool),
                    "hp": snap.hp,
                    "level": snap.level,
                    "active_traits": dict(getattr(snap, "traits", None) or {}),
                    "bench_items": list(getattr(snap, "bench_items", None) or []),
                    "in_combat": bool(getattr(snap, "in_combat", False)),
                }
        elif len(recognised) == 2:
            comp = coach.store.match_best_comp([], active_traits=getattr(snap, "traits", None))
            # Display slots in screen order; the unknown slot is a "?"
            # placeholder that choose_augment never picks.
            display = list(snap.augments[:3])
            while len(display) < 3:
                display.append({"apiName": "", "name_en": "?", "name_vi": "?", "desc": ""})
            for i, a in enumerate(display):
                if not a.get("apiName"):
                    display[i] = {"apiName": "", "name_en": "?", "name_vi": "?", "desc": ""}
            partial = coach.advise_augment_partial(snap.stage, display, comp)
            if partial is not None:
                aug_eval = coach.evaluate_augments_v15(display, comp)
                return {
                    "mode": "augment_pick",
                    "stage": snap.stage,
                    "comp": comp.name if comp else "",
                    "comp_avg": comp.avg_place if comp else None,
                    "augments": display,
                    "pick": aug_eval["pick"],
                    "augment_tier": aug_eval["tier"],
                    "augment_matches": aug_eval["matched_slots"],
                    "augment_slot_tiers": aug_eval.get("slot_tiers") or {},
                    "augment_tier_author": aug_eval.get("tier_author") or "",
                    "prompt": partial["prompt"],
                    "evidence": coach.store.evidence_summary(),
                    "warnings": aug_sanity + partial["warnings"],
                    "ocr_status": aug_status,
                }
    advice = coach.advise_round(state)
    advice["ocr_status"] = status
    advice["warnings"] = sanity + list(advice.get("warnings") or [])
    return advice


def advice_for_snapshot_v15(
    coach: HybridTFTCoach,
    snap: HudSnapshot,
    comp: Any = None,
    pinned: bool = False,
    pivot_warnings: list[str] | None = None,
    pre_sanity: list[str] | None = None,
    top_comps: list[Any] | None = None,
) -> dict:
    """v1.5 hot-path snapshot advisor (Spec §4.1–§4.3, §4.6).

    Purely deterministic (NO llama-server call on the hot path, target <0.5s
    including OCR). Runs `sanity_check_snapshot` before building state so bad
    OCR numbers can never authorise buys/rolls. Handles augment screens (3/3
    and partial 2/3) with real rarity metadata (never fabricated S/A/B/C).
    """
    sanity = list(pre_sanity) if pre_sanity is not None else sanity_check_snapshot(snap, coach.store)
    status = ocr_status_line(snap)
    state = {
        "stage": snap.stage or "?",
        "level": snap.level or 1,
        "xp": snap.xp,
        "xp_max": snap.xp_max,
        "gold": snap.gold,
        "hp": snap.hp,
        "board_max": snap.level or 1,
        "board": [],
        "bench": [],
        "waiting_items": [],
        "shop": [s for s in snap.shop if coach.store.is_shop_unit(s.get("name", ""))],
        "active_traits": dict(getattr(snap, "traits", None) or {}),
    }
    if snap.stage in HybridTFTCoach.AUGMENT_STAGES:
        recognised = [a for a in snap.augments if a.get("apiName")]
        aug_sanity = [
            w for w in sanity
            if not (w.startswith("Vàng chưa đọc được") or w.startswith("Cấp chưa đọc được"))
        ]
        aug_status = ocr_status_line(snap, augment_mode=True, recognised_augments=len(recognised))
        if len(recognised) == 3:
            use_comp = comp or coach.store.match_best_comp([], active_traits=getattr(snap, "traits", None))
            picked = coach.advise_augment(snap.stage, snap.augments, use_comp)
            # Live-match fix: if the player is still on the augment screen (shop
            # bar hidden, shop==[]) and rerolled an augment or re-triggered OCR in
            # the same stage, keep rendering the 2-tier augment screen instead of
            # overwriting it with a blank "chưa thấy shop (0/5)" fallback.
            if picked is None and not state["shop"]:
                picked = {"prompt": coach.render_augment_prompt(snap.stage, snap.augments, use_comp)}
            if picked is not None:
                aug_eval = coach.evaluate_augments_v15(snap.augments, use_comp, top_comps=top_comps)
                return {
                    "mode": "augment_pick",
                    "stage": snap.stage,
                    "comp": use_comp.name if use_comp else "",
                    "comp_avg": use_comp.avg_place if use_comp else None,
                    "augments": snap.augments,
                    "pick": aug_eval["pick"],
                    "augment_tier": aug_eval["tier"],
                    "augment_matches": aug_eval["matched_slots"],
                    "augment_slot_tiers": aug_eval.get("slot_tiers") or {},
                    "augment_tier_author": aug_eval.get("tier_author") or "",
                    "prompt": picked["prompt"],
                    "evidence": coach.store.evidence_summary(),
                    "warnings": aug_sanity,
                    "ocr_status": aug_status,
                    "xp": snap.xp,
                    "xp_max": snap.xp_max,
                    "gold": snap.gold,
                    "gold_known": isinstance(snap.gold, int) and not isinstance(snap.gold, bool),
                    "hp": snap.hp,
                    "level": snap.level,
                    "active_traits": dict(getattr(snap, "traits", None) or {}),
                    "bench_items": list(getattr(snap, "bench_items", None) or []),
                    "in_combat": bool(getattr(snap, "in_combat", False)),
                }
        elif len(recognised) == 2:
            use_comp = comp or coach.store.match_best_comp([], active_traits=getattr(snap, "traits", None))
            display = list(snap.augments[:3])
            while len(display) < 3:
                display.append({"apiName": "", "name_en": "?", "name_vi": "?", "desc": ""})
            for i, a in enumerate(display):
                if not a.get("apiName"):
                    display[i] = {"apiName": "", "name_en": "?", "name_vi": "?", "desc": ""}
            partial = coach.advise_augment_partial(snap.stage, display, use_comp)
            if partial is None and not state["shop"]:
                partial = {
                    "prompt": coach.render_augment_prompt(snap.stage, display, use_comp),
                    "warnings": ["Chỉ nhận diện được 2/3 lõi — ô thứ 3 chưa rõ, tự đối chiếu thêm trên màn hình."],
                }
            if partial is not None:
                aug_eval = coach.evaluate_augments_v15(display, use_comp, top_comps=top_comps)
                return {
                    "mode": "augment_pick",
                    "stage": snap.stage,
                    "comp": use_comp.name if use_comp else "",
                    "comp_avg": use_comp.avg_place if use_comp else None,
                    "augments": display,
                    "pick": aug_eval["pick"],
                    "augment_tier": aug_eval["tier"],
                    "augment_matches": aug_eval["matched_slots"],
                    "augment_slot_tiers": aug_eval.get("slot_tiers") or {},
                    "augment_tier_author": aug_eval.get("tier_author") or "",
                    "prompt": partial["prompt"],
                    "evidence": coach.store.evidence_summary(),
                    "warnings": aug_sanity + partial["warnings"],
                    "ocr_status": aug_status,
                    "xp": snap.xp,
                    "xp_max": snap.xp_max,
                    "gold": snap.gold,
                    "gold_known": isinstance(snap.gold, int) and not isinstance(snap.gold, bool),
                    "hp": snap.hp,
                    "level": snap.level,
                    "active_traits": dict(getattr(snap, "traits", None) or {}),
                    "bench_items": list(getattr(snap, "bench_items", None) or []),
                    "in_combat": bool(getattr(snap, "in_combat", False)),
                }
    adv = coach.advise_v15_fast(
        state,
        comp=comp,
        pinned=pinned,
        shop_slots=getattr(snap, "shop_slots", None),
        pivot_warnings=pivot_warnings,
    )
    adv["ocr_status"] = status
    adv["warnings"] = sanity + list(adv.get("warnings") or [])
    adv["xp"] = snap.xp
    adv["xp_max"] = snap.xp_max
    adv["gold"] = snap.gold
    adv["gold_known"] = isinstance(snap.gold, int) and not isinstance(snap.gold, bool)
    adv["hp"] = snap.hp
    adv["level"] = snap.level
    adv["active_traits"] = dict(getattr(snap, "traits", None) or {})
    adv["bench_items"] = list(getattr(snap, "bench_items", None) or [])
    adv["in_combat"] = bool(getattr(snap, "in_combat", False))
    return adv


class V15LiveSession:
    """Thread-safe coordinator for v1.5 live overlay (Wave 1.1).

    Owns ONE shared `ocr_lock` protecting the entire grab -> OCR -> rule ->
    state/overlay update pipeline so Settle-Window watcher, F9 force-refresh,
    and F8 explicit LLM never execute OCR concurrently. F9 goes through
    `watcher.force_refresh()` when a watcher is attached so `last_hash` and
    `last_ocr_ts` stay synchronized and the watcher never double-triggers on
    the same frame.
    """

    def __init__(
        self,
        reader: ScreenVisionReader,
        coach: HybridTFTCoach,
        store: MetaTFTStore,
        ocr_lock: Any = None,
    ):
        import threading as _threading

        self.reader = reader
        self.coach = coach
        self.store = store
        self.ocr_lock = ocr_lock or _threading.Lock()
        self._state_lock = _threading.Lock()
        self.pin_mgr = CompPinManager(store, hide_conditional=True)
        self.watcher: SettleWindowWatcher | None = None
        self._latest: dict = {"snap": None, "state": None, "hash": ""}

    def _build_v15_from_snap(self, snap: HudSnapshot, elapsed_ms: float) -> dict:
        # Wave 1.4: ALWAYS run sanity_check_snapshot FIRST before building
        # state dict, pivot warnings, or state_hash (so invalid gold/level/HP/
        # stage never leaks into pivot triggers or hash).
        pre_sanity = sanity_check_snapshot(snap, self.store)
        with self._state_lock:
            self.pin_mgr.update_candidates([], active_traits=getattr(snap, "traits", None))
            active_comp, is_pinned = self.pin_mgr.active_comp()
            top_comps = list(self.pin_mgr.top3)
        bench_items = list(getattr(snap, "bench_items", None) or [])
        auto_waiting_en = [
            str(it["name_en"])
            for it in bench_items
            if isinstance(it, dict)
            and it.get("status") == "matched"
            and it.get("kind") == "component"
            and str(it.get("name_en") or "") in BASE_CRAFT_COMPONENTS_EN
        ]
        st_dict = {
            "stage": snap.stage or "?",
            "level": snap.level or 1,
            "xp": snap.xp,
            "xp_max": snap.xp_max,
            "gold": snap.gold,
            "hp": snap.hp,
            "board_max": snap.level or 1,
            "board": [],
            "bench": [],
            "waiting_items": auto_waiting_en,
            "shop": [s for s in snap.shop if self.store.is_shop_unit(s.get("name", ""))],
            "active_traits": dict(getattr(snap, "traits", None) or {}),
            "augments": list(snap.augments or []),
        }
        pivots = evaluate_pivot_warnings(st_dict, active_comp, self.store)
        adv = advice_for_snapshot_v15(
            self.coach,
            snap,
            comp=active_comp,
            pinned=is_pinned,
            pivot_warnings=pivots,
            pre_sanity=pre_sanity,
            top_comps=top_comps,
        )
        ocr_ms = float((snap.timings_ms or {}).get("ocr_ms", 0.0) or 0.0)
        adv["latency"] = {
            "ocr_ms": round(ocr_ms, 1),
            "llm_ms": 0.0,
            "total_ms": round(elapsed_ms, 1),
        }
        adv["xp"] = snap.xp
        adv["xp_max"] = snap.xp_max
        adv["gold"] = snap.gold
        adv["gold_known"] = isinstance(snap.gold, int) and not isinstance(snap.gold, bool)
        adv["hp"] = snap.hp
        adv["level"] = snap.level
        adv["active_traits"] = dict(getattr(snap, "traits", None) or {})
        adv["bench_items"] = bench_items
        adv["in_combat"] = bool(getattr(snap, "in_combat", False))
        adv["pivot_warnings"] = list(pivots)
        adv["top_comps"] = [
            {
                "idx": idx_c,
                "name": c.name,
                "avg": c.avg_place,
                "pinned": bool(is_pinned and active_comp is not None and c.name == active_comp.name),
            }
            for idx_c, c in enumerate(top_comps[:3], 1)
            if c is not None
        ]
        with self._state_lock:
            self._latest["snap"] = snap
            self._latest["state"] = st_dict
            self._latest["hash"] = compute_state_hash(st_dict)
        if self.watcher is not None:
            aug_done = (adv.get("mode") != "augment_pick") and bool(snap.shop)
            self.watcher.set_stage_context(snap.stage, augment_done=aug_done)
        return adv

    def active_comp_obj(self) -> Any:
        with self._state_lock:
            return self.pin_mgr.active_comp()[0]

    def latest_state_hash(self) -> str:
        with self._state_lock:
            return str(self._latest.get("hash") or "")

    def _process_frame_locked(self, frame: Any = None) -> dict:
        """Must be called while holding `self.ocr_lock`."""
        t0 = time.perf_counter()
        # Real-match fix (13/12/2026): on 2-1/3-2/4-2 once the player picks an
        # augment and the bottom shop bar is visibly open (detect_shop_ui=True),
        # skip OCRing augment_1..3 to save ~150-200 ms and prevent 3D board
        # garbage in raw_log.
        skip_aug = bool(frame is not None and detect_shop_ui(frame))
        if skip_aug:
            try:
                snap = self.reader.capture_and_read(frame=frame, skip_augments=True)
            except TypeError:
                snap = self.reader.capture_and_read(frame=frame)
        else:
            snap = self.reader.capture_and_read(frame=frame)
        return self._build_v15_from_snap(snap, (time.perf_counter() - t0) * 1000.0)

    def attach_watcher(
        self,
        provider: Any,
        push_fn: Any = None,
        foreground_provider: Any = None,
        shop_gate: Any = detect_shop_or_augment_ui,
        poll_interval_s: float = 0.20,
        fast_poll_interval_s: float = 0.065,
        cooldown_s: float = 0.20,
        clock: Any = None,
        roi_grabber: Any = None,
        on_shop_changing: Any = None,
    ) -> SettleWindowWatcher:
        def _on_settled(frame: Any, is_force: bool) -> dict:
            # Watcher already holds self.ocr_lock around on_settled_frame.
            adv = self._process_frame_locked(frame)
            if not is_force and push_fn is not None:
                try:
                    push_fn(adv)
                except Exception:
                    pass
            return adv

        self.watcher = SettleWindowWatcher(
            frame_provider=provider,
            on_settled_frame=_on_settled,
            foreground_provider=foreground_provider,
            shop_gate=shop_gate,
            regions=self.reader.regions,
            poll_interval_s=poll_interval_s,
            fast_poll_interval_s=fast_poll_interval_s,
            settle_frames=2,
            settle_max_bits=2,
            cooldown_s=cooldown_s,
            clock=clock,
            ocr_lock=self.ocr_lock,
            roi_grabber=roi_grabber,
            on_shop_changing=on_shop_changing,
        )
        return self.watcher

    def on_refresh(self) -> dict:
        """F9 force refresh: routes through watcher.force_refresh() when
        attached (syncing hash + timestamp under shared ocr_lock), else runs
        under shared ocr_lock directly."""
        if self.watcher is not None:
            ok = self.watcher.force_refresh()
            if ok and isinstance(self.watcher.last_result, dict):
                return self.watcher.last_result
        with self.ocr_lock:
            return self._process_frame_locked(None)

    def on_cycle_pin(self) -> dict | str:
        with self._state_lock:
            _comp, _pinned, summary = self.pin_mgr.cycle_pin()
            snap = self._latest.get("snap")
        if snap is None:
            return summary
        adv = self._build_v15_from_snap(snap, 0.0)
        if adv.get("mode") == "v15_fast" and adv.get("lines"):
            adv["lines"][2] = summary
        return adv

    def on_select_pin(self, slot_idx: int | None) -> dict | str:
        """Directly pin Top-3 comp #1..#3 (or None to return to Auto suggestion)."""
        with self._state_lock:
            if slot_idx is None:
                self.pin_mgr.pin_comp_id(None)
            elif 1 <= int(slot_idx) <= len(self.pin_mgr.top3):
                chosen = self.pin_mgr.top3[int(slot_idx) - 1]
                if self.pin_mgr.pinned_id == chosen.cluster_id:
                    # Clicking the already-pinned pill unpins back to automatic mode
                    self.pin_mgr.pin_comp_id(None)
                else:
                    self.pin_mgr.pin_comp_id(chosen.cluster_id)
            snap = self._latest.get("snap")
            active_c, is_p = self.pin_mgr.active_comp()
        if snap is None:
            return f"Đã ghim: {active_c.name}" if (is_p and active_c) else "Chế độ gợi ý tự động"
        return self._build_v15_from_snap(snap, 0.0)

    def on_ask_llm(self) -> dict | str:
        with self._state_lock:
            st = dict(self._latest["state"]) if isinstance(self._latest.get("state"), dict) else None
            active_comp, _is_pinned = self.pin_mgr.active_comp()
            top_comps = list(self.pin_mgr.top3)
        if st is None:
            with self.ocr_lock:
                self._process_frame_locked(None)
            with self._state_lock:
                st = dict(self._latest["state"]) if isinstance(self._latest.get("state"), dict) else None
                active_comp, _is_pinned = self.pin_mgr.active_comp()
                top_comps = list(self.pin_mgr.top3)
        if st is None:
            return "Chưa có dữ liệu màn hình để hỏi LLM — bấm F9 trước."
        res = self.coach.ask_llm_if_fresh(
            st,
            get_current_hash=lambda: str(self._latest.get("hash") or ""),
            comp=active_comp,
            top_comps=top_comps,
        )
        if res.get("stale"):
            return str(res.get("error") or "Shop/vòng đã đổi trong lúc LLM nghĩ — đã hủy kết quả cũ.")
        if not res.get("online") or res.get("advice") is None:
            return str(res.get("error") or "llama-server chưa bật (127.0.0.1:8080).")
        adv = res["advice"]
        # Attach latest HUD/comp context so Layer 2 preserves HUD chips & Top-3 switcher cleanly
        if isinstance(adv, dict):
            adv.setdefault("top_comps", [
                {"idx": i, "name": c.name, "avg": c.avg_place, "pinned": bool(active_comp and c.name == active_comp.name)}
                for i, c in enumerate(top_comps[:3], 1) if c is not None
            ])
            adv.setdefault("active_traits", dict(st.get("active_traits") or {}))
            if adv.get("mode") != "augment_pick":
                adv.setdefault("gold", st.get("gold"))
                adv.setdefault("gold_known", isinstance(st.get("gold"), int))
                adv.setdefault("hp", st.get("hp"))
                adv.setdefault("level", st.get("level"))
                adv.setdefault("xp", st.get("xp"))
                adv.setdefault("xp_max", st.get("xp_max"))
        return adv


def _primary_monitor(monitors: list[dict]) -> dict | None:
    """Pick the Windows primary monitor: the one containing (0,0).

    `mss.monitors[0]` is the virtual all-monitors box and `monitors[1]` is
    just the first real monitor — NOT necessarily the primary. The coach's
    regions assume the primary display, so the (0,0) monitor is the one
    that matters. Falls back to monitors[1] when no monitor contains
    (0,0) (should not happen on Windows). Pure function, testable with
    fake monitor dicts.
    """
    for mon in monitors[1:]:
        if mon["left"] <= 0 < mon["left"] + mon["width"] and mon["top"] <= 0 < mon["top"] + mon["height"]:
            return mon
    return monitors[1] if len(monitors) > 1 else None


def preflight_check(
    monitors: list[dict] | None = None,
    dpi_scale: float | None = None,
) -> list[str]:
    """Startup preflight checks (AGENT.md Phase 1): 1920x1080 primary monitor
    and 100% Windows DPI scaling. Injectable for headless tests; never raises."""
    warnings: list[str] = []
    if monitors is None:
        try:
            import mss  # type: ignore

            with getattr(mss, "MSS", mss.mss)() as sct:
                monitors = list(sct.monitors)
        except Exception:
            monitors = None
    if monitors:
        mon = _primary_monitor(monitors)
        if mon is not None:
            w, h = int(mon["width"]), int(mon["height"])
            if (w, h) != (1920, 1080):
                warnings.append(
                    f"Màn hình chính là {w}x{h} (khác 1920x1080) — cần --calibrate trước khi chơi."
                )
    scale = _windows_dpi_scale() if dpi_scale is None else dpi_scale
    if scale is not None and abs(scale - 1.0) > 0.01:
        warnings.append(
            f"Windows Display scaling đang là {round(scale * 100)}% (cần 100%) — "
            "tọa độ 1920x1080 sẽ bị lệch."
        )
    return warnings


def print_screen_check() -> None:
    """--calibrate precondition check (P2-7): warn when the detected screen
    is not 1920x1080, and check Windows Display scaling (100%).
    v1.3.1 review round (P2-12): list ALL detected monitors, not just the
    primary — on a multi-monitor PC the game may be on another display.
    v1.3.1 fix round 3 (P2, PC): the size check now uses the PRIMARY
    monitor (the one containing (0,0)), not monitors[1]; on a multi-monitor
    PC it also warns explicitly that the coach regions assume the primary
    display, so the game must run on that one."""
    try:
        import mss  # type: ignore

        with getattr(mss, "MSS", mss.mss)() as sct:
            for i, mon in enumerate(sct.monitors[1:], 1):
                w, h = int(mon["width"]), int(mon["height"])
                print(f"Màn hình {i}: {w}x{h} (gốc {mon['left']},{mon['top']})")
            if len(sct.monitors) > 2:
                print(
                    "Lưu ý: có nhiều màn hình — tọa độ coach giả định màn hình CHÍNH "
                    "(màn hình chứa gốc 0,0). Mở game trên màn hình chính, nếu game "
                    "ở màn hình khác thì mọi tọa độ đều lệch."
                )
            mon = _primary_monitor(sct.monitors)
            if mon is None:
                print("Không xác định được màn hình chính — tự kiểm tra 1920x1080.")
                return
            w, h = int(mon["width"]), int(mon["height"])
        if (w, h) != (1920, 1080):
            print(
                "CẢNH BÁO: màn hình chính không phải 1920x1080 — mọi tọa độ mặc định "
                "đều lệch, cần --calibrate kỹ từng vùng trước khi chơi."
            )
    except Exception as ex:
        print(f"Không đo được kích thước màn hình ({ex}) — tự kiểm tra 1920x1080.")
    dpi_scale = _windows_dpi_scale()
    if dpi_scale is not None:
        pct = round(dpi_scale * 100)
        if abs(dpi_scale - 1.0) > 0.01:
            print(
                f"CẢNH BÁO: Windows Display scaling đang là {pct}% (cần 100%) — "
                "đổi về 100% (Settings > System > Display > Scale) nếu không mọi tọa độ sẽ lệch."
            )
        else:
            print(f"Windows Display scaling: {pct}% (OK).")
    else:
        print(
            "Kiểm tra Windows Display scaling = 100% (Settings > System > Display > "
            "Scale). Nếu khác 100% thì mọi tọa độ đều lệch dù màn hình đúng 1920x1080."
        )


def build_coach(store: MetaTFTStore, server_url: str, allow_remote_server: bool = False) -> HybridTFTCoach:
    """Construct HybridTFTCoach, passing allow_remote_server through.

    v1.3.1 fix round 3 (safety): remote llama-server is opt-in, default
    loopback-only. The flag is passed only when the installed coach.py
    supports the parameter (guarded by inspect.signature, so an older
    coach.py keeps working loopback-only instead of crashing).
    """
    kwargs: dict = {}
    if "allow_remote_server" in inspect.signature(HybridTFTCoach.__init__).parameters:
        kwargs["allow_remote_server"] = allow_remote_server
    return HybridTFTCoach(store, server_url=server_url, **kwargs)


def ocr_warmup_hint() -> None:
    """Hint printed when the OCR engine warm-up fails (v1.3.1 fix round 3,
    P2, PC). rapidocr-onnxruntime needs VCRUNTIME140.dll; when it is
    missing the import fails, the run.bat gate's pip install reports
    "already satisfied" and exits 0, and OCR would then fail per region
    forever — so point at the redistributable first. The exact error text
    is printed by vision.warm_up_ocr itself (main.py only sees True/False),
    so this hint is shown on ANY warm-up failure with the DLL cause first.
    """
    print(
        "[OCR] Gợi ý: nếu lỗi nhắc tới VCRUNTIME140.dll / 'DLL load failed', "
        "cài Microsoft Visual C++ Redistributable (x64) rồi chạy lại — Riot "
        "client thường cài sẵn, máy mới có thể thiếu."
    )


def main() -> None:
    ap = argparse.ArgumentParser(
        description=(
            "TFT VN AI Coach v1.6.5 (Chỉ đọc màn hình · Lớp phủ 3 lớp + Sàn 28 hex + Túi đồ tự đọc) — Phím tắt chế độ overlay: "
            "F9 làm mới, F7 xoay/pin Top 3, F8 hỏi LLM cục bộ (cả vòng thường & chọn lõi), "
            "F6 ẩn/hiện toàn bộ, F5 mở khóa kéo/tabs/nút Tắt, Shift+F5 tắt ngay. "
            "(Lưu ý: trong chế độ --capture, F8 dùng để chụp tay 1 khung hình.)"
        )
    )
    ap.add_argument("--set", dest="set_num", type=int, default=19, help="Số mùa TFT (mặc định: 19)")
    ap.add_argument("--server", default=DEFAULT_SERVER, help="URL llama-server local (mặc định: http://127.0.0.1:8080; chỉ dùng localhost, trừ khi dùng --allow-remote-server)")
    ap.add_argument("--allow-remote-server", action="store_true", help="[Ngoại lệ opt-in, mặc định TẮT] Cho phép --server trỏ ra ngoài localhost (chỉ bật khi tự chạy llama-server trên máy khác trong mạng nhà)")
    ap.add_argument("--hotkey", default="f9", help="Phím tắt ép phân tích lại ngay (mặc định: f9)")
    ap.add_argument("--sync", action="store_true", help="Tải mới cache dữ liệu MetaTFT rồi thoát (bỏ qua TTL)")
    ap.add_argument("--sync-if-stale", action="store_true", help="Chỉ tải mới khi cache thiếu/hết hạn rồi thoát (run.bat dùng chế độ này mỗi lần chạy)")
    ap.add_argument("--calibrate", action="store_true", help="Chụp 1 lượt vùng 1920x1080 ra debug_crops/ để căn chỉnh")
    ap.add_argument("--capture", action="store_true", help="Chụp tự động trong 1 trận (chỉ đọc màn hình) rồi đóng gói zip dữ liệu calibrate; F8 = chụp tay trong chế độ này (khác với F8 = hỏi LLM ở chế độ overlay), chơi xong bấm Ctrl+C (đừng bấm nút X)")
    ap.add_argument("--no-redact", action="store_true", help="Tắt che đen tự động tên người chơi trong ảnh --capture (mặc định BẬT che)")
    ap.add_argument("--no-auto", action="store_true", help="Tắt tự cập nhật Settle-Window (chỉ cập nhật khi bấm F9)")
    ap.add_argument("--no-auto-exit", action="store_true", help="Tắt tự đóng Coach khi game TFT tắt (mặc định BẬT tự đóng sau khi game đóng hẳn)")
    ap.add_argument("--simple-overlay", action="store_true", help="Dùng hộp text 4 dòng tối giản v1.5 thay cho lớp phủ tương tác 3 lớp v1.6")
    ap.add_argument("--classic", action="store_true", help="[Ngoại lệ opt-in, mặc định TẮT] Dùng giao diện chi tiết v1.4 (gọi LLM trên đường nóng) thay cho lớp phủ v1.6")
    ap.add_argument("--demo", action="store_true", help="Chạy thử phân tích với trạng thái mẫu Set 19")
    args = ap.parse_args()

    # v1.3.1 r5 post-review (P2-4, PC): the single-instance lock used to
    # be acquired AFTER sync + prefetch + OCR warm-up, so a second launch
    # on weak 4G stalled up to ~2 min before printing "Coach đã chạy
    # rồi". Acquire it FIRST — but only for the overlay path; the
    # short-lived modes (--sync/--sync-if-stale/--demo/--calibrate) stay
    # usable while the overlay runs.
    _early_lock = None
    if not (args.sync or args.sync_if_stale or args.demo or args.calibrate or args.capture):
        _early_lock = acquire_single_instance_lock()
        _early_lock_msg = _single_instance_lock_message(_early_lock)
        if _early_lock_msg is not None:
            print(_early_lock_msg, file=sys.stderr)
            sys.exit(1)

    store = MetaTFTStore(cache_dir=str(CACHE_DIR), set_num=args.set_num)
    # P1-6: first run without network AND without cache must fail clearly
    # (no bare traceback) and non-zero, so run.bat stops instead of
    # re-running main.py. A cache that exists keeps working offline.
    try:
        stats = store.sync(force_refresh=args.sync)
    except Exception as ex:
        try:
            stats = store.sync(force_refresh=False)
            print(f"[MetaTFT] Không tải được dữ liệu mới ({ex}) — dùng cache offline.")
        except Exception:
            print(
                "Không có cache dữ liệu và không tải được MetaTFT. Kiểm tra mạng "
                "rồi chạy lại `python main.py --sync` (cần mạng lần đầu để tải "
                "dữ liệu Set 19).",
                file=sys.stderr,
            )
            sys.exit(1)
    print(f"[MetaTFT] Patch {stats['patch']} | {stats['comps']} comps | "
          f"{stats['units']} units | {stats['recipes']} recipes | {stats['augments']} augments")
    # P1-7: prefetch comp_details for the top comps at --sync/startup only —
    # never during play. A missing cache mid-game just leaves frontline
    # empty; the F9 path never touches the network. v1.3.1 (Q6): top 15
    # (priority list), 8 s timeout per request (see prefetch_comp_details).
    try:
        n = store.prefetch_comp_details(limit=15)
        if n:
            print(_format_prefetch_line(n))
    except Exception as ex:
        print(f"[MetaTFT] Prefetch comp_details thất bại ({ex}) — hàng trước sẽ trống cho tới khi enrich từ cache.")
    # Section 7.1: sync real MetaTFT S/A/B/C/D augment tiers (`augments_tiers` +
    # `comp_augment_tiers`) at startup/--sync only (never during live play).
    if not args.demo:
        try:
            at_info = store.sync_augment_tiers(force_refresh=args.sync)
            if at_info.get("global_augments") or at_info.get("comp_augments"):
                author_txt = f" · {at_info['author']}" if at_info.get("author") else ""
                print(
                    f"[MetaTFT] Tier lõi (augments_tiers): {at_info['global_augments']} lõi "
                    f"(S/A/B/C/D{author_txt}) | {at_info['comp_augments']} đội hình có tier lõi riêng."
                )
        except Exception as ex:
            print(f"[MetaTFT] Sync tier lõi thất bại ({ex}) — màn lõi chạy chế độ 2 tầng cơ bản.")
    # v1.4: shop-card templates from Data Dragon (sync/startup only, never
    # in the F9 path). Fresh cache -> no network. Skip in --demo mode, which
    # does not use vision/templates and should run cleanly offline/fast.
    templates = TemplateLibrary(template_dir=str(TEMPLATES_DIR))
    if not args.demo:
        tpl_status = templates.sync(force_refresh=args.sync)
        templates.load()
        if templates.available:
            print(
                f"[Template] {len(templates.keys)} template shop sẵn sàng "
                f"(Data Dragon {templates.manifest.get('ddragon_version', '?')}, "
                f"{tpl_status['status']}) — đối chiếu chéo OCR + phân biệt Akali."
            )
        else:
            print(
                "[Template] Chưa có template shop "
                f"({tpl_status.get('error') or 'cache thiếu/hỏng'}) — "
                "chạy như v1.3.2 (chỉ OCR), thử lại ở lần sync sau."
            )
    # v1.6.5: Set 19 left-side item bench icon library (Data Dragon, sync/startup only).
    item_bench = ItemBenchLibrary(template_dir=str(TEMPLATES_DIR))
    if not args.demo:
        if args.sync or item_bench.is_stale():
            try:
                ib_man = item_bench.sync()
                print(
                    f"[ItemBench] {ib_man['count']} icon trang bị Set 19 sẵn sàng "
                    f"(Data Dragon {ib_man.get('ddragon_version', '?')}) — tự nhận diện túi đồ bên trái."
                )
            except Exception as ex:
                if item_bench.available:
                    print(f"[ItemBench] Không cập nhật được icon mới ({ex}) — dùng cache offline ({len(item_bench.api_names)} icon).")
                else:
                    print(f"[ItemBench] Chưa có cache icon trang bị ({ex}) — túi đồ chạy chế độ bấm tay ở tab Đồ.")
        elif item_bench.available:
            print(
                f"[ItemBench] {len(item_bench.api_names)} icon trang bị Set 19 sẵn sàng (cache) — "
                "tự nhận diện túi đồ bên trái."
            )
    if args.capture:
        # v1.4.2: automatic Phase-0 capture. Read-only screenshots + the
        # existing HUD/shop read; no overlay, no LLM, templates optional.
        # Frame provider is a factory so DPI awareness / process priority
        # are set before mss initialises inside the session.
        reader = ScreenVisionReader(
            store,
            regions_path=str(CONFIG_PATH),
            templates=templates,
        )
        print("[OCR] Đang khởi động OCR lần đầu...")
        if not reader.warm_up_ocr():
            ocr_warmup_hint()
        session = CaptureSession(
            root_dir=BASE_DIR,
            regions=reader.regions,
            frame_provider_factory=mss_frame_provider,
            snapshot_reader=lambda frame: reader.capture_and_read(frame=frame),
            config_path=CONFIG_PATH,
            template_manifest=templates.manifest or None,
            redact=not args.no_redact,
        )
        session.run()
        return
    if args.sync or args.sync_if_stale:
        # --sync-if-stale (review round P1-5): the TTL-based sync in
        # store.sync(force_refresh=False) already skips fresh cache, so a
        # repeat run.bat launch costs no network at all. --sync forces a
        # full refresh (first run / after a patch).
        return

    # v1.3.1 r5 post-review (P2-5, code): a rejected --server URL used to
    # surface as a bare traceback (exit 1) — fail-closed and clear, but
    # ugly. Print the refusal cleanly instead.
    try:
        coach = build_coach(store, args.server, args.allow_remote_server)
    except ValueError as ex:
        print(f"Lỗi URL llama-server: {ex}", file=sys.stderr)
        sys.exit(1)
    # v1.3.1 (Q15): LLM health check at startup — print the mode up front
    # (hybrid vs MetaTFT-only fallback) instead of discovering it on the
    # first F9. The overlay also shows the status on every advice
    # (llm_status). A 2 s /health probe; any failure just means fallback.
    if coach.is_llm_online():
        print(f"[LLM] llama-server tại {args.server} đang chạy — chế độ kết hợp LLM + MetaTFT.")
    else:
        print(
            f"[LLM] Không thấy llama-server tại {args.server} — dùng gợi ý "
            "trực tiếp từ MetaTFT. Muốn dùng LLM: bỏ file model "
            "tft-qwen3-0.6b-q8_0.gguf (~610 MB, SHA-256 3fdf0cc1…) vào cùng thư mục "
            "với run.bat rồi chạy run.bat — run.bat tự tải llama-server + khởi động "
            "server (xem README mục 'Cài đặt nhanh'). Chạy tay thì xem README mục "
            "'Chạy llama-server'."
        )

    if args.demo:
        sample_state = {
            "stage": "4-2",
            "level": 7,
            "xp": 20,
            "xp_max": 36,
            "gold": 44,
            "hp": 78,
            "board_max": 7,
            "board": [
                {"name": "Galio", "stars": 2, "items": []},
                {"name": "Jhin", "stars": 2, "items": []},
                {"name": "Thresh", "stars": 2, "items": []},
            ],
            "bench": [],
            "waiting_items": ["Chain Vest", "Negatron Cloak", "B.F. Sword", "Recurve Bow"],
            "shop": [
                {"name": "Lucian", "cost": 4},
                {"name": "Nasus", "cost": 4},
                {"name": "Mel", "cost": 5},
            ],
        }
        advice = coach.advise_round(sample_state)
        print("\n" + format_advice_text(advice))
        return

    reader = ScreenVisionReader(
        store,
        regions_path=str(CONFIG_PATH),
        debug_dir=str(DEBUG_DIR) if args.calibrate else None,
        calibrate_mode=args.calibrate,
        templates=templates,
        item_bench=item_bench,
    )
    if args.calibrate:
        print_screen_check()
        reader.save_default_regions(str(CONFIG_PATH))
        # v1.3.1 review round (P2-8): warm the OCR engine up front so the
        # first-use OCR engine warm-up happens here, with a message, not
        # silently inside the first capture.
        # v1.3.1 fix round 3 (P2, PC): model OCR đi kèm gói pip
        # rapidocr-onnxruntime 1.4.4 (không tải thêm lúc chạy) nên lần đầu
        # chỉ khởi động engine tại chỗ; warm-up trả False thì in gợi ý
        # VCRUNTIME140.dll (xem ocr_warmup_hint).
        print("[OCR] Đang khởi động OCR lần đầu...")
        if not reader.warm_up_ocr():
            ocr_warmup_hint()
        snap = reader.capture_and_read()
        print(f"Đã lưu ảnh cắt vùng (tỉ lệ 1× — đúng tọa độ thật) vào {DEBUG_DIR}/ và cấu hình mẫu {CONFIG_PATH}.")
        # v1.3.1 review round (P2-11): calibrating from the lobby/loading
        # screen produces garbage regions — warn before the user "fixes"
        # coordinates against an empty snapshot.
        if not snap.shop and snap.stage is None and snap.gold is None:
            print(
                "CẢNH BÁO: có vẻ chưa vào trận (không đọc được shop/vòng/vàng) — "
                "mở một trận TFT rồi chạy lại --calibrate, đừng căn chỉnh theo ảnh này."
            )
        if snap.stage not in ("2-1", "3-2", "4-2"):
            print(
                "Ghi chú: đang không phải vòng lõi — ảnh 3 vùng lõi đã lưu để đo tọa độ, "
                "chạy lại --calibrate ở 2-1/3-2/4-2 để kiểm tra chữ lõi."
            )
        print(json.dumps({
            "stage": snap.stage, "level": snap.level, "gold": snap.gold,
            "hp": snap.hp, "shop": snap.shop, "augments": snap.augments,
        }, ensure_ascii=False, indent=2))
        if snap.raw_log:
            print("Ghi chú đọc màn hình:")
            for line in snap.raw_log:
                print(f"  - {line}")
        print()
        print(format_calibration_table(reader.regions))
        return

    # Phase-1 startup preflight check: surface resolution / DPI scaling warnings
    # up front instead of silently reading misaligned coordinates on F9.
    for pf_warn in preflight_check():
        print(f"[Preflight] CẢNH BÁO: {pf_warn}")

    print("[OCR] Đang khởi động OCR lần đầu...")
    if not reader.warm_up_ocr():
        ocr_warmup_hint()

    def start_exit_monitor(on_quit_cb):
        if args.no_auto_exit:
            return None
        monitor = GameExitMonitor(
            on_game_closed=on_quit_cb,
            game_running_provider=has_tft_game_window,
            poll_interval_s=2.0,
            miss_threshold=3,
        )
        monitor.start()
        return monitor

    if args.classic:
        def on_refresh_classic():
            t0 = time.perf_counter()
            snap = reader.capture_and_read()
            advice = advice_for_snapshot(coach, snap)
            total_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            ocr_ms = float((snap.timings_ms or {}).get("ocr_ms", 0.0) or 0.0)
            llm_ms = float(advice.get("llm_ms", 0.0) or 0.0)
            advice["latency"] = {
                "ocr_ms": round(ocr_ms, 1),
                "llm_ms": round(llm_ms, 1),
                "total_ms": total_ms,
            }
            return advice

        run_overlay(
            on_refresh_classic,
            hotkey=args.hotkey,
            start_exit_monitor=None if args.no_auto_exit else start_exit_monitor,
        )
        return

    import threading as _threading

    session = V15LiveSession(reader=reader, coach=coach, store=store)

    def start_auto_updater(push_fn, on_shop_changing=None):
        if args.no_auto:
            return None
        provider = mss_frame_provider()
        roi_grabber = MssRoiGrabber()
        watcher = session.attach_watcher(
            provider=provider,
            push_fn=push_fn,
            poll_interval_s=0.20,
            fast_poll_interval_s=0.065,
            cooldown_s=0.20,
            roi_grabber=roi_grabber,
            on_shop_changing=on_shop_changing,
        )
        watcher.start()

        class _Handle:
            def stop(self) -> None:
                watcher.stop()
                roi_grabber.close()
                if hasattr(provider, "close"):
                    provider.close()

        return _Handle()

    if args.simple_overlay:
        print(
            "[v1.6.5 / simple] Overlay 4 dòng tối giản · Tự cập nhật Settle-Window "
            f"({'TẮT' if args.no_auto else 'BẬT, 65–200ms burst ROI'}) · "
            f"Tự tắt theo game ({'TẮT' if args.no_auto_exit else 'BẬT'}) · "
            f"{args.hotkey.upper()}: ép cập nhật · F7: pin Top 3 · F8: hỏi LLM · "
            "F5: kéo/nút Tắt · Shift+F5: tắt ngay"
        )
        run_overlay(
            session.on_refresh,
            hotkey=args.hotkey,
            format_fn=format_v15_overlay,
            on_cycle_pin=session.on_cycle_pin,
            on_ask_llm=session.on_ask_llm,
            start_auto_updater=None if args.no_auto else start_auto_updater,
            start_exit_monitor=None if args.no_auto_exit else start_exit_monitor,
        )
        return

    print(
        "[v1.6.5] Lớp phủ 3 lớp (100% chỉ đọc màn hình · Sàn 28 hex · Túi đồ tự đọc · Badge thẻ · Panel HUD/Tabs + Log AI) · "
        f"Settle-Window ({'TẮT' if args.no_auto else 'BẬT, 65–200ms burst ROI'}) · "
        f"Tự tắt theo game ({'TẮT' if args.no_auto_exit else 'BẬT'}) · "
        f"{args.hotkey.upper()}: làm mới · F6: ẩn/hiện · F7: pin Top 3 · F8: hỏi LLM (gồm chọn lõi) · "
        "F5: kéo/tabs · Shift+F5: tắt"
    )
    _combat_grabber = MssRoiGrabber()

    def _check_combat_now() -> bool:
        try:
            cb_im = _combat_grabber.grab(_COMBAT_BAR_RECT)
            dm_im = _combat_grabber.grab(_DAMAGE_METER_RECT)
            ar_im = _combat_grabber.grab(_ARENA_COMBAT_RECT)
            return detect_combat_phase(cb_im, is_bar_strip=True, dm_strip=dm_im, arena_strip=ar_im)
        except Exception:
            return False

    run_v16_overlay(
        session.on_refresh,
        hotkey=args.hotkey,
        store=store,
        templates=templates,
        regions=reader.regions,
        layout_path=str(LAYOUT_PATH),
        on_cycle_pin=session.on_cycle_pin,
        on_select_pin=session.on_select_pin,
        on_ask_llm=session.on_ask_llm,
        start_auto_updater=None if args.no_auto else start_auto_updater,
        start_exit_monitor=None if args.no_auto_exit else start_exit_monitor,
        get_active_comp=session.active_comp_obj,
        is_game_foreground=lambda: bool(win32_foreground_info().get("is_game")),
        check_combat_now=_check_combat_now,
    )
    _combat_grabber.close()


if __name__ == "__main__":
    main()
