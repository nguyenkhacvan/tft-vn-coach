"""Pure-Python view models, Set 19 data tables, and layout persistence for the
TFT VN AI Coach v1.6 3-layer interactive overlay.

Reference provenance (recorded for SESSION_REPORT):
- Set 19 SHOP_ODDS, BAG_SIZES, BASE_COMPONENTS, LEVELING_CURVES, augment tier
  colors: `reference-repos/Glmstar746383_BrickComp/src/data/tftStatic.ts` &
  `src/components/AugmentOverlayApp.tsx`.
- 4x7 staggered Hex Board + carry-side mirror flip (`col = 6 - col`):
  `reference-repos/trungdq99_tft-coach/public/js/hexBoard.js`.
- Independent layout persistence (pos/size/opacity/scale 0.7-1.6, combat dim,
  single change pulse): `reference-repos/Remus3_Amberstone`.
- 6 colored HUD badges with `?` when unread + item queue:
  `reference-repos/Ejgood21_smart-tft-companion`.
- Colored econ directive box + BUY/HOLD/SKIP rationale:
  `reference-repos-cu/HamieXD_tft-ai-coach`.
- Stale dashed gray tag & single-drawer pill discipline:
  `reference-repos-cu/Vankata03_tft-assistant`.
- Contested pool tracking by copies remaining:
  `reference-repos/akkaz_tft-companion`.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from typing import Any

from .vision import DEFAULT_REGIONS_1920x1080
from .item_bench import BASE_CRAFT_COMPONENTS_EN

# Calibrated 28-hex (4 rows x 7 cols) 3D perspective arena grid on real
# standalone VN TFT client 1920x1080 (`live_02_164111_s3_5.png` glowing hexes).
# Each row (H1 frontline .. H4 backline): (cy, rx, ry, x_col0_center, pitch_x).
DEFAULT_ARENA_HEX_ROWS_1920x1080: tuple[tuple[float, float, float, float, float], ...] = (
    (450.5, 55.5, 40.5, 561.8, 114.8),  # H1 (Row 0, frontline)
    (516.0, 57.8, 41.8, 606.2, 119.2),  # H2 (Row 1)
    (589.5, 59.8, 44.5, 533.8, 123.2),  # H3 (Row 2)
    (672.5, 62.2, 48.0, 581.8, 127.6),  # H4 (Row 3, backline)
)

# --- Set 19 Shop Odds & Bag Sizes (BrickComp/src/data/tftStatic.ts:247-265) ---
SHOP_ODDS_BY_LEVEL: dict[int, tuple[int, int, int, int, int]] = {
    1: (100, 0, 0, 0, 0),
    2: (100, 0, 0, 0, 0),
    3: (75, 25, 0, 0, 0),
    4: (55, 30, 15, 0, 0),
    5: (45, 33, 20, 2, 0),
    6: (30, 40, 25, 5, 0),
    7: (16, 30, 43, 10, 1),
    8: (15, 20, 32, 30, 3),
    9: (10, 17, 25, 33, 15),
    10: (5, 10, 20, 40, 25),
}

BAG_SIZES: dict[int, dict[str, Any]] = {
    1: {"cost": 1, "copies": 30, "unique_units": 15, "total_pool": 450, "color": "#94a3b8"},
    2: {"cost": 2, "copies": 25, "unique_units": 18, "total_pool": 450, "color": "#22c55e"},
    3: {"cost": 3, "copies": 18, "unique_units": 16, "total_pool": 288, "color": "#3b82f6"},
    4: {"cost": 4, "copies": 10, "unique_units": 22, "total_pool": 220, "color": "#a855f7"},
    5: {"cost": 5, "copies": 9, "unique_units": 23, "total_pool": 207, "color": "#f59e0b"},
}

COST_COLORS: dict[int, str] = {
    1: "#94a3b8",
    2: "#22c55e",
    3: "#3b82f6",
    4: "#a855f7",
    5: "#f59e0b",
}

# Augment tier badge palette (BrickComp AugmentOverlayApp.tsx:5-11 & hexlens)
TIER_PALETTE: dict[str, dict[str, str]] = {
    "S": {"bg": "#f59e0b", "fg": "#0b0e14", "border": "#fbbf24"},
    "A": {"bg": "#10b981", "fg": "#0b0e14", "border": "#34d399"},
    "B": {"bg": "#3b82f6", "fg": "#ffffff", "border": "#60a5fa"},
    "C": {"bg": "#64748b", "fg": "#ffffff", "border": "#94a3b8"},
    "D": {"bg": "#475569", "fg": "#e2e8f0", "border": "#64748b"},
}

# Shop tag badge palette (Spec Layer 1: LÕI green, THUỘC BÀI gold, GIỮ MÁU? orange, BỎ gray)
SHOP_TAG_PALETTE: dict[str, dict[str, str]] = {
    "LÕI": {"bg": "#065f46", "fg": "#ecfdf5", "border": "#10b981", "glow": "#34d399"},
    "THUỘC BÀI": {"bg": "#78350f", "fg": "#fef3c7", "border": "#f59e0b", "glow": "#fbbf24"},
    "GIỮ MÁU?": {"bg": "#7c2d12", "fg": "#ffedd5", "border": "#f97316", "glow": "#fb923c"},
    "BỎ": {"bg": "#1e293b", "fg": "#94a3b8", "border": "#475569", "glow": "#475569"},
    "STALE": {"bg": "#1e293b", "fg": "#94a3b8", "border": "#64748b", "glow": "#64748b"},
}

# 8 base components (BrickComp tftStatic.ts:9-18)
BASE_COMPONENTS: list[dict[str, str]] = [
    {"en": "B.F. Sword", "vi": "Kiếm BF", "short": "Kiếm", "color": "#e07a5f"},
    {"en": "Recurve Bow", "vi": "Cung Gỗ", "short": "Cung", "color": "#f2cc8f"},
    {"en": "Needlessly Large Rod", "vi": "Gậy Quá Khổ", "short": "Gậy", "color": "#9b72cf"},
    {"en": "Tear of the Goddess", "vi": "Nước Mắt", "short": "N.Mắt", "color": "#4ea8de"},
    {"en": "Chain Vest", "vi": "Giáp Lưới", "short": "Giáp", "color": "#94a3b8"},
    {"en": "Negatron Cloak", "vi": "Áo Choàng Bạc", "short": "Choàng", "color": "#64dfdf"},
    {"en": "Giant's Belt", "vi": "Đai Khổng Lồ", "short": "Đai", "color": "#ef476f"},
    {"en": "Sparring Gloves", "vi": "Găng Đấu Tập", "short": "Găng", "color": "#f59e0b"},
]

LEVELING_CURVES_VI: list[dict[str, Any]] = [
    {
        "name": "Fast 8 (Chủ lực 4 vàng)",
        "steps": [
            ("2-1", "Cấp 4", "Lên cấp giữ chuỗi/máu"),
            ("2-5", "Cấp 5", "Giữ chuỗi, ôm cặp 2★"),
            ("3-2", "Cấp 6", "Ổn định dàn chắn, giữ 30–50v"),
            ("4-1/4-2", "Cấp 8", "Roll xuống 10–20v tìm carry 4v"),
            ("5-2+", "Cấp 9", "Kẹp tướng 5v hoàn thiện bài"),
        ],
    },
    {
        "name": "Slow Roll 6 (Chủ lực 2 vàng 3★)",
        "steps": [
            ("2-1", "Cấp 4", "Đánh chuỗi hoặc tích 50v"),
            ("3-2", "Cấp 6", "Ổn định khung, giữ 50v"),
            ("3-5→4-5", "Cấp 6", "Roll tiền dư trên 50v tìm 3★"),
            ("5-1", "Cấp 8", "Đẩy cấp kẹp mốc tộc/hệ"),
        ],
    },
    {
        "name": "Slow Roll 7 (Chủ lực 3 vàng 3★)",
        "steps": [
            ("3-2", "Cấp 6", "Dùng tướng cầm đồ giữ máu"),
            ("4-1", "Cấp 7", "Giữ 50v+, slow roll tìm carry 3v 3★"),
            ("5-1", "Cấp 8", "Đẩy cấp sau khi có 3★"),
        ],
    },
]

# Stale threshold (seconds): Layer 1 turns tags into dashed gray when snapshot is older.
STALE_DATA_SECONDS = 18.0


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


@dataclass
class OverlayLayoutConfig:
    """Persisted Layer 2/3 overlay layout (Amberstone + BrickComp pattern).

    Note on opacity: applied ONLY to panel background `rgba(...)`, NEVER via
    low `setWindowOpacity`, so text stays crisp at every opacity setting.
    """

    x: int = 16
    y: int = 68
    width: int = 446
    height: int = 385
    opacity: float = 0.92
    scale: float = 1.0
    collapsed: bool = False
    active_tab: str = "compact"  # compact | board | items | odds | augments | scout | log
    show_layer1: bool = True
    show_arena_hex: bool = True
    show_item_bench_badges: bool = True
    combat_dim: bool = True
    mirror_board: bool = False

    def sanitized(self, screen_w: int = 1920, screen_h: int = 1080) -> "OverlayLayoutConfig":
        w = int(_clamp(self.width, 320, 760))
        h = int(_clamp(self.height, 140, 820))
        x = int(_clamp(self.x, 0, max(0, screen_w - min(w, 260))))
        y = int(_clamp(self.y, 0, max(0, screen_h - 60)))
        op = round(_clamp(float(self.opacity), 0.45, 1.0), 2)
        sc = round(_clamp(float(self.scale), 0.70, 1.60), 2)
        tab = self.active_tab if self.active_tab in (
            "compact", "board", "items", "odds", "augments", "scout", "log"
        ) else "compact"
        return OverlayLayoutConfig(
            x=x,
            y=y,
            width=w,
            height=h,
            opacity=op,
            scale=sc,
            collapsed=bool(self.collapsed),
            active_tab=tab,
            show_layer1=bool(self.show_layer1),
            show_arena_hex=bool(self.show_arena_hex),
            show_item_bench_badges=bool(self.show_item_bench_badges),
            combat_dim=bool(self.combat_dim),
            mirror_board=bool(self.mirror_board),
        )


def load_layout_config(path: str) -> OverlayLayoutConfig:
    """Load `overlay_layout.json` safely; returns clean defaults on missing/bad JSON."""
    if not path or not os.path.exists(path):
        return OverlayLayoutConfig()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            return OverlayLayoutConfig()
        valid = {k: v for k, v in raw.items() if k in OverlayLayoutConfig.__dataclass_fields__}
        return OverlayLayoutConfig(**valid).sanitized()
    except Exception:
        return OverlayLayoutConfig()


def save_layout_config(path: str, cfg: OverlayLayoutConfig) -> bool:
    """Atomically save `overlay_layout.json` (UTF-8 without BOM)."""
    if not path:
        return False
    clean = cfg.sanitized()
    try:
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = f"{path}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(asdict(clean), fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def shop_card_rect(slot_idx: int, regions: dict[str, list[int]] | None = None) -> tuple[int, int, int, int]:
    """Return `(x, y, w, h)` covering the full shop card (art + name bar) for slot `0..4`."""
    reg = regions or DEFAULT_REGIONS_1920x1080
    art = reg.get(f"shop_art_{slot_idx + 1}") or DEFAULT_REGIONS_1920x1080[f"shop_art_{slot_idx + 1}"]
    name = reg.get(f"shop_{slot_idx + 1}") or DEFAULT_REGIONS_1920x1080[f"shop_{slot_idx + 1}"]
    x0 = min(int(art[0]), int(name[0]))
    y0 = int(art[1])
    x1 = max(int(art[0]) + int(art[2]), int(name[0]) + int(name[2]))
    y1 = int(name[1]) + int(name[3])
    return (x0, y0, max(160, x1 - x0), max(120, y1 - y0))


def augment_card_anchor(slot_idx: int, regions: dict[str, list[int]] | None = None) -> tuple[int, int, int, int]:
    """Return `(x, y, w, h)` for the anchored augment tier banner directly ABOVE
    card `0..2` (`y=218, h=44`, calibrated on real 1920x1080 TFT VN frames so it
    clears the 'Chọn Một' header above AND the 3D speaker crest below)."""
    reg = regions or DEFAULT_REGIONS_1920x1080
    box = reg.get(f"augment_{slot_idx + 1}") or DEFAULT_REGIONS_1920x1080[f"augment_{slot_idx + 1}"]
    cx = int(box[0]) + int(box[2]) // 2
    w = 310
    return (max(20, cx - w // 2), 218, w, 44)


def augment_card_frame(slot_idx: int, regions: dict[str, list[int]] | None = None) -> tuple[int, int, int, int]:
    """Return `(x, y, w, h)` framing the outer border of augment card `0..2`
    for glowing highlight on `★ LLM CHỌN` or `★ HỢP BÀI`."""
    reg = regions or DEFAULT_REGIONS_1920x1080
    box = reg.get(f"augment_{slot_idx + 1}") or DEFAULT_REGIONS_1920x1080[f"augment_{slot_idx + 1}"]
    cx = int(box[0]) + int(box[2]) // 2
    w = 316
    return (max(16, cx - w // 2), 268, w, 536)


def load_arena_hex_rows(regions: dict[str, Any] | None = None) -> list[tuple[float, float, float, float, float]]:
    """Return the 4 perspective hex-row definitions (H1..H4), allowing optional
    calibration overrides via `regions["arena_hex_rows"]` in `config_regions.json`."""
    rows = list(DEFAULT_ARENA_HEX_ROWS_1920x1080)
    if isinstance(regions, dict):
        override = regions.get("arena_hex_rows")
        if isinstance(override, list) and len(override) == 4:
            parsed: list[tuple[float, float, float, float, float]] = []
            for r in override:
                if isinstance(r, (list, tuple)) and len(r) >= 5:
                    parsed.append((float(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4])))
            if len(parsed) == 4:
                return parsed
    return rows


def arena_hex_geometry(
    row: int,
    col: int,
    regions: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Project logical `(row 0..3, col 0..6)` onto real 1920x1080 arena pixels."""
    r = max(0, min(3, int(row)))
    c = max(0, min(6, int(col)))
    cy, rx, ry, x0, dx = load_arena_hex_rows(regions)[r]
    cx = x0 + c * dx
    # Pointy-top hex polygon (matching real TFT VN arena hex orientation)
    pts = [
        (int(round(cx)), int(round(cy - ry))),
        (int(round(cx + rx)), int(round(cy - ry * 0.48))),
        (int(round(cx + rx)), int(round(cy + ry * 0.48))),
        (int(round(cx)), int(round(cy + ry))),
        (int(round(cx - rx)), int(round(cy + ry * 0.48))),
        (int(round(cx - rx)), int(round(cy - ry * 0.48))),
    ]
    pill_w, pill_h = 96, 22
    pill_rect = (int(round(cx - pill_w / 2)), int(round(cy + ry * 0.12)), pill_w, pill_h)
    return {
        "row": r,
        "col": c,
        "cx": round(cx, 1),
        "cy": round(cy, 1),
        "rx": round(rx, 1),
        "ry": round(ry, 1),
        "points": pts,
        "pill_rect": pill_rect,
    }


