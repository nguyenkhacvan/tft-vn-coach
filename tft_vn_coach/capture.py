"""Automatic Phase-0 capture mode for TFT VN Coach (v1.4.2, read-only).

The user runs ``python main.py --capture``, plays one game on a secondary
account, presses Ctrl+C, and sends back ONE zip. Polling is tiered so the
game is not disturbed: foreground-window check first, then a cheap dHash
tick (shop/stage/gold strips), and only then the expensive OCR/template
read when something changed or a timer/manual/diagnostic capture is due.

Hard rules (AGENT.md): screenshots and existing reads only — no clicking,
no input injection, no game-memory access, no overlay/LLM requirement.
F8 is a listen-only manual capture hotkey, in the same family as F9/F10.
Templates are optional; OCR-only capture still works. One bad frame/OCR
failure is logged and the loop continues; Ctrl+C always packages whatever
was captured so far, and index.json is rewritten after every capture so
even an abrupt kill leaves a usable folder.

Privacy: full frames and wide bands are auto-redacted by default
(scoreboard name column + bottom-right corner); tight measurement crops
are never redacted. ``--no-redact`` disables this.
"""
from __future__ import annotations

import atexit
import json
import os
import platform
import sys
import threading
import time
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw

from . import __version__
from .vision import (
    AUGMENT_REGIONS,
    SHOP_ART_REGIONS,
    SHOP_REGIONS,
    HudSnapshot,
    dhash_distance,
    dhash_image,
)

# --- Polling / session limits -------------------------------------------------
POLL_INTERVAL_SECONDS = 1.5
NOT_FOREGROUND_SLEEP_SECONDS = 2.0
MIN_CAPTURE_INTERVAL_SECONDS = 3.0
MAX_CAPTURES = 120
MAX_SESSION_SECONDS = 50 * 60

# --- Trigger tuning ------------------------------------------------------------
AUGMENT_STAGES = ("2-1", "3-2", "4-2")
AUGMENT_MAX_PER_STAGE = 4
AUGMENT_SCHEDULE_SECONDS = (0.5, 2.5)  # after augment stage first seen
AUGMENT_REROLL_DHASH_DISTANCE = 24
AUGMENT_REROLL_MIN_INTERVAL_SECONDS = 1.0
STAGE_CHANGE_DELAY_SECONDS = 1.2
AKALI_CAP = 5
EMPTY_SLOT_CAP = 5
MIXED_LIT_GRAY_CAP = 10
SHOP_CHANGED_MIN_INTERVAL_SECONDS = 20.0
SHOP_CHANGED_CAP = 25
SHOP_CHANGED_EARLY_CAP = 15
SHOP_CHANGED_RESERVE_UNLOCK_SECONDS = 15 * 60
SHOP_CHANGED_RESERVE_UNLOCK_LEVEL = 7
PERIODIC_INTERVAL_SECONDS = 90.0
PERIODIC_CAP = 20
GOLD_LOW_MAX = 4
OCR_BLIND_DIAGNOSTIC_INTERVAL_SECONDS = 100.0
OCR_BLIND_DIAGNOSTIC_CAP = 10
BLACK_FRAME_STD_MAX = 2.0
BLACK_FRAME_STREAK = 3

# Cheap-tier dHash change thresholds (gradient Hamming distance, 0..256).
CHEAP_DHASH_THRESHOLDS = {"shop_strip": 12, "stage_strip": 4, "gold_area": 4}

TRIGGER_CAPS: dict[str, int | None] = {
    "stage_change": None,
    "augment_stage": None,  # capped per augment stage instead
    "gold_low_grayed": None,  # entering-edge only, see TriggerEngine
    "mixed_lit_gray": MIXED_LIT_GRAY_CAP,
    "akali_in_shop": AKALI_CAP,
    "empty_slot": EMPTY_SLOT_CAP,
    "shop_changed": SHOP_CHANGED_CAP,
    "periodic": PERIODIC_CAP,
    "manual_f8": None,
    "ocr_blind_diagnostic": OCR_BLIND_DIAGNOSTIC_CAP,
    "black_frame_diagnostic": 1,
}

# --- Estimated crop rectangles [x, y, w, h] at 1920x1080 -----------------------
# UNCALIBRATED estimates, generous margins. Bench/trait/item-bench have no
# reader regions yet (bench is 3D models — these crops exist so a human/AI
# can measure the real geometry from the returned zip).
TRAIT_PANEL_RECT = [0, 150, 240, 600]      # x 0..240,   y 150..750
BENCH_STRIP_RECT = [300, 680, 1280, 140]   # x 300..1580, y 680..820 (stops
# before the scoreboard name column at x>=1580 so the unredacted tight
# crop cannot leak player names)
ITEM_BENCH_RECT = [0, 300, 90, 600]        # x 0..90,    y 300..900

# Wide-margin lossless bands saved beside the tight crops, so geometry can
# be re-measured even if a tight-crop estimate is off. Redacted like the
# full frame (they can contain names).
BAND_RECTS: dict[str, list[int]] = {
    "band_bottom": [0, 780, 1920, 300],   # y 780..1080, full width
    "band_top": [500, 0, 920, 100],       # x 500..1420, y 0..100
    "band_left": [0, 140, 340, 720],      # x 0..340, y 140..860
}

# Auto-redact rectangles (full frame + bands only, never tight crops):
# scoreboard player-name column (HP column at x>=1820 is preserved) and
# the bottom-right corner. Chat (bottom-left) and board/bench stay visible.
REDACT_RECTS: list[list[int]] = [
    [1580, 170, 240, 690],   # x 1580..1820, y 170..860
    [1640, 860, 280, 220],   # x 1640..1920, y 860..1080
]

Rect = list[int]


def clamp_rect(rect: Rect, frame_w: int, frame_h: int) -> Rect:
    """Clamp [x, y, w, h] into the frame; w/h may become 0 if fully outside."""
    x, y, w, h = (int(v) for v in rect)
    left = min(max(x, 0), frame_w)
    top = min(max(y, 0), frame_h)
    right = min(max(x + w, left), frame_w)
    bottom = min(max(y + h, top), frame_h)
    return [left, top, right - left, bottom - top]


def union_rect(rects: list[Rect], margin_x: int = 0, margin_y: int = 0) -> Rect:
    """Bounding union of [x, y, w, h] rects, expanded by margins."""
    xs = [r[0] for r in rects]
    ys = [r[1] for r in rects]
    rights = [r[0] + r[2] for r in rects]
    bottoms = [r[1] + r[3] for r in rects]
    x = min(xs) - margin_x
    y = min(ys) - margin_y
    return [x, y, max(rights) + margin_x - x, max(bottoms) + margin_y - y]


def rects_overlap(a: Rect, b: Rect) -> bool:
    return (
        a[0] < b[0] + b[2] and b[0] < a[0] + a[2]
        and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]
    )


def subtract_rect(rect: Rect, hole: Rect) -> list[Rect]:
    """``rect`` minus ``hole`` as up to 4 non-overlapping rects."""
    if not rects_overlap(rect, hole):
        return [list(rect)]
    x, y, w, h = rect
    hx, hy, hw, hh = hole
    pieces: list[Rect] = []
    if hx > x:
        pieces.append([x, y, hx - x, h])
    if hx + hw < x + w:
        pieces.append([hx + hw, y, x + w - (hx + hw), h])
    mid_x = max(x, hx)
    mid_w = min(x + w, hx + hw) - mid_x
    if mid_w > 0 and hy > y:
        pieces.append([mid_x, y, mid_w, hy - y])
    if mid_w > 0 and hy + hh < y + h:
        pieces.append([mid_x, hy + hh, mid_w, y + h - (hy + hh)])
    return [p for p in pieces if p[2] > 0 and p[3] > 0]


def redaction_rects(regions: dict[str, Rect]) -> list[Rect]:
    """Redact rects with the configured HP rect excluded (preserved)."""
    rects = [list(r) for r in REDACT_RECTS]
    hp = regions.get("hp")
    if hp:
        out: list[Rect] = []
        for rect in rects:
            out.extend(subtract_rect(rect, [int(v) for v in hp]))
        rects = out
    return rects


def apply_redaction(frame: Image.Image, rects: list[Rect]) -> Image.Image:
    """Copy of ``frame`` with redact rects blacked out (clamped)."""
    out = frame.convert("RGB").copy()
    draw = ImageDraw.Draw(out)
    for rect in rects:
        x, y, w, h = clamp_rect(rect, out.width, out.height)
        if w > 0 and h > 0:
            draw.rectangle([x, y, x + w - 1, y + h - 1], fill=(0, 0, 0))
    return out


