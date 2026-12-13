"""Automatic left-side Item Bench vision recognition for TFT VN 1920x1080 (v1.6.5).

Reference provenance (recorded in SESSION_REPORT):
- Fixed vertical slot grid + empty-slot saturation check + 3-feature 56x56 icon
  matching (`0.42` gray NCC + `0.30` HSV histogram Bhattacharyya + `0.28` 3x3
  block grid, threshold `0.55`): adapted from
  `reference-repos/zhansan379_jcc_s18/core/item_bench.py` & `core/board_units.py`.
- Re-calibrated specifically for the standalone VN TFT client at 1920x1080
  (10 vertical 38x38 inner slots at `x0=13, y0=261, pitch=54`), using Set 19
  official item icons from Riot Data Dragon (`tft-item.json` en_US + vi_VN).

Hard rules:
- 100% pure read-only screen reading; zero memory/process access, zero input.
- Non-empty slots with match score < `MATCH_THRESHOLD` are honestly reported as
  `status="unknown"` (`?`) — NEVER fabricated.
- Offline / missing `item_icons.npz` degrades cleanly (`available == False`,
  returns `[]`, zero traceback).
"""
from __future__ import annotations

import io
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

from PIL import Image

from .templates import (
    DDRAGON_VERSIONS_URL,
    TEMPLATE_TTL_SECONDS,
    _atomic_write_bytes,
    _fetch_bytes,
    _fetch_json,
)

DDRAGON_ITEMS_EN_URL = "https://ddragon.leagueoflegends.com/cdn/{version}/data/en_US/tft-item.json"
DDRAGON_ITEMS_VI_URL = "https://ddragon.leagueoflegends.com/cdn/{version}/data/vi_VN/tft-item.json"
DDRAGON_ITEM_IMG_URL = "https://ddragon.leagueoflegends.com/cdn/{version}/img/tft-item/{file}"

# Calibrated on real standalone VN TFT 1920x1080 frames (Stages 1-4..4-3):
# 10 vertical slots on far-left column; inner icon square is 38x38, exact 54px pitch.
DEFAULT_ITEM_BENCH_1920x1080: dict[str, int] = {
    "x0": 13,
    "y0": 261,
    "w": 38,
    "h": 38,
    "pitch": 54,
    "rows": 10,
}

ICON_SIZE = 56
MATCH_THRESHOLD = 0.55
MIN_ITEM_TEMPLATES = 20

# Canonical English names for the 8 craftable base components (matching
# overlay_state.BASE_COMPONENTS & MetaTFTStore.item_en_to_recipe).
_COMPONENT_EN_NORMALIZE: dict[str, str] = {
    "b.f. sword": "B.F. Sword",
    "bf sword": "B.F. Sword",
    "recurve bow": "Recurve Bow",
    "needlessly large rod": "Needlessly Large Rod",
    "tear of the goddess": "Tear of the Goddess",
    "chain vest": "Chain Vest",
    "negatron cloak": "Negatron Cloak",
    "giant's belt": "Giant's Belt",
    "sparring gloves": "Sparring Gloves",
    "spatula": "Spatula",
    "frying pan": "Frying Pan",
}

BASE_CRAFT_COMPONENTS_EN: frozenset[str] = frozenset({
    "B.F. Sword",
    "Recurve Bow",
    "Needlessly Large Rod",
    "Tear of the Goddess",
    "Chain Vest",
    "Negatron Cloak",
    "Giant's Belt",
    "Sparring Gloves",
})