def is_carousel_stage(stage: str | None) -> bool:
    """True on Carousel rounds (`2-4`, `3-4`, `4-4`, `5-4`, `6-4`, `7-4`)."""
    s = str(stage or "").strip()
    parts = s.split("-")
    if len(parts) != 2:
        return False
    try:
        st, rd = int(parts[0]), int(parts[1])
        return st >= 2 and rd == 4
    except ValueError:
        return False


def summarize_bench_items(
    bench_items: list[dict[str, Any]] | None,
    manual_components: list[str] | None = None,
) -> dict[str, Any]:
    """Separate auto-detected item-bench slots into craftable base components,
    completed/emblem items, consumables, and unreadable `?` slots, then merge
    with any manual override components."""
    detected_components: list[dict[str, Any]] = []
    detected_completed: list[dict[str, Any]] = []
    detected_emblems: list[dict[str, Any]] = []
    detected_consumables: list[dict[str, Any]] = []
    unknown_slots: list[dict[str, Any]] = []

    for it in (bench_items or []):
        if not isinstance(it, dict):
            continue
        st = str(it.get("status") or "")
        if st == "empty":
            continue
        if st == "unknown":
            unknown_slots.append(it)
            continue
        kind = str(it.get("kind") or "")
        en = str(it.get("name_en") or "")
        if kind == "component" and en in BASE_CRAFT_COMPONENTS_EN:
            detected_components.append(it)
        elif kind == "emblem":
            detected_emblems.append(it)
        elif kind == "consumable":
            detected_consumables.append(it)
        elif kind in ("completed", "radiant", "component"):
            detected_completed.append(it)

    manual_clean = [c for c in (manual_components or []) if isinstance(c, str) and c]
    effective_en = [str(it["name_en"]) for it in detected_components] + manual_clean
    return {
        "detected_components": detected_components,
        "detected_completed": detected_completed,
        "detected_emblems": detected_emblems,
        "detected_consumables": detected_consumables,
        "unknown_slots": unknown_slots,
        "manual_components": manual_clean,
        "effective_components_en": effective_en,
        "auto_count": len(detected_components) + len(detected_completed) + len(detected_emblems),
    }


