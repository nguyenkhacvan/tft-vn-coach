"""MetaTFT live data fetcher, local cache, comp matcher, and BiS item recommender.

Verified against live MetaTFT Set 19 endpoints:
  - https://data.metatft.com/lookups/TFTSet19_latest_vi_vn.json
  - https://api-hc.metatft.com/tft-comps-api/comps_data?queue=1100
  - https://api-hc.metatft.com/tft-comps-api/comps_stats?...
  - https://api-hc.metatft.com/tft-comps-api/unit_items_processed
"""
from __future__ import annotations

import json
import os
import threading
import time
import unicodedata
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from . import __version__

USER_AGENT = (
    f"TFT-VN-Coach/{__version__} (read-only TFT overlay; +https://github.com/nguyenkhacvan/tft-auto-vn)"
)

METATFT_URLS = {
    "lookup_vi": "https://data.metatft.com/lookups/TFTSet{set_num}_latest_vi_vn.json",
    "comps_data": "https://api-hc.metatft.com/tft-comps-api/comps_data?queue=1100",
    "comps_stats": (
        "https://api-hc.metatft.com/tft-comps-api/comps_stats"
        "?queue=1100&patch=current&days=1"
        "&rank=CHALLENGER,DIAMOND,GRANDMASTER,MASTER&permit_filter_adjustment=true"
    ),
    "unit_items": "https://api-hc.metatft.com/tft-comps-api/unit_items_processed",
    # Per-comp positioning (front/back rows). cluster_id = first 3 digits of clusterId.
    "comp_details": (
        "https://api-hc.metatft.com/tft-comps-api/comp_details"
        "?comp={cluster_id}&cluster_id={cluster_digits}"
    ),
    # Per-unit stats over 3 days (finer BiS signal than the unit_items aggregate).
    # Fetched only on demand; NOT wired into suggest_craftable_bis in v1.3 (see
    # fetch_unit_detail docstring for why).
    "unit_detail": (
        "https://api-hc.metatft.com/tft-stat-api/unit_detail"
        "?queue=1100&patch=current&days=3"
        "&rank=CHALLENGER,DIAMOND,GRANDMASTER,MASTER&permit_filter_adjustment=true"
        "&unit={unit_api}"
    ),
    # Section 7.1 (from reference-repos/fancy1026_tft-harness/tools/fetch_meta.py &
    # reference-repos-cu/j551n-ncloud_tft-mcp/src/tft_mcp/server.py):
    # Curated global S/A/B/C/D augment tier list (live verified HTTP 200 for Set 19).
    "augments_tiers": "https://api-hc.metatft.com/tft-stat-api/augments_tiers",
    # Per-comp augment S/A/B/C/D tiers (from reference-repos/fancy1026_tft-harness &
    # reference-repos-cu/hungp1601_TFT-Companion/src/components/meta-comps/compDetails.ts).
    "comp_augment_tiers": "https://api-hc.metatft.com/tft-comps-api/comp_augment_tiers",
}

# Units that exist in the MetaTFT lookup but never appear in the shop: Baron
# Nashor's Mystical Instrument summons + other summons. They inflate the "100
# champions" count and must never be expected in shop matching or comp matching.
# (Verified against Data Dragon 16.24.1 via the tftkit cross-check, 2026-12-11.)
NON_SHOP_UNITS: frozenset[str] = frozenset(
    {
        "Drum",
        "Accordion",
        "Cello",
        "Trumpet",
        "Riff Herald",
        "Golem",
        "The Beast Who Devours All Song",
    }
)

# TFT board cells are numbered 1-28, row-major from the player's back row:
# cells 1-7 = back row, 8-14 = row 2, 15-21 = row 3, 22-28 = front row.
# A unit counts as "frontline" when its most-frequent comp_details cell is
# outside the back row (cell >= 8). Heuristic, documented in parse_comp_details.
FRONTLINE_MIN_CELL = 8


def normalize_trait_key(name: str) -> str:
    """Normalize a trait name for cross-source joins (Beach Pop/BeachPop,
    K/DA/KDA, R&B/RB, and Vietnamese names like 'Đồ Tể'/'Dũng Sĩ' all collapse
    to ASCII alphanumeric keys)."""
    import re as _re

    return _re.sub(r"[^a-z0-9]", "", strip_accents(name or ""))


def strip_accents(text: str) -> str:
    """Normalize Vietnamese/Unicode text to lowercase ASCII for resilient matching."""
    if not text:
        return ""
    text = text.replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize("NFKD", text)
    cleaned = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return " ".join(cleaned.lower().strip().split())


