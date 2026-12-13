"""3-Layer Interactive PySide6 Overlay for TFT VN AI Coach v1.6.5 (100% Read-Only).

Layers:
- Layer 1 (`AnchoredOverlayWindow`): full-screen 1920x1080 click-through canvas
  using `QRegion.setMask()` (diff-cached for 0-flicker) + `setWindowOpacity()`
  + `WDA_EXCLUDEFROMCAPTURE` (NO `WA_TranslucentBackground`, invisible to `mss`).
  * Shop cards: zero-occlusion badges aligned inside the clean top strip of
    each card (`y=931..953`, never covering Gold/Odds/Streak/Lock/Traits/Name)
    + smooth 30 FPS glowing target borders on buy cards + instant clear on roll.
  * Augment cards (`2-1`/`3-2`/`4-2`): anchored tier banners directly above
    each card (`y=218`, zero overlap on card art/text) showing `[S/A/B/C/D]` +
    `★ HỢP BÀI` / `★ LLM CHỌN` + glowing outer card frame on the winner.
  * Arena 28-Hex Projection (`v1.6.5`): calibrated 3D perspective hollow hex
    rings + `★Carry` / `ĐẶT Tank` labels directly on the real 1920x1080 board
    (mirrorable, auto-hidden during combat/augment/carousel, toggleable).
  * Left Item Bench Badges (`v1.6.5`): glowing gold slot frame + `GHÉP TRƯỚC`
    / `GẮN` / `★ ẤN BÀI` / dashed `?` anchored right beside the 10-slot VN bench.
  * Stale data (>18 s): dashed gray `CŨ` tags; true `hide()` on `F6`/idle.
- Layer 2 (`InteractiveCoachWindow`): collapsible HUD panel (1-glance <= 1.5s)
  with 6 colored HUD badges (`?` if unread), 1 prominent Econ/Augment/LLM
  Directive card, full-color Data Dragon Comp Portrait Strip (in-place smooth
  updates) + clickable Top-3 comp switcher pills, and single expandable 6-tab
  Drawer (`Bàn cờ` Hex 4x7 + hover tooltip + Mirror, `Đồ` interactive component
  chips -> BiS + substitute queue, `Odds` Set 19 table + curves, `Lõi`
  comparison + direct F8 LLM button & reasoning, `Scout` Contested pool + Pivot
  warnings, `Log AI` chronological AI reasoning stream for Rule & Qwen3 LLM).
- Layer 3 (Pill + Controls): collapse to compact floating Pill, global `F6`
  true Show/Hide (`hide()`), `F5` click-through lock/unlock + drag + resize
  persisted to `overlay_layout.json`, Opacity + Scale (0.7-1.6x) sliders,
  combat dim (>15s), 1x change pulse, system tray menu, and `Shift+F5` quit.
"""
from __future__ import annotations

import contextlib
import html
import math
import os
import sys
import threading
import time
from typing import Any, Callable

from .overlay import (
    LLM_HOTKEY,
    PIN_HOTKEY,
    QUIT_HOTKEY,
    TOGGLE_HOTKEY,
    ClickThroughState,
    _MOD_SHIFT,
    _WIN32_HOTKEY_ID,
    _WIN32_LLM_HOTKEY_ID,
    _WIN32_PIN_HOTKEY_ID,
    _WIN32_QUIT_HOTKEY_ID,
    _WIN32_TOGGLE_HOTKEY_ID,
    exclude_window_from_capture,
    install_win32_hotkey,
)
from .overlay_state import (
    BAG_SIZES,
    BASE_COMPONENTS,
    LEVELING_CURVES_VI,
    SHOP_ODDS_BY_LEVEL,
    TIER_PALETTE,
    OverlayLayoutConfig,
    build_ai_log_entry,
    build_layer1_model,
    build_layer2_model,
    load_layout_config,
    save_layout_config,
)

_WIN32_HIDE_HOTKEY_ID = 6
HIDE_HOTKEY = "f6"