def build_item_bench_badges(
    bench_items: list[dict[str, Any]] | None,
    item_queue: dict[str, Any] | None,
    *,
    comp: Any | None = None,
    store: Any | None = None,
    stale: bool = False,
) -> list[dict[str, Any]]:
    """Build Layer 1 anchored badges right beside the real VN left item bench.

    - Highlights the 2 component slots that immediately craft the #1 BiS item
      (`★ GHÉP TRƯỚC`) with a glowing gold border around those 38x38 slots.
    - Highlights a detected completed BiS item (`GẮN <Carry>`) or comp Emblem (`★ ẤN BÀI`).
    - Marks unreadable non-empty slots honestly with a dashed `?` tag.
    """
    if not bench_items:
        return []
    badges: list[dict[str, Any]] = []
    iq = item_queue or {}
    craftable = list(iq.get("craftable") or [])
    comp_traits: set[str] = set()
    if comp is not None:
        comp_traits.update(str(t) for t in (getattr(comp, "core_traits", None) or []) if t)
        if store is not None and hasattr(store, "comp_trait_counts"):
            comp_traits.update(str(t) for t in store.comp_trait_counts(comp).keys() if t)
        comp_traits.update(str(t) for t in (getattr(comp, "traits", None) or []) if t)
    carry_list = list(getattr(comp, "carry_units", None) or []) if comp is not None else []
    carry_items = dict(getattr(comp, "carry_items", None) or {}) if comp is not None else {}

    # 1. Determine up to 2 component slots used by the #1 craftable BiS item
    hot_slots: dict[int, tuple[str, str]] = {}
    if craftable and not stale:
        top_craft = craftable[0]
        item_en = str(top_craft.get("item_en") or "")
        target_u = str(top_craft.get("unit") or "Carry")
        recipe = list(store.item_en_to_recipe.get(item_en, [])) if (store is not None and hasattr(store, "item_en_to_recipe")) else []
        used_idx: set[int] = set()
        for need_en in recipe[:2]:
            need_k = store.canonical_item_name(need_en) if (store is not None and hasattr(store, "canonical_item_name")) else need_en.lower()
            for it in bench_items:
                sl = int(it.get("slot", -1))
                if sl < 0 or sl in used_idx or it.get("status") != "matched" or it.get("kind") != "component":
                    continue
                cur_k = store.canonical_item_name(str(it.get("name_en") or "")) if (store is not None and hasattr(store, "canonical_item_name")) else str(it.get("name_en") or "").lower()
                if cur_k == need_k:
                    used_idx.add(sl)
                    hot_slots[sl] = ("GHÉP TRƯỚC", f"→ {target_u}")
                    break

    # 2. Emit badges for hot craft slots, matching completed/emblem items, and unknown `?` slots
    for it in bench_items:
        if not isinstance(it, dict):
            continue
        box = it.get("box")
        if not isinstance(box, (list, tuple)) or len(box) < 4:
            continue
        x0, y0, x1, y1 = int(box[0]), int(box[1]), int(box[2]), int(box[3])
        sl = int(it.get("slot", 0))
        st = str(it.get("status") or "")
        slot_rect = (x0, y0, max(20, x1 - x0), max(20, y1 - y0))

        if st == "unknown":
            badges.append({
                "slot": sl,
                "kind": "unknown",
                "tag": "?",
                "sub": "",
                "highlight": False,
                "stale": True,
                "slot_rect": slot_rect,
                "badge_rect": (x1 + 4, y0 + 8, 24, 22),
                "palette": {"bg": "#1e293b", "fg": "#fde68a", "border": "#94a3b8", "glow": "#94a3b8"},
            })
            continue

        if st != "matched":
            continue

        if sl in hot_slots:
            tag_t, sub_t = hot_slots[sl]
            pal = SHOP_TAG_PALETTE["STALE"] if stale else {"bg": "#78350f", "fg": "#fef3c7", "border": "#fbbf24", "glow": "#ffd166"}
            badges.append({
                "slot": sl,
                "kind": "craft_hot",
                "tag": "CŨ" if stale else tag_t,
                "sub": "" if stale else sub_t,
                "highlight": not stale,
                "stale": stale,
                "slot_rect": slot_rect,
                "badge_rect": (x1 + 4, y0 + 7, 114, 24),
                "palette": pal,
            })
            continue

        kind = str(it.get("kind") or "")
        en = str(it.get("name_en") or "")
        if kind == "emblem" and not stale:
            # Highlight emblems that match an active/comp trait
            en_low = en.lower().replace(" emblem", "").strip()
            if any(en_low and (en_low in t.lower() or t.lower() in en_low) for t in comp_traits):
                badges.append({
                    "slot": sl,
                    "kind": "emblem_hot",
                    "tag": "★ ẤN BÀI",
                    "sub": "",
                    "highlight": True,
                    "stale": False,
                    "slot_rect": slot_rect,
                    "badge_rect": (x1 + 4, y0 + 7, 74, 24),
                    "palette": {"bg": "#065f46", "fg": "#ecfdf5", "border": "#10b981", "glow": "#34d399"},
                })
        elif kind in ("completed", "radiant") and not stale and carry_list:
            # Highlight completed item if it is BiS on one of the pinned comp's carries
            en_k = store.canonical_item_name(en) if (store is not None and hasattr(store, "canonical_item_name")) else en.lower()
            for u in carry_list[:2]:
                u_bis = carry_items.get(u) or (store.unit_bis_items.get(u, []) if (store is not None and hasattr(store, "unit_bis_items")) else [])
                if any(
                    (store.canonical_item_name(b) if (store is not None and hasattr(store, "canonical_item_name")) else str(b).lower()) == en_k
                    for b in u_bis[:4]
                ):
                    badges.append({
                        "slot": sl,
                        "kind": "equip_hot",
                        "tag": f"GẮN {u[:6]}",
                        "sub": "",
                        "highlight": True,
                        "stale": False,
                        "slot_rect": slot_rect,
                        "badge_rect": (x1 + 4, y0 + 7, 86, 24),
                        "palette": {"bg": "#083344", "fg": "#cffafe", "border": "#22d3ee", "glow": "#38bdf8"},
                    })
                    break
    return badges


def build_arena_hex_overlays(
    comp: Any | None,
    store: Any | None,
    *,
    stage: str | None = None,
    mode: str = "",
    in_combat: bool = False,
    mirror: bool = False,
    stale: bool = False,
    regions: dict[str, Any] | None = None,
    max_targets: int = 9,
    show_full_grid: bool = True,
) -> list[dict[str, Any]]:
    """Build click-through FULL 28-hex (4x7) arena positioning overlays for
    planning phase.

    - Covers the ENTIRE 28-hex player board (`H1-C1`..`H4-C7`) with subtle hollow
      hex outlines (`kind="grid"`) when `show_full_grid=True` so the player sees
      the full board grid at a glance without occluding 3D models.
    - Highlights ALL comp units (up to `max_targets`, default 9) on their exact
      MetaTFT `comp_details` positions (with mirror support):
        * Carry (`kind="carry"`): glowing emerald border + `★<Name>`
        * Frontline (`kind="front"`): amber-gold border + `ĐẶT <Name>`
        * Flex/Backline (`kind="flex"`): sky-blue border + `<Name>`
    - Auto-hidden cleanly during combat (`in_combat=True`), Augment Pick,
      Carousel (`X-4`), or stale data.
    """
    if (
        comp is None
        or in_combat
        or stale
        or mode == "augment_pick"
        or is_carousel_stage(stage)
    ):
        return []

    cells = build_hex_board_cells(comp, store, mirror=mirror)
    if not cells:
        return []

    # Order priority units first so up to `max_targets` (all 7-9 comp units) are shown
    carries = [c for c in cells if c.get("is_carry")]
    fronts = [c for c in cells if c.get("is_front") and not c.get("is_carry")]
    others = [c for c in cells if not c.get("is_carry") and not c.get("is_front")]
    selected = (carries + fronts + others)[:max_targets]
    unit_by_rc = {(int(u["row"]), int(u["col"])): u for u in selected}

    overlays: list[dict[str, Any]] = []
    # 1. Base subtle 28-hex grid covering empty board cells (full 4x7 map coverage!)
    if show_full_grid:
        grid_pal = {"border": "#0ea5e9", "glow": "#0369a1", "pill_bg": "#0b0f19", "pill_fg": "#94a3b8"}
        for r in range(4):
            for c in range(7):
                if (r, c) in unit_by_rc:
                    continue
                geom = arena_hex_geometry(r, c, regions=regions)
                overlays.append({
                    "kind": "grid",
                    "name": "",
                    "label": "",
                    "role": "empty",
                    "coord": f"H{r + 1}-C{c + 1}",
                    "is_carry": False,
                    "row": geom["row"],
                    "col": geom["col"],
                    "cx": geom["cx"],
                    "cy": geom["cy"],
                    "points": geom["points"],
                    "pill_rect": None,
                    "palette": grid_pal,
                })

    # 2. Target champion hexes drawn on top (all comp units across H1..H4!)
    for u in selected:
        geom = arena_hex_geometry(int(u["row"]), int(u["col"]), regions=regions)
        is_c = bool(u.get("is_carry"))
        is_f = bool(u.get("is_front"))
        if is_c:
            kind = "carry"
            pal = {"border": "#34d399", "glow": "#7cfc9b", "pill_bg": "#064e3b", "pill_fg": "#ecfdf5"}
            prefix = "★"
        elif is_f:
            kind = "front"
            pal = {"border": "#fbbf24", "glow": "#ffd166", "pill_bg": "#451a03", "pill_fg": "#fef3c7"}
            prefix = "ĐẶT "
        else:
            kind = "flex"
            pal = {"border": "#38bdf8", "glow": "#7dd3fc", "pill_bg": "#0c2d48", "pill_fg": "#e0f2fe"}
            prefix = ""
        short_n = str(u.get("name") or "")[:9]
        overlays.append({
            "kind": kind,
            "name": str(u.get("name") or ""),
            "label": f"{prefix}{short_n}",
            "role": str(u.get("role") or ""),
            "coord": str(u.get("coord") or ""),
            "is_carry": is_c,
            "row": geom["row"],
            "col": geom["col"],
            "cx": geom["cx"],
            "cy": geom["cy"],
            "points": geom["points"],
            "pill_rect": geom["pill_rect"],
            "palette": pal,
        })
    return overlays