def crop_rects(regions: dict[str, Rect]) -> dict[str, Rect]:
    """Tight per-capture crop rectangles, in one place.

    Shop/HUD/augment derive from the reader regions (user calibration is
    honoured); trait/bench/item-bench are the estimates above. The HUD is
    saved as two crops — bottom numbers (gold/level/xp/hp union) and the
    stage strip — instead of one ~1000px-tall union that would mostly be
    irrelevant game scene and bloat the zip by >100 MB over a session.
    """
    def pick(names: tuple[str, ...]) -> list[Rect]:
        return [regions[n] for n in names if n in regions]

    rects: dict[str, Rect] = {}
    shop = pick(SHOP_ART_REGIONS + SHOP_REGIONS)
    if shop:
        rects["shop_strip"] = union_rect(shop, margin_x=20, margin_y=15)
    hud = pick(("gold", "level", "xp"))
    if hud:
        rects["hud_numbers"] = union_rect(hud, margin_x=20, margin_y=15)
    if "hp" in regions:
        # Standalone TFT places HP on the right scoreboard (far from bottom HUD);
        # keep it separate so hud_numbers does not span the whole screen or overlap redaction.
        rects["hud_hp"] = union_rect([regions["hp"]], margin_x=15, margin_y=12)
    if "stage" in regions:
        rects["hud_stage"] = union_rect([regions["stage"]], margin_x=20, margin_y=10)
    aug = pick(AUGMENT_REGIONS)
    if aug:
        rects["augment_area"] = union_rect(aug, margin_x=20, margin_y=15)
    rects["trait_panel"] = list(TRAIT_PANEL_RECT)
    rects["bench_strip"] = list(BENCH_STRIP_RECT)
    rects["item_bench"] = list(ITEM_BENCH_RECT)
    return rects


def cheap_strip_rects(regions: dict[str, Rect]) -> dict[str, Rect]:
    """Rects hashed every cheap tick: shop strip + stage strip + gold area."""
    rects: dict[str, Rect] = {}
    shop = crop_rects(regions).get("shop_strip")
    if shop:
        rects["shop_strip"] = shop
    if "stage" in regions:
        rects["stage_strip"] = list(regions["stage"])
    if "gold" in regions:
        rects["gold_area"] = list(regions["gold"])
    return rects


def frame_std(frame: Image.Image) -> float:
    """Grayscale pixel std-dev; near 0 means a black/flat frame."""
    try:
        import numpy as np

        return float(np.asarray(frame.convert("L"), dtype=np.float64).std())
    except Exception:
        extrema = frame.convert("L").getextrema()
        return float(extrema[1] - extrema[0]) / 4.0


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(float(ordered[0]), 3)
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    frac = rank - low
    return round(float(ordered[low] * (1 - frac) + ordered[high] * frac), 3)


# --- Windows helpers (all best-effort, never raise) ----------------------------

_TFT_GAME_EXES = frozenset({"tftclient-win64-shipping.exe", "league of legends.exe"})
_TFT_EXACT_TITLES = frozenset({"tft", "teamfight tactics", "đấu trường chân lý"})
_NON_GAME_WINDOW_CLASSES = frozenset({
    "chrome_widgetwin_1", "mozillawindowclass", "notepad", "cabinetwclass",
    "consolewindowclass", "cascadia_hosting_window_class",
})


def is_tft_game_window(title: str, exe_path: str = "", class_name: str = "") -> bool:
    """Recognise both the standalone TFT client ('TFT  ' / UnrealWindow) and
    the League of Legends client (RiotWindowClass) using ONLY window title and
    Win32 class name — never opens a handle to the game process.

    `exe_path` is supported purely for offline/caller metadata using
    cross-platform `ntpath.basename` (works identically on Linux and Windows).
    """
    import ntpath

    t = (title or "").strip().lower()
    cls = (class_name or "").strip().lower()
    if cls == "riotwindowclass":
        return True
    if cls == "unrealwindow" and (
        t in _TFT_EXACT_TITLES
        or "tft" in t
        or "teamfight tactics" in t
        or "đấu trường chân lý" in t
    ):
        return True
    if cls not in _NON_GAME_WINDOW_CLASSES:
        if (
            t in _TFT_EXACT_TITLES
            or "league of legends" in t
            or "teamfight tactics" in t
            or "đấu trường chân lý" in t
        ):
            return True
    if exe_path:
        exe_name = ntpath.basename(exe_path.replace("/", "\\")).strip().lower()
        if exe_name in _TFT_GAME_EXES:
            return True
    return False


def win32_foreground_info() -> dict[str, Any] | None:
    """Foreground window title/class/rects via ctypes; None off-Windows/failure.

    Strictly read-only window query: GetForegroundWindow + GetWindowTextW +
    GetClassNameW + GetWindowRect + GetClientRect/ClientToScreen. Never opens
    any handle to the game process (Vanguard-safe).
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetClientRect.restype = wintypes.BOOL
        user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        user32.ClientToScreen.restype = wintypes.BOOL
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return {"available": True, "is_game": False, "title": "",
                    "class_name": "", "rect": None, "client_rect": None}
        length = user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(max(length + 1, 1))
        user32.GetWindowTextW(hwnd, buffer, len(buffer))
        title = buffer.value or ""
        cbuf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cbuf, len(cbuf))
        class_name = cbuf.value or ""

        def _rect(struct: Any) -> list[int]:
            return [int(struct.left), int(struct.top),
                    int(struct.right - struct.left),
                    int(struct.bottom - struct.top)]

        window_rect = wintypes.RECT()
        rect = _rect(window_rect) if user32.GetWindowRect(
            hwnd, ctypes.byref(window_rect)) else None
        client_rect = None
        client = wintypes.RECT()
        if user32.GetClientRect(hwnd, ctypes.byref(client)):
            origin = wintypes.POINT(client.left, client.top)
            if user32.ClientToScreen(hwnd, ctypes.byref(origin)):
                client_rect = [int(origin.x), int(origin.y),
                               int(client.right - client.left),
                               int(client.bottom - client.top)]
        return {
            "available": True,
            "is_game": is_tft_game_window(title, class_name=class_name),
            "title": title,
            "class_name": class_name,
            "rect": rect,
            "client_rect": client_rect,
        }
    except Exception:
        return None


def has_tft_game_window() -> bool | None:
    """True when ANY visible top-level TFT / League game window exists on Windows,
    False when none exists, or None off-Windows / on API error.

    Uses pure Win32 EnumWindows + IsWindowVisible + GetWindowTextW + GetClassNameW
    (adapted from reference-repos/Remus3_Amberstone/core/game_window.py and
    reference-repos/juliu-afk_tft-copilot/tft_copilot/perception/win_grabber.py,
    strictly with ZERO process handles — Vanguard-safe).
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int

        found = [False]

        def _cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            tlen = user32.GetWindowTextLengthW(hwnd)
            tbuf = ctypes.create_unicode_buffer(max(tlen + 1, 1))
            if tlen > 0:
                user32.GetWindowTextW(hwnd, tbuf, len(tbuf))
            cbuf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cbuf, len(cbuf))
            if is_tft_game_window(tbuf.value or "", class_name=cbuf.value or ""):
                found[0] = True
                return False  # stop enumeration early
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
        return found[0]
    except Exception:
        return None


def win32_cursor_position() -> list[int] | None:
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        point = wintypes.POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(point)):
            return [int(point.x), int(point.y)]
    except Exception:
        pass
    return None


def setup_capture_platform() -> dict[str, Any]:
    """DPI awareness + BELOW_NORMAL priority on Windows (best-effort).

    Must run before mss is initialised so screenshot coordinates are
    physical pixels. Returns a small report for system_info.json.
    """
    report: dict[str, Any] = {
        "dpi_awareness": "not_applicable",
        "process_priority": "not_applicable",
    }
    if sys.platform != "win32":
        return report
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 == (HANDLE)-4.
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            report["dpi_awareness"] = "per_monitor_aware_v2"
        else:
            try:
                # PROCESS_PER_MONITOR_DPI_AWARE == 2.
                if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:
                    report["dpi_awareness"] = "per_monitor_aware"
                else:
                    raise OSError("SetProcessDpiAwareness failed")
            except Exception:
                report["dpi_awareness"] = (
                    "system_aware" if user32.SetProcessDPIAware() else "failed"
                )
    except Exception as ex:  # noqa: BLE001 - best-effort platform setup
        report["dpi_awareness"] = f"failed: {ex}"
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        # Proper 64-bit HANDLE argtypes/restype: default c_int truncates
        # GetCurrentProcess()'s -1 pseudo-handle on 64-bit Windows, causing
        # SetPriorityClass to fail with ERROR_INVALID_HANDLE.
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.SetPriorityClass.restype = wintypes.BOOL
        # BELOW_NORMAL_PRIORITY_CLASS == 0x00004000.
        ok = kernel32.SetPriorityClass(
            kernel32.GetCurrentProcess(), 0x00004000)
        report["process_priority"] = "below_normal" if ok else "failed"
    except Exception as ex:  # noqa: BLE001
        report["process_priority"] = f"failed: {ex}"
    return report


