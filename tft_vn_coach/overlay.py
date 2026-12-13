"""Read-only translucent HUD overlay for TFT VN (PySide6 with Tkinter fallback)."""
from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
from typing import Any, Callable

# Order of advice lines (advice display order — sell -> buy -> out -> in
# -> items -> front -> action; read-only, never executed).
ADVICE_ORDER = ("sell", "buy", "out", "in", "items", "front", "action")

WM_HOTKEY = 0x0312
_WIN32_HOTKEY_ID = 1
# v1.6.2: global hotkey F5 toggles click-through <-> interactive (moved from F10).
_WIN32_TOGGLE_HOTKEY_ID = 2
TOGGLE_HOTKEY = "f5"
# v1.5: F7 cycles/pins Top 3 comp; F8 requests explicit on-demand LLM advice.
_WIN32_PIN_HOTKEY_ID = 3
PIN_HOTKEY = "f7"
_WIN32_LLM_HOTKEY_ID = 4
LLM_HOTKEY = "f8"
# v1.6.2: Shift+F5 quits the overlay cleanly from anywhere (moved from Shift+F10).
_WIN32_QUIT_HOTKEY_ID = 5
_MOD_SHIFT = 0x0004
QUIT_HOTKEY = "f5"
# Win32 SetWindowDisplayAffinity flag (Windows 10 2004+ / 11): keeps our own
# overlay visible to the player while making mss screen capture see right
# through it, so the overlay can never cover its own OCR/Trait Panel/Shop.
WDA_EXCLUDEFROMCAPTURE = 0x00000011


def exclude_window_from_capture(hwnd: int) -> bool:
    """Ask Windows DWM to exclude our own overlay HWND from screen capture
    (read-only, affects only the coach's own window). Best-effort; returns
    False on non-Windows or older Windows builds without raising."""
    if not win32_hotkey_supported() or not hwnd:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
        return bool(user32.SetWindowDisplayAffinity(int(hwnd), WDA_EXCLUDEFROMCAPTURE))
    except Exception:
        return False


class ClickThroughState:
    """Click-through toggle state (v1.4), pure logic for testability.

    Default is click-through (WindowTransparentForInput) so the overlay
    never eats game clicks; F10 switches to interactive/drag mode and
    back. The Qt/Tk layers only apply the state, they do not own it."""

    def __init__(self, interactive: bool = False):
        self.interactive = interactive

    def toggle(self) -> bool:
        self.interactive = not self.interactive
        return self.interactive

    def hint(self) -> str:
        if self.interactive:
            return "Chế độ kéo overlay: kéo chuột để di chuyển, bấm nút Tắt bên dưới để đóng, F5 để khóa lại (xuyên chuột)."
        return "Overlay xuyên chuột (không chặn click game). F5: kéo/nút Tắt · Shift+F5: tắt ngay."


def win32_hotkey_supported() -> bool:
    """True only on Windows, where Win32 RegisterHotKey exists."""
    return sys.platform == "win32"


def _vk_for_hotkey(hotkey: str) -> int | None:
    """Virtual-key code for F1-F12 hotkeys (the only keys the Win32 path
    supports); anything else returns None and falls back to `keyboard`."""
    key = (hotkey or "").strip().lower()
    if key.startswith("f") and key[1:].isdigit():
        n = int(key[1:])
        if 1 <= n <= 12:
            return 0x70 + n - 1
    return None


def install_win32_hotkey(
    app: Any,
    hotkey: str,
    trigger: Callable[[], None],
    hotkey_id: int = _WIN32_HOTKEY_ID,
    modifiers: int = 0,
) -> bool:
    """Register a global hotkey via Win32 RegisterHotKey + a
    QAbstractNativeEventFilter catching WM_HOTKEY (standard Win32 pattern,
    reimplemented here). Windows-only; returns False on any failure so the
    caller can fall back to the `keyboard` package. Never raises.
    v1.4: `hotkey_id` distinguishes F9 refresh (1) from F10 toggle (2)."""
    if not win32_hotkey_supported():
        return False
    vk = _vk_for_hotkey(hotkey)
    if vk is None:
        return False
    registered = False
    _user32 = None
    try:
        import ctypes
        from ctypes import wintypes

        from PySide6.QtCore import QAbstractNativeEventFilter  # type: ignore

        _user32 = ctypes.windll.user32
        _user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        _user32.RegisterHotKey.restype = wintypes.BOOL
        _user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        _user32.UnregisterHotKey.restype = wintypes.BOOL

        if not _user32.RegisterHotKey(None, hotkey_id, int(modifiers), vk):
            return False
        registered = True

        class Win32HotkeyFilter(QAbstractNativeEventFilter):
            def nativeEventFilter(self, eventType, message):  # noqa: N802
                try:
                    # PySide6 passes QByteArray (bytes-like), never Python str;
                    # accept both bytes/QByteArray and str for testability.
                    if isinstance(eventType, str):
                        is_win_msg = eventType == "windows_generic_MSG"
                    else:
                        is_win_msg = bytes(eventType) == b"windows_generic_MSG"
                    if is_win_msg:
                        # PySide6 passes shiboken6.VoidPtr (convertible via int()),
                        # not a ctypes pointer; ctypes.cast fails on VoidPtr.
                        try:
                            addr = int(message)
                            msg = wintypes.MSG.from_address(addr)
                        except (TypeError, ValueError):
                            msg = ctypes.cast(message, ctypes.POINTER(wintypes.MSG)).contents
                        if msg.message == WM_HOTKEY and msg.wParam == hotkey_id:
                            trigger()
                            return True, 0
                except Exception:
                    pass
                return False, 0

        # P1-8: keep a surviving reference to the filter on the app object.
        # The old code installed a temporary (installNativeEventFilter(
        # Win32HotkeyFilter())) with no Python reference, so CPython freed
        # it as soon as this function returned and WM_HOTKEY delivery
        # silently stopped — F9 did nothing in-game, with no error anywhere.
        # v1.4: one filter per hotkey id, kept in a dict so the F10 filter
        # does not overwrite the F9 reference (same GC trap).
        filters = getattr(app, "_vn_hotkey_filters", None)
        if not isinstance(filters, dict):
            filters = {}
            app._vn_hotkey_filters = filters
        filters[hotkey_id] = Win32HotkeyFilter()
        app._vn_hotkey_filter = filters[hotkey_id]
        app.installNativeEventFilter(filters[hotkey_id])
        # Round-3 fix (P2, safety): the PySide6 path registered the hotkey
        # with no UnregisterHotKey anywhere, so a second in-process launch
        # would fail to re-register and silently fall back. Hook
        # app.aboutToQuit so the hotkey is released when the app quits
        # (process exit releases it anyway; this covers the re-launch
        # case). Everything guarded: a fake/minimal app object or a
        # non-Windows import failure must never raise here.
        try:
            def _unregister() -> None:
                try:
                    _user32.UnregisterHotKey(None, hotkey_id)
                except Exception:
                    pass

            unregisters = getattr(app, "_vn_hotkey_unregisters", None)
            if not isinstance(unregisters, dict):
                unregisters = {}
                app._vn_hotkey_unregisters = unregisters
            unregisters[hotkey_id] = _unregister
            app._vn_hotkey_unregister = _unregister
            try:
                app.aboutToQuit.connect(_unregister)
            except Exception:
                pass
        except Exception:
            pass
        return True
    except Exception:
        # Clean up if RegisterHotKey succeeded before an error (e.g. app is None
        # or installNativeEventFilter raised) so we never leak a global hotkey.
        if registered and _user32 is not None:
            try:
                _user32.UnregisterHotKey(None, hotkey_id)
            except Exception:
                pass
        return False