def _coerce_unit_cost(raw: Any) -> int | None:
    """Coerce a lookup `cost` value to an int cost (1..7), or None.

    v1.3.1 r5 (P2-8): live data uses ints, but a string "3" or an
    integral float 4.0 is a valid cost too; a non-integral float (4.5)
    is dropped, and a bool is rejected outright — bool is an int
    subclass, so that check must come before the int check, or True
    would silently store as cost 1."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if 1 <= raw <= 7 else None
    if isinstance(raw, float):
        return int(raw) if raw.is_integer() and 1 <= raw <= 7 else None
    if isinstance(raw, str):
        s = raw.strip()
        try:
            n = int(s)
        except ValueError:
            try:
                f = float(s)
            except ValueError:
                return None
            return int(f) if f.is_integer() and 1 <= f <= 7 else None
        return n if 1 <= n <= 7 else None
    return None


def _fetch_json(url: str, timeout: int = 15) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


@dataclass
class MetaComp:
    cluster_id: str
    name: str
    units_en: list[str]
    avg_place: float
    play_count: int
    top_augments_api: list[str] = field(default_factory=list)
    builds: list[dict[str, Any]] = field(default_factory=list)
    # Frontline units for this comp, from comp_details positioning (most-frequent
    # cell outside the back row). Empty when comp_details was not fetched/failed.
    frontline: list[str] = field(default_factory=list)
    # Exact MetaTFT comp_details 28-hex cell ranking per unit (EN name -> ordered
    # list of cell ints 1..28 by frequency; 1..7 back row, 22..28 front row).
    unit_positions: dict[str, list[int]] = field(default_factory=dict)
    # v1.5 metadata parsed directly from MetaTFT comps_data (never fabricated):
    levelling: str = ""
    required_emblems: list[str] = field(default_factory=list)
    requires_hero_augment: bool = False
    carry_units: list[str] = field(default_factory=list)
    carry_items: dict[str, list[str]] = field(default_factory=dict)
    core_traits: list[str] = field(default_factory=list)
    # Section 7.1: per-comp augment S/A/B/C/D tiers from MetaTFT `comp_augment_tiers`
    # (`apiName -> 'S'|'A'|'B'|'C'|'D'`). Separate from `top_augments_api` (which is from comps_data).
    augment_tiers: dict[str, str] = field(default_factory=dict)

    @property
    def is_conditional(self) -> bool:
        """True when MetaTFT marks this comp as requiring a Hero Augment or
        an Emblem (>=50% play rate in top_itemNames)."""
        return bool(self.requires_hero_augment or self.required_emblems)


class PrefetchResult(int):
    """Return value of prefetch_comp_details (v1.3.1 r3).

    An int (backwards compatible: its value is `warmed`, the number of top
    comps with a non-empty frontline after the prefetch — the old return
    meaning, so `== 0` / `>= 0` checks keep working) carrying the split
    the old int could not express:
      - .warmed: same as int(self) — top comps with a frontline after prefetch.
      - .fetched: pending comps actually downloaded over the network
        (no fresh cache file existed) that returned a non-empty frontline.
      - .from_cache: pending comps whose frontline was read from a fresh
        cache file (no download). Comps that already had frontline
        assigned before this call count in .warmed but in neither split —
        they were warmed by an earlier call.
      - .already: comps that already had a frontline assigned BEFORE this
        call (warmed by an earlier call, e.g. advise_round ->
        enrich_comp_with_details). warmed == already + fetched + from_cache.
        A second prefetch on the same store reports .already == the first
        call's .warmed and .fetched == .from_cache == 0.
    main.py should print the split (agent C owns main.py), e.g.:
      f"[MetaTFT] Vị trí hàng trước: {n.from_cache} đội hình đọc từ cache, "
      f"{n.fetched} tải mới — tổng {n.warmed} đội hình top đã có dữ liệu hàng trước trong cache."
    (Cache-only wording, round-5: prefetch only warms cache files;
    frontline is assigned later by enrich_comp_with_details.)
    """

    def __new__(cls, warmed: int, fetched: int = 0, from_cache: int = 0,
                already: int | None = None) -> "PrefetchResult":
        self = super().__new__(cls, warmed)
        self.warmed = int(warmed)
        self.fetched = int(fetched)
        self.from_cache = int(from_cache)
        # v1.3.1 r4 (P2-6): when the caller does not pass `already`
        # explicitly, derive it from the split (warmed is the total, the
        # two splits are the newly-warmed part).
        self.already = int(already) if already is not None else max(
            0, self.warmed - self.fetched - self.from_cache
        )
        return self


class MetaTFTStore:
    """Downloads, caches, and indexes live MetaTFT data for TFT VN."""

    def __init__(self, cache_dir: str = "data/cache", set_num: int = 19, ttl_hours: float = 12.0):
        self.cache_dir = cache_dir
        self.set_num = set_num
        self.ttl_seconds = ttl_hours * 3600.0
        os.makedirs(self.cache_dir, exist_ok=True)

        # Indexed lookups
        self.api_to_unit_en: dict[str, str] = {}
        self.unit_en_to_cost: dict[str, int] = {}
        self.unit_en_to_traits: dict[str, list[str]] = {}
        self.unit_norm_to_en: dict[str, str] = {}

        self.api_to_item_en: dict[str, str] = {}
        self.item_en_to_vi: dict[str, str] = {}
        self.item_en_to_recipe: dict[str, list[str]] = {}
        self.component_names_en: set[str] = set()
        self.item_norm_to_en: dict[str, str] = {}

        self.api_to_augment: dict[str, dict[str, str]] = {}
        self.augment_norm_vi_to_en: dict[str, dict[str, str]] = {}
        self.augment_norm_en_to_en: dict[str, dict[str, str]] = {}
        # EN augment name -> all records sharing that name (several rows share
        # one apiName, e.g. "Crit Rune" / "Crit Rune+"; see _index_lookup).
        self.augment_by_en_name: dict[str, list[dict[str, str]]] = {}
        # Section 7.1: real MetaTFT S/A/B/C/D augment tiers (global + per-comp).
        self.augment_tiers_global: dict[str, str] = {}
        self.comp_augment_tiers: dict[str, dict[str, str]] = {}
        self.augment_tiers_meta: dict[str, str] = {}

        self.api_to_trait_en: dict[str, str] = {}
        self.trait_en_to_vi: dict[str, str] = {}
        # Normalized trait name -> canonical trait name (BeachPop -> Beach Pop).
        self.trait_norm_to_en: dict[str, str] = {}
        self.comps: list[MetaComp] = []
        self.unit_bis_items: dict[str, list[str]] = {}  # unit_en -> ordered BiS item_en list
        self.patch: str = ""
        # Indexing diagnostics (v1.3.1, Q7): non-fatal schema surprises found
        # while indexing a lookup (legacy rows dropped, missing DA_* rows,
        # rows without cost/traits). Read after sync(); also surfaced in the
        # sync() return dict. Never raises.
        self.index_warnings: list[str] = []
        self.index_problems: list[str] = []
        # Per-unit variant trait sets (v1.3.1, Q7): one sorted trait list per
        # surviving data row. Most units have exactly one variant; Akali has
        # two 5-cost variants. `unit_en_to_traits` stays the UNION (all
        # possible traits, for lookup); `contributing_traits()` picks the
        # variant that actually contributes on a given board.
        self.unit_en_to_variants: dict[str, list[list[str]]] = {}
        # Per-key write locks for atomic cache writes (v1.3.1, Q6): the
        # comp_details prefetch runs 5 workers in parallel; two threads must
        # never write the same cache file at once.
        self._write_locks: dict[str, threading.Lock] = {}
        self._write_locks_guard = threading.Lock()
        # v1.3.1 r5 (P1-1): set by _load_or_fetch when it actually
        # downloads a dataset; sync() resets it first and only rewrites
        # the cache meta when it ends True (or the patch changed) — a
        # pure cache-hit sync must leave set19_cache_meta.json
        # byte-identical (`saved_at` is never read for any TTL decision;
        # staleness uses file mtime).
        self._sync_did_refetch = False

    def _cache_path(self, key: str) -> str:
        return os.path.join(self.cache_dir, f"set{self.set_num}_{key}.json")

    def _cache_meta_path(self) -> str:
        return os.path.join(self.cache_dir, f"set{self.set_num}_cache_meta.json")

    def _load_cache_meta(self) -> dict[str, Any]:
        path = self._cache_meta_path()
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                # v1.3.1 r5 (P1-1): a meta file holding valid JSON of the
                # wrong type (e.g. a list) used to raise AttributeError
                # out of sync()'s .get — treat it as "no meta".
                return data if isinstance(data, dict) else {}
            except Exception:
                return {}
        return {}

    def _lock_for(self, key: str) -> threading.Lock:
        """Per-key write lock (v1.3.1, Q6): one lock per cache key so two
        prefetch workers never write the same file at once; different keys
        proceed in parallel."""
        with self._write_locks_guard:
            lock = self._write_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._write_locks[key] = lock
            return lock

    @staticmethod
    def _atomic_write_json(path: str, data: Any) -> None:
        """Write JSON atomically (v1.3.1, Q6): temp file in the same
        directory -> flush -> fsync -> os.replace. A crash or kill mid-write
        can never leave a half-written cache file behind (the old code wrote
        straight to the cache path, so a torn write corrupted it)."""
        tmp = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise

    def _save_cache_meta(self, patch: str) -> None:
        try:
            with self._lock_for("cache_meta"):
                self._atomic_write_json(
                    self._cache_meta_path(), {"patch": patch, "saved_at": time.time()}
                )
        except OSError:
            pass

    def _load_or_fetch(
        self, key: str, url: str, force_refresh: bool = False, ttl_seconds: float | None = None,
        timeout: int = 15,
    ) -> Any:
        path = self._cache_path(key)
        ttl = self.ttl_seconds if ttl_seconds is None else ttl_seconds
        if not force_refresh and os.path.isfile(path):
            age = time.time() - os.path.getmtime(path)
            if age < ttl:
                # v1.3.1 r4 (P1-3): a corrupt cache file used to raise
                # JSONDecodeError out of sync() even when online — fall
                # through to the network fetch below instead (same guard
                # pattern as _load_cache_only / _load_cache_meta).
                try:
                    with open(path, encoding="utf-8") as f:
                        return json.load(f)
                except (OSError, ValueError) as exc:
                    print(f"[MetaTFT] Cache {key} hỏng ({exc}) — tải mới.")
        try:
            data = _fetch_json(url, timeout=timeout)
            # Atomic + per-key-locked write (v1.3.1, Q6): parallel prefetch
            # workers share this path; a torn or interleaved write used to
            # be able to corrupt a cache file.
            with self._lock_for(key):
                self._atomic_write_json(path, data)
            # v1.3.1 r5 (P1-1): this dataset really came over the network
            # (a cache hit above returns before this point, and the
            # failure fallback below returns stale cache without writing).
            self._sync_did_refetch = True
            return data
        except Exception as exc:
            if os.path.isfile(path):
                age = time.time() - os.path.getmtime(path)
                print(f"[MetaTFT] Tải mới {key} thất bại ({exc}) — dùng cache cũ ({age:.0f} giây).")
                # v1.3.1 r4 (P1-3): a corrupt stale cache must not mask
                # the fetch failure with a JSONDecodeError — re-raise the
                # original fetch error (the caller reports it honestly).
                try:
                    with open(path, encoding="utf-8") as f:
                        return json.load(f)
                except (OSError, ValueError):
                    raise exc
            raise

    def sync(self, force_refresh: bool = False) -> dict[str, Any]:
        """Fetch/load all MetaTFT datasets and build in-memory indexes.

        Patch-aware cache (v1.3): the lookup refreshes on the store TTL
        (default 12h); comps/meta data is valid 24h. The resolved patch is
        stored next to the cache; if a later sync resolves a DIFFERENT patch,
        the comps datasets are refetched even inside their TTL so advice never
        runs on a stale patch's comps.

        v1.3.1 r5 (P1-1): the cache meta is only rewritten when something
        was actually refetched or the patch changed (or there was no meta
        file at all). `saved_at` is written but NEVER read for any TTL
        decision — staleness uses file mtime — so re-stamping it on a
        pure cache-hit sync was pure churn.
        """
        self._sync_did_refetch = False
        meta_before = self._load_cache_meta()
        prev_patch = meta_before.get("patch", "")
        meta_existed = os.path.isfile(self._cache_meta_path())
        lookup = self._load_or_fetch(
            "lookup_vi",
            METATFT_URLS["lookup_vi"].format(set_num=self.set_num),
            force_refresh=force_refresh,
        )
        comps_data = self._load_or_fetch(
            "comps_data", METATFT_URLS["comps_data"], force_refresh, ttl_seconds=24 * 3600
        )
        comps_stats = self._load_or_fetch(
            "comps_stats", METATFT_URLS["comps_stats"], force_refresh, ttl_seconds=24 * 3600
        )
        unit_items = self._load_or_fetch(
            "unit_items", METATFT_URLS["unit_items"], force_refresh, ttl_seconds=24 * 3600
        )

        self._index_lookup(lookup)
        self._index_comps(comps_data, comps_stats)
        self._index_unit_items(unit_items)
        # Cache-only load of optional augment tier datasets (never hits network
        # inside sync() so offline/mocked sync tests stay deterministic; live
        # downloads happen via `sync_augment_tiers()` at --sync / startup).
        self._load_cached_augment_tiers()

        if prev_patch and prev_patch != self.patch:
            # Patch changed under us: refetch the patch-bound datasets.
            # P2-8: the lookup (units/augments/items) is patch-bound too —
            # refetch it as well and re-index it BEFORE the comps, or a new
            # patch's units/augments would stay missing for up to 12h while
            # the comps are already fresh.
            lookup = self._load_or_fetch(
                "lookup_vi",
                METATFT_URLS["lookup_vi"].format(set_num=self.set_num),
                True,
            )
            self._index_lookup(lookup)
            comps_data = self._load_or_fetch("comps_data", METATFT_URLS["comps_data"], True)
            comps_stats = self._load_or_fetch("comps_stats", METATFT_URLS["comps_stats"], True)
            unit_items = self._load_or_fetch("unit_items", METATFT_URLS["unit_items"], True)
            self._index_comps(comps_data, comps_stats)
            self._index_unit_items(unit_items)
            self._load_cached_augment_tiers()
            # v1.3.1 r4 (P2-5): comp_details is patch-bound too, but it is
            # NOT refetched here — deleting the stale files is enough: the
            # next prefetch_comp_details refetches them, and until then the
            # cache-only advice path serves no (stale) frontline instead of
            # a wrong-patch one for up to 12h.
            prefix = f"set{self.set_num}_comp_details_"
            try:
                for name in os.listdir(self.cache_dir):
                    if name.startswith(prefix) and name.endswith(".json"):
                        try:
                            os.remove(os.path.join(self.cache_dir, name))
                        except OSError:
                            pass
            except OSError:
                pass
        # v1.3.1 r5 (P1-1): a pure cache-hit sync leaves the meta file
        # byte-identical (no refetch, same patch, meta already exists).
        if self._sync_did_refetch or prev_patch != self.patch or not meta_existed:
            self._save_cache_meta(self.patch)
        # Q7: flag abnormal counts right after a (patch) sync — a MetaTFT
        # schema change that silently drops half the units/augments must be
        # visible in the sync result, not discovered mid-game.
        self.index_problems = self.validate_index_counts()
        if self.index_problems:
            print(f"[MetaTFT] CẢNH BÁO dữ liệu sau sync: {'; '.join(self.index_problems)}")
        if self.index_warnings:
            # Review round (P2-5): the old code printed only warnings[0] of
            # ~41 — show the count plus the first few, not just one line.
            shown = "; ".join(self.index_warnings[:3])
            extra = f" (+{len(self.index_warnings) - 3} ghi chú khác)" if len(self.index_warnings) > 3 else ""
            print(f"[MetaTFT] Ghi chú indexing ({len(self.index_warnings)}): {shown}{extra}")

        return {
            "patch": self.patch,
            "units": len(self.unit_en_to_cost),
            "items": len(self.api_to_item_en),
            "recipes": len(self.item_en_to_recipe),
            "augments": len(self.augment_by_en_name),
            "comps": len(self.comps),
            "index_warnings": list(self.index_warnings),
            "index_problems": list(self.index_problems),
        }

    def validate_index_counts(self) -> list[str]:
        """Sanity-check indexed counts against Set 19 expectations (v1.3.1,
        Q7). Returns a list of problems (empty = healthy). Thresholds are
        deliberately loose (well below the real Set 19 numbers: ~94 units,
        ~50 traits, ~159 items, ~369 augments, 63 comps) so only a real
        schema break or a bad patch trips them."""
        problems: list[str] = []
        checks = (
            ("units", len(self.unit_en_to_cost), 50),
            ("traits", len(self.api_to_trait_en), 20),
            ("items", len(self.api_to_item_en), 100),
            ("augments", len(self.augment_by_en_name), 200),
            ("comps", len(self.comps), 10),
        )
        for name, got, minimum in checks:
            if got < minimum:
                problems.append(f"{name}: chỉ có {got} (kỳ vọng ≥ {minimum})")
        return problems

    def contributing_traits(self, unit_en: str, comp_traits: Any = None) -> list[str]:
        """Traits a unit actually contributes on a board (v1.3.1, Q7).

        Single-variant units contribute their (only) trait set. Multi-variant
        units (Akali: two 5-cost variants) contribute the variant whose traits
        overlap the other comp units' traits most; with no comp context, the
        first variant (data order). This keeps trait counting from ever
        adding all 3 Akali traits at once — the v1.3 union was the *possible*
        set, kept separately in `unit_en_to_traits` for lookup.

        v1.3.1 r3: the context is a trait FREQUENCY Counter, not a set. With
        a set, Akali's two variants tied 1–1 on a True Damage Yasuo comp
        (True Damage once vs K/DA once, via Leona) and the shorter-variant
        tie-break picked [K/DA] (len 1). Counting how many other units carry
        each trait (True Damage ×4 vs K/DA ×1 on that comp) breaks the tie
        towards the comp's real trait. A set/list still works — it is
        converted to a Counter (frequency 1 each).
        """
        variants = self.unit_en_to_variants.get(unit_en)
        if not variants:
            return list(self.unit_en_to_traits.get(unit_en, []))
        if len(variants) == 1:
            return list(variants[0])
        if comp_traits:
            freq = Counter(comp_traits)
            best = max(variants, key=lambda v: (sum(freq.get(t, 0) for t in v), -len(v)))
            if sum(freq.get(t, 0) for t in best) > 0:
                return list(best)
        return list(variants[0])

    # -- case-insensitive item identity (v1.3) --------------------------------
    def canonical_item_name(self, name: str) -> str:
        """Return the canonical EN item name for any casing/spelling of it
        ("Tear of the Goddess" -> "Tear Of The Goddess"); unknown names pass
        through unchanged."""
        if not name:
            return name
        return self.item_norm_to_en.get(strip_accents(name), name)

    def recipe_for(self, name: str) -> list[str] | None:
        """Case-insensitive recipe lookup (fixes the Tear/Hand/Scroll casing
        trap that silently broke recipe matching)."""
        return self.item_en_to_recipe.get(self.canonical_item_name(name))

    def is_shop_unit(self, name: str) -> bool:
        """True only for champions that can actually appear in the shop."""
        return name in self.unit_en_to_cost and name not in NON_SHOP_UNITS

    def canonical_trait_name(self, name: str) -> str:
        return self.trait_norm_to_en.get(normalize_trait_key(name), name)

    def item_name_vi(self, item_en: str) -> str:
        """Return Vietnamese item name from lookup, falling back to EN name."""
        if not item_en:
            return ""
        canon = self.canonical_item_name(item_en)
        return self.item_en_to_vi.get(canon, canon)

    def trait_name_vi(self, trait_en: str) -> str:
        """Return Vietnamese trait name from lookup, falling back to EN name."""
        if not trait_en:
            return ""
        canon = self.canonical_trait_name(trait_en)
        return self.trait_en_to_vi.get(canon, canon)

    @staticmethod
    def augment_rarity_vi(rarity: str) -> str:
        """Translate MetaTFT augment rarity (Silver/Gold/Prismatic) to Vietnamese."""
        key = (rarity or "").strip().lower()
        return {"silver": "Bạc", "gold": "Vàng", "prismatic": "Kim Cương"}.get(key, "")

    def resolve_trait_name(self, raw: str, cutoff: float = 0.68) -> str | None:
        """Resolve an OCR-read trait name (Vietnamese or English) to its
        canonical English trait name, or None when below the fuzzy cutoff."""
        import difflib as _difflib

        key = normalize_trait_key(raw)
        if not key:
            return None
        exact = self.trait_norm_to_en.get(key)
        if exact:
            return exact
        if len(key) < 3 or not self.trait_norm_to_en or cutoff > 1.0:
            return None
        cand = _difflib.get_close_matches(key, list(self.trait_norm_to_en.keys()), n=1, cutoff=cutoff)
        if cand:
            return self.trait_norm_to_en[cand[0]]
        # Real-match OCR repair (13/12/2026): RapidOCR frequently reads accented
        # Vietnamese 'ô/ồ/ổ' as digit '6' (e.g. 'Đồ Tể' -> 'D6Te', 'Cổ Điển' -> 'C6 Die').
        # Try replacing interior '6'/'0' with 'o' only after exact lookup ('8-Bit' untouched).
        if "6" in key or "0" in key:
            repaired = key.replace("6", "o").replace("0", "o")
            if repaired in self.trait_norm_to_en:
                return self.trait_norm_to_en[repaired]
            cand2 = _difflib.get_close_matches(repaired, list(self.trait_norm_to_en.keys()), n=1, cutoff=cutoff)
            if cand2:
                return self.trait_norm_to_en[cand2[0]]
        return None

    def comp_trait_counts(self, comp: MetaComp) -> dict[str, int]:
        """Count how many units in a MetaComp contribute each trait."""
        counts: dict[str, int] = {}
        for u in comp.units_en:
            for tr in self.unit_en_to_traits.get(u, []):
                counts[tr] = counts.get(tr, 0) + 1
        return counts

    # -- evidence line (v1.3) -------------------------------------------------
    def evidence_stats(self) -> dict[str, Any]:
        return {
            "patch": self.patch,
            "comps": len(self.comps),
            "sample_plays": sum(c.play_count for c in self.comps),
        }

    def evidence_summary(self) -> str:
        """One-line provenance for every advice output, e.g.
        "63 đội hình · patch 19.1c · 1.234.567 ván (MetaTFT, 1 ngày)"."""
        st = self.evidence_stats()
        return (
            f"{st['comps']} đội hình · patch {st['patch'] or '?'} · "
            f"{st['sample_plays']:,} ván (MetaTFT, 1 ngày)"
        )

    # -- comp_details positioning (v1.3) ---------------------------------------
    def parse_comp_details_payload(self, payload: dict[str, Any], comp: MetaComp) -> list[str]:
        """Parse comp_details positioning into a frontline list (EN names).

        Cell numbering (verified live 2026-12-11, comp 430000): cells 1-7 are
        the player's back row (Jhin/Lucian/Mel modal cells 1/5/7), cells 22-28
        the front row (Thresh modal cell 25). A comp unit whose most-frequent
        cell is outside the back row (cell >= 8) counts as frontline, most
        forward first. Defensive: any missing/malformed shape yields [].
        """
        try:
            units_pos = payload["results"]["positioning"]["units"]
        except (KeyError, TypeError):
            return []
        if not isinstance(units_pos, dict):
            return []
        comp_set = set(comp.units_en)
        scored: list[tuple[int, str]] = []
        for api, entry in units_pos.items():
            en = self.api_to_unit_en.get(api)
            if not en or en not in comp_set:
                continue
            # v1.3.1 r5 (P2-1): a non-dict entry, a non-list `positions`,
            # or non-dict / non-numeric-count position elements used to
            # raise AttributeError/TypeError out of .get — the docstring
            # promises any malformed shape yields [], so guard each
            # level here instead of relying on fetch_comp_details'
            # try/except.
            if not isinstance(entry, dict):
                continue
            positions_raw = entry.get("positions") or []
            if not isinstance(positions_raw, list):
                continue
            positions = [p for p in positions_raw if isinstance(p, dict)]
            if not positions:
                continue

            def _count(p: dict[str, Any]) -> int | float:
                c = p.get("count", 0)
                return c if isinstance(c, (int, float)) and not isinstance(c, bool) else 0

            ranked_cells: list[tuple[int | float, int]] = []
            for p_item in positions:
                try:
                    c_num = int(str(p_item.get("cell", "")).replace("cell_", ""))
                except ValueError:
                    continue
                if 1 <= c_num <= 28:
                    ranked_cells.append((_count(p_item), c_num))
            if not ranked_cells:
                continue
            ranked_cells.sort(key=lambda t: (-t[0], t[1]))
            comp.unit_positions[en] = [c_num for _, c_num in ranked_cells[:6]]
            cell = ranked_cells[0][1]
            if cell >= FRONTLINE_MIN_CELL:
                scored.append((cell, en))
        scored.sort(key=lambda t: (-t[0], t[1]))
        return [en for _, en in scored]

    def _load_cache_only(self, key: str) -> Any | None:
        """Read a dataset from the local cache file only — never network.
        Returns the parsed JSON, or None when there is no (readable) file.
        Used by the cache-only comp_details path (P1-7)."""
        path = self._cache_path(key)
        if not os.path.isfile(path):
            return None
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    _VALID_AUGMENT_TIERS: tuple[str, ...] = ("S", "A", "B", "C", "D")
    _AUGMENT_TIER_RANK: dict[str, int] = {"S": 0, "A": 1, "B": 2, "C": 3, "D": 4}

    def index_augment_tiers_payload(
        self,
        global_payload: Any = None,
        comp_payload: Any = None,
    ) -> dict[str, int]:
        """Parse and index MetaTFT `augments_tiers` (global curated S/A/B/C/D)
        and `comp_augment_tiers` (per-comp S/A/B/C/D), joining tiers onto
        `api_to_augment` (Vietnamese + English records) and `MetaComp.augment_tiers`.

        Adapted from:
        - reference-repos/fancy1026_tft-harness/tools/fetch_meta.py:149-171
        - reference-repos-cu/j551n-ncloud_tft-mcp/src/tft_mcp/server.py:2211-2219
        - reference-repos-cu/hungp1601_TFT-Companion/src/components/meta-comps/compDetails.ts:216
        """
        if global_payload is not None:
            self.augment_tiers_global = {}
            self.augment_tiers_meta = {}
            if isinstance(global_payload, dict):
                outer = global_payload.get("content")
                if isinstance(outer, dict):
                    author = outer.get("author")
                    if isinstance(author, dict) and author.get("gameName"):
                        self.augment_tiers_meta["author"] = str(author["gameName"])
                    if outer.get("updated_at"):
                        self.augment_tiers_meta["updated_at"] = str(outer["updated_at"])[:10]
                    inner = outer.get("content")
                    tier_list = inner.get("tierList") if isinstance(inner, dict) else None
                    if isinstance(tier_list, list):
                        for row in tier_list:
                            if not isinstance(row, dict):
                                continue
                            label = str(row.get("label") or "").strip().upper()
                            if label not in self._VALID_AUGMENT_TIERS:
                                continue
                            entries = row.get("content")
                            if not isinstance(entries, list):
                                continue
                            for item in entries:
                                if not isinstance(item, dict):
                                    continue
                                api = str(item.get("id") or "").strip()
                                if not api:
                                    continue
                                # Keep the better tier if an apiName appears twice (fancy1026 pattern).
                                prev = self.augment_tiers_global.get(api)
                                if prev is None or self._AUGMENT_TIER_RANK[label] < self._AUGMENT_TIER_RANK[prev]:
                                    self.augment_tiers_global[api] = label

        if comp_payload is not None:
            self.comp_augment_tiers = {}
            if isinstance(comp_payload, dict):
                results = comp_payload.get("results")
                if isinstance(results, dict):
                    for cid, entry in results.items():
                        if not isinstance(entry, dict):
                            continue
                        augs = entry.get("augments")
                        if not isinstance(augs, list):
                            continue
                        cmap: dict[str, str] = {}
                        for a in augs:
                            if not isinstance(a, dict):
                                continue
                            api = str(a.get("id") or "").strip()
                            t_lbl = str(a.get("tier") or "").strip().upper()
                            if api and t_lbl in self._VALID_AUGMENT_TIERS:
                                prev = cmap.get(api)
                                if prev is None or self._AUGMENT_TIER_RANK[t_lbl] < self._AUGMENT_TIER_RANK[prev]:
                                    cmap[api] = t_lbl
                        if cmap:
                            self.comp_augment_tiers[str(cid)] = cmap

        # Join real S/A/B/C/D tiers onto indexed Vietnamese augment records & comps.
        for api, rec in self.api_to_augment.items():
            t = self.augment_tiers_global.get(api, "")
            if t:
                rec["tier"] = t
            elif "tier" in rec and not self.augment_tiers_global:
                rec.pop("tier", None)
        for comp in self.comps:
            comp.augment_tiers = dict(self.comp_augment_tiers.get(comp.cluster_id, {}))

        return {
            "global_augments": len(self.augment_tiers_global),
            "comp_augments": len(self.comp_augment_tiers),
        }

    def _load_cached_augment_tiers(self) -> dict[str, int]:
        """Load cached `augments_tiers` + `comp_augment_tiers` from disk only (no network)."""
        g_pay = self._load_cache_only("augments_tiers")
        c_pay = self._load_cache_only("comp_augment_tiers")
        if g_pay is None and c_pay is None:
            self.augment_tiers_global = {}
            self.comp_augment_tiers = {}
            self.augment_tiers_meta = {}
            for comp in self.comps:
                comp.augment_tiers = {}
            return {"global_augments": 0, "comp_augments": 0}
        return self.index_augment_tiers_payload(global_payload=g_pay, comp_payload=c_pay)

    def sync_augment_tiers(self, force_refresh: bool = False, timeout: int = 12) -> dict[str, Any]:
        """Download/cache real MetaTFT S/A/B/C/D augment tiers at `--sync` / startup.

        Never called during live match refresh; fails gracefully when offline
        (falls back to cached files or empty maps without raising).
        """
        g_pay = None
        c_pay = None
        err_notes: list[str] = []
        try:
            g_pay = self._load_or_fetch(
                "augments_tiers",
                METATFT_URLS["augments_tiers"],
                force_refresh=force_refresh,
                ttl_seconds=6 * 3600,
                timeout=timeout,
            )
        except Exception as ex:
            g_pay = self._load_cache_only("augments_tiers")
            err_notes.append(f"augments_tiers: {ex}")
        try:
            c_pay = self._load_or_fetch(
                "comp_augment_tiers",
                METATFT_URLS["comp_augment_tiers"],
                force_refresh=force_refresh,
                ttl_seconds=6 * 3600,
                timeout=timeout,
            )
        except Exception as ex:
            c_pay = self._load_cache_only("comp_augment_tiers")
            err_notes.append(f"comp_augment_tiers: {ex}")
        counts = self.index_augment_tiers_payload(global_payload=g_pay, comp_payload=c_pay)
        return {
            **counts,
            "author": self.augment_tiers_meta.get("author", ""),
            "updated_at": self.augment_tiers_meta.get("updated_at", ""),
            "errors": err_notes,
        }

    def augment_tier_for(
        self, api_name: str, comp: MetaComp | None = None
    ) -> tuple[str, str]:
        """Return `(tier_letter, source)` for `api_name` from REAL MetaTFT tier
        endpoints (`'comp'` when matched in `comp_augment_tiers` for `comp`,
        `'global'` when matched in `augments_tiers`, else `('', '')`).
        Never fabricates a tier."""
        if not api_name:
            return "", ""
        if comp is not None:
            comp_map = comp.augment_tiers or self.comp_augment_tiers.get(comp.cluster_id, {})
            if api_name in comp_map:
                return comp_map[api_name], "comp"
        if api_name in self.augment_tiers_global:
            return self.augment_tiers_global[api_name], "global"
        rec = self.api_to_augment.get(api_name)
        if isinstance(rec, dict) and rec.get("tier") in self._VALID_AUGMENT_TIERS:
            return str(rec["tier"]), "global"
        return "", ""

    def fetch_comp_details(
        self, comp: MetaComp, force_refresh: bool = False, allow_network: bool = True,
        timeout: int = 15,
    ) -> list[str]:
        """Best-effort fetch of comp_details positioning for one comp.

        Only called when a comp is matched; cached like the other datasets.
        Any failure (network, bad payload, unknown cluster) returns [] and
        must never break advice.

        P1-7: during play this must be cache-only — pass
        allow_network=False and a missing/expired cache just yields []
        (frontline stays empty, which already degrades gracefully) instead
        of stalling the F9 worker on a live HTTP call with a 15 s timeout.
        Prefetch the details at --sync/startup instead (see
        prefetch_comp_details).
        """
        if comp is None or not comp.cluster_id:
            return []
        key = f"comp_details_{comp.cluster_id}"
        if not allow_network:
            payload = self._load_cache_only(key)
            if payload is None:
                return []
            return self.parse_comp_details_payload(payload, comp)
        url = METATFT_URLS["comp_details"].format(
            cluster_id=comp.cluster_id, cluster_digits=str(comp.cluster_id)[:3]
        )
        try:
            payload = self._load_or_fetch(key, url, force_refresh=force_refresh, timeout=timeout)
            return self.parse_comp_details_payload(payload, comp)
        except Exception:
            return []

    def _has_fresh_cache(self, key: str) -> bool:
        """True when a cache file for `key` exists and is within the store
        TTL (v1.3.1 r3: prefetch needs to know whether a comp's details
        will come from disk or from the network, so the startup line can
        say so honestly instead of claiming a download on every launch)."""
        path = self._cache_path(key)
        if not os.path.isfile(path):
            return False
        return (time.time() - os.path.getmtime(path)) < self.ttl_seconds

    def prefetch_comp_details(self, limit: int = 15) -> PrefetchResult:
        """Best-effort prefetch of comp_details for the top `limit` comps.

        Call at --sync/startup only — never during play (P1-7). Each comp's
        details are cached like the other datasets (12h TTL), so a later
        prefetch is usually a no-op. Returns a PrefetchResult: an int equal
        to how many of the top comps have a non-empty frontline available
        after the prefetch (fetched into cache — the frontline is only
        ASSIGNED to the comp later, cache-only, by enrich_comp_with_details;
        review round P2-4), plus .fetched / .from_cache saying how many of
        them were actually downloaded vs read from a fresh cache file in
        THIS call. Never raises.

        N1: fetched in parallel (5 workers) with a short timeout per
        request and a progress line, so a hanging (blackhole) network stalls
        startup by ~2 rounds of 8 s instead of 15 sequential 15 s timeouts
        (~150 s) with no output. The fetch only warms the cache files;
        frontline assignment happens later via enrich_comp_with_details.
        v1.3.1 (Q6): limit 10 -> 15 (priority list = top meta comps by
        avg_place, already sorted), timeout 5 s -> 8 s (less likely to drop
        on a weak 4G link), and cache writes are atomic + per-key-locked so
        parallel workers cannot tear a file.
        v1.3.1 r3 (P2): the old "Đang tải trước … cho N đội hình" line
        printed on EVERY launch because `pending` only meant "no frontline
        assigned in memory yet" — even when all N cache files were fresh
        and nothing was downloaded. Now the download line prints only for
        the comps that really need the network; the split is on the
        returned PrefetchResult for main.py to print (see PrefetchResult).
        """
        from concurrent.futures import ThreadPoolExecutor

        top = list(self.comps)[: max(0, limit)]
        already = sum(1 for c in top if c.frontline)
        pending = [c for c in top if not c.frontline]
        if not pending:
            return PrefetchResult(already, already=already)
        cached = [c for c in pending if self._has_fresh_cache(f"comp_details_{c.cluster_id}")]
        to_fetch = [c for c in pending if c not in cached]
        if to_fetch:
            print(
                f"[MetaTFT] Đang tải vị trí hàng trước cho {len(to_fetch)} đội hình "
                f"(còn {len(cached)} đọc từ cache)…"
            )
        try:
            with ThreadPoolExecutor(max_workers=5) as pool:
                results = list(pool.map(lambda c: self.fetch_comp_details(c, timeout=8), pending))
        except Exception:
            results = []
        fetched = sum(1 for c, r in zip(pending, results) if r and c in to_fetch)
        from_cache = sum(1 for c, r in zip(pending, results) if r and c in cached)
        return PrefetchResult(already + fetched + from_cache, fetched=fetched, from_cache=from_cache,
                              already=already)

    def enrich_comp_with_details(
        self, comp: MetaComp | None, allow_network: bool = True
    ) -> MetaComp | None:
        """Fill comp.frontline & comp.unit_positions from comp_details (cached; best-effort).

        Pass allow_network=False from the live advice path (P1-7)."""
        if comp is None:
            return None
        if not comp.frontline or not comp.unit_positions:
            fl = self.fetch_comp_details(comp, allow_network=allow_network)
            if not comp.frontline and fl:
                comp.frontline = fl
        return comp

    def fetch_unit_detail(self, unit_api: str, force_refresh: bool = False) -> dict[str, Any] | None:
        """Best-effort fetch of per-unit stats (days=3). Returns the raw
        payload or None on any failure.

        NOT wired into suggest_craftable_bis in v1.3: the aggregate
        unit_items_processed endpoint already drives BiS, and per-unit detail
        would need its own item-stat parsing/mapping before it could improve
        on it. Kept as a small, tested fetch primitive for v1.4.
        """
        if not unit_api:
            return None
        key = f"unit_detail_{unit_api}"
        url = METATFT_URLS["unit_detail"].format(unit_api=unit_api)
        try:
            payload = self._load_or_fetch(key, url, force_refresh=force_refresh)
            return payload if isinstance(payload, dict) else None
        except Exception:
            return None

    def _index_lookup(self, lookup: dict[str, Any]) -> None:
        # Q7: the DA_*/legacy prefix rule is now a priority heuristic, not
        # a silent filter — every deviation from the expected schema is
        # recorded in index_warnings instead of being dropped quietly.
        # v1.3.1 r4 (P2-8): valid JSON with wrong-typed fields (a corrupt-
        # shaped cache, or a MetaTFT schema change) used to crash sync()
        # with AttributeError/TypeError/ValueError out of the .get /
        # strip_accents / float / int calls below. Bad entries are now
        # coerced where safe and skipped with a note where not — never crash.
        self.index_warnings = []
        if not isinstance(lookup, dict):
            self.index_warnings.append(f"lookup không phải object ({type(lookup).__name__}) — bỏ qua.")
            lookup = {}
        self.unit_en_to_variants.clear()
        self.api_to_trait_en.clear()
        self.trait_en_to_vi.clear()
        self.trait_norm_to_en.clear()
        traits_raw = lookup.get("traits", [])
        if not isinstance(traits_raw, list):
            self.index_warnings.append(f"lookup.traits không phải list ({type(traits_raw).__name__}) — bỏ qua.")
            traits_raw = []
        for t in traits_raw:
            if not isinstance(t, dict):
                self.index_warnings.append(f"trait không phải object ({type(t).__name__}) — bỏ qua.")
                continue
            api = t.get("apiName")
            en = t.get("en_name") or t.get("name")
            vi = t.get("name")
            if not isinstance(api, str) or not isinstance(en, str) or not api or not en:
                self.index_warnings.append(f"trait thiếu apiName/en_name chuỗi ({t!r:.80}) — bỏ qua.")
                continue
            self.api_to_trait_en[api] = en
            if isinstance(vi, str) and vi:
                self.trait_en_to_vi.setdefault(en, vi)
            en_key = normalize_trait_key(en)
            if en_key:
                self.trait_norm_to_en.setdefault(en_key, en)
            if isinstance(vi, str) and vi:
                vi_key = normalize_trait_key(vi)
                if vi_key:
                    self.trait_norm_to_en.setdefault(vi_key, en)

        self.api_to_unit_en.clear()
        self.unit_en_to_cost.clear()
        self.unit_en_to_traits.clear()
        self.unit_norm_to_en.clear()
        # Group rows by English name: the lookup carries duplicate rows for the
        # same champion (two Akali 5-cost variants; a legacy TFT19_ Seraphine
        # row shadowing the current DA_ Seraphine row). Priority heuristic
        # (v1.3.1, Q7): when a name has any DA_* row, only DA_* rows count
        # (legacy TFT19_ rows are ignored) and the drop is logged to
        # index_warnings; traits are the UNION across the surviving rows, so
        # Akali keeps [Freestyle, K/DA, True Damage] as *possible* traits and
        # Seraphine keeps [Indie] per Data Dragon 16.24.1. The per-variant
        # trait sets are stored separately (unit_en_to_variants) so trait
        # counting can pick ONE contributing variant instead of the union.
        grouped_units: dict[str, list[dict[str, Any]]] = {}
        units_raw = lookup.get("units", [])
        if not isinstance(units_raw, list):
            self.index_warnings.append(f"lookup.units không phải list ({type(units_raw).__name__}) — bỏ qua.")
            units_raw = []
        for u in units_raw:
            if not isinstance(u, dict):
                self.index_warnings.append(f"unit không phải object ({type(u).__name__}) — bỏ qua.")
                continue
            api = u.get("apiName")
            en = u.get("en_name") or u.get("name")
            if not isinstance(api, str) or not isinstance(en, str) or not api or not en:
                self.index_warnings.append(f"unit thiếu apiName/en_name chuỗi ({u!r:.80}) — bỏ qua.")
                continue
            self.api_to_unit_en[api] = en
            grouped_units.setdefault(en, []).append(u)
        for en, rows in grouped_units.items():
            da_rows = [r for r in rows if str(r.get("apiName", "")).startswith("DA_")]
            legacy_rows = [r for r in rows if not str(r.get("apiName", "")).startswith("DA_")]
            use_rows = da_rows if da_rows else rows
            if da_rows and legacy_rows:
                self.index_warnings.append(
                    f"{en}: bỏ {len(legacy_rows)} dòng legacy (ưu tiên DA_*)."
                )
            elif not da_rows and legacy_rows:
                self.index_warnings.append(
                    f"{en}: chỉ có dòng legacy, dùng tạm — kiểm tra lại sau patch."
                )
            first = use_rows[0]
            # v1.3.1 r5 (P2-8): coerce numeric costs — "3" -> 3, 4.0 -> 4;
            # non-integral floats and bools are dropped with a note.
            cost = _coerce_unit_cost(first.get("cost"))
            if cost is not None:
                self.unit_en_to_cost[en] = cost
            else:
                self.index_warnings.append(f"{en}: cost lạ ({first.get('cost')!r}) — bỏ qua cost.")
            traits: set[str] = set()
            variants: list[list[str]] = []
            for r in use_rows:
                raw_traits = r.get("traitApiNames") or []
                if not isinstance(raw_traits, list):
                    self.index_warnings.append(f"{en}: traitApiNames không phải list — bỏ qua traits dòng này.")
                    raw_traits = []
                row_traits = sorted(
                    {self.api_to_trait_en.get(ta, ta) for ta in raw_traits if isinstance(ta, str)}
                )
                traits.update(row_traits)
                if row_traits and row_traits not in variants:
                    variants.append(row_traits)
            if traits:
                self.unit_en_to_traits[en] = sorted(traits)
            elif cost is not None:
                self.index_warnings.append(f"{en}: không có trait nào trong lookup.")
            if variants:
                self.unit_en_to_variants[en] = variants
            self.unit_norm_to_en[strip_accents(en)] = en
            vi = first.get("name") or en
            if not isinstance(vi, str):
                vi = en
            if vi:
                self.unit_norm_to_en[strip_accents(vi)] = en

        self.api_to_item_en.clear()
        self.item_en_to_vi.clear()
        self.item_en_to_recipe.clear()
        self.component_names_en.clear()
        self.item_norm_to_en.clear()
        raw_items = lookup.get("items", [])
        if not isinstance(raw_items, list):
            self.index_warnings.append(f"lookup.items không phải list ({type(raw_items).__name__}) — bỏ qua.")
            raw_items = []
        for it in raw_items:
            if not isinstance(it, dict):
                self.index_warnings.append(f"item không phải object ({type(it).__name__}) — bỏ qua.")
                continue
            api = it.get("apiName")
            en = it.get("en_name") or it.get("name")
            vi = it.get("name") or en
            if not isinstance(api, str) or not isinstance(en, str) or not api or not en:
                self.index_warnings.append(f"item thiếu apiName/en_name chuỗi ({it!r:.80}) — bỏ qua.")
                continue
            if not isinstance(vi, str):
                vi = en
            self.api_to_item_en[api] = en
            if vi:
                self.item_en_to_vi.setdefault(en, vi)
            self.item_norm_to_en[strip_accents(en)] = en
            if vi:
                self.item_norm_to_en[strip_accents(vi)] = en
            tags_raw = it.get("tags") or []
            # v1.3.1 r5 (P1-2): set(tags_raw) raised TypeError on an
            # unhashable element (e.g. a dict inside the list) — keep
            # only string tags. The container check stays: a bare string
            # like "component" must NOT count (its characters are not tags).
            tags = {t for t in tags_raw if isinstance(t, str)} if isinstance(tags_raw, (list, tuple, set)) else set()
            comp = it.get("composition") or []
            if not isinstance(comp, list):
                comp = []
            if "component" in tags or (not comp and "Basic" in str(it.get("itemTags", ""))):
                self.component_names_en.add(en)

        for it in raw_items:
            if not isinstance(it, dict):
                continue
            en = it.get("en_name") or it.get("name")
            comp = it.get("composition") or []
            if not isinstance(en, str) or not isinstance(comp, list):
                continue
            if en and len(comp) == 2:
                c1 = self.api_to_item_en.get(comp[0]) if isinstance(comp[0], str) else None
                c2 = self.api_to_item_en.get(comp[1]) if isinstance(comp[1], str) else None
                if c1 and c2:
                    self.item_en_to_recipe[en] = [c1, c2]
                    self.component_names_en.add(c1)
                    self.component_names_en.add(c2)

        self.api_to_augment.clear()
        self.augment_norm_vi_to_en.clear()
        self.augment_norm_en_to_en.clear()
        self.augment_by_en_name.clear()
        augments_raw = lookup.get("augments", [])
        if not isinstance(augments_raw, list):
            self.index_warnings.append(f"lookup.augments không phải list ({type(augments_raw).__name__}) — bỏ qua.")
            augments_raw = []
        for aug in augments_raw:
            if not isinstance(aug, dict):
                self.index_warnings.append(f"augment không phải object ({type(aug).__name__}) — bỏ qua.")
                continue
            api = aug.get("apiName")
            en = aug.get("en_name") or aug.get("name")
            vi = aug.get("name") or en
            desc = aug.get("desc") or ""
            if not isinstance(api, str) or not isinstance(en, str) or not api or not en:
                self.index_warnings.append(f"augment thiếu apiName/en_name chuỗi ({aug!r:.80}) — bỏ qua.")
                continue
            if not isinstance(vi, str):
                vi = en
            if not isinstance(desc, str):
                desc = str(desc)
            rarity = aug.get("rarity") or ""
            if not isinstance(rarity, str):
                rarity = ""
            rec = {"apiName": api, "name_en": en, "name_vi": vi, "desc": desc, "rarity": rarity}
            # Several rows share one apiName (e.g. DA_CritQuintessence covers
            # both "Crit Rune" and "Crit Rune+"). Keep the FIRST record per
            # apiName in api_to_augment, but index EVERY name separately so
            # no EN name is dropped.
            if api not in self.api_to_augment:
                self.api_to_augment[api] = rec
            self.augment_by_en_name.setdefault(en, []).append(rec)
            self.augment_norm_vi_to_en.setdefault(strip_accents(vi), rec)
            self.augment_norm_en_to_en.setdefault(strip_accents(en), rec)

    def _index_comps(self, comps_data: dict[str, Any], comps_stats: dict[str, Any]) -> None:
        # v1.3.1 r4 (P2-8): valid-JSON-wrong-type payloads used to crash
        # sync() here (float("abc"), int("x"), .get on a list, .split on an
        # int). Coerce with defaults / skip bad entries with a note, never crash.
        if not isinstance(comps_data, dict):
            self.index_warnings.append(f"comps_data không phải object ({type(comps_data).__name__}) — bỏ qua.")
            comps_data = {}
        if not isinstance(comps_stats, dict):
            self.index_warnings.append(f"comps_stats không phải object ({type(comps_stats).__name__}) — bỏ qua.")
            comps_stats = {}
        rp = comps_stats.get("resolved_patch") or {}
        if isinstance(rp, dict):
            self.patch = f"{rp.get('patch', '')}{rp.get('b_patch_version', '')}"
        _results = comps_data.get("results") if isinstance(comps_data.get("results"), dict) else {}
        _data = _results.get("data") if isinstance(_results.get("data"), dict) else {}
        _details = _data.get("cluster_details")
        details = _details if isinstance(_details, dict) else {}
        parsed: list[MetaComp] = []
        for cid, entry in details.items():
            if not isinstance(entry, dict):
                self.index_warnings.append(f"comp {cid!r} không phải object — bỏ qua.")
                continue
            # v1.3.1 r5 post-review (P2-4, safety): cluster_id flows into
            # the comp_details cache key and URL — live MetaTFT ids are
            # 6-digit strings ("430000"), so reject anything else instead
            # of letting a crafted id walk the cache path / URL.
            if not str(cid).isdigit():
                self.index_warnings.append(f"comp {cid!r}: cluster_id không phải số — bỏ qua.")
                continue
            units_raw = entry.get("units_string")
            raw_units = (
                [u.strip() for u in units_raw.split(",") if u.strip()]
                if isinstance(units_raw, str)
                else []
            )
            units_en = [self.api_to_unit_en.get(u, u) for u in raw_units]
            name_parts = []
            name_raw = entry.get("name")
            if not isinstance(name_raw, list):
                if name_raw is not None:
                    self.index_warnings.append(f"comp {cid!r}: name không phải list — bỏ qua tên.")
                name_raw = []
            core_traits: list[str] = []
            for n in name_raw:
                if not isinstance(n, dict):
                    continue
                raw_n = n.get("name", "")
                if not isinstance(raw_n, str):
                    continue
                if n.get("type") == "trait":
                    tr_en = self.api_to_trait_en.get(raw_n, raw_n)
                    name_parts.append(tr_en)
                    if tr_en not in core_traits:
                        core_traits.append(tr_en)
                else:
                    name_parts.append(self.api_to_unit_en.get(raw_n, raw_n))
            name_string = entry.get("name_string")
            comp_name = (
                " ".join(name_parts)
                if name_parts
                else (name_string if isinstance(name_string, str) and name_string else str(cid))
            )
            levelling_raw = entry.get("levelling")
            levelling = levelling_raw.strip() if isinstance(levelling_raw, str) else ""
            req_hero_aug = bool(
                (isinstance(name_string, str) and "HeroAugment" in name_string)
                or any(isinstance(n, dict) and n.get("type") == "augment" for n in name_raw)
            )
            req_emblems: list[str] = []
            top_item_names = entry.get("top_itemNames") or []
            if isinstance(top_item_names, list):
                for ti in top_item_names:
                    if not isinstance(ti, dict):
                        continue
                    it_api = ti.get("itemNames")
                    pcnt = ti.get("pcnt")
                    try:
                        pcnt_f = float(pcnt) if pcnt is not None else 0.0
                    except (TypeError, ValueError):
                        pcnt_f = 0.0
                    if isinstance(it_api, str) and "Emblem" in it_api and pcnt_f >= 0.50:
                        emb_en = self.api_to_item_en.get(it_api, it_api)
                        if emb_en not in req_emblems:
                            req_emblems.append(emb_en)
            overall = entry.get("overall")
            if not isinstance(overall, dict):
                overall = {}
            try:
                avg = float(overall.get("avg") or 4.5)
            except (TypeError, ValueError):
                self.index_warnings.append(f"comp {cid!r}: avg lạ ({overall.get('avg')!r}) — dùng 4.5.")
                avg = 4.5
            try:
                cnt = int(overall.get("count") or 0)
            except (TypeError, ValueError):
                self.index_warnings.append(f"comp {cid!r}: count lạ ({overall.get('count')!r}) — dùng 0.")
                cnt = 0
            top_augs = []
            # v1.3.1 r3: `top_augments` is [] for all 63 comps on live
            # 19.1c data (verified 2026-12-12, live + shipped cache) —
            # stored verbatim anyway so a future repopulation flows
            # through. Values, when present, are apiNames — the same
            # convention as units_string / name above (e.g. DA_Galio19,
            # DA_Thresh19), mapped through api_to_unit_en / api_to_trait_en.
            top_raw = entry.get("top_augments") or []
            if not isinstance(top_raw, list):
                top_raw = []
            for a in top_raw:
                if isinstance(a, dict) and isinstance(a.get("name"), str) and a["name"]:
                    top_augs.append(a["name"])
                elif isinstance(a, str):
                    top_augs.append(a)
            builds_raw = entry.get("builds") or []
            builds_clean = builds_raw if isinstance(builds_raw, list) else []
            carry_units: list[str] = []
            carry_items: dict[str, list[str]] = {}
            for b in builds_clean:
                if not isinstance(b, dict):
                    continue
                u_api = b.get("unit")
                if not isinstance(u_api, str) or not u_api:
                    continue
                u_en = self.api_to_unit_en.get(u_api, u_api)
                if u_en not in carry_units:
                    carry_units.append(u_en)
                b_items_raw = b.get("buildName") or []
                if isinstance(b_items_raw, list) and u_en not in carry_items:
                    mapped_items: list[str] = []
                    for bi in b_items_raw:
                        if isinstance(bi, str) and bi:
                            ien = self.api_to_item_en.get(bi, bi)
                            if ien and ien not in mapped_items:
                                mapped_items.append(ien)
                    if mapped_items:
                        carry_items[u_en] = mapped_items[:3]
            parsed.append(
                MetaComp(
                    cluster_id=str(cid),
                    name=comp_name,
                    units_en=units_en,
                    avg_place=avg,
                    play_count=cnt,
                    top_augments_api=top_augs,
                    builds=builds_clean,
                    levelling=levelling,
                    required_emblems=req_emblems,
                    requires_hero_augment=req_hero_aug,
                    carry_units=carry_units,
                    carry_items=carry_items,
                    core_traits=core_traits,
                )
            )
        parsed.sort(key=lambda c: (c.avg_place, -c.play_count))
        self.comps = parsed

    def _index_unit_items(self, unit_items: dict[str, Any]) -> None:
        self.unit_bis_items.clear()
        if not isinstance(unit_items, dict):
            self.index_warnings.append(
                f"unit_items không phải object ({type(unit_items).__name__}) — bỏ qua."
            )
            return
        units_raw = unit_items.get("units") or {}
        if not isinstance(units_raw, dict):
            self.index_warnings.append("unit_items.units không phải object — bỏ qua.")
            return
        for api, entry in units_raw.items():
            unit_en = self.api_to_unit_en.get(api)
            if not unit_en or not isinstance(entry, dict):
                continue
            items_en: list[str] = []
            items_raw = entry.get("items") or []
            if not isinstance(items_raw, list):
                # v1.3.1 r5 post-review (P2-6, code): a dict-typed `items`
                # was skipped silently, unlike the note-per-drop pattern
                # elsewhere — note it so a bad row is visible.
                if items_raw:
                    self.index_warnings.append(
                        f"{unit_en}: items không phải list ({type(items_raw).__name__}) — bỏ qua."
                    )
                continue
            for it in items_raw:
                if isinstance(it, dict):
                    # v1.3.1 r5 (P1-3): an unhashable itemName (list/dict)
                    # raised TypeError out of the dict lookup below —
                    # skip non-string names with a note.
                    raw_name = it.get("itemName", "")
                    if not isinstance(raw_name, str):
                        self.index_warnings.append(
                            f"{unit_en}: itemName không phải chuỗi ({raw_name!r:.60}) — bỏ qua."
                        )
                        continue
                    iname = self.api_to_item_en.get(raw_name)
                    if iname and iname not in items_en:
                        items_en.append(iname)
            if items_en:
                self.unit_bis_items[unit_en] = items_en

    def match_best_comp(
        self,
        owned_units_en: list[str],
        active_traits: dict[str, int] | None = None,
    ) -> MetaComp | None:
        """Pick the highest-synergy meta comp for the player's current units
        or, when board/bench units are not read yet, from active traits read
        off the left Trait Panel."""
        if not self.comps:
            return None
        # Non-shop summons (Drum, Golem, ...) never belong to a comp.
        # v1.3.1 r5 post-review (P2-2, code): an unhashable element used
        # to raise TypeError out of `in self.unit_en_to_cost` — drop
        # non-string elements (same junk-tolerance class round 5 fixed
        # everywhere else). A non-list input is treated as empty.
        owned = {u for u in (owned_units_en or []) if isinstance(u, str) and self.is_shop_unit(u)}
        if owned:
            return max(
                self.comps,
                key=lambda c: (len(owned.intersection(c.units_en)), -c.avg_place),
            )
        if isinstance(active_traits, dict) and active_traits:
            norm_traits: dict[str, int] = {}
            for k, v in active_traits.items():
                if not isinstance(k, str) or not isinstance(v, (int, float)) or isinstance(v, bool):
                    continue
                cnt = int(v)
                if cnt <= 0:
                    continue
                canon = self.canonical_trait_name(k)
                norm_traits[canon] = max(norm_traits.get(canon, 0), cnt)
            if norm_traits:
                def _trait_score(c: MetaComp) -> tuple[int, float]:
                    ct = self.comp_trait_counts(c)
                    total = sum(min(cnt, ct.get(tr, 0)) for tr, cnt in norm_traits.items())
                    # Weight active core traits (count >= 2) more strongly than 1-unit splashes.
                    core = sum(min(cnt, ct.get(tr, 0)) for tr, cnt in norm_traits.items() if cnt >= 2)
                    return (core * 2 + total, -c.avg_place)

                best = max(self.comps, key=_trait_score)
                if _trait_score(best)[0] > 0:
                    return best
        return self.comps[0]

    def match_top_comps(
        self,
        owned_units_en: list[str],
        active_traits: dict[str, int] | None = None,
        limit: int = 3,
        hide_conditional: bool = True,
    ) -> list[MetaComp]:
        """Return Top `limit` candidate meta comps ranked by owned units or
        observed left-panel traits (Spec §4.5).

        When `hide_conditional=True` (default in v1.5), comps that require an
        Emblem (>=50% play rate) or Hero Augment are hidden so players are not
        told to force unplayable conditional lines. Falls back to the unfiltered
        list if every comp were conditional.
        """
        if not self.comps or limit <= 0:
            return []
        pool = [c for c in self.comps if not c.is_conditional] if hide_conditional else list(self.comps)
        if not pool:
            pool = list(self.comps)

        owned = {u for u in (owned_units_en or []) if isinstance(u, str) and self.is_shop_unit(u)}
        if owned:
            ranked = sorted(
                pool,
                key=lambda c: (-len(owned.intersection(c.units_en)), c.avg_place, -c.play_count),
            )
            return ranked[:limit]

        if isinstance(active_traits, dict) and active_traits:
            norm_traits: dict[str, int] = {}
            for k, v in active_traits.items():
                if not isinstance(k, str) or not isinstance(v, (int, float)) or isinstance(v, bool):
                    continue
                cnt = int(v)
                if cnt > 0:
                    canon = self.canonical_trait_name(k)
                    norm_traits[canon] = max(norm_traits.get(canon, 0), cnt)
            if norm_traits:
                def _key(c: MetaComp) -> tuple[float, float, int]:
                    ct = self.comp_trait_counts(c)
                    # Balance active synergy against MetaTFT placement strength so
                    # a single random Stage-1 1-unit splash (e.g. Encore 1/2) never
                    # pushes an Avg 5.28 D-tier comp ahead of an Avg 4.22 S-tier comp.
                    active_pts = sum(
                        2.0 * min(cnt, ct.get(tr, 0))
                        for tr, cnt in norm_traits.items()
                        if cnt >= 2
                    )
                    core_bonus = sum(
                        1.0
                        for tr, cnt in norm_traits.items()
                        if cnt >= 2 and tr in c.core_traits
                    )
                    splash_pts = sum(
                        0.35 * min(cnt, ct.get(tr, 0))
                        for tr, cnt in norm_traits.items()
                        if cnt == 1
                    )
                    meta_pts = -(c.avg_place - 4.0) * 3.0
                    combined = active_pts + core_bonus + splash_pts + meta_pts
                    return (-round(combined, 4), c.avg_place, -c.play_count)

                ranked = sorted(pool, key=_key)
                return ranked[:limit]

        return pool[:limit]

    def when_to_pick_hint(self, comp: MetaComp) -> str:
        """Concise data-backed 'khi nào nên chọn' hint for alternative pins
        (strictly from MetaTFT levelling + core traits, never fabricated)."""
        parts: list[str] = []
        if comp.levelling:
            parts.append(comp.levelling)
        if comp.core_traits:
            tr_vi = "/".join(self.trait_name_vi(t) for t in comp.core_traits[:2])
            parts.append(f"chọn khi ra {tr_vi}")
        elif comp.carry_units:
            parts.append(f"chọn khi ra {comp.carry_units[0]}")
        return " · ".join(parts) if parts else f"Avg {comp.avg_place:.2f}"

    def suggest_craftable_bis(
        self, unit_en: str, waiting_components: list[str], held_items: list[str] | None = None
    ) -> list[str]:
        """Return craftable BiS items for `unit_en` given waiting components (MetaTFT order).

        v1.3.1 r5 (P1-4): `held` is kept as a LIST as well as a set —
        two identical held items are two physical items, and the 3-item
        cap counts them. (The old set-only held deduped duplicates, so
        a unit holding the same item twice could be suggested 2 more
        items — 4 physical items in total.) Non-string held/waiting
        elements are dropped (P2-2): they used to raise AttributeError
        out of canonical_item_name -> strip_accents.
        """
        if not isinstance(unit_en, str):
            return []
        # v1.3.1 r5 post-review (P2-4, code): a bare string used to fall
        # through to [] ("none held"), so suggest_craftable_bis("Galio",
        # [...], held_items="Gargoyle Stoneplate") suggested the very item
        # already held. Treat a bare str as a single-element list.
        if isinstance(held_items, str):
            held_items = [held_items]
        if isinstance(waiting_components, str):
            waiting_components = [waiting_components]
        held_raw = held_items if isinstance(held_items, (list, tuple, set)) else []
        held_list = [self.canonical_item_name(h) for h in held_raw if isinstance(h, str)]
        held = set(held_list)
        waiting_raw = waiting_components if isinstance(waiting_components, (list, tuple, set)) else []
        avail = Counter(self.canonical_item_name(c) for c in waiting_raw if isinstance(c, str))
        suggestions: list[str] = []
        for item in self.unit_bis_items.get(unit_en, []):
            if item in held or len(held_list) + len(suggestions) >= 3:
                continue
            recipe = self.item_en_to_recipe.get(item)
            if not recipe:
                continue
            need = Counter(recipe)
            if all(avail[c] >= n for c, n in need.items()):
                for c, n in need.items():
                    avail[c] -= n
                suggestions.append(item)
        return suggestions

    # NOTE (v1.3.1 r3, merge): no augment_tier_hint — MetaTFT exposes NO
    # per-comp augment data (comps_data top_augments is [] for all 63
    # comps, patch 19.1c; comp_details augments is [{aug: ""}]; the
    # /augments page is a global expert tier list, HTML only). The former
    # S/A method and its callers (main.py "tiers" lists, overlay tier
    # rendering) were removed together; choose_augment picks the first
    # recognised slot. Do NOT re-add tier logic without a real source.
    # `comp.top_augments_api` is still parsed verbatim from comps_data
    # (see _index_comps): IF MetaTFT ever repopulates it, the values
    # would be apiNames, but with the list empty no comparison can
    # succeed or fail today.