def start_f8_listener(callback: Callable[[], None]) -> Callable[[], None] | None:
    """Listen-only F8 hotkey (RegisterHotKey thread, `keyboard` fallback).

    Returns a stop callable, or None when no listener could be installed.
    Never sends input; the callback only flags a manual capture request.
    """
    if sys.platform == "win32":
        stop = _start_win32_f8_listener(callback)
        if stop is not None:
            return stop
    try:
        import keyboard  # type: ignore

        handle = keyboard.add_hotkey("f8", callback)

        def _stop_keyboard() -> None:
            try:
                keyboard.remove_hotkey(handle)
            except Exception:
                pass

        return _stop_keyboard
    except Exception:
        return None


def _start_win32_f8_listener(
    callback: Callable[[], None],
) -> Callable[[], None] | None:
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return None
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    ready = threading.Event()
    state: dict[str, Any] = {"ok": False, "thread_id": None}
    wm_hotkey = 0x0312
    wm_quit = 0x0012
    vk_f8 = 0x77
    hotkey_id = 8

    def _loop() -> None:
        state["thread_id"] = kernel32.GetCurrentThreadId()
        state["ok"] = bool(user32.RegisterHotKey(None, hotkey_id, 0, vk_f8))
        ready.set()
        if not state["ok"]:
            return
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == wm_hotkey and msg.wParam == hotkey_id:
                    try:
                        callback()
                    except Exception:
                        pass
        finally:
            user32.UnregisterHotKey(None, hotkey_id)

    thread = threading.Thread(target=_loop, daemon=True, name="vn-capture-f8")
    thread.start()
    if not ready.wait(timeout=1.0):
        # Stop a late-registering worker so it unregisters F8 instead of leaking.
        for _attempt in range(5):
            try:
                tid = state["thread_id"] or thread.ident
                if tid:
                    user32.PostThreadMessageW(tid, wm_quit, 0, 0)
            except Exception:
                pass
            thread.join(timeout=0.2)
            if not thread.is_alive():
                break
        return None
    if not state["ok"]:
        return None

    def _stop() -> None:
        try:
            if state["thread_id"]:
                user32.PostThreadMessageW(state["thread_id"], wm_quit, 0, 0)
        except Exception:
            pass
        thread.join(timeout=1.0)

    return _stop


def _shop_signature(snap: HudSnapshot) -> tuple:
    """Identity of the visible shop, for akali/empty dedupe."""
    slots = snap.shop_slots or []
    names = tuple(
        (s.get("name") or (s.get("template") or {}).get("name") or "")
        for s in slots
    ) or tuple(e.get("name", "") for e in snap.shop)
    return (snap.stage, names)


def _slot_is_empty(slot: dict) -> bool:
    tpl = slot.get("template") or {}
    if tpl.get("is_empty"):
        return True
    # OCR-empty counts only when we actually have per-slot detail; a slot
    # OCR read as text but unmatched is NOT empty, just unrecognized.
    return slot.get("name") is None and not (slot.get("ocr_raw") or "").strip()


def _slot_cost(slot: dict) -> float | None:
    cost = slot.get("cost")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool):
        return float(cost)
    tpl_cost = (slot.get("template") or {}).get("cost")
    if isinstance(tpl_cost, (int, float)) and not isinstance(tpl_cost, bool):
        return float(tpl_cost)
    return None