def install_tk_win32_hotkey(
    root: Any, hotkey: str, trigger: Callable[[], None],
    hotkey_id: int = _WIN32_HOTKEY_ID, event_name: str = "<<VNRefresh>>",
    modifiers: int = 0,
) -> bool:
    """Global Win32 hotkey for the Tk fallback (v1.3.1, Q9).

    The old Tk path bound F9 to the overlay window only (it fired while the
    overlay had focus — useless mid-game, when the game has focus). This
    replaces it with the same RegisterHotKey pattern v1.3 uses for PySide6,
    adapted for Tk: RegisterHotKey + a GetMessage loop in its OWN thread,
    pushing "<<VNRefresh>>" into the Tk mainloop via event_generate
    (thread-safe by design). Unregisters on window close; the thread and
    hotkey id are kept as attributes on the root object so nothing is
    garbage-collected. Windows-only; returns False on any failure so the
    caller falls back to the window binding. Never raises.

    Threading trap (fixed in the v1.3.1 review round): RegisterHotKey with
    hWnd=None posts WM_HOTKEY to the message queue of the CALLING thread,
    so the registration MUST happen inside the message-loop thread itself.
    Registering on the Tk main thread and pumping messages on a worker
    thread never delivers WM_HOTKEY to the worker — the hotkey would be
    silently dead. The worker therefore registers first, signals the main
    thread through an Event, then runs the loop; UnregisterHotKey also
    runs in that same thread.
    """
    if not win32_hotkey_supported():
        return False
    vk = _vk_for_hotkey(hotkey)
    if vk is None:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        root.bind(event_name, lambda event: trigger())
        stop = threading.Event()
        registered = threading.Event()
        result = {"ok": False}

        def _msg_loop() -> None:
            # Register HERE (see docstring): WM_HOTKEY goes to the queue
            # of the thread that called RegisterHotKey.
            if not user32.RegisterHotKey(None, hotkey_id, int(modifiers), vk):
                registered.set()
                return
            result["ok"] = True
            registered.set()
            msg = wintypes.MSG()
            while not stop.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == WM_HOTKEY and msg.wParam == hotkey_id:
                    try:
                        root.event_generate(event_name, when="tail")
                    except Exception:
                        pass
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            try:
                user32.UnregisterHotKey(None, hotkey_id)
            except Exception:
                pass

        thread = threading.Thread(target=_msg_loop, daemon=True, name="vn-tk-hotkey")
        thread.start()
        # Wait for the worker to confirm registration before claiming success.
        # Round-3 fix (P2, minor race): if this wait TIMES OUT, the worker
        # may still register the hotkey afterwards, leaving both the global
        # hotkey and the window binding active (double trigger). On timeout,
        # stop the worker and post WM_QUIT to its queue before returning
        # False, so a late registration is immediately undone by the
        # worker's own UnregisterHotKey on exit. (Windows-only; cannot be
        # executed in this Linux sandbox — verified by code reading.)
        if not registered.wait(timeout=2.0):
            stop.set()
            # Round-4 fix (P2, safety): PostThreadMessageW fails silently
            # when the worker has not created its message queue yet
            # (GetMessageW creates it), so a single post can be lost and a
            # late RegisterHotKey left registered until process exit.
            # Retry briefly, joining between attempts, so the worker's own
            # UnregisterHotKey on exit still runs. (Windows-only; cannot be
            # executed in this Linux sandbox — verified by code reading.)
            for _attempt in range(5):
                try:
                    if thread.ident is not None:
                        user32.PostThreadMessageW(thread.ident, 0x0012, 0, 0)  # WM_QUIT
                except Exception:
                    pass
                thread.join(timeout=0.2)
                if not thread.is_alive():
                    break
            return False
        if not result["ok"]:
            return False
        # Keep references alive on the root object (same GC trap as P1-8).
        root._vn_hotkey_thread = thread
        root._vn_hotkey_stop = stop
        root._vn_hotkey_user32 = user32
        # v1.4: per-id references so the F10 thread does not overwrite F9's.
        threads = getattr(root, "_vn_hotkey_threads", None)
        if not isinstance(threads, dict):
            threads = {}
            root._vn_hotkey_threads = threads
        threads[hotkey_id] = (thread, stop)

        # Review round (P2-9): _on_close only runs via WM_DELETE_WINDOW — a
        # programmatic root.destroy() would leave the hotkey registered until
        # process exit. Wrap destroy so every close path stops the thread
        # first. (event_generate itself is the Tk-documented thread-safe
        # way to wake the mainloop from a worker thread.)
        _orig_destroy = root.destroy

        def _safe_destroy() -> None:
            # Round-5 fix (P1-1, safety): the close path posted WM_QUIT
            # exactly once with no retry/join — the single post can be lost
            # the same way round 4 fixed for the timeout path (the worker
            # has no message queue until GetMessageW creates it), and
            # without a join nothing guarantees the worker ran its
            # UnregisterHotKey before the window is gone. Retry + join
            # exactly as the timeout path does (daemon thread + process
            # exit release the hotkey anyway, so this is a race, not a leak).
            # _on_close calls root.destroy(), i.e. this function, so it
            # inherits the retry loop.
            stop.set()
            for _attempt in range(5):
                try:
                    if thread.ident is not None:
                        user32.PostThreadMessageW(thread.ident, 0x0012, 0, 0)  # WM_QUIT
                except Exception:
                    pass
                thread.join(timeout=0.2)
                if not thread.is_alive():
                    break
            _orig_destroy()

        try:
            root.destroy = _safe_destroy  # type: ignore[method-assign]
        except Exception:
            pass

        def _on_close() -> None:
            stop.set()
            try:
                if thread.ident is not None:
                    user32.PostThreadMessageW(thread.ident, 0x0012, 0, 0)  # WM_QUIT
            except Exception:
                pass
            root.destroy()

        try:
            root.protocol("WM_DELETE_WINDOW", _on_close)
        except Exception:
            pass
        return True
    except Exception:
        return False


DEFAULT_OVERLAY_POS = (20, 80)