def comp_tier_letter(avg_place: float | None) -> str:
    """Map MetaTFT Avg Placement to clean S/A/B/C/D comp tier letter."""
    if not isinstance(avg_place, (int, float)):
        return "?"
    if avg_place <= 4.30:
        return "S"
    if avg_place <= 4.55:
        return "A"
    if avg_place <= 4.80:
        return "B"
    if avg_place <= 5.05:
        return "C"
    return "D"


def compute_pool_info(
    cost: int | None,
    level: int | None,
    copies_taken: int = 0,
) -> dict[str, Any]:
    """Compute exact remaining pool copies and per-slot shop roll % at `level`."""
    c = int(cost) if isinstance(cost, int) and 1 <= cost <= 5 else 0
    lv = int(level) if isinstance(level, int) and 1 <= level <= 10 else 0
    if c == 0:
        return {"bag_max": None, "remaining": None, "odds_pct": None, "color": "#94a3b8"}
    bag = BAG_SIZES[c]
    taken = max(0, int(copies_taken))
    rem = max(0, int(bag["copies"]) - taken)
    odds = SHOP_ODDS_BY_LEVEL[lv][c - 1] if lv in SHOP_ODDS_BY_LEVEL else None
    return {
        "bag_max": int(bag["copies"]),
        "remaining": rem,
        "odds_pct": odds,
        "color": bag["color"],
    }


