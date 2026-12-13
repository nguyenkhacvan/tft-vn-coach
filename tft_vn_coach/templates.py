"""Shop-card template cross-check for TFT VN Coach (v1.4, read-only).

Mechanism filtered from the TFT Auto S18 analysis (ideas only, clean-room
implementation — AGENT.md rule 10): recognise shop cards by template
matching champion artwork instead of relying on name OCR alone. Measured
12/12/2026 on real Set 19 Data Dragon artwork with synthetic noisy slots:
numpy NCC top-1 94/94, margin min 0.19 (shop splash 96x56), ~14 ms/slot.

Scope limits (Gemini critique, 12/12/2026):
- SHOP ONLY. The bench shows 3D champion models, not 2D icons, so icon
  template matching cannot read the bench — bench reading is NOT done here.
- Template results NEVER override an OCR shop name. They cross-check OCR,
  log disagreements, and disambiguate the two Akali variants (same OCR
  name "Akali", different artwork) — the one job OCR structurally cannot do.
- Shop card art has trait text/icons over the left-bottom ~30-45% and a
  name/cost bar at the bottom, and Riot's in-game card crop may differ
  from the raw Data Dragon splash. Matching therefore uses a CLEAN REGION
  only: the upper / upper-right portion of the art (see CLEAN_* fractions).
  Geometry is UNCALIBRATED until --calibrate + golden screenshots on the
  real PC (AGENT.md Phase 0); thresholds below are PROVISIONAL.

OpenCV: rapidocr-onnxruntime==1.4.4 already depends on
opencv-python>=4.5.1.48 (PyPI metadata, checked 12/12/2026), so cv2 is
already installed by run.bat's existing installs — use cv2.matchTemplate
when importable, with a pure-numpy NCC fallback producing the same scores.
Do NOT add opencv to requirements.txt (it is a transitive dependency).

Template cache: sync downloads splashes from Data Dragon, preprocesses
them to the final clean-crop size, and stores ONE compressed .npz
(<1 MB) + manifest.json under data/templates/. Raw PNGs are discarded;
runtime loads only the .npz. Any failure (offline, corrupt, missing)
leaves the feature silently off and the coach behaves exactly as v1.3.2.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from typing import Any, Callable

from PIL import Image

from .metatft import USER_AGENT

# --- Clean-region crop (fractions of the card art / splash) ------------------
# Trait text/icons overlay the left-bottom ~30-45% of the shop card and the
# name/cost bar sits at the bottom, so matching uses only the upper /
# upper-right art. UNCALIBRATED: confirm against golden screenshots.
CLEAN_X0 = 0.35
CLEAN_X1 = 1.00
CLEAN_Y0 = 0.00
CLEAN_Y1 = 0.55

# Final template size (clean crop resized). Splash 256x152 -> clean crop
# ~166x84 -> 96x49 keeps aspect and matches the measured latency class.
TEMPLATE_W = 96
TEMPLATE_H = 49
# Offset search around the expected centre (geometry is uncalibrated, so a
# small search absorbs placement error; cv2 and numpy search the same window).
MATCH_SEARCH_PX = 3

# --- Confidence zones (PROVISIONAL pending golden screenshots) ---------------
# high:        best >= HIGH_SCORE and margin >= HIGH_MARGIN -> use result.
# ambiguous:   best >= AMBIGUOUS_SCORE (margin may be small) -> cross-check
#              only; Akali variant prefers the template in this zone too.
# unrecognized: below AMBIGUOUS_SCORE -> ignore the template result.
# A hard best>=0.6 gate would reject the measured Akali variant self-score
# (0.52), which is exactly why zones exist instead of one threshold.
HIGH_SCORE = 0.60
HIGH_MARGIN = 0.10
AMBIGUOUS_SCORE = 0.42

# --- Empty / purchased slot ---------------------------------------------------
# Detected BEFORE template NCC from the clean crop's brightness statistics:
# a purchased/empty slot is dark and flat. Zero-mean NCC alone can
# false-match dark textured backgrounds at 0.28-0.38, so the mean/std
# pre-check is combined with the best NCC score. PROVISIONAL thresholds.
EMPTY_MEAN_MAX = 45.0
EMPTY_STD_MAX = 18.0
EMPTY_SCORE_MAX = 0.30

# --- Grayed (unaffordable) slot, SECONDARY signal only ------------------------
# Primary unaffordable check is exact: OCR gold < champion cost (coach.py).
# This metric only cross-checks (e.g. suspect gold OCR). P80 saturation over
# bright pixels only (HSV S where V > GRAYED_VALUE_FLOOR): raw P95 without
# the value mask is broken (dark pixels + noise spike saturation — measured
# 12/12/2026). When the template match is confident, the RELATIVE ratio
# S_live / S_ref (reference = the matched champion's own template artwork)
# is used; the absolute threshold is only a fallback. PROVISIONAL.
GRAYED_VALUE_FLOOR = 60
GRAYED_PERCENTILE = 80
GRAYED_ABS_MAX = 100.0
GRAYED_RATIO_MAX = 0.55

DDRAGON_VERSIONS_URL = "https://ddragon.leagueoflegends.com/api/versions.json"
DDRAGON_CHAMPIONS_URL = (
    "https://ddragon.leagueoflegends.com/cdn/{version}/data/en_US/tft-champion.json"
)
DDRAGON_IMAGE_URL = "https://ddragon.leagueoflegends.com/cdn/{version}/img/tft-champion/{file}"

# Templates change only on a new set/patch artwork refresh; a week of
# staleness is plenty and keeps --sync-if-stale network-free on relaunch.
TEMPLATE_TTL_SECONDS = 7 * 24 * 3600
# Below this many usable champions the library is treated as unavailable
# (a half-downloaded set would cross-check against the wrong universe).
MIN_TEMPLATE_CHAMPIONS = 50

# The two Akali variants share the OCR name "Akali"; template keys decide.
AKALI_KEYS = ("DA_Akali_TrueDamage19", "DA_AkaliKDA19")


def clean_crop(img: Image.Image) -> Image.Image:
    """Crop an art image (splash or shop-card crop) to the clean region."""
    w, h = img.size
    box = (
        int(round(w * CLEAN_X0)),
        int(round(h * CLEAN_Y0)),
        int(round(w * CLEAN_X1)),
        int(round(h * CLEAN_Y1)),
    )
    return img.crop(box)


def saturation_metric(img: Image.Image) -> float | None:
    """P80 HSV saturation over bright pixels (V > floor) of the clean crop.

    Returns None when there are no bright pixels (dark/empty art) — that
    is different from a bright but fully desaturated slot, whose metric
    is legitimately 0.0 (the grayed case). Callers must not read None
    as "grayed" without the empty pre-check."""
    import numpy as np

    hsv = np.asarray(clean_crop(img.convert("RGB")).convert("HSV"), dtype=np.float64)
    sat = hsv[:, :, 1]
    val = hsv[:, :, 2]
    bright = sat[val > GRAYED_VALUE_FLOOR]
    if bright.size == 0:
        return None
    return float(np.percentile(bright, GRAYED_PERCENTILE))


def slot_is_grayed(
    img: Image.Image, ref_saturation: float | None = None
) -> tuple[bool, float | None, float | None]:
    """Secondary grayed-slot signal: (is_grayed, metric, ratio_or_None).

    With a reference saturation (matched champion's template artwork) the
    relative ratio decides; without one the absolute threshold is the
    fallback. No bright pixels -> not grayed (no evidence, fail open)."""
    metric = saturation_metric(img)
    if metric is None:
        return False, None, None
    if ref_saturation and ref_saturation > 0:
        ratio = metric / ref_saturation
        return ratio < GRAYED_RATIO_MAX, metric, ratio
    return metric < GRAYED_ABS_MAX, metric, None


def confidence_zone(best: float, margin: float) -> str:
    """Three-zone confidence (PROVISIONAL thresholds, see module docstring)."""
    if best >= HIGH_SCORE and margin >= HIGH_MARGIN:
        return "high"
    if best >= AMBIGUOUS_SCORE:
        return "ambiguous"
    return "unrecognized"


def _fetch_json(url: str, timeout: int = 20) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fetch_bytes(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _atomic_write_bytes(path: str, data: bytes) -> None:
    """Temp file in the same directory -> flush/fsync -> os.replace
    (same pattern as MetaTFTStore._atomic_write_json)."""
    tmp = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


class TemplateLibrary:
    """Data Dragon shop-card templates: sync to .npz, match shop slots.

    Degradation contract: missing/corrupt/unreachable templates ->
    `available` is False and every match returns None; the coach then
    behaves exactly as v1.3.2 (OCR only). Nothing here raises to callers.
    """

    def __init__(self, template_dir: str = "data/templates"):
        self.template_dir = template_dir
        self.manifest: dict[str, Any] = {}
        self.keys: list[str] = []
        self.names: list[str] = []
        self.costs: list[int | None] = []
        self._templates_u8: Any = None       # (n, H, W) uint8 grayscale
        self._templates_norm: Any = None     # (n, H*W) float32 zero-mean unit-norm
        self._ref_saturation: Any = None     # (n,) float32
        self._cv2: Any = None
        self._cv2_tried = False

    # -- paths ---------------------------------------------------------------
    @property
    def npz_path(self) -> str:
        return os.path.join(self.template_dir, "shop_templates.npz")

    @property
    def manifest_path(self) -> str:
        return os.path.join(self.template_dir, "manifest.json")

    @property
    def available(self) -> bool:
        return self._templates_norm is not None and len(self.keys) >= MIN_TEMPLATE_CHAMPIONS

    # -- sync (startup / --sync only, never in the F9 path) -------------------
    def _manifest_fresh(self, ttl_seconds: float) -> bool:
        try:
            if not (os.path.isfile(self.manifest_path) and os.path.isfile(self.npz_path)):
                return False
            age = time.time() - os.path.getmtime(self.manifest_path)
            return age < ttl_seconds
        except OSError:
            return False

    def sync(
        self,
        force_refresh: bool = False,
        ttl_seconds: float = TEMPLATE_TTL_SECONDS,
        fetch_json: Callable[[str], Any] | None = None,
        fetch_bytes: Callable[[str], bytes] | None = None,
    ) -> dict[str, Any]:
        """Download + preprocess templates if stale/missing. Never raises.

        Returns a status dict: {status: "fresh"|"downloaded"|"failed",
        champions: n, ddragon_version: str, error: str|None}. On failure
        any previously cached .npz is left untouched."""
        fetch_json = fetch_json or _fetch_json
        fetch_bytes = fetch_bytes or _fetch_bytes
        if not force_refresh and self._manifest_fresh(ttl_seconds):
            manifest = self._read_manifest()
            return {
                "status": "fresh",
                "champions": len(manifest.get("champions") or {}),
                "ddragon_version": manifest.get("ddragon_version", ""),
                "error": None,
            }
        try:
            versions = fetch_json(DDRAGON_VERSIONS_URL)
            version = str(versions[0])
            champ_data = fetch_json(DDRAGON_CHAMPIONS_URL.format(version=version))["data"]
        except Exception as exc:  # noqa: BLE001 - degrade, never crash startup
            return {"status": "failed", "champions": 0, "ddragon_version": "",
                    "error": f"Data Dragon không tải được ({exc})"}

        import io
        from concurrent.futures import ThreadPoolExecutor

        import numpy as np

        work_items: list[tuple[str, dict[str, Any], str]] = []
        for key in sorted(champ_data):
            entry = champ_data[key] or {}
            splash_file = ((entry.get("image") or {}).get("full") or "").strip()
            if splash_file:
                work_items.append((key, entry, splash_file))

        def _download_one(
            item: tuple[str, dict[str, Any], str],
        ) -> tuple[str, dict[str, Any], Any, float] | None:
            key, entry, splash_file = item
            try:
                raw = fetch_bytes(
                    DDRAGON_IMAGE_URL.format(version=version, file=splash_file)
                )
                art = Image.open(io.BytesIO(raw)).convert("RGB")
            except Exception:  # noqa: BLE001 - skip one champion, keep the rest
                return None
            crop = clean_crop(art)
            gray = crop.convert("L").resize(
                (TEMPLATE_W, TEMPLATE_H), Image.Resampling.BILINEAR
            )
            # Full-color portrait thumbnail (56x42 RGB) for Layer 2 Comp Strip
            aw, ah = art.size
            p_crop = art.crop((int(aw * 0.22), 0, int(aw * 0.96), int(ah * 0.80)))
            rgb_thumb = p_crop.resize((56, 42), Image.Resampling.BILINEAR)
            return (
                key,
                {
                    "name": entry.get("name") or key,
                    "cost": entry.get("tier"),
                    "splash": splash_file,
                },
                np.asarray(gray, dtype=np.uint8),
                saturation_metric(art) or 0.0,
                np.asarray(rgb_thumb, dtype=np.uint8),
            )

        keys: list[str] = []
        champions: dict[str, dict[str, Any]] = {}
        grays: list[Any] = []
        refs: list[float] = []
        rgb_thumbs: list[Any] = []
        rgb_names: list[str] = []
        # Parallel fetch preserves sorted(champ_data) order via pool.map while
        # cutting cold-sync time for ~94 splashes from ~45s to ~4s.
        with ThreadPoolExecutor(max_workers=8) as pool:
            for row in pool.map(_download_one, work_items):
                if row is None:
                    continue
                key, meta, gray_arr, ref_sat, rgb_arr = row
                keys.append(key)
                champions[key] = meta
                grays.append(gray_arr)
                refs.append(ref_sat)
                rgb_thumbs.append(rgb_arr)
                rgb_names.append(str(meta.get("name") or key))

        if len(keys) < MIN_TEMPLATE_CHAMPIONS:
            return {
                "status": "failed",
                "champions": len(keys),
                "ddragon_version": version,
                "error": f"chỉ tải được {len(keys)} template (cần ≥{MIN_TEMPLATE_CHAMPIONS})",
            }

        manifest = {
            "ddragon_version": version,
            "saved_at": time.time(),
            "template_size": [TEMPLATE_W, TEMPLATE_H],
            "clean_crop": [CLEAN_X0, CLEAN_Y0, CLEAN_X1, CLEAN_Y1],
            "champions": champions,
        }
        try:
            os.makedirs(self.template_dir, exist_ok=True)
            buf = io.BytesIO()
            np.savez_compressed(
                buf,
                templates=np.stack(grays),
                ref_saturation=np.asarray(refs, dtype=np.float32),
                keys=np.asarray(keys),
            )
            _atomic_write_bytes(self.npz_path, buf.getvalue())
            if rgb_thumbs:
                try:
                    pbuf = io.BytesIO()
                    np.savez_compressed(
                        pbuf,
                        portraits=np.stack(rgb_thumbs),
                        names=np.asarray(rgb_names),
                    )
                    _atomic_write_bytes(
                        os.path.join(self.template_dir, "portraits_rgb.npz"),
                        pbuf.getvalue(),
                    )
                except Exception:
                    pass
            _atomic_write_bytes(
                self.manifest_path,
                json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
            )
        except Exception as exc:  # noqa: BLE001 - degrade, never crash startup
            return {"status": "failed", "champions": len(keys),
                    "ddragon_version": version, "error": f"ghi cache template lỗi ({exc})"}
        return {"status": "downloaded", "champions": len(keys),
                "ddragon_version": version, "error": None}

    def _read_manifest(self) -> dict[str, Any]:
        try:
            with open(self.manifest_path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    # -- load (runtime: .npz only) ---------------------------------------------
    def load(self) -> bool:
        """Load the .npz cache into memory. Returns availability; never raises."""
        import numpy as np

        self.manifest = self._read_manifest()
        champions = self.manifest.get("champions") or {}
        try:
            with np.load(self.npz_path, allow_pickle=False) as data:
                templates = np.asarray(data["templates"], dtype=np.uint8)
                refs = np.asarray(data["ref_saturation"], dtype=np.float32)
                keys = [str(k) for k in data["keys"].tolist()]
            if templates.ndim != 3 or templates.shape[1:] != (TEMPLATE_H, TEMPLATE_W):
                raise ValueError(f"template shape {templates.shape} không khớp")
            if len(keys) != templates.shape[0] or len(refs) != len(keys):
                raise ValueError("npz/manifest lệch số lượng")
        except Exception:  # noqa: BLE001 - corrupt cache -> feature off
            self.keys, self.names, self.costs = [], [], []
            self._templates_u8 = self._templates_norm = self._ref_saturation = None
            return False
        self.keys = keys
        self.names = [(champions.get(k) or {}).get("name") or k for k in keys]
        self.costs = [(champions.get(k) or {}).get("cost") for k in keys]
        self._templates_u8 = templates
        self._templates_f32 = templates.astype(np.float32)
        flat = self._templates_f32.reshape(len(keys), -1).copy()
        flat -= flat.mean(axis=1, keepdims=True)
        norms = np.linalg.norm(flat, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        self._templates_norm = flat / norms
        # Contiguous transpose pre-cached once at load() so BLAS SGEMM runs at
        # full AVX2 speed (9.5x faster than looping cv2.matchTemplate x 94).
        self._templates_norm_T = np.ascontiguousarray(self._templates_norm.T)
        self._ref_saturation = refs
        return self.available

    def _get_cv2(self) -> Any:
        if not self._cv2_tried:
            self._cv2_tried = True
            try:
                import cv2  # type: ignore

                self._cv2 = cv2
            except Exception:  # noqa: BLE001 - numpy fallback is equivalent
                self._cv2 = None
        return self._cv2

    # -- matching ---------------------------------------------------------------
    def match_shop_slot(
        self, slot_image: Image.Image, use_cv2: bool | None = None
    ) -> dict[str, Any] | None:
        """Match one shop-card art crop against all templates.

        Returns None when the library is unavailable. Otherwise a dict:
        {key, name, cost, score, margin, zone, is_empty, mean, std,
         ref_saturation}. Empty/purchased slots are caught by the mean/std
        pre-check BEFORE NCC (score/margin then None)."""
        if not self.available:
            return None
        import numpy as np

        crop = clean_crop(slot_image.convert("RGB"))
        gray = np.asarray(crop.convert("L"), dtype=np.float64)
        mean = float(gray.mean()) if gray.size else 0.0
        std = float(gray.std()) if gray.size else 0.0
        base: dict[str, Any] = {
            "key": None, "name": None, "cost": None, "score": None,
            "margin": None, "zone": "unrecognized", "is_empty": False,
            "mean": mean, "std": std, "ref_saturation": None,
        }
        if mean < EMPTY_MEAN_MAX and std < EMPTY_STD_MAX:
            base["is_empty"] = True
            return base

        # Scale-normalise: template and live crop represent the SAME
        # fractional clean region, so resize the live clean crop to
        # template+search-window size before matching (NCC is not
        # scale-invariant). Geometry error (region != exact card art)
        # still degrades the score — that is what --calibrate fixes.
        win_w = TEMPLATE_W + 2 * MATCH_SEARCH_PX
        win_h = TEMPLATE_H + 2 * MATCH_SEARCH_PX
        window = np.asarray(
            crop.convert("L").resize((win_w, win_h), Image.Resampling.BILINEAR),
            dtype=np.float64,
        )
        search = MATCH_SEARCH_PX

        # Default (use_cv2=None) uses vectorized BLAS SGEMM (_match_numpy),
        # which runs 9.5x faster than looping cv2.matchTemplate 94 times with
        # identical NCC scores to 3 decimal places. Explicit use_cv2=True stays
        # available for cross-checking against OpenCV.
        cv2 = self._get_cv2() if use_cv2 is True else None
        if cv2 is not None:
            scores = self._match_cv2(cv2, window)
        else:
            scores = self._match_numpy(window, search)
        order = np.argsort(scores)[::-1]
        best_i = int(order[0])
        best = float(scores[best_i])
        second = float(scores[order[1]]) if len(order) > 1 else 0.0
        margin = best - second
        base.update(
            key=self.keys[best_i],
            name=self.names[best_i],
            cost=self.costs[best_i],
            score=best,
            margin=margin,
            zone=confidence_zone(best, margin),
            is_empty=best < EMPTY_SCORE_MAX,
            ref_saturation=float(self._ref_saturation[best_i]),
        )
        return base

    def match_shop_slots_batch(
        self, slot_images: list[Image.Image | None]
    ) -> list[dict[str, Any] | None]:
        """Match multiple shop slots in ONE single vectorized BLAS SGEMM call
        (~7.7 ms total for all 5 slots x 25 shifts x 94 champions, 9.5x faster
        than looping cv2.matchTemplate and zero thread-pool spawn overhead)."""
        if not self.available:
            return [None for _ in slot_images]
        import numpy as np
        from numpy.lib.stride_tricks import sliding_window_view

        win_w = TEMPLATE_W + 2 * MATCH_SEARCH_PX
        win_h = TEMPLATE_H + 2 * MATCH_SEARCH_PX
        results: list[dict[str, Any] | None] = [None for _ in slot_images]
        active_indices: list[int] = []
        blocks: list[Any] = []

        for idx, slot_im in enumerate(slot_images):
            if slot_im is None:
                continue
            crop = clean_crop(slot_im.convert("RGB"))
            gray = np.asarray(crop.convert("L"), dtype=np.float32)
            mean = float(gray.mean()) if gray.size else 0.0
            std = float(gray.std()) if gray.size else 0.0
            base: dict[str, Any] = {
                "key": None, "name": None, "cost": None, "score": None,
                "margin": None, "zone": "unrecognized", "is_empty": False,
                "mean": mean, "std": std, "ref_saturation": None,
            }
            if mean < EMPTY_MEAN_MAX and std < EMPTY_STD_MAX:
                base["is_empty"] = True
                results[idx] = base
                continue
            results[idx] = base
            win_arr = np.asarray(
                crop.convert("L").resize((win_w, win_h), Image.Resampling.BILINEAR),
                dtype=np.float32,
            )
            blocks.append(
                sliding_window_view(win_arr, (TEMPLATE_H, TEMPLATE_W)).reshape(-1, TEMPLATE_H * TEMPLATE_W)
            )
            active_indices.append(idx)

        if not active_indices:
            return results

        n_shifts = blocks[0].shape[0]
        patch_mat = np.concatenate(blocks, axis=0).astype(np.float32, copy=True)
        patch_mat -= patch_mat.mean(axis=1, keepdims=True)
        norms = np.linalg.norm(patch_mat, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        patch_mat /= norms
        t_mat = getattr(self, "_templates_norm_T", None)
        if t_mat is None:
            t_mat = np.ascontiguousarray(self._templates_norm.T)
            self._templates_norm_T = t_mat
        all_scores = (patch_mat @ t_mat).reshape(len(active_indices), n_shifts, len(self.keys)).max(axis=1)

        for row_i, slot_idx in enumerate(active_indices):
            scores = all_scores[row_i]
            if len(scores) >= 2:
                top2 = np.argpartition(scores, -2)[-2:]
                top2 = top2[np.argsort(-scores[top2])]
                best_i = int(top2[0])
                best = float(scores[best_i])
                second = float(scores[int(top2[1])])
            else:
                best_i = 0
                best = float(scores[0]) if len(scores) else 0.0
                second = 0.0
            margin = best - second
            base_d = results[slot_idx]
            assert base_d is not None
            base_d.update(
                key=self.keys[best_i],
                name=self.names[best_i],
                cost=self.costs[best_i],
                score=best,
                margin=margin,
                zone=confidence_zone(best, margin),
                is_empty=best < EMPTY_SCORE_MAX,
                ref_saturation=float(self._ref_saturation[best_i]),
            )
        return results

    def _match_cv2(self, cv2: Any, window: Any) -> Any:
        """cv2.matchTemplate TM_CCOEFF_NORMED per template; max over the
        search window. Same NCC definition as the numpy path."""
        import numpy as np

        win = window.astype(np.float32)
        t_f32 = getattr(self, "_templates_f32", None)
        if t_f32 is None:
            t_f32 = self._templates_u8.astype(np.float32)
        scores = np.empty(len(self.keys), dtype=np.float64)
        for i in range(len(self.keys)):
            result = cv2.matchTemplate(win, t_f32[i], cv2.TM_CCOEFF_NORMED)
            scores[i] = float(result.max())
        return scores

    def _match_numpy(self, window: Any, search: int) -> Any:
        """Vectorized BLAS SGEMM NCC: normalised patches across all +-search
        offsets via sliding_window_view, dotted once against contiguous
        pre-normalised templates (9.5x faster than looping cv2.matchTemplate)."""
        import numpy as np
        from numpy.lib.stride_tricks import sliding_window_view

        win_f32 = np.asarray(window, dtype=np.float32)
        win_h, win_w = win_f32.shape
        if win_h == TEMPLATE_H + 2 * search and win_w == TEMPLATE_W + 2 * search:
            patch_mat = sliding_window_view(win_f32, (TEMPLATE_H, TEMPLATE_W)).reshape(
                -1, TEMPLATE_H * TEMPLATE_W
            ).astype(np.float32, copy=True)
        else:
            cx = (win_w - TEMPLATE_W) // 2
            cy = (win_h - TEMPLATE_H) // 2
            patches = []
            for dy in range(-search, search + 1):
                for dx in range(-search, search + 1):
                    px = min(max(cx + dx, 0), win_w - TEMPLATE_W)
                    py = min(max(cy + dy, 0), win_h - TEMPLATE_H)
                    patches.append(win_f32[py:py + TEMPLATE_H, px:px + TEMPLATE_W].ravel())
            patch_mat = np.stack(patches).astype(np.float32, copy=False)
        patch_mat -= patch_mat.mean(axis=1, keepdims=True)
        norms = np.linalg.norm(patch_mat, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        patch_mat /= norms
        t_mat = getattr(self, "_templates_norm_T", None)
        if t_mat is None:
            t_mat = np.ascontiguousarray(self._templates_norm.T)
            self._templates_norm_T = t_mat
        return (patch_mat @ t_mat).max(axis=0).astype(np.float64)