def load_overlay_position(config_path: str | None = None) -> tuple[int, int]:
    """Overlay position from config_regions.json (round-3 fix, P2/PC).

    Reads optional ``overlay_x`` / ``overlay_y`` keys from the same config
    file the coach already loads for regions, resolved relative to this
    package's parent directory (the build root, where main.py's
    CONFIG_PATH lives) — the same "resolve against the file, not the CWD"
    pattern main.py uses — never the working directory. Missing file,
    bad JSON, non-dict top level, or a non-int value for an axis all fall
    back to that axis's default (20, 80). Never raises.
    """
    default_x, default_y = DEFAULT_OVERLAY_POS
    if config_path is None:
        config_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "config_regions.json",
        )
    try:
        with open(config_path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return DEFAULT_OVERLAY_POS
    if not isinstance(data, dict):
        return DEFAULT_OVERLAY_POS

    def _axis(key: str, default: int) -> int:
        value = data.get(key, default)
        # bool is an int subclass — reject it; strings/floats/None fall back.
        # Round-5 fix (P2-6, code): negative values fall back to the default
        # for that axis (an off-screen overlay); large positive values are
        # kept — multi-monitor setups can legitimately have x > 1920.
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else default

    return (_axis("overlay_x", default_x), _axis("overlay_y", default_y))


def hotkey_failure_warning(hotkey: str) -> str:
    """Overlay text shown when every hotkey path fails (round-3 fix, P2/PC).

    The PySide6 window is frameless + click-through with no button, so a
    dead hotkey used to mean a visible-but-useless overlay with nothing
    printed. This text is shown in the overlay itself (and printed to the
    console by the caller) so the user sees the failure in-game.
    """
    key = (hotkey or "f9").upper()
    return (
        "TFT VN AI Coach\n"
        f"{key} không đăng ký được — phím tắt đã bị chương trình khác dùng "
        "hoặc thiếu quyền, overlay không nhận được lệnh phân tích.\n"
        f"Đóng overlay (Ctrl+Q) rồi chạy lại sau khi giải phóng {key}."
    )


def format_advice_text(advice: dict[str, Any]) -> str:
    """Format coach advice dict into compact, scannable Vietnamese HUD lines.

    Round advice order: sell -> buy -> out -> in -> items -> front -> action
    (last), then the evidence line, then warnings, then the one-line OCR
    status (P2-11). Augment advice (mode "augment_pick", P1-5) lists the 3
    augments and the recommended pick.
    """
    mode = advice.get("mode")
    comp = advice.get("comp") or "Chưa rõ"
    avg = advice.get("comp_avg")
    avg_txt = f" (Avg {avg:.2f})" if isinstance(avg, (int, float)) else ""
    # v1.3.1 (Q15): explicit LLM-vs-fallback status line on the overlay, so
    # the player can tell at a glance whether advice came from the local
    # model or from MetaTFT statistics alone.
    llm_status = advice.get("llm_status")
    llm_txt = ""
    if llm_status == "online":
        llm_txt = "LLM: trực tuyến"
    elif llm_status == "offline":
        llm_txt = "LLM: ngoại tuyến (dùng MetaTFT)"

    if mode == "augment_pick":
        lines = [
            "TFT VN AI Coach [Chọn lõi]",
            f"Vòng {advice.get('stage', '?')} — Đội hình: {comp}{avg_txt}",
        ]
        if llm_txt:
            lines.append(llm_txt)
        augments = advice.get("augments") or []
        matches = advice.get("augment_matches") if isinstance(advice.get("augment_matches"), dict) else {}
        pick = advice.get("pick")
        for i, aug in enumerate(augments, 1):
            is_match = (i in matches) or (
                isinstance(pick, int) and not isinstance(pick, bool) and pick == i
            )
            mark = " ← chọn" if is_match else ""
            lines.append(
                f"{i}) {aug.get('name_en') or aug.get('name_vi') or '?'}{mark}"
            )
        # Round-4 fix (P2) + Wave 2.1: never render a blind pick when pick is None.
        if isinstance(pick, int) and not isinstance(pick, bool) and 1 <= pick <= len(augments):
            picked = augments[pick - 1]
            lines.append(
                f"Gợi ý chọn: {pick}) {picked.get('name_en') or picked.get('name_vi') or '?'}"
            )
        else:
            lines.append("Chưa có dữ liệu tier S/A/B/C — bấm F8 hỏi LLM chọn lõi.")
    else:
        plan = advice.get("plan") or {}
        mode_txt = "LLM + MetaTFT" if mode == "hybrid_llm" else "MetaTFT (Offline)"
        lines = [
            f"TFT VN AI Coach [{mode_txt}]",
            f"Đội hình: {comp}{avg_txt}",
        ]
        if llm_txt:
            lines.append(llm_txt)
        if plan.get("sell"):
            lines.append("Bán: " + ", ".join(plan["sell"]))
        if plan.get("buy"):
            lines.append("Mua: " + ", ".join(plan["buy"]))
        if plan.get("out"):
            lines.append("Ra sân: " + ", ".join(plan["out"]))
        if plan.get("in"):
            lines.append("Vào sân: " + ", ".join(plan["in"]))
        if plan.get("items"):
            # Round-5 fix (P2-10, code): a non-list items value (e.g. a
            # string or int for one unit) used to raise in ', '.join —
            # caught by the overlay worker and shown as "Lỗi phân tích",
            # but guard it anyway: treat it as empty for that unit.
            parts = [f"{u}: {', '.join(its if isinstance(its, list) else [])}"
                     for u, its in plan["items"].items()]
            lines.append("Ghép đồ: " + " | ".join(parts))
        if plan.get("front"):
            lines.append("Hàng trước: " + ", ".join(plan["front"]))
        lines.append(f"Kinh tế: {str(plan.get('action', 'save')).upper()} | Carry: {plan.get('carry') or '—'}")
    if advice.get("evidence"):
        lines.append(f"Nguồn: {advice['evidence']}")
    # Round-3 fix (P2): in augment-pick mode the "Chỉ nhận diện được 2/3
    # lõi" label must survive the [:3] truncation — main.py orders warnings
    # as sanity + partial["warnings"], so with >= 3 sanity warnings the
    # label was 4th+ and hidden. Pull any warning containing "2/3 lõi" to
    # the front (stable sort: the other warnings keep their order) before
    # truncating. Only augment-pick mode is reordered; round advice never
    # carries this label.
    _warnings = list(advice.get("warnings") or [])
    if mode == "augment_pick":
        _warnings.sort(key=lambda w: 0 if "2/3 lõi" in str(w) else 1)
    for w in _warnings[:3]:
        lines.append(f"• {w}")
    # P2-11: one short OCR-status line so a misread shop is visible in-game
    # instead of silently producing wrong comp advice.
    if advice.get("ocr_status"):
        lines.append(f"OCR: {advice['ocr_status']}")
    # Phase-1 latency footer: shows OCR / LLM / Total wall-clock seconds
    # when provided by the live refresh path so slowdowns are immediately visible.
    lat = advice.get("latency")
    if isinstance(lat, dict):
        parts: list[str] = []
        if isinstance(lat.get("ocr_ms"), (int, float)):
            parts.append(f"OCR {lat['ocr_ms'] / 1000.0:.2f}s")
        if isinstance(lat.get("llm_ms"), (int, float)) and lat["llm_ms"] > 0:
            parts.append(f"LLM {lat['llm_ms'] / 1000.0:.2f}s")
        if isinstance(lat.get("total_ms"), (int, float)):
            parts.append(f"Tổng {lat['total_ms'] / 1000.0:.2f}s")
        if parts:
            lines.append("Độ trễ: " + " · ".join(parts))
    return "\n".join(lines)


def _augment_rarity_label(aug: dict[str, Any]) -> str:
    """Translate real MetaTFT augment rarity (Silver/Gold/Prismatic) to
    Vietnamese. Never fabricates S/A/B/C tiers."""
    r = str(aug.get("rarity") or "").strip().lower()
    return {"silver": "Bạc", "gold": "Vàng", "prismatic": "Kim Cương"}.get(r, "")


def format_v15_overlay(advice: dict[str, Any]) -> str:
    """Render the v1.5 fixed 4-line HUD overlay (Spec §4.1–§4.3, §4.6).

    - Normal round (`mode == 'v15_fast'`): strictly 4 scannable lines
      (Verdict / 5 Shop slots + trust stamp / Pinned comp / Carry BiS).
    - Augment screen (`mode == 'augment_pick'`): 4 lines with Line 2 listing
      the 3 slots and their real rarity (Bạc/Vàng/Kim Cương — never fabricated
      S/A/B/C tiers), plus explicit partial 2/3 warning when one slot is unread.
    - Explicit on-demand LLM (`mode == 'hybrid_llm'` / fallback detail): uses
      `format_advice_text` so full LLM reasoning/warnings stay visible.
    """
    if not isinstance(advice, dict):
        return "TFT VN AI Coach — không có dữ liệu."
    mode = advice.get("mode")
    lat = advice.get("latency")
    lat_suffix = ""
    if isinstance(lat, dict) and isinstance(lat.get("total_ms"), (int, float)):
        lat_suffix = f" · {lat['total_ms'] / 1000.0:.2f}s"

    if mode == "v15_fast":
        raw_lines = list(advice.get("lines") or [])
        while len(raw_lines) < 4:
            raw_lines.append("—")
        lines = [str(x) for x in raw_lines[:4]]
        if lat_suffix:
            lines[3] = lines[3] + lat_suffix
        return "\n".join(lines)

    if mode == "augment_pick":
        stage = str(advice.get("stage") or "?")
        comp = advice.get("comp") or "Chưa rõ"
        avg = advice.get("comp_avg")
        avg_txt = f" (Avg {avg:.2f})" if isinstance(avg, (int, float)) else ""
        augs = advice.get("augments") or []
        recognised = sum(1 for a in augs if isinstance(a, dict) and a.get("apiName"))
        partial_note = " · Chỉ đọc 2/3 lõi (ô ? chưa rõ)" if recognised == 2 else ""
        raw_matches = advice.get("augment_matches")
        matches: dict[int, str] = {}
        if isinstance(raw_matches, dict):
            for k, v in raw_matches.items():
                if isinstance(k, int) and not isinstance(k, bool) and 1 <= k <= 3:
                    matches[k] = str(v)
        raw_tiers = advice.get("augment_slot_tiers")
        slot_tiers: dict[int, dict[str, str]] = {}
        if isinstance(raw_tiers, dict):
            for k, v in raw_tiers.items():
                if isinstance(k, int) and not isinstance(k, bool) and 1 <= k <= 3 and isinstance(v, dict) and v.get("tier"):
                    slot_tiers[k] = {"tier": str(v["tier"]), "source": str(v.get("source") or "global")}

        parts: list[str] = []
        for i, a in enumerate(augs[:3], 1):
            if not isinstance(a, dict) or not a.get("apiName"):
                parts.append(f"[{i}] ?")
                continue
            name = a.get("name_vi") or a.get("name_en") or "?"
            rar = _augment_rarity_label(a)
            rar_txt = f"{rar} " if rar else ""
            t_info = slot_tiers.get(i)
            tier_txt = f"[{t_info['tier']}] " if t_info else ""
            star = " ★ Hợp bài" if i in matches else ""
            parts.append(f"[{i}] {rar_txt}{tier_txt}{name}{star}")

        line2 = f"LÕI: {' | '.join(parts)} (đọc {recognised}/3)"
        ev = advice.get("evidence") or ""
        tier_author = str(advice.get("augment_tier_author") or "").strip()
        llm_pick = advice.get("llm_pick")
        llm_reason = str(advice.get("llm_reason") or "").strip()
        if isinstance(llm_pick, int) and not isinstance(llm_pick, bool) and 1 <= llm_pick <= len(augs):
            picked_aug = augs[llm_pick - 1]
            p_name = picked_aug.get("name_vi") or picked_aug.get("name_en") or "?"
            line1 = f"{stage} · Chọn lõi ({recognised}/3){partial_note} → ★ LLM CHỌN Ô {llm_pick}: {p_name}"
            line3 = f"LLM ({comp}{avg_txt}): {llm_reason[:110]}" if llm_reason else f"Đội hình: {comp}{avg_txt} · Đã phân tích bằng LLM cục bộ"
            line4 = (f"Nguồn: {ev}" if ev else "LLM cục bộ (127.0.0.1:8080)") + lat_suffix
        elif matches:
            # Tier 1: verified match against top_augments, per-comp S/A tier, or core trait Emblem/Crown.
            idx_str = ", ".join(str(k) for k in sorted(matches.keys()))
            reasons = "; ".join(f"ô {k}: {matches[k]}" for k in sorted(matches.keys()))
            line1 = f"{stage} · Chọn lõi ({recognised}/3){partial_note} → ★ Hợp bài ô {idx_str} · F8 hỏi LLM"
            line3 = f"Đội hình: {comp}{avg_txt} · Khớp: {reasons}"
            line4 = (f"Nguồn: {ev}" if ev else "Bấm F8 hỏi LLM chọn lõi · F9: làm mới") + lat_suffix
        elif slot_tiers:
            # Section 7.1: real MetaTFT S/A/B/C/D curated tiers loaded (no comp-specific Tier-1 match).
            _order = {"S": 0, "A": 1, "B": 2, "C": 3, "D": 4}
            ranked = sorted(slot_tiers.items(), key=lambda kv: (_order.get(kv[1]["tier"], 9), kv[0]))
            best_slot, best_info = ranked[0]
            best_rank = _order.get(best_info["tier"], 9)
            tied = [s for s, inf in ranked if _order.get(inf["tier"], 9) == best_rank]
            if len(tied) == 1 and best_info["tier"] in ("S", "A"):
                line1 = f"{stage} · Chọn lõi ({recognised}/3){partial_note} → MetaTFT cao nhất: ô {best_slot} [{best_info['tier']}] · F8 hỏi LLM"
            else:
                line1 = f"{stage} · Chọn lõi ({recognised}/3){partial_note} → So tier MetaTFT · Bấm F8 hỏi LLM chọn lõi"
            src_note = f"MetaTFT augments_tiers ({tier_author})" if tier_author else "MetaTFT augments_tiers"
            line3 = f"Đội hình: {comp}{avg_txt} · Nguồn tier: {src_note}"
            line4 = (f"Bấm F8 hỏi LLM chọn lõi · Nguồn: {ev}" if ev else "Bấm F8 hỏi LLM chọn lõi · F9: làm mới") + lat_suffix
        else:
            # Tier 2: no verified evidence and no tier cache -> honest neutral listing, NO blind pick.
            line1 = f"{stage} · Chọn lõi ({recognised}/3){partial_note} → Bấm F8 hỏi LLM chọn lõi"
            line3 = f"Đội hình: {comp}{avg_txt} (chưa có dữ liệu tier S/A/B/C)"
            line4 = (f"Bấm F8 hỏi LLM chọn lõi · Nguồn: {ev}" if ev else "Bấm F8 hỏi LLM chọn lõi · F9: làm mới") + lat_suffix
        return "\n".join([line1, line2, line3, line4])

    return format_advice_text(advice)


def run_overlay(
    fetch_advice_fn: Callable[[], dict[str, Any]],
    hotkey: str = "f9",
    format_fn: Callable[[dict[str, Any]], str] | None = None,
    on_cycle_pin: Callable[[], dict[str, Any] | str | None] | None = None,
    on_ask_llm: Callable[[], dict[str, Any] | str | None] | None = None,
    start_auto_updater: Callable[[Callable[[dict[str, Any]], None]], Any] | None = None,
    start_exit_monitor: Callable[[Callable[[], None]], Any] | None = None,
) -> None:
    """Launch a read-only always-on-top overlay (PySide6 preferred, Tkinter fallback).

    P2-10: fall back to Tk on ANY PySide6 failure, not just ImportError —
    a PySide6 that imports but fails at QApplication (missing Qt platform
    plugin, broken install) used to crash the app instead of using Tk.
    v1.5: optional `format_fn`, `on_cycle_pin` (F7), `on_ask_llm` (F8), and
    `start_auto_updater` (Settle-Window) keep all legacy 2-arg callers intact.
    v1.5.1: optional `start_exit_monitor` auto-quits cleanly when TFT closes.
    """
    try:
        _run_pyside6_overlay(
            fetch_advice_fn,
            hotkey,
            format_fn=format_fn,
            on_cycle_pin=on_cycle_pin,
            on_ask_llm=on_ask_llm,
            start_auto_updater=start_auto_updater,
            start_exit_monitor=start_exit_monitor,
        )
    except Exception as ex:  # noqa: BLE001 - any Qt failure -> Tk fallback
        print(f"[overlay] PySide6 thất bại ({ex}) — dùng Tkinter fallback.", file=sys.stderr)
        _run_tk_overlay(
            fetch_advice_fn,
            hotkey,
            format_fn=format_fn,
            on_cycle_pin=on_cycle_pin,
            on_ask_llm=on_ask_llm,
            start_auto_updater=start_auto_updater,
            start_exit_monitor=start_exit_monitor,
        )


def _run_pyside6_overlay(
    fetch_advice_fn: Callable[[], dict[str, Any]],
    hotkey: str,
    format_fn: Callable[[dict[str, Any]], str] | None = None,
    on_cycle_pin: Callable[[], dict[str, Any] | str | None] | None = None,
    on_ask_llm: Callable[[], dict[str, Any] | str | None] | None = None,
    start_auto_updater: Callable[[Callable[[dict[str, Any]], None]], Any] | None = None,
    start_exit_monitor: Callable[[Callable[[], None]], Any] | None = None,
) -> None:
    from PySide6.QtCore import Qt, Signal, QObject  # type: ignore
    from PySide6.QtGui import QAction, QKeySequence, QShortcut  # type: ignore
    from PySide6.QtWidgets import (  # type: ignore
        QApplication,
        QLabel,
        QMenu,
        QPushButton,
        QStyle,
        QSystemTrayIcon,
        QVBoxLayout,
        QWidget,
    )

    _render = format_fn or format_advice_text

    class Bridge(QObject):
        updated = Signal(str)

    app = QApplication(sys.argv)
    bridge = Bridge()

    # v1.4 click-through toggle: default WindowTransparentForInput (never
    # eats game clicks); F10 switches to interactive/drag mode. Dragging
    # is handled in the subclass and only acts while interactive.
    _click_state = ClickThroughState(interactive=False)

    class OverlayWindow(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self._drag_offset = None

        def mousePressEvent(self, event) -> None:  # noqa: N802
            if _click_state.interactive and event.button() == Qt.MouseButton.LeftButton:
                self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            super().mousePressEvent(event)

        def mouseMoveEvent(self, event) -> None:  # noqa: N802
            if _click_state.interactive and self._drag_offset is not None:
                self.move(event.globalPosition().toPoint() - self._drag_offset)
            super().mouseMoveEvent(event)

        def mouseReleaseEvent(self, event) -> None:  # noqa: N802
            self._drag_offset = None
            super().mouseReleaseEvent(event)

    win = OverlayWindow()
    # P1-10 (always-on-top fix): Qt.Tool is dropped — Windows
    # re-parents Tool windows, which can make the overlay vanish behind the
    # game. WindowStaysOnTopHint alone is the documented fix for
    # borderless-fullscreen games. The game itself must run in Borderless,
    # not Exclusive Fullscreen: exclusive fullscreen beats every overlay
    # (see README).
    def _apply_click_state() -> None:
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        if not _click_state.interactive:
            flags |= Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus
        win.setWindowFlags(flags)
        if quit_btn is not None:
            quit_btn.setVisible(_click_state.interactive)
        # setWindowFlags recreates the native HWND and hides the window; show()
        # again without stealing focus (which would pop the Windows taskbar over
        # TFT's bottom shop bar at y=1040..1080), resize cleanly, and exclude
        # the new HWND from mss capture.
        win.show()
        win.adjustSize()
        with contextlib.suppress(Exception):
            exclude_window_from_capture(int(win.winId()))

    # Use setWindowOpacity (SetLayeredWindowAttributes) instead of
    # WA_TranslucentBackground (UpdateLayeredWindow): Windows 10 DWM rejects
    # SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE) with ERROR_NOT_ENOUGH_MEMORY
    # (err=8) on WA_TranslucentBackground windows, making the overlay leak into
    # mss captures and risking Settle-Window self-trigger loops.
    win.setWindowOpacity(0.88)
    win.setStyleSheet("background-color: #0f172a;")
    win.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    # Round-3 fix (P2/PC): position is configurable via overlay_x /
    # overlay_y in config_regions.json; default stays 20, 80.
    _overlay_x, _overlay_y = load_overlay_position()
    win.move(_overlay_x, _overlay_y)
    # Lock width so word-wrapping QLabel + adjustSize() never collapses into
    # a skinny vertical strip (real Windows test saw 161x558 + setGeometry warn).
    win.setFixedWidth(444)

    label = QLabel(
        f"TFT VN AI Coach sẵn sàng.\nNhấn [{hotkey.upper()}] trong trận để phân tích.\n"
        + _click_state.hint()
    )
    label.setWordWrap(True)
    label.setFixedWidth(444)
    label.setStyleSheet(
        "background-color: #0f172a; color: #f8fafc; "
        "font-family: Segoe UI, sans-serif; font-size: 13px; "
        "padding: 12px; border: 1px solid #38bdf8;"
    )
    class _QuitBridge(QObject):
        quit_requested = Signal(str)

    _quit_bridge = _QuitBridge()
    _quit_started = {"done": False}
    _tray_icon_ref: list[Any] = []

    def _on_quit(reason: str = "") -> None:
        if _quit_started["done"]:
            return
        _quit_started["done"] = True
        msg = f"[overlay] Đang tắt TFT VN AI Coach ({reason})..." if reason else "[overlay] Đang tắt TFT VN AI Coach..."
        print(msg)
        for _ti in _tray_icon_ref:
            with contextlib.suppress(Exception):
                _ti.hide()
        app.quit()

    _quit_bridge.quit_requested.connect(_on_quit)
    win._vn_quit_bridge = _quit_bridge

    quit_btn = QPushButton("✕ Tắt TFT VN AI Coach (Shift+F5)")
    quit_btn.setStyleSheet(
        "QPushButton { background-color: #991b1b; color: #f8fafc; "
        "font-family: Segoe UI, sans-serif; font-size: 12px; font-weight: bold; "
        "padding: 6px 10px; border: 1px solid #ef4444; } "
        "QPushButton:hover { background-color: #dc2626; }"
    )
    quit_btn.clicked.connect(lambda: _on_quit("nút Tắt trên overlay"))
    quit_btn.setVisible(False)

    layout = QVBoxLayout(win)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    layout.addWidget(label)
    layout.addWidget(quit_btn)

    def _on_update(text: str) -> None:
        label.setText(text)
        win.adjustSize()

    bridge.updated.connect(_on_update)

    # v1.3.1 review round (P2-1): F9 debounce — mashing F9 used to spawn a
    # new OCR+LLM worker per press, interleaving dHash baselines and stacking
    # 15 s LLM calls. A press while a refresh is running is ignored (the
    # overlay already says "Đang đọc màn hình...").
    _refresh_lock = threading.Lock()

    def _render_result(res: dict[str, Any] | str | None) -> str:
        if isinstance(res, str):
            return res
        if isinstance(res, dict):
            return _render(res)
        return ""

    def trigger():
        if not _refresh_lock.acquire(blocking=False):
            return
        bridge.updated.emit("Đang đọc màn hình và phân tích...")

        def worker():
            try:
                res = fetch_advice_fn()
                bridge.updated.emit(_render_result(res))
            except Exception as ex:
                bridge.updated.emit(f"Lỗi phân tích: {ex}")
            finally:
                _refresh_lock.release()

        threading.Thread(target=worker, daemon=True).start()

    # v1.3.1 review round (P1-7): a documented way to quit. The overlay is
    # frameless + click-through, so there is no close button: Ctrl+Q (when
    # the overlay is focused, e.g. via Alt+Tab) quits, and closing the black
    # console window behind it also kills the process (see README).
    _quit_shortcut = QShortcut(QKeySequence("Ctrl+Q"), win)
    _quit_shortcut.activated.connect(lambda: _on_quit("Ctrl+Q"))
    win._vn_quit_shortcut = _quit_shortcut  # keep a reference alive

    # v1.6.2: Global Shift+F5 hotkey quits cleanly from anywhere (even while click-through).
    _quit_hotkey_ok = install_win32_hotkey(
        app,
        QUIT_HOTKEY,
        lambda: _quit_bridge.quit_requested.emit("phím Shift+F5"),
        hotkey_id=_WIN32_QUIT_HOTKEY_ID,
        modifiers=_MOD_SHIFT,
    )
    if not _quit_hotkey_ok:
        try:
            import keyboard  # type: ignore

            keyboard.add_hotkey(f"shift+{QUIT_HOTKEY}", lambda: _quit_bridge.quit_requested.emit("phím Shift+F5"))
            _quit_hotkey_ok = True
        except Exception:
            _quit_hotkey_ok = False

    # Global hotkey: Win32 RegisterHotKey first on Windows (cleaner than
    # polling `keyboard`), silently falling back to `keyboard` otherwise.
    # Round-3 fix (P2/PC): if BOTH registrations fail, the old bare
    # `except: pass` left a frameless, click-through, button-less overlay
    # whose only trigger was dead — visible but useless, with nothing
    # printed. Now print a console warning AND show it in the overlay
    # text, so the user sees the failure in-game.
    _hotkey_ok = install_win32_hotkey(app, hotkey, trigger)
    _keyboard_hotkey = False
    if not _hotkey_ok:
        try:
            import keyboard  # type: ignore

            keyboard.add_hotkey(hotkey, trigger)
            _hotkey_ok = True
            _keyboard_hotkey = True
        except Exception:
            _hotkey_ok = False
    # Round-4 fix (P2, safety): the `keyboard`-package fallback was never
    # explicitly unhooked on quit (the OS releases it at process exit, but
    # an in-process relaunch would keep the stale hook). Mirror the Win32
    # path's aboutToQuit hook; guarded so a missing `keyboard` package or
    # a minimal app object never raises here.
    if _keyboard_hotkey:
        def _unhook_keyboard_hotkeys() -> None:
            try:
                import keyboard  # type: ignore

                if hasattr(keyboard, "unhook_all_hotkeys"):
                    keyboard.unhook_all_hotkeys()
            except Exception:
                pass

        app._vn_keyboard_unhook = _unhook_keyboard_hotkeys  # keep a reference alive
        # A minimal/fake app object may have no aboutToQuit — suppress, never raise.
        with contextlib.suppress(Exception):
            app.aboutToQuit.connect(_unhook_keyboard_hotkeys)
    if not _hotkey_ok:
        _warning = hotkey_failure_warning(hotkey)
        print(f"[overlay] {_warning.replace(chr(10), ' ')}", file=sys.stderr)
        label.setText(_warning)

    # v1.4: F10 toggles click-through <-> interactive/drag. The toggle
    # runs on the GUI thread via the bridge signal (Win32 filter and the
    # keyboard package both fire from non-GUI threads).
    class _ToggleBridge(QObject):
        toggled = Signal()

    _toggle_bridge = _ToggleBridge()

    def _on_toggle() -> None:
        _click_state.toggle()
        _apply_click_state()
        label.setText(_click_state.hint())
        win.adjustSize()

    _toggle_bridge.toggled.connect(_on_toggle)
    win._vn_toggle_bridge = _toggle_bridge  # keep a reference alive
    _toggle_ok = install_win32_hotkey(
        app, TOGGLE_HOTKEY, _toggle_bridge.toggled.emit,
        hotkey_id=_WIN32_TOGGLE_HOTKEY_ID,
    )
    if not _toggle_ok:
        try:
            import keyboard  # type: ignore

            keyboard.add_hotkey(TOGGLE_HOTKEY, _toggle_bridge.toggled.emit)
            _toggle_ok = True
            if not _keyboard_hotkey:
                def _unhook_toggle_keyboard() -> None:
                    try:
                        import keyboard as _kb  # type: ignore

                        if hasattr(_kb, "unhook_all_hotkeys"):
                            _kb.unhook_all_hotkeys()
                    except Exception:
                        pass

                app._vn_keyboard_unhook = _unhook_toggle_keyboard
                with contextlib.suppress(Exception):
                    app.aboutToQuit.connect(_unhook_toggle_keyboard)
        except Exception:
            _toggle_ok = False
    if not _toggle_ok:
        print(
            "[overlay] F5 không đăng ký được — overlay giữ xuyên chuột, "
            "chỉnh vị trí qua overlay_x/overlay_y trong config_regions.json.",
            file=sys.stderr,
        )

    if on_cycle_pin is not None:
        def _trigger_pin():
            try:
                res = on_cycle_pin()
                txt = _render_result(res)
                if txt:
                    bridge.updated.emit(txt)
            except Exception as ex:
                bridge.updated.emit(f"Lỗi đổi bài pin: {ex}")

        install_win32_hotkey(app, PIN_HOTKEY, _trigger_pin, hotkey_id=_WIN32_PIN_HOTKEY_ID)

    if on_ask_llm is not None:
        _llm_lock = threading.Lock()

        def _trigger_llm():
            if not _llm_lock.acquire(blocking=False):
                return
            bridge.updated.emit("Đang hỏi LLM cục bộ (127.0.0.1:8080)...")

            def _llm_worker():
                try:
                    res = on_ask_llm()
                    txt = _render_result(res)
                    if txt:
                        bridge.updated.emit(txt)
                except Exception as ex:
                    bridge.updated.emit(f"Lỗi LLM: {ex}")
                finally:
                    _llm_lock.release()

            threading.Thread(target=_llm_worker, daemon=True).start()

        install_win32_hotkey(app, LLM_HOTKEY, _trigger_llm, hotkey_id=_WIN32_LLM_HOTKEY_ID)

    _auto_handle = None
    if start_auto_updater is not None:
        def _push_auto(res: dict[str, Any]) -> None:
            txt = _render_result(res)
            if txt:
                bridge.updated.emit(txt)

        try:
            _auto_handle = start_auto_updater(_push_auto)
        except Exception as ex:
            print(f"[overlay] Tự cập nhật Settle-Window lỗi khởi động ({ex}) — vẫn dùng F9 thủ công.", file=sys.stderr)

        if _auto_handle is not None and hasattr(_auto_handle, "stop"):
            def _stop_auto() -> None:
                with contextlib.suppress(Exception):
                    _auto_handle.stop()

            app._vn_stop_auto = _stop_auto
            with contextlib.suppress(Exception):
                app.aboutToQuit.connect(_stop_auto)

    # v1.5.1: Optional GameExitMonitor — auto-exits cleanly when TFT closes.
    _exit_handle = None
    if start_exit_monitor is not None:
        try:
            _exit_handle = start_exit_monitor(
                lambda: _quit_bridge.quit_requested.emit("game TFT đã tắt")
            )
        except Exception as ex:
            print(f"[overlay] Theo dõi tự tắt theo game lỗi khởi động ({ex}) — vẫn tắt bằng Shift+F5.", file=sys.stderr)

        if _exit_handle is not None and hasattr(_exit_handle, "stop"):
            def _stop_exit_monitor() -> None:
                with contextlib.suppress(Exception):
                    _exit_handle.stop()

            app._vn_stop_exit_monitor = _stop_exit_monitor
            with contextlib.suppress(Exception):
                app.aboutToQuit.connect(_stop_exit_monitor)

    # v1.5.1: Native Windows system tray icon (zero extra deps; right-click menu to Quit).
    with contextlib.suppress(Exception):
        if QSystemTrayIcon.isSystemTrayAvailable():
            tray = QSystemTrayIcon(app)
            tray.setIcon(app.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon))
            tray.setToolTip("TFT VN AI Coach — Shift+F5 để tắt")
            menu = QMenu()
            act_refresh = QAction(f"Làm mới ({hotkey.upper()})", menu)
            act_refresh.triggered.connect(trigger)
            menu.addAction(act_refresh)
            act_toggle = QAction("Kéo / Xuyên chuột (F5)", menu)
            act_toggle.triggered.connect(_toggle_bridge.toggled.emit)
            menu.addAction(act_toggle)
            menu.addSeparator()
            act_quit = QAction("Tắt TFT VN AI Coach (Shift+F5)", menu)
            act_quit.triggered.connect(lambda: _on_quit("menu khay hệ thống"))
            menu.addAction(act_quit)
            tray.setContextMenu(menu)
            tray.show()
            _tray_icon_ref.append(tray)
            app._vn_tray_icon = tray
            app._vn_tray_menu = menu
            app.aboutToQuit.connect(tray.hide)

    _apply_click_state()
    sys.exit(app.exec())


def _bind_tk_hotkey(root: Any, hotkey: str, trigger: Callable[[], None]) -> bool:
    """Bind the analysis hotkey in the Tk fallback (P1-9): F9 (or another
    F-key) triggers the same analysis as the button. Returns True when a
    binding was installed. Note this is a window binding, not a global
    hotkey — it fires while the overlay window has focus; the button stays
    as the click path (see README)."""
    key = (hotkey or "f9").strip().lower()
    if key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 12:
        symbol = key.upper()
    else:
        symbol = key
    try:
        root.bind(f"<{symbol}>", lambda event: trigger())
        return True
    except Exception:
        return False


def _tk_set_click_through(root: Any, enabled: bool) -> bool:
    """Toggle WS_EX_TRANSPARENT on the Tk window (Windows only, v1.4).

    Tk has no native click-through; the Win32 extended-style bit is the
    equivalent of Qt's WindowTransparentForInput. Returns True when the
    style was applied; False on non-Windows or any failure (the overlay
    then stays interactive — documented limitation, button still works).
    Never raises."""
    if not win32_hotkey_supported():
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.GetParent.argtypes = [wintypes.HWND]
        user32.GetParent.restype = wintypes.HWND
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetWindowLongW.restype = wintypes.LONG
        user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
        user32.SetWindowLongW.restype = wintypes.LONG
        user32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        user32.SetWindowPos.restype = wintypes.BOOL
        inner = root.winfo_id()
        hwnd = user32.GetParent(inner) or inner
        GWL_EXSTYLE = -20
        WS_EX_LAYERED = 0x00080000
        WS_EX_TRANSPARENT = 0x00000020
        SWP_FLAGS = 0x0001 | 0x0002 | 0x0004 | 0x0020  # NOSIZE|NOMOVE|NOZORDER|FRAMECHANGED
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if enabled:
            style |= WS_EX_LAYERED | WS_EX_TRANSPARENT
        else:
            style &= ~WS_EX_TRANSPARENT
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_FLAGS)
        exclude_window_from_capture(hwnd)
        return True
    except Exception:  # noqa: BLE001 - limitation, not a crash
        return False