def next_interest_milestone(gold: int | None) -> str:
    """Human-readable next interest bracket (e.g. '40v (+4)' or '50v MAX')."""
    if not isinstance(gold, int) or isinstance(gold, bool) or gold < 0:
        return "?"
    if gold >= 50:
        return "50v (+5)"
    nxt = ((gold // 10) + 1) * 10
    need = nxt - gold
    return f"{nxt}v (-{need})"


def build_econ_directive(advice: dict[str, Any]) -> dict[str, Any]:
    """Build the SINGLE highlighted econ directive box (Layer 2, 1-glance <= 1.5s).

    Enforces Amberstone/HamieXD single-callout discipline: exactly ONE accent
    banner at a time (Emergency HP <= 35 > Pivot warning > Level/Roll > Buy/Save).
    """
    mode = str(advice.get("mode") or "")
    stage = str(advice.get("stage") or "?")
    gold = advice.get("gold")
    hp = advice.get("hp")
    level = advice.get("level")
    gold_known = bool(advice.get("gold_known", isinstance(gold, int)))
    econ_call = str(advice.get("econ_call") or "GIỮ VÀNG")
    econ_reason = str(advice.get("econ_reason") or "").strip()
    pivots = [str(w) for w in (advice.get("pivot_warnings") or []) if w]
    panic = bool(advice.get("hp_panic")) or (isinstance(hp, int) and hp <= 35)

    if mode == "augment_pick":
        augs = advice.get("augments") or []
        llm_pick = advice.get("llm_pick")
        llm_reason = str(advice.get("llm_reason") or "").strip()
        llm_ms = advice.get("llm_ms")
        if isinstance(llm_pick, int) and not isinstance(llm_pick, bool) and 1 <= llm_pick <= len(augs):
            pa = augs[llm_pick - 1]
            p_name = pa.get("name_vi") or pa.get("name_en") or "?"
            ms_txt = f" ({float(llm_ms) / 1000.0:.1f}s)" if isinstance(llm_ms, (int, float)) and llm_ms > 0 else ""
            return {
                "kind": "augment_llm",
                "title": f"★ LLM CHỌN Ô {llm_pick}: {p_name}",
                "reason": (f"{llm_reason}{ms_txt}" if llm_reason else f"Đã phân tích bằng Qwen3 cục bộ{ms_txt}"),
                "accent": "#22d3ee",
                "bg": "#083344",
            }
        matches = advice.get("augment_matches") or {}
        tiers = advice.get("augment_slot_tiers") or {}
        if matches:
            slots_str = ", ".join(f"ô {k}" for k in sorted(int(x) for x in matches.keys()))
            return {
                "kind": "augment",
                "title": f"CHỌN LÕI HỢP BÀI: {slots_str}",
                "reason": "Khớp đội hình đang ghim · Bấm F8 hỏi LLM phân tích sâu",
                "accent": "#10b981",
                "bg": "#052e16",
            }
        if tiers:
            order = {"S": 0, "A": 1, "B": 2, "C": 3, "D": 4}
            ranked = sorted(
                ((int(k), v) for k, v in tiers.items() if isinstance(v, dict) and v.get("tier")),
                key=lambda kv: (order.get(str(kv[1]["tier"]), 9), kv[0]),
            )
            if ranked:
                best_k, best_v = ranked[0]
                return {
                    "kind": "augment",
                    "title": f"CHỌN LÕI {stage}: MetaTFT cao nhất ô {best_k} [{best_v['tier']}]",
                    "reason": "Nguồn MetaTFT augments_tiers · Bấm F8 hỏi LLM theo bài hiện tại",
                    "accent": "#f59e0b",
                    "bg": "#451a03",
                }
        return {
            "kind": "augment",
            "title": f"CHỌN LÕI {stage} — Bấm F8 hỏi LLM",
            "reason": "Chưa có dữ liệu tier/hợp bài khớp rõ ràng — không đoán mù",
            "accent": "#38bdf8",
            "bg": "#0c2d48",
        }

    if mode == "hybrid_llm":
        plan = advice.get("plan") or {}
        act = str(plan.get("action") or "save").upper()
        buys = [str(x) for x in (plan.get("buy") or []) if x]
        sells = [str(x) for x in (plan.get("sell") or []) if x]
        act_vi = {"SAVE": "GIỮ VÀNG", "LEVEL": "LÊN CẤP", "ROLL": "ROLL"}.get(act, act)
        parts_t = []
        if buys:
            parts_t.append("MUA: " + ", ".join(buys))
        parts_t.append(act_vi)
        parts_r = []
        if sells:
            parts_r.append("Bán: " + ", ".join(sells))
        if plan.get("carry"):
            parts_r.append(f"Carry: {plan['carry']}")
        if plan.get("front"):
            parts_r.append("Tuyến đầu: " + ", ".join(plan["front"][:3]))
        llm_ms = advice.get("llm_ms")
        ms_txt = f" · LLM {float(llm_ms) / 1000.0:.1f}s" if isinstance(llm_ms, (int, float)) and llm_ms > 0 else ""
        return {
            "kind": "llm_round",
            "title": "✨ LLM: " + " · ".join(parts_t),
            "reason": (" · ".join(parts_r) if parts_r else "Đề xuất từ Qwen3 cục bộ đã qua validator") + ms_txt,
            "accent": "#a855f7",
            "bg": "#2e1065",
        }

    # Priority 1: Emergency low HP
    if panic:
        g_txt = f"{gold}v" if gold_known and isinstance(gold, int) else "?v"
        return {
            "kind": "panic",
            "title": f"KHẨN CẤP {hp} MÁU — ROLL ỔN ĐỊNH BÀN NGAY",
            "reason": f"Vòng {stage} · {g_txt} · Ưu tiên nâng 2★ dàn chắn/carry để không out top",
            "accent": "#ef4444",
            "bg": "#450a0a",
        }

    # Priority 2: Hard-evidence pivot warning (only ONE top warning!)
    hard_pivots = [w for w in pivots if w.startswith("CẢNH BÁO PIVOT")]
    if hard_pivots:
        return {
            "kind": "pivot",
            "title": "CẢNH BÁO XOAY BÀI (PIVOT)",
            "reason": hard_pivots[0].replace("CẢNH BÁO PIVOT:", "").strip(),
            "accent": "#f97316",
            "bg": "#431407",
        }

    # Priority 3: Buy / Level / Roll / Save action with numeric reasoning
    tags = advice.get("shop_tags") or []
    buy_slots = [
        int(t["slot"])
        for t in tags
        if isinstance(t, dict)
        and isinstance(t.get("slot"), int)
        and 1 <= int(t["slot"]) <= 5
        and t.get("tag") in ("LÕI", "THUỘC BÀI")
        and t.get("affordable", True)
    ]
    unaffordable_targets = [
        t
        for t in tags
        if isinstance(t, dict)
        and isinstance(t.get("slot"), int)
        and 1 <= int(t["slot"]) <= 5
        and t.get("tag") in ("LÕI", "THUỘC BÀI")
        and not t.get("affordable", True)
    ]
    buy_prefix = f"BẮT Ô {', '.join(str(x) for x in buy_slots)} · " if (buy_slots and gold_known) else ""
    gold_unk = " (? vàng — kiểm tra đủ tiền)" if not gold_known else ""

    if econ_call == "LÊN CẤP":
        lv_next = (level + 1) if isinstance(level, int) else "?"
        return {
            "kind": "level",
            "title": f"{buy_prefix}LÊN CẤP {lv_next}{gold_unk}",
            "reason": econ_reason or f"Vòng {stage} mốc lên cấp chuẩn",
            "accent": "#38bdf8",
            "bg": "#082f49",
        }
    if econ_call == "ROLL":
        return {
            "kind": "roll",
            "title": f"{buy_prefix}ROLL TÌM KHUNG{gold_unk}",
            "reason": econ_reason or f"Vòng {stage} roll ổn định đội hình",
            "accent": "#f59e0b",
            "bg": "#451a03",
        }
    if buy_slots and gold_known:
        return {
            "kind": "buy",
            "title": f"BẮT Ô {', '.join(str(x) for x in buy_slots)} · {econ_call}",
            "reason": econ_reason or f"Tướng đúng khung đội hình · giữ lợi tức {next_interest_milestone(gold)}",
            "accent": "#10b981",
            "bg": "#052e16",
        }
    if unaffordable_targets and gold_known:
        short_desc = ", ".join(
            f"Ô {int(t['slot'])} {t.get('name') or '?'}"
            + (f" {t['note']}" if str(t.get("note") or "").startswith("(") else (f" ({t['note']})" if t.get("note") else ""))
            for t in unaffordable_targets[:2]
        )
        return {
            "kind": "short_gold",
            "title": f"CÓ BÀI THIẾU VÀNG: {short_desc}",
            "reason": "Cân nhắc bán tướng ghế thừa hoặc khóa shop để giữ bài",
            "accent": "#f59e0b",
            "bg": "#451a03",
        }
    return {
        "kind": "save",
        "title": f"{econ_call}{gold_unk}",
        "reason": econ_reason or f"Shop không có bài · tích mốc {next_interest_milestone(gold)}",
        "accent": "#64748b",
        "bg": "#0f172a",
    }


def build_layer1_model(
    advice: dict[str, Any] | None,
    *,
    regions: dict[str, list[int]] | None = None,
    now_ts: float | None = None,
    last_update_ts: float | None = None,
    contested_counts: dict[str, int] | None = None,
    comp: Any | None = None,
    store: Any | None = None,
    mirror_board: bool = False,
    in_combat: bool = False,
    show_arena_hex: bool = True,
    show_item_bench_badges: bool = True,
    manual_components: list[str] | None = None,
) -> dict[str, Any]:
    """Build the pure read-only Layer 1 anchored overlay model:
    - Shop badges inside top card strip (`y=931..953`) + glowing buy borders
    - Augment tier banners above the 3 cards + winning card frame
    - Calibrated 28-hex arena target overlays (auto-hidden during combat/augment/carousel)
    - Left item-bench anchored `GHÉP TRƯỚC` / `GẮN` / `★ ẤN BÀI` / `?` badges.
    """
    now = time.time() if now_ts is None else now_ts
    stale = bool(last_update_ts is not None and (now - last_update_ts) > STALE_DATA_SECONDS)
    if not advice:
        return {
            "visible": False,
            "stale": stale,
            "mode": "idle",
            "shop_badges": [],
            "augment_badges": [],
            "arena_hexes": [],
            "item_bench_badges": [],
        }

    mode = str(advice.get("mode") or "")
    level = advice.get("level")
    contested = contested_counts or {}

    shop_badges: list[dict[str, Any]] = []
    if mode != "augment_pick":
        raw_tags = advice.get("shop_tags") or []
        by_slot1: dict[int, dict[str, Any]] = {}
        for t in raw_tags:
            if isinstance(t, dict) and isinstance(t.get("slot"), int) and 1 <= int(t["slot"]) <= 5:
                by_slot1[int(t["slot"])] = t
        for idx in range(5):
            entry = by_slot1.get(idx + 1)
            if (
                not entry
                or entry.get("empty")
                or not str(entry.get("name") or "").strip()
                or str(entry.get("tag") or "").strip() in ("", "—", "-")
            ):
                continue
            tag = str(entry.get("tag") or "BỎ")
            name = str(entry.get("name") or "")
            cost = entry.get("cost")
            affordable = bool(entry.get("affordable", True))
            in_shop_pair = bool(entry.get("in_shop_pair", False))
            note = str(entry.get("note") or "")
            card_rect = shop_card_rect(idx, regions)
            palette = SHOP_TAG_PALETTE["STALE"] if stale else SHOP_TAG_PALETTE.get(tag, SHOP_TAG_PALETTE["BỎ"])
            pool = compute_pool_info(cost, level, contested.get(name, 0))
            highlight = (not stale) and (tag in ("LÕI", "THUỘC BÀI")) and affordable
            # Zero-occlusion placement INSIDE top strip of card (y=931..953):
            # never covers shop odds, gold pill, streak, lock button, traits, or name bar!
            if tag == "BỎ" and not stale and not in_shop_pair:
                badge_rect = (card_rect[0] + card_rect[2] - 46, card_rect[1] + 4, 42, 19)
                sub_parts: list[str] = []
            else:
                badge_rect = (card_rect[0] + 4, card_rect[1] + 4, card_rect[2] - 8, 22)
                sub_parts = []
                if in_shop_pair:
                    sub_parts.append("★CẶP")
                if note:
                    sub_parts.append(note)
                if pool["remaining"] is not None:
                    c_txt = f"Bể {pool['remaining']}"
                    if contested.get(name, 0) > 0:
                        c_txt += f" (-{contested[name]})"
                    sub_parts.append(c_txt)
            shop_badges.append({
                "slot": idx,
                "name": name,
                "cost": cost,
                "tag": "CŨ" if stale else tag,
                "sub": " · ".join(sub_parts),
                "highlight": highlight,
                "compact": bool(tag == "BỎ" and not stale and not in_shop_pair),
                "stale": stale,
                "card_rect": card_rect,
                "badge_rect": badge_rect,
                "palette": palette,
                "pool": pool,
            })

    augment_badges: list[dict[str, Any]] = []
    if mode == "augment_pick":
        augs = advice.get("augments") or []
        matches = advice.get("augment_matches") or {}
        slot_tiers = advice.get("augment_slot_tiers") or {}
        llm_pick = advice.get("llm_pick")
        rar_vi_map = {"silver": "Bạc", "gold": "Vàng", "prismatic": "Kim Cương"}
        for idx, a in enumerate(augs[:3]):
            if not isinstance(a, dict) or not a.get("apiName"):
                continue
            slot_1 = idx + 1
            t_info = slot_tiers.get(slot_1) or slot_tiers.get(str(slot_1)) or {}
            tier = str(t_info.get("tier") or "").upper()
            match_reason = matches.get(slot_1) or matches.get(str(slot_1)) or ""
            is_llm_pick = bool(
                isinstance(llm_pick, int) and not isinstance(llm_pick, bool) and llm_pick == slot_1
            )
            rar = rar_vi_map.get(str(a.get("rarity") or "").strip().lower(), "")
            pal = TIER_PALETTE.get(tier, {"bg": "#334155", "fg": "#f8fafc", "border": "#64748b"})
            if is_llm_pick and not stale:
                pal = {"bg": "#06b6d4", "fg": "#042f2e", "border": "#22d3ee", "glow": "#22d3ee"}
            elif bool(match_reason) and not stale:
                pal = dict(pal, glow="#34d399")
            if stale:
                pal = SHOP_TAG_PALETTE["STALE"]
            augment_badges.append({
                "slot": idx,
                "name": str(a.get("name_vi") or a.get("name_en") or "?"),
                "tier": tier or "?",
                "rarity": rar,
                "is_match": bool(match_reason),
                "is_llm_pick": is_llm_pick,
                "highlight": (not stale) and (is_llm_pick or bool(match_reason)),
                "reason": str(match_reason),
                "stale": stale,
                "badge_rect": augment_card_anchor(idx, regions),
                "card_rect": augment_card_frame(idx, regions),
                "palette": pal,
            })

    eff_combat = bool(in_combat) or bool(advice.get("in_combat"))
    arena_hexes: list[dict[str, Any]] = []
    if show_arena_hex and comp is not None:
        arena_hexes = build_arena_hex_overlays(
            comp,
            store,
            stage=advice.get("stage"),
            mode=mode,
            in_combat=eff_combat,
            mirror=mirror_board,
            stale=stale,
            regions=regions,
        )

    item_bench_badges: list[dict[str, Any]] = []
    bench_items = advice.get("bench_items") or []
    if show_item_bench_badges and bench_items and mode != "augment_pick":
        b_sum = summarize_bench_items(bench_items, manual_components)
        iq_l1 = compute_item_queue(b_sum["effective_components_en"], comp, store)
        item_bench_badges = build_item_bench_badges(
            bench_items,
            iq_l1,
            comp=comp,
            store=store,
            stale=stale,
        )

    visible = bool(shop_badges or augment_badges or arena_hexes or item_bench_badges)
    return {
        "visible": visible,
        "stale": stale,
        "mode": mode,
        "shop_badges": shop_badges,
        "augment_badges": augment_badges,
        "arena_hexes": arena_hexes,
        "item_bench_badges": item_bench_badges,
    }


def build_hex_board_cells(
    comp: Any | None,
    store: Any | None,
    *,
    mirror: bool = False,
) -> list[dict[str, Any]]:
    """Build 4x7 staggered hex board placements (`row 0=H1 frontline .. row 3=H4 backline`).

    Uses exact MetaTFT `comp_details` cell rankings (`comp.unit_positions`, cells
    1..7 = H4 back row .. 22..28 = H1 front row) when cached, falling back cleanly
    to role-based placement (`reference-repos/trungdq99_tft-coach/public/js/hexBoard.js`):
    - Frontline units (`comp.frontline`) across H1
    - Carry units (`comp.carry_units`) in H4 backline corners (or H1 if melee carry)
    - Remaining comp units across H2/H3
    - `mirror=True` horizontally flips every unit (`col = 6 - col`).
    """
    if comp is None:
        return []
    if store is not None and hasattr(store, "enrich_comp_with_details"):
        try:
            store.enrich_comp_with_details(comp, allow_network=False)
        except Exception:
            pass
    units = list(getattr(comp, "units_en", None) or [])
    if not units:
        return []
    frontline = set(getattr(comp, "frontline", None) or [])
    unit_positions = dict(getattr(comp, "unit_positions", None) or {})
    carries = list(getattr(comp, "carry_units", None) or [])
    carry_set = set(carries)
    carry_items = dict(getattr(comp, "carry_items", None) or {})
    unit_cost_map = getattr(store, "unit_en_to_cost", {}) if store is not None else {}

    front_units = [u for u in units if u in frontline and u not in carry_set]
    carry_units = [u for u in carries if u in units]
    melee_carries = [u for u in carry_units if u in frontline]
    ranged_carries = [u for u in carry_units if u not in frontline]
    mid_units = [u for u in units if u not in set(front_units) and u not in set(carry_units)]

    front_slots = [(0, 3), (0, 2), (0, 4), (0, 1), (0, 5), (0, 0), (0, 6)]
    mid_slots = [(1, 2), (1, 4), (1, 3), (1, 1), (1, 5), (2, 1), (2, 5), (2, 3)]
    back_slots = [(3, 0), (3, 6), (3, 1), (3, 5), (3, 2), (3, 4), (3, 3)]

    used: set[tuple[int, int]] = set()
    placements: list[dict[str, Any]] = []

    def _meta_slots_for(u: str) -> list[tuple[int, int]]:
        raw_cells = unit_positions.get(u) or []
        out_rc: list[tuple[int, int]] = []
        for c_num in raw_cells:
            if isinstance(c_num, int) and 1 <= c_num <= 28:
                r_m = 3 - ((c_num - 1) // 7)
                c_m = (c_num - 1) % 7
                if (r_m, c_m) not in out_rc:
                    out_rc.append((r_m, c_m))
        return out_rc

    def _assign(u: str, pref_slots: list[tuple[int, int]], role: str) -> None:
        pos = None
        for r, c in _meta_slots_for(u) + pref_slots:
            if (r, c) not in used:
                pos = (r, c)
                break
        if pos is None:
            for r in range(4):
                for c in range(7):
                    if (r, c) not in used:
                        pos = (r, c)
                        break
                if pos is not None:
                    break
        if pos is None:
            return
        used.add(pos)
        r, c = pos
        if mirror:
            c = 6 - c
        cost = int(unit_cost_map.get(u, 1) or 1)
        items_en = carry_items.get(u, [])[:3]
        items_vi = [
            store.item_name_vi(it) if (store is not None and hasattr(store, "item_name_vi")) else it
            for it in items_en
        ]
        levelling = str(getattr(comp, "levelling", "") or "").lower()
        target_3 = (u == (carries[0] if carries else "")) and ("roll" in levelling) and cost <= 3
        placements.append({
            "name": u,
            "row": r,
            "col": c,
            "coord": f"H{r + 1}-C{c + 1}",
            "cost": cost,
            "color": COST_COLORS.get(cost, "#94a3b8"),
            "role": role,
            "is_carry": u in carry_set,
            "is_front": u in frontline,
            "target_stars": 3 if target_3 else 2,
            "items_vi": items_vi,
        })

    for u in melee_carries:
        _assign(u, front_slots, "carry_front")
    for u in front_units:
        _assign(u, front_slots, "front")
    for u in ranged_carries:
        _assign(u, back_slots, "carry")
    for u in mid_units:
        _assign(u, mid_slots + back_slots, "flex")

    return placements


def compute_item_queue(
    waiting_components_en: list[str],
    comp: Any | None,
    store: Any | None,
) -> dict[str, Any]:
    """Compute craftable BiS items RIGHT NOW from real waiting components.

    Uses `store.suggest_craftable_bis` across comp carries in priority order
    (Carry #1 -> Carry #2 -> Frontline) so players know what to slam immediately.
    """
    waiting = [c for c in (waiting_components_en or []) if isinstance(c, str) and c]
    if store is None or comp is None:
        return {"waiting_vi": [], "craftable": [], "carry_bis": []}

    waiting_vi = [store.item_name_vi(c) for c in waiting]
    carries = list(getattr(comp, "carry_units", None) or [])
    for u in (getattr(comp, "frontline", None) or []):
        if u not in carries:
            carries.append(u)

    remaining = list(waiting)
    craftable: list[dict[str, Any]] = []
    for priority_idx, u in enumerate(carries[:4], 1):
        made = store.suggest_craftable_bis(u, remaining)
        for item_en in made:
            recipe = list(store.item_en_to_recipe.get(item_en, []))
            # Consume used components from remaining queue
            for comp_en in recipe:
                for i, w in enumerate(remaining):
                    if store.canonical_item_name(w) == store.canonical_item_name(comp_en):
                        remaining.pop(i)
                        break
            craftable.append({
                "priority": priority_idx,
                "unit": u,
                "item_en": item_en,
                "item_vi": store.item_name_vi(item_en),
                "recipe_vi": [store.item_name_vi(x) for x in recipe],
            })

    # Flexible substitute items craftable from remaining waiting components (spec: BiS + thay thế)
    alternatives: list[dict[str, Any]] = []
    if len(remaining) >= 2 and hasattr(store, "item_en_to_recipe"):
        rem_counts: dict[str, int] = {}
        for w in remaining:
            k = store.canonical_item_name(w)
            rem_counts[k] = rem_counts.get(k, 0) + 1
        already_made = {c["item_en"] for c in craftable}
        for item_en, recipe in sorted(store.item_en_to_recipe.items()):
            if item_en in already_made or len(recipe) != 2:
                continue
            r0 = store.canonical_item_name(recipe[0])
            r1 = store.canonical_item_name(recipe[1])
            ok = (rem_counts.get(r0, 0) >= 2) if r0 == r1 else (rem_counts.get(r0, 0) >= 1 and rem_counts.get(r1, 0) >= 1)
            if ok:
                alternatives.append({
                    "item_en": item_en,
                    "item_vi": store.item_name_vi(item_en),
                    "recipe_vi": [store.item_name_vi(x) for x in recipe],
                })
                if len(alternatives) >= 4:
                    break

    carry_bis: list[dict[str, Any]] = []
    carry_items = dict(getattr(comp, "carry_items", None) or {})
    for u in (getattr(comp, "carry_units", None) or [])[:3]:
        items_en = carry_items.get(u) or store.unit_bis_items.get(u, [])[:3]
        carry_bis.append({
            "unit": u,
            "items_vi": [store.item_name_vi(x) for x in items_en[:3]],
        })

    return {
        "waiting_vi": waiting_vi,
        "craftable": craftable,
        "alternatives": alternatives,
        "carry_bis": carry_bis,
    }


def build_layer2_model(
    advice: dict[str, Any] | None,
    *,
    store: Any | None = None,
    comp: Any | None = None,
    waiting_components: list[str] | None = None,
    contested_counts: dict[str, int] | None = None,
    mirror_board: bool = False,
) -> dict[str, Any]:
    """Build the pure Layer 2 main panel model (HUD chips, 1 econ directive,
    comp portrait strip, hex board, item queue, odds, contested scout, trust stamp)."""
    if not advice:
        return {
            "ready": False,
            "hud": [
                {"label": "Vòng", "value": "?", "color": "#94a3b8"},
                {"label": "Vàng", "value": "?", "color": "#fbbf24"},
                {"label": "Máu", "value": "?", "color": "#f87171"},
                {"label": "Cấp", "value": "?", "color": "#38bdf8"},
                {"label": "XP", "value": "?", "color": "#a78bfa"},
                {"label": "Lãi kế", "value": "?", "color": "#34d399"},
            ],
            "directive": {
                "kind": "idle",
                "title": "ĐANG CHỜ VÀO TRẬN TFT",
                "reason": "Tự cập nhật khi thấy shop/lõi · Bấm F9 ép đọc ngay · F5 mở khóa kéo",
                "accent": "#38bdf8",
                "bg": "#0f172a",
            },
            "comp_strip": {"name": "Chưa chọn đội hình", "tier": "?", "avg": None, "pinned": False, "units": []},
            "top_comps": [],
            "hex_cells": [],
            "item_queue": {"waiting_vi": [], "craftable": [], "alternatives": [], "carry_bis": []},
            "bench_summary": summarize_bench_items([], []),
            "quick_queue_line": "",
            "contested": [],
            "llm_pick": None,
            "llm_reason": "",
            "trust_stamp": "TFT VN AI Coach v1.6.5 · Sẵn sàng",
        }

    stage = advice.get("stage")
    gold = advice.get("gold")
    hp = advice.get("hp")
    level = advice.get("level")
    xp = advice.get("xp")
    xp_max = advice.get("xp_max")
    xp_str = f"{xp}/{xp_max}" if (isinstance(xp, int) and isinstance(xp_max, int) and xp_max > 0) else "?"

    hp_color = "#22c55e"
    if isinstance(hp, int):
        if hp <= 35:
            hp_color = "#ef4444"
        elif hp <= 60:
            hp_color = "#f59e0b"
    else:
        hp_color = "#94a3b8"

    hud = [
        {"label": "Vòng", "value": str(stage) if stage else "?", "color": "#e2e8f0"},
        {"label": "Vàng", "value": f"{gold}v" if isinstance(gold, int) else "?", "color": "#fbbf24"},
        {"label": "Máu", "value": f"{hp}" if isinstance(hp, int) else "?", "color": hp_color},
        {"label": "Cấp", "value": f"Lv{level}" if isinstance(level, int) else "?", "color": "#38bdf8"},
        {"label": "XP", "value": xp_str, "color": "#a78bfa"},
        {"label": "Lãi kế", "value": next_interest_milestone(gold if isinstance(gold, int) else None), "color": "#34d399"},
    ]

    directive = build_econ_directive(advice)

    # Comp portrait strip
    shop_names = {
        str(t.get("name"))
        for t in (advice.get("shop_tags") or [])
        if isinstance(t, dict) and t.get("name") and not t.get("empty")
    }
    active_traits = dict(advice.get("active_traits") or {})
    unit_cost_map = getattr(store, "unit_en_to_cost", {}) if store is not None else {}
    unit_traits_map = getattr(store, "unit_en_to_traits", {}) if store is not None else {}

    comp_units_view: list[dict[str, Any]] = []
    if comp is not None:
        carries = list(getattr(comp, "carry_units", None) or [])
        carry_set = set(carries)
        carry_items = dict(getattr(comp, "carry_items", None) or {})
        levelling = str(getattr(comp, "levelling", "") or "").lower()
        # Sort carries first, then by cost descending (most recognisable strip!)
        ordered = sorted(
            list(getattr(comp, "units_en", None) or []),
            key=lambda u: (0 if u in carry_set else 1, -int(unit_cost_map.get(u, 1) or 1), u),
        )
        for u in ordered[:8]:
            cost = int(unit_cost_map.get(u, 1) or 1)
            u_traits = list(unit_traits_map.get(u, []))
            trait_active = any(active_traits.get(tr, 0) >= 2 for tr in u_traits)
            bis_en = carry_items.get(u, [])[:3]
            bis_vi = [
                store.item_name_vi(it) if (store is not None and hasattr(store, "item_name_vi")) else it
                for it in bis_en
            ]
            target_3 = (u == (carries[0] if carries else "")) and ("roll" in levelling) and cost <= 3
            comp_units_view.append({
                "name": u,
                "cost": cost,
                "color": COST_COLORS.get(cost, "#94a3b8"),
                "is_carry": u in carry_set,
                "target_stars": 3 if target_3 else 2,
                "in_shop": u in shop_names,
                "bright": (u in shop_names) or trait_active,
                "bis_vi": bis_vi,
                "traits": u_traits,
            })

    avg_val = advice.get("comp_avg")
    comp_strip = {
        "name": str(advice.get("comp") or (getattr(comp, "name", "") if comp else "") or "Chưa rõ"),
        "tier": comp_tier_letter(avg_val),
        "avg": avg_val,
        "pinned": bool(advice.get("comp_pinned")),
        "levelling": str(getattr(comp, "levelling", "") if comp else ""),
        "units": comp_units_view,
    }

    hex_cells = build_hex_board_cells(comp, store, mirror=mirror_board)
    bench_items_raw = advice.get("bench_items") or []
    bench_summary = summarize_bench_items(bench_items_raw, waiting_components or [])
    item_queue = compute_item_queue(bench_summary["effective_components_en"], comp, store)

    # Contested carry rows (manual scout counters + exact pool math from akkaz)
    contested_rows: list[dict[str, Any]] = []
    contested_map = contested_counts or {}
    if comp is not None:
        for u in (getattr(comp, "carry_units", None) or [])[:3]:
            cost = int(unit_cost_map.get(u, 4) or 4)
            taken = int(contested_map.get(u, 0))
            pinfo = compute_pool_info(cost, level if isinstance(level, int) else None, taken)
            bag_max = pinfo["bag_max"] or 10
            rem = pinfo["remaining"] if pinfo["remaining"] is not None else bag_max
            ratio_taken = taken / max(1, bag_max)
            risk = "CAO (Cân nhắc Pivot)" if ratio_taken >= 0.40 else ("TRUNG BÌNH" if ratio_taken >= 0.20 else "THẤP")
            contested_rows.append({
                "unit": u,
                "cost": cost,
                "bag_max": bag_max,
                "taken": taken,
                "remaining": rem,
                "odds_pct": pinfo["odds_pct"],
                "risk": risk,
            })

    # Compact 1-line Item Queue + Contested summary for Layer 2 (matching MAU-LOP-PHU-TFT.html)
    q_parts: list[str] = []
    if item_queue["craftable"]:
        top_c = item_queue["craftable"][0]
        rec_s = " + ".join(top_c.get("recipe_vi") or [])
        q_parts.append(f"🎒 Đồ: {rec_s} → {top_c['item_vi']} ({top_c['unit']})")
    elif bench_summary["detected_components"] or bench_summary["detected_completed"] or bench_summary["detected_emblems"] or bench_summary["unknown_slots"]:
        d_names = (
            [str(x.get("name_vi") or x.get("name_en")) for x in bench_summary["detected_completed"][:2]]
            + [str(x.get("name_vi") or x.get("name_en")) for x in bench_summary["detected_emblems"][:2]]
            + [str(x.get("name_vi") or x.get("name_en")) for x in bench_summary["detected_components"][:4]]
        )
        if bench_summary["unknown_slots"]:
            d_names.append(f"?×{len(bench_summary['unknown_slots'])}")
        q_parts.append("🎒 Túi đồ: " + ", ".join(d_names[:5]))
    elif item_queue["waiting_vi"]:
        q_parts.append("🎒 Mảnh: " + ", ".join(item_queue["waiting_vi"][:4]))

    hot_contested = [c for c in contested_rows if int(c.get("taken") or 0) > 0]
    if hot_contested:
        c0 = hot_contested[0]
        q_parts.append(f"Contested: {c0['unit']} bị giữ {c0['taken']} bản (còn {c0['remaining']})")
    quick_queue_line = " · ".join(q_parts)

    lat = advice.get("latency") or {}
    tot_ms = lat.get("total_ms")
    lat_txt = f"{float(tot_ms) / 1000.0:.2f}s" if isinstance(tot_ms, (int, float)) and tot_ms > 0 else "—"
    ev = str(advice.get("evidence") or "")
    trust_stamp = f"{ev} · {lat_txt}" if ev else f"Độ trễ: {lat_txt}"

    return {
        "ready": True,
        "hud": hud,
        "directive": directive,
        "comp_strip": comp_strip,
        "top_comps": list(advice.get("top_comps") or []),
        "hex_cells": hex_cells,
        "item_queue": item_queue,
        "bench_summary": bench_summary,
        "quick_queue_line": quick_queue_line,
        "contested": contested_rows,
        "pivot_warnings": list(advice.get("pivot_warnings") or []),
        "augments": list(advice.get("augments") or []),
        "augment_matches": dict(advice.get("augment_matches") or {}),
        "augment_slot_tiers": dict(advice.get("augment_slot_tiers") or {}),
        "llm_pick": advice.get("llm_pick"),
        "llm_reason": str(advice.get("llm_reason") or ""),
        "llm_reasoning_full": str(advice.get("llm_reasoning_full") or advice.get("llm_reason") or ""),
        "llm_ms": advice.get("llm_ms"),
        "active_traits": active_traits,
        "level": level if isinstance(level, int) else None,
        "trust_stamp": trust_stamp,
    }


def build_ai_log_entry(
    advice: dict[str, Any] | None,
    *,
    now_ts: float | None = None,
) -> dict[str, Any] | None:
    """Build a structured Vietnamese AI Reasoning Log entry for every decision
    (Rule+MetaTFT fast-path, Augment Pick, Augment Qwen3 LLM, or Round LLM)."""
    if not isinstance(advice, dict) or not advice:
        return None
    mode = str(advice.get("mode") or "")
    stage = str(advice.get("stage") or "?")
    comp_name = str(advice.get("comp") or "Chưa rõ")
    avg = advice.get("comp_avg")
    avg_s = f" (Avg {avg:.2f})" if isinstance(avg, (int, float)) else ""
    lat = advice.get("latency") or {}
    tot_ms = lat.get("total_ms") or advice.get("llm_ms") or 0.0
    lat_s = f"{float(tot_ms) / 1000.0:.2f}s" if isinstance(tot_ms, (int, float)) and tot_ms > 0 else "—"
    ts_val = time.time() if now_ts is None else float(now_ts)
    ts_str = time.strftime("%H:%M:%S", time.localtime(ts_val))

    is_llm = (mode == "hybrid_llm") or (
        mode == "augment_pick"
        and (isinstance(advice.get("llm_pick"), int) or bool(advice.get("llm_online")))
    )
    source = "LLM" if is_llm else "RULE"
    directive = build_econ_directive(advice)
    headline = f"{directive['title']} ({lat_s})"
    steps: list[str] = []

    if mode == "augment_pick":
        augs = advice.get("augments") or []
        tiers = advice.get("augment_slot_tiers") or {}
        matches = advice.get("augment_matches") or {}
        parts_a: list[str] = []
        for idx_a, a in enumerate(augs[:3], 1):
            if not isinstance(a, dict) or not a.get("apiName"):
                parts_a.append(f"[{idx_a}] ?")
                continue
            ti = tiers.get(idx_a) or tiers.get(str(idx_a)) or {}
            t_s = f"[{ti['tier']}] " if ti.get("tier") else ""
            m_s = " ★Hợp bài" if (idx_a in matches or str(idx_a) in matches) else ""
            parts_a.append(f"[{idx_a}] {t_s}{a.get('name_vi') or a.get('name_en') or '?'}{m_s}")
        steps.append(f"Đội hình đang theo: {comp_name}{avg_s}")
        steps.append("3 Lõi: " + " | ".join(parts_a))
        full_r = str(advice.get("llm_reasoning_full") or advice.get("llm_reason") or "").strip()
        if full_r:
            steps.append(f"Suy luận Qwen3: {full_r}")
        elif matches:
            steps.append("Bằng chứng khớp bài: " + "; ".join(f"ô {k}: {v}" for k, v in sorted(matches.items())))
        else:
            steps.append("Chưa có bằng chứng khớp bài rõ ràng — so tier MetaTFT hoặc bấm F8 hỏi Qwen3.")
    elif mode == "hybrid_llm":
        plan = advice.get("plan") or {}
        full_r = str(advice.get("llm_reasoning_full") or advice.get("llm_reason") or "").strip()
        steps.append(f"Đội hình: {comp_name}{avg_s}")
        if full_r:
            steps.append(f"Suy luận Qwen3: {full_r}")
        p_parts = []
        if plan.get("sell"):
            p_parts.append("Bán: " + ", ".join(plan["sell"]))
        if plan.get("buy"):
            p_parts.append("Mua: " + ", ".join(plan["buy"]))
        if plan.get("in"):
            p_parts.append("Vào sân: " + ", ".join(plan["in"]))
        if plan.get("front"):
            p_parts.append("Hàng trước: " + ", ".join(plan["front"][:3]))
        p_parts.append(f"Kinh tế: {str(plan.get('action') or 'save').upper()}")
        steps.append("Plan sau Validator: " + " · ".join(p_parts))
    else:
        tr_map = advice.get("active_traits") or {}
        tr_txt = ", ".join(f"{k} {v}" for k, v in list(tr_map.items())[:5]) if tr_map else "chưa kích hệ"
        pin_s = "đã ghim" if advice.get("comp_pinned") else f"tự khớp theo hệ ({tr_txt})"
        steps.append(f"Đội hình: {comp_name}{avg_s} [{pin_s}]")
        tags = [
            t for t in (advice.get("shop_tags") or [])
            if isinstance(t, dict) and str(t.get("name") or "").strip() and str(t.get("tag") or "") != "—"
        ]
        if tags:
            target_tags = [t for t in tags if t.get("tag") in ("LÕI", "THUỘC BÀI", "GIỮ MÁU?")]
            if target_tags:
                def _fmt_note(raw_n: Any) -> str:
                    ns = str(raw_n or "").strip()
                    if not ns:
                        return ""
                    return f" {ns}" if ns.startswith("(") else f" ({ns})"

                shop_s = ", ".join(
                    f"ô {t['slot']} {t['name']}→{t['tag']}"
                    + (" ★CẶP" if t.get("in_shop_pair") else "")
                    + _fmt_note(t.get("note"))
                    for t in target_tags
                )
            else:
                shop_s = f"0 tướng thuộc khung ({len(tags)} ô đều BỎ)"
            steps.append(f"Phân tích Shop ({len(tags)}/5): {shop_s}")
        gold = advice.get("gold")
        hp = advice.get("hp")
        lv = advice.get("level")
        g_s = f"{gold}v" if isinstance(gold, int) else "?v"
        hp_s = f"{hp} máu" if isinstance(hp, int) else "? máu"
        lv_s = f"Lv{lv}" if isinstance(lv, int) else "Lv?"
        steps.append(
            f"Kinh tế ({g_s} · {hp_s} · {lv_s} · Lãi kế {next_interest_milestone(gold if isinstance(gold, int) else None)}): "
            f"{directive['reason']}"
        )

    warns = [str(w) for w in (advice.get("warnings") or []) if w][:3]
    pvs = [str(p) for p in (advice.get("pivot_warnings") or []) if p][:2]
    all_warns = pvs + [w for w in warns if w not in pvs]
    dedup_key = (stage, source, directive["title"], tuple(steps[:2]))
    return {
        "ts_str": ts_str,
        "stage": stage,
        "source": source,
        "headline": headline,
        "steps": steps,
        "warnings": all_warns,
        "dedup_key": dedup_key,
    }