def item_bench_grid(
    frame_size: tuple[int, int] = (1920, 1080),
    regions: dict[str, Any] | None = None,
) -> dict[str, int]:
    """Return scaled/overridden item-bench geometry `{x0, y0, w, h, pitch, rows}`."""
    base = dict(DEFAULT_ITEM_BENCH_1920x1080)
    if isinstance(regions, dict):
        override = regions.get("item_bench")
        if isinstance(override, dict):
            for k in ("x0", "y0", "w", "h", "pitch", "rows"):
                if isinstance(override.get(k), (int, float)) and int(override[k]) > 0:
                    base[k] = int(override[k])
        elif isinstance(override, (list, tuple)) and len(override) >= 6:
            for k, val in zip(("x0", "y0", "w", "h", "pitch", "rows"), override[:6]):
                if isinstance(val, (int, float)) and int(val) > 0:
                    base[k] = int(val)
    fw, fh = int(frame_size[0]), int(frame_size[1])
    if (fw, fh) != (1920, 1080) and fw > 0 and fh > 0:
        sx = fw / 1920.0
        sy = fh / 1080.0
        return {
            "x0": max(0, int(round(base["x0"] * sx))),
            "y0": max(0, int(round(base["y0"] * sy))),
            "w": max(8, int(round(base["w"] * sx))),
            "h": max(8, int(round(base["h"] * sy))),
            "pitch": max(10, int(round(base["pitch"] * sy))),
            "rows": int(base["rows"]),
        }
    return base


def item_bench_slot_rects(
    frame_size: tuple[int, int] = (1920, 1080),
    regions: dict[str, Any] | None = None,
) -> list[tuple[int, int, int, int]]:
    """Return `[(x0, y0, x1, y1), ...]` for all 10 item bench slots."""
    g = item_bench_grid(frame_size, regions)
    out: list[tuple[int, int, int, int]] = []
    for i in range(g["rows"]):
        x0 = g["x0"]
        y0 = g["y0"] + i * g["pitch"]
        out.append((x0, y0, x0 + g["w"], y0 + g["h"]))
    return out


def item_bench_strip_rect(
    frame_size: tuple[int, int] = (1920, 1080),
    regions: dict[str, Any] | None = None,
) -> tuple[int, int, int, int]:
    """Tight bounding box `(x0, y0, x1, y1)` covering the entire item bench column."""
    rects = item_bench_slot_rects(frame_size, regions)
    if not rects:
        return (10, 256, 56, 792)
    return (
        max(0, rects[0][0] - 2),
        max(0, rects[0][1] - 2),
        rects[-1][2] + 2,
        rects[-1][3] + 2,
    )


def classify_item_kind(api_name: str, name_en: str) -> str:
    """Classify a Data Dragon TFT item into component / consumable / emblem / radiant / completed."""
    low_api = (api_name or "").lower()
    low_en = (name_en or "").lower()
    if "component_" in low_api or low_en in _COMPONENT_EN_NORMALIZE:
        return "component"
    if any(
        tok in low_api or tok in low_en
        for tok in ("consumable", "reforger", "remover", "duplicator", "anvil", "tome", "charm", "mix", "chips", "celery", "purritos")
    ):
        return "consumable"
    if "emblem" in low_api or "emblem" in low_en:
        return "emblem"
    if "radiant" in low_api or "radiant" in low_en:
        return "radiant"
    return "completed"


def canonical_bench_en_name(name_en: str) -> str:
    """Normalize Data Dragon English names (e.g. 'Tear Of The Goddess' -> 'Tear of the Goddess')."""
    s = (name_en or "").strip()
    return _COMPONENT_EN_NORMALIZE.get(s.lower(), s)


def is_item_slot_empty(crop: Image.Image) -> bool:
    """Distinguish empty dark VN item-bench slots from real items reliably.

    Calibrated on standalone VN 1920x1080 screenshots:
    - Empty slots: `val_mean ~ 5.1`, `val_p90 ~ 15.0`, `sat_std ~ 1.8`.
    - Lowest-saturation filled component (Sparring Gloves): `val_mean ~ 64.6`,
      `val_p90 ~ 152.0`, `sat_std ~ 22.1`.
    """
    import numpy as np

    arr = np.asarray(crop.convert("RGB"), dtype=np.float32)
    if arr.size == 0:
        return True
    mx = arr.max(axis=2)
    mn = arr.min(axis=2)
    sat = mx - mn
    val_mean = float(mx.mean())
    val_p90 = float(np.percentile(mx, 90))
    val_std = float(mx.std())
    sat_std = float(sat.std())
    if val_mean < 22.0 and val_p90 < 52.0:
        return True
    if val_std < 11.0 and sat_std < 9.0:
        return True
    return False