def _run_tk_overlay(
    fetch_advice_fn: Callable[[], dict[str, Any]],
    hotkey: str,
    format_fn: Callable[[dict[str, Any]], str] | None = None,
    on_cycle_pin: Callable[[], dict[str, Any] | str | None] | None = None,
    on_ask_llm: Callable[[], dict[str, Any] | str | None] | None = None,
    start_auto_updater: Callable[[Callable[[dict[str, Any]], None]], Any] | None = None,
    start_exit_monitor: Callable[[Callable[[], None]], Any] | None = None,
) -> None:
    import tkinter as tk

    _render = format_fn or format_advice_text

    root = tk.Tk()
    root.title("TFT VN AI Coach")
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.88)
    root.configure(bg="#0f172a")
    # Round-4 fix (P2): position is configurable via overlay_x / overlay_y
    # in config_regions.json, like the PySide6 path — the hardcoded 20,80
    # used to ignore it. Size stays 440x230.
    _ox, _oy = load_overlay_position()
    root.geometry(f"440x230+{_ox}+{_oy}")

    text_var = tk.StringVar(
        value=f"TFT VN AI Coach sẵn sàng.\nNhấn nút bên dưới hoặc [{hotkey.upper()}] để phân tích."
    )
    lbl = tk.Label(
        root, textvariable=text_var, justify="left", anchor="nw",
        bg="#0f172a", fg="#f8fafc", font=("Segoe UI", 10), wraplength=410, padx=10, pady=8
    )
    lbl.pack(fill="both", expand=True)

    # v1.3.1 review round (P2-1): F9 debounce — see the PySide6 trigger.
    _refresh_lock = threading.Lock()

    def trigger():
        # v1.3.1 review round (P2-1): same F9 debounce as the PySide6 path.
        if not _refresh_lock.acquire(blocking=False):
            return
        text_var.set("Đang đọc màn hình và phân tích...")

        def worker():
            try:
                res = fetch_advice_fn()
                txt = res if isinstance(res, str) else _render(res)
                root.after(0, lambda t=txt: text_var.set(t))
            except Exception as ex:
                # Round-5 fix (P2-5, PC): this root.after sat unguarded —
                # if F9 fired during/after destroy() it raised TclError
                # uncaught in the daemon thread (harmless console
                # traceback, no crash). Swallow it: the window is gone.
                try:
                    root.after(0, lambda: text_var.set(f"Lỗi phân tích: {ex}"))
                except Exception:
                    pass
            finally:
                _refresh_lock.release()

        threading.Thread(target=worker, daemon=True).start()

    _tk_quit_done = {"done": False}

    def _tk_quit(reason: str = "") -> None:
        if _tk_quit_done["done"]:
            return
        _tk_quit_done["done"] = True
        if reason:
            print(f"[overlay] Đang tắt TFT VN AI Coach ({reason})...")
        with contextlib.suppress(Exception):
            root.quit()
            root.destroy()

    btn = tk.Button(root, text=f"Phân tích ngay ({hotkey.upper()})", command=trigger, bg="#0284c7", fg="white")
    btn.pack(fill="x", padx=10, pady=(6, 2))
    quit_btn = tk.Button(root, text="✕ Tắt Coach (Shift+F5)", command=lambda: _tk_quit("nút Tắt"), bg="#991b1b", fg="white")
    quit_btn.pack(fill="x", padx=10, pady=(2, 6))
    with contextlib.suppress(Exception):
        root.bind("<Control-q>", lambda event: _tk_quit("Ctrl+Q"))
    install_tk_win32_hotkey(
        root,
        QUIT_HOTKEY,
        lambda: _tk_quit("phím Shift+F5"),
        hotkey_id=_WIN32_QUIT_HOTKEY_ID,
        event_name="<<VNQuit>>",
        modifiers=_MOD_SHIFT,
    )
    # v1.4 click-through toggle (Tk equivalent of the PySide6 path):
    # default click-through when the Win32 style applies, F10 toggles
    # interactive/drag. If the style cannot be applied (non-Windows),
    # the overlay stays interactive and the button keeps working.
    _click_state = ClickThroughState(interactive=False)
    _drag = {"x": 0, "y": 0}

    def _tk_drag_start(event) -> None:
        if _click_state.interactive:
            _drag["x"], _drag["y"] = event.x, event.y

    def _tk_drag_move(event) -> None:
        if _click_state.interactive:
            root.geometry(f"+{root.winfo_x() + event.x - _drag['x']}+{root.winfo_y() + event.y - _drag['y']}")

    try:
        lbl.bind("<ButtonPress-1>", _tk_drag_start)
        lbl.bind("<B1-Motion>", _tk_drag_move)
    except Exception:  # noqa: BLE001 - drag is best-effort, overlay still works
        pass

    def _tk_toggle() -> None:
        _click_state.toggle()
        _tk_set_click_through(root, not _click_state.interactive)
        text_var.set(_click_state.hint())

    root._vn_click_state = _click_state  # keep a reference alive
    if _tk_set_click_through(root, True):
        text_var.set(text_var.get() + "\n" + _click_state.hint())
    else:
        _click_state.interactive = True
        print(
            "[overlay] Tk không bật được xuyên chuột (chỉ Windows) — "
            "overlay giữ tương tác, nút bấm vẫn dùng được.",
            file=sys.stderr,
        )
    _tk_toggle_ok = install_tk_win32_hotkey(
        root, TOGGLE_HOTKEY, _tk_toggle,
        hotkey_id=_WIN32_TOGGLE_HOTKEY_ID, event_name="<<VNToggle>>",
    )
    if not _tk_toggle_ok:
        _tk_toggle_ok = _bind_tk_hotkey(root, TOGGLE_HOTKEY, _tk_toggle)
    if not _tk_toggle_ok:
        print("[overlay] F5 không đăng ký được ở Tk fallback.", file=sys.stderr)
    # v1.3.1 (Q9): global Win32 hotkey in its own thread first (works while
    # the game has focus); window binding only as the fallback when Win32
    # registration is unavailable (non-Windows, or RegisterHotKey failed).
    # Round-4 fix (P2): the old code ignored _bind_tk_hotkey's return, so
    # when BOTH the Win32 registration and the window binding failed
    # nothing was printed (the button still worked, but F9 silently did
    # not). Mirror the PySide6 path: print a console warning AND show it
    # in the overlay text.
    _tk_hotkey_ok = install_tk_win32_hotkey(root, hotkey, trigger)
    _tk_global_ok = _tk_hotkey_ok
    if not _tk_hotkey_ok:
        _tk_hotkey_ok = _bind_tk_hotkey(root, hotkey, trigger)
    if not _tk_hotkey_ok:
        _tk_warning = hotkey_failure_warning(hotkey)
        print(f"[overlay] {_tk_warning.replace(chr(10), ' ')}", file=sys.stderr)
        text_var.set(_tk_warning)
    elif not _tk_global_ok:
        # v1.3.1 r5 post-review (P2-5, PC): Win32 registration failed but
        # the window binding succeeded — F9 then only fires while the
        # overlay has focus (dead in-game), while the overlay still says
        # "Nhấn [F9]". Warn instead of letting the user think F9 works
        # everywhere; keep the ready text and append the warning.
        _tk_partial = (f"{hotkey.upper()} toàn cục không đăng ký được — F9 chỉ "
                       "hoạt động khi cửa sổ overlay đang focus (bấm vào overlay trước).")
        print(f"[overlay] {_tk_partial}", file=sys.stderr)
        text_var.set(text_var.get() + "\n" + _tk_partial)
    if on_cycle_pin is not None:
        def _tk_pin():
            try:
                res = on_cycle_pin()
                txt = res if isinstance(res, str) else (_render(res) if isinstance(res, dict) else "")
                if txt:
                    root.after(0, lambda t=txt: text_var.set(t))
            except Exception:
                pass

        install_tk_win32_hotkey(
            root, PIN_HOTKEY, _tk_pin, hotkey_id=_WIN32_PIN_HOTKEY_ID, event_name="<<VNPin>>"
        )

    if on_ask_llm is not None:
        def _tk_llm():
            def _w():
                try:
                    res = on_ask_llm()
                    txt = res if isinstance(res, str) else (_render(res) if isinstance(res, dict) else "")
                    if txt:
                        root.after(0, lambda t=txt: text_var.set(t))
                except Exception:
                    pass

            threading.Thread(target=_w, daemon=True).start()

        install_tk_win32_hotkey(
            root, LLM_HOTKEY, _tk_llm, hotkey_id=_WIN32_LLM_HOTKEY_ID, event_name="<<VNLlm>>"
        )

    _tk_auto = None
    if start_auto_updater is not None:
        def _tk_push(res: dict[str, Any]) -> None:
            txt = res if isinstance(res, str) else _render(res)
            if txt:
                with contextlib.suppress(Exception):
                    root.after(0, lambda t=txt: text_var.set(t))

        with contextlib.suppress(Exception):
            _tk_auto = start_auto_updater(_tk_push)

    _tk_exit = None
    if start_exit_monitor is not None:
        def _tk_on_game_closed() -> None:
            with contextlib.suppress(Exception):
                root.after(0, lambda: _tk_quit("game TFT đã tắt"))

        with contextlib.suppress(Exception):
            _tk_exit = start_exit_monitor(_tk_on_game_closed)

    try:
        root.mainloop()
    finally:
        if _tk_exit is not None and hasattr(_tk_exit, "stop"):
            with contextlib.suppress(Exception):
                _tk_exit.stop()
        if _tk_auto is not None and hasattr(_tk_auto, "stop"):
            with contextlib.suppress(Exception):
                _tk_auto.stop()