def build_champion_pixmap_cache(templates: Any | None) -> dict[str, Any]:
    """Build QPixmap thumbnails from `portraits_rgb.npz` (full-color Data Dragon
    artwork) with graceful fallback to grayscale `shop_templates.npz`."""
    cache: dict[str, Any] = {}
    if templates is None:
        return cache
    try:
        import numpy as np
        from PySide6.QtGui import QImage, QPixmap  # type: ignore

        tdir = getattr(templates, "template_dir", None)
        if tdir:
            rgb_path = os.path.join(str(tdir), "portraits_rgb.npz")
            if os.path.exists(rgb_path):
                with np.load(rgb_path, allow_pickle=False) as d:
                    imgs = d["portraits"]
                    names = [str(n) for n in d["names"].tolist()]
                for name, arr in zip(names, imgs):
                    if name in cache:
                        continue
                    arr_c = np.ascontiguousarray(arr, dtype=np.uint8)
                    h, w, _ = arr_c.shape
                    qimg = QImage(arr_c.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
                    cache[name] = QPixmap.fromImage(qimg)
                if cache:
                    return cache

        u8 = getattr(templates, "_templates_u8", None)
        names_list = getattr(templates, "names", None) or []
        if u8 is not None and len(names_list) == len(u8):
            for name, arr in zip(names_list, u8):
                if name in cache:
                    continue
                arr_c = np.ascontiguousarray(arr, dtype=np.uint8)
                h, w = arr_c.shape
                qimg = QImage(arr_c.data, w, h, w, QImage.Format.Format_Grayscale8).copy()
                cache[name] = QPixmap.fromImage(qimg)
    except Exception:
        pass
    return cache


def run_v16_overlay(
    fetch_advice_fn: Callable[[], dict[str, Any]],
    *,
    hotkey: str = "f9",
    store: Any | None = None,
    templates: Any | None = None,
    regions: dict[str, list[int]] | None = None,
    layout_path: str = "",
    on_cycle_pin: Callable[[], dict[str, Any] | str | None] | None = None,
    on_select_pin: Callable[[int | None], dict[str, Any] | str | None] | None = None,
    on_ask_llm: Callable[[], dict[str, Any] | str | None] | None = None,
    start_auto_updater: Callable[[Callable[[dict[str, Any]], None]], Any] | None = None,
    start_exit_monitor: Callable[[Callable[[], None]], Any] | None = None,
    get_active_comp: Callable[[], Any | None] | None = None,
    is_game_foreground: Callable[[], bool] | None = None,
    check_combat_now: Callable[[], bool] | None = None,
) -> None:
    """Launch the 100% read-only 3-Layer Interactive PySide6 Overlay (falls back
    cleanly to legacy `run_overlay` if PySide6 cannot initialize)."""
    try:
        _run_v16_pyside6(
            fetch_advice_fn,
            hotkey=hotkey,
            store=store,
            templates=templates,
            regions=regions,
            layout_path=layout_path,
            on_cycle_pin=on_cycle_pin,
            on_select_pin=on_select_pin,
            on_ask_llm=on_ask_llm,
            start_auto_updater=start_auto_updater,
            start_exit_monitor=start_exit_monitor,
            get_active_comp=get_active_comp,
            is_game_foreground=is_game_foreground,
            check_combat_now=check_combat_now,
        )
    except Exception as ex:  # noqa: BLE001
        print(f"[overlay v1.6] PySide6 3 lớp thất bại ({ex}) — lùi về overlay cơ bản.", file=sys.stderr)
        from .overlay import format_v15_overlay, run_overlay

        run_overlay(
            fetch_advice_fn,
            hotkey=hotkey,
            format_fn=format_v15_overlay,
            on_cycle_pin=on_cycle_pin,
            on_ask_llm=on_ask_llm,
            start_auto_updater=start_auto_updater,
            start_exit_monitor=start_exit_monitor,
        )


def _run_v16_pyside6(
    fetch_advice_fn: Callable[[], dict[str, Any]],
    *,
    hotkey: str,
    store: Any | None,
    templates: Any | None,
    regions: dict[str, list[int]] | None,
    layout_path: str,
    on_cycle_pin: Callable[[], dict[str, Any] | str | None] | None,
    on_select_pin: Callable[[int | None], dict[str, Any] | str | None] | None,
    on_ask_llm: Callable[[], dict[str, Any] | str | None] | None,
    start_auto_updater: Callable[[Callable[[dict[str, Any]], None]], Any] | None,
    start_exit_monitor: Callable[[Callable[[], None]], Any] | None,
    get_active_comp: Callable[[], Any | None] | None,
    is_game_foreground: Callable[[], bool] | None,
    check_combat_now: Callable[[], bool] | None = None,
) -> None:
    from PySide6.QtCore import QObject, QPoint, QPointF, QRect, Qt, QTimer, Signal  # type: ignore
    from PySide6.QtGui import (  # type: ignore
        QAction,
        QBrush,
        QColor,
        QFont,
        QKeySequence,
        QLinearGradient,
        QPainter,
        QPen,
        QPolygon,
        QPolygonF,
        QRegion,
        QShortcut,
    )
    from PySide6.QtWidgets import (  # type: ignore
        QApplication,
        QCheckBox,
        QFrame,
        QGridLayout,
        QHBoxLayout,
        QLabel,
        QMenu,
        QPushButton,
        QSizePolicy,
        QSlider,
        QStackedWidget,
        QStyle,
        QSystemTrayIcon,
        QTextEdit,
        QToolTip,
        QVBoxLayout,
        QWidget,
    )

    app = QApplication.instance() or QApplication(sys.argv)
    layout_cfg = load_layout_config(layout_path)
    pixmaps = build_champion_pixmap_cache(templates)

    # =========================================================================
    # LAYER 1: Zero-Occlusion Anchored Card Badges + Glowing Target Borders
    # Uses QRegion.setMask + setWindowOpacity (NO WA_TranslucentBackground) so
    # Windows 10 DWM honors WDA_EXCLUDEFROMCAPTURE=True -> 100% invisible to mss!
    # =========================================================================
    class AnchoredOverlayWindow(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self._model: dict[str, Any] = {
                "visible": False,
                "shop_badges": [],
                "augment_badges": [],
                "arena_hexes": [],
                "item_bench_badges": [],
            }
            self._glow_phase: float = 0.0
            self._last_mask_key: Any = None
            self._master_hidden: bool = False
            self._enabled: bool = layout_cfg.show_layer1

            self.setWindowOpacity(0.94)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.WindowTransparentForInput
                | Qt.WindowType.WindowDoesNotAcceptFocus
            )
            self.setGeometry(0, 0, 1920, 1080)

            self._anim_timer = QTimer(self)
            self._anim_timer.setInterval(33)  # Smooth 30 FPS shimmer only while targets glow (0% CPU idle)
            self._anim_timer.timeout.connect(self._tick_glow)

        def _tick_glow(self) -> None:
            self._glow_phase = (self._glow_phase + 0.045) % 1.0
            self.update()

        def clear_shop_badges(self) -> None:
            """Instantly clear stale shop badges the moment a roll starts so old
            tags never ghost on top of newly rolled shop cards."""
            if not (self._model.get("shop_badges") or []):
                return
            keep_aug = list(self._model.get("augment_badges") or [])
            keep_hex = list(self._model.get("arena_hexes") or [])
            keep_item = list(self._model.get("item_bench_badges") or [])
            self._model = {
                "visible": bool(keep_aug or keep_hex or keep_item),
                "stale": False,
                "mode": self._model.get("mode", ""),
                "shop_badges": [],
                "augment_badges": keep_aug,
                "arena_hexes": keep_hex,
                "item_bench_badges": keep_item,
            }
            self._rebuild_mask()
            self._sync_visibility()
            self.update()

        def set_master_hidden(self, hidden: bool) -> None:
            self._master_hidden = bool(hidden)
            self._sync_visibility()

        def set_layer_enabled(self, enabled: bool) -> None:
            self._enabled = bool(enabled)
            self._sync_visibility()

        def update_model(self, model: dict[str, Any]) -> None:
            self._model = model or {"visible": False}
            self._rebuild_mask()
            self._sync_visibility()
            self.update()

        def _sync_visibility(self) -> None:
            should_show = (
                (not self._master_hidden)
                and self._enabled
                and bool(self._model.get("visible"))
            )
            has_glow = should_show and (
                any(b.get("highlight") for b in (self._model.get("shop_badges") or []))
                or any(a.get("highlight") for a in (self._model.get("augment_badges") or []))
                or any(ib.get("highlight") for ib in (self._model.get("item_bench_badges") or []))
            )
            if has_glow:
                if not self._anim_timer.isActive():
                    self._anim_timer.start()
            else:
                if self._anim_timer.isActive():
                    self._anim_timer.stop()

            if should_show:
                if not self.isVisible():
                    self.show()
                    with contextlib.suppress(Exception):
                        exclude_window_from_capture(int(self.winId()))
            else:
                if self.isVisible():
                    self.hide()  # True hide() — never alpha=0!

        def _rebuild_mask(self) -> None:
            # Diff-cache mask geometry so periodic stale ticks NEVER trigger
            # redundant setMask() DWM redraw flickers when rects are unchanged!
            mask_key = (
                tuple(
                    (tuple(b["badge_rect"]), bool(b.get("highlight")), tuple(b["card_rect"]))
                    for b in (self._model.get("shop_badges") or [])
                ),
                tuple(
                    (tuple(a["badge_rect"]), bool(a.get("highlight")), tuple(a["card_rect"]) if a.get("card_rect") else None)
                    for a in (self._model.get("augment_badges") or [])
                ),
                tuple(
                    (
                        str(h.get("kind", "")),
                        tuple(tuple(pt) for pt in h["points"]),
                        tuple(h["pill_rect"]) if h.get("pill_rect") else None,
                    )
                    for h in (self._model.get("arena_hexes") or [])
                ),
                tuple(
                    (tuple(ib["badge_rect"]), bool(ib.get("highlight")), tuple(ib["slot_rect"]))
                    for ib in (self._model.get("item_bench_badges") or [])
                ),
            )
            if mask_key == self._last_mask_key:
                return
            self._last_mask_key = mask_key
            reg = QRegion()
            bw = 4
            for b in (self._model.get("shop_badges") or []):
                bx, by, b_w, b_h = b["badge_rect"]
                reg = reg.united(QRegion(QRect(bx, by, b_w, b_h)))
                if b.get("highlight"):
                    cx, cy, cw, ch = b["card_rect"]
                    # 4 crisp border strips framing card — interior stays 100% clear!
                    reg = reg.united(QRegion(QRect(cx - bw, cy - bw, cw + 2 * bw, bw)))
                    reg = reg.united(QRegion(QRect(cx - bw, cy + ch, cw + 2 * bw, bw)))
                    reg = reg.united(QRegion(QRect(cx - bw, cy, bw, ch)))
                    reg = reg.united(QRegion(QRect(cx + cw, cy, bw, ch)))
            for a in (self._model.get("augment_badges") or []):
                ax, ay, aw, ah = a["badge_rect"]
                reg = reg.united(QRegion(QRect(ax, ay, aw, ah)))
                if a.get("highlight") and a.get("card_rect"):
                    cx, cy, cw, ch = a["card_rect"]
                    reg = reg.united(QRegion(QRect(cx - bw, cy - bw, cw + 2 * bw, bw)))
                    reg = reg.united(QRegion(QRect(cx - bw, cy + ch, cw + 2 * bw, bw)))
                    reg = reg.united(QRegion(QRect(cx - bw, cy, bw, ch)))
                    reg = reg.united(QRegion(QRect(cx + cw, cy, bw, ch)))
            # Hollow 28-hex arena rings (outer minus inner = zero occlusion of 3D champions!):
            # - Empty grid cells (`kind=="grid"`): thin 0.94 ring outlining full 4x7 map
            # - Target champion cells: bold 0.87 ring + compact bottom pill
            for h in (self._model.get("arena_hexes") or []):
                pts = h.get("points") or []
                is_grid = h.get("kind") == "grid"
                if len(pts) == 6:
                    cx_h = float(h.get("cx", 0.0))
                    cy_h = float(h.get("cy", 0.0))
                    out_s = 1.025 if is_grid else 1.05
                    in_s = 0.94 if is_grid else 0.86
                    outer_poly = QPolygon([
                        QPoint(int(round(cx_h + (px - cx_h) * out_s)), int(round(cy_h + (py - cy_h) * out_s)))
                        for px, py in pts
                    ])
                    inner_poly = QPolygon([
                        QPoint(int(round(cx_h + (px - cx_h) * in_s)), int(round(cy_h + (py - cy_h) * in_s)))
                        for px, py in pts
                    ])
                    ring = QRegion(outer_poly).subtracted(QRegion(inner_poly))
                    reg = reg.united(ring)
                pr = h.get("pill_rect")
                if pr:
                    reg = reg.united(QRegion(QRect(int(pr[0]), int(pr[1]), int(pr[2]), int(pr[3]))))
            # Left item-bench anchored badges + glowing 3px border around hot/unknown slots
            ibw = 3
            for ib in (self._model.get("item_bench_badges") or []):
                bx, by, b_w, b_h = ib["badge_rect"]
                reg = reg.united(QRegion(QRect(bx, by, b_w, b_h)))
                sx, sy, sw, sh = ib["slot_rect"]
                reg = reg.united(QRegion(QRect(sx - ibw, sy - ibw, sw + 2 * ibw, ibw)))
                reg = reg.united(QRegion(QRect(sx - ibw, sy + sh, sw + 2 * ibw, ibw)))
                reg = reg.united(QRegion(QRect(sx - ibw, sy, ibw, sh)))
                reg = reg.united(QRegion(QRect(sx + sw, sy, ibw, sh)))
            if reg.isEmpty():
                reg = QRegion(QRect(0, 0, 1, 1))
            self.setMask(reg)

        def paintEvent(self, event) -> None:  # noqa: N802
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            font_bold = QFont("Segoe UI", 9, QFont.Weight.Bold)
            font_sm = QFont("Segoe UI", 8, QFont.Weight.Bold)
            font_sub = QFont("Segoe UI", 8)

            # 1. Shop badges (zero-occlusion top strip inside card) + flowing neon border
            for b in (self._model.get("shop_badges") or []):
                pal = b["palette"]
                bx, by, b_w, b_h = b["badge_rect"]
                pen_style = Qt.PenStyle.DashLine if b.get("stale") else Qt.PenStyle.SolidLine
                p.setBrush(QBrush(QColor(pal["bg"])))
                p.setPen(QPen(QColor(pal["border"]), 1.5, pen_style))
                p.drawRect(QRect(bx, by, b_w, b_h))

                if b.get("compact"):
                    p.setFont(font_sm)
                    p.setPen(QColor(pal["fg"]))
                    p.drawText(QRect(bx, by, b_w, b_h), Qt.AlignmentFlag.AlignCenter, b["tag"])
                else:
                    p.setFont(font_bold)
                    p.setPen(QColor(pal["fg"]))
                    txt = b["tag"]
                    if b.get("sub"):
                        txt = f"{txt} · {b['sub']}"
                    p.drawText(
                        QRect(bx + 6, by, b_w - 10, b_h),
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                        txt,
                    )

                if b.get("highlight"):
                    cx, cy, cw, ch = b["card_rect"]
                    bw = 4
                    grad = QLinearGradient(cx, cy, cx + cw, cy + ch)
                    c_main = QColor(pal["glow"])
                    c_hi = QColor("#ffffff")
                    pos = self._glow_phase
                    grad.setColorAt(0.0, c_main)
                    grad.setColorAt(max(0.05, min(0.95, pos)), c_hi)
                    grad.setColorAt(1.0, c_main)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QBrush(grad))
                    p.drawRect(QRect(cx - bw, cy - bw, cw + 2 * bw, bw))
                    p.drawRect(QRect(cx - bw, cy + ch, cw + 2 * bw, bw))
                    p.drawRect(QRect(cx - bw, cy, bw, ch))
                    p.drawRect(QRect(cx + cw, cy, bw, ch))

            # 2. Augment anchored tier banners (directly above cards at y=214) + winning card glow
            for a in (self._model.get("augment_badges") or []):
                pal = a["palette"]
                ax, ay, aw, ah = a["badge_rect"]
                pen_style = Qt.PenStyle.DashLine if a.get("stale") else Qt.PenStyle.SolidLine
                bg_card = "#083344" if a.get("is_llm_pick") else "#0b0f19"
                p.setBrush(QBrush(QColor(bg_card)))
                p.setPen(QPen(QColor(pal["border"]), 2.0, pen_style))
                p.drawRect(QRect(ax, ay, aw, ah))
                # Tier badge square on left
                p.setBrush(QBrush(QColor(pal["bg"])))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRect(QRect(ax + 6, ay + 8, 30, 30))
                p.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
                p.setPen(QColor(pal["fg"]))
                p.drawText(QRect(ax + 6, ay + 8, 30, 30), Qt.AlignmentFlag.AlignCenter, a["tier"])
                # Top title line: Name + ★ LLM CHỌN / ★ HỢP BÀI
                p.setFont(font_bold)
                p.setPen(QColor("#f8fafc"))
                if a.get("is_llm_pick"):
                    star_txt = "  ★ LLM CHỌN"
                elif a.get("is_match"):
                    star_txt = "  ★ HỢP BÀI"
                else:
                    star_txt = ""
                p.drawText(
                    QRect(ax + 44, ay + 4, aw - 50, 20),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    f"{a['name']}{star_txt}",
                )
                # Bottom sub line: Rarity + Reason / MetaTFT source
                p.setFont(font_sub)
                sub_col = "#22d3ee" if a.get("is_llm_pick") else ("#34d399" if a.get("is_match") else "#94a3b8")
                p.setPen(QColor(sub_col))
                rar_p = f"{a['rarity']} · " if a.get("rarity") else ""
                if a.get("is_llm_pick"):
                    sub_t = f"{rar_p}Qwen3 khuyên chọn ô {a['slot'] + 1}"
                elif a.get("reason"):
                    sub_t = f"{rar_p}{a['reason']}"
                elif a["tier"] != "?":
                    sub_t = f"{rar_p}MetaTFT tier [{a['tier']}] · F8 hỏi LLM"
                else:
                    sub_t = f"{rar_p}Bấm F8 hỏi LLM chọn lõi"
                p.drawText(
                    QRect(ax + 44, ay + 24, aw - 50, 18),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                    sub_t,
                )

                # Glowing outer frame around recommended / LLM-picked augment card
                if a.get("highlight") and a.get("card_rect"):
                    cx, cy, cw, ch = a["card_rect"]
                    bw = 4
                    grad = QLinearGradient(cx, cy, cx + cw, cy + ch)
                    c_main = QColor(pal.get("glow") or pal["border"])
                    c_hi = QColor("#ffffff")
                    pos = self._glow_phase
                    grad.setColorAt(0.0, c_main)
                    grad.setColorAt(max(0.05, min(0.95, pos)), c_hi)
                    grad.setColorAt(1.0, c_main)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QBrush(grad))
                    p.drawRect(QRect(cx - bw, cy - bw, cw + 2 * bw, bw))
                    p.drawRect(QRect(cx - bw, cy + ch, cw + 2 * bw, bw))
                    p.drawRect(QRect(cx - bw, cy, bw, ch))
                    p.drawRect(QRect(cx + cw, cy, bw, ch))

            # 3. Calibrated FULL 28-Hex Arena Grid + All Comp Champion Targets (planning phase only)
            for h in (self._model.get("arena_hexes") or []):
                pal = h["palette"]
                pts = h.get("points") or []
                is_grid = h.get("kind") == "grid"
                if len(pts) == 6:
                    poly = QPolygonF([QPointF(float(px), float(py)) for px, py in pts])
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    if is_grid:
                        p.setPen(QPen(QColor(pal["glow"]), 1.6))
                        p.drawPolygon(poly)
                    else:
                        w_glow = 4.6 if h.get("kind") == "carry" else 3.8
                        p.setPen(QPen(QColor(pal["glow"]), w_glow))
                        p.drawPolygon(poly)
                        p.setPen(QPen(QColor(pal["border"]), 2.0))
                        p.drawPolygon(poly)
                pr = h.get("pill_rect")
                if pr and not is_grid:
                    px, py, pw, ph = int(pr[0]), int(pr[1]), int(pr[2]), int(pr[3])
                    p.setBrush(QBrush(QColor(pal["pill_bg"])))
                    p.setPen(QPen(QColor(pal["border"]), 1.6))
                    p.drawRect(QRect(px, py, pw, ph))
                    p.setFont(font_sm)
                    p.setPen(QColor(pal["pill_fg"]))
                    p.drawText(QRect(px, py, pw, ph), Qt.AlignmentFlag.AlignCenter, str(h.get("label") or ""))

            # 4. Left Item Bench Anchored Badges (GHÉP TRƯỚC / GẮN / ★ ẤN BÀI / ?)
            ibw = 3
            for ib in (self._model.get("item_bench_badges") or []):
                pal = ib["palette"]
                bx, by, b_w, b_h = ib["badge_rect"]
                sx, sy, sw, sh = ib["slot_rect"]
                is_dashed = bool(ib.get("stale") or ib.get("kind") == "unknown")
                pen_style = Qt.PenStyle.DashLine if is_dashed else Qt.PenStyle.SolidLine
                # Slot border frame (glowing shimmer on hot craft/emblem/equip, dashed on ?)
                if ib.get("highlight"):
                    grad = QLinearGradient(sx, sy, sx + sw, sy + sh)
                    c_main = QColor(pal.get("glow") or pal["border"])
                    pos = self._glow_phase
                    grad.setColorAt(0.0, c_main)
                    grad.setColorAt(max(0.05, min(0.95, pos)), QColor("#ffffff"))
                    grad.setColorAt(1.0, c_main)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QBrush(grad))
                    p.drawRect(QRect(sx - ibw, sy - ibw, sw + 2 * ibw, ibw))
                    p.drawRect(QRect(sx - ibw, sy + sh, sw + 2 * ibw, ibw))
                    p.drawRect(QRect(sx - ibw, sy, ibw, sh))
                    p.drawRect(QRect(sx + sw, sy, ibw, sh))
                else:
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.setPen(QPen(QColor(pal["border"]), 2.0, pen_style))
                    p.drawRect(QRect(sx - 2, sy - 2, sw + 4, sh + 4))
                # Anchored pill right beside the slot
                p.setBrush(QBrush(QColor(pal["bg"])))
                p.setPen(QPen(QColor(pal["border"]), 1.5, pen_style))
                p.drawRect(QRect(bx, by, b_w, b_h))
                p.setFont(font_sm)
                p.setPen(QColor(pal["fg"]))
                lbl_ib = str(ib.get("tag") or "")
                if ib.get("sub"):
                    lbl_ib = f"{lbl_ib} {ib['sub']}"
                p.drawText(QRect(bx + 3, by, b_w - 6, b_h), Qt.AlignmentFlag.AlignCenter, lbl_ib)

            p.end()

    # =========================================================================
    # Custom Interactive 4x7 Staggered Hex Board Widget with per-hex Hover Tooltip
    # =========================================================================
    class HexBoardWidget(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self._cells: list[dict[str, Any]] = []
            self._hit_centers: list[tuple[float, float, float, dict[str, Any]]] = []
            self.setMinimumHeight(190)
            self.setMouseTracking(True)

        def set_cells(self, cells: list[dict[str, Any]]) -> None:
            self._cells = list(cells or [])
            self.update()

        def mouseMoveEvent(self, event) -> None:  # noqa: N802
            pt = event.position()
            for cx, cy, rad, u in self._hit_centers:
                if math.hypot(pt.x() - cx, pt.y() - cy) <= rad * 0.92:
                    role_vi = "Chủ lực tuyến trước" if u.get("role") == "carry_front" else (
                        "Chủ lực" if u.get("is_carry") else ("Tuyến đầu" if u.get("is_front") else "Kẹp hệ")
                    )
                    star_s = f"{u.get('target_stars', 2)}★"
                    tip = f"{u['name']} ({u['cost']}v · {star_s}) — {role_vi} · Ô {u['coord']}"
                    if u.get("items_vi"):
                        tip += f"\nBiS: {', '.join(u['items_vi'])}"
                    QToolTip.showText(event.globalPosition().toPoint(), tip, self)
                    return
            QToolTip.hideText()
            super().mouseMoveEvent(event)

        def paintEvent(self, event) -> None:  # noqa: N802
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            w = self.width()
            h = self.height()
            radius = min((w - 46) / 15.6, (h - 22) / 7.2)
            radius = max(14.0, min(26.0, radius))
            hex_w = math.sqrt(3.0) * radius
            hex_h = 2.0 * radius
            origin_x = max(28.0, (w - (7.5 * hex_w)) / 2.0 + hex_w * 0.5)
            origin_y = 22.0 + radius

            by_rc = {(int(c["row"]), int(c["col"])): c for c in self._cells}
            row_labels = ("H1", "H2", "H3", "H4")
            self._hit_centers = []

            # Subtle frontline/backline hint header
            p.setFont(QFont("Segoe UI", 8))
            p.setPen(QColor("#64748b"))
            p.drawText(QRect(4, 0, w - 8, 16), Qt.AlignmentFlag.AlignCenter, "▲ H1 Tuyến đầu (Tank)   ·   ▼ H4 Tuyến sau (Carry) — Di chuột vào ô xem BiS")

            for r in range(4):
                cy = origin_y + r * (hex_h * 0.78)
                stagger = (hex_w * 0.5) if (r % 2 == 1) else 0.0
                p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
                p.setPen(QColor("#38bdf8" if r == 0 else ("#fbbf24" if r == 3 else "#64748b")))
                p.drawText(QRect(2, int(cy - 10), 24, 20), Qt.AlignmentFlag.AlignCenter, row_labels[r])

                for c in range(7):
                    cx = origin_x + c * hex_w + stagger
                    pts = QPolygonF([
                        QPointF(cx + radius * math.cos(math.radians(60 * k - 30)),
                                cy + radius * math.sin(math.radians(60 * k - 30)))
                        for k in range(6)
                    ])
                    unit = by_rc.get((r, c))
                    if unit:
                        self._hit_centers.append((cx, cy, radius, unit))
                        col_hex = QColor(unit.get("color", "#38bdf8"))
                        fill_c = QColor("#172554") if unit.get("is_carry") else QColor("#1e293b")
                        p.setBrush(QBrush(fill_c))
                        p.setPen(QPen(col_hex, 2.4 if unit.get("is_carry") else 1.8))
                        p.drawPolygon(pts)
                        p.setFont(QFont("Segoe UI", 7, QFont.Weight.Bold))
                        p.setPen(QColor("#f8fafc"))
                        short_n = str(unit["name"])[:7]
                        p.drawText(QRect(int(cx - radius), int(cy - 10), int(radius * 2), 18), Qt.AlignmentFlag.AlignCenter, short_n)
                        if unit.get("is_carry"):
                            p.setFont(QFont("Segoe UI", 6, QFont.Weight.Bold))
                            p.setPen(QColor("#fbbf24"))
                            star_s = "3★" if unit.get("target_stars") == 3 else "★"
                            p.drawText(QRect(int(cx - radius), int(cy + 4), int(radius * 2), 12), Qt.AlignmentFlag.AlignCenter, star_s)
                    else:
                        p.setBrush(QBrush(QColor("#0f172a")))
                        p.setPen(QPen(QColor("#1e293b"), 1.0))
                        p.drawPolygon(pts)
            p.end()

    # =========================================================================
    # LAYER 2 + LAYER 3: Clean Pure Read-Only Interactive Guidance Panel + Pill
    # =========================================================================
    class Bridge(QObject):
        advice_ready = Signal(object)
        shop_changing = Signal()
        status_msg = Signal(str)
        toggle_click = Signal()
        toggle_hide = Signal()
        quit_req = Signal(str)

    bridge = Bridge()
    layer1 = AnchoredOverlayWindow()
    click_state = ClickThroughState(interactive=False)

    state_box: dict[str, Any] = {
        "advice": None,
        "last_update_ts": None,
        "hidden": False,
        "in_combat": False,
        "waiting_components": [],
        "contested": {},
        "ai_logs": [],
        "log_filter_llm": False,
        "settings_open": False,
        "quit_done": False,
    }

    _COMP_VI_SHORT = {c["en"]: (c["short"], c["color"]) for c in BASE_COMPONENTS}

    class InteractiveCoachWindow(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self._drag_offset: QPoint | None = None
            self._resizing: bool = False
            self._resize_start: QPoint | None = None
            self._resize_orig_w: int = layout_cfg.width
            self._pulse_active: bool = False
            self._strip_cache_key: Any = None
            self._strip_cards_refs: list[tuple[QFrame, QLabel, str, str, bool]] = []
            self._top3_cache_key: Any = None
            self._last_strip_h: int = -1

            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self.setStyleSheet("background-color: #0b0f19; color: #f8fafc; font-family: Segoe UI, sans-serif;")
            self._build_ui()
            self._apply_layout_geometry()
            self._apply_window_opacity()

        def _build_ui(self) -> None:
            root = QVBoxLayout(self)
            root.setContentsMargins(0, 0, 0, 0)
            root.setSpacing(0)

            self._frame = QFrame()
            self._frame.setObjectName("coachFrame")
            root.addWidget(self._frame)
            outer = QVBoxLayout(self._frame)
            outer.setContentsMargins(9, 7, 9, 7)
            outer.setSpacing(6)

            def _mk_btn(txt: str, tip: str, bg: str = "#1e293b", fg: str = "#e2e8f0", w: int | None = None) -> QPushButton:
                b = QPushButton(txt)
                b.setToolTip(tip)
                b.setStyleSheet(
                    f"QPushButton {{ background:{bg}; color:{fg}; border:1px solid #334155; "
                    f"border-radius:4px; padding:2px 6px; font-size:11px; font-weight:bold; }} "
                    f"QPushButton:hover {{ border-color:#38bdf8; }}"
                )
                if w:
                    b.setFixedWidth(w)
                return b

            # --- LAYER 3: Top Pill / Control Bar ---
            top_row = QHBoxLayout()
            top_row.setSpacing(4)

            self._tier_lbl = QLabel("?")
            self._tier_lbl.setFixedSize(23, 23)
            self._tier_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._tier_lbl.setStyleSheet("background:#334155; color:#f8fafc; font-weight:bold; border-radius:4px; font-size:12px;")
            top_row.addWidget(self._tier_lbl)

            self._title_lbl = QLabel("TFT VN AI Coach v1.6.5")
            self._title_lbl.setStyleSheet("font-weight:bold; font-size:12px; color:#f8fafc;")
            top_row.addWidget(self._title_lbl, 1)

            self._pill_summary_lbl = QLabel("")
            self._pill_summary_lbl.setStyleSheet("font-size:11px; color:#38bdf8; font-weight:bold;")
            self._pill_summary_lbl.setVisible(False)
            top_row.addWidget(self._pill_summary_lbl)

            self._btn_pin = _mk_btn("F7", "Đổi/Pin bài Top 3 (F7)", w=28)
            self._btn_pin.clicked.connect(lambda: _trigger_pin())
            top_row.addWidget(self._btn_pin)

            self._btn_llm = _mk_btn("F8 LLM", "Hỏi LLM cục bộ (cả vòng thường & chọn lõi)", bg="#1e1b4b", fg="#c4b5fd")
            self._btn_llm.clicked.connect(lambda: _trigger_llm())
            top_row.addWidget(self._btn_llm)

            self._btn_cfg = _mk_btn("⚙", "Cài đặt Độ mờ / Tỉ lệ / Lớp 1", w=26)
            self._btn_cfg.clicked.connect(self._toggle_settings)
            top_row.addWidget(self._btn_cfg)

            self._btn_collapse = _mk_btn("−", "Thu gọn thành thanh Pill", w=24)
            self._btn_collapse.clicked.connect(self._toggle_collapse)
            top_row.addWidget(self._btn_collapse)

            self._lock_lbl = QLabel("🔒")
            self._lock_lbl.setToolTip("F5: Mở khóa kéo & bấm tab / Khóa xuyên chuột")
            self._lock_lbl.setStyleSheet("color:#94a3b8; font-size:11px; padding:0 2px;")
            top_row.addWidget(self._lock_lbl)

            self._btn_quit = _mk_btn("✕", "Tắt TFT VN AI Coach (Shift+F5)", bg="#991b1b", fg="#ffffff", w=24)
            self._btn_quit.setVisible(False)
            self._btn_quit.clicked.connect(lambda: bridge.quit_req.emit("nút ✕ trên overlay"))
            top_row.addWidget(self._btn_quit)

            outer.addLayout(top_row)

            # --- LAYER 3 Quick Settings Bar ---
            self._settings_box = QFrame()
            self._settings_box.setObjectName("settingsBox")
            self._settings_box.setStyleSheet("QFrame#settingsBox { background:#111827; border:1px solid #334155; border-radius:6px; }")
            sb_ly = QVBoxLayout(self._settings_box)
            sb_ly.setContentsMargins(7, 5, 7, 5)
            sb_ly.setSpacing(4)

            row_op = QHBoxLayout()
            self._lbl_op = QLabel(f"Độ mờ: {int(layout_cfg.opacity * 100)}%")
            self._lbl_op.setStyleSheet("border:none; background:transparent; font-size:11px; color:#cbd5e1;")
            self._sl_op = QSlider(Qt.Orientation.Horizontal)
            self._sl_op.setRange(45, 100)
            self._sl_op.setValue(int(layout_cfg.opacity * 100))
            self._sl_op.valueChanged.connect(self._on_opacity_changed)
            row_op.addWidget(self._lbl_op)
            row_op.addWidget(self._sl_op, 1)
            sb_ly.addLayout(row_op)

            row_sc = QHBoxLayout()
            self._lbl_sc = QLabel(f"Tỉ lệ: {layout_cfg.scale:.2f}x")
            self._lbl_sc.setStyleSheet("border:none; background:transparent; font-size:11px; color:#cbd5e1;")
            self._sl_sc = QSlider(Qt.Orientation.Horizontal)
            self._sl_sc.setRange(70, 160)
            self._sl_sc.setValue(int(layout_cfg.scale * 100))
            self._sl_sc.valueChanged.connect(self._on_scale_changed)
            row_sc.addWidget(self._lbl_sc)
            row_sc.addWidget(self._sl_sc, 1)
            sb_ly.addLayout(row_sc)

            row_chk = QHBoxLayout()
            self._chk_l1 = QCheckBox("Lớp 1 (Badge thẻ)")
            self._chk_l1.setChecked(layout_cfg.show_layer1)
            self._chk_l1.toggled.connect(self._on_toggle_l1)
            self._chk_dim = QCheckBox("Mờ khi giao tranh")
            self._chk_dim.setChecked(layout_cfg.combat_dim)
            self._chk_dim.toggled.connect(self._on_toggle_dim)
            btn_reset = _mk_btn("Reset vị trí", "Đưa overlay về vị trí mặc định")
            btn_reset.clicked.connect(self._reset_layout)
            row_chk.addWidget(self._chk_l1)
            row_chk.addWidget(self._chk_dim)
            row_chk.addWidget(btn_reset)
            sb_ly.addLayout(row_chk)

            row_chk2 = QHBoxLayout()
            self._chk_arena = QCheckBox("Sàn đấu 28 hex")
            self._chk_arena.setToolTip("Vẽ viền ô hex gợi ý trên sàn đấu (tự ẩn khi giao tranh)")
            self._chk_arena.setChecked(layout_cfg.show_arena_hex)
            self._chk_arena.toggled.connect(self._on_toggle_arena)
            self._chk_bench = QCheckBox("Badge túi đồ")
            self._chk_bench.setToolTip("Gắn nhãn GHÉP TRƯỚC / GẮN / ? cạnh cột túi đồ bên trái")
            self._chk_bench.setChecked(layout_cfg.show_item_bench_badges)
            self._chk_bench.toggled.connect(self._on_toggle_bench_badges)
            row_chk2.addWidget(self._chk_arena)
            row_chk2.addWidget(self._chk_bench)
            row_chk2.addStretch(1)
            sb_ly.addLayout(row_chk2)

            self._settings_box.setVisible(False)
            outer.addWidget(self._settings_box)

            # --- LAYER 2 MAIN BODY (hidden when collapsed to Pill) ---
            self._body = QWidget()
            body_ly = QVBoxLayout(self._body)
            body_ly.setContentsMargins(0, 0, 0, 0)
            body_ly.setSpacing(6)

            # 1. 6 Colored HUD Badges
            hud_row = QHBoxLayout()
            hud_row.setSpacing(4)
            self._hud_chips: list[tuple[QLabel, QLabel]] = []
            for lbl_txt in ("Vòng", "Vàng", "Máu", "Cấp", "XP", "Lãi kế"):
                box = QFrame()
                box.setObjectName("hudChip")
                box.setStyleSheet("QFrame#hudChip { background:#111827; border:1px solid #1e293b; border-radius:5px; }")
                bly = QVBoxLayout(box)
                bly.setContentsMargins(4, 3, 4, 3)
                bly.setSpacing(0)
                k_l = QLabel(lbl_txt)
                k_l.setStyleSheet("border:none; background:transparent; font-size:9px; color:#94a3b8;")
                k_l.setAlignment(Qt.AlignmentFlag.AlignCenter)
                v_l = QLabel("?")
                v_l.setStyleSheet("border:none; background:transparent; font-size:12px; font-weight:bold; color:#e2e8f0;")
                v_l.setAlignment(Qt.AlignmentFlag.AlignCenter)
                bly.addWidget(k_l)
                bly.addWidget(v_l)
                hud_row.addWidget(box, 1)
                self._hud_chips.append((k_l, v_l))
            body_ly.addLayout(hud_row)

            # 2. Single Prominent Colored Econ / Augment / LLM Directive Box
            self._dir_box = QFrame()
            self._dir_box.setObjectName("dirBox")
            self._dir_box.setStyleSheet(
                "QFrame#dirBox { background:#0f172a; border:1px solid #38bdf8; border-left:4px solid #38bdf8; border-radius:6px; }"
            )
            dir_ly = QVBoxLayout(self._dir_box)
            dir_ly.setContentsMargins(9, 6, 9, 6)
            dir_ly.setSpacing(2)
            self._dir_title = QLabel("ĐANG CHỜ VÀO TRẬN TFT")
            self._dir_title.setWordWrap(True)
            self._dir_title.setStyleSheet("border:none; background:transparent; font-size:13px; font-weight:bold; color:#f8fafc;")
            self._dir_reason = QLabel("Tự cập nhật siêu nhanh · F9 ép đọc · F8 hỏi LLM · F5 kéo/tabs · F6 ẩn/hiện")
            self._dir_reason.setWordWrap(True)
            self._dir_reason.setStyleSheet("border:none; background:transparent; font-size:11px; color:#cbd5e1;")
            dir_ly.addWidget(self._dir_title)
            dir_ly.addWidget(self._dir_reason)
            body_ly.addWidget(self._dir_box)

            # 3. Full-Color Pinned Comp Portrait Strip + Clickable Top-3 Switcher
            self._strip_frame = QFrame()
            self._strip_frame.setObjectName("stripFrame")
            self._strip_frame.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            self._strip_frame.setStyleSheet("QFrame#stripFrame { background:#111827; border:1px solid #1e293b; border-radius:6px; }")
            strip_outer = QVBoxLayout(self._strip_frame)
            strip_outer.setContentsMargins(6, 5, 6, 5)
            strip_outer.setSpacing(4)
            self._strip_hdr = QLabel("Khung bài gợi ý")
            self._strip_hdr.setStyleSheet("border:none; background:transparent; font-size:10px; color:#94a3b8; font-weight:bold;")
            strip_outer.addWidget(self._strip_hdr)
            self._strip_row = QHBoxLayout()
            self._strip_row.setSpacing(4)
            strip_outer.addLayout(self._strip_row)
            self._top3_row = QHBoxLayout()
            self._top3_row.setSpacing(4)
            strip_outer.addLayout(self._top3_row)
            body_ly.addWidget(self._strip_frame)

            # 3b. Compact 1-Line Auto Item Queue + Contested Summary (matching MAU-LOP-PHU-TFT.html)
            self._quick_queue_lbl = QLabel("")
            self._quick_queue_lbl.setWordWrap(True)
            self._quick_queue_lbl.setVisible(False)
            self._quick_queue_lbl.setStyleSheet(
                "background:#0f172a; color:#fde68a; border:1px solid #334155; "
                "border-radius:5px; padding:4px 7px; font-size:10px; font-weight:bold;"
            )
            body_ly.addWidget(self._quick_queue_lbl)

            # 4. Tab Selector (max 1 expandable drawer open — 6 guidance tabs incl. AI Reasoning Log)
            tab_row = QHBoxLayout()
            tab_row.setSpacing(3)
            self._tab_btns: dict[str, QPushButton] = {}
            tabs_def = [
                ("compact", "Gọn"),
                ("board", "Bàn cờ"),
                ("items", "Đồ"),
                ("odds", "Odds"),
                ("augments", "Lõi"),
                ("scout", "Scout"),
                ("log", "Log AI"),
            ]
            for tid, tlbl in tabs_def:
                tb = _mk_btn(tlbl, f"Mở tab {tlbl}")
                tb.clicked.connect(lambda _=False, k=tid: self._select_tab(k))
                tab_row.addWidget(tb, 1)
                self._tab_btns[tid] = tb
            body_ly.addLayout(tab_row)

            # 5. Expandable Drawer Pages
            self._drawer = QStackedWidget()
            self._drawer.setVisible(False)
            self._build_drawer_pages()
            body_ly.addWidget(self._drawer)

            # 6. Trust Stamp Footer + Resize Grip
            foot_row = QHBoxLayout()
            self._trust_lbl = QLabel("TFT VN AI Coach v1.6.5 · Chỉ đọc màn hình · F6 Ẩn/Hiện · F5 Kéo/Tabs · Shift+F5 Tắt")
            self._trust_lbl.setStyleSheet("font-size:10px; color:#64748b;")
            self._resize_grip = QLabel("◢")
            self._resize_grip.setStyleSheet("font-size:11px; color:#475569;")
            self._resize_grip.setVisible(False)
            foot_row.addWidget(self._trust_lbl, 1)
            foot_row.addWidget(self._resize_grip)
            body_ly.addLayout(foot_row)

            outer.addWidget(self._body)

            self._select_tab(layout_cfg.active_tab, save=False)
            if layout_cfg.collapsed:
                self._apply_collapsed_ui(True)

        def _build_drawer_pages(self) -> None:
            # Index 0: Board (Interactive Hex 4x7 + Mirror + Active Traits)
            p_board = QWidget()
            bl = QVBoxLayout(p_board)
            bl.setContentsMargins(2, 4, 2, 2)
            bl.setSpacing(4)
            bh = QHBoxLayout()
            self._board_traits_lbl = QLabel("Tộc/Hệ: —")
            self._board_traits_lbl.setWordWrap(True)
            self._board_traits_lbl.setStyleSheet("font-size:10px; color:#cbd5e1;")
            btn_mirror = QPushButton("⇄ Lật gương")
            btn_mirror.setStyleSheet("background:#1e293b; color:#38bdf8; border:1px solid #334155; border-radius:4px; padding:2px 7px; font-size:10px; font-weight:bold;")
            btn_mirror.clicked.connect(self._toggle_mirror)
            bh.addWidget(self._board_traits_lbl, 1)
            bh.addWidget(btn_mirror)
            bl.addLayout(bh)
            self._hex_widget = HexBoardWidget()
            bl.addWidget(self._hex_widget)
            self._drawer.addWidget(p_board)

            # Index 1: Items (Auto-detected VN Item Bench + Manual Component Override -> BiS + Substitutes)
            p_items = QWidget()
            il = QVBoxLayout(p_items)
            il.setContentsMargins(2, 4, 2, 2)
            il.setSpacing(4)
            self._auto_bench_lbl = QLabel("Túi đồ tự đọc: (đang chờ dữ liệu trận hoặc thiếu item_icons.npz)")
            self._auto_bench_lbl.setWordWrap(True)
            self._auto_bench_lbl.setStyleSheet(
                "background:#06281e; color:#6ee7b7; border:1px solid #065f46; "
                "border-radius:4px; padding:3px 6px; font-size:10px; font-weight:bold;"
            )
            il.addWidget(self._auto_bench_lbl)
            il.addWidget(QLabel("Thêm thủ công mảnh đồ (nếu cần bổ sung · bấm mảnh để gỡ):"))
            comp_grid = QGridLayout()
            comp_grid.setSpacing(3)
            for idx_c, cdef in enumerate(BASE_COMPONENTS):
                cb = QPushButton(f"+ {cdef['short']}")
                cb.setToolTip(f"Thêm mảnh {cdef['vi']} ({cdef['en']})")
                cb.setStyleSheet(
                    f"QPushButton {{ background:#111827; color:{cdef['color']}; border:1px solid {cdef['color']}; "
                    f"border-radius:4px; padding:3px 4px; font-size:10px; font-weight:bold; }} "
                    f"QPushButton:hover {{ background:#1e293b; }}"
                )
                cb.clicked.connect(lambda _=False, en=cdef["en"]: self._add_waiting_component(en))
                comp_grid.addWidget(cb, idx_c // 4, idx_c % 4)
            il.addLayout(comp_grid)

            q_hdr = QHBoxLayout()
            self._waiting_chips_row = QHBoxLayout()
            self._waiting_chips_row.setSpacing(3)
            self._waiting_empty_lbl = QLabel("Đang có: (chưa chọn mảnh)")
            self._waiting_empty_lbl.setStyleSheet("font-size:10px; color:#94a3b8;")
            self._waiting_chips_row.addWidget(self._waiting_empty_lbl)
            btn_clr_it = QPushButton("Xóa hết")
            btn_clr_it.setStyleSheet("background:#1e293b; color:#f87171; border:1px solid #334155; border-radius:4px; padding:1px 6px; font-size:10px;")
            btn_clr_it.clicked.connect(self._clear_waiting_components)
            q_hdr.addLayout(self._waiting_chips_row, 1)
            q_hdr.addWidget(btn_clr_it)
            il.addLayout(q_hdr)

            self._craftable_lbl = QLabel("Ghép ngay: —")
            self._craftable_lbl.setWordWrap(True)
            self._craftable_lbl.setStyleSheet("font-size:11px; color:#34d399; font-weight:bold;")
            il.addWidget(self._craftable_lbl)
            self._bis_lbl = QLabel("BiS Carry: —")
            self._bis_lbl.setWordWrap(True)
            self._bis_lbl.setStyleSheet("font-size:10px; color:#cbd5e1;")
            il.addWidget(self._bis_lbl)
            self._drawer.addWidget(p_items)

            # Index 2: Odds & Bag Pool + Leveling Curves
            p_odds = QWidget()
            ol = QVBoxLayout(p_odds)
            ol.setContentsMargins(2, 4, 2, 2)
            ol.setSpacing(4)
            self._odds_lbl = QLabel("")
            self._odds_lbl.setWordWrap(True)
            self._odds_lbl.setStyleSheet("font-family: Consolas, monospace; font-size:10px; color:#e2e8f0;")
            ol.addWidget(self._odds_lbl)
            bag_txt = "Bể tướng Set 19: " + " · ".join(f"{c}v:{BAG_SIZES[c]['copies']}" for c in range(1, 6))
            bag_l = QLabel(bag_txt)
            bag_l.setStyleSheet("font-size:10px; color:#fbbf24; font-weight:bold;")
            ol.addWidget(bag_l)
            curve_lines = "\n".join(
                f"• {cv['name']}: " + " → ".join(f"{s[0]}({s[1]})" for s in cv["steps"])
                for cv in LEVELING_CURVES_VI
            )
            cv_l = QLabel(curve_lines)
            cv_l.setWordWrap(True)
            cv_l.setStyleSheet("font-size:10px; color:#94a3b8;")
            ol.addWidget(cv_l)
            self._drawer.addWidget(p_odds)

            # Index 3: Augments Comparison + Direct LLM Augment Pick Button & Reasoning
            p_aug = QWidget()
            al = QVBoxLayout(p_aug)
            al.setContentsMargins(2, 4, 2, 2)
            al.setSpacing(5)
            aug_top = QHBoxLayout()
            aug_hdr = QLabel("So sánh 3 Lõi (MetaTFT Tier + Qwen3 LLM):")
            aug_hdr.setStyleSheet("font-size:10px; color:#94a3b8; font-weight:bold;")
            self._btn_ask_aug_llm = QPushButton("✨ Hỏi LLM chọn lõi (F8)")
            self._btn_ask_aug_llm.setStyleSheet(
                "QPushButton { background:#0e7490; color:#ffffff; border:1px solid #22d3ee; "
                "border-radius:4px; padding:2px 8px; font-size:10px; font-weight:bold; } "
                "QPushButton:hover { background:#0891b2; }"
            )
            self._btn_ask_aug_llm.clicked.connect(lambda: _trigger_llm())
            aug_top.addWidget(aug_hdr, 1)
            aug_top.addWidget(self._btn_ask_aug_llm)
            al.addLayout(aug_top)
            self._aug_detail_lbl = QLabel("Ngoài vòng lõi — khi mở chọn lõi 2-1/3-2/4-2, badge tier S/A/B/C/D tự hiện phía trên 3 thẻ.")
            self._aug_detail_lbl.setWordWrap(True)
            self._aug_detail_lbl.setStyleSheet("font-size:11px; color:#e2e8f0;")
            al.addWidget(self._aug_detail_lbl)
            self._aug_llm_box = QLabel("")
            self._aug_llm_box.setWordWrap(True)
            self._aug_llm_box.setVisible(False)
            self._aug_llm_box.setStyleSheet(
                "background:#083344; color:#cffafe; border:1px solid #22d3ee; border-radius:5px; padding:6px 8px; font-size:10px;"
            )
            al.addWidget(self._aug_llm_box)
            al.addStretch(1)
            self._drawer.addWidget(p_aug)

            # Index 4: Scout / Contested Carry Tracker
            p_scout = QWidget()
            sl = QVBoxLayout(p_scout)
            sl.setContentsMargins(2, 4, 2, 2)
            sl.setSpacing(4)
            sl.addWidget(QLabel("Theo dõi Contested carry (bấm -/+ số bản đối thủ đang giữ):"))
            self._scout_container = QVBoxLayout()
            self._scout_container.setSpacing(3)
            sl.addLayout(self._scout_container)
            self._pivot_lbl = QLabel("Cảnh báo Pivot: Không có")
            self._pivot_lbl.setWordWrap(True)
            self._pivot_lbl.setStyleSheet("font-size:10px; color:#fb923c;")
            sl.addWidget(self._pivot_lbl)
            self._drawer.addWidget(p_scout)

            # Index 5: AI Reasoning Log (Scrollable structured Rule + Qwen3 LLM reasoning history)
            p_log = QWidget()
            ll = QVBoxLayout(p_log)
            ll.setContentsMargins(2, 4, 2, 2)
            ll.setSpacing(4)
            lh = QHBoxLayout()
            lh.setSpacing(4)
            self._log_count_lbl = QLabel("Nhật ký suy luận AI (0 lượt):")
            self._log_count_lbl.setStyleSheet("font-size:10px; color:#94a3b8; font-weight:bold;")
            self._btn_log_all = QPushButton("Tất cả")
            self._btn_log_all.setStyleSheet("background:#0284c7; color:#ffffff; border:1px solid #38bdf8; border-radius:4px; padding:1px 6px; font-size:9px; font-weight:bold;")
            self._btn_log_all.clicked.connect(lambda: self._set_log_filter(False))
            self._btn_log_llm = QPushButton("Chỉ LLM")
            self._btn_log_llm.setStyleSheet("background:#1e293b; color:#cbd5e1; border:1px solid #334155; border-radius:4px; padding:1px 6px; font-size:9px; font-weight:bold;")
            self._btn_log_llm.clicked.connect(lambda: self._set_log_filter(True))
            btn_log_clr = QPushButton("Xóa")
            btn_log_clr.setStyleSheet("background:#1e293b; color:#f87171; border:1px solid #334155; border-radius:4px; padding:1px 6px; font-size:9px;")
            btn_log_clr.clicked.connect(self._clear_ai_logs)
            lh.addWidget(self._log_count_lbl, 1)
            lh.addWidget(self._btn_log_all)
            lh.addWidget(self._btn_log_llm)
            lh.addWidget(btn_log_clr)
            ll.addLayout(lh)

            self._log_view = QTextEdit()
            self._log_view.setReadOnly(True)
            self._log_view.setFixedHeight(210)
            self._log_view.setStyleSheet(
                "QTextEdit { background:#060a12; color:#e2e8f0; border:1px solid #1e293b; "
                "border-radius:5px; padding:4px; font-family: Segoe UI, sans-serif; font-size:10px; }"
            )
            self._log_view.setHtml("<div style='color:#64748b;padding:6px'>Chưa có lượt suy luận nào — khi vào trận hoặc bấm F9/F8, toàn bộ phân tích của AI (Rule + Qwen3 LLM) sẽ hiện tại đây.</div>")
            ll.addWidget(self._log_view)
            self._drawer.addWidget(p_log)

            self._tab_index_map = {
                "board": 0,
                "items": 1,
                "odds": 2,
                "augments": 3,
                "scout": 4,
                "log": 5,
            }

        # -- Layout, Opacity, Scale, Pulse, Collapse ---------------------------
        def _apply_frame_style(self) -> None:
            border_c = "#38bdf8" if self._pulse_active else ("#f59e0b" if click_state.interactive else "#334155")
            bw = 2 if (self._pulse_active or click_state.interactive) else 1
            self._frame.setStyleSheet(
                f"QFrame#coachFrame {{ background-color: #0b0f19; border: {bw}px solid {border_c}; border-radius: 8px; }}"
            )

        def _apply_window_opacity(self) -> None:
            op = layout_cfg.opacity
            if layout_cfg.combat_dim and state_box["in_combat"] and not click_state.interactive:
                op = max(0.45, op - 0.14)
            self.setWindowOpacity(op)

        def _fit_height(self) -> None:
            if self._strip_frame.layout() is not None:
                self._strip_frame.layout().invalidate()
                self._strip_frame.layout().activate()
            self._strip_frame.updateGeometry()
            if self._drawer.isVisible():
                pg = self._drawer.currentWidget()
                if pg is not None:
                    if pg.layout() is not None:
                        pg.layout().invalidate()
                        pg.layout().activate()
                    pg_h = max(80, pg.sizeHint().height() + 4)
                    self._drawer.setFixedHeight(pg_h)
            else:
                self._drawer.setMinimumHeight(0)
                self._drawer.setMaximumHeight(0)
            self._drawer.updateGeometry()
            if self.layout() is not None:
                self.layout().invalidate()
                self.layout().activate()
            sh = self.sizeHint()
            if sh.isValid() and sh.height() > 0:
                self.resize(self.width(), sh.height())

        def _apply_layout_geometry(self) -> None:
            w = int(round(layout_cfg.width * layout_cfg.scale))
            w = max(320, min(760, w))
            self.setFixedWidth(w)
            self.move(layout_cfg.x, layout_cfg.y)
            self._fit_height()

        def _persist_layout(self) -> None:
            layout_cfg.x = self.x()
            layout_cfg.y = self.y()
            save_layout_config(layout_path, layout_cfg)

        def _pulse_once(self) -> None:
            self._pulse_active = True
            self._apply_frame_style()
            QTimer.singleShot(420, self._end_pulse)

        def _end_pulse(self) -> None:
            self._pulse_active = False
            self._apply_frame_style()

        def _toggle_settings(self) -> None:
            state_box["settings_open"] = not state_box["settings_open"]
            self._settings_box.setVisible(state_box["settings_open"])
            self.adjustSize()

        def _on_opacity_changed(self, val: int) -> None:
            layout_cfg.opacity = round(val / 100.0, 2)
            self._lbl_op.setText(f"Độ mờ: {val}%")
            self._apply_window_opacity()
            self._persist_layout()

        def _on_scale_changed(self, val: int) -> None:
            layout_cfg.scale = round(val / 100.0, 2)
            self._lbl_sc.setText(f"Tỉ lệ: {layout_cfg.scale:.2f}x")
            self._apply_layout_geometry()
            self._persist_layout()

        def _on_toggle_l1(self, checked: bool) -> None:
            layout_cfg.show_layer1 = bool(checked)
            layer1.set_layer_enabled(checked)
            self._persist_layout()

        def _on_toggle_dim(self, checked: bool) -> None:
            layout_cfg.combat_dim = bool(checked)
            self._apply_window_opacity()
            self._persist_layout()

        def _on_toggle_arena(self, checked: bool) -> None:
            layout_cfg.show_arena_hex = bool(checked)
            self._persist_layout()
            self._refresh_layer1()

        def _on_toggle_bench_badges(self, checked: bool) -> None:
            layout_cfg.show_item_bench_badges = bool(checked)
            self._persist_layout()
            self._refresh_layer1()

        def _reset_layout(self) -> None:
            fresh = OverlayLayoutConfig()
            layout_cfg.x, layout_cfg.y = fresh.x, fresh.y
            layout_cfg.width, layout_cfg.scale, layout_cfg.opacity = fresh.width, fresh.scale, fresh.opacity
            self._sl_op.setValue(int(fresh.opacity * 100))
            self._sl_sc.setValue(int(fresh.scale * 100))
            self._apply_layout_geometry()
            self._apply_window_opacity()
            self._persist_layout()

        def _apply_collapsed_ui(self, collapsed: bool) -> None:
            layout_cfg.collapsed = bool(collapsed)
            self._body.setVisible(not collapsed)
            self._settings_box.setVisible(False if collapsed else state_box["settings_open"])
            self._pill_summary_lbl.setVisible(collapsed)
            self._btn_collapse.setText("+" if collapsed else "−")
            self.adjustSize()

        def _toggle_collapse(self) -> None:
            self._apply_collapsed_ui(not layout_cfg.collapsed)
            self._persist_layout()

        def _select_tab(self, tab_key: str, *, save: bool = True) -> None:
            if tab_key not in self._tab_btns:
                tab_key = "compact"
            layout_cfg.active_tab = tab_key
            for k, b in self._tab_btns.items():
                active = (k == tab_key)
                b.setStyleSheet(
                    f"QPushButton {{ background:{'#0284c7' if active else '#1e293b'}; "
                    f"color:{'#ffffff' if active else '#cbd5e1'}; border:1px solid "
                    f"{'#38bdf8' if active else '#334155'}; border-radius:4px; padding:2px 4px; font-size:10px; font-weight:bold; }}"
                )
            if tab_key == "compact" or tab_key not in self._tab_index_map:
                self._drawer.setVisible(False)
            else:
                cur_idx = self._tab_index_map[tab_key]
                for p_i in range(self._drawer.count()):
                    pg = self._drawer.widget(p_i)
                    if pg is not None:
                        v_pol = QSizePolicy.Policy.Preferred if p_i == cur_idx else QSizePolicy.Policy.Ignored
                        pg.setSizePolicy(QSizePolicy.Policy.Preferred, v_pol)
                self._drawer.setCurrentIndex(cur_idx)
                self._drawer.setVisible(True)
                self._drawer.updateGeometry()
            self._fit_height()
            QTimer.singleShot(0, self._fit_height)
            if save:
                self._persist_layout()

        def _toggle_mirror(self) -> None:
            layout_cfg.mirror_board = not layout_cfg.mirror_board
            self._persist_layout()
            self.render_current()

        def _add_waiting_component(self, en_name: str) -> None:
            lst = state_box["waiting_components"]
            if len(lst) < 10:
                lst.append(en_name)
            self.render_current()

        def _remove_waiting_component(self, idx_rm: int) -> None:
            lst = state_box["waiting_components"]
            if 0 <= idx_rm < len(lst):
                lst.pop(idx_rm)
            self.render_current()

        def _clear_waiting_components(self) -> None:
            state_box["waiting_components"].clear()
            self.render_current()

        def _adjust_contested(self, unit_en: str, delta: int) -> None:
            cur = int(state_box["contested"].get(unit_en, 0))
            state_box["contested"][unit_en] = max(0, min(30, cur + delta))
            self.render_current()

        def _set_log_filter(self, llm_only: bool) -> None:
            state_box["log_filter_llm"] = bool(llm_only)
            self._btn_log_all.setStyleSheet(
                f"background:{'#1e293b' if llm_only else '#0284c7'}; color:{'#cbd5e1' if llm_only else '#ffffff'}; "
                f"border:1px solid {'#334155' if llm_only else '#38bdf8'}; border-radius:4px; padding:1px 6px; font-size:9px; font-weight:bold;"
            )
            self._btn_log_llm.setStyleSheet(
                f"background:{'#0e7490' if llm_only else '#1e293b'}; color:{'#ffffff' if llm_only else '#cbd5e1'}; "
                f"border:1px solid {'#22d3ee' if llm_only else '#334155'}; border-radius:4px; padding:1px 6px; font-size:9px; font-weight:bold;"
            )
            self._render_ai_log_view()

        def _clear_ai_logs(self) -> None:
            state_box["ai_logs"].clear()
            self._render_ai_log_view()

        def _append_ai_log(self, adv: dict[str, Any]) -> None:
            entry = build_ai_log_entry(adv)
            if not entry:
                return
            logs = state_box["ai_logs"]
            if logs and logs[0].get("dedup_key") == entry["dedup_key"]:
                logs[0] = entry  # update timestamp/latency in-place without spamming duplicates
            else:
                logs.insert(0, entry)
                if len(logs) > 40:
                    del logs[40:]
            self._render_ai_log_view()

        def _render_ai_log_view(self) -> None:
            logs = state_box["ai_logs"]
            llm_only = bool(state_box["log_filter_llm"])
            shown = [e for e in logs if (not llm_only or e["source"] == "LLM")]
            self._log_count_lbl.setText(f"Nhật ký suy luận AI ({len(shown)}/{len(logs)} lượt):")
            if not shown:
                msg = "Chưa có lượt suy luận Qwen3 LLM (bấm F8 để hỏi AI)." if llm_only else "Đang chờ dữ liệu trận đấu (tự cập nhật hoặc bấm F9/F8)..."
                self._log_view.setHtml(f"<div style='color:#64748b;padding:6px'>{html.escape(msg)}</div>")
                return
            blocks: list[str] = []
            for e in shown[:25]:
                is_llm = e["source"] == "LLM"
                b_col = "#22d3ee" if is_llm else "#10b981"
                bg_c = "#082433" if is_llm else "#0f172a"
                tag_lbl = "✨ QWEN3 LLM" if is_llm else "⚡ RULE+META"
                hdr = (
                    f"<span style='color:{b_col};font-weight:bold'>[{tag_lbl}]</span> "
                    f"<span style='color:#94a3b8'>{html.escape(e['ts_str'])} · {html.escape(e['stage'])}</span> "
                    f"<b style='color:#f8fafc'>{html.escape(e['headline'])}</b>"
                )
                step_html = "".join(
                    f"<div style='color:#cbd5e1;margin-top:2px'>• {html.escape(st)}</div>"
                    for st in e["steps"]
                )
                warn_html = "".join(
                    f"<div style='color:#fbbf24;margin-top:2px'>⚠ {html.escape(w)}</div>"
                    for w in e["warnings"]
                )
                blocks.append(
                    f"<div style='background:{bg_c};border-left:3px solid {b_col};padding:4px 6px;margin-bottom:5px;border-radius:3px'>"
                    f"{hdr}{step_html}{warn_html}</div>"
                )
            self._log_view.setHtml("".join(blocks))

        # -- Click-through, Drag, Resize ---------------------------------------
        def apply_click_state(self) -> None:
            flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            if not click_state.interactive:
                flags |= Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus
            self.setWindowFlags(flags)
            self._lock_lbl.setText("🔓" if click_state.interactive else "🔒")
            self._btn_quit.setVisible(click_state.interactive)
            self._resize_grip.setVisible(click_state.interactive)
            self._apply_frame_style()
            if not state_box["hidden"]:
                self.show()
                self.adjustSize()
                with contextlib.suppress(Exception):
                    exclude_window_from_capture(int(self.winId()))

        def mousePressEvent(self, event) -> None:  # noqa: N802
            if click_state.interactive and event.button() == Qt.MouseButton.LeftButton:
                pt = event.position().toPoint()
                if pt.x() >= self.width() - 22 and pt.y() >= self.height() - 22:
                    self._resizing = True
                    self._resize_start = event.globalPosition().toPoint()
                    self._resize_orig_w = layout_cfg.width
                else:
                    self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            super().mousePressEvent(event)

        def mouseMoveEvent(self, event) -> None:  # noqa: N802
            if click_state.interactive:
                if self._resizing and self._resize_start is not None:
                    dx = event.globalPosition().toPoint().x() - self._resize_start.x()
                    layout_cfg.width = int(max(320, min(720, self._resize_orig_w + dx / max(0.7, layout_cfg.scale))))
                    self._apply_layout_geometry()
                elif self._drag_offset is not None:
                    self.move(event.globalPosition().toPoint() - self._drag_offset)
            super().mouseMoveEvent(event)

        def mouseReleaseEvent(self, event) -> None:  # noqa: N802
            if self._resizing or self._drag_offset is not None:
                self._resizing = False
                self._drag_offset = None
                self._persist_layout()
            super().mouseReleaseEvent(event)

        # -- Full Render from Pure View Models ---------------------------------
        def _refresh_layer1(self) -> None:
            comp = get_active_comp() if get_active_comp is not None else None
            l1 = build_layer1_model(
                state_box["advice"],
                regions=regions,
                last_update_ts=state_box["last_update_ts"],
                contested_counts=state_box["contested"],
                comp=comp,
                store=store,
                mirror_board=layout_cfg.mirror_board,
                in_combat=bool(state_box["in_combat"]),
                show_arena_hex=bool(layout_cfg.show_arena_hex),
                show_item_bench_badges=bool(layout_cfg.show_item_bench_badges),
                manual_components=state_box["waiting_components"],
            )
            layer1.update_model(l1)

        def render_current(self, *, pulse: bool = False) -> None:
            adv = state_box["advice"]
            comp = get_active_comp() if get_active_comp is not None else None
            l2 = build_layer2_model(
                adv,
                store=store,
                comp=comp,
                waiting_components=state_box["waiting_components"],
                contested_counts=state_box["contested"],
                mirror_board=layout_cfg.mirror_board,
            )

            # Top Pill bar
            cs = l2["comp_strip"]
            t_letter = cs["tier"]
            t_pal = TIER_PALETTE.get(t_letter, {"bg": "#334155", "fg": "#f8fafc"})
            self._tier_lbl.setText(t_letter)
            self._tier_lbl.setStyleSheet(
                f"background:{t_pal['bg']}; color:{t_pal['fg']}; font-weight:bold; border-radius:4px; font-size:12px;"
            )
            pin_icon = "📌 " if cs["pinned"] else ""
            avg_s = f" ({cs['avg']:.2f})" if isinstance(cs.get("avg"), (int, float)) else ""
            self._title_lbl.setText(f"{pin_icon}{cs['name']}{avg_s}")
            hud = l2["hud"]
            self._pill_summary_lbl.setText(f"{hud[0]['value']} · {hud[1]['value']} · ♥{hud[2]['value']}")

            # 6 HUD Badges
            for i, chip in enumerate(hud[:6]):
                k_l, v_l = self._hud_chips[i]
                k_l.setText(chip["label"])
                v_l.setText(chip["value"])
                v_l.setStyleSheet(f"border:none; background:transparent; font-size:12px; font-weight:bold; color:{chip['color']};")

            # Single Prominent Directive Box
            d = l2["directive"]
            self._dir_box.setStyleSheet(
                f"QFrame#dirBox {{ background:{d['bg']}; border:1px solid {d['accent']}; "
                f"border-left:4px solid {d['accent']}; border-radius:6px; }}"
            )
            self._dir_title.setText(d["title"])
            self._dir_reason.setText(d["reason"])

            # Comp Portrait Strip (zero-flicker in-place highlight update on rolls!)
            units_v = cs.get("units") or []
            self._strip_hdr.setText(
                f"Đội hình ({cs.get('levelling') or 'chuẩn'} · sáng = có shop/hệ · di chuột xem BiS):"
                if units_v else "Chưa có khung bài (đang chờ vào trận)"
            )
            p_sz = int(round(46 * max(0.8, min(1.25, layout_cfg.scale))))
            pic_h = int(p_sz * 0.72)
            strip_sig = (cs.get("name"), p_sz, tuple(u["name"] for u in units_v[:7]))
            if strip_sig == self._strip_cache_key and len(self._strip_cards_refs) == len(units_v[:7]):
                # Fast-path in-place update during shop rolls: 0 widget teardown, 0 flicker!
                for (card, nm, _u_name, border_col, is_carry), uv in zip(self._strip_cards_refs, units_v[:7]):
                    bg_card = "#1e293b" if uv["in_shop"] else "#0f172a"
                    card.setStyleSheet(
                        f"QFrame#unitCard {{ background:{bg_card}; border:2px solid {border_col}; border-radius:5px; }}"
                    )
                    nm.setStyleSheet(
                        f"border:none; background:transparent; font-size:9px; font-weight:{'bold' if is_carry else 'normal'}; "
                        f"color:{'#fde047' if uv['in_shop'] else ('#f8fafc' if uv['bright'] else '#94a3b8')};"
                    )
            else:
                self._strip_cache_key = strip_sig
                self._strip_cards_refs = []
                while self._strip_row.count():
                    item = self._strip_row.takeAt(0)
                    w_old = item.widget()
                    if w_old is not None:
                        w_old.setParent(None)
                        w_old.deleteLater()
                for uv in units_v[:7]:
                    card = QFrame(self._strip_frame)
                    card.setObjectName("unitCard")
                    card.setFixedHeight(pic_h + 22)
                    border_col = uv["color"]
                    bg_card = "#1e293b" if uv["in_shop"] else "#0f172a"
                    card.setStyleSheet(
                        f"QFrame#unitCard {{ background:{bg_card}; border:2px solid {border_col}; border-radius:5px; }}"
                    )
                    cly = QVBoxLayout(card)
                    cly.setContentsMargins(2, 2, 2, 2)
                    cly.setSpacing(1)
                    pic = QLabel(card)
                    pic.setFixedSize(p_sz, pic_h)
                    pic.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    pic.setStyleSheet("border:none; background:#0b0f19;")
                    pm = pixmaps.get(uv["name"])
                    if pm is not None:
                        pic.setPixmap(pm.scaled(pic.width(), pic.height(), Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))
                    else:
                        pic.setText(uv["name"][:2].upper())
                        pic.setStyleSheet(f"border:none; background:#1e293b; color:{border_col}; font-weight:bold; font-size:11px;")
                    cly.addWidget(pic)
                    star_txt = "3★" if uv["target_stars"] == 3 else ("★" if uv["is_carry"] else "")
                    nm = QLabel(f"{uv['name'][:6]}{star_txt}", card)
                    nm.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    nm.setStyleSheet(
                        f"border:none; background:transparent; font-size:9px; font-weight:{'bold' if uv['is_carry'] else 'normal'}; "
                        f"color:{'#fde047' if uv['in_shop'] else ('#f8fafc' if uv['bright'] else '#94a3b8')};"
                    )
                    cly.addWidget(nm)
                    tip = f"{uv['name']} ({uv['cost']}v) · Hệ: {', '.join(uv['traits'])}"
                    if uv["bis_vi"]:
                        tip += f"\nBiS: {', '.join(uv['bis_vi'])}"
                    card.setToolTip(tip)
                    self._strip_row.addWidget(card)
                    card.show()
                    self._strip_cards_refs.append((card, nm, uv["name"], border_col, bool(uv["is_carry"])))

            # Clickable Top-3 Comp Switcher Pills (cached to avoid teardown on rolls!)
            top3_list = (l2.get("top_comps") or [])[:3]
            top3_sig = tuple((int(tc.get("idx") or 1), str(tc.get("name") or ""), bool(tc.get("pinned")), tc.get("avg")) for tc in top3_list)
            if top3_sig != self._top3_cache_key:
                self._top3_cache_key = top3_sig
                while self._top3_row.count():
                    it3 = self._top3_row.takeAt(0)
                    w3 = it3.widget()
                    if w3 is not None:
                        w3.setParent(None)
                        w3.deleteLater()
                for tc in top3_list:
                    idx_t = int(tc.get("idx") or 1)
                    is_p = bool(tc.get("pinned"))
                    avg_t = tc.get("avg")
                    avg_part = f" {avg_t:.2f}" if isinstance(avg_t, (int, float)) else ""
                    short_name = str(tc.get("name") or "")[:16]
                    pb = QPushButton(f"{'📌 ' if is_p else f'#{idx_t} '}{short_name}{avg_part}", self._strip_frame)
                    pb.setToolTip("Bấm để ghim/bỏ ghim đội hình này (hoặc dùng phím F7)")
                    pb.setStyleSheet(
                        f"QPushButton {{ background:{'#0369a1' if is_p else '#0f172a'}; "
                        f"color:{'#ffffff' if is_p else '#94a3b8'}; border:1px solid {'#38bdf8' if is_p else '#1e293b'}; "
                        f"border-radius:4px; padding:2px 5px; font-size:9px; font-weight:{'bold' if is_p else 'normal'}; }} "
                        f"QPushButton:hover {{ border-color:#38bdf8; color:#f8fafc; }}"
                    )
                    pb.clicked.connect(lambda _=False, i=idx_t: _trigger_select_pin(i))
                    self._top3_row.addWidget(pb, 1)
                    pb.show()
            strip_h = (pic_h + (82 if top3_list else 54)) if units_v else 30
            strip_h_changed = (strip_h != self._last_strip_h)
            if strip_h_changed:
                self._last_strip_h = strip_h
                self._strip_frame.setFixedHeight(strip_h)

            # Compact 1-line Item Queue + Contested summary (visible in Gọn mode!)
            qq_txt = str(l2.get("quick_queue_line") or "").strip()
            qq_changed = (qq_txt != self._quick_queue_lbl.text()) or (bool(qq_txt) != self._quick_queue_lbl.isVisible())
            self._quick_queue_lbl.setText(qq_txt)
            self._quick_queue_lbl.setVisible(bool(qq_txt))

            # Drawer: Board
            tr_map = l2.get("active_traits") or {}
            self._board_traits_lbl.setText(
                "Tộc/Hệ: " + (", ".join(f"{k} {v}" for k, v in tr_map.items()) if tr_map else "Chưa đọc được")
            )
            self._hex_widget.set_cells(l2["hex_cells"])

            # Drawer: Items (auto-detected VN item bench + clickable manual override chips -> BiS + substitutes)
            bsum = l2.get("bench_summary") or {}
            auto_parts: list[str] = []
            for it in (bsum.get("detected_completed") or []):
                auto_parts.append(f"★{it.get('name_vi') or it.get('name_en')}")
            for it in (bsum.get("detected_emblems") or []):
                auto_parts.append(f"◆{it.get('name_vi') or it.get('name_en')}")
            for it in (bsum.get("detected_components") or []):
                auto_parts.append(str(it.get("name_vi") or it.get("name_en")))
            unk_n = len(bsum.get("unknown_slots") or [])
            if unk_n:
                auto_parts.append(f"? (chưa đọc chắc ×{unk_n})")
            if auto_parts:
                self._auto_bench_lbl.setText("Túi đồ tự đọc (Set 19): " + " · ".join(auto_parts[:10]))
            else:
                self._auto_bench_lbl.setText("Túi đồ tự đọc: Trống (hoặc chưa tải icon Set 19)")

            while self._waiting_chips_row.count():
                itw = self._waiting_chips_row.takeAt(0)
                w_it = itw.widget()
                if w_it is not None:
                    w_it.setParent(None)
                    w_it.deleteLater()
            w_list = state_box["waiting_components"]
            if not w_list:
                lbl_e = QLabel("Đang có: (chưa chọn mảnh)")
                lbl_e.setStyleSheet("font-size:10px; color:#94a3b8;")
                self._waiting_chips_row.addWidget(lbl_e)
                lbl_e.show()
            else:
                for i_w, en_w in enumerate(w_list[:8]):
                    sh_w, col_w = _COMP_VI_SHORT.get(en_w, (en_w[:5], "#fbbf24"))
                    wb = QPushButton(f"{sh_w} ×")
                    wb.setToolTip(f"Bấm để gỡ 1 mảnh {en_w}")
                    wb.setStyleSheet(
                        f"background:#1e293b; color:{col_w}; border:1px solid {col_w}; "
                        f"border-radius:3px; padding:1px 4px; font-size:9px; font-weight:bold;"
                    )
                    wb.clicked.connect(lambda _=False, idx_r=i_w: self._remove_waiting_component(idx_r))
                    self._waiting_chips_row.addWidget(wb)
                    wb.show()
                self._waiting_chips_row.addStretch(1)

            iq = l2["item_queue"]
            craft_lines: list[str] = []
            if iq["craftable"]:
                craft_lines.append(
                    "Ghép BiS ngay:\n" + "\n".join(
                        f"#{c['priority']} {c['item_vi']} ({'+'.join(c['recipe_vi'])}) → {c['unit']}"
                        for c in iq["craftable"]
                    )
                )
            alts = iq.get("alternatives") or []
            if alts:
                craft_lines.append(
                    "Đồ thay thế ghép được: " + " · ".join(
                        f"{a['item_vi']} ({'+'.join(a['recipe_vi'])})" for a in alts[:3]
                    )
                )
            self._craftable_lbl.setText(
                "\n".join(craft_lines) if craft_lines else "Ghép ngay: Chưa đủ công thức từ mảnh đã chọn"
            )
            if iq["carry_bis"]:
                self._bis_lbl.setText(
                    "BiS MetaTFT:\n" + "\n".join(f"• {b['unit']}: {' · '.join(b['items_vi'])}" for b in iq["carry_bis"])
                )

            # Drawer: Odds
            cur_lv = l2.get("level")
            odds_lines = ["Cấp |  1v |  2v |  3v |  4v |  5v"]
            for lv in range(3, 11):
                o = SHOP_ODDS_BY_LEVEL[lv]
                mark = "◀" if lv == cur_lv else " "
                odds_lines.append(f"Lv{lv:<2d}| {o[0]:2d}% | {o[1]:2d}% | {o[2]:2d}% | {o[3]:2d}% | {o[4]:2d}% {mark}")
            self._odds_lbl.setText("\n".join(odds_lines))

            # Drawer: Augments + LLM Pick & Reasoning
            augs = l2.get("augments") or []
            tiers = l2.get("augment_slot_tiers") or {}
            matches = l2.get("augment_matches") or {}
            llm_pick = l2.get("llm_pick")
            llm_reason = str(l2.get("llm_reason") or "").strip()
            rar_vi = {"silver": "Bạc", "gold": "Vàng", "prismatic": "Kim Cương"}
            if augs and any(isinstance(a, dict) and a.get("apiName") for a in augs):
                alines = []
                for idx_a, a in enumerate(augs[:3], 1):
                    nm_a = a.get("name_vi") or a.get("name_en") or "?"
                    r_s = rar_vi.get(str(a.get("rarity") or "").lower(), "")
                    r_p = f"({r_s}) " if r_s else ""
                    ti = tiers.get(idx_a) or tiers.get(str(idx_a)) or {}
                    t_s = f"[{ti['tier']}] " if ti.get("tier") else ""
                    m_s = f" ★ Hợp bài ({matches.get(idx_a) or matches.get(str(idx_a))})" if (idx_a in matches or str(idx_a) in matches) else ""
                    l_s = "  ← ★ LLM CHỌN" if (isinstance(llm_pick, int) and llm_pick == idx_a) else ""
                    alines.append(f"[{idx_a}] {t_s}{r_p}{nm_a}{m_s}{l_s}")
                self._aug_detail_lbl.setText("\n".join(alines))
                if isinstance(llm_pick, int) or llm_reason:
                    self._aug_llm_box.setVisible(True)
                    hdr_l = f"★ Qwen3 LLM chọn ô {llm_pick}: " if isinstance(llm_pick, int) else "Qwen3 LLM: "
                    self._aug_llm_box.setText(f"{hdr_l}{llm_reason or 'Đã hoàn tất phân tích.'}")
                else:
                    self._aug_llm_box.setVisible(False)
            else:
                self._aug_detail_lbl.setText("Ngoài vòng lõi — khi mở chọn lõi 2-1/3-2/4-2, badge tier S/A/B/C/D tự hiện phía trên 3 thẻ.")
                self._aug_llm_box.setVisible(False)

            # Drawer: Scout / Contested
            while self._scout_container.count():
                it = self._scout_container.takeAt(0)
                if it.layout() is not None:
                    while it.layout().count():
                        sub = it.layout().takeAt(0)
                        if sub.widget():
                            sub.widget().deleteLater()
            for crow in l2["contested"]:
                r_ly = QHBoxLayout()
                r_col = "#ef4444" if "CAO" in crow["risk"] else ("#f59e0b" if "TRUNG" in crow["risk"] else "#34d399")
                info = QLabel(
                    f"{crow['unit']} ({crow['cost']}v): còn {crow['remaining']}/{crow['bag_max']} · "
                    f"<span style='color:{r_col};font-weight:bold'>{crow['risk']}</span>"
                )
                info.setStyleSheet("font-size:10px; color:#e2e8f0;")
                b_m = QPushButton("-")
                b_m.setFixedWidth(22)
                b_m.clicked.connect(lambda _=False, u=crow["unit"]: self._adjust_contested(u, -1))
                b_p = QPushButton("+")
                b_p.setFixedWidth(22)
                b_p.clicked.connect(lambda _=False, u=crow["unit"]: self._adjust_contested(u, 1))
                r_ly.addWidget(info, 1)
                r_ly.addWidget(b_m)
                r_ly.addWidget(b_p)
                self._scout_container.addLayout(r_ly)
            pvs = l2.get("pivot_warnings") or []
            self._pivot_lbl.setText("Cảnh báo Pivot: " + (" | ".join(pvs) if pvs else "Không có"))

            self._trust_lbl.setText(l2["trust_stamp"])
            self._refresh_layer1()
            if strip_h_changed or qq_changed or self._drawer.isVisible():
                self._fit_height()
            if pulse:
                self._pulse_once()

    win = InteractiveCoachWindow()

    # -- Signal Handlers -------------------------------------------------------
    _refresh_lock = threading.Lock()
    _llm_lock = threading.Lock()

    def _on_advice_ready(adv: Any) -> None:
        if isinstance(adv, dict):
            state_box["advice"] = adv
            state_box["last_update_ts"] = time.time()
            state_box["in_combat"] = bool(adv.get("in_combat", False))
            win._apply_window_opacity()
            win._append_ai_log(adv)
            win.render_current(pulse=True)
        elif isinstance(adv, str) and adv:
            win._dir_reason.setText(adv)

    def _on_shop_changing() -> None:
        # Immediately clear old shop badges on roll start so stale tags never ghost over new cards!
        layer1.clear_shop_badges()

    def _on_status_msg(msg: str) -> None:
        if msg:
            win._dir_reason.setText(msg)

    def _on_toggle_click() -> None:
        click_state.toggle()
        if click_state.interactive:
            state_box["in_combat"] = False
        win._apply_window_opacity()
        win.apply_click_state()

    def _on_toggle_hide() -> None:
        state_box["hidden"] = not state_box["hidden"]
        if state_box["hidden"]:
            win.hide()
            layer1.set_master_hidden(True)
        else:
            layer1.set_master_hidden(False)
            win.apply_click_state()

    _tray_refs: list[Any] = []

    def _on_quit(reason: str = "") -> None:
        if state_box["quit_done"]:
            return
        state_box["quit_done"] = True
        print(f"[overlay] Đang tắt TFT VN AI Coach ({reason})..." if reason else "[overlay] Đang tắt TFT VN AI Coach...")
        layer1.hide()
        for ti in _tray_refs:
            with contextlib.suppress(Exception):
                ti.hide()
        app.quit()

    bridge.advice_ready.connect(_on_advice_ready)
    bridge.shop_changing.connect(_on_shop_changing)
    bridge.status_msg.connect(_on_status_msg)
    bridge.toggle_click.connect(_on_toggle_click)
    bridge.toggle_hide.connect(_on_toggle_hide)
    bridge.quit_req.connect(_on_quit)

    def _trigger_refresh() -> None:
        if not _refresh_lock.acquire(blocking=False):
            return
        def _w() -> None:
            try:
                res = fetch_advice_fn()
                bridge.advice_ready.emit(res)
            except Exception as ex:
                bridge.status_msg.emit(f"Lỗi đọc màn hình: {ex}")
            finally:
                _refresh_lock.release()
        threading.Thread(target=_w, daemon=True).start()

    def _trigger_pin() -> None:
        if on_cycle_pin is None:
            return
        try:
            res = on_cycle_pin()
            if res is not None:
                bridge.advice_ready.emit(res)
        except Exception as ex:
            bridge.status_msg.emit(f"Lỗi đổi bài: {ex}")

    def _trigger_select_pin(slot_idx: int) -> None:
        if on_select_pin is None:
            _trigger_pin()
            return
        try:
            res = on_select_pin(slot_idx)
            if res is not None:
                bridge.advice_ready.emit(res)
        except Exception as ex:
            bridge.status_msg.emit(f"Lỗi chọn bài: {ex}")

    def _trigger_llm() -> None:
        if on_ask_llm is None:
            return
        if not _llm_lock.acquire(blocking=False):
            return
        bridge.status_msg.emit("✨ Đang hỏi Qwen3 LLM cục bộ (127.0.0.1:8080)...")
        def _w() -> None:
            try:
                res = on_ask_llm()
                if isinstance(res, dict):
                    bridge.advice_ready.emit(res)
                elif isinstance(res, str):
                    bridge.status_msg.emit(res[:160])
            except Exception as ex:
                bridge.status_msg.emit(f"Lỗi LLM: {ex}")
            finally:
                _llm_lock.release()
        threading.Thread(target=_w, daemon=True).start()

    # Periodic stale & combat-dim timer (1.5s lightweight check, 0 OCR)
    stale_timer = QTimer(win)
    stale_timer.setInterval(1500)
    def _tick_stale() -> None:
        if state_box["advice"] is not None:
            win._refresh_layer1()
        fg_now = bool(is_game_foreground()) if is_game_foreground is not None else False
        last_ts = state_box["last_update_ts"]
        live_combat = False
        if fg_now and check_combat_now is not None and state_box["advice"] is not None:
            with contextlib.suppress(Exception):
                live_combat = bool(check_combat_now())
        new_dim = bool(
            fg_now
            and (
                live_combat
                or (
                    not click_state.interactive
                    and last_ts is not None
                    and (time.time() - float(last_ts)) > 15.0
                )
            )
        )
        if new_dim != state_box["in_combat"]:
            state_box["in_combat"] = new_dim
            if isinstance(state_box["advice"], dict):
                state_box["advice"]["in_combat"] = new_dim
            win._apply_window_opacity()
            if state_box["advice"] is not None:
                win._refresh_layer1()
        if not fg_now and not click_state.interactive:
            layer1.set_master_hidden(True)
        elif not state_box["hidden"]:
            layer1.set_master_hidden(False)
    stale_timer.timeout.connect(_tick_stale)
    stale_timer.start()

    # 6 Global Win32 Hotkeys (100% listen-only; F5 toggle & Shift+F5 quit; zero ESC hijack!)
    install_win32_hotkey(app, hotkey, _trigger_refresh, hotkey_id=_WIN32_HOTKEY_ID)
    install_win32_hotkey(app, TOGGLE_HOTKEY, bridge.toggle_click.emit, hotkey_id=_WIN32_TOGGLE_HOTKEY_ID)
    install_win32_hotkey(app, PIN_HOTKEY, _trigger_pin, hotkey_id=_WIN32_PIN_HOTKEY_ID)
    install_win32_hotkey(app, LLM_HOTKEY, _trigger_llm, hotkey_id=_WIN32_LLM_HOTKEY_ID)
    install_win32_hotkey(app, HIDE_HOTKEY, bridge.toggle_hide.emit, hotkey_id=_WIN32_HIDE_HOTKEY_ID)
    install_win32_hotkey(
        app, QUIT_HOTKEY, lambda: bridge.quit_req.emit("phím Shift+F5"),
        hotkey_id=_WIN32_QUIT_HOTKEY_ID, modifiers=_MOD_SHIFT,
    )

    _qsc = QShortcut(QKeySequence("Ctrl+Q"), win)
    _qsc.activated.connect(lambda: bridge.quit_req.emit("Ctrl+Q"))
    win._vn_qsc = _qsc

    # Settle-Window auto updater (passes on_shop_changing for instant stale-badge clear on roll!)
    _auto_handle = None
    if start_auto_updater is not None:
        try:
            _auto_handle = start_auto_updater(
                lambda res: bridge.advice_ready.emit(res),
                on_shop_changing=bridge.shop_changing.emit,
            )
        except TypeError:
            with contextlib.suppress(Exception):
                _auto_handle = start_auto_updater(lambda res: bridge.advice_ready.emit(res))
        except Exception:
            _auto_handle = None
        if _auto_handle is not None and hasattr(_auto_handle, "stop"):
            app.aboutToQuit.connect(lambda: _auto_handle.stop())

    # GameExitMonitor auto-exit when TFT closes
    _exit_handle = None
    if start_exit_monitor is not None:
        with contextlib.suppress(Exception):
            _exit_handle = start_exit_monitor(lambda: bridge.quit_req.emit("game TFT đã tắt"))
        if _exit_handle is not None and hasattr(_exit_handle, "stop"):
            app.aboutToQuit.connect(lambda: _exit_handle.stop())

    # System tray menu (zero extra deps)
    with contextlib.suppress(Exception):
        if QSystemTrayIcon.isSystemTrayAvailable():
            tray = QSystemTrayIcon(app)
            tray.setIcon(app.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon))
            tray.setToolTip("TFT VN AI Coach v1.6.5 (Chỉ đọc màn hình) — F6 Ẩn/Hiện · F5 Kéo · Shift+F5 Tắt")
            menu = QMenu()
            a1 = QAction("Làm mới ngay (F9)", menu); a1.triggered.connect(_trigger_refresh); menu.addAction(a1)
            a2 = QAction("Hỏi LLM cục bộ (F8)", menu); a2.triggered.connect(_trigger_llm); menu.addAction(a2)
            a3 = QAction("Ẩn / Hiện toàn bộ (F6)", menu); a3.triggered.connect(bridge.toggle_hide.emit); menu.addAction(a3)
            a4 = QAction("Mở khóa kéo / Xuyên chuột (F5)", menu); a4.triggered.connect(bridge.toggle_click.emit); menu.addAction(a4)
            menu.addSeparator()
            a5 = QAction("Tắt Coach (Shift+F5)", menu); a5.triggered.connect(lambda: bridge.quit_req.emit("khay hệ thống")); menu.addAction(a5)
            tray.setContextMenu(menu)
            tray.show()
            _tray_refs.append(tray)
            app._vn_tray = tray
            app._vn_tray_menu = menu
            app.aboutToQuit.connect(tray.hide)

    win.render_current()
    win.apply_click_state()
    sys.exit(app.exec())