def has_stack_badge(crop: Image.Image) -> bool:
    """Detect Riot's golden-yellow top-left stack counter badge (e.g. `5` on
    Item Remover or `2` on Reforger), working on both normal and dimmed frames.

    Only stackable consumables carry this corner counter in TFT; restricting
    candidates to `kind == "consumable"` prevents the yellow digit patch from
    spoiling grayscale NCC against unrelated items.
    """
    import numpy as np

    arr = np.asarray(crop.convert("RGB"), dtype=np.int16)
    if arr.shape[0] < 14 or arr.shape[1] < 15:
        return False
    tl = arr[1:13, 1:14]
    r, g, b = tl[:, :, 0], tl[:, :, 1], tl[:, :, 2]
    yellow = (r > 85) & (g > 65) & (b < 50) & ((r - b) > 50) & ((g * 10) >= (r * 6))
    return int(yellow.sum()) >= 50


def extract_item_features(img: Image.Image, size: int = ICON_SIZE) -> tuple[Any, Any, Any]:
    """Compute the 3-feature descriptor from `jcc_s18/core/board_units.py:_prep`.

    Returns:
      - `g_vec`: `(size*size,)` zero-mean, unit-L2 normalized grayscale vector
      - `hist`: `(26,)` L1-normalized `[18-bin HSV Hue, 8-bin HSV Sat]` histogram
      - `cells`: `(9,)` zero-mean, unit-std 3x3 spatial luminance block means
    """
    import numpy as np

    rgba = img.convert("RGBA")
    bg = Image.new("RGBA", rgba.size, (0, 0, 0, 255))
    rgb = Image.alpha_composite(bg, rgba).convert("RGB").resize(
        (size, size), Image.Resampling.LANCZOS
    )
    g = np.asarray(rgb.convert("L"), dtype=np.float32)
    hsv = np.asarray(rgb.convert("HSV"), dtype=np.float32)
    hist = np.concatenate([
        np.histogram(hsv[:, :, 0], bins=18, range=(0, 256))[0],
        np.histogram(hsv[:, :, 1], bins=8, range=(0, 256))[0],
    ]).astype(np.float32)
    hist /= float(hist.sum()) + 1e-9
    step = size // 3
    cells = np.array(
        [
            g[i * step : (i + 1) * step, j * step : (j + 1) * step].mean()
            for i in range(3)
            for j in range(3)
        ],
        dtype=np.float32,
    )
    cells = (cells - float(cells.mean())) / (float(cells.std()) + 1e-6)
    gv = g.ravel()
    gv = gv - float(gv.mean())
    gv = gv / (float(np.linalg.norm(gv)) + 1e-6)
    return gv, hist, cells