@dataclass
class TriggerEngine:
    """Pure trigger/dedupe/cap logic, injected-clock friendly for tests.

    ``observe`` returns the trigger names for a capture to save NOW, or []
    to skip this poll. State only advances when a capture is accepted, so
    a trigger blocked by the minimum interval persists to the next poll
    instead of being lost. ``next_due_at`` lets the session wake up for
    scheduled captures (stage-change delay, augment burst, periodic).
    """

    max_captures: int = MAX_CAPTURES
    counts: Counter = field(default_factory=Counter)
    total: int = 0
    _started_at: float | None = None
    _last_stage: str | None = None
    _pending_stage: str | None = None
    _pending_stage_due: float | None = None
    _augment_stage: str | None = None
    _augment_due_times: list[float] = field(default_factory=list)
    _augment_counts: Counter = field(default_factory=Counter)
    _last_augment_at: float | None = None
    _last_augment_hash: Any = None
    _gold_low_active: bool = False
    _mixed_active: bool = False
    _akali_signatures: set = field(default_factory=set)
    _empty_signatures: set = field(default_factory=set)
    _last_shop_hash: Any = None
    _last_shop_changed_at: float | None = None
    _last_periodic_at: float | None = None
    _last_capture_at: float | None = None

    def start(self, now: float) -> None:
        if self._started_at is None:
            self._started_at = now

    def _elapsed(self, now: float) -> float:
        self.start(now)
        return max(0.0, now - float(self._started_at))

    def next_due_at(self) -> float | None:
        """Next scheduled capture time (stage delay / augment / periodic)."""
        dues: list[float] = []
        if self._pending_stage is not None and self._pending_stage_due is not None:
            due = self._pending_stage_due
            if self._last_capture_at is not None:
                due = max(due, self._last_capture_at + MIN_CAPTURE_INTERVAL_SECONDS)
            dues.append(due)
        if self._augment_due_times and self._augment_stage is not None:
            if self._augment_counts[self._augment_stage] < AUGMENT_MAX_PER_STAGE:
                dues.append(self._augment_due_times[0])
        if (
            self._last_periodic_at is not None
            and self.counts["periodic"] < PERIODIC_CAP
        ):
            due = self._last_periodic_at + PERIODIC_INTERVAL_SECONDS
            if self._last_capture_at is not None:
                due = max(due, self._last_capture_at + MIN_CAPTURE_INTERVAL_SECONDS)
            dues.append(due)
        return min(dues) if dues else None

    def _accept_special(self, triggers: list[str], now: float) -> list[str]:
        """Accept manual/diagnostic captures (bypass OCR gate + min interval)."""
        self.start(now)
        if self.total >= self.max_captures:
            return []
        accepted = []
        for trig in triggers:
            cap = TRIGGER_CAPS.get(trig)
            if cap is None or self.counts[trig] < cap:
                accepted.append(trig)
        if not accepted:
            return []
        self.total += 1
        self._last_capture_at = now
        for trig in accepted:
            self.counts[trig] += 1
        return accepted

    def observe_manual(self, now: float) -> list[str]:
        return self._accept_special(["manual_f8"], now)

    def observe_diagnostic(self, now: float, kind: str = "ocr_blind_diagnostic") -> list[str]:
        return self._accept_special([kind], now)

    def observe(
        self,
        snap: HudSnapshot,
        now: float,
        shop_hash: Any = None,
        augment_hash: Any = None,
        manual: bool = False,
    ) -> list[str]:
        self.start(now)
        if manual:
            return self.observe_manual(now)
        if snap.stage is None or snap.gold is None:
            return []  # not in game / OCR blind (diagnostic path handles it)
        if self.total >= self.max_captures:
            return []
        if self._last_periodic_at is None:
            self._last_periodic_at = now

        slots = snap.shop_slots or snap.shop
        candidates: list[str] = []

        # Akali (priority): deduped per distinct shop, capped.
        has_akali = any(s.get("name") == "Akali" for s in slots)
        sig = _shop_signature(snap)
        if (
            has_akali
            and sig not in self._akali_signatures
            and self.counts["akali_in_shop"] < AKALI_CAP
        ):
            candidates.append("akali_in_shop")

        # Augment burst: scheduled frames at entry+0.5s/+2.5s, plus an
        # extra frame when the augment area changes strongly (reroll).
        augment_scheduled = False
        if snap.stage in AUGMENT_STAGES:
            if self._augment_stage != snap.stage:
                self._augment_stage = snap.stage
                self._augment_due_times = [
                    now + offset for offset in AUGMENT_SCHEDULE_SECONDS
                ]
                self._last_augment_hash = None
            augment_count = self._augment_counts[snap.stage]
            augment_scheduled = bool(
                self._augment_due_times
                and now >= self._augment_due_times[0]
                and augment_count < AUGMENT_MAX_PER_STAGE
            )
            augment_reroll = bool(
                augment_hash is not None
                and self._last_augment_hash is not None
                and dhash_distance(augment_hash, self._last_augment_hash)
                > AUGMENT_REROLL_DHASH_DISTANCE
                and augment_count < AUGMENT_MAX_PER_STAGE
                and (
                    self._last_augment_at is None
                    or now - self._last_augment_at
                    >= AUGMENT_REROLL_MIN_INTERVAL_SECONDS
                )
            )
            if augment_scheduled or augment_reroll:
                candidates.append("augment_stage")
        else:
            self._augment_stage = None
            self._augment_due_times = []
            augment_reroll = False

        # Low gold / grayed / unaffordable: entering edge only.
        costs = [_slot_cost(s) for s in slots]
        gold_low = (
            snap.gold <= GOLD_LOW_MAX
            or any(s.get("grayed") for s in slots)
            or any(c is not None and c > snap.gold for c in costs)
        )
        if gold_low and not self._gold_low_active:
            candidates.append("gold_low_grayed")

        # Mixed lit/gray shop: some slots affordable, some not — the best
        # single frame for calibrating the grayed metric. Entering edge.
        has_affordable = any(c is not None and c <= snap.gold for c in costs)
        has_unaffordable = any(
            (c is not None and c > snap.gold) or s.get("grayed")
            for s, c in zip(slots, costs)
        )
        mixed = has_affordable and has_unaffordable
        if (
            mixed
            and not self._mixed_active
            and self.counts["mixed_lit_gray"] < MIXED_LIT_GRAY_CAP
        ):
            candidates.append("mixed_lit_gray")

        # Empty slot: deduped per distinct shop, capped.
        empty_slots = tuple(
            s.get("slot") for s in (snap.shop_slots or []) if _slot_is_empty(s)
        )
        empty_sig = (sig, empty_slots)
        if (
            empty_slots
            and empty_sig not in self._empty_signatures
            and self.counts["empty_slot"] < EMPTY_SLOT_CAP
        ):
            candidates.append("empty_slot")

        # Shop changed (dHash), rate-limited, with a late-game reserve:
        # at most 15 before 15 minutes elapsed or level 7, so early roll
        # spam cannot starve late-game states of the 25 cap.
        reserve_unlocked = (
            self._elapsed(now) >= SHOP_CHANGED_RESERVE_UNLOCK_SECONDS
            or (snap.level is not None and snap.level >= SHOP_CHANGED_RESERVE_UNLOCK_LEVEL)
        )
        shop_allowance = SHOP_CHANGED_CAP if reserve_unlocked else SHOP_CHANGED_EARLY_CAP
        shop_changed = (
            shop_hash is not None
            and self._last_shop_hash is not None
            # Gradient distance only: the exact pixel checksum in
            # dhash_same flips on card animation/pair-glow, which would
            # burn the shop_changed cap on noise.
            and dhash_distance(shop_hash, self._last_shop_hash) > 12
            and self.counts["shop_changed"] < shop_allowance
            and (
                self._last_shop_changed_at is None
                or now - self._last_shop_changed_at
                >= SHOP_CHANGED_MIN_INTERVAL_SECONDS
            )
        )
        if shop_changed:
            candidates.append("shop_changed")

        # Periodic heartbeat while in game.
        if (
            now - self._last_periodic_at >= PERIODIC_INTERVAL_SECONDS
            and self.counts["periodic"] < PERIODIC_CAP
        ):
            candidates.append("periodic")

        # Stage change: delayed 1.2s after first sighting (transition
        # blur / carousel), unless another trigger fires sooner — then
        # this capture covers the new stage too.
        if self._pending_stage is not None:
            if snap.stage == self._last_stage:
                self._pending_stage = None
                self._pending_stage_due = None
            elif snap.stage != self._pending_stage:
                self._pending_stage = snap.stage
                self._pending_stage_due = now + STAGE_CHANGE_DELAY_SECONDS
        elif snap.stage != self._last_stage:
            self._pending_stage = snap.stage
            self._pending_stage_due = now + STAGE_CHANGE_DELAY_SECONDS
        if self._pending_stage is not None and (
            candidates
            or (
                self._pending_stage_due is not None
                and now >= self._pending_stage_due
            )
        ):
            candidates.append("stage_change")

        if not candidates:
            # Track state exits even without a capture, so re-entering
            # later fires again.
            if not gold_low:
                self._gold_low_active = False
            if not mixed:
                self._mixed_active = False
            if shop_hash is not None and self._last_shop_hash is None:
                self._last_shop_hash = shop_hash
            return []

        # Minimum interval between captures; augment burst frames bypass
        # it (their own schedule is tighter than 3s by design).
        if (
            self._last_capture_at is not None
            and now - self._last_capture_at < MIN_CAPTURE_INTERVAL_SECONDS
            and "augment_stage" not in candidates
        ):
            return []

        # Accept: advance all state.
        self.total += 1
        self._last_capture_at = now
        self._last_stage = snap.stage
        self._pending_stage = None
        self._pending_stage_due = None
        self._gold_low_active = gold_low
        self._mixed_active = mixed
        if shop_hash is not None:
            self._last_shop_hash = shop_hash
        for trig in candidates:
            self.counts[trig] += 1
        if "augment_stage" in candidates:
            self._augment_counts[snap.stage] += 1
            self._last_augment_at = now
            if augment_hash is not None:
                self._last_augment_hash = augment_hash
            if augment_scheduled and self._augment_due_times:
                self._augment_due_times.pop(0)
        if "akali_in_shop" in candidates:
            self._akali_signatures.add(sig)
        if "empty_slot" in candidates:
            self._empty_signatures.add(empty_sig)
        if "shop_changed" in candidates:
            self._last_shop_changed_at = now
        if "periodic" in candidates:
            self._last_periodic_at = now
        return candidates


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def snapshot_metadata(snap: HudSnapshot) -> dict[str, Any]:
    """JSON-able HUD/shop/augment read for one capture's metadata file."""
    slots = []
    for s in snap.shop_slots or []:
        tpl = s.get("template") or {}
        slots.append({
            "slot": s.get("slot"),
            "ocr_raw": s.get("ocr_raw", ""),
            "ocr_details": s.get("ocr_details"),
            "name": s.get("name"),
            "cost": s.get("cost"),
            "variant": s.get("variant"),
            "grayed": s.get("grayed"),
            "grayed_metric": s.get("grayed_metric"),
            "grayed_ratio": s.get("grayed_ratio"),
            "template": {
                "key": tpl.get("key"),
                "name": tpl.get("name"),
                "cost": tpl.get("cost"),
                "score": tpl.get("score"),
                "margin": tpl.get("margin"),
                "zone": tpl.get("zone"),
                "is_empty": tpl.get("is_empty"),
                "mean": tpl.get("mean"),
                "std": tpl.get("std"),
                "ref_saturation": tpl.get("ref_saturation"),
            } if tpl else None,
        })
    if not slots:  # reader without per-slot detail (tests / old paths)
        slots = [{
            "slot": e.get("slot"), "ocr_raw": "", "ocr_details": None,
            "name": e.get("name"),
            "cost": e.get("cost"), "variant": e.get("variant"),
            "grayed": e.get("grayed"), "grayed_metric": e.get("grayed_metric"),
            "grayed_ratio": e.get("grayed_ratio"),
            "template": e.get("template"),
        } for e in snap.shop]
    return {
        "stage": snap.stage,
        "gold": snap.gold,
        "level": snap.level,
        "xp": snap.xp,
        "xp_max": snap.xp_max,
        "hp": snap.hp,
        "raw_texts": dict(snap.raw_texts),
        "ocr_details": _jsonable(getattr(snap, "ocr_details", {}) or {}),
        "shop_slots": _jsonable(slots),
        "augments": _jsonable(snap.augments),
        "raw_log": list(snap.raw_log),
    }


def _windows_dpi_scale() -> float | None:
    """Windows DPI scale (1.0 = 100%) via ctypes; None elsewhere/failure."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        dpi = ctypes.windll.user32.GetDpiForSystem()
        return round(dpi / 96.0, 4) if dpi else None
    except Exception:
        return None


def _module_version(name: str) -> str | None:
    try:
        from importlib import metadata

        return metadata.version(name)
    except Exception:
        try:
            mod = __import__(name)
            return str(getattr(mod, "__version__", "installed"))
        except Exception:
            return None


def collect_system_info(
    *,
    screen_resolution: tuple[int, int] | None = None,
    config_path: str | Path | None = None,
    template_manifest: dict | None = None,
    monitors: list | None = None,
    selected_monitor: dict | None = None,
    platform_setup: dict | None = None,
    foreground_window: dict | None = None,
    redact_enabled: bool = True,
) -> dict[str, Any]:
    config_contents: Any = None
    if config_path is not None and os.path.isfile(str(config_path)):
        try:
            with open(str(config_path), encoding="utf-8") as f:
                config_contents = json.load(f)
        except Exception as ex:  # noqa: BLE001 - record, never crash capture
            config_contents = {"_error": str(ex)}
    cv2_version = None
    try:
        import cv2  # type: ignore

        cv2_version = str(cv2.__version__)
    except Exception:
        cv2_version = None
    return {
        "coach_version": __version__,
        "os": platform.platform(),
        "python_version": sys.version,
        "cv2_version": cv2_version,
        "rapidocr_version": _module_version("rapidocr-onnxruntime"),
        "screen_resolution": list(screen_resolution) if screen_resolution else None,
        "windows_dpi_scale": _windows_dpi_scale(),
        "monitors": monitors,
        "selected_monitor": selected_monitor,
        "platform_setup": platform_setup,
        "foreground_window": foreground_window,
        "redact_enabled": redact_enabled,
        "config_regions": config_contents,
        "template_manifest": template_manifest,
    }


README_TEXT = """TFT VN Coach — dữ liệu chụp tự động (--capture)
==================================================

Thư mục/zip này chứa ảnh chụp màn hình + dữ liệu đọc được trong 1 trận,
để hiệu chỉnh tọa độ vùng đọc và ngưỡng nhận diện (Giai đoạn 0).

CẢNH BÁO RIÊNG TƯ: ảnh toàn màn hình và các dải ảnh rộng (band_*) đã được
che đen tự động ở cột tên bảng điểm và góc dưới-phải (trừ khi chạy với
--no-redact), nhưng vẫn có thể hiện TÊN TÀI KHOẢN, khung chat và mọi thứ
khác trên màn hình lúc chụp. Hãy mở xem trước khi gửi, và chỉ gửi cho
người bạn tin tưởng. Chỉ nên chụp bằng tài khoản phụ, tắt hiển thị tên
người chơi trong cài đặt TFT nếu được, và tránh gõ chat trong lúc chụp.

Nội dung:
- index.json          : danh sách mọi lượt chụp + đếm theo trigger +
                        tóm tắt thời gian grab/OCR/template (p50/p95)
- system_info.json    : hệ điều hành, Python, cv2/rapidocr, độ phân giải,
                        DPI scaling, danh sách màn hình + màn hình đã chọn,
                        cấu hình vùng đọc, manifest template
- NNN_full.jpg        : ảnh toàn màn hình (JPEG 95, 4:4:4) của lượt chụp NNN
- NNN_band_*.png      : dải ảnh lossless biên rộng (dưới/trên/trái)
- NNN_<vùng>.png      : ảnh cắt lossless từng vùng (shop_strip, hud_numbers,
                        hud_stage, augment_area, trait_panel, bench_strip,
                        item_bench) — tọa độ trait/bench/item là ước lượng;
                        ảnh cắt vùng đo KHÔNG bị che đen
- NNN.json            : metadata lượt chụp (trigger, vòng/vàng/cấp/máu,
                        OCR thô + đã parse + box/confidence, từng ô shop kèm
                        điểm template/ô xám/biến thể Akali, dHash, thời gian
                        grab/OCR/template, cửa sổ game, vị trí chuột, vùng
                        đã che đen, tên file)