class ItemBenchLibrary:
    """Compact Set 19 item-icon template library synced from Riot Data Dragon.

    Stored as ONE `.npz` (`data/templates/item_icons.npz`) + manifest JSON.
    When absent or offline, `available` is False and `read_item_bench()` returns
    `[]` silently without raising.
    """

    def __init__(self, template_dir: str):
        self.template_dir = template_dir
        self.npz_path = os.path.join(template_dir, "item_icons.npz")
        self.manifest_path = os.path.join(template_dir, "item_icons_manifest.json")
        self.api_names: list[str] = []
        self.names_en: list[str] = []
        self.names_vi: list[str] = []
        self.kinds: list[str] = []
        self._G: Any = None  # (N, 3136) float32
        self._H: Any = None  # (N, 26) float32
        self._C: Any = None  # (N, 9) float32
        self._manifest: dict[str, Any] = {}
        self.available: bool = False
        self._lock = threading.Lock()
        self.load()

    def load(self) -> bool:
        """Load precomputed descriptors from `item_icons.npz`."""
        with self._lock:
            self.available = False
            self.api_names = []
            self.names_en = []
            self.names_vi = []
            self.kinds = []
            self._G = self._H = self._C = None
            if not os.path.exists(self.npz_path):
                return False
            try:
                import numpy as np

                with np.load(self.npz_path, allow_pickle=False) as d:
                    G = np.asarray(d["G"], dtype=np.float32)
                    H = np.asarray(d["H"], dtype=np.float32)
                    C = np.asarray(d["C"], dtype=np.float32)
                    api_names = [str(x) for x in d["api_names"].tolist()]
                    names_en = [str(x) for x in d["names_en"].tolist()]
                    names_vi = [str(x) for x in d["names_vi"].tolist()]
                    kinds = [str(x) for x in d["kinds"].tolist()]
                n = len(api_names)
                if n < MIN_ITEM_TEMPLATES or G.shape[0] != n or H.shape[0] != n or C.shape[0] != n:
                    return False
                self._G = np.ascontiguousarray(G, dtype=np.float32)
                self._H = np.ascontiguousarray(H, dtype=np.float32)
                self._C = np.ascontiguousarray(C, dtype=np.float32)
                self.api_names = api_names
                self.names_en = names_en
                self.names_vi = names_vi
                self.kinds = kinds
                if os.path.exists(self.manifest_path):
                    with open(self.manifest_path, "r", encoding="utf-8") as fh:
                        self._manifest = json.load(fh)
                self.available = True
                return True
            except Exception:
                self.available = False
                return False

    def is_stale(self, ttl: int = TEMPLATE_TTL_SECONDS) -> bool:
        if not self.available or not os.path.exists(self.manifest_path):
            return True
        try:
            ts = float(self._manifest.get("synced_at", 0.0))
            return (time.time() - ts) > ttl
        except Exception:
            return True

    def sync(
        self,
        *,
        fetch_json: Callable[[str], Any] | None = None,
        fetch_bytes: Callable[[str], bytes] | None = None,
        vi_lookup: dict[str, str] | None = None,
        max_workers: int = 8,
    ) -> dict[str, Any]:
        """Download Set 19 item icons from Riot Data Dragon and build `item_icons.npz`."""
        import numpy as np

        fj = fetch_json or _fetch_json
        fb = fetch_bytes or _fetch_bytes
        os.makedirs(self.template_dir, exist_ok=True)

        versions = fj(DDRAGON_VERSIONS_URL)
        if not isinstance(versions, list) or not versions:
            raise RuntimeError("Data Dragon versions.json empty")
        version = str(versions[0])

        raw_en = fj(DDRAGON_ITEMS_EN_URL.format(version=version))
        items_en = raw_en.get("data", {}) if isinstance(raw_en, dict) else {}
        items_vi: dict[str, Any] = {}
        try:
            raw_vi = fj(DDRAGON_ITEMS_VI_URL.format(version=version))
            if isinstance(raw_vi, dict):
                items_vi = raw_vi.get("data", {}) or {}
        except Exception:
            items_vi = {}

        # Deduplicate items that share identical artwork; skip Radiant items when
        # a base non-Radiant variant exists unless it has a distinct image.
        tasks: list[tuple[str, str, str, str, str]] = []
        seen_files: set[str] = set()
        # Sort non-Radiant first so normal items win over Radiant duplicates
        ordered_keys = sorted(
            items_en.keys(),
            key=lambda k: (1 if "radiant" in k.lower() else 0, k),
        )
        for api_key in ordered_keys:
            val = items_en.get(api_key)
            if not isinstance(val, dict):
                continue
            img_info = val.get("image") or {}
            fname = str(img_info.get("full") or "").strip()
            if not fname or fname in seen_files:
                continue
            seen_files.add(fname)
            en_name = canonical_bench_en_name(str(val.get("name") or api_key))
            vi_entry = items_vi.get(api_key) if isinstance(items_vi, dict) else None
            vi_name = ""
            if isinstance(vi_entry, dict):
                vi_name = str(vi_entry.get("name") or "").strip()
            if not vi_name and vi_lookup:
                vi_name = str(vi_lookup.get(api_key) or vi_lookup.get(en_name) or "").strip()
            if not vi_name:
                vi_name = en_name
            kind = classify_item_kind(api_key, en_name)
            url = DDRAGON_ITEM_IMG_URL.format(version=version, file=fname)
            tasks.append((api_key, en_name, vi_name, kind, url))

        if not tasks:
            raise RuntimeError("No TFT items found in Data Dragon tft-item.json")

        def _dl(item: tuple[str, str, str, str, str]) -> tuple[str, str, str, str, Any, Any, Any] | None:
            api_key, en_name, vi_name, kind, url = item
            try:
                raw = fb(url)
                im = Image.open(io.BytesIO(raw))
                # Slight 3px inner trim on 64x64 Data Dragon icons removes the
                # outer frame bevel so matching aligns cleanly with VN 38x38 crop.
                if im.width >= 48 and im.height >= 48:
                    im = im.crop((3, 3, im.width - 3, im.height - 3))
                gv, hist, cells = extract_item_features(im)
                return (api_key, en_name, vi_name, kind, gv, hist, cells)
            except Exception:
                return None

        results: list[tuple[str, str, str, str, Any, Any, Any]] = []
        with ThreadPoolExecutor(max_workers=max(1, int(max_workers))) as pool:
            futs = [pool.submit(_dl, t) for t in tasks]
            for fut in as_completed(futs):
                r = fut.result()
                if r is not None:
                    results.append(r)

        results.sort(key=lambda r: r[0])
        if len(results) < MIN_ITEM_TEMPLATES:
            raise RuntimeError(f"Only synced {len(results)} item icons (< {MIN_ITEM_TEMPLATES})")

        api_names = [r[0] for r in results]
        names_en = [r[1] for r in results]
        names_vi = [r[2] for r in results]
        kinds = [r[3] for r in results]
        G = np.stack([r[4] for r in results], axis=0).astype(np.float32)
        H = np.stack([r[5] for r in results], axis=0).astype(np.float32)
        C = np.stack([r[6] for r in results], axis=0).astype(np.float32)

        buf = io.BytesIO()
        np.savez_compressed(
            buf,
            G=G,
            H=H,
            C=C,
            api_names=np.array(api_names, dtype=str),
            names_en=np.array(names_en, dtype=str),
            names_vi=np.array(names_vi, dtype=str),
            kinds=np.array(kinds, dtype=str),
        )
        _atomic_write_bytes(self.npz_path, buf.getvalue())

        manifest = {
            "ddragon_version": version,
            "count": len(results),
            "icon_size": ICON_SIZE,
            "match_threshold": MATCH_THRESHOLD,
            "synced_at": round(time.time(), 1),
        }
        _atomic_write_bytes(
            self.manifest_path,
            json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
        )
        self.load()
        return manifest

    def match_crops(
        self,
        crops: list[Image.Image],
        *,
        threshold: float = MATCH_THRESHOLD,
    ) -> list[dict[str, Any]]:
        """Batch-match a list of non-empty item icon crops in one BLAS pass."""
        if not self.available or not crops or self._G is None:
            return [
                {"status": "unknown", "api_name": "", "name_en": "?", "name_vi": "?", "kind": "unknown", "score": 0.0, "margin": 0.0}
                for _ in crops
            ]
        import numpy as np

        feats = [extract_item_features(c) for c in crops]
        Q_G = np.stack([f[0] for f in feats], axis=0).astype(np.float32)  # (K, 3136)
        Q_H = np.stack([f[1] for f in feats], axis=0).astype(np.float32)  # (K, 26)
        Q_C = np.stack([f[2] for f in feats], axis=0).astype(np.float32)  # (K, 9)

        # Single BLAS SGEMM for grayscale NCC + vectorized Bhattacharyya + 3x3 grid
        ncc = Q_G @ self._G.T  # (K, N)
        hist = np.sqrt(np.maximum(0.0, Q_H[:, None, :] * self._H[None, :, :])).sum(axis=2)  # (K, N)
        cells = (((Q_C @ self._C.T) / 9.0) + 1.0) * 0.5  # (K, N)
        scores = 0.42 * ncc + 0.30 * hist + 0.28 * cells  # (K, N)

        consumable_mask = np.array([k == "consumable" for k in self.kinds], dtype=bool)
        has_any_consumable = bool(consumable_mask.any())

        # Small preference tie-breaker against Radiant when normal item is within 0.02
        out: list[dict[str, Any]] = []
        for row_idx in range(scores.shape[0]):
            s_row = scores[row_idx]
            if has_any_consumable and has_stack_badge(crops[row_idx]):
                s_eff = np.where(consumable_mask, s_row, -1.0)
            else:
                s_eff = s_row
            order = np.argsort(-s_eff)
            best_i = int(order[0])
            second_i = int(order[1]) if len(order) > 1 else best_i
            best_s = float(s_eff[best_i])
            second_s = float(s_eff[second_i]) if second_i != best_i and s_eff[second_i] > 0 else 0.0
            # If best is Radiant and second is the normal counterpart with nearly identical score, prefer normal
            if (
                self.kinds[best_i] == "radiant"
                and second_i != best_i
                and self.kinds[second_i] != "radiant"
                and (best_s - second_s) <= 0.02
            ):
                best_i = second_i
                best_s = second_s
            margin = max(0.0, best_s - second_s)
            if best_s >= threshold:
                out.append({
                    "status": "matched",
                    "api_name": self.api_names[best_i],
                    "name_en": self.names_en[best_i],
                    "name_vi": self.names_vi[best_i],
                    "kind": self.kinds[best_i],
                    "score": round(best_s, 3),
                    "margin": round(margin, 3),
                })
            else:
                out.append({
                    "status": "unknown",
                    "api_name": "",
                    "name_en": "?",
                    "name_vi": "?",
                    "kind": "unknown",
                    "score": round(best_s, 3),
                    "margin": round(margin, 3),
                    "best_guess_en": self.names_en[best_i],
                })
        return out

    def read_item_bench(
        self,
        frame: Image.Image,
        *,
        regions: dict[str, Any] | None = None,
        threshold: float = MATCH_THRESHOLD,
        include_empty: bool = False,
        strip_origin: tuple[int, int] | None = None,
        frame_size: tuple[int, int] | None = None,
    ) -> list[dict[str, Any]]:
        """Read all 10 left-side item bench slots from a full game frame OR a
        pre-cropped ROI strip (`strip_origin=(sx0, sy0)`).

        Returns a list of slot dicts sorted by slot index (`0..9`):
          `{slot, box, status, api_name, name_en, name_vi, kind, score, margin}`
        Empty slots are omitted unless `include_empty=True`.
        Unreadable non-empty slots return `status="unknown", name_vi="?"`.
        """
        if not self.available or frame is None:
            return []
        eff_size = frame_size or ((1920, 1080) if strip_origin is not None else frame.size)
        ox, oy = (int(strip_origin[0]), int(strip_origin[1])) if strip_origin is not None else (0, 0)
        rects = item_bench_slot_rects(eff_size, regions)
        non_empty_indices: list[int] = []
        non_empty_crops: list[Image.Image] = []
        results_by_slot: dict[int, dict[str, Any]] = {}

        for idx, box in enumerate(rects):
            lx0, ly0, lx1, ly1 = box[0] - ox, box[1] - oy, box[2] - ox, box[3] - oy
            if lx0 < 0 or ly0 < 0 or lx1 > frame.width or ly1 > frame.height:
                continue
            crop = frame.crop((lx0, ly0, lx1, ly1))
            if is_item_slot_empty(crop):
                if include_empty:
                    results_by_slot[idx] = {
                        "slot": idx,
                        "box": list(box),
                        "status": "empty",
                        "api_name": "",
                        "name_en": "",
                        "name_vi": "",
                        "kind": "empty",
                        "score": 0.0,
                        "margin": 0.0,
                    }
                continue
            non_empty_indices.append(idx)
            non_empty_crops.append(crop)

        if non_empty_crops:
            matched = self.match_crops(non_empty_crops, threshold=threshold)
            for idx, m in zip(non_empty_indices, matched):
                entry = dict(m)
                entry["slot"] = idx
                entry["box"] = list(rects[idx])
                results_by_slot[idx] = entry

        return [results_by_slot[k] for k in sorted(results_by_slot.keys())]