"""


@dataclass
class CaptureSession:
    """One --capture run: tiered poll, trigger, save, package.

    ``frame_provider()`` returns a PIL Image (raise StopIteration to end,
    used by tests); or pass ``frame_provider_factory`` so platform setup
    (DPI awareness / priority) runs before the provider (mss) is created.
    ``snapshot_reader(frame)`` returns a HudSnapshot. ``clock``/``sleep``,
    ``foreground_provider``, ``manual_event``/``hotkey_starter`` and
    ``platform_setup`` are injectable so tests run headless and fast.
    """

    root_dir: Path
    regions: dict[str, Rect]
    frame_provider: Callable[[], Image.Image] | None = None
    snapshot_reader: Callable[[Image.Image], HudSnapshot] | None = None
    config_path: str | Path | None = None
    template_manifest: dict | None = None
    poll_interval: float = POLL_INTERVAL_SECONDS
    max_captures: int = MAX_CAPTURES
    max_seconds: float = MAX_SESSION_SECONDS
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    log: Callable[[str], None] = print
    started_at: datetime = field(default_factory=datetime.now)
    frame_provider_factory: Callable[[], Callable[[], Image.Image]] | None = None
    foreground_provider: Callable[[], Any] | None = None
    manual_event: Any = None
    hotkey_starter: Callable[[Callable[[], None]], Callable[[], None] | None] | None = None
    enable_hotkey: bool = True
    redact: bool = True
    platform_setup: Callable[[], dict[str, Any]] | None = None
    cursor_provider: Callable[[], list[int] | None] | None = None

    def __post_init__(self) -> None:
        self.root_dir = Path(self.root_dir)
        stamp = self.started_at.strftime("%Y%m%d-%H%M%S")
        self.session_dir = self.root_dir / f"capture-{stamp}"
        suffix = 2
        while self.session_dir.exists():
            self.session_dir = self.root_dir / f"capture-{stamp}-{suffix}"
            suffix += 1
        self.engine = TriggerEngine(max_captures=self.max_captures)
        self.captures: list[dict[str, Any]] = []
        self._screen_resolution: tuple[int, int] | None = None
        self._waiting_printed = False
        self._stop_reason = "ctrl_c"
        self._manual_event_injected = self.manual_event is not None
        if self.manual_event is None:
            self.manual_event = threading.Event()
        self._hotkey_stop: Callable[[], None] | None = None
        self._platform_report: dict[str, Any] | None = None
        self._foreground_info: dict[str, Any] | None = None
        self._last_snap: HudSnapshot | None = None
        self._last_expensive_at: float | None = None
        self._prev_cheap_hashes: dict[str, Any] = {}
        self._blind_since: float | None = None
        self._last_diagnostic_at: float | None = None
        self._black_streak = 0
        self._black_warned = False
        self._black_diagnostic_saved = False
        self._atexit_registered = False

    # -- platform / provider / hotkey -----------------------------------------
    def _setup_platform(self) -> None:
        try:
            setup = self.platform_setup or setup_capture_platform
            self._platform_report = setup() or {}
        except Exception as ex:  # noqa: BLE001 - best-effort platform setup
            self._platform_report = {"error": str(ex)}

    def _ensure_provider(self) -> Callable[[], Image.Image]:
        if self.frame_provider is None:
            if self.frame_provider_factory is None:
                raise RuntimeError("CaptureSession needs a frame provider")
            self.frame_provider = self.frame_provider_factory()
        return self.frame_provider

    def _provider_info(self) -> dict[str, Any]:
        info_fn = getattr(self.frame_provider, "info", None)
        if callable(info_fn):
            try:
                return info_fn() or {}
            except Exception:
                return {}
        return {}

    def _prepare_provider(self, foreground: dict[str, Any] | None) -> None:
        provider = self._ensure_provider()
        prepare = getattr(provider, "prepare", None)
        if callable(prepare):
            try:
                prepare(foreground)
                return
            except Exception:
                pass
        setter = getattr(provider, "set_game_window_rect", None)
        if callable(setter):
            try:
                setter((foreground or {}).get("rect"))
            except Exception:
                pass

    def _start_hotkey(self) -> None:
        if not self.enable_hotkey:
            self.log("Phím F8 chụp tay: đã tắt.")
            return
        if self.hotkey_starter is not None:
            starter = self.hotkey_starter
        elif self._manual_event_injected:
            return  # external owner drives the event (tests / embedding)
        else:
            starter = start_f8_listener
        try:
            self._hotkey_stop = starter(self.manual_event.set)
        except Exception:
            self._hotkey_stop = None
        if self._hotkey_stop is None:
            self.log(
                "Phím F8 chụp tay: không đăng ký được trên máy này — "
                "chụp tự động vẫn chạy bình thường."
            )
        else:
            self.log("Phím F8: bấm để chụp tay ngay 1 lượt (chỉ nghe phím, không gửi input vào game).")

    def _stop_hotkey(self) -> None:
        if self._hotkey_stop is not None:
            try:
                self._hotkey_stop()
            except Exception:
                pass
            self._hotkey_stop = None

    def _foreground(self) -> dict[str, Any] | None:
        """Normalised foreground info, or None when unavailable (OCR gate)."""
        try:
            if self.foreground_provider is not None:
                raw = self.foreground_provider()
            elif sys.platform == "win32":
                raw = win32_foreground_info()
            else:
                raw = None
        except Exception:
            raw = None
        if raw is None:
            self._foreground_info = None
            return None
        if isinstance(raw, bool):
            info = {"available": True, "is_game": raw, "title": None,
                    "rect": None, "client_rect": None}
        elif isinstance(raw, str):
            info = {"available": True,
                    "is_game": is_tft_game_window(raw),
                    "title": raw, "rect": None, "client_rect": None}
        elif isinstance(raw, dict):
            info = {
                "available": bool(raw.get("available", True)),
                "is_game": bool(raw.get("is_game")),
                "title": raw.get("title"),
                "rect": raw.get("rect"),
                "client_rect": raw.get("client_rect"),
            }
            if not info["available"]:
                self._foreground_info = None
                return None
        else:
            self._foreground_info = None
            return None
        self._foreground_info = info
        return info

    def _cursor(self) -> list[int] | None:
        try:
            if self.cursor_provider is not None:
                return self.cursor_provider()
            return win32_cursor_position()
        except Exception:
            return None

    def _sleep_interruptible(self, seconds: float) -> None:
        remaining = max(0.0, float(seconds))
        while remaining > 0:
            if self.manual_event.is_set():
                return
            chunk = min(0.1, remaining)
            self.sleep(chunk)
            remaining -= chunk

    # -- cheap tier -------------------------------------------------------------
    def _cheap_hashes(
        self, frame: Image.Image
    ) -> tuple[dict[str, Any], dict[str, Any], bool]:
        hashes: dict[str, Any] = {}
        diffs: dict[str, Any] = {}
        changed = False
        for name, rect in cheap_strip_rects(self.regions).items():
            x, y, w, h = clamp_rect(rect, frame.width, frame.height)
            if w <= 0 or h <= 0:
                hashes[name] = None
                diffs[name] = None
                continue
            value = dhash_image(frame.crop((x, y, x + w, y + h)))
            hashes[name] = value
            previous = self._prev_cheap_hashes.get(name)
            diff = (
                dhash_distance(value, previous) if previous is not None else None
            )
            diffs[name] = diff
            if diff is not None and diff > CHEAP_DHASH_THRESHOLDS.get(name, 4):
                changed = True
        if not self._prev_cheap_hashes:
            changed = True  # first frame always gets an expensive read
        return hashes, diffs, changed

    @staticmethod
    def _dhash_metadata(
        hashes: dict[str, Any], diffs: dict[str, Any]
    ) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name, value in hashes.items():
            if value is None:
                out[name] = None
            else:
                out[name] = {
                    "bits_hex": hex(int(value[0])),
                    "checksum": [int(value[1][0]), int(value[1][1])],
                    "diff_from_previous": diffs.get(name),
                }
        return out

    # -- saving ---------------------------------------------------------------
    def _save_capture(
        self,
        frame: Image.Image,
        snap: HudSnapshot,
        triggers: list[str],
        *,
        timing_ms: dict[str, float] | None = None,
        cheap_hashes: dict[str, Any] | None = None,
        cheap_diffs: dict[str, Any] | None = None,
        foreground: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.session_dir.mkdir(parents=True, exist_ok=True)
        seq = len(self.captures) + 1
        prefix = f"{seq:03d}"
        files: dict[str, str] = {}

        redact_rects = redaction_rects(self.regions) if self.redact else []
        display_frame = (
            apply_redaction(frame, redact_rects) if redact_rects
            else frame.convert("RGB")
        )
        full_name = f"{prefix}_full.jpg"
        display_frame.save(
            self.session_dir / full_name,
            format="JPEG", quality=95, subsampling=0,
        )
        files["full"] = full_name

        band_rects_used: dict[str, Rect] = {}
        for name, rect in BAND_RECTS.items():
            clamped = clamp_rect(rect, frame.width, frame.height)
            band_rects_used[name] = clamped
            if clamped[2] <= 0 or clamped[3] <= 0:
                continue
            x, y, w, h = clamped
            fname = f"{prefix}_{name}.png"
            display_frame.crop((x, y, x + w, y + h)).save(
                self.session_dir / fname, format="PNG"
            )
            files[name] = fname

        # Tight measurement crops come from the ORIGINAL frame and are
        # never redacted; record any geometric overlap for transparency.
        rects_used: dict[str, Rect] = {}
        tight_overlap: list[str] = []
        for name, rect in crop_rects(self.regions).items():
            clamped = clamp_rect(rect, frame.width, frame.height)
            rects_used[name] = clamped
            if any(rects_overlap(clamped, r) for r in redact_rects):
                tight_overlap.append(name)
            if clamped[2] <= 0 or clamped[3] <= 0:
                continue
            x, y, w, h = clamped
            fname = f"{prefix}_{name}.png"
            frame.crop((x, y, x + w, y + h)).convert("RGB").save(
                self.session_dir / fname, format="PNG"
            )
            files[name] = fname

        snap_timings = dict(getattr(snap, "timings_ms", {}) or {})
        timing = {
            "grab_ms": round(float((timing_ms or {}).get("grab_ms", 0.0)), 3),
            "ocr_ms": round(float(snap_timings.get("ocr_ms", 0.0) or 0.0), 3),
            "template_ms": round(
                float(snap_timings.get("template_ms", 0.0) or 0.0), 3),
        }
        reader_total = float(snap_timings.get("total_ms", 0.0) or 0.0)
        timing["total_ms"] = round(
            float((timing_ms or {}).get(
                "total_ms", timing["grab_ms"] + reader_total)), 3)

        meta = {
            "seq": seq,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "triggers": triggers,
            "frame_size": [frame.width, frame.height],
            "regions": {k: list(v) for k, v in self.regions.items()},
            "crop_rects": rects_used,
            "band_rects": band_rects_used,
            "files": files,
            "timing_ms": timing,
            "dhash": self._dhash_metadata(cheap_hashes or {}, cheap_diffs or {}),
            "window": {
                "title": (foreground or {}).get("title"),
                "rect": (foreground or {}).get("rect"),
                "client_rect": (foreground or {}).get("client_rect"),
                "is_game_foreground": (foreground or {}).get("is_game"),
            },
            "cursor": self._cursor(),
            "monitor": self._provider_info().get("selected_monitor"),
            "redaction": {
                "enabled": bool(self.redact),
                "redacted": bool(redact_rects),
                "rects": redact_rects,
                "tight_crop_overlap": tight_overlap,
                "note": (
                    "Ảnh cắt vùng đo (tight crops) không bị che đen; "
                    "chỉ full/band bị che."
                    if tight_overlap else
                    "Ảnh cắt vùng đo không chồng vùng che đen."
                ),
            },
            **snapshot_metadata(snap),
        }
        meta_name = f"{prefix}.json"
        self._atomic_write_json(self.session_dir / meta_name, meta)
        meta["metadata_file"] = meta_name
        self.captures.append(meta)
        # Incremental index: an abrupt kill still leaves a usable folder.
        try:
            self._write_session_files()
        except Exception as ex:  # noqa: BLE001 - capture already saved
            self.log(f"[capture] Ghi index lỗi ({ex}) — ảnh vẫn đã lưu.")
        return meta

    @staticmethod
    def _atomic_write_json(path: Path, payload: Any) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_jsonable(payload), f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)

    @staticmethod
    def _atomic_write_text(path: Path, text: str) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)

    def _timing_summary(self) -> dict[str, Any]:
        summary: dict[str, Any] = {}
        for key in ("grab_ms", "ocr_ms", "template_ms", "total_ms"):
            values = [
                float(c["timing_ms"][key])
                for c in self.captures
                if isinstance(c.get("timing_ms"), dict)
                and isinstance(c["timing_ms"].get(key), (int, float))
            ]
            summary[key] = {
                "count": len(values),
                "p50": _percentile(values, 50),
                "p95": _percentile(values, 95),
            }
        return summary

    def _write_session_files(self) -> None:
        self.session_dir.mkdir(parents=True, exist_ok=True)
        index = {
            "coach_version": __version__,
            "started_at": self.started_at.isoformat(timespec="seconds"),
            "stop_reason": self._stop_reason,
            "capture_count": len(self.captures),
            "counts_by_trigger": dict(self.engine.counts),
            "timing_ms_summary": self._timing_summary(),
            "captures": [
                {
                    "seq": c["seq"],
                    "timestamp": c["timestamp"],
                    "triggers": c["triggers"],
                    "stage": c.get("stage"),
                    "gold": c.get("gold"),
                    "timing_ms": c.get("timing_ms"),
                    "metadata_file": c.get("metadata_file"),
                    "files": c.get("files"),
                }
                for c in self.captures
            ],
        }
        self._atomic_write_json(self.session_dir / "index.json", index)
        provider_info = self._provider_info()
        info = collect_system_info(
            screen_resolution=self._screen_resolution,
            config_path=self.config_path,
            template_manifest=self.template_manifest,
            monitors=provider_info.get("monitors"),
            selected_monitor=provider_info.get("selected_monitor"),
            platform_setup=self._platform_report,
            foreground_window=self._foreground_info,
            redact_enabled=self.redact,
        )
        self._atomic_write_json(self.session_dir / "system_info.json", info)
        self._atomic_write_text(self.session_dir / "README.txt", README_TEXT)

    def _atexit_write_index(self) -> None:
        try:
            if self.session_dir.exists():
                self._write_session_files()
        except Exception:
            pass

    def package(self) -> Path:
        """Write session files and zip the folder into the coach root."""
        self._write_session_files()
        stamp = self.started_at.strftime("%Y%m%d-%H%M")
        zip_path = self.root_dir / f"tft-coach-capture-{stamp}.zip"
        suffix = 2
        while zip_path.exists():
            zip_path = self.root_dir / f"tft-coach-capture-{stamp}-{suffix}.zip"
            suffix += 1
        with zipfile.ZipFile(zip_path, "w") as z:
            for path in sorted(self.session_dir.rglob("*")):
                if not path.is_file():
                    continue
                # Images are already compressed; store them. Text/JSON deflate.
                compression = (
                    zipfile.ZIP_STORED
                    if path.suffix.lower() in (".jpg", ".jpeg", ".png")
                    else zipfile.ZIP_DEFLATED
                )
                z.write(
                    path,
                    path.relative_to(self.root_dir),
                    compress_type=compression,
                )
        if self._atexit_registered:
            try:
                atexit.unregister(self._atexit_write_index)
            except Exception:
                pass
            self._atexit_registered = False
        return zip_path

    # -- main loop --------------------------------------------------------------
    def run(self) -> Path:
        self.log("=" * 68)
        self.log("CHỤP TỰ ĐỘNG --capture: chỉ đọc màn hình, không gửi input vào game.")
        self.log("DỪNG BẰNG Ctrl+C trong cửa sổ này để đóng gói zip — ĐỪNG bấm nút X.")
        self.log("Checklist riêng tư: chỉ dùng tài khoản phụ; tắt hiển thị tên")
        self.log("người chơi trong cài đặt TFT nếu được; tránh gõ chat khi chụp.")
        self.log(
            "Che đen tự động: BẬT (cột tên bảng điểm + góc dưới-phải; "
            "ảnh cắt vùng đo không bị che)."
            if self.redact else
            "Che đen tự động: TẮT (--no-redact) — ảnh sẽ hiện tên người chơi."
        )
        self.log("=" * 68)
        self._setup_platform()
        self._ensure_provider()
        self._start_hotkey()
        if not self._atexit_registered:
            atexit.register(self._atexit_write_index)
            self._atexit_registered = True
        try:
            self._write_session_files()
        except Exception as ex:  # noqa: BLE001 - loop can still capture
            self.log(f"[capture] Ghi index ban đầu lỗi ({ex}) — tiếp tục.")
        self.log(
            "Cứ chơi bình thường (tài khoản phụ), coach tự chụp khi cần. "
            "Xong trận bấm Ctrl+C để đóng gói zip."
        )
        start = self.clock()
        self.engine.start(start)
        try:
            while True:
                now = self.clock()
                if now - start >= self.max_seconds:
                    self._stop_reason = "timeout"
                    self.log("Đã đủ 50 phút — tự dừng và đóng gói.")
                    break
                if len(self.captures) >= self.max_captures:
                    self._stop_reason = "max_captures"
                    self.log(f"Đã đủ {self.max_captures} lượt chụp — tự dừng và đóng gói.")
                    break

                manual = bool(self.manual_event.is_set())
                foreground = self._foreground()
                game_foreground = (
                    bool(foreground.get("is_game"))
                    if foreground is not None else None
                )
                if game_foreground is False and not manual:
                    if not self._waiting_printed:
                        self.log(
                            "Cửa sổ game chưa ở phía trước — đang chờ, "
                            "không chụp/OCR để tránh tải máy."
                        )
                        self._waiting_printed = True
                    self._blind_since = None
                    self._sleep_interruptible(NOT_FOREGROUND_SLEEP_SECONDS)
                    continue

                poll_started = self.clock()
                self._prepare_provider(foreground)
                grab_started = time.perf_counter()
                try:
                    frame = self._ensure_provider()()
                except StopIteration:
                    self._stop_reason = "provider_done"
                    break
                except KeyboardInterrupt:
                    raise
                except Exception as ex:  # noqa: BLE001 - one bad grab, keep going
                    self.log(f"[capture] Chụp màn hình lỗi ({ex}) — thử lại lượt sau.")
                    if manual:
                        self.manual_event.clear()
                    self._sleep_interruptible(self.poll_interval)
                    continue
                grab_ms = (time.perf_counter() - grab_started) * 1000.0
                now = self.clock()
                self._screen_resolution = (frame.width, frame.height)

                # Black/flat frame guard (exclusive fullscreen often grabs
                # black via mss): warn once per streak, save at most one
                # diagnostic, never fill the zip with black frames.
                small = frame.resize((480, 270)) if frame.width > 480 else frame
                black = frame_std(small) < BLACK_FRAME_STD_MAX
                if black:
                    self._black_streak += 1
                    if self._black_streak >= BLACK_FRAME_STREAK and not self._black_warned:
                        self.log(
                            "CẢNH BÁO: màn hình chụp được toàn màu đen — hãy chuyển "
                            "game sang chế độ Borderless (không dùng Fullscreen) "
                            "rồi tiếp tục; coach không lưu ảnh đen."
                        )
                        self._black_warned = True
                else:
                    self._black_streak = 0
                    self._black_warned = False

                cheap_hashes, cheap_diffs, cheap_changed = self._cheap_hashes(frame)
                due_at = self.engine.next_due_at()
                due_force = bool(
                    due_at is not None
                    and now >= due_at
                    and (
                        self._last_expensive_at is None
                        or self._last_expensive_at < due_at
                        or now - self._last_expensive_at >= self.poll_interval
                    )
                )
                diagnostic_due_at = None
                if self._blind_since is not None:
                    diagnostic_due_at = self._blind_since + (
                        OCR_BLIND_DIAGNOSTIC_INTERVAL_SECONDS
                    )
                    if self._last_diagnostic_at is not None:
                        diagnostic_due_at = max(
                            diagnostic_due_at,
                            self._last_diagnostic_at
                            + OCR_BLIND_DIAGNOSTIC_INTERVAL_SECONDS,
                        )
                diagnostic_force = bool(
                    diagnostic_due_at is not None and now >= diagnostic_due_at
                )
                expensive = bool(
                    manual
                    or self._last_snap is None
                    or cheap_changed
                    or due_force
                    or diagnostic_force
                    or (black and self._black_streak == BLACK_FRAME_STREAK)
                )

                snap: HudSnapshot | None = None
                triggers: list[str] = []
                if expensive:
                    self._last_expensive_at = now
                    try:
                        if self.snapshot_reader is None:
                            raise RuntimeError("CaptureSession needs a snapshot reader")
                        snap = self.snapshot_reader(frame)
                    except KeyboardInterrupt:
                        raise
                    except Exception as ex:  # noqa: BLE001 - one bad read, keep going
                        self.log(f"[capture] Đọc HUD/shop lỗi ({ex}) — bỏ qua lượt này.")
                        snap = HudSnapshot()
                        snap.raw_log.append(f"snapshot_reader lỗi: {ex}")
                    self._last_snap = snap
                    in_game = snap.stage is not None and snap.gold is not None

                    if game_foreground and not in_game and not black:
                        if self._blind_since is None:
                            self._blind_since = now
                    elif in_game or game_foreground is not True:
                        self._blind_since = None

                    diagnostic_due = bool(
                        game_foreground
                        and not in_game
                        and not black
                        and self._blind_since is not None
                        and now - self._blind_since
                        >= OCR_BLIND_DIAGNOSTIC_INTERVAL_SECONDS
                        and (
                            self._last_diagnostic_at is None
                            or now - self._last_diagnostic_at
                            >= OCR_BLIND_DIAGNOSTIC_INTERVAL_SECONDS
                        )
                    )

                    if black:
                        if not self._black_diagnostic_saved and (
                            manual or self._black_streak >= BLACK_FRAME_STREAK
                        ):
                            wanted = (
                                ["manual_f8"] if manual else []
                            ) + ["black_frame_diagnostic"]
                            triggers = self.engine._accept_special(wanted, now)
                            if triggers:
                                self._black_diagnostic_saved = True
                        elif manual:
                            self.log(
                                "F8: màn hình đang đen và đã có ảnh chẩn đoán "
                                "đen — không lưu thêm ảnh đen."
                            )
                    elif manual:
                        triggers = self.engine.observe(snap, now, manual=True)
                    elif in_game:
                        augment_hash = None
                        if snap.stage in AUGMENT_STAGES:
                            aug_rect = clamp_rect(
                                crop_rects(self.regions).get(
                                    "augment_area",
                                    [0, 0, frame.width, frame.height],
                                ),
                                frame.width, frame.height,
                            )
                            ax, ay, aw, ah = aug_rect
                            if aw > 0 and ah > 0:
                                augment_hash = dhash_image(
                                    frame.crop((ax, ay, ax + aw, ay + ah))
                                )
                        triggers = self.engine.observe(
                            snap,
                            now,
                            shop_hash=cheap_hashes.get("shop_strip"),
                            augment_hash=augment_hash,
                        )
                    elif diagnostic_due:
                        triggers = self.engine.observe_diagnostic(now)
                        if triggers:
                            self._last_diagnostic_at = now

                    if manual:
                        self.manual_event.clear()

                    if triggers:
                        try:
                            meta = self._save_capture(
                                frame,
                                snap,
                                triggers,
                                timing_ms={
                                    "grab_ms": grab_ms,
                                    "total_ms": grab_ms + float(
                                        (snap.timings_ms or {}).get(
                                            "total_ms", 0.0) or 0.0),
                                },
                                cheap_hashes=cheap_hashes,
                                cheap_diffs=cheap_diffs,
                                foreground=foreground,
                            )
                            self.log(
                                f"Đã chụp #{meta['seq']:03d} "
                                f"({', '.join(triggers)}) — vòng {snap.stage}, "
                                f"vàng {snap.gold}."
                            )
                        except Exception as ex:  # noqa: BLE001
                            self.log(f"[capture] Lưu ảnh lỗi ({ex}) — tiếp tục.")
                    elif not in_game and not manual and not black:
                        if not self._waiting_printed:
                            if game_foreground:
                                self.log(
                                    "Đã thấy cửa sổ game nhưng chưa đọc được "
                                    "vòng/vàng — nếu vẫn mù OCR sau 100 giây "
                                    "coach sẽ chụp ảnh chẩn đoán; F8 để chụp ngay."
                                )
                            else:
                                self.log(
                                    "Chưa thấy màn hình trận (chưa đọc được "
                                    "vòng/vàng) — đang chờ vào trận..."
                                )
                            self._waiting_printed = True
                    elif in_game and self._waiting_printed:
                        self.log(
                            f"Đã vào trận (vòng {snap.stage}, vàng {snap.gold}) "
                            "— bắt đầu chụp tự động."
                        )
                        self._waiting_printed = False
                else:
                    if manual:  # defensive: manual always forces expensive
                        self.manual_event.clear()

                self._prev_cheap_hashes = dict(cheap_hashes)

                # Sleep until the next poll, or sooner for a scheduled
                # stage/augment/periodic/diagnostic capture.
                wake_at = poll_started + self.poll_interval
                next_due = self.engine.next_due_at()
                if next_due is not None and next_due > self.clock():
                    wake_at = min(wake_at, next_due)
                if self._blind_since is not None:
                    diag_at = self._blind_since + (
                        OCR_BLIND_DIAGNOSTIC_INTERVAL_SECONDS
                    )
                    if self._last_diagnostic_at is not None:
                        diag_at = max(
                            diag_at,
                            self._last_diagnostic_at
                            + OCR_BLIND_DIAGNOSTIC_INTERVAL_SECONDS,
                        )
                    if diag_at > self.clock():
                        wake_at = min(wake_at, diag_at)
                self._sleep_interruptible(wake_at - self.clock())
        except KeyboardInterrupt:
            self._stop_reason = "ctrl_c"
            self.log("Đã nhận Ctrl+C — đóng gói dữ liệu đã chụp...")
        finally:
            self._stop_hotkey()
            close_fn = getattr(self.frame_provider, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
        zip_path = self.package()
        size_mb = zip_path.stat().st_size / (1024 * 1024)
        counts = ", ".join(
            f"{k}={v}" for k, v in sorted(self.engine.counts.items())
        ) or "không có lượt chụp nào"
        self.log(
            f"Xong: {len(self.captures)} lượt chụp ({counts}).\n"
            f"File zip: {zip_path} ({size_mb:.1f} MB)\n"
            "Hãy mở xem trước (ảnh có thể hiện tên tài khoản/chat) rồi gửi "
            "file zip này cho NyX."
        )
        return zip_path


class MssFrameProvider:
    """Full-monitor frame grabber (read-only screenshot).

    mss is created lazily in ``prepare`` — after CaptureSession has set
    DPI awareness — and the monitor containing the game window is chosen
    when its rect is known, else the primary monitor.
    """

    def __init__(self) -> None:
        self._sct: Any = None
        self.monitors: list[dict[str, Any]] = []
        self.selected_monitor: dict[str, Any] | None = None
        self._game_rect: list[int] | None = None

    def _ensure(self) -> None:
        if self._sct is not None:
            return
        import mss  # type: ignore

        self._sct = getattr(mss, "MSS", mss.mss)()
        raw_monitors = getattr(self._sct, "monitors", None) or []
        self.monitors = [
            {
                "left": int(m.get("left", 0)),
                "top": int(m.get("top", 0)),
                "width": int(m.get("width", 0)),
                "height": int(m.get("height", 0)),
            }
            for m in raw_monitors
            if isinstance(m, dict)
        ]
        self._choose_monitor()

    def _primary_monitor(self) -> dict[str, Any] | None:
        candidates = self.monitors[1:] if len(self.monitors) > 1 else self.monitors
        for monitor in candidates:
            if (
                monitor["left"] <= 0 < monitor["left"] + monitor["width"]
                and monitor["top"] <= 0 < monitor["top"] + monitor["height"]
                and monitor["width"] > 0
            ):
                return monitor
        return candidates[0] if candidates else None

    def _choose_monitor(self) -> None:
        # mss monitors[0] is the virtual all-monitors rect; never pick it
        # when real per-monitor rects exist.
        candidates = self.monitors[1:] if len(self.monitors) > 1 else self.monitors
        if self._game_rect and len(self._game_rect) == 4:
            cx = self._game_rect[0] + self._game_rect[2] // 2
            cy = self._game_rect[1] + self._game_rect[3] // 2
            for monitor in candidates:
                if (
                    monitor["left"] <= cx < monitor["left"] + monitor["width"]
                    and monitor["top"] <= cy < monitor["top"] + monitor["height"]
                ):
                    self.selected_monitor = monitor
                    return
        self.selected_monitor = self._primary_monitor()

    def prepare(self, foreground: dict[str, Any] | None = None) -> None:
        if foreground and foreground.get("rect"):
            self._game_rect = [int(v) for v in foreground["rect"]]
        self._ensure()
        self._choose_monitor()

    def set_game_window_rect(self, rect: list[int] | None) -> None:
        self._game_rect = [int(v) for v in rect] if rect else None
        if self._sct is not None:
            self._choose_monitor()

    def info(self) -> dict[str, Any]:
        return {
            "monitors": self.monitors or None,
            "selected_monitor": self.selected_monitor,
        }

    def close(self) -> None:
        if self._sct is not None:
            close_fn = getattr(self._sct, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
            self._sct = None

    def __call__(self) -> Image.Image:
        self._ensure()
        monitor = self.selected_monitor or {
            "left": 0, "top": 0, "width": 1920, "height": 1080,
        }
        raw = self._sct.grab(monitor)
        return Image.frombytes("RGB", raw.size, raw.rgb)


def mss_frame_provider() -> MssFrameProvider:
    """Lazy full-monitor frame grabber (read-only screenshot)."""
    return MssFrameProvider()
