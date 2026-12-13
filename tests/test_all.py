#!/usr/bin/env python3
"""End-to-end verification tests for tft-vn-coach (live MetaTFT + offline cache + vision + coach)."""
from __future__ import annotations

import contextlib
import copy
import http.server
import importlib.util
import inspect
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types as _types
import zipfile
from collections import Counter
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import main  # noqa: E402 - round-3 [73]-[75] test advice_for_snapshot / build_coach
from PIL import Image  # noqa: E402
from tft_vn_coach import llm_setup as _llm  # noqa: E402 - v1.3.2 auto-setup LLM
from tft_vn_coach.coach import HybridTFTCoach, _normalise_state  # noqa: E402
from tft_vn_coach.metatft import (  # noqa: E402
    MetaComp,
    MetaTFTStore,
    PrefetchResult,
    USER_AGENT,
    strip_accents,
)
import tft_vn_coach.overlay as _ov  # noqa: E402
from tft_vn_coach.overlay import (  # noqa: E402
    format_advice_text,
    hotkey_failure_warning,
    install_tk_win32_hotkey,
    install_win32_hotkey,
    load_overlay_position,
)
from tft_vn_coach.vision import (  # noqa: E402
    DEFAULT_REGIONS_1920x1080,
    HudSnapshot,
    ScreenVisionReader,
    fuzzy_match_augment,
    fuzzy_match_champion_en,
    parse_pair,
    parse_single_int,
)


# --- Round-3 helpers (merged from tests/test_r3_overlay.py + test_r3_main.py) ---
# Prefixed _r3o_ (overlay/vision) / _r3m_ (main) to avoid colliding with the
# local _FakeRaw/_FakeSCT/_mock_ocr helpers already used inside run_tests().

_R3O_SHOP_NAMES = ["Galio", "Jhin", "Thresh", "Lucian", "Nasus"]


class _R3oStubStore:
    """Minimal store stub: only what fuzzy_match_champion_en needs."""

    def __init__(self, names: list[str] | None = None):
        names = names or _R3O_SHOP_NAMES
        self.unit_norm_to_en = {strip_accents(n): n for n in names}
        self.unit_en_to_cost = {n: i + 1 for i, n in enumerate(names)}
        self._names = set(names)

    def is_shop_unit(self, name: str) -> bool:
        return name in self._names


class _R3oFakeRaw:
    def __init__(self, w, h):
        self.size = (w, h)
        self.rgb = bytes(w * h * 3)


class _R3oFakeSCT:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def grab(self, box):
        return _R3oFakeRaw(box["width"], box["height"])


def _r3o_install_fake_mss() -> object | None:
    """Install the fake mss module; return the previous sys.modules["mss"]
    (None when none was installed) so the caller can restore it. The
    restore must happen at the end of the CHECK that uses the reader
    ([66]/[67]) — not at the end of _r3o_make_reader, because the reader
    needs the fake at capture time, which happens after _make_reader
    returns. See _r3o_restore_fake_mss."""
    _fake_mss = _types.ModuleType("mss")
    _fake_mss.mss = _R3oFakeSCT
    prev = sys.modules.get("mss")
    sys.modules["mss"] = _fake_mss
    return prev


def _r3o_restore_fake_mss(prev: object | None) -> None:
    """Undo _r3o_install_fake_mss: put the previous mss module back, or
    remove the fake entirely when there was none before."""
    if prev is None:
        sys.modules.pop("mss", None)
    else:
        sys.modules["mss"] = prev  # type: ignore[assignment]


def _r3o_shop_regions() -> dict:
    regions = dict(DEFAULT_REGIONS_1920x1080)
    for i in range(1, 6):
        regions[f"shop_{i}"] = [550 + (i - 1) * 201, 1044, 140 + i, 28]
    return regions


def _r3o_mock_ocr_factory(garbage_slot: int | None = None):
    """Mock OCR keyed on the (un-upscaled) crop width, as in run_tests().

    garbage_slot: 1-based shop slot whose OCR returns an unmatchable name.
    """
    _w_gold = DEFAULT_REGIONS_1920x1080["gold"][2]
    _w_level = DEFAULT_REGIONS_1920x1080["level"][2]
    _w_xp = DEFAULT_REGIONS_1920x1080["xp"][2]
    _w_stage = DEFAULT_REGIONS_1920x1080["stage"][2]

    def _mock_ocr(up_img):
        w = up_img.width // 3  # _run_ocr upscales 3x before the mock
        if 141 <= w <= 145:
            slot = w - 140
            if garbage_slot is not None and slot == garbage_slot:
                return "Zzqxj999"
            return _R3O_SHOP_NAMES[w - 141]
        if w == _w_gold:
            return "44"  # gold
        if w == _w_level:
            return "7"  # level
        if w == _w_xp:
            return "20/36"  # xp
        if w == _w_stage:
            return "4-2"  # stage
        return ""

    return _mock_ocr


def _r3o_make_reader(ocr_fn) -> tuple[ScreenVisionReader, object | None]:
    """Build a reader on the fake mss; returns (reader, prev_mss) — the
    caller restores prev_mss with _r3o_restore_fake_mss at the end of its
    check, after the last capture (NOT here: the reader needs the fake at
    capture time)."""
    prev_mss = _r3o_install_fake_mss()
    reader = ScreenVisionReader(
        _R3oStubStore(), regions_path="/nonexistent.json", ocr_fn=ocr_fn, preprocess=False
    )
    reader.regions = _r3o_shop_regions()
    return reader, prev_mss


def _r3m_make_coach() -> HybridTFTCoach:
    """Coach backed by a COPY of the shipped cache (never writes into
    data/cache/). sync(force_refresh=False) refetches when online, else
    falls back to the stale shipped cache with a warning — either way Vi
    is a valid 5-cost shop unit."""
    tmpdir = tempfile.mkdtemp(prefix="r3_main_")
    cache_copy = Path(tmpdir) / "cache"
    shutil.copytree(Path(ROOT) / "data" / "cache", cache_copy)
    store = MetaTFTStore(cache_dir=str(cache_copy), set_num=19)
    store.sync(force_refresh=False)
    return HybridTFTCoach(store, server_url="http://127.0.0.1:9")


def _r3m_snap(gold: int | None) -> HudSnapshot:
    # Reproduced case from the review: stage 4-2, shop=[Vi 5g].
    return HudSnapshot(stage="4-2", level=7, gold=gold, hp=78,
                       shop=[{"name": "Vi", "cost": 5}])


class _R3mFakeMSS:
    def __init__(self, monitors):
        self._monitors = monitors

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @property
    def monitors(self):
        return self._monitors


def _r3m_run_screen_check(monitors: list[dict]) -> str:
    fake = _types.ModuleType("mss")
    fake.mss = lambda: _R3mFakeMSS(monitors)  # noqa: E731
    old = sys.modules.get("mss")
    sys.modules["mss"] = fake
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            main.print_screen_check()
        return buf.getvalue()
    finally:
        if old is None:
            sys.modules.pop("mss", None)
        else:
            sys.modules["mss"] = old


# --- Round-4 helpers (merged from tests/test_r4_coach.py + test_r4_pc.py) ---

def _r4c_empty_plan(**over):
    plan = {"action": "save", "buy": [], "sell": [], "in": [], "out": [],
            "carry": "", "items": {}, "front": []}
    plan.update(over)
    return plan


def _r4c_base_state(**over):
    state = {"stage": "4-2", "level": 7, "xp": 20, "xp_max": 56, "gold": 20,
             "hp": 80, "board_max": 7, "board": [], "bench": [],
             "waiting_items": [], "shop": []}
    state.update(over)
    return state


def _r4p_probe_accepts(output: str) -> bool:
    """Mirror of run.bat :probe_py: exactly 2 tokens, token 1 is 'Python',
    no token 3, version 3.<minor> with a digits-only minor == 12
    (3.13+ rejected: rapidocr-onnxruntime 1.4.4 caps at <3.13).

    NOTE (round-5 P2-5, code): KNOWN DIVERGENCE — the batch `for /f` loop
    in :probe_py keeps the LAST line's tokens, while this mirror reads the
    FIRST line. A multi-line --version output would therefore be judged
    differently by the real run.bat and by this mirror. The case is
    theoretical (no real CPython --version output is multi-line), so the
    digit-only guard below + this note is the proportionate fix; the mirror
    is deliberately NOT changed to last-line."""
    lines = output.splitlines()
    if not lines:
        return False
    toks = lines[0].split()
    if len(toks) != 2:
        return False
    if toks[0] != "Python":
        return False
    ver = toks[1]
    if not ver.startswith("3."):
        return False
    parts = ver.split(".")
    if len(parts) < 2:
        return False
    minor_s = parts[1]
    if not minor_s.isdigit():
        return False
    return int(minor_s) == 12


def _r4p_old_probe_accepts(output: str) -> bool:
    """Pre-fix run.bat logic: tokens=2 only, prefix 3.12/3.13."""
    lines = output.splitlines()
    if not lines:
        return False
    toks = lines[0].split()
    if len(toks) < 2:
        return False
    return toks[1][:4] in ("3.12", "3.13")


def _r4p_select_candidate(outputs: dict) -> str | None:
    """Mirror of the run.bat probe order: py -3.12, python."""
    for cand in ("py -3.12", "python"):
        if _r4p_probe_accepts(outputs.get(cand, "")):
            return cand
    return None


def _r5c_galio_pool(store: MetaTFTStore) -> tuple[list[str], list[str]]:
    """Galio BiS + a rich waiting pool: each of the first 5 craftable BiS
    recipes doubled, so every one of them can craft (consumption can never
    starve a later recipe — total avail per component is 2x the sum of the
    single-recipe needs)."""
    bis = store.unit_bis_items.get("Galio", [])
    craftable = [it for it in bis if store.item_en_to_recipe.get(it)]
    waiting: list[str] = []
    for it in craftable[:5]:
        waiting.extend(store.item_en_to_recipe[it] * 2)
    return craftable, waiting


def _r5c_expect_value_error(fn, *args, **kwargs) -> ValueError:
    try:
        fn(*args, **kwargs)
    except ValueError as exc:
        return exc
    raise AssertionError(f"expected ValueError, accepted: {args} {kwargs}")


def _r5p_install_fake_tkinter():
    """Fake `tkinter` for the Tk worker test: root.after raises once the
    root is destroyed (simulating TclError after destroy), Button records
    its command so the test can invoke trigger() directly."""
    mod = _types.ModuleType("tkinter")
    created: dict = {}

    class _FakeVar:
        def __init__(self, value=""):
            self._v = value

        def set(self, v):
            self._v = v

        def get(self):
            return self._v

    class _FakeWidget:
        def __init__(self, *a, **k):
            if "command" in k:
                created["trigger"] = k["command"]

        def pack(self, *a, **k):
            pass

    class _FakeRoot:
        def __init__(self):
            self.geometry_arg = None
            self.destroyed = False

        def title(self, *a, **k):
            pass

        def attributes(self, *a, **k):
            pass

        def configure(self, *a, **k):
            pass

        def geometry(self, s):
            self.geometry_arg = s

        def bind(self, *a, **k):
            return None

        def mainloop(self):
            pass

        def protocol(self, *a, **k):
            pass

        def destroy(self):
            self.destroyed = True

        def after(self, *a, **k):
            if self.destroyed:
                raise RuntimeError("TclError simulated: can't invoke after destroy")
            return None

    def _Tk(*a, **k):
        r = _FakeRoot()
        created["root"] = r
        return r

    def _StringVar(*a, **k):
        v = _FakeVar(k.get("value", ""))
        created["text_var"] = v
        return v

    mod.Tk = _Tk
    mod.StringVar = _StringVar
    mod.Label = _FakeWidget
    mod.Button = _FakeWidget
    sys.modules["tkinter"] = mod
    return created


def _r5p_round_advice(items):
    return {"mode": "hybrid_llm", "comp": "Test Comp",
            "plan": {"action": "save", "items": items}}


def _r4p_install_fake_tkinter(bind_raises: bool = False):
    """Install a fake `tkinter` module recording geometry + label text."""
    mod = _types.ModuleType("tkinter")
    created: dict = {}

    class _FakeVar:
        def __init__(self, value=""):
            self._v = value

        def set(self, v):
            self._v = v

        def get(self):
            return self._v

    class _FakeWidget:
        def __init__(self, *a, **k):
            pass

        def pack(self, *a, **k):
            pass

    class _FakeRoot:
        def __init__(self):
            self.geometry_arg = None
            self._bind_raises = bind_raises

        def title(self, *a, **k):
            pass

        def attributes(self, *a, **k):
            pass

        def configure(self, *a, **k):
            pass

        def geometry(self, s):
            self.geometry_arg = s

        def bind(self, *a, **k):
            if self._bind_raises:
                raise RuntimeError("bind failed (test double)")
            return None

        def mainloop(self):
            pass

        def protocol(self, *a, **k):
            pass

        def destroy(self):
            pass

        def after(self, *a, **k):
            return None

    def _Tk(*a, **k):
        r = _FakeRoot()
        created["root"] = r
        return r

    def _StringVar(*a, **k):
        v = _FakeVar(k.get("value", ""))
        created["text_var"] = v
        return v

    mod.Tk = _Tk
    mod.StringVar = _StringVar
    mod.Label = _FakeWidget
    mod.Button = _FakeWidget
    sys.modules["tkinter"] = mod
    return created


def _r4p_augment_advice(pick):
    return {
        "mode": "augment_pick",
        "stage": "2-1",
        "comp": "Test Comp",
        "comp_avg": 4.0,
        "augments": [{"name_en": "Aug A"}, {"name_en": "Aug B"}, {"name_en": "Aug C"}],
        "pick": pick,
    }


# --- Round-5 fix (P2-7, code): the [7]/[8] fake-mss fixture state is
# module-level so a mid-suite failure still restores it (see
# _restore_mss_fixture, called at the end of run_tests() and in the
# __main__ try/finally). ---
_MSS_PREV_78 = None
_MSS_FIXTURE_ACTIVE = False


def _restore_mss_fixture() -> None:
    """Restore the sys.modules['mss'] state from before the [7] fixture.

    Idempotent: a second call (end of run_tests() + the __main__
    try/finally) is a no-op once the fixture is no longer active, so it
    can never pop a real mss installed afterwards. Never raises."""
    global _MSS_PREV_78, _MSS_FIXTURE_ACTIVE
    if not _MSS_FIXTURE_ACTIVE:
        return
    if _MSS_PREV_78 is None:
        sys.modules.pop("mss", None)
    else:
        sys.modules["mss"] = _MSS_PREV_78
    _MSS_FIXTURE_ACTIVE = False


TOTAL_TESTS = 206
_REQUIRED_OFFLINE_CACHE: tuple[str, ...] = (
    "set19_comps_data.json",
    "set19_lookup_vi.json",
    "set19_unit_items.json",
)


def _seed_bundled_cache(dest_dir: str) -> None:
    """Copy bundled data/cache JSONs into dest_dir with fresh mtimes for --offline mode.

    Wave 2.3: on a clean unpack before `python main.py --sync`, `data/cache/` is
    absent by packaging design. Print a clear Vietnamese guidance message and
    exit cleanly (code 1, NO traceback) instead of crashing inside MetaTFTStore.
    """
    override = os.environ.get("TFT_COACH_OFFLINE_CACHE_DIR", "").strip()
    src = Path(override) if override else (Path(ROOT) / "data" / "cache")
    missing = [name for name in _REQUIRED_OFFLINE_CACHE if not (src / name).is_file()]
    if missing:
        print(
            f"Thiếu data/cache ({', '.join(missing)}) — chạy `python main.py --sync` trước "
            "khi chạy `tests/test_all.py --offline`.",
            file=sys.stderr,
        )
        sys.exit(1)
    now = time.time()
    for p in src.glob("*.json"):
        dst = Path(dest_dir) / p.name
        shutil.copy2(p, dst)
        os.utime(dst, (now, now))


def run_tests(offline: bool = False) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        # 1. Live MetaTFT sync + schema validation (or bundled cache in --offline mode)
        store = MetaTFTStore(cache_dir=tmpdir, set_num=19)
        if offline:
            _seed_bundled_cache(tmpdir)
            stats = store.sync(force_refresh=False)
            print("[1/206] MetaTFT sync (OFFLINE bundled cache):", stats)
        else:
            stats = store.sync(force_refresh=True)
            print("[1/206] MetaTFT live sync:", stats)
        assert stats["units"] >= 50, stats
        assert stats["recipes"] >= 30, stats
        assert stats["augments"] >= 200, stats
        assert stats["comps"] >= 10, stats

        # 2. Offline cache reload (no network)
        store_cached = MetaTFTStore(cache_dir=tmpdir, set_num=19, ttl_hours=24)
        stats2 = store_cached.sync(force_refresh=False)
        assert stats2 == stats
        print("[2/206] Offline cache reload: OK")

        # 3. Vision parsers: HUD numbers + English TFT VN shop + Vietnamese diacritic-stripped augments
        assert parse_single_int("44g", 0, 999) == 44
        assert parse_single_int("Lv 8", 1, 11) == 8
        assert parse_single_int("101", 0, 100) is None
        assert parse_pair("24/36", 0, 200, 1, 200) == (24, 36)
        assert parse_pair("4-2", 1, 9, 1, 9) == (4, 2)

        # Pick a real SHOP unit & Vietnamese augments from live Set 19 lookup
        # (v1.3: non-shop summons like Golem are excluded from shop matching).
        sample_unit = next(u for u in store.unit_en_to_cost if store.is_shop_unit(u))
        assert fuzzy_match_champion_en(sample_unit, store) == sample_unit
        assert fuzzy_match_champion_en(sample_unit.lower(), store) == sample_unit
        assert fuzzy_match_champion_en("Golem", store) is None

        # Pick a Vietnamese augment containing accents and strip accents to simulate imperfect OCR
        vn_aug = next(
            (r for r in store.api_to_augment.values() if r["name_vi"] != strip_accents(r["name_vi"]) and len(r["name_vi"]) > 6),
            next(iter(store.api_to_augment.values())),
        )
        noisy_ocr_vi = strip_accents(vn_aug["name_vi"])
        matched_aug = fuzzy_match_augment(noisy_ocr_vi, store)
        assert matched_aug is not None and matched_aug["name_en"] == vn_aug["name_en"], (vn_aug, matched_aug)
        print(f"[3/206] Vision parsers OK (unit={sample_unit}, aug='{noisy_ocr_vi}' -> '{matched_aug['name_en']}')")

        # 4. Hybrid Coach: comp matching + prompt format + BiS repair when LLM hallucinates bad item
        top_comp = store.comps[0]
        carry = next((u for u in top_comp.units_en if u in store.unit_bis_items), top_comp.units_en[0])
        bis_list = store.unit_bis_items.get(carry, [])
        # Find a craftable BiS item for carry to test automatic BiS repair
        craftable_bis = next((it for it in bis_list if it in store.item_en_to_recipe), None)
        waiting = list(store.item_en_to_recipe[craftable_bis]) if craftable_bis else []

        state = {
            "stage": "4-2",
            "level": 7,
            "xp": 20,
            "xp_max": 36,
            "gold": 44,
            "hp": 80,
            "board_max": 7,
            "board": [{"name": carry, "stars": 2, "items": []}],
            "bench": [],
            "waiting_items": waiting,
            "shop": [{"name": u, "cost": store.unit_en_to_cost.get(u, 1)} for u in top_comp.units_en[:3]],
        }
        coach = HybridTFTCoach(store)
        matched_comp = store.match_best_comp([carry])
        assert matched_comp is not None

        prompt = coach.render_plan_prompt(state, matched_comp)
        assert "Đội meta:" in prompt and "Vòng 4-2." in prompt

        aug_prompt = coach.render_augment_prompt("3-2", [vn_aug], matched_comp)
        assert vn_aug["name_en"] in aug_prompt

        # Simulate bad LLM plan (buys non-existent champ + suggests uncraftable Radiant item)
        bad_llm_plan = {
            "action": "save",
            "buy": ["FakeChamp999", state["shop"][0]["name"]],
            "sell": [],
            "in": [],
            "out": [],
            "carry": carry,
            "items": {carry: ["Radiant Fake Item"]},
            "front": [carry],
        }
        repaired, warnings = coach.validate_and_enhance_plan(bad_llm_plan, state, matched_comp)
        assert "FakeChamp999" not in repaired["buy"]
        assert state["shop"][0]["name"] in repaired["buy"]
        if craftable_bis:
            assert craftable_bis in repaired["items"].get(carry, []), (craftable_bis, repaired["items"])
        assert len(warnings) >= 2
        print(f"[4/206] Hybrid validator & MetaTFT BiS repair OK (carry={carry}, repaired_bis={repaired['items'].get(carry)})")

        # 5. Offline MetaTFT fallback mode (llama-server offline) + Overlay text formatter
        advice = coach.advise_round(state, use_llm=False)
        assert advice["mode"] == "metatft_fallback"
        hud_text = format_advice_text(advice)
        assert "TFT VN AI Coach" in hud_text and "Đội hình:" in hud_text
        print("[5/206] Offline MetaTFT fallback & Overlay formatter OK")
        print("\n--- SAMPLE OVERLAY OUTPUT ---\n" + hud_text)

        # ---- v1.3 tests (6)-(15) ----
        # (a) OTSU preprocessing on synthetic images (dark-on-light + inverted)
        from PIL import Image, ImageDraw

        from tft_vn_coach.vision import (
            DEFAULT_REGIONS_1920x1080,
            ScreenVisionReader,
            dhash_image,
            format_calibration_table,
            load_regions_reference,
            otsu_threshold,
            preprocess_otsu,
        )

        img = Image.new("L", (100, 40), 255)
        ImageDraw.Draw(img).rectangle([20, 10, 60, 30], fill=0)
        out = preprocess_otsu(img.convert("RGB"))
        _out_px = list(out.get_flattened_data() if hasattr(out, "get_flattened_data") else out.getdata())
        assert out.mode == "L" and set(_out_px) <= {0, 255}
        dark = sum(1 for p in _out_px if p == 0)
        assert 800 <= dark <= 900, dark  # rect area 41x21=861, tolerance for threshold
        inv = Image.new("L", (100, 40), 0)
        ImageDraw.Draw(inv).rectangle([20, 10, 60, 30], fill=255)
        out_inv = preprocess_otsu(inv.convert("RGB"))
        _inv_px = list(out_inv.get_flattened_data() if hasattr(out_inv, "get_flattened_data") else out_inv.getdata())
        assert set(_inv_px) <= {0, 255}
        light = sum(1 for p in _inv_px if p == 255)
        assert 800 <= light <= 900, light
        assert 0 < otsu_threshold(__import__("numpy").array(img)) < 255
        print("[6/206] OTSU preprocessing OK (binary output, text pixels preserved both ways)")

        # (b) threaded shop OCR with a mock ocr_fn + fake mss (single screenshot)
        # (c) dHash skip: same image twice -> second call reuses the shop result
        import sys as _sys
        import types as _types
        # Round-5 fix (P2-7, code): fixture state is module-level so a
        # mid-suite failure still restores it (see _restore_mss_fixture,
        # called at the end of run_tests() and in the __main__ try/finally).
        global _MSS_PREV_78, _MSS_FIXTURE_ACTIVE
        _MSS_PREV_78 = _sys.modules.get("mss")  # round-4 P2-11: restore after [7]/[8]
        _MSS_FIXTURE_ACTIVE = True

        class _FakeRaw:
            def __init__(self, w, h):
                self.size = (w, h)
                self.rgb = bytes(w * h * 3)

        class _FakeSCT:
            instances = 0

            def __init__(self):
                _FakeSCT.instances += 1

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def grab(self, box):
                return _FakeRaw(box["width"], box["height"])

        _fake_mss = _types.ModuleType("mss")
        _fake_mss.mss = _FakeSCT
        _sys.modules["mss"] = _fake_mss
        shop_names = ["Galio", "Jhin", "Thresh", "Lucian", "Nasus"]
        ocr_calls = {"n": 0}

        def _mock_ocr(up_img):
            # Shop crops are 141..145 wide (custom regions below);
            # HUD crops have other widths. Return by width so threaded order
            # cannot shuffle the result.
            ocr_calls["n"] += 1
            w = up_img.width // 3  # _run_ocr upscales 3x before the mock
            if 141 <= w <= 145:
                return shop_names[w - 141]
            if w == DEFAULT_REGIONS_1920x1080["gold"][2]:
                return "44"  # gold
            if w == DEFAULT_REGIONS_1920x1080["level"][2]:
                return "7"  # level
            if w == DEFAULT_REGIONS_1920x1080["xp"][2]:
                return "20/36"  # xp
            if w == DEFAULT_REGIONS_1920x1080["stage"][2]:
                return "4-2"  # stage
            return ""

        regions = dict(DEFAULT_REGIONS_1920x1080)
        for i in range(1, 6):
            regions[f"shop_{i}"] = [550 + (i - 1) * 201, 1044, 140 + i, 28]
        reader = ScreenVisionReader(
            store, regions_path="/nonexistent.json", ocr_fn=_mock_ocr, preprocess=False
        )
        reader.regions = regions
        snap1 = reader.capture_and_read()
        assert _FakeSCT.instances == 1, _FakeSCT.instances  # one screenshot
        assert [s["name"] for s in snap1.shop] == shop_names, snap1.shop
        assert ocr_calls["n"] >= 5
        shop_calls_1 = ocr_calls["n"]
        # Sequential equivalence: same crops read one-by-one give the same shop.
        crops = [Image.new("RGB", (140 + i, 28), (0, 0, 0)) for i in range(1, 6)]
        seq = reader._read_shop_slots(crops)
        assert [s["name"] for s in seq] == shop_names
        # Second identical capture: shop OCR skipped via dHash, HUD still read.
        ocr_calls["n"] = 0
        snap2 = reader.capture_and_read()
        assert [s["name"] for s in snap2.shop] == shop_names
        assert any("dHash" in line for line in snap2.raw_log), snap2.raw_log
        assert ocr_calls["n"] == 8, ocr_calls  # 5 HUD + 3 augment re-read (P2-13: augments are read on 4-2 even with a shop); 0 shop OCR calls
        assert _FakeSCT.instances == 2
        print("[7/206] Threaded shop OCR OK (5 slots, 1 screenshot, == sequential)")
        print("[8/206] dHash keyframe skip OK (2nd capture reused shop, 0 shop OCR calls)")
        # NOTE (round-4 P2-11): the fake mss installed above is load-bearing
        # for later checks ([17], [44], [51], ...) that call
        # capture_and_read() without installing their own fake, so it stays
        # installed for the rest of the suite and is restored at the end of
        # run_tests() (see the restore just before the final print).

        # (d) regions_reference.json validity + coach regions unchanged
        ref = load_regions_reference()
        assert set(ref["regions"]) >= {"shop_1", "gold", "stage", "augment_1"}
        for name, entry in ref["regions"].items():
            assert entry.get("references"), name
            for src, r in entry["references"].items():
                assert r.get("status") in ("agree", "disagree-resolve-by-calibrate"), (name, src)
        for name, rect in DEFAULT_REGIONS_1920x1080.items():
            assert ref["regions"][name].get("coach") == rect, name
        table = format_calibration_table(DEFAULT_REGIONS_1920x1080, ref)
        assert "69" in table or "disagree" in table.lower()
        assert "JinChanChanTool" in table
        print("[9/206] regions_reference.json OK (sources + statuses, coach regions unchanged)")

        # (e) evidence-line formatting
        ev = store.evidence_summary()
        assert store.patch in ev and str(len(store.comps)) in ev, ev
        assert "Nguồn:" in format_advice_text({**advice, "evidence": ev})
        print(f"[10/206] Evidence line OK ({ev})")

        # (f) indexing fixes
        assert store.unit_en_to_traits.get("Seraphine") == ["Indie"], store.unit_en_to_traits.get("Seraphine")
        assert store.unit_en_to_traits.get("Akali") == ["Freestyle", "K/DA", "True Damage"], store.unit_en_to_traits.get("Akali")
        for n in ["Crit Rune", "Feeling Lucky", "Bundle o' Shrooms II", "Gain 21 Gold", "Gain 28 Gold"]:
            assert fuzzy_match_augment(n, store) is not None and fuzzy_match_augment(n, store)["name_en"] == n, n
            assert n in store.augment_by_en_name, n
        # Tear casing trap: mixed-case waiting items still match recipes that
        # use "Tear Of The Goddess" (at least one BiS item must craft).
        assert store.canonical_item_name("Tear of the Goddess") == "Tear Of The Goddess"
        assert store.canonical_item_name("HAND OF JUSTICE") == "Hand Of Justice"
        ok = False
        for u, items in store.unit_bis_items.items():
            for it in items:
                rec = store.item_en_to_recipe.get(it, [])
                if "Tear Of The Goddess" in rec:
                    mixed = [c.lower() for c in rec]
                    if it in store.suggest_craftable_bis(u, mixed):
                        ok = True
                        break
            if ok:
                break
        assert ok, "no BiS item with a Tear recipe crafted from mixed-case components"
        assert store.recipe_for("blue buff") == ["Tear Of The Goddess", "Tear Of The Goddess"]
        for n in ["Drum", "Accordion", "Cello", "Trumpet", "Riff Herald", "Golem", "The Beast Who Devours All Song"]:
            assert not store.is_shop_unit(n), n
        assert all(store.is_shop_unit(u) for c in store.comps for u in c.units_en)
        assert store.canonical_trait_name("BeachPop") == "Beach Pop"
        assert store.canonical_trait_name("KDA") == "K/DA"
        print("[11/206] Indexing fixes OK (Seraphine/Akali/augments/Tear casing/non-shop/traits)")

        # (g) validator gaps
        vstate = {
            "stage": "3-2", "level": 6, "xp": 0, "xp_max": 32, "gold": 3, "hp": 90,
            "board_max": 6,
            "board": [
                {"name": "Galio", "stars": 2, "items": ["Gargoyle Stoneplate", "Warmog's Armor"]},
                {"name": "Jhin", "stars": 2, "items": []},
            ],
            "bench": [{"name": "Thresh", "stars": 1, "items": []}],
            "waiting_items": ["Chain Vest", "Negatron Cloak", "Tear of the Goddess", "Tear of the Goddess",
                            "B.F. Sword", "Giant's Belt"],
            "shop": [{"name": "Lucian", "cost": 4}],
        }
        plan_bad = {
            "action": "roll", "buy": ["Lucian"], "sell": ["Galio"],
            "in": ["Thresh", "FakeChamp"], "out": ["Jhin", "Thresh"],
            "carry": "Lucian", "items": {"Galio": ["Blue Buff", "Sterak's Gage", "Warmog's Armor"],
                                       "Jhin": ["Tear of the Goddess"],
                                       "Thresh": ["Chain Vest", "Gargoyle Stoneplate"]},
            "front": ["Lucian", "Jhin"],
        }
        rep, warns = coach.validate_and_enhance_plan(plan_bad, vstate, matched_comp)
        warn_txt = " | ".join(warns)
        assert "Thresh" in rep["in"] and "FakeChamp" not in rep["in"]  # in membership
        assert "Jhin" in rep["out"] and "Thresh" not in rep["out"]  # out membership
        assert "Lucian" not in rep["front"]  # front must be on board after in/out
        assert rep["action"] == "save", rep["action"]  # roll needs 2g, only 1g left after buy
        assert "Galio" in warn_txt and "Thresh" in warn_txt  # sell warns (Galio on board, not bench)
        assert len(rep["items"].get("Galio", [])) <= 1  # 3-item cap: Galio already holds 2
        assert any("đủ 3 đồ" in w for w in warns)
        assert any("mảnh lẻ" in w for w in warns)  # loose-component diagnostic
        assert any("đã cầm sẵn" in w for w in warns)  # same item held by another unit
        # Missing fields + unknown action + non-dict plan all warn, never crash.
        rep2, warns2 = coach.validate_and_enhance_plan({"action": "explode"}, vstate, matched_comp)
        assert rep2["action"] == "save" and any("thiếu trường" in w for w in warns2)
        rep3, warns3 = coach.validate_and_enhance_plan("not a dict", vstate, matched_comp)
        assert isinstance(rep3, dict) and any("không phải JSON object" in w for w in warns3)
        # Level with 3g -> save; roll with exactly 2g stays roll.
        rep4, _ = coach.validate_and_enhance_plan(
            {"action": "level", "buy": [], "sell": [], "in": [], "out": [], "carry": "", "items": {}, "front": []},
            {**vstate, "gold": 3}, matched_comp)
        assert rep4["action"] == "save"
        rep5, _ = coach.validate_and_enhance_plan(
            {"action": "roll", "buy": [], "sell": [], "in": [], "out": [], "carry": "", "items": {}, "front": []},
            {**vstate, "gold": 2}, matched_comp)
        assert rep5["action"] == "roll"
        # Board_max: 6 board units + 1 in with board_max 6 -> in dropped with warning.
        big_state = {**vstate, "board": vstate["board"] + [
            {"name": f"Board{i}", "stars": 1, "items": []} for i in range(4)],
            "board_max": 6}
        rep6, warns6 = coach.validate_and_enhance_plan(
            {"action": "save", "buy": [], "sell": [], "in": ["Thresh"], "out": [], "carry": "", "items": {}, "front": []},
            big_state, matched_comp)
        assert rep6["in"] == [] and any("vượt tối đa" in w for w in warns6)
        print("[12/206] Validator gaps OK (in/out, board_max, 3-item cap, roll/level gold, diagnostics, warnings)")

        # (h) advice order + fallback discipline + roll cap + augment gate
        # Derive the shop from the comp matched with the FULL owned list
        # (board + bench), so the fallback's target comp is the one tested.
        _bench_h = next(u for u in store.unit_en_to_cost if store.is_shop_unit(u))
        _comp_h = store.match_best_comp(["Galio", _bench_h])
        assert _comp_h is not None
        _shop_h = [u for u in _comp_h.units_en if u != "Galio"][:2]
        assert len(_shop_h) == 2
        fb = coach.advise_round(
            {"stage": "4-2", "level": 7, "xp": 20, "xp_max": 36, "gold": 44, "hp": 78,
             "board_max": 7,
             "board": [{"name": "Galio", "stars": 2, "items": []}],
             "bench": [{"name": _bench_h, "stars": 1, "items": []}],
             "waiting_items": [],
             "shop": [{"name": u, "cost": store.unit_en_to_cost.get(u, 1)} for u in _shop_h]},
            use_llm=False,
        )
        assert fb["plan"]["in"], fb["plan"]  # fallback fields what it buys
        # Sell is exactly the bench units outside the target comp.
        assert fb["plan"]["sell"] == ([_bench_h] if _bench_h not in _comp_h.units_en else []), fb["plan"]
        assert fb["plan"]["action"] == "save"  # board not full -> save, not level
        text = format_advice_text(fb)
        order = ["Bán:", "Mua:", "Ra sân:", "Vào sân:", "Ghép đồ:", "Hàng trước:", "Kinh tế:"]
        idxs = [text.index(o) for o in order if o in text]
        assert idxs == sorted(idxs), text
        # Roll cap: 4th advised roll in the same round downgrades to save.
        coach2 = HybridTFTCoach(store)
        w: list[str] = []
        for _ in range(3):
            p = coach2._apply_roll_cap({"action": "roll"}, "4-2", w)
            assert p["action"] == "roll"
        p = coach2._apply_roll_cap({"action": "roll"}, "4-2", w)
        assert p["action"] == "save" and any("3 lần" in x for x in w)
        assert coach2._apply_roll_cap({"action": "roll"}, "4-3", [])["action"] == "roll"
        # Augment gate.
        recs = [{"apiName": "DA_X", "name_en": "A"}, {"apiName": "DA_Y", "name_en": "B"}, {"apiName": "DA_Z", "name_en": "C"}]
        assert coach2.augment_gate_ok("2-1", recs)
        assert coach2.advise_augment("2-1", recs) is not None
        assert not coach2.augment_gate_ok("2-1", recs)  # once per stage
        assert not coach2.augment_gate_ok("2-2", recs)
        assert not coach2.augment_gate_ok("3-2", recs[:2])
        assert not coach2.augment_gate_ok("3-2", [{"apiName": "", "name_en": "A"}, *recs[1:]])
        print("[13/206] Advice order + fallback + roll cap + augment gate OK")

        # (i) comp_details parsing from a mocked response; endpoint failure -> advice still works
        mock_comp = store.comps[0]
        payload = {"results": {"positioning": {"units": {
            api: {"positions": [{"cell": "cell_25", "count": 100}, {"cell": "cell_26", "count": 50}]}
            for api in [next(a for a, n in store.api_to_unit_en.items() if n == mock_comp.units_en[0])]
        } | {
            next(a for a, n in store.api_to_unit_en.items() if n == mock_comp.units_en[1]): {
                "positions": [{"cell": "cell_7", "count": 100}]}
        }}}}
        frontline = store.parse_comp_details_payload(payload, mock_comp)
        assert frontline == [mock_comp.units_en[0]], (frontline, mock_comp.units_en[:2])
        assert store.parse_comp_details_payload({}, mock_comp) == []
        assert store.parse_comp_details_payload({"results": {}}, mock_comp) == []
        import tft_vn_coach.metatft as _mtft

        _orig_fetch = _mtft._fetch_json

        def _boom(url, timeout=15):
            raise RuntimeError("network down")

        _mtft._fetch_json = _boom
        try:
            # Uncached fake cluster: no cache file exists, so the fetch must
            # fail and degrade to [] (a cached comp would return its file).
            from tft_vn_coach.metatft import MetaComp as _MC

            assert store.fetch_comp_details(_MC("999999", "X", [], 4.5, 0)) == []
            assert store.fetch_unit_detail("DA_Galio19") is None
        finally:
            _mtft._fetch_json = _orig_fetch
        fb2 = coach.advise_round(state, use_llm=False)
        assert fb2["mode"] == "metatft_fallback" and fb2["plan"]
        print("[14/206] comp_details parsing OK (mocked frontline; failure degrades gracefully)")

        # (j) Win32 hotkey module import safety (cross-platform: False on Linux, True on Windows)
        from tft_vn_coach.overlay import install_win32_hotkey, win32_hotkey_supported

        assert win32_hotkey_supported() is (sys.platform == "win32")
        assert install_win32_hotkey(None, "f9", lambda: None) is False
        print(f"[15/206] Win32 hotkey import safety OK (platform={sys.platform}, no crash, fallback path)")

        # ---- fix-round tests (16)-(24): review-3checks-v1.3 P1/P2 regressions ----
        # (k) P1-1 dHash collision: the review's probe sets (Ahri/Mel vs
        # Ashe/Annie/Aatrox/Akali/Galio) must NOT hash-collide, and uniform
        # crops (black/white/grey) must not collide either.
        from PIL import ImageFont

        from tft_vn_coach.vision import dhash_image

        def _render_names(names):
            font = ImageFont.load_default()
            imgs = []
            for n in names:
                img = Image.new("RGB", (130, 26), (255, 255, 255))
                ImageDraw.Draw(img).text((4, 6), n, fill=(0, 0, 0), font=font)
                imgs.append(img)
            return imgs

        set_a = _render_names(["Ahri", "Mel", "Jhin", "Lucian", "Lulu"])
        set_b = _render_names(["Ashe", "Annie", "Aatrox", "Akali", "Galio"])
        hash_a = tuple(dhash_image(i) for i in set_a)
        hash_b = tuple(dhash_image(i) for i in set_b)
        assert hash_a != hash_b, "dHash still collides on the review probe sets"
        assert len(set(hash_a)) > 1 and len(set(hash_b)) > 1
        black = Image.new("RGB", (130, 26), (0, 0, 0))
        white = Image.new("RGB", (130, 26), (255, 255, 255))
        grey = Image.new("RGB", (130, 26), (128, 128, 128))
        assert len({dhash_image(black), dhash_image(white), dhash_image(grey)}) == 3
        assert dhash_image(set_a[0]) == dhash_image(_render_names(["Ahri"])[0])
        print("[16/206] dHash collision regression OK (probe sets differ; uniform crops differ)")

        # (l) P1-2: one slot's OCR failure (and one HUD failure) must not
        # kill the whole capture — the rest of the snapshot survives.
        def _flaky_ocr(up_img):
            if up_img.width // 3 == 142:  # shop_2
                raise RuntimeError("mock OCR boom")
            return _mock_ocr(up_img)

        reader_flaky = ScreenVisionReader(
            store, regions_path="/nonexistent.json", ocr_fn=_flaky_ocr, preprocess=False
        )
        reader_flaky.regions = regions
        snap_flaky = reader_flaky.capture_and_read()
        assert [s["name"] for s in snap_flaky.shop] == ["Galio", "Thresh", "Lucian", "Nasus"], snap_flaky.shop
        assert snap_flaky.gold == 44 and snap_flaky.level == 7
        assert any("shop_2" in line and "OCR lỗi" in line for line in snap_flaky.raw_log), snap_flaky.raw_log

        def _gold_boom(up_img):
            if up_img.width // 3 == 65:  # gold
                raise RuntimeError("gold OCR boom")
            return _mock_ocr(up_img)

        reader_gold = ScreenVisionReader(
            store, regions_path="/nonexistent.json", ocr_fn=_gold_boom, preprocess=False
        )
        reader_gold.regions = regions
        snap_gold = reader_gold.capture_and_read()
        assert snap_gold.gold is None and snap_gold.level == 7 and len(snap_gold.shop) == 5
        assert any("gold" in line and "OCR lỗi" in line for line in snap_gold.raw_log)
        print("[17/206] Per-slot / per-region OCR failure OK (snapshot survives, error logged)")

        # (m) P1-3/P1-4: {} / missing-name / gold=None states must not raise.
        coach3 = HybridTFTCoach(store)
        for bad_state in (
            {},
            {"shop": [{}]},
            {"board": [{"stars": 2}]},
            {"gold": None},
            {"gold": None, "shop": [{}], "board": [{"stars": 1}], "bench": [{}]},
        ):
            adv_bad = coach3.advise_round(bad_state, use_llm=False)
            assert adv_bad["mode"] == "metatft_fallback" and adv_bad["plan"], bad_state
        rep_none, _ = coach3.validate_and_enhance_plan(
            {"action": "save", "buy": [], "sell": [], "in": [], "out": [],
             "carry": "", "items": {}, "front": []},
            {"gold": None, "shop": [{}], "board": [{"stars": 2}]},
            matched_comp,
        )
        assert isinstance(rep_none, dict)
        assert "Vòng ?" in coach3.render_plan_prompt({}, None)
        print("[18/206] State normalisation OK ({}, shop [{}], board unit w/o name, gold=None)")

        # (n) P1-5 augment wiring + P2-11 OCR status line, via the real
        # advice_for_snapshot path (mocked snapshot, not just the gate).
        from main import advice_for_snapshot

        from tft_vn_coach.vision import HudSnapshot

        aug_recs = list(store.api_to_augment.values())[:3]
        assert len(aug_recs) == 3 and all(r.get("apiName") for r in aug_recs)
        snap_aug = HudSnapshot(
            stage="2-1", gold=10, level=4, shop=[],
            augments=aug_recs, raw_log=["Shop đọc được 0/5 ô"],
        )
        coach4 = HybridTFTCoach(store, server_url="http://127.0.0.1:9")
        adv_aug = advice_for_snapshot(coach4, snap_aug)
        assert adv_aug["mode"] == "augment_pick", adv_aug
        # Wave 2.1: no blind pick when no Tier-1 evidence matches (pick is None or matched slot).
        assert adv_aug["pick"] is None or adv_aug["pick"] in (1, 2, 3)
        assert adv_aug["ocr_status"] == "Shop đọc được 0/5 ô"
        text_aug = format_advice_text(adv_aug)
        assert "Chọn lõi" in text_aug and "OCR:" in text_aug, text_aug
        if adv_aug["pick"] is None:
            assert "Gợi ý chọn:" not in text_aug and "Bấm F8" in text_aug or "bấm F8" in text_aug, text_aug
        else:
            assert "Gợi ý chọn:" in text_aug, text_aug
        # Once per stage: a second F9 in the same stage falls back to round advice.
        assert advice_for_snapshot(coach4, snap_aug)["mode"] == "metatft_fallback"
        snap_noaug = HudSnapshot(stage="2-2", gold=10, level=4, shop=[], augments=aug_recs)
        assert advice_for_snapshot(HybridTFTCoach(store, server_url="http://127.0.0.1:9"), snap_noaug)["mode"] == "metatft_fallback"
        print("[19/206] Augment wiring + OCR status line OK (augment_pick shown, once/stage)")

        # (o) P1-6: no cache + no network -> main() exits non-zero with a
        # clear message; cache + no network -> --demo still works offline.
        import tft_vn_coach.metatft as _mtft

        _orig_fetch = _mtft._fetch_json
        _mtft._fetch_json = _boom
        _orig_argv, _orig_cwd = sys.argv, os.getcwd()
        try:
            import main as _main_mod

            from main import main as _main

            # v1.3.1 review round (P2-6): cache/config paths resolve against
            # main.py's directory, not the CWD, so "no cache" is simulated
            # by pointing main.CACHE_DIR at an empty dir (chdir alone no
            # longer moves the cache).
            _orig_cache_dir = _main_mod.CACHE_DIR
            with tempfile.TemporaryDirectory() as empty_dir:
                _main_mod.CACHE_DIR = Path(empty_dir)
                sys.argv = ["main.py", "--demo"]
                try:
                    _main()
                    raise AssertionError("expected SystemExit(1) with no cache + no network")
                except SystemExit as ex:
                    assert ex.code == 1, ex.code
            with tempfile.TemporaryDirectory() as cache_dir:
                import shutil

                os.makedirs(os.path.join(cache_dir, "data", "cache"))
                for name in os.listdir(tmpdir):
                    shutil.copy(os.path.join(tmpdir, name), os.path.join(cache_dir, "data", "cache", name))
                _main_mod.CACHE_DIR = Path(cache_dir) / "data" / "cache"
                sys.argv = ["main.py", "--demo"]
                _main()  # must not raise offline when a cache exists
            _main_mod.CACHE_DIR = _orig_cache_dir
        finally:
            _mtft._fetch_json = _orig_fetch
            sys.argv = _orig_argv
            os.chdir(_orig_cwd)
        print("[20/206] Offline first-run OK (no cache -> exit 1; cache -> demo works offline)")

        # (p) P1-7: comp_details is cache-only during play. Fetch one comp's
        # details live, then with the network down the cached read must
        # return the same frontline and advise_round must not touch the net.
        top = None
        for cand in store.comps[:5]:
            fl = store.fetch_comp_details(cand)
            if fl:
                top = cand
                break
        assert top is not None, "no comp with live comp_details in top 5"
        assert os.path.isfile(store._cache_path(f"comp_details_{top.cluster_id}"))
        fl_live = store.fetch_comp_details(top)
        _mtft._fetch_json = _boom
        try:
            assert store.fetch_comp_details(top, allow_network=False) == fl_live
            from tft_vn_coach.metatft import MetaComp as _MC2

            assert store.fetch_comp_details(_MC2("999999", "X", [], 4.5, 0), allow_network=False) == []
            adv_nc = coach.advise_round(state, use_llm=False)
            assert adv_nc["mode"] == "metatft_fallback" and adv_nc["plan"]
            assert store.prefetch_comp_details(limit=3) >= 0  # never raises offline
        finally:
            _mtft._fetch_json = _orig_fetch
        print(f"[21/206] Cache-only comp_details OK (frontline from cache: {fl_live})")

        # (q) P1-9 Tk F9 binding (fake root) + P2-10 run_overlay falls back
        # to Tk on ANY PySide6 exception, not just ImportError.
        from tft_vn_coach.overlay import _bind_tk_hotkey, run_overlay
        import tft_vn_coach.overlay as _ov

        class _FakeRoot:
            def __init__(self):
                self.bindings = {}

            def bind(self, seq, cb):
                self.bindings[seq] = cb
                return None

        fake_root, fired = _FakeRoot(), []
        assert _bind_tk_hotkey(fake_root, "f9", lambda: fired.append(1)) is True
        assert "<F9>" in fake_root.bindings
        fake_root.bindings["<F9>"](None)
        assert fired == [1]
        _orig_qt, _orig_tk = _ov._run_pyside6_overlay, _ov._run_tk_overlay
        tk_called: list[int] = []

        def _raise_qt(*a, **k):
            raise RuntimeError("Qt platform plugin missing")

        _ov._run_pyside6_overlay = _raise_qt  # type: ignore
        _ov._run_tk_overlay = lambda *a, **k: tk_called.append(1)  # type: ignore
        try:
            run_overlay(lambda: {}, hotkey="f9")
            assert tk_called == [1]
        finally:
            _ov._run_pyside6_overlay = _orig_qt
            _ov._run_tk_overlay = _orig_tk
        print("[22/206] Tk F9 binding + overlay Exception fallback OK")

        # (r) P2-3: malformed config_regions.json -> defaults + .bad backup.
        with tempfile.TemporaryDirectory() as cfgdir:
            bad_path = os.path.join(cfgdir, "config_regions.json")
            with open(bad_path, "w", encoding="utf-8") as f:
                f.write("{not json")
            r_bad = ScreenVisionReader(store, regions_path=bad_path)
            assert r_bad.regions == DEFAULT_REGIONS_1920x1080
            assert os.path.isfile(bad_path + ".bad")
            with open(bad_path, "w", encoding="utf-8") as f:
                f.write("[1, 2, 3]")
            r_list = ScreenVisionReader(store, regions_path=bad_path)
            assert r_list.regions == DEFAULT_REGIONS_1920x1080
            assert os.path.isfile(bad_path + ".bad")
        print("[23/206] Malformed config_regions.json fallback OK (defaults + .bad backup)")

        # (s) P2-1/P2-2/P2-7/P2-4/P2-9/P2-8.
        ref2 = load_regions_reference()
        for name in ("shop_1", "shop_2", "shop_3", "shop_4", "shop_5", "gold", "stage"):
            bot = next(v for k, v in ref2["regions"][name]["references"].items() if k.startswith("TFT-OCR-BOT"))
            assert bot.get("source") and "screen_coords.py" in bot["source"] and "c3c8a7e" in bot["source"], (name, bot)
        assert ref2["regions"]["shop_1"]["references"]["TFT-OCR-BOT (jfd02, GPL-3.0, Set 11, old client era)"]["rect"] == [484, 1044, 117, 19]
        for name in ("augment_1", "augment_2", "augment_3"):
            assert ref2["regions"][name]["references"]["TFT-OCR-BOT"]["rect"] is not None
            assert ref2["regions"][name]["references"]["ndh0408 fractional ROI"]["rect"] is None
        assert ref2["regions"]["augment_1"]["references"]["TFT-OCR-BOT"]["rect"] == [417, 552, 270, 30]
        table2 = format_calibration_table(DEFAULT_REGIONS_1920x1080, ref2)
        assert "ứng viên thử" in table2 and "[553, 1040, 120, 30]" in table2, table2
        # P2-4: invalid carry is cleared (warning kept).
        rep_c, warns_c = coach.validate_and_enhance_plan(
            {"action": "save", "buy": [], "sell": [], "in": [], "out": [],
             "carry": "Lucian", "items": {}, "front": []},
            vstate, matched_comp)
        assert rep_c["carry"] == "" and any("Carry Lucian" in w for w in warns_c), (rep_c, warns_c)
        # P2-9: board full of target-comp units + another target unit in the
        # shop -> bought-to-bench note, not a silent buy with in: [].
        big_comp = None
        for cand in sorted(store.comps, key=lambda c: -len(c.units_en)):
            if len(cand.units_en) >= 8 and store.match_best_comp(cand.units_en[:7]) is cand:
                big_comp = cand
                break
        assert big_comp is not None
        fb_full = coach.advise_round(
            {"stage": "4-2", "level": 7, "xp": 20, "xp_max": 36, "gold": 44, "hp": 78,
             "board_max": 7,
             "board": [{"name": u, "stars": 2, "items": []} for u in big_comp.units_en[:7]],
             "bench": [], "waiting_items": [],
             "shop": [{"name": big_comp.units_en[7], "cost": 1}]},
            use_llm=False,
        )
        assert fb_full["plan"]["buy"] and fb_full["plan"]["in"] == []
        assert any("chờ lên 2★" in w for w in fb_full["warnings"]), fb_full["warnings"]
        # P2-8: a patch change refetches the lookup too (count live fetches).
        calls = {"lookup": 0}
        _orig_fetch2 = _mtft._fetch_json

        def _counting_fetch(url, timeout=15):
            if "lookups" in url:
                calls["lookup"] += 1
            return _orig_fetch2(url, timeout=timeout)

        with open(store._cache_meta_path(), "w", encoding="utf-8") as f:
            json.dump({"patch": "19.0FAKE", "saved_at": 0}, f)
        _mtft._fetch_json = _counting_fetch
        try:
            store2 = MetaTFTStore(cache_dir=tmpdir, set_num=19)
            store2.sync(force_refresh=False)
            assert calls["lookup"] >= 1, calls
        finally:
            _mtft._fetch_json = _orig_fetch2
        print("[24/206] Reference sourcing + calibrate candidates + carry clear + bench-buy note + patch lookup refetch OK")

        # ---- v1.3.1 tests (25)-(38) ----
        # [25] Q1: SYSTEM_DECISION is the verbatim trained string; ask_llm
        # sends it by default and honours the A-B override (mocked POST).
        from tft_vn_coach.coach import REWORD_DECISION, SYSTEM_DECISION
        import tft_vn_coach.coach as _coach_mod

        assert SYSTEM_DECISION == (
            "Bạn là huấn luyện viên TFT Set 19 cấp Thách Đấu, điều khiển tool "
            "tự chơi. Đọc trạng thái và chỉ trả lời đúng một object JSON theo "
            "yêu cầu."
        )
        assert REWORD_DECISION != SYSTEM_DECISION and "không điều khiển game" in REWORD_DECISION
        _orig_post = _coach_mod.requests.post
        sent: list[dict] = []

        class _FakeResp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"choices": [{"message": {"content": '{"action": "save", "buy": [], "sell": [], "in": [], "out": [], "carry": "", "items": {}, "front": []}'}}]}

        def _fake_post(url, json=None, **kw):
            sent.append(json)
            return _FakeResp()

        _coach_mod.requests.post = _fake_post  # type: ignore
        try:
            plan_d, err_d = coach.ask_llm("test prompt")
            assert plan_d is not None and err_d is None
            assert sent[-1]["messages"][0]["content"] == SYSTEM_DECISION
            plan_r, _ = coach.ask_llm("test prompt", system_prompt="CUSTOM")
            assert sent[-1]["messages"][0]["content"] == "CUSTOM"
        finally:
            _coach_mod.requests.post = _orig_post
        print("[25/206] SYSTEM_DECISION verbatim OK (default + A-B override)")

        # [26] Q1: A-B harness metrics with a deterministic fake LLM.
        from tft_vn_coach.ab_test import load_seed_states, run_ab

        seed = load_seed_states()
        assert len(seed) == 60
        fake_good = {
            "action": "save", "buy": [], "sell": [], "in": [], "out": [],
            "carry": "", "items": {}, "front": [],
        }

        def _fake_ask(prompt, system_prompt):
            if system_prompt == SYSTEM_DECISION:
                return dict(fake_good), None
            return None, "mock llm silent"

        rep_ab = run_ab(coach, seed[:6], ask_fn=_fake_ask)
        assert rep_ab["per_variant"]["verbatim"]["json_valid_rate"] == 1.0
        assert rep_ab["per_variant"]["reword"]["fallback_rate"] == 1.0
        assert rep_ab["agreement"]["n_both"] == 0
        rep_ab2 = run_ab(coach, seed[:6], ask_fn=lambda p, s: (dict(fake_good), None))
        assert rep_ab2["agreement"]["action"] == 1.0
        assert rep_ab2["agreement"]["buy_set"] == 1.0
        assert rep_ab2["agreement"]["items"] == 1.0
        print("[26/206] A-B harness OK (rates + agreement on fake LLM)")

        # [27] Q4-a: cumulative gold budget — sell income funds buys; overspend downgrades.
        five = [u for u, c in store.unit_en_to_cost.items() if c == 5 and store.is_shop_unit(u)][:2]
        three = next(u for u, c in store.unit_en_to_cost.items() if c == 3 and store.is_shop_unit(u))
        assert len(five) == 2
        assert coach._sell_value({"name": three, "stars": 1}) == 3
        assert coach._sell_value({"name": three, "stars": 2}) == 8
        assert coach._sell_value({"name": three, "stars": 3}) == 26
        bud_state = {
            "stage": "4-2", "level": 7, "xp": 20, "xp_max": 56, "gold": 5, "hp": 80,
            "board_max": 7, "board": [], "bench": [{"name": three, "stars": 2, "items": []}],
            "waiting_items": [],
            "shop": [{"name": five[0], "cost": 5}, {"name": five[1], "cost": 5}],
        }
        rep_bud, warns_bud = coach.validate_and_enhance_plan(
            {"action": "level", "buy": [five[0], five[1]], "sell": [three],
             "in": [], "out": [], "carry": "", "items": {}, "front": []},
            bud_state, matched_comp)
        assert rep_bud["buy"] == [five[0], five[1]], rep_bud  # 5g + 8g sell income funds both
        assert rep_bud["sell"] == [three]
        assert rep_bud["action"] == "save"  # 13 - 10 = 3g left, level needs 4g
        rep_over, warns_over = coach.validate_and_enhance_plan(
            {"action": "save", "buy": [five[0], five[1]], "sell": [],
             "in": [], "out": [], "carry": "", "items": {}, "front": []},
            {**bud_state, "gold": 3, "bench": []}, matched_comp)
        assert rep_over["buy"] == [] and any("cần 5v" in w for w in warns_over)
        print("[27/206] Cumulative gold budget OK (sell income + overspend downgrade)")

        # [28] Q4-b/c/d: stepwise sim — bench overflow, combine frees a slot, sell/in conflict, in just-bought.
        one_cost = [u for u, c in store.unit_en_to_cost.items() if c == 1 and store.is_shop_unit(u)]
        assert len(one_cost) >= 9
        bench9 = [{"name": u, "stars": 1, "items": []} for u in one_cost[:9]]
        full_state = {
            "stage": "4-2", "level": 7, "xp": 0, "xp_max": 56, "gold": 10, "hp": 80,
            "board_max": 7, "board": [], "bench": bench9, "waiting_items": [],
            "shop": [{"name": one_cost[9], "cost": 1}],
        }
        rep_full, warns_full = coach.validate_and_enhance_plan(
            {"action": "save", "buy": [one_cost[9]], "sell": [],
             "in": [], "out": [], "carry": "", "items": {}, "front": []},
            full_state, matched_comp)
        assert rep_full["buy"] == [] and any("hàng chờ đầy" in w for w in warns_full)
        comb_state = {
            **full_state,
            "bench": [{"name": one_cost[0], "stars": 1, "items": []},
                      {"name": one_cost[0], "stars": 1, "items": []}]
                     + [{"name": u, "stars": 1, "items": []} for u in one_cost[1:7]],
            "shop": [{"name": one_cost[0], "cost": 1}],
        }
        rep_comb, warns_comb = coach.validate_and_enhance_plan(
            {"action": "save", "buy": [one_cost[0]], "sell": [],
             "in": [], "out": [], "carry": "", "items": {}, "front": []},
            comb_state, matched_comp)
        assert rep_comb["buy"] == [one_cost[0]], (rep_comb, warns_comb)  # 3rd copy combines 1* -> 2*
        rep_conf, warns_conf = coach.validate_and_enhance_plan(
            {"action": "save", "buy": [], "sell": [one_cost[0]], "in": [one_cost[0]],
             "out": [], "carry": "", "items": {}, "front": []},
            {**full_state, "bench": [{"name": one_cost[0], "stars": 1, "items": []}]},
            matched_comp)
        assert rep_conf["sell"] == [] and rep_conf["in"] == [one_cost[0]]
        assert any("ưu tiên vào sân" in w for w in warns_conf)
        rep_jb, _ = coach.validate_and_enhance_plan(
            {"action": "save", "buy": [one_cost[9]], "sell": [], "in": [one_cost[9]],
             "out": [], "carry": "", "items": {}, "front": []},
            {**full_state, "bench": []}, matched_comp)
        assert rep_jb["buy"] == [one_cost[9]] and rep_jb["in"] == [one_cost[9]]
        print("[28/206] Stepwise sim OK (bench overflow + combine + sell/in conflict + in just-bought)")

        # [29] Q6: atomic cache writes — 8 parallel writers, same key: file
        # stays valid JSON, no .tmp leftovers.
        import threading as _th

        with tempfile.TemporaryDirectory() as race_dir:
            store_race = MetaTFTStore(cache_dir=race_dir, set_num=19)

            def _race_fetch(url, timeout=15):
                import time as _t

                _t.sleep(0.01)
                return {"v": 1}

            _mtft._fetch_json = _race_fetch
            errs: list = []

            def _race_write():
                try:
                    store_race._load_or_fetch("race_key", "http://x/y", force_refresh=True)
                except Exception as ex:  # noqa: BLE001
                    errs.append(ex)

            try:
                threads = [_th.Thread(target=_race_write) for _ in range(8)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
            finally:
                _mtft._fetch_json = _orig_fetch
            assert not errs, errs
            with open(os.path.join(race_dir, "set19_race_key.json"), encoding="utf-8") as f:
                assert json.load(f) == {"v": 1}
            assert not [n for n in os.listdir(race_dir) if ".tmp." in n], os.listdir(race_dir)
        print("[29/206] Atomic cache writes OK (parallel same-key writes, no torn files)")

        # [30] Q6: prefetch priority list (top 15) + 8 s timeout.
        for name in os.listdir(tmpdir):
            if name.startswith("set19_comp_details_"):
                os.remove(os.path.join(tmpdir, name))
        store_fresh = MetaTFTStore(cache_dir=tmpdir, set_num=19)
        store_fresh.sync(force_refresh=False)
        pre_calls: list = []

        def _details_fetch(url, timeout=15):
            pre_calls.append((url, timeout))
            return {"results": {"positioning": {"units": {}}}}

        _mtft._fetch_json = _details_fetch
        try:
            n_pre = store_fresh.prefetch_comp_details()
            assert n_pre == 0  # empty positioning payload -> no frontline
        finally:
            _mtft._fetch_json = _orig_fetch
        detail_calls = [(u, t) for u, t in pre_calls if "comp_details" in u]
        assert len(detail_calls) == 15, len(detail_calls)
        assert all(t == 8 for _, t in detail_calls), detail_calls
        assert not [n for n in os.listdir(tmpdir) if ".tmp." in n]
        print("[30/206] Prefetch OK (top 15, timeout 8s, atomic writes)")

        # [31] Q7: Akali — possible traits (union) vs contributing traits (one variant).
        variants = store.unit_en_to_variants.get("Akali")
        assert variants and len(variants) == 2, variants
        assert sorted(sum(variants, [])) == sorted(store.unit_en_to_traits["Akali"])
        assert store.unit_en_to_traits["Akali"] == ["Freestyle", "K/DA", "True Damage"]
        assert store.contributing_traits("Akali") in variants
        v0, v1 = variants
        assert store.contributing_traits("Akali", comp_traits=v0) == v0
        assert store.contributing_traits("Akali", comp_traits=v1) == v1
        akali_traits = coach.compute_traits([{"name": "Akali", "stars": 1, "items": []}], None)
        assert set(akali_traits) == set(v0), akali_traits  # never all 3 at once
        print(f"[31/206] Akali traits OK (variants {variants}, contributing = one variant)")

        # [32] Q7: index warnings + sync count assertion.
        assert any("Seraphine" in w and "legacy" in w for w in store.index_warnings)
        assert store.validate_index_counts() == []
        tiny = {"traits": [{"apiName": "T1", "en_name": "Trait1"}],
                "units": [{"apiName": "DA_X", "en_name": "X", "cost": 1, "traitApiNames": ["T1"]}],
                "items": [], "augments": []}
        s_tiny = MetaTFTStore(cache_dir=tmpdir, set_num=19)
        s_tiny._index_lookup(tiny)
        probs = s_tiny.validate_index_counts()
        assert any("units" in p for p in probs) and any("augments" in p for p in probs), probs
        print("[32/206] Index warnings + count assertion OK")

        # [33] Q8: augment partial fallback — 2/3 recognised -> pick among
        # the known two with the label; 1/3 -> general round advice.
        from main import advice_for_snapshot

        from tft_vn_coach.vision import HudSnapshot

        recs2 = list(store.api_to_augment.values())[:2]
        ph = {"apiName": "", "name_en": "?", "name_vi": "?", "desc": ""}
        snap2 = HudSnapshot(stage="3-2", gold=10, level=5, shop=[],
                            augments=[recs2[0], ph, recs2[1]], raw_log=[])
        coach_p = HybridTFTCoach(store, server_url="http://127.0.0.1:9")
        adv2 = advice_for_snapshot(coach_p, snap2)
        assert adv2["mode"] == "augment_pick", adv2
        assert any("2/3" in w for w in adv2["warnings"]), adv2["warnings"]
        assert (adv2["pick"] is None or adv2["pick"] in (1, 3)) and adv2["augments"][1]["name_en"] == "?"
        assert advice_for_snapshot(coach_p, snap2)["mode"] == "metatft_fallback"  # once per stage
        snap1 = HudSnapshot(stage="3-2", gold=10, level=5, shop=[],
                            augments=[recs2[0], ph, ph], raw_log=[])
        assert advice_for_snapshot(HybridTFTCoach(store, server_url="http://127.0.0.1:9"), snap1)["mode"] == "metatft_fallback"
        print("[33/206] Augment 2/3 partial fallback OK (label + pick among known, 1/3 -> round advice)")

        # [34] Q5: dHash Hamming threshold + debounce + force re-OCR on HUD change.
        from tft_vn_coach.vision import DHASH_MAX_HAMMING, dhash_distance, dhash_same
        import tft_vn_coach.vision as _vis

        h_a = (0b101010, (100, 200))
        h_b = (0b101011, (100, 200))
        assert dhash_distance(h_a, h_b) == 1 and dhash_same(h_a, h_b)
        assert dhash_distance(h_a, (0b1111111111111111, (100, 200))) > DHASH_MAX_HAMMING
        assert not dhash_same(h_a, (0b101010, (101, 200)))  # checksum differs -> changed
        assert not dhash_same(h_a, (0b1111111111111111, (100, 200)))
        _orig_dhash = _vis.dhash_image
        hash_script = {"seq": [0, 0, 1, 1, 1], "calls": 0}

        def _scripted_dhash(img):
            n = hash_script["calls"] // 5
            hash_script["calls"] += 1
            h = hash_script["seq"][min(n, len(hash_script["seq"]) - 1)]
            return (h, (h, h))

        _vis.dhash_image = _scripted_dhash
        try:
            reader_db = ScreenVisionReader(
                store, regions_path="/nonexistent.json", ocr_fn=_mock_ocr, preprocess=False
            )
            reader_db.regions = regions
            counts = []
            for _ in range(5):
                ocr_calls["n"] = 0
                snap_db = reader_db.capture_and_read()
                counts.append(ocr_calls["n"])
            # cap1 OCR shop (13), cap2 reuse (8), cap3 changed -> OCR (13),
            # cap4 repeat -> OCR but baseline promoted (13), cap5 reuse (8).
            assert counts == [13, 8, 13, 13, 8], counts
            # Force re-OCR when gold changes even with an identical shop hash.
            gold_box = {"v": "44"}
            ocr2 = {"n": 0}

            def _gold_mock(up_img):
                ocr2["n"] += 1
                w = up_img.width // 3
                if w == 65:
                    return gold_box["v"]
                return _mock_ocr(up_img)

            hash_script["seq"] = [0, 0, 0]
            hash_script["calls"] = 0
            reader_g = ScreenVisionReader(
                store, regions_path="/nonexistent.json", ocr_fn=_gold_mock, preprocess=False
            )
            reader_g.regions = regions
            ocr2["n"] = 0
            reader_g.capture_and_read()
            assert ocr2["n"] == 13, ocr2
            gold_box["v"] = "45"
            ocr2["n"] = 0
            snap_g2 = reader_g.capture_and_read()
            assert ocr2["n"] == 13, ocr2  # forced re-OCR despite identical hash
            assert any("vòng/vàng/cấp đổi" in line for line in snap_g2.raw_log), snap_g2.raw_log
            ocr2["n"] = 0
            reader_g.capture_and_read()
            assert ocr2["n"] == 8, ocr2  # stable again -> reuse
        finally:
            _vis.dhash_image = _orig_dhash
        print("[34/206] dHash hardening OK (Hamming + debounce + force re-OCR on HUD change)")

        # [35] Q9: Tk Win32 hotkey — graceful False on Linux; window binding stays as fallback.
        from tft_vn_coach.overlay import _vk_for_hotkey, install_tk_win32_hotkey

        assert _vk_for_hotkey("f9") == 0x78 and _vk_for_hotkey("F12") == 0x7B
        assert _vk_for_hotkey("x") is None and _vk_for_hotkey("f13") is None

        class _FakeTkRoot:
            def __init__(self):
                self.bindings = {}

            def bind(self, seq, cb):
                self.bindings[seq] = cb

            def event_generate(self, *a, **k):
                pass

            def protocol(self, *a, **k):
                pass

            def destroy(self):
                pass

        _fake_tk_root = _FakeTkRoot()
        if sys.platform == "win32":
            # On Windows, RegisterHotKey may actually succeed on _FakeTkRoot;
            # destroy() immediately so the worker thread unregisters F9 cleanly.
            _tk_ok35 = install_tk_win32_hotkey(_fake_tk_root, "f9", lambda: None)
            if _tk_ok35:
                _fake_tk_root.destroy()
        else:
            assert install_tk_win32_hotkey(_fake_tk_root, "f9", lambda: None) is False
        assert install_tk_win32_hotkey(_FakeTkRoot(), "x", lambda: None) is False
        # Regression guard (review round): RegisterHotKey with hWnd=None posts
        # WM_HOTKEY to the CALLING thread's queue, so the call must live inside
        # the message-loop thread, not on the Tk main thread. Static check:
        # the "user32.RegisterHotKey" CALL must appear after "def _msg_loop"
        # in the source (the docstring mentions the name earlier), and the
        # caller must wait on the worker's registration event.
        import inspect as _inspect

        src = _inspect.getsource(install_tk_win32_hotkey)
        assert src.index("def _msg_loop") < src.index("user32.RegisterHotKey")
        assert "registered.wait(" in src
        print("[35/206] Tk Win32 hotkey OK (False on Linux, no crash, fallback binding intact; RegisterHotKey inside msg-loop thread)")

        # [36] Q10: roll observation cross-check (helper + advise_round integration).
        coach6 = HybridTFTCoach(store)
        coach6._roll_observation = {"gold": 10, "shop": {"Galio", "Jhin"}}
        w36: list[str] = []
        coach6._check_roll_observation(
            {"gold": 8, "shop": [{"name": "Lucian"}, {"name": "Nasus"}]}, w36)
        assert any("roll thật" in w for w in w36) and coach6._roll_observation is None
        coach6._roll_observation = {"gold": 10, "shop": {"Galio", "Jhin"}}
        w36b: list[str] = []
        coach6._check_roll_observation({"gold": 9, "shop": [{"name": "Lucian"}]}, w36b)
        assert w36b == []  # -1g is a buy, not a roll
        coach7 = HybridTFTCoach(store)
        coach7.is_llm_online = lambda: True  # type: ignore
        coach7.ask_llm = lambda prompt, **kw: (  # type: ignore
            {"action": "roll", "buy": [], "sell": [], "in": [], "out": [],
             "carry": "", "items": {}, "front": []}, None)
        adv_roll = coach7.advise_round({**vstate, "gold": 10}, use_llm=True)
        assert adv_roll["plan"]["action"] == "roll" and coach7._roll_observation is not None
        adv_next = coach7.advise_round(
            {**vstate, "gold": 8, "shop": [{"name": "Nasus", "cost": 4}]}, use_llm=False)
        assert any("roll thật" in w for w in adv_next["warnings"]), adv_next["warnings"]
        print("[36/206] Roll observation OK (gold -2g + shop change -> note, cap unchanged)")

        # [37] Q15: OCR sanity checks + LLM status on advice/overlay.
        from main import sanity_check_snapshot

        bad_snap = HudSnapshot(stage="99-9", gold=500, level=12,
                               shop=[{"name": "FakeChamp999", "cost": 1}], augments=[])
        sw = sanity_check_snapshot(bad_snap, store)
        assert any("500" in w for w in sw) and any("99-9" in w for w in sw)
        assert any("FakeChamp999" in w for w in sw)
        assert any("chưa đọc được" in w for w in sanity_check_snapshot(
            HudSnapshot(stage="4-2", gold=None, level=None, shop=[], augments=[]), store))
        assert adv_roll.get("llm_status") == "online"
        fb37 = coach.advise_round(state, use_llm=False)
        assert fb37.get("llm_status") == "offline"
        assert "LLM: ngoại tuyến" in format_advice_text(fb37)
        print("[37/206] OCR sanity + LLM status OK")

        # [38] Q1: A-B seed states are valid, shoppable, and deterministic.
        assert len(seed) == 60
        for s in seed:
            assert s["stage"] and 1 <= s["level"] <= 9 and 0 <= s["gold"] <= 999
            assert len(s["shop"]) == 5
            for sh in s["shop"]:
                assert store.is_shop_unit(sh["name"])
                assert sh["cost"] == store.unit_en_to_cost[sh["name"]]
            assert all(u["name"] in store.unit_en_to_cost for u in s["board"] + s["bench"])
        print("[38/206] A-B seed states OK (60 states, costs match live store)")

        # [39] Review round P2-3: OCR sanity SANITISES bad values, not just warns.
        bad39 = HudSnapshot(stage="99-9", gold=500, level=12,
                            shop=[{"name": "FakeChamp999", "cost": 1}], augments=[])
        sw39 = sanity_check_snapshot(bad39, store)
        assert any("500" in w for w in sw39) and any("99-9" in w for w in sw39)
        assert bad39.gold is None and bad39.level is None and bad39.stage is None
        assert bad39.shop == [], bad39.shop  # unknown shop name removed
        print("[39/206] OCR sanity sanitises OK (bad gold/level/stage -> None, unknown shop dropped)")

        # [40] Review round P2-4: a partial 2/3 augment pick does NOT consume
        # the gate for a later full 3/3 pick in the same stage.
        from tft_vn_coach.coach import HybridTFTCoach as _Coach40

        recs3 = list(store.api_to_augment.values())[:3]
        assert len(recs3) == 3 and all(a.get("apiName") for a in recs3)
        ph40 = {"apiName": "", "name_en": "?", "name_vi": "?", "desc": ""}
        c40 = _Coach40(store)
        assert c40.advise_augment_partial("2-1", [recs3[0], ph40, recs3[1]]) is not None
        assert c40.advise_augment("2-1", recs3) is not None  # full pick still offered
        assert c40.advise_augment("2-1", recs3) is None  # ...but only once
        assert c40.advise_augment_partial("2-1", [recs3[0], ph40, recs3[1]]) is None
        c40b = _Coach40(store)
        assert c40b.advise_augment_partial("3-2", [recs3[0], ph40, recs3[1]]) is not None
        assert c40b.advise_augment_partial("3-2", [recs3[0], ph40, recs3[1]]) is None  # no repeat partial
        print("[40/206] Augment partial->full upgrade OK (gate consumed only by a full pick)")

        # [41] Review round P2-9: A-B harness progress + --limit + incremental save.
        from tft_vn_coach.ab_test import run_ab as _run_ab41

        progress_calls: list[tuple[str, int, int]] = []
        partials: list[dict] = []
        rep41 = _run_ab41(
            coach, seed[:4], ask_fn=_fake_ask,
            limit=2,
            progress=lambda v, i, n: progress_calls.append((v, i, n)),
            on_variant_done=lambda r: partials.append(r),
        )
        assert len(progress_calls) == 4, progress_calls  # 2 variants x 2 states
        assert len(partials) == 2, len(partials)
        assert list(partials[0]["per_variant"]) == ["verbatim"]  # first partial: 1 variant only
        assert rep41["per_variant"]["verbatim"]["n"] == 2
        print("[41/206] A-B harness progress/limit/incremental-save OK")

        # [42] Review round P2-10: single-instance lock — a second process
        # cannot acquire the lock while the first holds it.
        import subprocess as _sp
        import tempfile as _tf

        from main import acquire_single_instance_lock as _acquire_lock

        tmp42 = _tf.mkdtemp()
        lock42 = os.path.join(tmp42, "coach.lock")
        # Use stdin EOF to exit the child cleanly: on Windows inside a venv/uv,
        # sys.executable is a launcher stub, so Popen.terminate() kills only the
        # stub while the real python child keeps sleeping and holding the lock.
        holder = _sp.Popen(
            [_sys.executable, "-c",
             "import sys; sys.path.insert(0, '.'); "
             "from main import acquire_single_instance_lock; "
             f"h = acquire_single_instance_lock(r'{lock42}'); assert h is not None; "
             "print('LOCKED', flush=True); sys.stdin.read()"],
            stdin=_sp.PIPE, stdout=_sp.PIPE, text=True,
        )
        try:
            assert holder.stdout.readline().strip() == "LOCKED", "child failed to acquire lock"
            assert _acquire_lock(lock42) is None, "lock acquired while holder runs"
        finally:
            try:
                holder.stdin.close()
            except Exception:
                pass
            holder.wait(timeout=5)
        h42 = _acquire_lock(lock42)
        assert h42 is not None, "lock not acquirable after holder exited"
        h42.close()
        # Round-5 post-review (P2-4, PC): the lock used to be acquired
        # AFTER sync + prefetch + warm-up in main(), so a second launch
        # stalled up to ~2 min before refusing. It must be acquired right
        # after arg parsing, before any network/OCR work.
        src_main42 = inspect.getsource(main.main)
        assert "acquire_single_instance_lock()" in src_main42
        assert src_main42.index("acquire_single_instance_lock()") < src_main42.index("store.sync("), (
            "lock must be acquired before the first sync")
        print("[42/206] Single-instance lock OK (second process refused, released after exit)")

        # [43] Review round P1-3: debug crops are saved at 1x (native pixels).
        tmp43 = _tf.mkdtemp()
        r43 = ScreenVisionReader(store, regions_path="/nonexistent.json",
                                 ocr_fn=lambda im: "", debug_dir=tmp43)
        r43._save_debug("shop_1", Image.new("RGB", (40, 20), (1, 2, 3)))
        saved43 = [f for f in os.listdir(tmp43) if f.endswith(".png")]
        assert len(saved43) == 1, saved43
        assert Image.open(os.path.join(tmp43, saved43[0])).size == (40, 20)
        print("[43/206] Debug crops saved at 1x OK")

        # [44] Review round P1-4: --calibrate captures the 3 augment crops even
        # on a non-augment stage (placeholders + note, no OCR); without
        # calibrate_mode the augment block stays stage-gated.
        def _mock_ocr_41(up_img):
            w = up_img.width // 3
            if w == DEFAULT_REGIONS_1920x1080["gold"][2]:
                return "44"  # gold
            if w == DEFAULT_REGIONS_1920x1080["level"][2]:
                return "7"  # level
            if w == DEFAULT_REGIONS_1920x1080["stage"][2]:
                return "4-1"  # non-augment stage
            return ""

        tmp44 = _tf.mkdtemp()
        r44 = ScreenVisionReader(store, regions_path="/nonexistent.json",
                                 ocr_fn=_mock_ocr_41, debug_dir=tmp44, calibrate_mode=True)
        r44.regions = dict(DEFAULT_REGIONS_1920x1080)
        snap44 = r44.capture_and_read()
        assert snap44.stage == "4-1" and len(snap44.augments) == 3, snap44.augments
        assert all(not a.get("apiName") for a in snap44.augments)
        assert any("không phải vòng lõi" in line for line in snap44.raw_log), snap44.raw_log
        saved44 = [f for f in os.listdir(tmp44) if f.startswith("augment_")]
        assert len(saved44) == 3, saved44
        r44b = ScreenVisionReader(store, regions_path="/nonexistent.json",
                                  ocr_fn=_mock_ocr_41, calibrate_mode=False)
        r44b.regions = dict(DEFAULT_REGIONS_1920x1080)
        assert r44b.capture_and_read().augments == []
        print("[44/206] Calibrate-mode augment crops OK (saved on any stage, gated otherwise)")

        # [45] Code review P0-1 + Wave 2.1: choose_augment NEVER picks the unknown slot
        # and NEVER makes a blind pick when no Tier-1 evidence matches (returns None).
        recs45 = list(store.api_to_augment.values())[:2]
        ph45 = {"apiName": "", "name_en": "?", "name_vi": "?", "desc": ""}
        c45 = HybridTFTCoach(store)
        assert c45.choose_augment([ph45, recs45[0], recs45[1]], None) is None
        assert c45.choose_augment([recs45[0], recs45[1], ph45], None) is None
        assert c45.choose_augment([recs45[0], ph45, recs45[1]], None) is None
        fake_comp45 = MetaComp("99945", "Fake45", [], 4.5, 0, top_augments_api=[recs45[1]["apiName"]])
        assert c45.choose_augment([ph45, recs45[0], recs45[1]], fake_comp45) == 3
        assert c45.choose_augment([recs45[0], ph45, recs45[1]], fake_comp45) == 3
        print("[45/206] choose_augment never picks unknown/blind slot OK")

        # [46] Code review P1-1: compute_traits picks the Akali variant that
        # overlaps the OTHER comp units' traits (not always [K/DA]).
        comp46 = next(c for c in store.comps if c.name == "True Damage Yasuo")
        traits46 = coach.compute_traits(
            [{"name": "Akali", "stars": 1, "items": []},
             {"name": "Yasuo", "stars": 1, "items": []}], comp46)
        assert traits46 == {"Freestyle": 1, "True Damage": 2, "Slayer": 1}, traits46
        print("[46/206] compute_traits Akali variant OK (True Damage comp -> Freestyle/True Damage)")

        # [47] Code review P1-2: A-B json_valid_rate scores the RAW plan —
        # a garbage plan must score 0.0, not 1.0 via validator coercion.
        from tft_vn_coach.ab_test import _raw_plan_is_valid
        from tft_vn_coach.ab_test import run_ab as _run_ab47

        garbage = {"action": "banana", "buy": "notalist", "carry": 123,
                   "sell": [], "in": [], "out": [], "front": [], "items": {}}
        assert not _raw_plan_is_valid(garbage)
        assert _raw_plan_is_valid(dict(fake_good))
        rep47 = _run_ab47(coach, seed[:3], ask_fn=lambda p, s: (dict(garbage), None))
        assert rep47["per_variant"]["verbatim"]["json_valid_rate"] == 0.0, rep47
        assert rep47["per_variant"]["verbatim"]["fallback_rate"] == 0.0
        print("[47/206] A-B raw-plan validity OK (garbage plan scores 0.0)")

        # [48] Code review P1-3: MetaTFT-only fallback runs through the
        # validator — a buy into a full 9/9 bench is dropped, not advised.
        comp48 = store.match_best_comp(["Akali", "Yasuo"])
        assert comp48 is not None and len(comp48.units_en) >= 9
        bench48 = [{"name": u, "stars": 1, "items": []} for u in comp48.units_en[:9]]
        state48 = {
            "stage": "4-2", "level": 8, "xp": 0, "xp_max": 56, "gold": 50, "hp": 80,
            "board_max": 8,
            "board": [{"name": comp48.units_en[0], "stars": 2, "items": []}],
            "bench": bench48, "waiting_items": [],
            "shop": [{"name": comp48.units_en[1], "cost": 3}],
        }
        adv48 = HybridTFTCoach(store).advise_round(state48, use_llm=False)
        assert adv48["mode"] == "metatft_fallback"
        assert comp48.units_en[1] not in adv48["plan"]["buy"], adv48["plan"]
        assert any("hàng chờ đầy" in w for w in adv48["warnings"]), adv48["warnings"]
        print("[48/206] Fallback bench-full buy dropped OK (validator applies to fallback)")

        # [49] Code review P1-4: duplicate buys consume shop slots — one
        # Galio in the shop means buy ['Galio', 'Galio'] keeps one copy.
        state49 = {
            "stage": "4-2", "level": 7, "xp": 20, "xp_max": 56, "gold": 10, "hp": 80,
            "board_max": 7, "board": [], "bench": [], "waiting_items": [],
            "shop": [{"name": "Galio", "cost": 1}],
        }
        plan49 = {"action": "save", "buy": ["Galio", "Galio"], "sell": [],
                  "in": [], "out": [], "carry": "", "items": {}, "front": []}
        clean49, w49 = coach.validate_and_enhance_plan(plan49, state49, None)
        assert clean49["buy"] == ["Galio"], clean49["buy"]
        # ...while two shop slots with the same champion still allow two buys.
        state49b = dict(state49, shop=[{"name": "Galio", "cost": 1}, {"name": "Galio", "cost": 1}])
        clean49b, _ = coach.validate_and_enhance_plan(plan49, state49b, None)
        assert clean49b["buy"] == ["Galio", "Galio"], clean49b["buy"]
        print("[49/206] Duplicate buys consume shop slots OK (1 slot -> 1 buy, 2 slots -> 2 buys)")

        # [50] Code review P1-5: unhashable plan elements never crash the validator.
        plan50 = {"action": "save", "buy": [["Galio"]], "sell": [123],
                  "in": [], "out": [], "front": [],
                  "items": {123: ["Guinsoo's Rageblade"], "Galio": "notalist"},
                  "carry": ""}
        clean50, w50 = coach.validate_and_enhance_plan(
            plan50, {**state49, "board": [{"name": "Galio", "stars": 2, "items": []}]}, None)
        assert clean50["buy"] == [] and clean50["sell"] == [] and clean50["items"] == {}
        assert any("không phải chuỗi" in w for w in w50), w50
        print("[50/206] Unhashable plan elements sanitised OK (no TypeError)")

        # [51] Code review P2-1 + P2-2: dHash debounce tolerates 1-bit shimmer
        # (dhash_same, not ==) and a None HUD read does not count as a change.
        import tft_vn_coach.vision as _vis51

        _orig_dhash51 = _vis51.dhash_image
        A = (0, (100, 200))
        B1 = (0b111111, (100, 200))
        B2 = (0b111110, (100, 200))
        seq51 = {"vals": [A, A, B1, B2, B1, B2], "calls": 0}

        def _scripted51(img):
            n = seq51["calls"] // 5
            seq51["calls"] += 1
            return seq51["vals"][min(n, len(seq51["vals"]) - 1)]

        _vis51.dhash_image = _scripted51
        try:
            reader51 = ScreenVisionReader(
                store, regions_path="/nonexistent.json", ocr_fn=_mock_ocr, preprocess=False
            )
            reader51.regions = regions
            counts51 = []
            for _ in range(6):
                ocr_calls["n"] = 0
                reader51.capture_and_read()
                counts51.append(ocr_calls["n"])
            # cap1 OCR shop (13), cap2 reuse (8), cap3 new hash -> OCR (13),
            # cap4 1-bit shimmer promotes the baseline (13), cap5/6 reuse (8).
            assert counts51 == [13, 8, 13, 13, 8, 8], counts51
        finally:
            _vis51.dhash_image = _orig_dhash51

        gold_seq = {"vals": ["44", "", "44", "44"], "i": 0}

        def _gold_mock51(up_img):
            w = up_img.width // 3
            if w == 65:
                v = gold_seq["vals"][min(gold_seq["i"], len(gold_seq["vals"]) - 1)]
                gold_seq["i"] += 1
                return v
            return _mock_ocr(up_img)

        reader51b = ScreenVisionReader(
            store, regions_path="/nonexistent.json", ocr_fn=_gold_mock51, preprocess=False
        )
        reader51b.regions = regions
        counts51b = []
        for _ in range(4):
            ocr_calls["n"] = 0
            reader51b.capture_and_read()
            counts51b.append(ocr_calls["n"])
        # None gold ("") must not force a re-OCR: [12, 7, 7, 7]. (12/7 not
        # 13/8: the gold-region call is answered by _gold_mock51 itself and
        # is not counted in ocr_calls — the point is captures 2-4 reuse the
        # shop instead of re-OCR-ing it; the old code gave [12, 12, 12, 7].)
        assert counts51b == [12, 7, 7, 7], counts51b
        print("[51/206] dHash debounce shimmer + HUD None flap OK")

        # [52] Code review P2-3: combine returns excess items to the waiting
        # pool — a craft needing the returned component is accepted.
        state52 = {
            "stage": "4-2", "level": 7, "xp": 20, "xp_max": 56, "gold": 20, "hp": 80,
            "board_max": 7,
            "board": [{"name": "Galio", "stars": 2, "items": []}],
            "bench": [
                {"name": "Jax", "stars": 1, "items": ["B.F. Sword", "Chain Vest"]},
                {"name": "Jax", "stars": 1, "items": ["Negatron Cloak", "Recurve Bow"]},
            ],
            "waiting_items": ["Needlessly Large Rod"],
            "shop": [{"name": "Jax", "cost": 2}],
        }
        plan52 = {"action": "save", "buy": ["Jax"], "sell": [],
                  "in": [], "out": [], "carry": "Galio",
                  "items": {"Galio": ["Guinsoo's Rageblade"]}, "front": []}
        clean52, w52 = coach.validate_and_enhance_plan(plan52, state52, None)
        assert clean52["items"].get("Galio") == ["Guinsoo's Rageblade"], (clean52["items"], w52)
        assert any("đồ thừa" in w and "Recurve Bow" in w for w in w52), w52
        print("[52/206] Combine excess items returned to waiting pool OK")

        # [53] Code review P2-7: two units may hold the same completed item
        # when the waiting pool has components for the extra copy — the
        # waiting Counter (not a held-elsewhere ban) is the sole double-spend
        # guard. NOTE on the setup: the old `held_elsewhere` map was built
        # only from items already on the board, so the block fired when one
        # unit ALREADY held the item (Galio below) and the plan gave the same
        # item to a second unit (Jax) — two fresh grants in one plan never
        # hit it, so the regression test uses the pre-held setup.
        rec53 = list(store.item_en_to_recipe["Guinsoo's Rageblade"])
        assert len(rec53) == 2, rec53
        state53 = {
            "stage": "4-2", "level": 7, "xp": 20, "xp_max": 56, "gold": 20, "hp": 80,
            "board_max": 7,
            "board": [{"name": "Galio", "stars": 2, "items": ["Guinsoo's Rageblade"]},
                      {"name": "Jax", "stars": 2, "items": []}],
            "bench": [], "waiting_items": list(rec53), "shop": [],
        }
        plan53 = {"action": "save", "buy": [], "sell": [], "in": [], "out": [],
                  "carry": "", "items": {"Jax": ["Guinsoo's Rageblade"]}, "front": []}
        clean53, w53 = coach.validate_and_enhance_plan(plan53, state53, None)
        assert clean53["items"].get("Jax") == ["Guinsoo's Rageblade"], (clean53["items"], w53)
        assert not any("đã cầm sẵn" in w for w in w53), w53
        print("[53/206] Duplicate completed item on two units OK (2nd copy crafted from waiting)")

        # [54] Code review P2-7 (companion): same setup but NO components in
        # waiting — the second unit is rejected with "thiếu mảnh", not the
        # old "đã cầm sẵn" warning.
        state54 = dict(state53, waiting_items=[])
        clean54, w54 = coach.validate_and_enhance_plan(plan53, state54, None)
        assert "Jax" not in clean54["items"], clean54["items"]
        assert any("thiếu mảnh" in w for w in w54), w54
        assert not any("đã cầm sẵn" in w for w in w54), w54
        print("[54/206] Duplicate item, no components -> second rejected 'thiếu mảnh' OK")

        # [55] Stale-cache fallback is no longer silent: stale file + fetch
        # failure -> stale data returned AND a warning is printed.
        import contextlib
        import io
        import time

        import tft_vn_coach.metatft as _mtft55

        tmp55 = tempfile.mkdtemp()
        store55 = MetaTFTStore(cache_dir=tmp55, set_num=19)
        path55 = store55._cache_path("lookup_vi")
        stale55 = {"stale": True, "units": []}
        with open(path55, "w", encoding="utf-8") as f:
            json.dump(stale55, f)
        old55 = time.time() - 2 * 24 * 3600
        os.utime(path55, (old55, old55))
        _orig55 = _mtft55._fetch_json

        def _boom55(url, timeout=15):
            raise RuntimeError("offline")

        _mtft55._fetch_json = _boom55
        try:
            buf55 = io.StringIO()
            with contextlib.redirect_stdout(buf55):
                got55 = store55._load_or_fetch("lookup_vi", "https://example.invalid/x")
            assert got55 == stale55, got55
            assert "cache cũ" in buf55.getvalue(), buf55.getvalue()
        finally:
            _mtft55._fetch_json = _orig55
        print("[55/206] Stale cache fallback warns OK (fetch fails -> stale data + warning)")

        # [56] Stale-cache TTL refetch: fetch success -> fresh data returned
        # (and the cache file refreshed), proving the refetch path works.
        fresh56 = {"fresh": True, "units": [1, 2, 3]}

        def _fresh56(url, timeout=15):
            return dict(fresh56)

        _mtft55._fetch_json = _fresh56
        try:
            got56 = store55._load_or_fetch("lookup_vi", "https://example.invalid/x")
        finally:
            _mtft55._fetch_json = _orig55
        assert got56 == fresh56, got56
        with open(path55, encoding="utf-8") as f:
            assert json.load(f) == fresh56
        print("[56/206] Stale cache refetch OK (fetch succeeds -> fresh data, cache refreshed)")

        # [57] Round-3 P1 (code): augment tier hint is dead against live data
        # (merged from test_r3_coach.py [r3-1]; rewritten at merge: the
        # augment_tier_hint shim was REMOVED together with its callers —
        # main.py "tiers" lists, overlay tier rendering — so this check
        # asserts the documented behaviour, not the shim).
        # No per-comp augment source exists (comps_data top_augments is []
        # for every comp; comp_details augments is [{aug: ""}]), so the
        # pick must be the first recognised slot — NOT a tier-S/A preference.
        # Wave 2.1: no blind first-slot pick when top_augments_api is empty (Tier 2 -> None);
        # Tier 1 matches ONLY when top_augments_api (or core trait Emblem/Crown) actually matches!
        assert all(c.top_augments_api == [] for c in store.comps), (
            "top_augments repopulated — check Tier-1 expectations"
        )
        recs57 = [
            a for a in store.api_to_augment.values()
            if not any(a.get("name_en", "").lower().endswith(s) for s in (" crown", " circlet", " crest", " emblem", " heart", " soul"))
        ][:2]
        ph57 = {"apiName": "", "name_en": "?", "name_vi": "?", "desc": ""}
        comp57 = store.comps[0]
        assert coach.choose_augment([ph57, recs57[0], recs57[1]], comp57) is None
        assert coach.choose_augment([recs57[0], recs57[1], ph57], comp57) is None
        assert coach.choose_augment([recs57[0], ph57, recs57[1]], comp57) is None
        fake_comp57 = MetaComp("999999", "Fake", [], 4.5, 0,
                               top_augments_api=[recs57[1]["apiName"]])
        assert coach.choose_augment([recs57[0], recs57[1]], fake_comp57) == 2
        assert coach.render_augment_prompt("2-1", [recs57[0], recs57[1]], fake_comp57).count("[MetaTFT:") == 0
        prompt57 = coach.render_augment_prompt("2-1", [recs57[0], recs57[1], ph57], comp57)
        assert "[MetaTFT:" not in prompt57, prompt57
        assert recs57[0]["name_en"] in prompt57 and recs57[1]["name_en"] in prompt57
        print(f"[57/206] Augment 2-tier evidence-only match OK "
              f"(top_augments [] for all {len(store.comps)} comps; Tier 2 = None, Tier 1 = verified match)")

        # [58] Round-3 P1 (safety): --server accepts any URL; localhost-only is
        # documented, not enforced. FAILS on old code: the constructor
        # stored any URL verbatim (no ValueError for remote hosts).
        for bad in (
            "http://192.168.1.1:8080",
            "https://example.com:8080/v1",
            "http://10.0.0.5:8080",
            "http://8.8.8.8:8080",
            "127.0.0.1:8080",  # no scheme -> no host -> refused
            "not a url",
        ):
            try:
                HybridTFTCoach(store, server_url=bad)
            except ValueError as ex:
                assert "loopback" in str(ex).lower() or "localhost" in str(ex), ex
            else:
                raise AssertionError(f"remote URL accepted without opt-in: {bad}")
        for good in (
            "http://127.0.0.1:8080",
            "http://127.0.0.2:8080",  # whole 127.0.0.0/8 is loopback
            "http://localhost:8080",
            "http://LOCALHOST:8080",
            "http://[::1]:8080",
            "http://127.0.0.1:8080/",  # trailing slash stripped
        ):
            c = HybridTFTCoach(store, server_url=good)
            assert not c.server_url.endswith("/")
        assert HybridTFTCoach(store).server_url == "http://127.0.0.1:8080"
        # Explicit opt-in: remote accepted AND warns naming the host.
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            c_remote = HybridTFTCoach(
                store, server_url="http://192.168.1.1:8080", allow_remote_server=True
            )
        assert c_remote.server_url == "http://192.168.1.1:8080"
        assert "192.168.1.1" in buf.getvalue(), buf.getvalue()
        # ab_test.py exposes the same flag name (constructor validation
        # covers its --server path too).
        help_out = subprocess.run(
            [sys.executable, "-m", "tft_vn_coach.ab_test", "--help"],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
            env={**os.environ, "PYTHONUTF8": "1"}, timeout=30,
        )
        assert help_out.returncode == 0, help_out.stderr
        assert "--allow-remote-server" in help_out.stdout, help_out.stdout
        assert "localhost" in help_out.stdout.lower()
        print("[58/206] --server loopback enforcement OK (remote refused; opt-in warns + names host)")

        # [59] Round-3 P2 (code): _sell_value crashes on non-int stars.
        # FAILS on old code: stars="2" raises TypeError at `stars >= 3`.
        three = next(u for u, c in store.unit_en_to_cost.items() if c == 3 and store.is_shop_unit(u))
        five = next(u for u, c in store.unit_en_to_cost.items() if c == 5 and store.is_shop_unit(u))
        assert coach._sell_value({"name": three, "stars": "2"}) == 8
        assert coach._sell_value({"name": three, "stars": "3"}) == 26
        assert coach._sell_value({"name": three, "stars": "1"}) == 3
        assert coach._sell_value({"name": three, "stars": "banana"}) == 3
        assert coach._sell_value({"name": three, "stars": None}) == 3
        assert coach._sell_value({"name": three}) == 3
        # _normalise_state coerces stars once, at the door.
        norm = _normalise_state({"board": [{"name": three, "stars": "2"}], "bench": []})
        assert norm["board"][0]["stars"] == 2 and isinstance(norm["board"][0]["stars"], int)
        # End to end: a 2* 3-cost sold (stars "2") funds a 5-cost buy.
        state59 = {
            "stage": "4-2", "level": 7, "xp": 20, "xp_max": 56, "gold": 0, "hp": 80,
            "board_max": 7, "board": [], "bench": [{"name": three, "stars": "2", "items": []}],
            "waiting_items": [], "shop": [{"name": five, "cost": 5}],
        }
        clean59, _ = coach.validate_and_enhance_plan(
            {"action": "save", "buy": [five], "sell": [three],
             "in": [], "out": [], "carry": "", "items": {}, "front": []},
            state59, None)
        assert clean59["sell"] == [three] and clean59["buy"] == [five], clean59
        print("[59/206] _sell_value string stars OK (\"2\" -> 8g, \"3\" -> 26g, garbage -> 1*)")

        # [60] Round-3 P2 (code): selling a unit does not return its held items
        # to the waiting pool. FAILS on old code: Jax's Chain Vest vanished
        # from the sim, so Bramble Vest (Chain Vest + Chain Vest) could
        # never be crafted from the single Chain Vest left in waiting.
        assert store.recipe_for("Bramble Vest") == ["Chain Vest", "Chain Vest"]
        state60 = {
            "stage": "4-2", "level": 7, "xp": 20, "xp_max": 56, "gold": 20, "hp": 80,
            "board_max": 7,
            "board": [{"name": "Galio", "stars": 2, "items": []}],
            "bench": [{"name": "Jax", "stars": 1, "items": ["Chain Vest"]}],
            "waiting_items": ["Chain Vest"],
            "shop": [],
        }
        clean60, warns60 = coach.validate_and_enhance_plan(
            {"action": "save", "buy": [], "sell": ["Jax"],
             "in": [], "out": [], "carry": "Galio",
             "items": {"Galio": ["Bramble Vest"]}, "front": []},
            state60, None)
        assert clean60["sell"] == ["Jax"], clean60
        assert clean60["items"].get("Galio") == ["Bramble Vest"], (clean60["items"], warns60)
        assert any("trả lại đồ chờ" in w and "Chain Vest" in w for w in warns60), warns60
        print("[60/206] Sell returns held items OK (Jax Chain Vest + waiting Chain Vest -> Bramble Vest)")

        # [61] Round-3 P2 (code): pre-overfull board warning claims a drop that
        # doesn't happen. FAILS on old code: with the board already over
        # board_max and valid_in empty, the warning still said "bỏ bớt
        # tướng vào sân cuối cùng" although nothing was dropped.
        shop_units = [u for u in store.unit_en_to_cost if store.is_shop_unit(u)]
        over_state = {
            "stage": "4-2", "level": 7, "xp": 0, "xp_max": 56, "gold": 10, "hp": 80,
            "board_max": 6,
            "board": [{"name": u, "stars": 1, "items": []} for u in shop_units[:7]],
            "bench": [], "waiting_items": [], "shop": [],
        }
        _, warns61 = coach.validate_and_enhance_plan(
            {"action": "save", "buy": [], "sell": [], "in": [], "out": [],
             "carry": "", "items": {}, "front": []},
            over_state, None)
        assert any("vượt tối đa" in w for w in warns61), warns61
        assert any("quá tải từ trước" in w for w in warns61), warns61
        assert not any("bỏ bớt tướng vào sân cuối cùng" in w for w in warns61), warns61
        assert not any(w.startswith("Bỏ vào sân") for w in warns61), warns61
        # Positive case: a real drop still says so.
        drop_state = {
            **over_state,
            "board": [{"name": u, "stars": 1, "items": []} for u in shop_units[:6]],
            "bench": [{"name": shop_units[6], "stars": 1, "items": []}],
        }
        clean61b, warns61b = coach.validate_and_enhance_plan(
            {"action": "save", "buy": [], "sell": [], "in": [shop_units[6]], "out": [],
             "carry": "", "items": {}, "front": []},
            drop_state, None)
        assert clean61b["in"] == [], clean61b
        assert any("bỏ bớt tướng vào sân cuối cùng" in w for w in warns61b), warns61b
        assert any(w.startswith("Bỏ vào sân") for w in warns61b), warns61b
        print("[61/206] Board-overfull warning wording OK (no drop claimed when nothing dropped)")

        # [62] Round-3 P2 (code): Akali single-unit comp fallback still picks
        # K/DA (residual edge of P1-1). FAILS on old code: set-based
        # overlap tied 1–1 (True Damage via Yasuo etc. vs K/DA via Leona)
        # and the shorter-variant tie-break picked [K/DA] (len 1).
        comp_td = next(c for c in store.comps if c.name == "True Damage Yasuo")
        assert store.unit_en_to_variants.get("Akali") == [["K/DA"], ["Freestyle", "True Damage"]]
        traits62 = coach.compute_traits([{"name": "Akali", "stars": 1, "items": []}], comp_td)
        assert traits62 == {"Freestyle": 1, "True Damage": 1}, traits62
        assert "K/DA" not in traits62
        # Frequency context directly: True Damage x4 beats K/DA x1.
        ctx62 = Counter()
        for u in comp_td.units_en:
            if u != "Akali":
                ctx62.update(store.unit_en_to_traits.get(u, []))
        assert ctx62["True Damage"] == 4 and ctx62["K/DA"] == 1, dict(ctx62)
        assert store.contributing_traits("Akali", ctx62) == ["Freestyle", "True Damage"]
        # Existing behaviour preserved: board Akali+Yasuo still [46].
        traits46 = coach.compute_traits(
            [{"name": "Akali", "stars": 1, "items": []},
             {"name": "Yasuo", "stars": 1, "items": []}], comp_td)
        assert traits46 == {"Freestyle": 1, "True Damage": 2, "Slayer": 1}, traits46
        print("[62/206] Akali frequency tie-break OK (single Akali + TD Yasuo comp -> Freestyle/True Damage)")

        # [63] Round-3 P2 (PC): prefetch message is misleading on every launch.
        # FAILS on old code: prefetch returned a bare int (no fetched /
        # from-cache split) and printed "Đang tải trước … cho N đội hình"
        # even when every file came from disk cache.
        # Uses its OWN fresh store (not the shared one): check [21]'s
        # advise_round -> enrich_comp_with_details already assigned a
        # frontline to the matched comp on the shared store, so `already`
        # would be >= 1 there and the "warmed == 0" expectation below
        # would fail for a stale-state reason, not a code reason.
        # (Prefetch itself never assigns frontline — it only warms cache
        # files; the hazard is the enrich call in [21], not a prefetch.)
        import tft_vn_coach.metatft as _mtft

        with tempfile.TemporaryDirectory() as tmpdir63:
            store63 = MetaTFTStore(cache_dir=tmpdir63, set_num=19)
            if offline:
                _seed_bundled_cache(tmpdir63)
                # Remove bundled comp_details so the prefetch test sees cold comp_details.
                for p63 in Path(tmpdir63).glob("set19_comp_details_*.json"):
                    p63.unlink()
                store63.sync(force_refresh=False)
            else:
                store63.sync(force_refresh=True)
            _orig_fetch = _mtft._fetch_json

            def _empty_details(url, timeout=15):
                return {"results": {"positioning": {"units": {}}}}

            _mtft._fetch_json = _empty_details
            try:
                buf63 = io.StringIO()
                with contextlib.redirect_stdout(buf63):
                    res63 = store63.prefetch_comp_details(limit=3)
                assert isinstance(res63, PrefetchResult) and isinstance(res63, int)
                assert res63 == 0 and res63.warmed == 0, res63
                assert res63.fetched == 0 and res63.from_cache == 0, res63
                assert "Đang tải" in buf63.getvalue(), buf63.getvalue()  # real download attempted
                # Now seed fresh cache files for the top 3 comps: the next
                # prefetch must read them from disk and print NO download line.
                for comp in store63.comps[:3]:
                    api = next(a for a, n in store63.api_to_unit_en.items() if n == comp.units_en[0])
                    payload = {"results": {"positioning": {"units": {
                        api: {"positions": [{"cell": "cell_25", "count": 100}]}
                    }}}}
                    with open(store63._cache_path(f"comp_details_{comp.cluster_id}"), "w", encoding="utf-8") as f:
                        json.dump(payload, f)
            finally:
                _mtft._fetch_json = _orig_fetch

            def _boom(url, timeout=15):
                raise RuntimeError("network down — must not be called, cache is fresh")

            _mtft._fetch_json = _boom
            try:
                buf63b = io.StringIO()
                with contextlib.redirect_stdout(buf63b):
                    res63b = store63.prefetch_comp_details(limit=3)
                assert res63b == 3 and res63b.warmed == 3, res63b
                assert res63b.fetched == 0 and res63b.from_cache == 3, res63b
                assert "Đang tải" not in buf63b.getvalue(), buf63b.getvalue()
                assert res63b >= 0  # int-compat: old `>= 0` / `== 0` checks keep working
            finally:
                _mtft._fetch_json = _orig_fetch
        print("[63/206] Prefetch split OK (PrefetchResult int + .fetched/.from_cache; no download line when cached)")

        # [64] Round-3 P2 (safety): User-Agent still opens with a browser prefix.
        # FAILS on old code: UA started "Mozilla/5.0 (Windows NT ...)".
        # (The live sync in [1] already passed with this UA, which
        # proves MetaTFT still accepts it.)
        assert "Mozilla" not in USER_AGENT, USER_AGENT
        from tft_vn_coach import __version__ as _v64
        assert USER_AGENT.startswith(f"TFT-VN-Coach/{_v64}"), USER_AGENT
        assert "github.com/nguyenkhacvan/tft-auto-vn" in USER_AGENT
        print(f"[64/206] User-Agent OK ({USER_AGENT})")

        # [65] Round-3 P2 (safety): "executed" wording in validator docstring.
        # FAILS on old code: the docstring said "the plan is executed as a
        # stepwise simulation" (the coach is read-only — it simulates).
        doc = HybridTFTCoach.validate_and_enhance_plan.__doc__ or ""
        assert "executed" not in doc, doc
        assert "validated as a stepwise simulation" in doc, doc
        print("[65/206] Validator docstring wording OK (simulated/validated, not executed)")

        # [66] Round-3 P2 (code): string region values -> unconfigured, no
        # exception, capture proceeds for the other regions.
        reader66, _prev_mss66 = _r3o_make_reader(_r3o_mock_ocr_factory())
        reader66.regions["gold"] = ["x", "y", "w", "h"]
        assert reader66._region_configured("gold") is False, "string gold region must be unconfigured"
        snap66 = reader66.capture_and_read()  # old code: TypeError here, every capture
        assert snap66.gold is None, snap66.gold
        assert [s["name"] for s in snap66.shop] == _R3O_SHOP_NAMES, snap66.shop
        assert snap66.level == 7 and snap66.stage == "4-2"
        assert any("gold" in line and "chưa cấu hình" in line for line in snap66.raw_log), snap66.raw_log
        # A numeric-but-tiny region is still the sentinel, and a valid region
        # still counts as configured.
        reader66.regions["gold"] = [1020, 880, 5, 5]
        assert reader66._region_configured("gold") is False
        reader66.regions["gold"] = [1020, 880, 65, 30]
        assert reader66._region_configured("gold") is True
        print("[66/206] String region values OK (unconfigured, no TypeError, capture proceeds)")
        _r3o_restore_fake_mss(_prev_mss66)

        # [67] Round-3 P2 (code): a shop slot that OCRs to garbage -> raw_log
        # note naming the slot; the other slots still land in snap.shop.
        reader67, _prev_mss67 = _r3o_make_reader(_r3o_mock_ocr_factory(garbage_slot=3))
        snap67 = reader67.capture_and_read()
        assert [s["name"] for s in snap67.shop] == ["Galio", "Jhin", "Lucian", "Nasus"], snap67.shop
        assert any(
            "shop_3" in line and "không nhận diện" in line for line in snap67.raw_log
        ), snap67.raw_log
        # Same note via the direct _read_shop_slots path (errors list).
        reader67b, _prev_mss67b = _r3o_make_reader(_r3o_mock_ocr_factory(garbage_slot=3))
        crops67 = [Image.new("RGB", (140 + i, 28), (0, 0, 0)) for i in range(1, 6)]
        errors67: list[str] = []
        shop67b = reader67b._read_shop_slots(crops67, errors=errors67)
        assert [s["name"] for s in shop67b] == ["Galio", "Jhin", "Lucian", "Nasus"]
        assert any("shop_3" in e and "không nhận diện" in e for e in errors67), errors67
        print("[67/206] Unmatched shop slot OK (raw_log / errors note names shop_3)")
        # Restore in reverse install order: reader67b's prev is reader67's
        # fake, reader67's prev is the module from before [67].
        _r3o_restore_fake_mss(_prev_mss67b)
        _r3o_restore_fake_mss(_prev_mss67)

        # [68] Round-3 P2 (code): the 2/3 partial-augment label survives
        # truncation. advice_for_snapshot orders warnings as sanity +
        # partial["warnings"], so the label sits 4th here — old [:3]
        # truncation dropped it.
        partial_label = (
            "Chỉ nhận diện được 2/3 lõi — ô thứ 3 chưa rõ, tự đối chiếu thêm trên màn hình."
        )
        warnings68 = [
            "Vàng chưa đọc được — gợi ý dùng vàng mặc định 0.",
            "Cấp chưa đọc được — gợi ý dùng cấp mặc định 1.",
            "Shop có tên lạ 'Xyz' — bỏ khỏi gợi ý.",
            partial_label,
        ]
        assert "2/3 lõi" not in " | ".join(warnings68[:3])  # the label really is 4th (old code drops it)
        augments68 = [
            {"apiName": "DA_A", "name_en": "Augment A", "name_vi": "Lõi A", "desc": ""},
            {"apiName": "", "name_en": "?", "name_vi": "?", "desc": ""},
            {"apiName": "DA_B", "name_en": "Augment B", "name_vi": "Lõi B", "desc": ""},
        ]
        advice68 = {
            "mode": "augment_pick",
            "stage": "3-2",
            "comp": "Test Comp",
            "comp_avg": 4.5,
            "augments": augments68,
            "pick": 1,
            "warnings": warnings68,
            "ocr_status": "Shop đọc được 0/5 ô",
        }
        text68 = format_advice_text(advice68)
        assert "2/3 lõi" in text68, text68
        assert "Chọn lõi" in text68 and "Gợi ý chọn:" in text68
        print("[68/206] Partial-augment label OK (4th warning still shown in augment-pick mode)")

        # [69] Round-3 P2 (PC): overlay position is configurable via config_regions.json.
        with tempfile.TemporaryDirectory() as tmpdir69:
            missing69 = os.path.join(tmpdir69, "nope.json")
            assert load_overlay_position(missing69) == (20, 80)
            cfg69 = os.path.join(tmpdir69, "config_regions.json")
            with open(cfg69, "w", encoding="utf-8") as f:
                json.dump({"overlay_x": 100, "overlay_y": 200, "gold": [1, 2, 3, 4]}, f)
            assert load_overlay_position(cfg69) == (100, 200)
            with open(cfg69, "w", encoding="utf-8") as f:
                json.dump({"overlay_x": 300}, f)
            assert load_overlay_position(cfg69) == (300, 80)  # missing axis -> default
            with open(cfg69, "w", encoding="utf-8") as f:
                json.dump({"overlay_x": "100", "overlay_y": 200}, f)
            assert load_overlay_position(cfg69) == (20, 200)  # per-axis fallback, not a crash
            with open(cfg69, "w", encoding="utf-8") as f:
                f.write("{not json")
            assert load_overlay_position(cfg69) == (20, 80)
            with open(cfg69, "w", encoding="utf-8") as f:
                f.write("[1, 2, 3]")
            assert load_overlay_position(cfg69) == (20, 80)
        # Wiring: the PySide6 path actually reads the position (not just the helper).
        src_pyside = inspect.getsource(_ov._run_pyside6_overlay)
        assert "load_overlay_position()" in src_pyside
        assert "win.move(_overlay_x, _overlay_y)" in src_pyside
        assert "win.move(20, 80)" not in src_pyside
        print("[69/206] Overlay position OK (config parsing + PySide6 wiring, default 20, 80)")

        # [70] Round-3 P2 (PC): hotkey-failure warning text + wiring (helper is the
        # sandbox-testable part; PySide6 itself is not installed here).
        warn70 = hotkey_failure_warning("f9")
        assert "F9 không đăng ký được" in warn70, warn70
        assert "Ctrl+Q" in warn70
        assert "F10 không đăng ký được" in hotkey_failure_warning("f10")
        assert "hotkey_failure_warning(hotkey)" in src_pyside
        assert "label.setText(_warning)" in src_pyside
        assert "except Exception:\n            pass" not in src_pyside  # no bare swallow left on this path
        print("[70/206] Hotkey-failure warning OK (text + PySide6 wiring)")

        # [71] Round-3 P2 (code): Tk hotkey registration-timeout leak — code-reading
        # verification (Windows-only: the thread/RegisterHotKey path cannot run
        # on Linux; install_tk_win32_hotkey returns False before any thread).
        assert install_tk_win32_hotkey(object(), "f9", lambda: None) is False
        src_tk = inspect.getsource(install_tk_win32_hotkey)
        assert "if not registered.wait(timeout=2.0):" in src_tk
        timeout_branch = src_tk.split("if not registered.wait(timeout=2.0):", 1)[1]
        assert "stop.set()" in timeout_branch, "timeout path must stop the worker"
        assert "PostThreadMessageW" in timeout_branch, "timeout path must post WM_QUIT to the worker"
        assert timeout_branch.index("stop.set()") < timeout_branch.index("return False")
        print("[71/206] Tk hotkey timeout leak OK (code reading: stop + WM_QUIT before returning False; live Windows run still needed)")

        # [72] Round-3 P2 (safety): PySide6 Win32 hotkey is unregistered on quit —
        # code-reading verification (same Windows-only limitation as [71]).
        assert install_win32_hotkey(None, "f9", lambda: None) is False
        src_win32 = inspect.getsource(install_win32_hotkey)
        assert "aboutToQuit" in src_win32, "install_win32_hotkey must hook aboutToQuit"
        assert "UnregisterHotKey" in src_win32, "install_win32_hotkey must call UnregisterHotKey"
        assert "app._vn_hotkey_unregister" in src_win32
        print("[72/206] PySide6 hotkey unregister OK (code reading: aboutToQuit -> UnregisterHotKey; live Windows run still needed)")

        # [73] Round-3 P1 (PC): sanity-before-state ordering — advice_for_snapshot
        # with gold=500 produces the same plan as gold=None (no buy).
        coach73 = _r3m_make_coach()
        plan_bad_gold = main.advice_for_snapshot(coach73, _r3m_snap(500))["plan"]
        plan_no_gold = main.advice_for_snapshot(coach73, _r3m_snap(None))["plan"]
        assert "Vi" not in plan_bad_gold["buy"], (
            f"gold=500 still buys Vi: {plan_bad_gold}")
        assert plan_bad_gold == plan_no_gold, (
            f"gold=500 plan != gold=None plan:\n{plan_bad_gold}\n{plan_no_gold}")
        # Proof this fails on old code: old advice_for_snapshot built `state`
        # from the raw snapshot (gold=500) BEFORE sanitising, i.e. exactly this
        # direct call — and the raw call buys Vi.
        raw_state73 = {"stage": "4-2", "level": 7, "gold": 500, "hp": 78,
                       "board_max": 7, "board": [], "bench": [],
                       "waiting_items": [], "shop": [{"name": "Vi", "cost": 5}]}
        raw_plan73 = coach73.advise_round(raw_state73)["plan"]
        assert "Vi" in raw_plan73["buy"], (
            "sanity check broken: raw gold=500 state should buy Vi (old-code path)")
        print("[73/206] gold=500 -> same plan as gold=None (no buy); raw gold=500 still buys Vi (old-code path)")

        # [74] Round-3 P1 (safety): --allow-remote-server flag wiring.
        proc74 = subprocess.run(
            [sys.executable, str(Path(ROOT) / "main.py"), "--help"],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
            env={**os.environ, "PYTHONUTF8": "1"}, timeout=60)
        assert proc74.returncode == 0, proc74.stderr
        assert "--allow-remote-server" in proc74.stdout, proc74.stdout
        assert "localhost" in proc74.stdout, (
            "help should say the flag is the remote exception to localhost-only")
        # build_coach passes it through when the coach supports it.
        seen74: dict = {}

        class FakeCoach74:
            def __init__(self, store, server_url="http://127.0.0.1:8080",
                         allow_remote_server=False):
                seen74.update(server_url=server_url,
                              allow_remote_server=allow_remote_server)

        real_coach74 = main.HybridTFTCoach
        try:
            main.HybridTFTCoach = FakeCoach74  # type: ignore[assignment]
            main.build_coach(object(), "http://192.168.1.2:8080", True)
            assert seen74["allow_remote_server"] is True, seen74
            assert seen74["server_url"] == "http://192.168.1.2:8080", seen74
            main.build_coach(object(), "http://127.0.0.1:8080", False)
            assert seen74["allow_remote_server"] is False, seen74

            # A coach WITHOUT the parameter (pre-merge coach.py) must not
            # crash: the flag is silently unavailable, never silently enabled.
            class OldCoach74:
                def __init__(self, store, server_url="http://127.0.0.1:8080"):
                    seen74.update(server_url=server_url)

            main.HybridTFTCoach = OldCoach74  # type: ignore[assignment]
            seen74.clear()
            main.build_coach(object(), "http://127.0.0.1:8080", True)
            assert "allow_remote_server" not in seen74, seen74
        finally:
            main.HybridTFTCoach = real_coach74
        print("[74/206] --allow-remote-server in --help; passed through when supported, ignored (loopback-only) when not")

        # [75] Round-3 P2 (PC): print_screen_check primary-monitor selection —
        # the monitor containing (0,0) is used for the size check, not
        # monitors[1]; multi-monitor setups get an explicit warning.
        virtual75 = {"left": 0, "top": 0, "width": 4480, "height": 1440}
        # monitors[1] is a 1920x1080 SECONDARY display (left 1920); the primary
        # (contains 0,0) is 2560x1440. Old code read monitors[1] -> no warning.
        out75 = _r3m_run_screen_check([
            virtual75,
            {"left": 1920, "top": 0, "width": 1920, "height": 1080},
            {"left": 0, "top": 0, "width": 2560, "height": 1440},
        ])
        assert "CẢNH BÁO: màn hình chính không phải 1920x1080" in out75, out75
        assert "nhiều màn hình" in out75, out75
        # Single primary 1920x1080 -> no warning.
        out75b = _r3m_run_screen_check([
            virtual75,
            {"left": 0, "top": 0, "width": 1920, "height": 1080},
        ])
        assert "CẢNH BÁO" not in out75b, out75b
        # _primary_monitor fallback: no monitor contains (0,0) -> monitors[1].
        fallback75 = main._primary_monitor([
            virtual75,
            {"left": 100, "top": 100, "width": 1920, "height": 1080},
        ])
        assert fallback75 is not None and fallback75["left"] == 100, fallback75
        print("[75/206] Primary monitor is the one containing (0,0), not monitors[1]; multi-monitor warning shown")

        # [76] Round-4 P1-1: 3-item cap double-counts.
        # Old code FAIL: `len(held) + len(accepted) >= 3` counted every
        # accepted item twice (held.append + accepted.append), so a bare
        # unit could only ever receive 2 items and the 3rd was rejected
        # with a false "tướng đã đủ 3 đồ".
        six = ["Tear Of The Goddess", "Negatron Cloak",
               "Needlessly Large Rod", "Chain Vest",
               "Recurve Bow", "B.F. Sword"]
        bare = _r4c_base_state(
            board=[{"name": "Galio", "stars": 2, "items": []}],
            waiting_items=list(six))
        clean76, warns76 = coach.validate_and_enhance_plan(
            _r4c_empty_plan(carry="Galio", items={"Galio": ["Adaptive Helm", "Crownguard", "Giant Slayer"]}),
            bare, None)
        assert clean76["items"].get("Galio") == ["Adaptive Helm", "Crownguard", "Giant Slayer"], (clean76["items"], warns76)
        assert not any("đủ 3 đồ" in w for w in warns76), warns76
        # 1-held unit requesting 2 more -> both accepted.
        one_held = _r4c_base_state(
            board=[{"name": "Galio", "stars": 2, "items": ["Warmog's Armor"]}],
            waiting_items=["Tear Of The Goddess", "Negatron Cloak",
                           "Needlessly Large Rod", "Chain Vest"])
        clean76a, warns76a = coach.validate_and_enhance_plan(
            _r4c_empty_plan(carry="Galio", items={"Galio": ["Adaptive Helm", "Crownguard"]}),
            one_held, None)
        assert clean76a["items"].get("Galio") == ["Adaptive Helm", "Crownguard"], (clean76a["items"], warns76a)
        # The cap itself still holds: a 3-held unit gets nothing more.
        three_held = _r4c_base_state(
            board=[{"name": "Galio", "stars": 2, "items": ["Warmog's Armor", "Gargoyle Stoneplate", "Bramble Vest"]}],
            waiting_items=list(six))
        clean76b, warns76b = coach.validate_and_enhance_plan(
            _r4c_empty_plan(carry="Galio", items={"Galio": ["Giant Slayer"]}),
            three_held, None)
        assert clean76b["items"].get("Galio") in (None, []), clean76b["items"]
        assert any("đủ 3 đồ" in w for w in warns76b), warns76b
        # BiS repair path still works after the fix: carry holds 2, plan
        # asks for no items -> BiS suggests exactly 1 craftable (total 3).
        bis_state = _r4c_base_state(
            board=[{"name": "Galio", "stars": 2, "items": ["Warmog's Armor", "Bramble Vest"]}],
            waiting_items=["Chain Vest", "Negatron Cloak"])
        clean76c, warns76c = coach.validate_and_enhance_plan(
            _r4c_empty_plan(carry="Galio"), bis_state, None)
        assert clean76c["items"].get("Galio") == ["Gargoyle Stoneplate"], (clean76c["items"], warns76c)
        print("[76/206] 3-item cap OK (bare 2★ gets 3, 1-held gets 2 more, 3-held gets 0, BiS repair still suggests 1)")

        # [77] Round-4 P1-2: non-string items on a board/bench unit crash the validator.
        # Old code FAIL: AttributeError via held_by_unit ->
        # canonical_item_name -> strip_accents (int has no .replace), and
        # TypeError out of render_plan_prompt's ", ".join.
        junk = _r4c_base_state(
            board=[{"name": "Galio", "stars": 2, "items": [123, "Chain Vest", None]}],
            bench=[{"name": "Jhin", "stars": 1, "items": [456]}],
            waiting_items=[789, "B.F. Sword"])
        clean77, warns77 = coach.validate_and_enhance_plan(
            _r4c_empty_plan(carry="Galio", items={"Galio": ["Bramble Vest"]}),
            junk, None)
        assert isinstance(clean77, dict) and isinstance(warns77, list)
        prompt77 = coach.render_plan_prompt(junk, None)
        assert "Galio" in prompt77 and "Chain Vest" in prompt77
        adv77 = coach.advise_round(junk, use_llm=False)
        assert adv77["mode"] == "metatft_fallback" and adv77["plan"]
        traits77 = coach.compute_traits(
            [{"name": "Galio", "stars": 2, "items": [123]}], None)
        assert isinstance(traits77, dict) and traits77, traits77  # Galio's real traits, no crash on the int item
        norm77 = _normalise_state(junk)
        assert norm77["board"][0]["items"] == ["Chain Vest"], norm77["board"][0]["items"]
        assert norm77["bench"][0]["items"] == []
        assert norm77["waiting_items"] == ["B.F. Sword"]
        print("[77/206] Non-string items OK (validator + render + advise_round + compute_traits never raise)")

        # [78] Round-4 P1-3: a corrupt cache file bricks startup even when online.
        # Old code FAIL: JSONDecodeError out of _load_or_fetch's fresh-cache
        # branch (and the stale-fallback branch), then main.py's retry hit
        # the identical failing path and exited 1.
        import tft_vn_coach.metatft as _mtft78

        live_data78 = {}
        for key in ("lookup_vi", "comps_data", "comps_stats", "unit_items"):
            with open(os.path.join(tmpdir, f"set19_{key}.json"), encoding="utf-8") as f:
                live_data78[key] = json.load(f)

        def _fake_fetch78(url, timeout=15):
            # Dispatch on the real URL shapes (METATFT_URLS), not the
            # cache keys: the lookup URL is .../lookups/TFTSet19_...json.
            if "lookups" in url:
                return copy.deepcopy(live_data78["lookup_vi"])
            if "comps_stats" in url:
                return copy.deepcopy(live_data78["comps_stats"])
            if "comps_data" in url:
                return copy.deepcopy(live_data78["comps_data"])
            if "unit_items" in url:
                return copy.deepcopy(live_data78["unit_items"])
            raise RuntimeError(f"unexpected URL in mocked fetch: {url}")

        orig_fetch78 = _mtft78._fetch_json
        try:
            # Fresh corrupt cache: file mtime is now, inside the TTL.
            with tempfile.TemporaryDirectory() as cdir:
                shutil.copytree(tmpdir, cdir, dirs_exist_ok=True)
                with open(os.path.join(cdir, "set19_lookup_vi.json"), "w", encoding="utf-8") as f:
                    f.write("{corrupt json")
                _mtft78._fetch_json = _fake_fetch78
                store_c = MetaTFTStore(cache_dir=cdir, set_num=19)
                stats_c = store_c.sync(force_refresh=False)
                assert stats_c["units"] >= 50 and stats_c["comps"] >= 10, stats_c
                with open(os.path.join(cdir, "set19_lookup_vi.json"), encoding="utf-8") as f:
                    assert json.load(f) == live_data78["lookup_vi"]  # refetch rewrote the cache
            # Stale corrupt cache: mtime 2 days old, past every TTL.
            with tempfile.TemporaryDirectory() as cdir:
                shutil.copytree(tmpdir, cdir, dirs_exist_ok=True)
                corrupt_path = os.path.join(cdir, "set19_lookup_vi.json")
                with open(corrupt_path, "w", encoding="utf-8") as f:
                    f.write("{corrupt json")
                import time as _time
                old = _time.time() - 2 * 24 * 3600
                os.utime(corrupt_path, (old, old))
                _mtft78._fetch_json = _fake_fetch78
                store_s = MetaTFTStore(cache_dir=cdir, set_num=19)
                stats_s = store_s.sync(force_refresh=False)
                assert stats_s["units"] >= 50 and stats_s["comps"] >= 10, stats_s
            # Corrupt cache + fetch failure must surface the FETCH error,
            # not a JSONDecodeError masking it.
            with tempfile.TemporaryDirectory() as cdir:
                shutil.copytree(tmpdir, cdir, dirs_exist_ok=True)
                with open(os.path.join(cdir, "set19_lookup_vi.json"), "w", encoding="utf-8") as f:
                    f.write("{corrupt json")
                import time as _time
                old = _time.time() - 2 * 24 * 3600
                os.utime(os.path.join(cdir, "set19_lookup_vi.json"), (old, old))

                def _boom78(url, timeout=15):
                    raise RuntimeError("network down")

                _mtft78._fetch_json = _boom78
                store_b = MetaTFTStore(cache_dir=cdir, set_num=19)
                try:
                    store_b.sync(force_refresh=False)
                    raise AssertionError("corrupt cache + dead network should still raise")
                except RuntimeError as ex:
                    assert "network down" in str(ex), ex
                except json.JSONDecodeError as ex:  # noqa: BLE001
                    raise AssertionError(f"stale corrupt cache masked the fetch error as JSON: {ex}")
        finally:
            _mtft78._fetch_json = orig_fetch78
        print("[78/206] Corrupt cache OK (fresh + stale refetch via network; corrupt + offline raises the fetch error)")

        # [79] Round-4 P2-2: render_augment_prompt KeyError on name_en.
        # Old code FAIL: aug['name_en'] raised KeyError for a record with
        # only apiName (+ desc).
        p79 = coach.render_augment_prompt("2-1", [{"apiName": "DA_X", "desc": "d"}], None)
        assert "?" in p79, p79
        p79b = coach.render_augment_prompt(
            "2-1", [{"apiName": "DA_X", "name_vi": "Lõi X", "desc": "d"}], None)
        assert "Lõi X" in p79b, p79b
        print("[79/206] render_augment_prompt name fallback OK (? then name_vi)")

        # [80] Round-4 P2-3 + Wave 2.1: choose_augment(None/[]) returns None (no TypeError, no blind pick).
        assert coach.choose_augment(None) is None
        assert coach.choose_augment([]) is None
        print("[80/206] choose_augment(None/[]) OK (returns None, no TypeError)")

        # [81] Round-4 P2-4: _normalise_state doesn't clamp negative level/stars.
        # Old code FAIL: level=-5 passed through (board_max=-5) and the
        # validator warned nonsense "vượt tối đa -5"; stars=-1 passed through.
        norm81 = _normalise_state({"level": -5, "board_max": -3,
                                   "board": [{"name": "Galio", "stars": -1, "items": []}],
                                   "bench": [{"name": "Jhin", "stars": 99}]})
        assert norm81["level"] == 1 and norm81["board_max"] == 1, norm81
        assert norm81["board"][0]["stars"] == 1, norm81["board"][0]
        assert norm81["bench"][0]["stars"] == 3, norm81["bench"][0]
        assert _normalise_state({"level": 0})["level"] == 1
        _, warns81 = coach.validate_and_enhance_plan(
            _r4c_empty_plan(), _r4c_base_state(level=-5, board_max=-3), None)
        assert not any("-5" in w or "-3" in w for w in warns81), warns81
        print("[81/206] Negative level/stars clamped OK (level>=1, stars 1..3, no 'vượt tối đa -5')")

        # [82] Round-4 P2-5: comp_details cache survives a patch change.
        # Old code FAIL: sync()'s patch-change block refetched
        # lookup/comps/unit_items but not comp_details_*, so a stale
        # frontline was served cache-only for up to 12h after a patch.
        with tempfile.TemporaryDirectory() as cdir82:
            shutil.copytree(tmpdir, cdir82, dirs_exist_ok=True)
            seeded82 = []
            for comp in store.comps[:3]:
                api = next(a for a, n in store.api_to_unit_en.items() if n == comp.units_en[0])
                payload = {"results": {"positioning": {"units": {
                    api: {"positions": [{"cell": "cell_25", "count": 100}]}
                }}}}
                with open(os.path.join(cdir82, f"set19_comp_details_{comp.cluster_id}.json"),
                          "w", encoding="utf-8") as f:
                    json.dump(payload, f)
                seeded82.append(f"set19_comp_details_{comp.cluster_id}.json")
            assert all(os.path.isfile(os.path.join(cdir82, n)) for n in seeded82)
            with open(os.path.join(cdir82, "set19_cache_meta.json"), "w", encoding="utf-8") as f:
                json.dump({"patch": "19.0FAKE", "saved_at": 0}, f)
            _mtft78._fetch_json = _fake_fetch78
            try:
                store82 = MetaTFTStore(cache_dir=cdir82, set_num=19)
                stats82 = store82.sync(force_refresh=False)
                assert stats82["patch"] != "19.0FAKE", stats82
            finally:
                _mtft78._fetch_json = orig_fetch78
            left82 = [n for n in os.listdir(cdir82) if n.startswith("set19_comp_details_")]
            assert left82 == [], left82
        print("[82/206] Patch change clears comp_details cache OK (stale frontline files deleted)")

        # [83] Round-4 P2-6: PrefetchResult counts already-frontlined comps in
        # .warmed but in neither split.
        # Old code FAIL: PrefetchResult had no .already attribute
        # (AttributeError), so a second prefetch printed "0 đọc từ cache,
        # 0 tải mới — tổng 15" with no way to say 15 were already warm.
        assert PrefetchResult(5, fetched=2, from_cache=1).already == 2
        assert PrefetchResult(3, already=3).already == 3
        with tempfile.TemporaryDirectory() as cdir83:
            shutil.copytree(tmpdir, cdir83, dirs_exist_ok=True)
            store83 = MetaTFTStore(cache_dir=cdir83, set_num=19)
            store83.sync(force_refresh=False)
            for comp in store83.comps[:3]:
                api = next(a for a, n in store83.api_to_unit_en.items() if n == comp.units_en[0])
                payload = {"results": {"positioning": {"units": {
                    api: {"positions": [{"cell": "cell_25", "count": 100}]}
                }}}}
                with open(store83._cache_path(f"comp_details_{comp.cluster_id}"),
                          "w", encoding="utf-8") as f:
                    json.dump(payload, f)

            def _boom83(url, timeout=15):
                raise RuntimeError("network down — must not be called, cache is fresh")

            _mtft78._fetch_json = _boom83
            try:
                res83 = store83.prefetch_comp_details(limit=3)
                assert res83 == 3 and res83.warmed == 3, res83
                assert res83.already == 0 and res83.fetched == 0 and res83.from_cache == 3, res83
                for comp in store83.comps[:3]:
                    store83.enrich_comp_with_details(comp, allow_network=False)
                    assert comp.frontline, comp
                res83b = store83.prefetch_comp_details(limit=3)
                assert res83b.already == res83.warmed == 3, res83b
                assert res83b.fetched == 0 and res83b.from_cache == 0, res83b
                assert int(res83b) == 3  # int-compat: value is still warmed
            finally:
                _mtft78._fetch_json = orig_fetch78
        print("[83/206] PrefetchResult.already OK (2nd prefetch: already==1st warmed, fetched==from_cache==0)")

        # [84] Round-4 P2-8: indexing assumes typed JSON.
        # Old code FAIL: float("abc") / int("zz") / .get on a list /
        # strip_accents on an int raised out of _index_lookup/_index_comps
        # on valid-JSON-wrong-type data.
        s84 = MetaTFTStore(cache_dir=tempfile.mkdtemp(), set_num=19)
        bad_lookup = {
            "traits": ["notadict", {"apiName": "T1", "en_name": 42},
                       {"apiName": "T2", "en_name": "Trait Two"}],
            "units": [123, {"apiName": 7, "en_name": ["X"]},
                      {"apiName": "DA_Galio19", "en_name": "Galio", "cost": "five",
                       "traitApiNames": "KDA", "name": 99},
                      {"apiName": "DA_Jhin19", "en_name": "Jhin", "cost": 4,
                       "traitApiNames": ["T2"]}],
            "items": ["x",
                      {"apiName": "I1", "en_name": "Item One", "composition": "oops",
                       "tags": "component"},
                      {"apiName": "I2", "en_name": "Component A", "tags": ["component"]}],
            "augments": [None, {"apiName": None, "en_name": 7},
                         {"apiName": "DA_A", "en_name": "Aug A", "desc": ["x"]}],
        }
        s84._index_lookup(bad_lookup)  # must not raise
        assert s84.api_to_unit_en.get("DA_Jhin19") == "Jhin"
        assert s84.api_to_trait_en.get("T2") == "Trait Two"
        assert "Aug A" in s84.augment_by_en_name
        assert "Component A" in s84.component_names_en
        assert s84.index_warnings, "bad entries must be noted, not dropped silently"
        bad_comps = {"results": {"data": {"cluster_details": {
            "1": {"units_string": 123, "name": "oops", "overall": "bad",
                  "top_augments": "x", "builds": "y", "name_string": 5},
            "2": {"units_string": "DA_Jhin19",
                  "name": [{"type": "trait", "name": "T2"}],
                  "overall": {"avg": "abc", "count": "zz"},
                  "top_augments": [{"name": 5}], "builds": "nope"},
            # Round-5 post-review (P2-4, safety): cluster_id flows into
            # the comp_details cache key and URL — only digit ids are
            # accepted (live ids are "430000"); this one must be skipped.
            "abc": {"units_string": "DA_Jhin19",
                    "name": [{"type": "trait", "name": "T2"}],
                    "overall": {"avg": 4.0, "count": 10},
                    "top_augments": [], "builds": []},
        }}}}
        s84._index_comps(bad_comps, {"resolved_patch": "notadict"})  # must not raise
        assert len(s84.comps) == 2, s84.comps
        assert all(c.avg_place == 4.5 and c.play_count == 0 for c in s84.comps), s84.comps
        assert s84.comps[1].top_augments_api == [], s84.comps[1].top_augments_api
        assert any("abc" in w and "cluster_id" in w for w in s84.index_warnings), s84.index_warnings
        s84._index_comps(["not", "a", "dict"], "also-not-a-dict")  # must not raise
        assert s84.comps == []
        s84._index_unit_items({"units": "nope"})  # must not raise
        s84._index_lookup("not a dict")  # must not raise
        assert s84.api_to_unit_en == {}, s84.api_to_unit_en
        print("[84/206] Wrong-typed indexing OK (bad rows skipped with notes, valid rows kept, defaults applied)")

        # [85] Round-4 P2-13: _validate_server_url accepts scheme-relative URLs.
        # Old code FAIL: "//127.0.0.1:8080" passed the loopback check
        # (urlparse finds the host) and was stored verbatim, failing only
        # later in requests with MissingSchema.
        for bad in ("//127.0.0.1:8080", "//localhost:8080", "127.0.0.1:8080",
                    "ftp://127.0.0.1:8080", "not a url"):
            try:
                HybridTFTCoach(store, server_url=bad)
            except ValueError:
                pass
            else:
                raise AssertionError(f"scheme-less/non-http URL accepted: {bad}")
        assert HybridTFTCoach(store, server_url="http://127.0.0.1:8080").server_url == "http://127.0.0.1:8080"
        assert HybridTFTCoach(store, server_url="https://127.0.0.1:8080").server_url == "https://127.0.0.1:8080"
        # Round-5 post-review (P2-5, code): a rejected --server URL used
        # to surface as a bare traceback from _build_coach. main.py must
        # print the refusal cleanly and exit 1 (no "Traceback" in stderr).
        bad_cli85 = subprocess.run(
            [sys.executable, os.path.join(ROOT, "main.py"), "--server",
             "http://evil.com:8080", "--demo"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env={**os.environ, "PYTHONUTF8": "1"}, timeout=120, cwd=ROOT)
        assert bad_cli85.returncode == 1, bad_cli85.returncode
        assert "Traceback" not in bad_cli85.stderr, bad_cli85.stderr[-500:]
        assert "Lỗi URL llama-server" in bad_cli85.stderr, bad_cli85.stderr[-500:]
        print("[85/206] Server URL scheme enforcement OK (//host and scheme-less rejected, http(s) accepted)")

        # [86] Round-4 P2-11: fake mss leaks (helper round-trip).
        # Old code FAIL: _r3o_install_fake_mss returned None and never
        # restored sys.modules["mss"], so the fake leaked past the check.
        # (Ported: the standalone file imported tests.test_all as _ta; here
        # the helpers are module-level, called directly.)
        prev_before86 = sys.modules.get("mss")
        prev86 = _r3o_install_fake_mss()
        assert prev86 is prev_before86
        assert sys.modules.get("mss") is not None and hasattr(sys.modules["mss"], "mss")
        _r3o_restore_fake_mss(prev86)
        assert sys.modules.get("mss") is prev_before86
        # None-prev path: no mss installed -> install -> restore pops it.
        sys.modules.pop("mss", None)
        prev86b = _r3o_install_fake_mss()
        assert prev86b is None
        _r3o_restore_fake_mss(prev86b)
        assert "mss" not in sys.modules
        # _r3o_make_reader returns (reader, prev) and the reader is usable
        # while the fake is installed, restorable afterwards.
        reader86, prev86c = _r3o_make_reader(lambda im: "")
        assert sys.modules.get("mss") is not None
        assert reader86.regions.get("shop_1") is not None
        _r3o_restore_fake_mss(prev86c)
        # prev86c was None here (mss was popped before _make_reader), so the
        # restore popped the fake; put back whatever was installed before
        # this check — the [7] suite fake in the merged suite, or nothing
        # when this check runs standalone. (Merged-suite note: with the [7]
        # fake still installed, prev_before86 is that fake, not None, so a
        # bare `is prev_before86` assert on the popped state would fail.)
        if prev_before86 is None:
            assert "mss" not in sys.modules
        else:
            sys.modules["mss"] = prev_before86
            assert sys.modules.get("mss") is prev_before86
        print("[86/206] Fake-mss install/restore OK (prev returned, restore pops or puts back)")

        # [87] Round-4 P2-12: [63] comment misattributes the shared-store hazard.
        # Old code FAIL: the comment blamed [21]'s prefetch call for the
        # top-3 warm-up — prefetch never assigns frontline; the hazard is
        # advise_round -> enrich_comp_with_details in [21].
        # (Note: this check's own comments must NOT contain the old
        # misattributing phrase, or the `not in src` assertion below would
        # trip on itself after the merge.)
        src87 = Path(ROOT, "tests", "test_all.py").read_text(encoding="utf-8")
        # The old phrase is built dynamically (split literal) so this check
        # does not trip on its own source line after the merge.
        old_phrase87 = "already prefetched the top " + "3 comps"
        assert old_phrase87 not in src87, "stale [63] comment still present"
        block87 = src87[src87.index("# [63]"):src87.index("# [63]") + 1200]
        assert "enrich_comp_with_details" in block87, block87
        assert "Prefetch itself never assigns frontline" in block87, block87
        print("[87/206] [63] comment attribution OK (hazard is enrich_comp_with_details, not prefetch)")

        # [88] Round-4 P1-1 (rewritten round-5): run.bat version detection —
        # probe simulation + file text. Old code failed 3 ways: (a) "Python
        # 3.12 not found!" false-positived (tokens=2 of the error line is
        # "3.12"); (b) the 3.13 branch set PY=py -3.12 and there was no
        # py -3.13 probe; (c) 3.14+ was rejected (only 3.12/3.13 prefixes
        # accepted) although README said "3.12+". Round-5 reverses (c) on
        # purpose: rapidocr-onnxruntime 1.4.4 Requires-Python >=3.6,<3.13,
        # so NO version installs on 3.14 — the probe now caps at 3.13 and
        # README says "Python 3.12–3.13".
        assert _r4p_probe_accepts("") is False, "Store stub (empty output) must be rejected"
        assert _r4p_probe_accepts("Python 3.12 not found!") is False, (
            "launcher error line must be rejected, not read as 3.12")
        assert _r4p_probe_accepts("Python 3.14.0") is False, "3.14 must be rejected"
        assert _r4p_probe_accepts("Python 3.15.0") is False, "3.15 must be rejected"
        assert _r4p_probe_accepts("Python 3.13.5") is False, (
            "3.13 must be rejected: rapidocr-onnxruntime 1.4.4 Requires-Python <3.13")
        assert _r4p_probe_accepts("Python 3.12.7") is True
        assert _r4p_probe_accepts("Python 3.11.9") is False, "3.11 must be rejected"
        assert _r4p_probe_accepts("Python 3.12rc1") is False, "non-numeric minor must be rejected"
        assert _r4p_probe_accepts("Python 3.13rc1") is False, "non-numeric minor must be rejected"
        # Old logic gets the two key cases backwards:
        assert _r4p_old_probe_accepts("Python 3.12 not found!") is True, (
            "old logic false-positives on the launcher error (this is the bug)")
        assert _r4p_old_probe_accepts("Python 3.14.0") is False, (
            "old logic rejects a valid 3.14 (this is the bug)")
        # Candidate selection across machine shapes:
        assert _r4p_select_candidate({
            "py -3.12": "Python 3.12 not found!",
            "python": "Python 3.14.0",
        }) is None, "3.14-only PC must select nothing"
        assert _r4p_select_candidate({
            "py -3.12": "Python 3.12 not found!",
            "python": "Python 3.15.0",
        }) is None, "3.15-only PC must select nothing"
        assert _r4p_select_candidate({
            "py -3.12": "Python 3.12 not found!",
            "python": "Python 3.13.5",
        }) is None, "3.13-only PC must select nothing (rapidocr requires <3.13)"
        assert _r4p_select_candidate({
            "py -3.12": "Python 3.12.7",
            "python": "Python 3.12.7",
        }) == "py -3.12", "3.12-only PC must pick py -3.12"
        assert _r4p_select_candidate({
            "py -3.12": "", "python": "",
        }) is None, "Store-stub-only PC must select nothing"
        assert _r4p_select_candidate({
            "py -3.12": "Python 3.12 not found!",
            "python": "Python 3.11.9",
        }) is None, "3.11-only PC must select nothing"
        # run.bat file text: new probes present, typo gone, downstream gate kept.
        with open(os.path.join(ROOT, "run.bat"), encoding="utf-8") as f:
            bat88 = f.read()
        for probe in ('call :probe_py "py -3.12"',
                      'call :probe_py "python"', ":probe_py",
                      "tokens=1,2,3", 'if not "%PYTOK%"=="Python" exit /b 1',
                      "if defined PYTOK3 exit /b 1", "if %PYMINOR% GEQ 12",
                      "if %PYMINOR% GEQ 12 if %PYMINOR% LEQ 12",
                      'findstr /R "^[0-9][0-9]*$"'):
            assert probe in bat88, f"run.bat missing: {probe}"
        for gone in ('call :probe_py "py -3.13"', 'call :probe_py "py -3.14"', 'call :probe_py "py -3"'):
            assert gone not in bat88, f"run.bat must not probe: {gone}"
        assert 'set "PY=py -3.12"' not in bat88, "typo line (3.13 branch setting py -3.12) survives"
        assert bat88.index("exit /b 0") < bat88.index("\n:probe_py"), (
            "main flow must exit before falling into the :probe_py subroutine")
        assert "(3, 12) <= sys.version_info < (3, 13)" in bat88, "downstream version gate must cap at <3.13"
        assert "Can Python 3.12" in bat88, "gate failure message must name Python 3.12"
        # Round-5 post-review (P2-7, PC): UNC guard at the top — cmd
        # cannot cd to a UNC path, so a network-drive launch must fail
        # with the UNC message, not a cryptic pip/path error.
        assert 'if "%_COACH_DIR:~0,2%"=="\\\\"' in bat88, "run.bat must have the UNC guard"
        assert "duong dan mang (UNC)" in bat88, "UNC guard must name the UNC problem"
        assert bat88.index("UNC") < bat88.index("cd /d %~dp0"), "UNC guard must run before cd"
        print("[88/206] run.bat probe OK (launcher-error false positive fixed; "
              "3.12 probe only, minor==12, 3.13+ rejected; "
              "Store stub rejected; downstream gate capped <3.13; UNC guard)")

        # [89] Round-4 P2-1 (code): Tk fallback uses the configurable overlay position.
        # Old code hardcoded root.geometry("440x230+20+80") and ignored
        # overlay_x/overlay_y in config_regions.json.
        src_tk_overlay = inspect.getsource(_ov._run_tk_overlay)
        assert "load_overlay_position()" in src_tk_overlay, "Tk path must call load_overlay_position()"
        assert 'f"440x230+{_ox}+{_oy}"' in src_tk_overlay, "geometry must be built from the loaded position"
        assert '"440x230+20+80"' not in src_tk_overlay, "hardcoded geometry survives"
        cfg_path89 = os.path.join(ROOT, "config_regions.json")
        had_cfg89 = os.path.exists(cfg_path89)
        backup89 = cfg_path89 + ".r4p-bak" if had_cfg89 else None
        if backup89:
            shutil.copy(cfg_path89, backup89)
        try:
            with open(cfg_path89, "w", encoding="utf-8") as f:
                json.dump({"overlay_x": 300, "overlay_y": 400}, f)
            created89 = _r4p_install_fake_tkinter()
            _ov._run_tk_overlay(lambda: {}, "f9")
            assert created89["root"].geometry_arg == "440x230+300+400", (
                f"Tk geometry ignored config: {created89['root'].geometry_arg}")
            os.remove(cfg_path89)
            created89b = _r4p_install_fake_tkinter()
            _ov._run_tk_overlay(lambda: {}, "f9")
            assert created89b["root"].geometry_arg == "440x230+20+80", (
                f"default geometry wrong: {created89b['root'].geometry_arg}")
        finally:
            sys.modules.pop("tkinter", None)
            if backup89:
                shutil.move(backup89, cfg_path89)
            elif os.path.exists(cfg_path89):
                os.remove(cfg_path89)
        print("[89/206] Tk overlay position OK (config 300,400 used; default 20,80 when absent)")

        # [90] Round-4 P2-7 (code): format_advice_text survives a non-int pick.
        # Old code `if pick and 1 <= pick <= len(augments)` raised TypeError on
        # pick="1" (str vs int comparison).
        for bad_pick in ("1", 1.5, True, None):
            text90 = format_advice_text(_r4p_augment_advice(bad_pick))
            assert "Gợi ý chọn:" not in text90, f"non-int pick {bad_pick!r} produced a pick line"
        text90b = format_advice_text(_r4p_augment_advice(2))
        assert "Gợi ý chọn: 2) Aug B" in text90b, text90b
        assert "2) Aug B ← chọn" in text90b, text90b
        print("[90/206] Non-int pick OK (no crash, no pick line; valid int pick still shown)")

        # [91] Round-4 P2-9 (code): lock-held vs lock-error are distinct.
        # Old code returned None on ANY error, so main printed "Coach đã chạy
        # rồi" for e.g. a read-only data dir.
        tmp91 = tempfile.mkdtemp()
        blocker91 = os.path.join(tmp91, "blocker")
        open(blocker91, "w").close()
        err91 = main.acquire_single_instance_lock(os.path.join(blocker91, "coach.lock"))
        assert isinstance(err91, main._SingleInstanceLockError), f"expected lock error, got {err91!r}"
        msg91 = main._single_instance_lock_message(err91)
        assert "Không tạo được khóa phiên đơn" in msg91, msg91
        assert "Coach đã chạy rồi" not in msg91, msg91
        assert "kiểm tra quyền ghi" in msg91, msg91
        held_msg91 = main._single_instance_lock_message(None)
        assert "Coach đã chạy rồi" in held_msg91, held_msg91
        lock91 = os.path.join(tmp91, "coach.lock")
        h91 = main.acquire_single_instance_lock(lock91)
        assert h91 is not None and not isinstance(h91, main._SingleInstanceLockError), h91
        assert main._single_instance_lock_message(h91) is None
        code91 = (
            "import sys; sys.path.insert(0, %r); "
            "from main import acquire_single_instance_lock; "
            "print(acquire_single_instance_lock(%r) is None)"
        ) % (ROOT, lock91)
        out91 = subprocess.run([sys.executable, "-c", code91],
                               capture_output=True, text=True, timeout=30)
        assert out91.stdout.strip() == "True", out91.stdout + out91.stderr
        h91.close()
        h91b = main.acquire_single_instance_lock(lock91)
        assert h91b is not None and not isinstance(h91b, main._SingleInstanceLockError), h91b
        h91b.close()
        print("[91/206] Lock error vs held OK (error message distinct; held still "
              "says already-running; lock releasable)")

        # [92] Round-4 P2-8 (PC): Tk fallback shows the hotkey-failure warning.
        # Old code ignored _bind_tk_hotkey's return, so when both the Win32
        # registration and the window binding failed nothing was printed.
        assert "hotkey_failure_warning" in src_tk_overlay, "Tk path must reference hotkey_failure_warning"
        assert "text_var.set(_tk_warning)" in src_tk_overlay, "Tk path must show the warning in the label"
        warn92 = hotkey_failure_warning("f9")
        assert "F9 không đăng ký được" in warn92 and "Ctrl+Q" in warn92, warn92
        try:
            created92 = _r4p_install_fake_tkinter(bind_raises=True)
            err92 = io.StringIO()
            with contextlib.redirect_stderr(err92):
                _ov._run_tk_overlay(lambda: {}, "f9")
            assert created92["text_var"].get() == warn92, (
                f"Tk label not replaced by warning: {created92['text_var'].get()!r}")
            assert "[overlay]" in err92.getvalue(), err92.getvalue()
            assert "F9 không đăng ký được" in err92.getvalue(), err92.getvalue()
        finally:
            sys.modules.pop("tkinter", None)
        # Round-5 post-review (P2-5, PC): Win32 registration failed but
        # the window binding succeeded — F9 then only fires while the
        # overlay has focus. The overlay must warn (label + console),
        # not silently keep saying "Nhấn [F9]". (On Linux the Win32 path
        # always fails, so bind_raises=False reproduces the partial case.)
        try:
            created92b = _r4p_install_fake_tkinter(bind_raises=False)
            err92b = io.StringIO()
            with contextlib.redirect_stderr(err92b):
                _ov._run_tk_overlay(lambda: {}, "f9")
            label92b = created92b["text_var"].get()
            assert "F9 chỉ hoạt động khi cửa sổ overlay đang focus" in label92b, label92b
            assert "Nhấn nút bên dưới" in label92b, "ready text must be kept alongside the warning"
            assert "[overlay]" in err92b.getvalue() and "không đăng ký được" in err92b.getvalue(), err92b.getvalue()
        finally:
            sys.modules.pop("tkinter", None)
        print("[92/206] Tk hotkey-failure warning OK (label + console, button still works; "
              "partial global-failure case warns too)")

        # [93] Round-4 P2-7 (safety): hotkey-cleanup gaps — code reading, same
        # Windows-only limitation as test_all.py [71]/[72].
        # (a) Tk timeout race: old code posted WM_QUIT once with no retry/join.
        src_tk_hotkey93 = inspect.getsource(_ov.install_tk_win32_hotkey)
        timeout_branch93 = src_tk_hotkey93.split("if not registered.wait(timeout=2.0):", 1)[1]
        assert "for _attempt in range" in timeout_branch93, "timeout path must retry the WM_QUIT post"
        assert "thread.join(timeout=" in timeout_branch93, "timeout path must join between attempts"
        assert "PostThreadMessageW" in timeout_branch93
        assert timeout_branch93.index("PostThreadMessageW") < timeout_branch93.index("thread.join(timeout=")
        # (b) PySide6 `keyboard` fallback: old code never unhooked on quit.
        src_ps93 = inspect.getsource(_ov._run_pyside6_overlay)
        assert "unhook_all_hotkeys" in src_ps93, "keyboard fallback must unhook on quit"
        assert "hasattr(keyboard" in src_ps93, "unhook must be guarded for a missing keyboard package"
        assert "aboutToQuit" in src_ps93, "unhook must be wired to aboutToQuit"
        assert "_vn_keyboard_unhook" in src_ps93, "unhook callback reference must be kept alive"
        # (c) Round-5 fix (P1-1, safety): the CLOSE path had the same gap
        # the timeout path had before round 4 — a single WM_QUIT post with
        # no retry/join. Old code FAIL: _safe_destroy posted once and
        # called _orig_destroy() immediately, so the worker's UnregisterHotKey
        # was not guaranteed to run before the window was gone. _on_close
        # calls root.destroy() (i.e. _safe_destroy), so it inherits the loop.
        safe93 = src_tk_hotkey93.split("def _safe_destroy", 1)[1].split(
            "root.destroy = _safe_destroy", 1)[0]
        assert "for _attempt in range(5):" in safe93, "close path must retry the WM_QUIT post"
        assert "thread.join(timeout=0.2)" in safe93, "close path must join between attempts"
        assert safe93.index("PostThreadMessageW") < safe93.index("thread.join(timeout=0.2)")
        assert "_orig_destroy()" in safe93, "close path must still destroy the window"
        on_close93 = src_tk_hotkey93.split("def _on_close", 1)[1]
        assert "root.destroy()" in on_close93, "_on_close must go through root.destroy() (_safe_destroy)"
        print("[93/206] Hotkey cleanup OK (code reading: Tk WM_QUIT retry+join on "
              "timeout AND close paths; PySide6 keyboard unhook on quit; live Windows run still needed)")

        # [94] Round-4 P2-1 (safety): stale word "tier" removed from the live docstring.
        # Old docstring said "the player gets tier/direction for the known two"
        # although no tier is shown anywhere since the r3 removal.
        src_adv94 = inspect.getsource(main.advice_for_snapshot)
        assert "tier/direction" not in src_adv94, "stale 'tier/direction' survives in the docstring"
        # The sentence wraps across a source line, so normalise whitespace first.
        assert "the pick among the two known augments" in " ".join(src_adv94.split()), src_adv94
        print("[94/206] Docstring 'tier' removed OK")

        # [95] Round-4 P2-6 (code): prefetch print includes the already-warmed count.
        # Old inline print had no already count: with fetched=from_cache=0 and
        # already>0 it printed "0 ... 0 tải mới — tổng N ..." with N appearing
        # from nowhere.
        assert "_format_prefetch_line(n)" in inspect.getsource(main.main), (
            "main() must print via _format_prefetch_line")
        n95a = PrefetchResult(10, fetched=4, from_cache=6)
        line95a = main._format_prefetch_line(n95a)
        assert line95a == ("[MetaTFT] Vị trí hàng trước: 6 đội hình đọc từ cache, "
                           "4 tải mới — tổng 10 đội hình top đã có dữ liệu hàng trước trong cache."), line95a
        assert "(+" not in line95a, "no suffix when nothing was already warm"
        n95b = PrefetchResult(15, fetched=3, from_cache=2)
        n95b.already = 10  # simulate agent D's .already attribute
        line95b = main._format_prefetch_line(n95b)
        assert line95b.startswith("[MetaTFT] Vị trí hàng trước: 2 đội hình đọc từ cache, "
                                  "3 tải mới — tổng 15 đội hình top đã có dữ liệu hàng trước trong cache."), line95b
        assert "(+ 10 đã có sẵn)" in line95b, line95b
        n95c = PrefetchResult(7, fetched=0, from_cache=0)
        n95c.already = 7
        line95c = main._format_prefetch_line(n95c)
        assert "(+ 7 đã có sẵn)" in line95c, line95c
        assert "0 đội hình đọc từ cache" in line95c and "0 tải mới" in line95c, line95c
        # Round-5 post-review (P2-5, safety): a prefetch failure used to
        # be swallowed silently (except Exception: pass) — frontline just
        # stayed empty with no trace. main() must log one line.
        src_main95 = inspect.getsource(main.main)
        assert "Prefetch comp_details thất bại" in src_main95, "prefetch failure must be logged"
        print("[95/206] Prefetch line OK (new sentence: cache-only wording, no "
              "frontline claim; already-warm count appended; 0/0 case claims no download or cache read)")

        # [96] Round-5 P1-2 (code): _index_lookup crashes on wrong-typed `tags`.
        # Old code FAIL: set([{"a": 1}]) raises TypeError: unhashable
        # type: 'dict' out of metatft.py:778.
        s96 = MetaTFTStore(cache_dir=tempfile.mkdtemp(), set_num=19)
        s96._index_lookup({"items": [{"apiName": "I1", "en_name": "Item One",
                                     "tags": [{"a": 1}]}]})  # must not raise
        assert s96.api_to_item_en.get("I1") == "Item One"
        assert "Item One" not in s96.component_names_en
        s96._index_lookup({"items": [{"apiName": "I2", "en_name": "Item Two",
                                     "tags": ["component", {"a": 1}, 42, None]}]})
        assert "Item Two" in s96.component_names_en, "string tags must still count"
        s96._index_lookup({"items": [{"apiName": "I3", "en_name": "Item Three",
                                     "tags": "component"}]})
        assert "Item Three" not in s96.component_names_en, (
            "a bare string is not a tag list — its characters must not count")
        print("[96/206] Unhashable/mixed tags OK (dict/int tags dropped, string tags kept)")

        # [97] Round-5 P1-3 (code): _index_unit_items crashes on unhashable `itemName`.
        # Old code FAIL: api_to_item_en.get(["x"]) raises TypeError:
        # unhashable type: 'list' out of metatft.py:949.
        s97 = MetaTFTStore(cache_dir=tempfile.mkdtemp(), set_num=19)
        s97.api_to_unit_en = {"DA_Galio19": "Galio"}
        s97.api_to_item_en = {"I1": "Item One"}
        s97._index_unit_items({"units": {"DA_Galio19": {"items": [
            {"itemName": ["x"]}, {"itemName": {"a": 1}}, {"itemName": 42},
            {"itemName": "I1"}]}}})  # must not raise
        assert s97.unit_bis_items.get("Galio") == ["Item One"], s97.unit_bis_items
        assert len(s97.index_warnings) >= 3, "non-string itemNames must be noted"
        # Round-5 post-review (P2-6, code): a dict-typed `items` was
        # skipped silently, unlike the note-per-drop pattern elsewhere.
        s97b = MetaTFTStore(cache_dir=tempfile.mkdtemp(), set_num=19)
        s97b.api_to_unit_en = {"DA_Galio19": "Galio"}
        s97b._index_unit_items({"units": {"DA_Galio19": {"items": {"a": 1}}}})
        assert s97b.unit_bis_items.get("Galio") is None
        assert any("items không phải list" in w for w in s97b.index_warnings), s97b.index_warnings
        print("[97/206] Unhashable itemName OK (list/dict/int names skipped with notes, valid kept)")

        # [98] Round-5 P1-4 (code): suggest_craftable_bis 3-item cap undercounts
        # duplicate held items -> suggests a 4th item.
        # Old code FAIL (live repro): Galio holding ["Warmog's Armor",
        # "Warmog's Armor"] suggested ['Gargoyle Stoneplate',
        # "Thief's Gloves"] — 4 physical items; the set deduped the
        # duplicate held item to 1 before the cap check.
        craftable98, waiting98 = _r5c_galio_pool(store)
        assert len(craftable98) >= 3, craftable98
        assert "Warmog's Armor" in craftable98 and "Gargoyle Stoneplate" in craftable98
        dup98 = store.suggest_craftable_bis(
            "Galio", waiting98, ["Warmog's Armor", "Warmog's Armor"])
        assert dup98 == ["Gargoyle Stoneplate"], dup98  # at most 1 more (2 held + 1 = 3)
        assert 2 + len(dup98) <= 3
        distinct98 = store.suggest_craftable_bis(
            "Galio", waiting98, ["Warmog's Armor", "Gargoyle Stoneplate"])
        assert distinct98 == ["Thief's Gloves"], distinct98  # control: 2 distinct held -> 1
        bare98 = store.suggest_craftable_bis("Galio", waiting98, [])
        assert bare98 == craftable98[:3], bare98  # bare unit -> up to 3
        assert store.suggest_craftable_bis("Galio", waiting98) == bare98
        print(f"[98/206] Duplicate-held BiS cap OK (dup-held {dup98}, distinct-held {distinct98}, bare {bare98})")

        # [99] Round-5 P1-1 (code): sync() rewrites the cache meta on every run, even
        # on a pure cache-hit sync (`saved_at` is written but never read
        # for any TTL decision).
        # Old code FAIL: the meta file was re-stamped unconditionally at
        # metatft.py:358, so its bytes changed after a cache-hit sync.
        with tempfile.TemporaryDirectory() as cdir99:
            cache99 = Path(cdir99) / "cache"
            shutil.copytree(Path(ROOT) / "data" / "cache", cache99)
            # Fresh mtimes so the copied cache is a genuine cache hit
            # whatever the wall-clock age of the shipped files is.
            now99 = time.time()
            for name in os.listdir(cache99):
                os.utime(cache99 / name, (now99, now99))
            meta_path99 = cache99 / "set19_cache_meta.json"
            meta_before99 = meta_path99.read_bytes()
            store99 = MetaTFTStore(cache_dir=str(cache99), set_num=19)
            store99.sync(force_refresh=False)
            assert meta_path99.read_bytes() == meta_before99, "1st cache-hit sync re-stamped the meta"
            store99.sync(force_refresh=False)
            assert meta_path99.read_bytes() == meta_before99, "2nd cache-hit sync re-stamped the meta"
            # A real refetch (mocked fetch returning the cached payloads)
            # MUST rewrite the meta.
            payloads99 = {
                "lookup_vi": json.loads((cache99 / "set19_lookup_vi.json").read_text(encoding="utf-8")),
                "comps_data": json.loads((cache99 / "set19_comps_data.json").read_text(encoding="utf-8")),
                "comps_stats": json.loads((cache99 / "set19_comps_stats.json").read_text(encoding="utf-8")),
                "unit_items": json.loads((cache99 / "set19_unit_items.json").read_text(encoding="utf-8")),
            }

            def _fake_fetch99(url, timeout=15):
                if "lookups" in url:
                    return payloads99["lookup_vi"]
                if "comps_data" in url:
                    return payloads99["comps_data"]
                if "comps_stats" in url:
                    return payloads99["comps_stats"]
                if "unit_items" in url:
                    return payloads99["unit_items"]
                raise RuntimeError(f"unexpected URL in mocked refetch: {url}")

            import tft_vn_coach.metatft as _mtft  # noqa: E402
            orig_fetch99 = _mtft._fetch_json
            _mtft._fetch_json = _fake_fetch99
            try:
                store99.sync(force_refresh=True)
            finally:
                _mtft._fetch_json = orig_fetch99
            meta_after99 = meta_path99.read_bytes()
            assert meta_after99 != meta_before99, "forced refetch did NOT rewrite the meta"
            assert json.loads(meta_after99)["saved_at"] != json.loads(meta_before99)["saved_at"]
            assert store99.patch == "19.1c", store99.patch
        print("[99/206] Cache-meta rewrite OK (cache-hit syncs leave bytes identical; refetch rewrites)")

        # [100] Round-5 P2-1 (code): parse_comp_details_payload crashes on
        # malformed shapes, contradicting its "any missing/malformed
        # shape yields []" docstring.
        # Old code FAIL: (entry or {}).get on a non-dict entry, and
        # p.get("count") on non-dict `positions` elements, raised
        # AttributeError out of metatft.py:492,495.
        comp100 = MetaComp(cluster_id="1", name="C", units_en=["Galio"],
                           avg_place=4.5, play_count=0)
        galio_api100 = next(a for a, n in store.api_to_unit_en.items() if n == "Galio")
        malformed100 = [
            {"results": {"positioning": {"units": {galio_api100: "not-a-dict"}}}},
            {"results": {"positioning": {"units": {galio_api100: ["not-a-dict"]}}}},
            {"results": {"positioning": {"units": {galio_api100: {"positions": ["not-a-dict", 42, None]}}}}},
            {"results": {"positioning": {"units": {galio_api100: {"positions": "not-a-list"}}}}},
        ]
        for shape in malformed100:
            assert store.parse_comp_details_payload(shape, comp100) == [], shape
        # Positive control: a well-formed payload still parses.
        assert store.parse_comp_details_payload(
            {"results": {"positioning": {"units": {
                galio_api100: {"positions": [{"cell": "cell_25", "count": 100}]}}}}},
            comp100) == ["Galio"]
        print("[100/206] Malformed comp_details payloads OK (all four shapes -> [], valid still parses)")

        # [101] Round-5 P2-2 (code): suggest_craftable_bis with non-str
        # held/waiting elements.
        # Old code FAIL: canonical_item_name(123) -> strip_accents(123)
        # raises AttributeError ('int' object has no attribute 'replace').
        _, waiting101 = _r5c_galio_pool(store)
        assert store.suggest_craftable_bis("Galio", [123, {"a": 1}, None], [42, {"b": 2}]) == []
        assert store.suggest_craftable_bis("Galio", 123) == []
        assert store.suggest_craftable_bis("Galio", waiting101, None) == \
            store.suggest_craftable_bis("Galio", waiting101 + [123, {"x": 1}], [42]), \
            "junk elements must be ignored, valid ones must still work"
        # Round-5 post-review (P2-4, code): a bare string used to fall
        # through to [] ("none held"), so the very item already held was
        # suggested again.
        assert store.suggest_craftable_bis("Galio", waiting101, "Gargoyle Stoneplate") == \
            store.suggest_craftable_bis("Galio", waiting101, ["Gargoyle Stoneplate"]), \
            "bare-string held must count as one held item"
        assert "Gargoyle Stoneplate" not in store.suggest_craftable_bis(
            "Galio", waiting101, "Gargoyle Stoneplate"), "already-held item must not be suggested"
        assert store.suggest_craftable_bis("Galio", "Chain Vest", []) == \
            store.suggest_craftable_bis("Galio", ["Chain Vest"], []), \
            "bare-string waiting must count as one component"
        # Round-5 post-review (P2-2, code): match_best_comp raised
        # TypeError on unhashable owned elements (same junk class).
        assert store.match_best_comp([["Galio"], {"x": 1}, None, 5]) is not None, \
            "junk owned elements must be dropped, not raise"
        assert store.match_best_comp(None) is not None, "None owned must fall back to the top comp"
        assert store.match_best_comp(["Galio"]) is not None
        print("[101/206] Junk held/waiting elements OK (int/dict/None dropped, no crash)")

        # [102] Round-5 P2-2 (code): non-dict slots in the public augment methods.
        # Old code FAIL: choose_augment(["x"]) / augment_gate_ok("2-1",
        # ["x", ...]) / render_augment_prompt(..., ["x", ...]) raised
        # AttributeError: 'str' object has no attribute 'get'.
        coach102 = HybridTFTCoach(store)
        assert coach102.choose_augment(["x"]) is None
        assert coach102.choose_augment([{"apiName": ""}, "junk",
                                        {"apiName": "DA_X", "name_en": "A"}]) is None
        assert coach102.choose_augment(None) is None
        assert coach102.augment_gate_ok("2-1", ["x", {"apiName": "A"}, {"apiName": "B"}]) is False
        assert coach102.augment_gate_ok(
            "2-1", [{"apiName": "A"}, {"apiName": "B"}, {"apiName": "C"}]) is True
        # Round-5 post-review (P2-3, code): the gate filtered non-dicts
        # but never checked the TOTAL — a 4-slot list with 3 recognised
        # + 1 junk passed, and the prompt listed 4 numbered slots.
        assert coach102.augment_gate_ok(
            "2-1", [{"apiName": "A"}, {"apiName": "B"}, {"apiName": "C"}, 7]) is False, \
            "4-slot list must not pass the gate"
        assert coach102.advise_augment_partial(
            "4-2", [{"apiName": "A", "name_en": "A"}, {"apiName": "B", "name_en": "B"},
                    {"apiName": "", "name_en": "?"}, {"apiName": "", "name_en": "?"}]) is None, \
            "4-slot list must not produce a partial pick"
        text102 = coach102.render_augment_prompt(
            "2-1", ["x", {"apiName": "DA_Y", "name_en": "B"}, {"apiName": "", "name_en": "?"}], None)
        assert "2) B" in text102 and "chưa đọc được" in text102, text102
        partial102 = coach102.advise_augment_partial(
            "3-2", ["junk", {"apiName": "A", "name_en": "A"}, {"apiName": "B", "name_en": "B"}])
        assert partial102 is not None and any("2/3" in w for w in partial102["warnings"]), partial102
        print("[102/206] Junk augment slots OK (choose/gate/render/partial never crash, junk = unread)")

        # [103] Round-5 P2-8 (code): cost coercion drops valid rows from shop play.
        # Old code FAIL: string cost "3" / float cost 4.0 stored no cost
        # (is_shop_unit False); bool cost True stored as cost 1.
        s103 = MetaTFTStore(cache_dir=tempfile.mkdtemp(), set_num=19)
        s103._index_lookup({"units": [
            {"apiName": "DA_A19", "en_name": "Unit Str", "cost": "3", "traitApiNames": []},
            {"apiName": "DA_B19", "en_name": "Unit Float", "cost": 4.0, "traitApiNames": []},
            {"apiName": "DA_C19", "en_name": "Unit Half", "cost": 4.5, "traitApiNames": []},
            {"apiName": "DA_D19", "en_name": "Unit Bool", "cost": True, "traitApiNames": []},
            {"apiName": "DA_E19", "en_name": "Unit Int", "cost": 2, "traitApiNames": []},
        ]})
        assert s103.unit_en_to_cost.get("Unit Str") == 3, s103.unit_en_to_cost
        assert s103.unit_en_to_cost.get("Unit Float") == 4, s103.unit_en_to_cost
        assert "Unit Half" not in s103.unit_en_to_cost, "non-integral float must be dropped"
        assert "Unit Bool" not in s103.unit_en_to_cost, "bool must be rejected, not stored as 1"
        assert s103.unit_en_to_cost.get("Unit Int") == 2
        assert s103.is_shop_unit("Unit Str") and s103.is_shop_unit("Unit Float")
        assert not s103.is_shop_unit("Unit Bool")
        print("[103/206] Cost coercion OK ('3'->3, 4.0->4, 4.5 dropped, True rejected)")

        # [104] Round-5 P2-1 (safety): _validate_server_url accepts a host-less
        # URL under --allow-remote-server.
        # Old code FAIL: HybridTFTCoach(store, server_url="http://",
        # allow_remote_server=True) was ACCEPTED and stored as "http:".
        for bad104 in ("http://", "http://:8080"):
            for opt104 in (False, True):
                exc104 = _r5c_expect_value_error(
                    HybridTFTCoach, store, server_url=bad104, allow_remote_server=opt104)
                assert "has no host" in str(exc104), str(exc104)
        assert HybridTFTCoach(store, server_url="http://127.0.0.1:8080").server_url == \
            "http://127.0.0.1:8080"
        print("[104/206] Host-less URL OK (rejected with and without opt-in, 'has no host' in message)")

        # [105] Round-5 P2-3 (safety): userinfo URLs accepted; uppercase scheme
        # stored verbatim.
        # Old code FAIL: http://user@127.0.0.1:8080 and
        # http://user:pass@127.0.0.1:8080 were accepted; HTTP://127.0.0.1:8080
        # was stored verbatim with an uppercase scheme.
        for bad105 in ("http://user@127.0.0.1:8080", "http://user:pass@127.0.0.1:8080"):
            _r5c_expect_value_error(HybridTFTCoach, store, server_url=bad105)
        assert HybridTFTCoach(store, server_url="HTTP://127.0.0.1:8080").server_url == \
            "http://127.0.0.1:8080"
        assert HybridTFTCoach(store, server_url="HTTPS://localhost:8080").server_url == \
            "https://localhost:8080"
        print("[105/206] Userinfo/scheme OK (userinfo rejected, scheme normalised to lowercase)")

        # [106] Round-5 P2-4 (code, server-URL part): non-str input, path
        # component, and the accepted-forms documentation.
        # Old code FAIL: HybridTFTCoach(store, server_url=123) raised
        # AttributeError (not ValueError); http://127.0.0.1:8080/foo
        # was accepted (-> /foo/health 404, LLM silently "offline").
        for bad106 in (None, 123, ["http://127.0.0.1:8080"], {"u": 1}):
            _r5c_expect_value_error(HybridTFTCoach, store, server_url=bad106)
        for bad106 in ("http://127.0.0.1:8080/foo", "http://127.0.0.1:8080/foo/bar"):
            exc106 = _r5c_expect_value_error(HybridTFTCoach, store, server_url=bad106)
            assert "path" in str(exc106).lower(), str(exc106)
        exc106q = _r5c_expect_value_error(
            HybridTFTCoach, store, server_url="http://127.0.0.1:8080/?x=1")
        assert "query" in str(exc106q).lower(), str(exc106q)
        # The rejection message documents the accepted forms.
        exc106m = _r5c_expect_value_error(
            HybridTFTCoach, store, server_url="http://example.com:8080")
        assert "127.x.x.x" in str(exc106m) and "::1" in str(exc106m) \
            and "localhost" in str(exc106m), str(exc106m)
        # 127.1 and IPv4-mapped ::ffff:127.0.0.1 stay rejected (fail-closed).
        for bad106 in ("http://127.1:8080", "http://[::ffff:127.0.0.1]:8080"):
            _r5c_expect_value_error(HybridTFTCoach, store, server_url=bad106)
        # Accepted forms still work (trailing slash stripped as before).
        assert HybridTFTCoach(store, server_url="http://[::1]:8080").server_url == "http://[::1]:8080"
        assert HybridTFTCoach(store, server_url="http://localhost:8080").server_url == \
            "http://localhost:8080"
        assert HybridTFTCoach(store, server_url="http://127.0.0.1:8080/").server_url == \
            "http://127.0.0.1:8080"
        # The remote opt-in still works for a real (non-loopback) host.
        buf106 = io.StringIO()
        with contextlib.redirect_stdout(buf106):
            remote106 = HybridTFTCoach(store, server_url="http://192.168.1.5:8080",
                                       allow_remote_server=True)
        assert remote106.server_url == "http://192.168.1.5:8080"
        assert "CẢNH BÁO" in buf106.getvalue()
        # Round-5 post-review (P2-1, code): the port was never validated —
        # "http://127.0.0.1:abc" and ":99999" were accepted and only failed
        # later in is_llm_online(), which swallows the error and reports
        # the server "offline" — a typo'd port looked identical to a
        # stopped server.
        for bad106p in ("http://127.0.0.1:abc/", "http://127.0.0.1:99999/",
                        "http://127.0.0.1:0/", "http://127.0.0.1:65536/"):
            exc106p = _r5c_expect_value_error(HybridTFTCoach, store, server_url=bad106p)
            assert "port" in str(exc106p).lower(), str(exc106p)
        # Boundary ports still work (and no-port URLs keep working).
        assert HybridTFTCoach(store, server_url="http://127.0.0.1:1").server_url == "http://127.0.0.1:1"
        assert HybridTFTCoach(store, server_url="http://127.0.0.1:65535").server_url == "http://127.0.0.1:65535"
        assert HybridTFTCoach(store, server_url="http://127.0.0.1").server_url == "http://127.0.0.1"
        print("[106/206] Server-URL edges OK (non-str/path/query rejected, forms documented, "
              "127.1/::ffff rejected, loopback + remote opt-in still work; ports validated)")

        # [107] Round-5 P1-1 (safety, blocking): Tk close path retries WM_QUIT + joins.
        # Old code FAIL: _safe_destroy posted WM_QUIT exactly once and called
        # _orig_destroy() immediately — no retry loop, no join — so the worker's
        # UnregisterHotKey was not guaranteed to run before the window was gone.
        # (Windows-only limitation, same as [71]/[72]/[93]: code reading only.)
        src_hotkey107 = inspect.getsource(_ov.install_tk_win32_hotkey)
        safe107 = src_hotkey107.split("def _safe_destroy", 1)[1].split(
            "root.destroy = _safe_destroy", 1)[0]
        assert "for _attempt in range(5):" in safe107, "close path must retry the WM_QUIT post"
        assert "thread.join(timeout=0.2)" in safe107, "close path must join between attempts"
        assert safe107.index("PostThreadMessageW") < safe107.index("thread.join(timeout=0.2)")
        assert "_orig_destroy()" in safe107, "close path must still destroy the window"
        on_close107 = src_hotkey107.split("def _on_close", 1)[1]
        assert "root.destroy()" in on_close107, "_on_close must go through root.destroy() (_safe_destroy)"
        print("[107/206] Tk close path OK (code reading: _safe_destroy retries WM_QUIT 5x + joins; "
              "_on_close inherits it; live Windows run still needed)")

        # [108] Round-5 P2-3 (PC): run.bat post-pip import re-check captures the real error.
        # Old code FAIL: the re-check used `>nul 2>&1` and appended only a
        # timestamp line to coach_error.log, so a missing-DLL failure left no
        # "DLL load failed" text in the log although the screen said to look there.
        with open(os.path.join(ROOT, "run.bat"), encoding="utf-8") as f:
            bat108 = f.read()
        recheck108 = [ln for ln in bat108.splitlines()
                      if "import requests, mss, PIL, numpy, rapidocr_onnxruntime, PySide6, keyboard" in ln
                      and "Thu vien van import loi" in ln]
        assert len(recheck108) == 1, f"expected exactly one re-check line, got {len(recheck108)}"
        assert "2>> coach_error.log" in recheck108[0], "re-check must redirect stderr into coach_error.log"
        assert ">nul 2>&1" not in recheck108[0], "re-check must not discard stderr"
        assert "import van loi sau pip install" in recheck108[0], "timestamp line must be kept"
        print("[108/206] run.bat re-check OK (import error lands in coach_error.log via 2>>, timestamp kept)")

        # [109] Round-5 P2-5 (PC): Tk worker's except-branch root.after is guarded.
        # Old code FAIL: with the root destroyed, the except-branch root.after
        # raised TclError uncaught in the daemon thread (threading.excepthook
        # fires; harmless console traceback, no crash — but a traceback anyway).
        hook_calls109: list = []
        prev_hook109 = threading.excepthook

        def _collect109(args):
            hook_calls109.append(args)

        try:
            created109 = _r5p_install_fake_tkinter()

            def _boom109():
                raise RuntimeError("fetch failed (test double)")

            _ov._run_tk_overlay(_boom109, "f9")
            root109 = created109["root"]
            root109.destroy()  # simulate F9 firing during/after destroy()
            threading.excepthook = _collect109
            created109["trigger"]()  # spawns the worker; fetch raises inside it
            time.sleep(0.6)  # worker runs at once; give the daemon thread time
            assert hook_calls109 == [], f"uncaught exception in Tk worker thread: {hook_calls109}"
        finally:
            threading.excepthook = prev_hook109
            sys.modules.pop("tkinter", None)
        print("[109/206] Tk worker error path OK (destroyed root + failing fetch -> no uncaught thread exception)")

        # [110] Round-5 P2-5 (code): :probe_py digit-only guard (RC versions).
        # Old code FAIL: the batch `if %PYMINOR% GEQ 12` accepted "12rc1" via
        # string comparison while the Python mirror rejected it, so [88] passed
        # while the real batch behaved differently on RC versions. The new
        # batch guards with findstr ^[0-9][0-9]*$ before GEQ/LEQ.
        assert _r4p_probe_accepts("Python 3.12rc1") is False, "non-numeric minor must be rejected"
        assert _r4p_probe_accepts("Python 3.13rc1") is False, "non-numeric minor must be rejected"
        assert _r4p_probe_accepts("Python 3.12a") is False, "non-digit minor must be rejected"
        # Round-5 post-review (P2-2, PC): a REAL RC prints "3.12.0rc1"
        # (minor token plain "12"), so it IS accepted — harmless, pip
        # still installs rapidocr 1.4.4 on a 3.12 RC (<3.13). The guard
        # only rejects non-numeric minors, it does not block real RCs.
        assert _r4p_probe_accepts("Python 3.12.0rc1") is True, "real 3.12 RC must be accepted"
        assert _r4p_probe_accepts("Python 3.13.0rc1") is False, "3.13 RC must be rejected (<3.13)"
        assert _r4p_probe_accepts("Python 3.12.7") is True
        assert _r4p_probe_accepts("Python 3.13.5") is False
        with open(os.path.join(ROOT, "run.bat"), encoding="utf-8") as f:
            bat110 = f.read()
        probe_section110 = bat110[bat110.index(":probe_py"):]
        assert 'findstr /R "^[0-9][0-9]*$"' in probe_section110, "run.bat :probe_py must have the digit-only guard"
        # First-line vs last-line divergence (see the mirror's NOTE in
        # _r4p_probe_accepts): the batch for/f keeps the LAST line, this
        # mirror reads the FIRST — the multi-line case is theoretical (no
        # real CPython --version is multi-line), so guard + documentation
        # is the proportionate fix.
        assert "dong CUOI" in bat110, "run.bat must document the first-line vs last-line divergence"
        print("[110/206] Probe digit guard OK (3.12rc1/3.13rc1 rejected; real 3.12.0rc1 accepted, 3.13 rejected; "
              "findstr guard in run.bat; first-vs-last-line divergence documented)")

        # [111] Probe capped at <3.13 (rapidocr-onnxruntime 1.4.4
        # Requires-Python >=3.6,<3.13 — NO version installs on 3.13+).
        assert _r4p_probe_accepts("Python 3.13.5") is False, "3.13 must be rejected (<3.13)"
        assert _r4p_probe_accepts("Python 3.14.0") is False, "3.14 must be rejected"
        assert _r4p_probe_accepts("Python 3.15.0") is False, "3.15 must be rejected"
        assert _r4p_probe_accepts("Python 3.12.7") is True
        assert _r4p_probe_accepts("") is False, "Store stub (empty output) must be rejected"
        assert _r4p_probe_accepts("Python 3.12 not found!") is False, "launcher error must be rejected"
        assert _r4p_probe_accepts("Python 3.11.9") is False, "3.11 must be rejected"
        assert _r4p_select_candidate({
            "py -3.12": "Python 3.12 not found!", "python": "Python 3.14.0",
        }) is None, "3.14-only PC must select nothing"
        assert _r4p_select_candidate({
            "py -3.12": "Python 3.12 not found!", "python": "Python 3.15.0",
        }) is None, "3.15-only PC must select nothing"
        assert _r4p_select_candidate({
            "py -3.12": "Python 3.12 not found!", "python": "Python 3.13.5",
        }) is None, "3.13-only PC must select nothing"
        assert _r4p_select_candidate({
            "py -3.12": "Python 3.12.7", "python": "Python 3.12.7",
        }) == "py -3.12", "3.12-only PC must pick py -3.12"
        assert _r4p_select_candidate({
            "py -3.12": "", "python": "",
        }) is None, "Store-stub-only PC must select nothing"
        with open(os.path.join(ROOT, "run.bat"), encoding="utf-8") as f:
            bat111 = f.read()
        for probe111 in ('call :probe_py "py -3.12"', 'call :probe_py "python"'):
            assert probe111 in bat111, f"run.bat missing probe: {probe111}"
        assert 'call :probe_py "py -3.13"' not in bat111, "py -3.13 probe must be removed"
        assert 'call :probe_py "py -3.14"' not in bat111, "py -3.14 probe must be removed"
        assert 'call :probe_py "py -3"' not in bat111, "py -3 probe must be removed"
        assert "rapidocr-onnxruntime 1.4.4" in bat111, "run.bat must say why 3.13+ is excluded"
        assert "<3.13" in bat111, "run.bat must name the rapidocr Requires-Python cap"
        assert "if %PYMINOR% GEQ 12 if %PYMINOR% LEQ 12" in bat111, "probe must cap minor at 12"
        print("[111/206] Probe cap OK (3.13/3.14/3.15 rejected, 3.13-only PC selects nothing, "
              "py -3.13/py -3.14/py -3 probes removed, rapidocr <3.13 cap documented)")

        # [112] Round-5 P2-6 (code): load_overlay_position rejects off-screen negatives.
        # Old code FAIL: negative overlay_x/y were returned verbatim, placing
        # the overlay off-screen. Large positives are kept (multi-monitor).
        def _pos112(cfg):
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                             encoding="utf-8") as tf:
                json.dump(cfg, tf)
                path = tf.name
            try:
                return load_overlay_position(path)
            finally:
                os.remove(path)

        assert _pos112({"overlay_x": -5, "overlay_y": -10}) == (20, 80), "negative x+y must fall back"
        assert _pos112({"overlay_x": -5, "overlay_y": 400}) == (20, 400), "negative x must fall back, y kept"
        assert _pos112({"overlay_x": 3000, "overlay_y": -1}) == (3000, 80), "negative y must fall back, x kept"
        assert _pos112({"overlay_x": 2500, "overlay_y": 900}) == (2500, 900), "large positives must be kept"
        assert _pos112({"overlay_x": "300", "overlay_y": 400}) == (20, 400), "string x still falls back"
        print("[112/206] Overlay position OK (negative x/y -> per-axis default; large positives kept)")

        # [113] Round-5 P2-7 (code): mss fixture restore is in try/finally.
        # Old code FAIL: the [7] fake mss was restored only at the end of
        # run_tests(), so a mid-suite failure leaked the fake into the
        # importing process (success path verified clean).
        spec113 = importlib.util.spec_from_file_location(
            "test_all_r5", os.path.join(ROOT, "tests", "test_all.py"))
        ta113 = importlib.util.module_from_spec(spec113)
        spec113.loader.exec_module(ta113)
        src_ta113 = open(os.path.join(ROOT, "tests", "test_all.py"), encoding="utf-8").read()
        assert "def _restore_mss_fixture" in src_ta113, "module-level restore helper must exist"
        assert "global _MSS_PREV_78" in src_ta113, "[7] block must assign the module-level global"
        main_block113 = src_ta113[src_ta113.index('if __name__ == "__main__":'):]
        assert "try:" in main_block113 and "finally:" in main_block113, "__main__ must use try/finally"
        assert "_restore_mss_fixture()" in main_block113, "__main__ finally must restore the fixture"
        # Functional: helper restores both branches and is idempotent.
        real_mss113 = sys.modules.get("mss")
        fake_a113 = _types.ModuleType("mss")
        fake_b113 = _types.ModuleType("mss")
        fake_c113 = _types.ModuleType("mss")
        try:
            ta113._MSS_PREV_78 = None
            ta113._MSS_FIXTURE_ACTIVE = True
            sys.modules["mss"] = fake_a113
            ta113._restore_mss_fixture()
            assert "mss" not in sys.modules, "None-prev restore must pop the fake"
            sentinel113 = object()
            ta113._MSS_PREV_78 = sentinel113
            ta113._MSS_FIXTURE_ACTIVE = True
            sys.modules["mss"] = fake_b113
            ta113._restore_mss_fixture()
            assert sys.modules.get("mss") is sentinel113, "prev restore must put the old module back"
            sys.modules["mss"] = fake_c113
            ta113._restore_mss_fixture()  # second call: no-op, must not pop fake_c
            assert sys.modules.get("mss") is fake_c113, "second restore must be a no-op"
        finally:
            if real_mss113 is None:
                sys.modules.pop("mss", None)
            else:
                sys.modules["mss"] = real_mss113
        print("[113/206] mss fixture OK (module-level helper + __main__ try/finally; "
              "restore pops/puts back; second call is a no-op)")

        # [114] Round-5 P2-10 (code): format_advice_text survives non-list items values.
        # Old code FAIL: items={"Galio": 123} raised TypeError in ', '.join, and
        # items={"Galio": "notalist"} joined the string char-by-char into
        # "Galio: n, o, t, a, l, i, s, t" garbage. Both must now render "Galio: ".
        for bad114 in ({"Galio": "notalist"}, {"Galio": 123}, {"Galio": None}):
            text114 = format_advice_text(_r5p_round_advice(bad114))
            assert "Ghép đồ: Galio: \n" in text114, f"non-list items {bad114!r} must render empty: {text114!r}"
        good114 = format_advice_text(
            _r5p_round_advice({"Galio": ["Bramble Vest", "Dragons Claw"]}))
        assert "Galio: Bramble Vest, Dragons Claw" in good114, good114
        print("[114/206] Non-list items OK (string/int/None -> empty for that unit; valid list still shown)")

        # [115] Round-5 P2-7 (PC): prefetch line no longer over-claims frontline.
        # Old code FAIL: the line ended "tổng N đội hình top có frontline." —
        # prefetch only warms cache files; frontline is assigned later by
        # enrich_comp_with_details. New wording must be used everywhere here.
        n115a = PrefetchResult(10, fetched=4, from_cache=6)
        line115a = main._format_prefetch_line(n115a)
        assert line115a == ("[MetaTFT] Vị trí hàng trước: 6 đội hình đọc từ cache, "
                            "4 tải mới — tổng 10 đội hình top đã có dữ liệu hàng trước trong cache."), line115a
        assert "có frontline" not in line115a, "old over-claiming phrase must be gone"
        assert "(+" not in line115a, "no suffix when nothing was already warm"
        n115b = PrefetchResult(15, fetched=3, from_cache=2)
        n115b.already = 10
        line115b = main._format_prefetch_line(n115b)
        assert "đã có dữ liệu hàng trước trong cache" in line115b, line115b
        assert "(+ 10 đã có sẵn)" in line115b, line115b
        assert "có frontline" not in line115b, "old over-claiming phrase must be gone"
        print("[115/206] Prefetch line OK (cache-only wording, no frontline claim; counts + suffix unchanged)")

        # v1.3.2 [116]: find_model — exact name wins, then models/, then *.gguf, else None.
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            assert _llm.find_model(td) is None
            (td / "other.gguf").write_bytes(b"x")
            assert _llm.find_model(td) == td / "other.gguf"
            (td / "models").mkdir()
            (td / "models" / _llm.MODEL_FILENAME).write_bytes(b"x")
            assert _llm.find_model(td) == td / "models" / _llm.MODEL_FILENAME
            (td / _llm.MODEL_FILENAME).write_bytes(b"x")
            assert _llm.find_model(td) == td / _llm.MODEL_FILENAME
        print("[116/206] find_model OK (exact > models/ > *.gguf > None)")

        # v1.3.2 [117]: validate_model — tiny file (LFS pointer) rejected, wrong SHA rejected, right SHA passes.
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            tiny = td / "tiny.gguf"
            tiny.write_bytes(b"version https://git-lfs.github.com/spec/v1\n")
            err = _llm.validate_model(tiny)
            assert err is not None and "LFS" in err, err
            small = td / "small.gguf"
            small.write_bytes(b"abc")
            assert "byte" in (_llm.validate_model(small) or "")
            import hashlib as _hashlib
            good = _llm.validate_model(
                small, expected_sha256=_hashlib.sha256(b"abc").hexdigest(), min_size=1
            )
            assert good is None, good
            bad = _llm.validate_model(small, expected_sha256="0" * 64, min_size=1)
            assert bad is not None and "SHA-256" in bad, bad
        print("[117/206] validate_model OK (LFS pointer / SHA mismatch / SHA match)")

        # v1.3.2 [118]: find_llama_server — root, then llama/, then bin/, else None.
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            assert _llm.find_llama_server(td) is None
            (td / "bin").mkdir()
            (td / "bin" / "llama-server.exe").write_bytes(b"x")
            assert _llm.find_llama_server(td) == td / "bin" / "llama-server.exe"
            (td / "llama").mkdir()
            (td / "llama" / "llama-server.exe").write_bytes(b"x")
            assert _llm.find_llama_server(td) == td / "llama" / "llama-server.exe"
            (td / "llama-server.exe").write_bytes(b"x")
            assert _llm.find_llama_server(td) == td / "llama-server.exe"
        print("[118/206] find_llama_server OK (root > llama/ > bin/ > None)")

        # v1.3.2 [119]: pick_cpu_asset — first x64 CPU zip across releases; skips arm64/cuda.
        fake = [
            {"assets": [{"name": "llama-b99999-bin-win-cuda-x64.zip", "browser_download_url": "https://example.invalid/cuda"}]},
            {"assets": [
                {"name": "llama-b13171-bin-win-cpu-arm64.zip", "browser_download_url": "https://example.invalid/arm"},
                {"name": "llama-b13171-bin-win-cpu-x64.zip", "browser_download_url": "https://example.invalid/x64"},
            ]},
        ]
        assert _llm.pick_cpu_asset(fake) == ("llama-b13171-bin-win-cpu-x64.zip", "https://example.invalid/x64")
        assert _llm.pick_cpu_asset([]) is None
        assert _llm.pick_cpu_asset([{"assets": []}]) is None
        print("[119/206] pick_cpu_asset OK (x64 CPU picked, arm64/cuda skipped)")

        # v1.3.2 [120]: build_server_command — exact argv, port/ctx as strings.
        _exe120 = Path("C:/coach/llama/llama-server.exe")
        _mod120 = Path("C:/coach/model.gguf")
        cmd = _llm.build_server_command(_exe120, _mod120)
        assert cmd == [str(_exe120), "-m", str(_mod120), "--host", "127.0.0.1", "--port", "8080", "--ctx-size", "4096"], cmd
        print("[120/206] build_server_command OK")

        # v1.3.2 [121]: server_running / wait_for_server — real /health probe, closed port is False.
        class _HealthHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/health":
                    body = b"ok"
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, *args):
                pass

        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _HealthHandler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            url = f"http://127.0.0.1:{port}"
            assert _llm.server_running(url) is True
            assert _llm.wait_for_server(url, timeout=5, interval=0.5) is True
            assert _llm.server_running(url + "/") is True
        finally:
            httpd.shutdown()
            httpd.server_close()
        assert _llm.server_running(f"http://127.0.0.1:{port}", timeout=1) is False
        assert _llm.wait_for_server(f"http://127.0.0.1:{port}", timeout=1, interval=0.5) is False
        print("[121/206] server_running/wait_for_server OK (live /health, closed port False)")

        # v1.3.2 [122]: download_and_extract — file:// zip with llama-server.exe extracts, bad URL returns None.
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            src = td / "src.zip"
            with zipfile.ZipFile(src, "w") as zf:
                zf.writestr("llama-server.exe", b"fake-exe")
                zf.writestr("llama.dll", b"fake-dll")
            dest = td / "llama"
            exe = _llm.download_and_extract(src.as_uri(), dest)
            assert exe == dest / "llama-server.exe" and exe.is_file(), exe
            assert (dest / "llama.dll").is_file()
            assert (dest / "llama.cpp.zip").exists() is False  # zip cleaned up
            assert _llm.download_and_extract("file:///nonexistent/nope.zip", td / "llama2") is None
        print("[122/206] download_and_extract OK (zip extracted, partial cleaned)")

        # v1.3.2 [123]: start_server — spawns (Popen returned, log created); a dummy exe exits fast, no raise.
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            log = td / "llm_server.log"
            proc = _llm.start_server(Path(sys.executable), td / "dummy.gguf", log)
            assert proc is not None
            proc.wait(timeout=10)
            assert proc.poll() is not None
            assert log.is_file()
        print("[123/206] start_server OK (Popen + log, no raise on fast exit)")

        # v1.3.2 [124]: _popen_kwargs — plain dict on POSIX (CREATE_NEW_CONSOLE is Windows-only).
        kw = _llm._popen_kwargs()
        if sys.platform == "win32":
            assert kw.get("creationflags") == subprocess.CREATE_NEW_CONSOLE, kw
        else:
            assert kw == {}, kw
        print("[124/206] _popen_kwargs OK (Windows console flag / POSIX plain)")

        # v1.3.2 [125]: setup_llm with no model — returns 0, prints the download guidance, never blocks.
        with tempfile.TemporaryDirectory() as td:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = _llm.setup_llm(Path(td), server_url="http://127.0.0.1:9")
            out = buf.getvalue()
            assert rc == 0, rc
            assert "Chưa có model" in out and _llm.MODEL_FILENAME in out, out
        print("[125/206] setup_llm no-model OK (returns 0 + guidance)")

        # v1.3.2 [126]: setup_llm with a healthy server — reuses it, returns 0, never touches model/download.
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _HealthHandler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = _llm.setup_llm(Path(td), server_url=f"http://127.0.0.1:{port}")
                out = buf.getvalue()
                assert rc == 0, rc
                assert "đã chạy sẵn" in out, out
        finally:
            httpd.shutdown()
            httpd.server_close()
        print("[126/206] setup_llm server-running OK (reuse, returns 0)")

        # ---- v1.4 checks (127)-(134): shop template cross-check (S18-filtered) ----
        # Synthetic artwork only (no binary fixtures, no network): seeded
        # colourful block patterns per fake champion, incl. two Akali
        # variants that differ in the clean region.
        import io as _io
        import random as _random

        from tft_vn_coach.templates import (
            TemplateLibrary,
            confidence_zone,
            slot_is_grayed,
        )

        def _synth_splash(seed: int) -> Image.Image:
            rng = _random.Random(seed)
            img = Image.new("RGB", (256, 152))
            px = img.load()
            blocks = {}
            for by in range(0, 152, 19):
                for bx in range(0, 256, 32):
                    blocks[(bx, by)] = (
                        rng.randint(60, 255), rng.randint(60, 255), rng.randint(60, 255)
                    )
            for y in range(152):
                for x in range(256):
                    px[x, y] = blocks[(x // 32 * 32, y // 19 * 19)]
            return img

        def _synth_slot(splash: Image.Image, grayed: bool = False) -> Image.Image:
            # Shop-card-like composite: art + trait-text block (left-bottom)
            # + name bar (bottom) — the clean region must ignore both.
            art = splash.resize((190, 110))
            if grayed:
                art = art.convert("L").convert("RGB")
            from PIL import ImageDraw as _Draw

            d = _Draw.Draw(art)
            d.rectangle([0, 62, 80, 96], fill=(20, 20, 30))   # trait text area
            d.rectangle([0, 98, 190, 110], fill=(15, 15, 25))  # name/cost bar
            return art

        _tpl_dir = os.path.join(tmpdir, "templates")
        _fake_champs = {}
        _fake_pngs = {}
        for _i in range(58):
            _key = f"DA_Fake{_i:02d}19"
            _fake_champs[_key] = {
                "name": f"Fake{_i:02d}", "tier": 1 + _i % 5,
                "image": {"full": f"{_key}_Splash.png", "icon": f"{_key}.png"},
            }
            _buf = _io.BytesIO()
            _synth_splash(1000 + _i).save(_buf, format="PNG")
            _fake_pngs[f"{_key}_Splash.png"] = _buf.getvalue()
        for _j, _akey in enumerate(("DA_Akali_TrueDamage19", "DA_AkaliKDA19")):
            _fake_champs[_akey] = {
                "name": "Akali", "tier": 5,
                "image": {"full": f"{_akey}_Splash.png", "icon": f"{_akey}.png"},
            }
            _buf = _io.BytesIO()
            _synth_splash(7000 + _j).save(_buf, format="PNG")
            _fake_pngs[f"{_akey}_Splash.png"] = _buf.getvalue()

        def _fake_fetch_json(url: str):
            if url.endswith("versions.json"):
                return ["99.1.1"]
            return {"data": _fake_champs}

        def _fake_fetch_bytes(url: str) -> bytes:
            return _fake_pngs[url.rsplit("/", 1)[-1]]

        _lib = TemplateLibrary(template_dir=_tpl_dir)
        _st = _lib.sync(fetch_json=_fake_fetch_json, fetch_bytes=_fake_fetch_bytes)
        assert _st["status"] == "downloaded" and _st["champions"] == 60, _st
        assert os.path.getsize(_lib.npz_path) < 1_000_000, os.path.getsize(_lib.npz_path)
        assert _lib.load() and _lib.available and len(_lib.keys) == 60
        assert _lib.manifest["ddragon_version"] == "99.1.1"

        def _boom(url: str):
            raise AssertionError("network must not be touched on fresh cache")

        _st2 = _lib.sync(fetch_json=_boom, fetch_bytes=_boom)
        assert _st2["status"] == "fresh" and _st2["champions"] == 60, _st2
        print("[127/206] Template sync + .npz round-trip OK (60 champs, <1MB, fresh cache = no network)")

        # 128: clean-region matching, zones, empty pre-check.
        _slot = _synth_slot(_synth_splash(1005))
        _m = _lib.match_shop_slot(_slot, use_cv2=False)
        assert _m["name"] == "Fake05" and _m["zone"] == "high", _m
        assert _m["score"] >= 0.6 and _m["margin"] >= 0.1 and not _m["is_empty"], _m
        _empty = _lib.match_shop_slot(Image.new("RGB", (190, 110), (18, 18, 24)), use_cv2=False)
        assert _empty["is_empty"] and _empty["score"] is None, _empty
        assert confidence_zone(0.52, 0.30) == "ambiguous"  # Akali self-score class
        assert confidence_zone(0.90, 0.05) == "ambiguous"
        assert confidence_zone(0.30, 0.20) == "unrecognized"
        assert confidence_zone(0.90, 0.20) == "high"
        print(f"[128/206] Shop clean-region matching OK (top-1 {_m['name']} score {_m['score']:.2f} margin {_m['margin']:.2f}; empty pre-check; 3 zones)")

        # 129: Akali disambiguation + disagreement log + never override OCR.
        _reader = ScreenVisionReader(
            _R3oStubStore(), regions_path=os.path.join(tmpdir, "no_regions.json"),
            templates=_lib,
        )
        _snap = HudSnapshot(shop=[
            {"name": "Akali", "cost": 5, "slot": 0},
            {"name": "Galio", "cost": 1, "slot": 1},
        ])
        _reader._enrich_shop_templates(_snap, [
            _synth_slot(_synth_splash(7001)),  # K/DA variant artwork
            _synth_slot(_synth_splash(1007)),  # Fake07 artwork, OCR says Galio
            None, None, None,
        ])
        assert _snap.shop[0].get("variant") == "DA_AkaliKDA19", _snap.shop[0]
        assert _snap.shop[1]["name"] == "Galio", _snap.shop[1]  # never overridden
        assert any("biến thể" in line for line in _snap.raw_log), _snap.raw_log
        assert any("khác OCR Galio" in line for line in _snap.raw_log), _snap.raw_log
        print("[129/206] Akali variant disambiguation + disagreement log OK (OCR never overridden)")

        # 130: grayed metric (P80 S, V>60; ratio vs reference; fail-open).
        _color_slot = _synth_slot(_synth_splash(1010))
        _gray_slot = _synth_slot(_synth_splash(1010), grayed=True)
        _g_color, _metric_color, _ = slot_is_grayed(_color_slot)
        _g_gray, _metric_gray, _ = slot_is_grayed(_gray_slot)
        assert not _g_color and _g_gray, (_metric_color, _metric_gray)
        _g_ratio, _, _ratio = slot_is_grayed(_gray_slot, ref_saturation=_metric_color)
        assert _g_ratio and _ratio is not None and _ratio < 0.55, _ratio
        _g_dark, _, _ = slot_is_grayed(Image.new("RGB", (190, 110), (10, 10, 12)))
        assert not _g_dark  # no bright pixels -> no evidence -> fail open
        print(f"[130/206] Grayed metric OK (color P80={_metric_color:.0f}, grayed P80={_metric_gray:.0f}, ratio={_ratio:.2f})")

        # 131: gold<cost suppression is primary; grayed only cross-checks.
        _comp = store.comps[0]
        _unit = next(u for u in _comp.units_en if (store.unit_en_to_cost.get(u) or 0) >= 2)
        _cost = store.unit_en_to_cost[_unit]
        _coach131 = HybridTFTCoach(store)
        _poor = _coach131.advise_round({
            "stage": "3-2", "level": 6, "gold": _cost - 1, "hp": 80, "board_max": 6,
            "board": [], "bench": [], "waiting_items": [],
            "shop": [{"name": _unit, "cost": _cost, "slot": 0, "grayed": False}],
        }, use_llm=False)
        assert _unit not in _poor["plan"]["buy"], _poor["plan"]
        assert any("không xám" in w for w in _poor["warnings"]), _poor["warnings"]
        _rich = _coach131.advise_round({
            "stage": "3-2", "level": 6, "gold": 50, "hp": 80, "board_max": 6,
            "board": [], "bench": [], "waiting_items": [],
            "shop": [{"name": _unit, "cost": _cost, "slot": 0, "grayed": True}],
        }, use_llm=False)
        assert _unit in _rich["plan"]["buy"], _rich["plan"]
        assert any("trông xám" in w for w in _rich["warnings"]), _rich["warnings"]
        print("[131/206] Gold<cost suppression primary + grayed disagreement warnings OK")

        # 132: degradation without templates = v1.3.2 behaviour.
        _lib_none = TemplateLibrary(template_dir=os.path.join(tmpdir, "no_templates"))
        assert not _lib_none.load() and not _lib_none.available
        assert _lib_none.match_shop_slot(_slot) is None
        _st_fail = _lib_none.sync(
            fetch_json=lambda url: (_ for _ in ()).throw(OSError("offline")),
            fetch_bytes=_boom,
        )
        assert _st_fail["status"] == "failed" and not _lib_none.available, _st_fail
        _reader_none = ScreenVisionReader(
            _R3oStubStore(), regions_path=os.path.join(tmpdir, "no_regions2.json"),
        )
        _snap_none = HudSnapshot(shop=[{"name": "Galio", "cost": 1, "slot": 0}])
        _reader_none._enrich_shop_templates(_snap_none, [_slot, None, None, None, None])
        assert "template" not in _snap_none.shop[0] and "grayed" not in _snap_none.shop[0]
        print("[132/206] Template degradation OK (missing/offline -> OCR-only, no crash)")

        # 133: click-through toggle state + Tk helper limitation + F5 wiring.
        from tft_vn_coach.overlay import (
            TOGGLE_HOTKEY,
            ClickThroughState,
            _tk_set_click_through,
        )

        _ct = ClickThroughState()
        assert not _ct.interactive and "F5" in _ct.hint()
        assert _ct.toggle() is True and _ct.interactive
        assert _ct.toggle() is False and not _ct.interactive
        assert TOGGLE_HOTKEY == "f5"
        if sys.platform != "win32":
            assert _tk_set_click_through(object(), True) is False
        _ov_src = _inspect.getsource(_ov._run_pyside6_overlay)
        assert "WindowTransparentForInput" in _ov_src and "TOGGLE_HOTKEY" in _ov_src
        print("[133/206] Click-through toggle OK (default xuyên chuột, F5 interactive/drag)")

        # 134: gold trajectory telemetry (log only, deduped).
        _coach134 = HybridTFTCoach(store)
        _base134 = {
            "level": 6, "hp": 80, "board_max": 6,
            "board": [], "bench": [], "waiting_items": [], "shop": [],
        }
        _a1 = _coach134.advise_round({**_base134, "stage": "3-2", "gold": 44}, use_llm=False)
        _coach134.advise_round({**_base134, "stage": "3-2", "gold": 44}, use_llm=False)
        _a2 = _coach134.advise_round({**_base134, "stage": "3-3", "gold": 50}, use_llm=False)
        assert len(_coach134._telemetry) == 2, _coach134._telemetry
        assert _a1["telemetry"] == "3-2:44v", _a1["telemetry"]
        assert _a2["telemetry"] == "3-2:44v → 3-3:50v", _a2["telemetry"]
        print("[134/206] Gold trajectory telemetry OK (deduped, log-only)")


        # 135-150: v1.4.1/v1.4.2 --capture auto-capture (trigger engine, session,
        # packaging, frame-based read). Headless: injected provider/reader.
        from tft_vn_coach.capture import (
            CaptureSession, TriggerEngine, clamp_rect, collect_system_info,
            crop_rects, snapshot_metadata,
        )

        def _cap_snap(stage="3-1", gold=50, names=("Galio", "Jhin", "Thresh", "Lucian", "Nasus"),
                      costs=(1, 1, 1, 1, 1), grayed=(False,) * 5):
            slots = [{
                "slot": i, "ocr_raw": names[i] or "", "name": names[i],
                "cost": costs[i], "template": None, "grayed": grayed[i],
                "grayed_metric": None, "grayed_ratio": None, "variant": None,
            } for i in range(5)]
            return HudSnapshot(
                stage=stage, gold=gold, level=6, hp=80,
                shop=[{"name": n, "cost": c, "slot": i}
                      for i, (n, c) in enumerate(zip(names, costs)) if n],
                shop_slots=slots,
                raw_texts={"gold": str(gold), "stage": stage or ""},
            )

        # 135: stage delay/augment burst/gold-low entering edge + min interval.
        _eng = TriggerEngine()
        assert _eng.observe(HudSnapshot(stage=None, gold=None), 0.0) == []
        # Augment entry itself does not capture: first burst frame at +0.5s
        # (which also covers the pending stage change, sooner than +1.2s).
        assert _eng.observe(_cap_snap(stage="2-1", gold=10), 0.0) == []
        _t = _eng.observe(_cap_snap(stage="2-1", gold=10), 0.5)
        assert "stage_change" in _t and "augment_stage" in _t, _t
        assert _eng.observe(_cap_snap(stage="2-1", gold=10), 1.5) == []
        assert _eng.observe(_cap_snap(stage="2-1", gold=10), 2.5) == ["augment_stage"]
        assert _eng.observe(_cap_snap(stage="2-1", gold=10), 5.0) == []
        # Stage change alone is delayed 1.2s.
        assert _eng.observe(_cap_snap(stage="2-2", gold=10), 20.0) == []
        assert _eng.observe(_cap_snap(stage="2-2", gold=10), 21.0) == []
        assert _eng.observe(_cap_snap(stage="2-2", gold=10), 21.2) == ["stage_change"]
        assert "gold_low_grayed" in _eng.observe(_cap_snap(stage="2-2", gold=3), 30.0)
        assert _eng.observe(_cap_snap(stage="2-2", gold=3), 40.0) == []  # staying low
        assert _eng.observe(_cap_snap(stage="2-2", gold=50), 50.0) == []  # exit resets
        # Periodic is 90s now: nothing at 70s, periodic at 90s.
        assert _eng.observe(_cap_snap(stage="2-2", gold=2), 70.0) == ["gold_low_grayed"]
        assert _eng.observe(_cap_snap(stage="2-2", gold=50), 80.0) == []
        _t = _eng.observe(_cap_snap(stage="2-2", gold=2), 90.0)
        assert "gold_low_grayed" in _t and "periodic" in _t, _t
        print("[135/206] Capture triggers stage/augment/gold-low OK (burst timing, stage delay, entering edge)")

        # 136: akali/empty dedupe + caps, shop_changed rate limit, global cap.
        _eng2 = TriggerEngine()
        _akali = _cap_snap(names=("Akali", None, "Thresh", "Lucian", "Nasus"))
        _t = _eng2.observe(_akali, 0.0, shop_hash=(0, (0, 0)))
        assert "akali_in_shop" in _t and "empty_slot" in _t, _t
        assert _eng2.observe(_akali, 10.0, shop_hash=(0, (0, 0))) == []  # deduped
        _akali2 = _cap_snap(names=("Akali", "Jhin", "Thresh", "Lucian", "Nasus"))
        _t = _eng2.observe(_akali2, 20.0, shop_hash=((1 << 40) - 1, (0, 0)))
        assert "akali_in_shop" in _t and "shop_changed" in _t, _t
        assert _eng2.observe(_cap_snap(), 30.0, shop_hash=(0, (0, 0))) == []  # <20s rate
        assert "shop_changed" in _eng2.observe(
            _cap_snap(), 45.0, shop_hash=(int("1010" * 64, 2), (0, 0)))
        _eng_cap = TriggerEngine(max_captures=2)
        _eng_cap.observe(_cap_snap(stage="2-2", gold=3), 0.0)
        assert _eng_cap.observe(_cap_snap(stage="2-3", gold=50), 10.0) == []
        _eng_cap.observe(_cap_snap(stage="2-3", gold=50), 11.2)
        assert _eng_cap.observe(_cap_snap(stage="2-4", gold=3), 20.0) == []  # global cap
        print("[136/206] Capture akali/empty dedupe + shop_changed rate + global cap OK")

        # 137: crop rects, clamping, metadata, system info.
        _rects = crop_rects(DEFAULT_REGIONS_1920x1080)
        assert set(_rects) == {"shop_strip", "hud_numbers", "hud_hp", "hud_stage",
                               "augment_area", "trait_panel", "bench_strip",
                               "item_bench"}, _rects
        assert _rects["trait_panel"] == [0, 150, 240, 600]
        assert _rects["bench_strip"] == [300, 680, 1280, 140]
        assert clamp_rect([-50, -20, 200, 100], 1920, 1080) == [0, 0, 150, 80]
        assert clamp_rect([1900, 1070, 100, 100], 1920, 1080) == [1900, 1070, 20, 10]
        assert clamp_rect([3000, 0, 100, 100], 1920, 1080)[2] == 0
        _meta = snapshot_metadata(_cap_snap(stage="3-2", gold=7))
        assert _meta["stage"] == "3-2" and _meta["gold"] == 7
        assert _meta["raw_texts"]["gold"] == "7"
        assert len(_meta["shop_slots"]) == 5 and _meta["shop_slots"][0]["ocr_raw"] == "Galio"
        _cfg = os.path.join(tmpdir, "config_regions.json")
        with open(_cfg, "w", encoding="utf-8") as _f:
            json.dump({"gold": [1, 2, 3, 4]}, _f)
        _info = collect_system_info(
            screen_resolution=(1920, 1080), config_path=_cfg,
            template_manifest={"ddragon_version": "16.24.1"})
        assert _info["screen_resolution"] == [1920, 1080]
        assert _info["config_regions"]["gold"] == [1, 2, 3, 4]
        assert _info["template_manifest"]["ddragon_version"] == "16.24.1"
        assert "cv2_version" in _info and "windows_dpi_scale" in _info
        print("[137/206] Capture crop rects/clamp/metadata/system-info OK")

        # 138: simulated session end-to-end (fake provider + reader + clock).
        def _cap_frame(seed=0, size=(1920, 1080)):
            # Patterned (non-black) frame whose shop/stage/gold strips
            # change with the seed, so the cheap tier forces expensive reads.
            from PIL import ImageDraw as _ImageDraw
            _img = Image.new("RGB", size, (30, 40, 60))
            _draw = _ImageDraw.Draw(_img)
            for _x in range(0, size[0], 80):
                _draw.rectangle([_x, 0, _x + 39, size[1] - 1],
                                fill=((_x + seed * 37) % 200 + 30, 70, 110))
            _draw.rectangle([435 + (seed % 5) * 90, 917, 700 + (seed % 5) * 90, 1080],
                            fill=(220, 180, 40))
            _draw.rectangle([900 + (seed % 3) * 40, 0, 1040, 43],
                            fill=(40, 220, 120))
            _draw.rectangle([1000 + (seed % 4) * 30, 865, 1120, 930],
                            fill=(240, 240, 240))
            return _img

        _cap_root = Path(tmpdir) / "capture_sim"
        _cap_root.mkdir()
        _snaps = [
            HudSnapshot(stage=None, gold=None),          # lobby: waiting
            _cap_snap(stage="2-1", gold=10),             # stage + augment
            _cap_snap(stage="2-1", gold=10),
            _cap_snap(stage="2-1", gold=10),
            _cap_snap(stage="2-1", gold=10),
            _cap_snap(stage="2-1", gold=10),
            _cap_snap(stage="2-2", gold=3),              # stage + gold low
            _cap_snap(stage="2-3", gold=50,
                      names=("Akali", None, "Thresh", "Lucian", "Nasus")),
            _cap_snap(stage="2-3", gold=50,
                      names=("Akali", None, "Thresh", "Lucian", "Nasus")),
            _cap_snap(stage="2-3", gold=50,
                      names=("Akali", None, "Thresh", "Lucian", "Nasus")),
        ]
        _frames = iter([_cap_frame(i) for i in range(len(_snaps))])
        _snap_iter = iter(_snaps)
        _clock = [0.0]
        _logs: list[str] = []
        _session = CaptureSession(
            root_dir=_cap_root,
            regions=dict(DEFAULT_REGIONS_1920x1080),
            frame_provider=lambda: next(_frames),
            snapshot_reader=lambda frame: next(_snap_iter),
            config_path=_cfg,
            template_manifest={"ddragon_version": "16.24.1"},
            clock=lambda: _clock[0],
            sleep=lambda s: _clock.__setitem__(0, _clock[0] + s),
            log=_logs.append,
            manual_event=threading.Event(),
            foreground_provider=lambda: True,
        )
        _zip_path = _session.run()
        assert _zip_path.is_file() and _zip_path.stat().st_size > 0, _zip_path
        assert len(_session.captures) >= 3, _session.captures
        with zipfile.ZipFile(_zip_path) as _z:
            _names = _z.namelist()
            assert any(n.endswith("index.json") for n in _names), _names
            assert any(n.endswith("system_info.json") for n in _names)
            assert any(n.endswith("README.txt") for n in _names)
            assert any(n.endswith("_full.jpg") for n in _names)
            assert any(n.endswith("_shop_strip.png") for n in _names)
            assert any(n.endswith("_bench_strip.png") for n in _names)
            _index = json.loads(_z.read(
                [n for n in _names if n.endswith("index.json")][0]).decode("utf-8"))
            _readme = _z.read(
                [n for n in _names if n.endswith("README.txt")][0]).decode("utf-8")
        assert _index["capture_count"] == len(_session.captures)
        assert _index["counts_by_trigger"].get("stage_change", 0) >= 2, _index
        assert "RIÊNG TƯ" in _readme and "TÊN TÀI KHOẢN" in _readme
        assert any("gửi" in line and "zip" in line for line in _logs), _logs
        print(f"[138/206] Capture simulated session OK "
              f"({len(_session.captures)} captures, zip {_zip_path.stat().st_size} bytes)")

        # 139: bad frame/read do not kill the loop; Ctrl+C still packages.
        _cap_root2 = Path(tmpdir) / "capture_ctrlc"
        _cap_root2.mkdir()
        _frame_seq = [RuntimeError("grab fail"),
                      _cap_frame(1),
                      _cap_frame(2),
                      KeyboardInterrupt()]

        def _flaky_provider():
            item = _frame_seq.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item

        _read_seq = [RuntimeError("ocr fail"), _cap_snap(stage="3-1", gold=3)]

        def _flaky_reader(frame):
            item = _read_seq.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item

        _clock2 = [0.0]
        _session2 = CaptureSession(
            root_dir=_cap_root2,
            regions=dict(DEFAULT_REGIONS_1920x1080),
            frame_provider=_flaky_provider,
            snapshot_reader=_flaky_reader,
            clock=lambda: _clock2[0],
            sleep=lambda s: _clock2.__setitem__(0, _clock2[0] + s),
            log=lambda _m: None,
            manual_event=threading.Event(),
            foreground_provider=lambda: True,
        )
        _zip2 = _session2.run()
        assert _zip2.is_file() and len(_session2.captures) == 1, _session2.captures
        print("[139/206] Capture bad-frame resilience + Ctrl+C packaging OK")

        # 140: frame-based vision read (metadata describes the saved frame).
        _reader140 = ScreenVisionReader(
            _R3oStubStore(), regions_path=os.path.join(tmpdir, "no_regions140.json"),
            ocr_fn=_r3o_mock_ocr_factory(), preprocess=False,
        )
        _reader140.regions = _r3o_shop_regions()
        _snap140 = _reader140.capture_and_read(
            frame=Image.new("RGB", (1920, 1080), (25, 25, 35)))
        assert _snap140.gold == 44 and _snap140.stage == "4-2", _snap140
        assert _snap140.raw_texts.get("gold") == "44", _snap140.raw_texts
        assert len(_snap140.shop_slots) == 5, _snap140.shop_slots
        assert _snap140.shop_slots[0]["name"] == "Galio"
        assert _snap140.shop_slots[0]["ocr_raw"] == "Galio"
        assert _snap140.ocr_details.get("gold") is None  # custom OCR: no boxes
        assert set(_snap140.timings_ms) >= {"ocr_ms", "template_ms", "total_ms"}
        print("[140/206] Frame-based vision read OK (raw texts + per-slot detail + timings)")

        # 141-150: v1.4.2 Gemini P0 capture fixes (foreground gate,
        # diagnostic/F8, tiered polling, fidelity, Windows safety, redact).
        from tft_vn_coach.capture import (
            BAND_RECTS, MssFrameProvider, apply_redaction, redaction_rects,
            rects_overlap, setup_capture_platform,
        )

        # 141: foreground gate (no grab/OCR when game not foreground) +
        # OCR-blind diagnostic after 100s + diagnostic cap.
        _eng_diag = TriggerEngine()
        for _i in range(12):
            _eng_diag.observe_diagnostic(float(_i * 100))
        assert _eng_diag.counts["ocr_blind_diagnostic"] == 10
        _fg_root = Path(tmpdir) / "capture_not_foreground"
        _fg_root.mkdir()
        _fg_calls = [0]

        def _fg_provider():
            _fg_calls[0] += 1
            return _cap_frame(_fg_calls[0])

        _fg_clock = [0.0]
        _fg_session = CaptureSession(
            root_dir=_fg_root, regions=dict(DEFAULT_REGIONS_1920x1080),
            frame_provider=_fg_provider,
            snapshot_reader=lambda frame: _cap_snap(),
            clock=lambda: _fg_clock[0],
            sleep=lambda s: _fg_clock.__setitem__(0, _fg_clock[0] + s),
            log=lambda _m: None, manual_event=threading.Event(),
            foreground_provider=lambda: False, max_seconds=5,
        )
        _fg_session.run()
        assert _fg_calls[0] == 0 and len(_fg_session.captures) == 0
        _blind_root = Path(tmpdir) / "capture_blind"
        _blind_root.mkdir()
        _blind_clock = [0.0]
        _blind_seed = [0]

        def _blind_provider():
            _blind_seed[0] += 1
            return _cap_frame(_blind_seed[0])

        _blind_session = CaptureSession(
            root_dir=_blind_root, regions=dict(DEFAULT_REGIONS_1920x1080),
            frame_provider=_blind_provider,
            snapshot_reader=lambda frame: HudSnapshot(
                stage=None, gold=None, raw_texts={"gold": "?", "stage": "?"}),
            clock=lambda: _blind_clock[0],
            sleep=lambda s: _blind_clock.__setitem__(0, _blind_clock[0] + s),
            log=lambda _m: None, manual_event=threading.Event(),
            foreground_provider=lambda: {
                "available": True, "is_game": True,
                "title": "League of Legends", "rect": [0, 0, 1920, 1080],
                "client_rect": [0, 0, 1920, 1080]},
            max_seconds=105,
        )
        _blind_session.run()
        assert len(_blind_session.captures) == 1, _blind_session.captures
        assert _blind_session.captures[0]["triggers"] == ["ocr_blind_diagnostic"]
        assert _blind_session.captures[0]["raw_texts"]["gold"] == "?"
        print("[141/206] Foreground gate + OCR-blind diagnostic OK (cap 10)")

        # 142: F8 manual force-capture via injected hotkey starter, even
        # when the game is not foreground and OCR is blind.
        _f8_root = Path(tmpdir) / "capture_f8"
        _f8_root.mkdir()
        _f8_state = {"started": False, "stopped": False}

        def _f8_starter(callback):
            _f8_state["started"] = True
            callback()  # user pressed F8
            return lambda: _f8_state.__setitem__("stopped", True)

        _f8_clock = [0.0]
        _f8_session = CaptureSession(
            root_dir=_f8_root, regions=dict(DEFAULT_REGIONS_1920x1080),
            frame_provider=lambda: _cap_frame(7),
            snapshot_reader=lambda frame: HudSnapshot(stage=None, gold=None),
            clock=lambda: _f8_clock[0],
            sleep=lambda s: _f8_clock.__setitem__(0, _f8_clock[0] + s),
            log=lambda _m: None, foreground_provider=lambda: False,
            hotkey_starter=_f8_starter, max_seconds=3,
        )
        _f8_session.run()
        assert _f8_state == {"started": True, "stopped": True}, _f8_state
        assert len(_f8_session.captures) == 1
        assert _f8_session.captures[0]["triggers"] == ["manual_f8"]
        print("[142/206] F8 manual force-capture OK (listen-only, starter/stop)")

        # 143: shop_changed late-game reserve + mixed lit/gray entering edge.
        _eng_res = TriggerEngine()
        _allbits = (1 << 256) - 1
        assert _eng_res.observe(_cap_snap(stage="3-1", gold=50), 0.0,
                                shop_hash=(0, (0, 0))) == []
        assert _eng_res.observe(_cap_snap(stage="3-1", gold=50), 1.2,
                                shop_hash=(0, (0, 0))) == ["stage_change"]
        for _i, _t in enumerate(range(20, 301, 20)):
            _h = (_allbits if _i % 2 == 0 else 0, (0, 0))
            _tr = _eng_res.observe(_cap_snap(stage="3-1", gold=50),
                                   float(_t), shop_hash=_h)
            assert "shop_changed" in _tr, (_t, _tr)
        assert _eng_res.counts["shop_changed"] == 15
        # Reserve: 16th early shop change is blocked (level 6, <15 min)...
        assert _eng_res.observe(_cap_snap(stage="3-1", gold=50), 320.0,
                                shop_hash=(0, (0, 0))) == []
        # ...and released at level 7.
        _snap_lvl7 = _cap_snap(stage="3-1", gold=50)
        _snap_lvl7.level = 7
        assert "shop_changed" in _eng_res.observe(
            _snap_lvl7, 340.0, shop_hash=(0, (0, 0)))
        assert _eng_res.counts["shop_changed"] == 16
        _eng_mix = TriggerEngine()
        _mixed = _cap_snap(stage="3-1", gold=3, costs=(1, 5, 1, 1, 1))
        _tr = _eng_mix.observe(_mixed, 0.0)
        assert "mixed_lit_gray" in _tr and "gold_low_grayed" in _tr, _tr
        assert _eng_mix.observe(_mixed, 10.0) == []  # staying mixed
        assert _eng_mix.observe(_cap_snap(stage="3-1", gold=50), 20.0) == []
        assert "mixed_lit_gray" in _eng_mix.observe(_mixed, 30.0)  # re-enter
        print("[143/206] Shop reserve (15 early/25 total) + mixed lit/gray OK")

        # 144: augment reroll extra frames (max 4) + stage delay bypass.
        _eng_aug = TriggerEngine()
        assert _eng_aug.observe(_cap_snap(stage="3-2", gold=50), 0.0,
                                augment_hash=(0, (0, 0))) == []
        _tr = _eng_aug.observe(_cap_snap(stage="3-2", gold=50), 0.5,
                               augment_hash=(0, (0, 0)))
        assert "augment_stage" in _tr and "stage_change" in _tr, _tr
        assert _eng_aug.observe(_cap_snap(stage="3-2", gold=50), 2.5,
                                augment_hash=(0, (0, 0))) == ["augment_stage"]
        assert _eng_aug.observe(_cap_snap(stage="3-2", gold=50), 3.5,
                                augment_hash=(_allbits, (0, 0))) == ["augment_stage"]
        assert _eng_aug.observe(_cap_snap(stage="3-2", gold=50), 4.5,
                                augment_hash=(0, (0, 0))) == ["augment_stage"]
        assert _eng_aug.observe(_cap_snap(stage="3-2", gold=50), 5.5,
                                augment_hash=(_allbits, (0, 0))) == []  # max 4
        _eng_soon = TriggerEngine()
        _tr = _eng_soon.observe(_cap_snap(stage="2-2", gold=3), 0.0)
        assert "stage_change" in _tr and "gold_low_grayed" in _tr, _tr
        print("[144/206] Augment burst/reroll (max 4) + stage-delay bypass OK")

        # 145: cheap tier skips OCR when strips unchanged; due timer forces.
        _cheap_root = Path(tmpdir) / "capture_cheap"
        _cheap_root.mkdir()
        _cheap_frames = iter([_cap_frame(3) for _ in range(4)])
        _cheap_reads = [0]

        def _cheap_reader(frame):
            _cheap_reads[0] += 1
            return _cap_snap(stage="2-2", gold=50)

        _cheap_clock = [0.0]
        _cheap_session = CaptureSession(
            root_dir=_cheap_root, regions=dict(DEFAULT_REGIONS_1920x1080),
            frame_provider=lambda: next(_cheap_frames),
            snapshot_reader=_cheap_reader,
            clock=lambda: _cheap_clock[0],
            sleep=lambda s: _cheap_clock.__setitem__(0, _cheap_clock[0] + s),
            log=lambda _m: None, manual_event=threading.Event(),
            foreground_provider=lambda: True,
        )
        _cheap_session.run()
        # Read 1: first frame. Read 2: stage-delay due at +1.2s.
        # Polls 3-4: cheap strips identical -> OCR skipped entirely.
        assert _cheap_reads[0] == 2, _cheap_reads
        assert len(_cheap_session.captures) == 1
        assert _cheap_session.captures[0]["triggers"] == ["stage_change"]
        print("[145/206] Cheap-tier dHash skip OK (reader 2/4 polls, due forces)")

        # 146: JPEG 95 4:4:4 + bands + metadata + zip compression + redact.
        def _jpeg_sampling(path):
            data = Path(path).read_bytes()
            i = 2
            while i + 9 < len(data):
                assert data[i] == 0xFF
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2):
                    ncomp = data[i + 9]
                    return [data[i + 11 + 3 * k] for k in range(ncomp)]
                seg_len = int.from_bytes(data[i + 2:i + 4], "big")
                i += 2 + seg_len
            raise AssertionError("no SOF marker")

        _fid_root = Path(tmpdir) / "capture_fidelity"
        _fid_root.mkdir()
        _fid_session = CaptureSession(
            root_dir=_fid_root, regions=dict(DEFAULT_REGIONS_1920x1080),
            frame_provider=lambda: _cap_frame(3),
            snapshot_reader=lambda frame: _cap_snap(),
            manual_event=threading.Event(),
            cursor_provider=lambda: [123, 456],
        )
        _fid_frame = _cap_frame(3)
        from PIL import ImageDraw as _IDraw
        _fd = _IDraw.Draw(_fid_frame)
        _fd.rectangle([1650, 450, 1750, 550], fill=(255, 255, 255))
        _fd.rectangle([1750, 900, 1850, 1000], fill=(255, 255, 255))
        _fd.rectangle([580, 960, 640, 1020], fill=(255, 0, 0))
        _fid_snap = _cap_snap(stage="3-1", gold=20)
        _fid_snap.ocr_details = {"gold": [{"box": [[1, 2], [3, 2], [3, 4], [1, 4]],
                                           "text": "20", "confidence": 0.97,
                                           "coordinate_space": "region_crop_px"}]}
        _fid_snap.timings_ms = {"ocr_ms": 40.0, "template_ms": 5.0,
                                "total_ms": 50.0}
        _fid_meta = _fid_session._save_capture(
            _fid_frame, _fid_snap, ["manual_f8"],
            timing_ms={"grab_ms": 12.5},
            cheap_hashes={"shop_strip": (12345, (10, 20))},
            cheap_diffs={"shop_strip": 33},
            foreground={"title": "League of Legends", "is_game": True,
                        "rect": [0, 0, 1920, 1080],
                        "client_rect": [0, 0, 1920, 1080]},
        )
        _fid_dir = _fid_session.session_dir
        assert _jpeg_sampling(_fid_dir / _fid_meta["files"]["full"]) == [0x11, 0x11, 0x11]
        for _band in BAND_RECTS:
            assert (_fid_dir / _fid_meta["files"][_band]).is_file(), _band
        with Image.open(_fid_dir / _fid_meta["files"]["full"]) as _full:
            assert max(_full.getpixel((1700, 500))) < 16   # scoreboard redacted
            assert max(_full.getpixel((1800, 950))) < 16   # bottom-right redacted
            assert _full.getpixel((610, 990))[0] > 180     # shop preserved
        with Image.open(_fid_dir / _fid_meta["files"]["shop_strip"]) as _shop:
            assert _shop.getpixel((82, 77))[0] > 180       # tight crop unredacted
        assert _fid_meta["timing_ms"] == {
            "grab_ms": 12.5, "ocr_ms": 40.0, "template_ms": 5.0,
            "total_ms": 62.5}, _fid_meta["timing_ms"]
        assert _fid_meta["dhash"]["shop_strip"]["diff_from_previous"] == 33
        assert _fid_meta["window"]["title"] == "League of Legends"
        assert _fid_meta["cursor"] == [123, 456]
        assert _fid_meta["redaction"]["redacted"] is True
        # hud_hp sits in the right scoreboard band (preserved via redaction_rects),
        # while shop_strip / hud_numbers / hud_stage must never overlap redaction.
        assert "shop_strip" not in _fid_meta["redaction"]["tight_crop_overlap"]
        assert "hud_numbers" not in _fid_meta["redaction"]["tight_crop_overlap"]
        assert _fid_meta["ocr_details"]["gold"][0]["confidence"] == 0.97
        _fid_zip = _fid_session.package()
        with zipfile.ZipFile(_fid_zip) as _z:
            _types = {Path(n).suffix: _z.getinfo(n).compress_type
                      for n in _z.namelist()}
            _index146 = json.loads(_z.read(
                [n for n in _z.namelist() if n.endswith("index.json")][0]
            ).decode("utf-8"))
        assert _types[".jpg"] == zipfile.ZIP_STORED
        assert _types[".png"] == zipfile.ZIP_STORED
        assert _types[".json"] == zipfile.ZIP_DEFLATED
        assert _types[".txt"] == zipfile.ZIP_DEFLATED
        assert _index146["timing_ms_summary"]["total_ms"]["p50"] == 62.5
        # Redact off preserves pixels; small frames clamp bands/redact.
        _noredact_root = Path(tmpdir) / "capture_noredact"
        _noredact_root.mkdir()
        _noredact = CaptureSession(
            root_dir=_noredact_root, regions=dict(DEFAULT_REGIONS_1920x1080),
            frame_provider=lambda: _fid_frame,
            snapshot_reader=lambda frame: _fid_snap,
            manual_event=threading.Event(), redact=False,
        )
        _nr_meta = _noredact._save_capture(_fid_frame, _fid_snap, ["manual_f8"])
        with Image.open(_noredact.session_dir / _nr_meta["files"]["full"]) as _full:
            assert min(_full.getpixel((1700, 500))) > 200
        assert _nr_meta["redaction"]["enabled"] is False
        assert _nr_meta["redaction"]["redacted"] is False
        _small_meta = _noredact._save_capture(
            _cap_frame(1, size=(800, 600)), _fid_snap, ["manual_f8"])
        assert _small_meta["band_rects"]["band_bottom"][2] == 800
        assert _small_meta["band_rects"]["band_left"][3] == 460
        # Configured HP rect is excluded from redaction.
        _hp_regions = dict(DEFAULT_REGIONS_1920x1080)
        _hp_regions["hp"] = [1700, 900, 100, 50]
        assert not any(rects_overlap(r, _hp_regions["hp"])
                       for r in redaction_rects(_hp_regions))
        _hp_frame = Image.new("RGB", (1920, 1080), (200, 200, 200))
        _hp_out = apply_redaction(_hp_frame, redaction_rects(_hp_regions))
        assert _hp_out.getpixel((1750, 925)) == (200, 200, 200)
        assert _hp_out.getpixel((1900, 1000)) == (0, 0, 0)
        print("[146/206] JPEG 95 4:4:4 + bands + metadata + zip mix + redact OK")

        # 147: black-frame streak warning + single diagnostic, no black fill.
        _black_root = Path(tmpdir) / "capture_black"
        _black_root.mkdir()
        _black_frames = iter([Image.new("RGB", (1920, 1080), (0, 0, 0))
                              for _ in range(4)])
        _black_clock = [0.0]
        _black_logs: list[str] = []
        _black_session = CaptureSession(
            root_dir=_black_root, regions=dict(DEFAULT_REGIONS_1920x1080),
            frame_provider=lambda: next(_black_frames),
            snapshot_reader=lambda frame: HudSnapshot(stage=None, gold=None),
            clock=lambda: _black_clock[0],
            sleep=lambda s: _black_clock.__setitem__(0, _black_clock[0] + s),
            log=_black_logs.append, manual_event=threading.Event(),
            foreground_provider=lambda: True,
        )
        _black_session.run()
        assert len(_black_session.captures) == 1, _black_session.captures
        assert _black_session.captures[0]["triggers"] == ["black_frame_diagnostic"]
        assert any("Borderless" in line for line in _black_logs), _black_logs
        print("[147/206] Black-frame warning + single diagnostic OK")

        # 148: incremental index + atexit rewrite (abrupt-kill safety).
        _inc_root = Path(tmpdir) / "capture_incremental"
        _inc_root.mkdir()
        _inc_session = CaptureSession(
            root_dir=_inc_root, regions=dict(DEFAULT_REGIONS_1920x1080),
            frame_provider=lambda: _cap_frame(2),
            snapshot_reader=lambda frame: _cap_snap(),
            manual_event=threading.Event(),
        )
        _inc_session._save_capture(_cap_frame(2), _cap_snap(), ["manual_f8"])
        _inc_index = json.loads(
            (_inc_session.session_dir / "index.json").read_text(encoding="utf-8"))
        assert _inc_index["capture_count"] == 1  # written before package()
        os.remove(_inc_session.session_dir / "index.json")
        _inc_session._atexit_write_index()
        assert (_inc_session.session_dir / "index.json").is_file()
        print("[148/206] Incremental index + atexit rewrite OK")

        # 149: RapidOCR boxes/confidences exposed (3x coords scaled back).
        _reader149 = ScreenVisionReader(
            _R3oStubStore(), regions_path=os.path.join(tmpdir, "no_regions149.json"),
            preprocess=False,
        )
        _reader149.regions = _r3o_shop_regions()
        _reader149._rapid_ocr = lambda arr: (
            [[[[0, 0], [30, 0], [30, 30], [0, 30]], "44", 0.98]], None)
        _snap149 = _reader149.capture_and_read(frame=_cap_frame(4))
        _gold_detail = _snap149.ocr_details["gold"][0]
        assert _gold_detail["confidence"] == 0.98, _gold_detail
        assert _gold_detail["box"][1] == [10.0, 0.0], _gold_detail
        assert set(_snap149.timings_ms) >= {"ocr_ms", "template_ms", "total_ms"}
        print("[149/206] RapidOCR box/confidence + timings OK")

        # 150: monitor choice + platform setup shape + --no-redact wiring.
        _provider150 = MssFrameProvider()
        _provider150.monitors = [
            {"left": 0, "top": 0, "width": 3840, "height": 1080},
            {"left": 0, "top": 0, "width": 1920, "height": 1080},
            {"left": 1920, "top": 0, "width": 1920, "height": 1080},
        ]
        _provider150._sct = object()  # pretend mss initialised
        _provider150.set_game_window_rect([2000, 0, 1920, 1080])
        assert _provider150.selected_monitor["left"] == 1920
        _provider150.set_game_window_rect(None)
        assert _provider150.selected_monitor["left"] == 0
        assert _provider150.selected_monitor["width"] == 1920  # primary, not virtual
        _platform150 = setup_capture_platform()
        assert set(_platform150) == {"dpi_awareness", "process_priority"}
        _info150 = collect_system_info(
            monitors=_provider150.monitors,
            selected_monitor=_provider150.selected_monitor,
            platform_setup=_platform150, redact_enabled=False)
        assert _info150["selected_monitor"]["width"] == 1920
        assert _info150["redact_enabled"] is False
        _main_src = Path(ROOT, "main.py").read_text(encoding="utf-8")
        assert '"--no-redact"' in _main_src
        assert "redact=not args.no_redact" in _main_src
        assert "frame_provider_factory=mss_frame_provider" in _main_src
        print("[150/206] Monitor choice + platform setup + --no-redact wiring OK")

        # ---- v1.4.2 audit & Phase-1 hardening checks (151)-(157) ----
        # 151: .bat files must be pure ASCII with Windows CRLF line endings.
        for _bat_name in ("run.bat", "stop_llm.bat"):
            _bat_bytes = (Path(ROOT) / _bat_name).read_bytes()
            assert all(b < 128 for b in _bat_bytes), f"{_bat_name} contains non-ASCII bytes"
            assert b"\r\n" in _bat_bytes, f"{_bat_name} missing CRLF line endings"
            assert b"\n" not in _bat_bytes.replace(b"\r\n", b""), f"{_bat_name} has bare LF lines"
        print("[151/206] Batch files ASCII + CRLF check OK (run.bat, stop_llm.bat)")

        # 152: PySide6 Win32HotkeyFilter QByteArray/VoidPtr/(bool,int) + leak guard + latency footer.
        _ov_w32_src = inspect.getsource(_ov.install_win32_hotkey)
        assert 'b"windows_generic_MSG"' in _ov_w32_src, "Win32HotkeyFilter must handle QByteArray/bytes eventType"
        assert "from_address" in _ov_w32_src, "Win32HotkeyFilter must support PySide6 VoidPtr via from_address"
        assert "return True, 0" in _ov_w32_src and "return False, 0" in _ov_w32_src, (
            "PySide6 nativeEventFilter must return (bool, int)")
        assert "if registered and _user32 is not None:" in _ov_w32_src, (
            "install_win32_hotkey must unregister on error after RegisterHotKey")
        _lat_advice = {
            "mode": "hybrid_llm", "llm_status": "online", "comp": "TestComp",
            "comp_avg": 4.1, "plan": {"action": "save", "buy": [], "sell": [],
                                      "in": [], "out": [], "carry": "", "items": {}, "front": []},
            "latency": {"ocr_ms": 350.0, "llm_ms": 900.0, "total_ms": 1250.0},
        }
        _lat_txt = format_advice_text(_lat_advice)
        assert "Độ trễ: OCR 0.35s · LLM 0.90s · Tổng 1.25s" in _lat_txt, _lat_txt
        print("[152/206] PySide6 hotkey filter + leak guard + latency footer OK")

        # 153: 64-bit Windows process priority + MssFrameProvider.close().
        _plat153 = setup_capture_platform()
        if sys.platform == "win32":
            assert _plat153["process_priority"] == "below_normal", _plat153
        _closed153 = {"called": False}

        class _ClosableSct:
            def close(self):
                _closed153["called"] = True

        _mp153 = MssFrameProvider()
        _mp153._sct = _ClosableSct()
        _mp153.close()
        assert _closed153["called"] is True and _mp153._sct is None
        print("[153/206] 64-bit Windows SetPriorityClass + MssFrameProvider.close() OK")

        # 154: _sell_value unknown cost returns 0 (never -1) + multi-copy bench fallback sell sum.
        assert coach._sell_value({"name": "NonExistentChamp", "stars": 1}) == 0
        assert coach._sell_value({"name": "NonExistentChamp", "stars": 2}) == 0
        assert coach._sell_value({"name": "NonExistentChamp", "stars": 3}) == 0
        _comp154 = store.comps[0]
        _off_unit = next(
            u for u, c in store.unit_en_to_cost.items()
            if c == 3 and store.is_shop_unit(u) and u not in _comp154.units_en
        )
        _on_unit = next(
            u for u in _comp154.units_en
            if (store.unit_en_to_cost.get(u) or 0) == 5 and store.is_shop_unit(u)
        )
        _board154 = [
            {"name": u, "stars": 2, "items": []}
            for u in _comp154.units_en[:4] if u != _on_unit
        ]
        # Bench has 1* off-unit (3g) + 2* off-unit (8g) = 11g total sell income
        # (old next() bug saw only 3+3=6g and could only buy 1 copy of the 5-cost).
        _st154 = {
            "stage": "4-2", "level": 7, "gold": 0, "hp": 80, "board_max": 7,
            "board": _board154,
            "bench": [
                {"name": _off_unit, "stars": 1, "items": []},
                {"name": _off_unit, "stars": 2, "items": []},
            ],
            "waiting_items": [],
            "shop": [{"name": _on_unit, "cost": 5}, {"name": _on_unit, "cost": 5}],
        }
        _adv154 = HybridTFTCoach(store).advise_round(_st154, use_llm=False)
        assert _adv154["comp"] == _comp154.name, _adv154["comp"]
        assert len(_adv154["plan"]["sell"]) == 2, _adv154["plan"]
        assert len(_adv154["plan"]["buy"]) == 2, _adv154["plan"]
        print("[154/206] _sell_value unknown cost=0 + multi-copy bench sell value OK")

        # 155: Parallel TemplateLibrary.sync deterministic order + llm_setup zip-slip & UA version.
        from tft_vn_coach import __version__ as _coach_ver
        assert _llm.USER_AGENT == f"tft-vn-coach-setup/{_coach_ver}", _llm.USER_AGENT
        with tempfile.TemporaryDirectory() as _td155:
            _td155 = Path(_td155)
            _evil_zip = _td155 / "evil.zip"
            with zipfile.ZipFile(_evil_zip, "w") as _zf:
                _zf.writestr("../escaped.txt", b"bad")
                _zf.writestr("llama-server.exe", b"fake")
            assert _llm.download_and_extract(_evil_zip.as_uri(), _td155 / "out") is None
            assert not (_td155 / "escaped.txt").exists()
            _nested_zip = _td155 / "nested.zip"
            with zipfile.ZipFile(_nested_zip, "w") as _zf:
                _zf.writestr("build/bin/llama-server.exe", b"fake")
            _found_nested = _llm.download_and_extract(_nested_zip.as_uri(), _td155 / "out_nested")
            assert _found_nested is not None and _found_nested.name == "llama-server.exe"
        _lib155 = TemplateLibrary(template_dir=os.path.join(tmpdir, "templates_par"))
        _st155 = _lib155.sync(fetch_json=_fake_fetch_json, fetch_bytes=_fake_fetch_bytes)
        assert _st155["status"] == "downloaded" and _lib155.load()
        assert _lib155.keys == sorted(_fake_champs.keys())
        print("[155/206] Parallel template sync order + llm_setup zip-slip/nested/UA OK")

        # 156: vision._last_hud preserves last known non-None value across a flaky None frame.
        _reader156 = ScreenVisionReader(
            _R3oStubStore(), regions_path=os.path.join(tmpdir, "no_regions156.json"),
            preprocess=False,
        )
        _reader156.regions = _r3o_shop_regions()
        _gold_seq156 = iter(["44", "", "40"])
        _shop_ocr_calls156 = [0]

        def _ocr156(img):
            w = img.width // 3
            if w == DEFAULT_REGIONS_1920x1080["gold"][2]:  # gold rect
                return next(_gold_seq156, "40")
            if 141 <= w <= 145:  # shop rect
                _shop_ocr_calls156[0] += 1
                return "Galio"
            return ""

        _reader156._ocr_fn = _ocr156
        _frame156 = _cap_frame(9)
        _s1 = _reader156.capture_and_read(frame=_frame156)  # gold=44 -> OCR shop (5 calls)
        _c_after_1 = _shop_ocr_calls156[0]
        _s2 = _reader156.capture_and_read(frame=_frame156)  # gold=None -> dHash reuse (0 new calls)
        _c_after_2 = _shop_ocr_calls156[0]
        _s3 = _reader156.capture_and_read(frame=_frame156)  # gold=40 != preserved 44 -> re-OCR shop!
        _c_after_3 = _shop_ocr_calls156[0]
        assert _s1.gold == 44 and _s2.gold is None and _s3.gold == 40
        assert _c_after_2 == _c_after_1 and _c_after_3 > _c_after_2, (_c_after_1, _c_after_2, _c_after_3)
        print("[156/206] Vision _last_hud preserves non-None value across flaky None frame OK")

        # 157: main.preflight_check + --demo skips template network sync.
        _pf_ok = main.preflight_check(
            monitors=[{"left": 0, "top": 0, "width": 1920, "height": 1080},
                      {"left": 0, "top": 0, "width": 1920, "height": 1080}],
            dpi_scale=1.0,
        )
        assert _pf_ok == [], _pf_ok
        _pf_bad = main.preflight_check(
            monitors=[{"left": 0, "top": 0, "width": 2560, "height": 1440},
                      {"left": 0, "top": 0, "width": 2560, "height": 1440}],
            dpi_scale=1.25,
        )
        assert len(_pf_bad) == 2 and any("2560x1440" in w for w in _pf_bad) and any("125%" in w for w in _pf_bad), _pf_bad
        assert "if not args.demo:" in _main_src, "main.py must skip templates.sync() in --demo mode"
        print("[157/206] Preflight check + --demo template skip OK")

        # ---- Phase-0 real-match calibration & speedup checks (158)-(160) ----
        # 158: standalone TFT VN client window detection ('TFT  ' / TFTClient-Win64-Shipping.exe).
        from tft_vn_coach.capture import is_tft_game_window
        assert is_tft_game_window("TFT  ") is True
        assert is_tft_game_window("Teamfight Tactics") is True
        assert is_tft_game_window("League of Legends (TM) Client") is True
        assert is_tft_game_window("SomeOtherTitle", r"C:\Riot Games\TFT\TFTClient-Win64-Shipping.exe") is True
        assert is_tft_game_window("Google Chrome", r"C:\Program Files\Chrome\chrome.exe") is False
        print("[158/206] Standalone TFT client foreground detection OK")

        # 159: parse_stage with icon noise + dynamic gold-ring HP tracker.
        from tft_vn_coach.vision import detect_player_hp_rect, parse_stage
        assert parse_stage("& 1-4") == (1, 4)
        assert parse_stage("1 2-3") == (2, 3)
        assert parse_stage("4 - 2") == (4, 2)
        assert parse_stage("no stage") == (None, None)
        _hp_test_frame = Image.new("RGB", (1920, 1080), (20, 25, 35))
        _ImageDraw159 = __import__("PIL.ImageDraw", fromlist=["ImageDraw"]).ImageDraw
        _d159 = _ImageDraw159(_hp_test_frame)
        # Distractor: bright golden winstreak ring on an opponent avatar (x>=1855) must be ignored.
        _d159.ellipse([1858, 240, 1912, 294], outline=(235, 190, 50), width=6)
        # Real player HP pill double metallic-gold horizontal borders at y=585 and y=619 (6th place).
        _d159.rectangle([1780, 585, 1830, 586], fill=(156, 121, 49))
        _d159.rectangle([1780, 619, 1830, 620], fill=(156, 121, 49))
        _dyn_hp = detect_player_hp_rect(_hp_test_frame)
        assert _dyn_hp is not None and _dyn_hp[0] == 1780 and 584 <= _dyn_hp[1] <= 590, _dyn_hp
        assert detect_player_hp_rect(Image.new("RGB", (1920, 1080), (20, 25, 35))) is None
        print("[159/206] parse_stage icon noise + dynamic gold-pill HP tracker OK")

        # 160: rec-only 2-tuple (text, conf) RapidOCR output + hud_hp separate from hud_numbers.
        _reader160 = ScreenVisionReader(
            _R3oStubStore(), regions_path=os.path.join(tmpdir, "no_regions160.json"),
            preprocess=False,
        )
        _reader160._rapid_ocr = lambda arr: ([("29", 0.99)], None)
        _reader160._rapid_rec_only = True
        _t160, _d160, _ms160 = _reader160._run_ocr_detailed(Image.new("RGB", (65, 30), (0, 0, 0)))
        assert _t160 == "29" and _d160 and _d160[0]["confidence"] == 0.99 and _d160[0]["box"] is None
        _cr160 = crop_rects(DEFAULT_REGIONS_1920x1080)
        assert "hud_numbers" in _cr160 and "hud_hp" in _cr160
        assert _cr160["hud_numbers"][3] < 120, _cr160["hud_numbers"]  # stays tight at bottom bar
        print("[160/206] Rec-only RapidOCR 2-tuple + separate hud_hp crop OK")

        # 161: Vietnamese trait normalization & lookup ("Đồ Tể" -> Slayer, "Dũng Sĩ" -> Juggernaut).
        from tft_vn_coach.metatft import normalize_trait_key as _norm_trait
        from tft_vn_coach.vision import parse_trait_slot_text as _parse_trait_slot

        assert _norm_trait("Đồ Tể") == "dote", _norm_trait("Đồ Tể")
        assert _norm_trait("Dũng Sĩ") == "dungsi", _norm_trait("Dũng Sĩ")
        assert _norm_trait("Pháp Sư") == "phapsu", _norm_trait("Pháp Sư")
        assert store.resolve_trait_name("Đồ Tể") == "Slayer", store.resolve_trait_name("Đồ Tể")
        assert store.resolve_trait_name("Dũng Sĩ") == "Juggernaut", store.resolve_trait_name("Dũng Sĩ")
        assert store.resolve_trait_name("Phap Sur") == "Arcanist", store.resolve_trait_name("Phap Sur")
        assert store.resolve_trait_name("8-Bit") == "8-Bit", store.resolve_trait_name("8-Bit")
        print("[161/206] Vietnamese trait normalization & resolve_trait_name OK")

        # 162: parse_trait_slot_text handles active leading counts, inactive traits, and "8-Bit".
        assert _parse_trait_slot("3Pentakill", store) == ("Pentakill", 3)
        assert _parse_trait_slot("2 Dung Si", store) == ("Juggernaut", 2)
        assert _parse_trait_slot("8-Bit", store) == ("8-Bit", None)
        assert _parse_trait_slot("1 8-Bit", store) == ("8-Bit", 1)
        assert _parse_trait_slot("D6 Te 11", store) == ("Slayer", None)
        assert _parse_trait_slot("K/DA.", store) == ("K/DA", None)
        assert _parse_trait_slot("", store) == (None, None)
        print("[162/206] parse_trait_slot_text active/inactive/8-Bit OK")

        # 163: trait-based comp matching when board/bench are empty, unit priority when owned.
        _comp_tr = store.match_best_comp([], active_traits={"Pentakill": 3, "Juggernaut": 2})
        _ct_tr = store.comp_trait_counts(_comp_tr) if _comp_tr else {}
        assert (
            _comp_tr is not None
            and _comp_tr.cluster_id != store.comps[0].cluster_id
            and _ct_tr.get("Pentakill", 0) >= 3
            and _ct_tr.get("Juggernaut", 0) >= 2
        ), (_comp_tr, _ct_tr)
        _comp_hs = store.match_best_comp([], active_traits={"Heartsteel": 2, "Encore": 1})
        assert _comp_hs is not None and "Heartsteel" in _comp_hs.name, _comp_hs
        _comp_owned = store.match_best_comp(
            list(store.comps[0].units_en[:4]),
            active_traits={"Pentakill": 5},
        )
        assert _comp_owned is not None and _comp_owned.cluster_id == store.comps[0].cluster_id
        print("[163/206] Trait-based match_best_comp + owned-unit priority OK")

        # 164: advice_for_snapshot wires snap.traits into round prompt + augment_pick comp & status line.
        _coach164 = HybridTFTCoach(store, server_url="http://127.0.0.1:9")
        _snap164_round = HudSnapshot(
            stage="2-6", level=5, gold=26, hp=90,
            shop=[{"name": "Karthus", "cost": 4}],
            traits={"Pentakill": 5, "Juggernaut": 2},
        )
        _adv164_round = advice_for_snapshot(_coach164, _snap164_round)
        assert "Pentakill" in (_adv164_round.get("comp") or ""), _adv164_round.get("comp")
        assert "Pentakill 5" in (_adv164_round.get("prompt") or ""), _adv164_round.get("prompt")
        assert "Tộc/hệ: 2" in (_adv164_round.get("ocr_status") or ""), _adv164_round.get("ocr_status")
        _augs164 = list(store.api_to_augment.values())[:3]
        _snap164_aug = HudSnapshot(
            stage="4-2", level=None, gold=None, hp=None,
            augments=_augs164,
            traits={"Pentakill": 5, "Juggernaut": 2},
        )
        _adv164_aug = advice_for_snapshot(_coach164, _snap164_aug)
        assert _adv164_aug.get("mode") == "augment_pick", _adv164_aug
        assert "Pentakill" in (_adv164_aug.get("comp") or ""), _adv164_aug.get("comp")
        assert _adv164_aug.get("ocr_status") == "Lõi đọc được 3/3 ô · Tộc/hệ: 2", _adv164_aug.get("ocr_status")
        print("[164/206] advice_for_snapshot trait wiring + augment_pick status line OK")

        # 165: preprocess_gold_digits removes warm-yellow coin icon while keeping white digits.
        from tft_vn_coach.vision import preprocess_gold_digits as _prep_gold
        import numpy as _np165

        _gold_syn = Image.new("RGB", (65, 30), (18, 25, 32))
        _d165 = __import__("PIL.ImageDraw", fromlist=["ImageDraw"]).ImageDraw(_gold_syn)
        # Yellow coin icon on the left (R-B = 100 >= 55) must vanish completely.
        _d165.ellipse([2, 6, 16, 22], fill=(195, 165, 95))
        # White digit stroke on the right (R-B = 5 < 55) must survive.
        _d165.rectangle([30, 6, 36, 24], fill=(245, 245, 240))
        _gold_bin = _np165.asarray(_prep_gold(_gold_syn))
        assert _gold_bin.max() == 255 and _gold_bin.shape[1] < 30, _gold_bin.shape  # coin cropped out
        # Low-confidence (<0.50) gold read from real RapidOCR path must be ignored.
        _r165 = ScreenVisionReader(
            _R3oStubStore(), regions_path=os.path.join(tmpdir, "no_regions165.json"),
            preprocess=True,
        )
        _r165._rapid_ocr = lambda arr: ([("34", 0.35)], None)
        _r165._rapid_rec_only = True
        _s165 = _r165.capture_and_read(frame=Image.new("RGB", (1920, 1080), (18, 25, 32)))
        assert _s165.gold is None, _s165.gold
        print("[165/206] Gold white-digit mask (coin suppression) + low-conf gate OK")

        # 166: shop_slots suppresses single-digit/punctuation noise ('1') from raw_log, keeps >=2-letter misses.
        _errs166: list[str] = []
        _r166 = ScreenVisionReader(
            store, regions_path=os.path.join(tmpdir, "no_regions166.json"),
            ocr_fn=lambda im: "1" if im.width == 120 else "XyzQux", preprocess=False,
        )
        _r166._read_shop_slots(
            [Image.new("RGB", (40, 20), "black"), Image.new("RGB", (50, 20), "black")],
            errors=_errs166,
        )
        assert len(_errs166) == 1 and "XyzQux" in _errs166[0], _errs166
        print("[166/206] Shop raw_log single-digit noise suppression OK")

        # 167 (wiring-check): exclude_window_from_capture safe no-op + PySide6 fixed width & capture exclusion wired.
        from tft_vn_coach.overlay import exclude_window_from_capture as _excl_cap, _run_pyside6_overlay as _rp167

        assert _excl_cap(0) is False
        _src167 = inspect.getsource(_rp167)
        assert (
            "setFixedWidth(444)" in _src167
            and "exclude_window_from_capture" in _src167
            and "setWindowOpacity" in _src167
            and "setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground" not in _src167
            and "WA_ShowWithoutActivating" in _src167
            and "WindowDoesNotAcceptFocus" in _src167
        )
        print("[167/206] Overlay fixed width + WDA_EXCLUDEFROMCAPTURE + no-focus-steal OK")

        # 168: v1.5 MetaComp metadata (levelling, HeroAugment, Emblem >=50%, VI item names).
        _c_emblems = [c for c in store.comps if c.required_emblems]
        _c_heroes = [c for c in store.comps if c.requires_hero_augment]
        assert len(_c_emblems) >= 4, _c_emblems
        assert len(_c_heroes) >= 5, _c_heroes
        assert any(c.levelling for c in store.comps)
        assert any(c.carry_units and c.carry_items for c in store.comps)
        assert store.item_name_vi("Chalice of Power") != "" and len(store.item_en_to_vi) >= 100
        print(f"[168/206] v1.5 MetaComp metadata OK (emblems={len(_c_emblems)}, hero_aug={len(_c_heroes)}, vi_items={len(store.item_en_to_vi)})")

        # 169: v1.5 shop tags by stage (Stage 2 softens BỎ -> GIỮ MÁU?, Stage 3+ uses BỎ),
        # pair tag ONLY for in-shop duplicates, unaffordable LÕI downgraded to THUỘC BÀI.
        from tft_vn_coach.coach import (
            compute_state_hash as _state_hash,
            evaluate_shop_tags as _eval_tags,
        )
        from tft_vn_coach.overlay import format_v15_overlay as _fmt_v15

        _comp169 = store.comps[0]
        _core169 = (_comp169.carry_units or _comp169.units_en)[0]
        _core_cost = store.unit_en_to_cost.get(_core169, 4)
        _outside169 = next(
            u for u in store.unit_en_to_cost
            if store.is_shop_unit(u) and u not in _comp169.units_en
        )
        _tags_s2 = _eval_tags(
            {
                "stage": "2-3", "gold": 20, "hp": 88,
                "shop": [
                    {"name": _core169, "cost": _core_cost, "slot": 0},
                    {"name": _outside169, "cost": 1, "slot": 1},
                    {"name": _outside169, "cost": 1, "slot": 2},
                ],
            },
            _comp169, store,
        )
        assert _tags_s2[0]["tag"] == "LÕI" and not _tags_s2[0]["pair"], _tags_s2[0]
        assert _tags_s2[1]["tag"] == "GIỮ MÁU?" and _tags_s2[1]["pair"] is True, _tags_s2[1]
        assert _tags_s2[2]["tag"] == "GIỮ MÁU?" and _tags_s2[2]["pair"] is True, _tags_s2[2]
        assert _tags_s2[3]["tag"] == "—", _tags_s2[3]
        # Stage 3-5 with insufficient gold for core unit: BỎ active + unaffordable core downgraded.
        _tags_s3 = _eval_tags(
            {
                "stage": "3-5", "gold": max(0, _core_cost - 1), "hp": 70,
                "shop": [
                    {"name": _core169, "cost": _core_cost, "slot": 0},
                    {"name": _outside169, "cost": 1, "slot": 1},
                ],
            },
            _comp169, store,
        )
        if _core_cost > 0:
            assert _tags_s3[0]["tag"] == "THUỘC BÀI" and "thiếu" in _tags_s3[0]["note"], _tags_s3[0]
        assert _tags_s3[1]["tag"] == "BỎ" and _tags_s3[1]["pair"] is False, _tags_s3[1]
        print("[169/206] v1.5 shop tags (Stage 2 softening, in-shop ★CẶP, gold check) OK")

        # 170: v1.5 4-line fixed overlay + neutral wording + HP <= 35 disables quiet save.
        _coach170 = HybridTFTCoach(store, server_url="http://127.0.0.1:9")
        _adv170_quiet = main.advice_for_snapshot_v15(
            _coach170,
            HudSnapshot(
                stage="3-2", level=6, gold=42, hp=68,
                shop=[{"name": _outside169, "cost": 1, "slot": 0}],
            ),
            comp=_comp169, pinned=True,
        )
        _txt170 = _fmt_v15(_adv170_quiet)
        _lines170 = _txt170.splitlines()
        assert len(_lines170) == 4, _lines170
        assert "Ổn — giữ vàng" not in _txt170 and "Shop không có bài" in _lines170[0], _lines170[0]
        assert "(shop đọc 1/5)" in _lines170[1], _lines170[1]
        assert "đã pin" in _lines170[2], _lines170[2]
        # HP <= 35 disables quiet save -> urges ROLL to stabilize.
        _adv170_lowhp = main.advice_for_snapshot_v15(
            _coach170,
            HudSnapshot(
                stage="4-2", level=7, gold=30, hp=28,
                shop=[{"name": _outside169, "cost": 1, "slot": 0}],
            ),
            comp=_comp169, pinned=True,
        )
        assert _adv170_lowhp["low_hp"] is True and _adv170_lowhp["econ_call"] == "ROLL", _adv170_lowhp
        assert "MÁU THẤP 28" in _adv170_lowhp["lines"][0], _adv170_lowhp["lines"][0]
        print("[170/206] v1.5 4-line overlay, neutral wording & HP<=35 panic rule OK")

        # 171: v1.5 augment_pick 4-line display uses REAL rarity (Bạc/Vàng/Kim Cương), never fake S/A/B/C
        # when no augments_tiers cache is loaded.
        _saved_g171 = dict(store.augment_tiers_global)
        _saved_c171 = dict(store.comp_augment_tiers)
        _saved_rt171 = {k: v.get("tier") for k, v in store.api_to_augment.items() if "tier" in v}
        store.augment_tiers_global = {}
        store.comp_augment_tiers = {}
        for _rec171 in store.api_to_augment.values():
            _rec171.pop("tier", None)
        try:
            _augs171 = list(store.api_to_augment.values())[:3]
            _adv171 = main.advice_for_snapshot_v15(
                HybridTFTCoach(store, server_url="http://127.0.0.1:9"),
                HudSnapshot(stage="4-2", level=None, gold=None, hp=None, augments=_augs171),
            )
            _txt171 = _fmt_v15(_adv171)
            assert len(_txt171.splitlines()) == 4, _txt171
            assert "LÕI:" in _txt171 and "chưa có dữ liệu tier S/A/B/C" in _txt171, _txt171
        finally:
            store.augment_tiers_global = _saved_g171
            store.comp_augment_tiers = _saved_c171
            for _k171, _tv171 in _saved_rt171.items():
                store.api_to_augment[_k171]["tier"] = _tv171
        print("[171/206] v1.5 augment screen 4-line honest rarity (no fake S/A/B/C) OK")

        # 172: v1.5 on-demand LLM state_hash discards stale LLM output when shop/stage changes mid-call.
        _coach172 = HybridTFTCoach(store, server_url="http://127.0.0.1:9")
        _coach172.is_llm_online = lambda: True  # type: ignore[method-assign]
        _coach172.ask_llm = lambda prompt, **kw: (  # type: ignore[method-assign]
            {"action": "save", "buy": [], "sell": [], "in": [], "out": [], "carry": "", "items": {}, "front": []},
            None,
        )
        _st172_a = {"stage": "3-2", "level": 6, "gold": 40, "shop": [{"name": _outside169, "cost": 1}]}
        _st172_b = {"stage": "3-2", "level": 6, "gold": 38, "shop": [{"name": _core169, "cost": _core_cost}]}
        assert _state_hash(_st172_a) != _state_hash(_st172_b)
        _res_stale = _coach172.ask_llm_if_fresh(_st172_a, get_current_hash=lambda: _state_hash(_st172_b))
        assert _res_stale["stale"] is True and _res_stale["advice"] is None, _res_stale
        _res_fresh = _coach172.ask_llm_if_fresh(_st172_a, get_current_hash=lambda: _state_hash(_st172_a))
        assert _res_fresh["stale"] is False and _res_fresh["advice"] is not None, _res_fresh
        print("[172/206] v1.5 state_hash invalidates stale on-demand LLM results OK")

        # 173-176: v1.5 Settle-Window auto-updater (foreground gate, animation skip,
        # 0.5s cooldown + F9 force bypass, shop-UI gate).
        from tft_vn_coach.watcher import (
            SettleWindowWatcher as _SettleWatcher,
            detect_shop_ui as _detect_shop_ui,
        )
        _ImageDraw173 = __import__("PIL.ImageDraw", fromlist=["ImageDraw"]).ImageDraw

        def _pattern_frame(seed_val: int) -> Image.Image:
            im = Image.new("RGB", (1920, 1080), (15, 20, 30))
            dr = _ImageDraw173(im)
            # Distinct bold stripes across the shop strip so dHash differs widely per seed.
            for k in range(6):
                x0 = 560 + ((seed_val * 53 + k * 147) % 820)
                dr.rectangle([x0, 935, x0 + 65, 1068], fill=(220, 220, 220))
            return im

        # [173] Non-foreground -> zero frame grabs, zero OCR triggers.
        _grabs173 = [0]
        _trig173 = [0]
        def _prov173():
            _grabs173[0] += 1
            return _pattern_frame(1)
        _w173 = _SettleWatcher(
            frame_provider=_prov173,
            on_settled_frame=lambda f, force: _trig173.__setitem__(0, _trig173[0] + 1),
            foreground_provider=lambda: False,
        )
        assert _w173.step() == "not_foreground" and _grabs173[0] == 0 and _trig173[0] == 0
        print("[173/206] Settle-Window foreground gate (0 grabs when not foreground) OK")

        # [174] Shop animation skip -> waits for 2 consecutive stable frames before firing once.
        _frames174 = [
            _pattern_frame(1),  # t=0.00 settling (1/2)
            _pattern_frame(2),  # t=0.25 animating (changed!)
            _pattern_frame(3),  # t=0.50 animating (changed!)
            _pattern_frame(3),  # t=0.75 settled (2/2) -> TRIGGERED!
            _pattern_frame(3),  # t=1.00 settled_unchanged
        ]
        _idx174 = [0]
        _clk174 = [0.0]
        _trigs174: list[bool] = []
        def _prov174():
            im = _frames174[min(_idx174[0], len(_frames174) - 1)]
            _idx174[0] += 1
            return im
        _w174 = _SettleWatcher(
            frame_provider=_prov174,
            on_settled_frame=lambda f, force: _trigs174.append(force),
            foreground_provider=lambda: True,
            clock=lambda: _clk174[0],
        )
        _res174 = []
        for _t in (0.0, 0.25, 0.50, 0.75, 1.00):
            _clk174[0] = _t
            _res174.append(_w174.step())
        assert _res174 == ["settling", "animating", "animating", "triggered", "settled_unchanged"], _res174
        assert _trigs174 == [False], _trigs174
        print("[174/206] Settle-Window skips shop animation until 2 stable frames OK")

        # [175] 0.5s cooldown blocks back-to-back auto OCR; F9 force_refresh bypasses cooldown.
        _f_a = _pattern_frame(10)
        _f_b = _pattern_frame(20)
        _cur175 = [_f_a]
        _clk175 = [10.0]
        _trigs175: list[bool] = []
        _w175 = _SettleWatcher(
            frame_provider=lambda: _cur175[0],
            on_settled_frame=lambda f, force: _trigs175.append(force),
            foreground_provider=lambda: True,
            cooldown_s=0.50,
            clock=lambda: _clk175[0],
        )
        assert _w175.step() == "settling"
        _clk175[0] = 10.25
        assert _w175.step() == "triggered"  # last_ocr_ts = 10.25
        _cur175[0] = _f_b
        _clk175[0] = 10.40
        assert _w175.step() == "animating"
        _clk175[0] = 10.60  # elapsed 0.35s < 0.50s cooldown!
        assert _w175.step() == "cooldown"
        # F9 force_refresh bypasses cooldown immediately!
        assert _w175.force_refresh() is True
        assert _trigs175 == [False, True], _trigs175
        print("[175/206] Settle-Window 0.5s cooldown + F9 force bypass OK")

        # [176] detect_shop_ui separates Refresh-button shop frame from carousel/blank + gate skips.
        _shop_im = Image.new("RGB", (1920, 1080), (18, 22, 30))
        _dr176 = _ImageDraw173(_shop_im)
        # Draw ~160 warm-gold coin pixels inside REFRESH_BUTTON_RECT (335, 998, 530, 1068)
        _dr176.rectangle([390, 1030, 405, 1039], fill=(195, 165, 95))
        assert _detect_shop_ui(_shop_im) is True
        assert _detect_shop_ui(Image.new("RGB", (1920, 1080), (200, 160, 60))) is False  # carousel gold floor
        _trigs176 = [0]
        _w176 = _SettleWatcher(
            frame_provider=lambda: Image.new("RGB", (1920, 1080), (200, 160, 60)),
            on_settled_frame=lambda f, force: _trigs176.__setitem__(0, _trigs176[0] + 1),
            foreground_provider=lambda: True,
            shop_gate=_detect_shop_ui,
            clock=lambda: 50.0,
        )
        assert _w176.step() == "settling"
        assert _w176.step() == "skipped_gate" and _trigs176[0] == 0
        print("[176/206] detect_shop_ui + Settle-Window shop_gate OK")

        # 177: match_top_comps hides Emblem/HeroAugment conditional comps by default (Spec §4.5).
        _top3_clean = store.match_top_comps([], active_traits={"Pentakill": 3, "Juggernaut": 2}, limit=3, hide_conditional=True)
        assert len(_top3_clean) == 3, _top3_clean
        assert all(not c.is_conditional for c in _top3_clean), [(c.name, c.required_emblems, c.requires_hero_augment) for c in _top3_clean]
        _top_all = store.match_top_comps([], limit=63, hide_conditional=False)
        assert any(c.is_conditional for c in _top_all)
        print("[177/206] match_top_comps hides Emblem/HeroAugment comps OK")

        # 178: CompPinManager cycles auto -> #1 -> #2 -> #3 -> auto with 'khi nào nên chọn' hints.
        from tft_vn_coach.coach import (
            CompPinManager as _PinMgr,
            evaluate_pivot_warnings as _eval_pivots,
        )
        _pm178 = _PinMgr(store, hide_conditional=True)
        _pm178.update_candidates([], active_traits={"Heartsteel": 2, "Encore": 1})
        _c0, _p0 = _pm178.active_comp()
        assert _c0 is not None and _p0 is False
        _c1, _p1, _s1 = _pm178.cycle_pin()
        assert _p1 is True and _c1 == _pm178.top3[0] and "Hướng phụ:" in _s1, _s1
        _c2, _p2, _s2 = _pm178.cycle_pin()
        assert _p2 is True and _c2 == _pm178.top3[1] and _pm178.active_comp() == (_c2, True)
        _c3, _p3, _s3 = _pm178.cycle_pin()
        assert _p3 is True and _c3 == _pm178.top3[2]
        _c4, _p4, _s4 = _pm178.cycle_pin()
        assert _p4 is False and "Mở khóa pin" in _s4
        print("[178/206] CompPinManager F7 cycle + alternative hints OK")

        # 179: Hard-evidence pivot warnings fire ONLY on observed hard triggers (Spec §4.5).
        _fast8 = next((c for c in store.comps if "Fast 8" in (c.levelling or "") or "Fast 9" in (c.levelling or "")), store.comps[0])
        _piv_hp = _eval_pivots(
            {"stage": "4-2", "level": 7, "gold": 12, "hp": 25, "active_traits": {}},
            _fast8, store,
        )
        assert any("HP 25" in w for w in _piv_hp), _piv_hp
        _comp_with_core = next((c for c in store.comps if c.core_traits and store.comp_trait_counts(c).get(c.core_traits[0], 0) >= 2), store.comps[0])
        _piv_trait = _eval_pivots(
            {"stage": "4-1", "level": 7, "gold": 40, "hp": 70, "active_traits": {"Encore": 1}},
            _comp_with_core, store,
        )
        assert any("4-1+" in w for w in _piv_trait), _piv_trait
        _emb_comp = next(c for c in store.comps if c.required_emblems)
        _piv_emb_32 = _eval_pivots(
            {"stage": "3-2", "level": 6, "gold": 30, "hp": 80, "active_traits": {"Encore": 1}},
            _emb_comp, store,
        )
        assert any("Ghi chú:" in w and "ở 4-2" in w for w in _piv_emb_32), _piv_emb_32
        assert not any("bỏ pin" in w for w in _piv_emb_32), _piv_emb_32
        _piv_emb_43 = _eval_pivots(
            {"stage": "4-3", "level": 8, "gold": 30, "hp": 80, "active_traits": {"Encore": 1}},
            _emb_comp, store,
        )
        assert any("Sau 4-2" in w and "bỏ pin" in w for w in _piv_emb_43), _piv_emb_43
        # Healthy early board -> zero pivot warnings.
        assert _eval_pivots({"stage": "2-5", "level": 5, "gold": 30, "hp": 90, "active_traits": {"Encore": 1}}, _fast8, store) == []
        print("[179/206] Hard-evidence pivot warnings (4-1+ trait, HP<=30 Fast8/9, 3-2 soft note / 4-3+ Emblem pivot) OK")

        # 180 (wiring-check + UI gate): detect_augment_ui + detect_shop_or_augment_ui + v1.5 main.py CLI wiring.
        from tft_vn_coach.watcher import (
            detect_augment_ui as _detect_aug_ui,
            detect_shop_or_augment_ui as _detect_any_ui,
        )
        _aug_im = Image.new("RGB", (1920, 1080), (18, 24, 30))
        _dr180 = _ImageDraw173(_aug_im)
        for _ax in (420, 850, 1280):
            _dr180.rectangle([_ax, 535, _ax + 120, 552], fill=(235, 235, 235))
        assert _detect_aug_ui(_aug_im) is True and _detect_any_ui(_aug_im) is True
        assert _detect_aug_ui(Image.new("RGB", (1920, 1080), (120, 120, 120))) is False
        _src_main180 = inspect.getsource(main.main)
        _src_sess180 = inspect.getsource(main.V15LiveSession)
        assert "--no-auto" in _src_main180 and "SettleWindowWatcher" in _src_sess180 and "CompPinManager" in _src_sess180
        print("[180/206] detect_augment_ui + detect_shop_or_augment_ui + v1.5 main.py wiring OK")

        # 181: Wave 1.1 — shared OCR lock prevents concurrent OCR across watcher + F9,
        # and F9 syncs watcher hash/ts so immediate watcher poll on same frame does not re-trigger.
        _active_ocr = [0]
        _max_concurrent = [0]
        _ocr_calls = [0]
        _cnt_lock = threading.Lock()
        _frame181 = _pattern_frame(77)

        class _SlowFakeReader:
            regions = dict(DEFAULT_REGIONS_1920x1080)

            def capture_and_read(self, frame=None):
                with _cnt_lock:
                    _active_ocr[0] += 1
                    _ocr_calls[0] += 1
                    if _active_ocr[0] > _max_concurrent[0]:
                        _max_concurrent[0] = _active_ocr[0]
                time.sleep(0.06)
                with _cnt_lock:
                    _active_ocr[0] -= 1
                return HudSnapshot(stage="3-2", level=6, gold=40, hp=75, shop=[])

        _clk181 = [100.0]
        _sess181 = main.V15LiveSession(
            reader=_SlowFakeReader(),  # type: ignore[arg-type]
            coach=HybridTFTCoach(store, server_url="http://127.0.0.1:9"),
            store=store,
        )
        _w181 = _sess181.attach_watcher(
            provider=lambda: _frame181,
            foreground_provider=lambda: True,
            shop_gate=None,
            cooldown_s=0.50,
            clock=lambda: _clk181[0],
        )
        # Prime watcher to settle on next tick, then race watcher.step() against F9 on_refresh().
        assert _w181.step() == "settling"
        _clk181[0] = 100.25
        _t_a = threading.Thread(target=_w181.step)
        _t_b = threading.Thread(target=_sess181.on_refresh)
        _t_a.start()
        _t_b.start()
        _t_a.join(timeout=5.0)
        _t_b.join(timeout=5.0)
        assert _max_concurrent[0] == 1, f"concurrent OCR detected: {_max_concurrent[0]}"
        # After F9 completes, polling watcher on the exact same frame must NOT re-trigger!
        _before181 = _ocr_calls[0]
        _clk181[0] = 101.50  # even well past 0.5s cooldown
        _st_after_f9 = _w181.step()
        assert _st_after_f9 == "settled_unchanged" and _ocr_calls[0] == _before181, (_st_after_f9, _ocr_calls[0], _before181)
        print("[181/206] Wave 1.1 shared OCR lock (max_concurrent=1) + F9 watcher sync OK")

        # 182: Wave 1.2 — zero OpenProcess in runtime code + GetClassNameW recognition
        # + cross-OS ntpath.basename on Windows backslash paths.
        from tft_vn_coach.capture import is_tft_game_window as _is_tft182
        assert _is_tft182("TFT  ", class_name="UnrealWindow") is True
        assert _is_tft182("", class_name="RiotWindowClass") is True
        assert _is_tft182("Teamfight Tactics - Chrome", class_name="Chrome_WidgetWin_1") is False
        assert _is_tft182("", exe_path=r"C:\Riot Games\TFT\TFTClient-Win64-Shipping.exe") is True
        assert _is_tft182("", exe_path="/mnt/c/Riot Games/TFT/TFTClient-Win64-Shipping.exe") is True
        _runtime_py = [Path(ROOT) / "main.py", Path(ROOT) / "setup_llm.py"] + sorted(
            (Path(ROOT) / "tft_vn_coach").glob("*.py")
        )
        for _rp in _runtime_py:
            _rt_src = _rp.read_text(encoding="utf-8")
            assert "OpenProcess" not in _rt_src, f"OpenProcess found in {_rp.name}"
        print("[182/206] Wave 1.2 zero OpenProcess + GetClassNameW + cross-OS basename OK")

        # 183: Wave 1.3 — combat VFX in augment band ignored outside 2-1/3-2/4-2 (0 triggers),
        # active on 3-2 (triggers after settle), and small-ROI poll avoids full-frame grabs until settled.
        _base183 = _pattern_frame(90)
        def _with_aug_noise(seed_v: int) -> Image.Image:
            im = _base183.copy()
            dr = _ImageDraw173(im)
            for k in range(5):
                x0 = 400 + ((seed_v * 73 + k * 199) % 950)
                dr.rectangle([x0, 530, x0 + 90, 562], fill=(240, 240, 240))
            return im

        _full_grabs183 = [0]
        _roi_grabs183 = [0]
        _cur_im183 = [_with_aug_noise(1)]
        _trigs183 = [0]
        _clk183 = [10.0]

        def _full_prov183():
            _full_grabs183[0] += 1
            return _cur_im183[0]

        def _roi_prov183(box):
            _roi_grabs183[0] += 1
            return _cur_im183[0].crop(box)

        _w183 = _SettleWatcher(
            frame_provider=_full_prov183,
            on_settled_frame=lambda f, force: _trigs183.__setitem__(0, _trigs183[0] + 1),
            foreground_provider=lambda: True,
            poll_interval_s=0.20,
            cooldown_s=0.50,
            clock=lambda: _clk183[0],
            roi_grabber=_roi_prov183,
        )
        # Outside augment stage ("3-3"): prime baseline once, then flash combat VFX in y=528..564.
        _w183.set_stage_context("3-3", augment_done=False)
        assert _w183.step() == "settling" and _full_grabs183[0] == 0 and _roi_grabs183[0] == 2
        _clk183[0] = 10.20
        assert _w183.step() == "triggered" and _full_grabs183[0] == 1 and _trigs183[0] == 1
        # Now change ONLY the middle combat / augment band across 4 ticks -> ZERO triggers & ZERO full grabs!
        for _step_i, _sv in enumerate((2, 3, 4, 4), 1):
            _cur_im183[0] = _with_aug_noise(_sv)
            _clk183[0] = 11.0 + _step_i * 0.20
            _st_c = _w183.step()
            assert _st_c == "settled_unchanged", (_step_i, _st_c)
        assert _trigs183[0] == 1 and _full_grabs183[0] == 1, (_trigs183[0], _full_grabs183[0])

        # Same augment band change on stage "3-2" (augment not picked yet) -> MUST detect & trigger after settle!
        _w183.set_stage_context("3-2", augment_done=False)
        _cur_im183[0] = _with_aug_noise(7)
        _clk183[0] = 13.00
        assert _w183.step() == "animating"
        _clk183[0] = 13.20
        assert _w183.step() == "triggered" and _trigs183[0] == 2 and _full_grabs183[0] == 2
        print("[183/206] Wave 1.3 augment-band combat gate + small ROI 200ms poll OK")

        # 184: Wave 1.4 — sanity before state (HP 350 sanitized -> no panic/pivot),
        # gold_known=False never says "bắt ô", THUỘC BÀI unaffordable + missing trait shows BOTH notes.
        _snap184_hp = HudSnapshot(stage="4-2", level=7, gold=10, hp=350, shop=[])
        _adv184_hp = main.advice_for_snapshot_v15(
            HybridTFTCoach(store, server_url="http://127.0.0.1:9"),
            _snap184_hp, comp=_fast8, pinned=True,
        )
        assert _snap184_hp.hp is None, _snap184_hp.hp
        assert _adv184_hp["low_hp"] is False and "MÁU THẤP" not in _adv184_hp["lines"][0], _adv184_hp["lines"][0]
        assert _eval_pivots({"stage": "4-2", "level": 7, "gold": 10, "hp": 350}, _fast8, store) == []
        # gold unknown -> Line 1 must show (? vàng) and NEVER affirmatively say "bắt ô"
        _snap184_nogold = HudSnapshot(
            stage="3-2", level=6, gold=None, hp=70,
            shop=[{"name": _core169, "cost": _core_cost, "slot": 0}],
        )
        _adv184_ng = main.advice_for_snapshot_v15(
            HybridTFTCoach(store, server_url="http://127.0.0.1:9"),
            _snap184_nogold, comp=_comp169, pinned=True,
        )
        assert "(? vàng)" in _adv184_ng["lines"][0] and "bắt ô" not in _adv184_ng["lines"][0], _adv184_ng["lines"][0]
        assert _adv184_ng["shop_tags"][0]["tag"] == "LÕI" and _adv184_ng["shop_tags"][0]["affordable"] is False
        # THUỘC BÀI unit that is BOTH unaffordable AND adds an unactivated comp trait -> BOTH notes shown.
        from tft_vn_coach.coach import _v15_comp_core_set as _core_set184
        _core_s184 = _core_set184(_comp169, store)
        _supp184 = next(
            (u for u in _comp169.units_en
             if u not in _core_s184
             and store.unit_en_to_cost.get(u, 0) >= 2
             and store.unit_en_to_traits.get(u)),
            None,
        )
        assert _supp184 is not None
        _tags184 = _eval_tags(
            {
                "stage": "3-3", "gold": 0, "hp": 80, "active_traits": {},
                "shop": [{"name": _supp184, "cost": store.unit_en_to_cost[_supp184], "slot": 0}],
            },
            _comp169, store, gold_known=True,
        )
        assert _tags184[0]["tag"] == "THUỘC BÀI" and "+" in _tags184[0]["note"] and "thiếu" in _tags184[0]["note"], _tags184[0]
        print("[184/206] Wave 1.4 sanity-before-state (HP 1-100), gold unknown, THUỘC BÀI dual note OK")

        # 185: Wave 2.1 — Two-tier augment screen (NO blind first-slot pick).
        # Tier 1: verified match on core-trait Crown/Circlet/Emblem OR top_augments_api -> ★ Hợp bài ONLY on matched slot.
        # Tier 2: no verified match (including generic Cursed Crown / Heart of Steel) -> pick=None, Line 2 has NO ★ Hợp bài,
        #         shows all 3 names + real rarity + "(chưa có dữ liệu tier S/A/B/C)" + "Bấm F8 hỏi LLM chọn lõi".
        _pk_crown = store.api_to_augment.get("DA_19_PentakillCrown")
        _cursed_crown = store.api_to_augment.get("DA_CursedCrown")
        _generic_augs = [
            a for a in store.api_to_augment.values()
            if a.get("apiName") not in ("DA_19_PentakillCrown", "DA_CursedCrown")
            and not any(a.get("name_en", "").lower().endswith(s) for s in (" crown", " circlet", " crest", " emblem", " heart", " soul"))
        ][:3]
        assert _pk_crown is not None and _cursed_crown is not None and len(_generic_augs) == 3
        _pk_comp185 = MetaComp(
            "999185", "Pentakill Test", ["Karthus", "Mordekaiser", "Viego"], 4.2, 1000,
            core_traits=["Pentakill", "Executioner"],
        )
        # Tier 1 (Emblem/Crown matching core trait Pentakill on slot 2):
        _adv185_t1 = main.advice_for_snapshot_v15(
            HybridTFTCoach(store, server_url="http://127.0.0.1:9"),
            HudSnapshot(stage="4-2", level=None, gold=None, hp=None,
                        augments=[_generic_augs[0], _pk_crown, _cursed_crown]),
            comp=_pk_comp185, pinned=True,
        )
        assert _adv185_t1["augment_tier"] == 1 and _adv185_t1["pick"] == 2, _adv185_t1
        assert list(_adv185_t1["augment_matches"].keys()) == [2], _adv185_t1["augment_matches"]
        _txt185_t1 = _fmt_v15(_adv185_t1)
        _lines185_t1 = _txt185_t1.splitlines()
        assert len(_lines185_t1) == 4, _txt185_t1
        assert "★ Hợp bài" in _lines185_t1[1] and _lines185_t1[1].count("★ Hợp bài") == 1, _lines185_t1[1]
        assert "[2]" in _lines185_t1[1] and "Vương Miện Pentakill ★ Hợp bài" in _lines185_t1[1], _lines185_t1[1]
        # Tier 2 (no match & no augments_tiers cache — Cursed Crown must NOT false-match Pentakill comp!):
        _saved_g185 = dict(store.augment_tiers_global)
        _saved_c185 = dict(store.comp_augment_tiers)
        _saved_rt185 = {k: v.get("tier") for k, v in store.api_to_augment.items() if "tier" in v}
        store.augment_tiers_global = {}
        store.comp_augment_tiers = {}
        for _rec185 in store.api_to_augment.values():
            _rec185.pop("tier", None)
        try:
            _adv185_t2 = main.advice_for_snapshot_v15(
                HybridTFTCoach(store, server_url="http://127.0.0.1:9"),
                HudSnapshot(stage="3-2", level=None, gold=None, hp=None,
                            augments=[_generic_augs[0], _cursed_crown, _generic_augs[1]]),
                comp=_pk_comp185, pinned=True,
            )
            assert _adv185_t2["augment_tier"] == 2 and _adv185_t2["pick"] is None and _adv185_t2["augment_matches"] == {}, _adv185_t2
            _txt185_t2 = _fmt_v15(_adv185_t2)
            _lines185_t2 = _txt185_t2.splitlines()
            assert len(_lines185_t2) == 4, _txt185_t2
            assert "★ Hợp bài" not in _txt185_t2 and "← chọn" not in _txt185_t2 and "Gợi ý chọn" not in _txt185_t2, _txt185_t2
            assert _lines185_t2[1].startswith("LÕI: [1]") and "[2]" in _lines185_t2[1] and "[3]" in _lines185_t2[1], _lines185_t2[1]
            assert "(chưa có dữ liệu tier S/A/B/C)" in _txt185_t2 and "Bấm F8 hỏi LLM chọn lõi" in _txt185_t2, _txt185_t2
        finally:
            store.augment_tiers_global = _saved_g185
            store.comp_augment_tiers = _saved_c185
            for _k185, _tv185 in _saved_rt185.items():
                store.api_to_augment[_k185]["tier"] = _tv185
        print("[185/206] Wave 2.1 two-tier augment display (Tier 1 ★ Hợp bài / Tier 2 no blind pick) OK")

        # 186: Wave 2.3 — running `tests/test_all.py --offline` without `data/cache/` prints
        # a clear Vietnamese guidance message and exits cleanly (code 1, NO traceback).
        with tempfile.TemporaryDirectory() as _empty_cache186:
            _env186 = dict(os.environ)
            _env186["TFT_COACH_OFFLINE_CACHE_DIR"] = _empty_cache186
            _env186["PYTHONIOENCODING"] = "utf-8"
            _proc186 = subprocess.run(
                [sys.executable, os.path.abspath(__file__), "--offline"],
                cwd=ROOT,
                env=_env186,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            _combined186 = (_proc186.stdout or "") + "\n" + (_proc186.stderr or "")
            assert _proc186.returncode == 1, (_proc186.returncode, _combined186)
            assert "Thiếu data/cache" in _combined186 and "python main.py --sync" in _combined186, _combined186
            assert "Traceback" not in _combined186, _combined186
        print("[186/206] Wave 2.3 clean offline missing-cache exit (no traceback) OK")

        # 187: Wave 2.4 — Emblem soft note at 3-2 does NOT render "CẢNH BÁO PIVOT:" on Line 3,
        # while 4-3+ escalates to "CẢNH BÁO PIVOT:", and threshold uses exact MetaTFT comp_trait_counts
        # (no arbitrary max(3, ...) floor — e.g. comp with trait count 2 passes when observed == 2).
        _c187_emb = next((c for c in store.comps if c.required_emblems and "Swiftstriker Emblem" in c.required_emblems), _emb_comp)
        _tc187 = store.comp_trait_counts(_c187_emb)
        _emb187 = _c187_emb.required_emblems[0]
        _tr187 = store.resolve_trait_name(_emb187.replace("Emblem", "").strip(), cutoff=0.70)
        assert _tr187 is not None
        _need187 = _tc187.get(_tr187, 0)
        # Observed == comp_trait_counts (e.g. 2/2 for Juggernaut Zac Swiftstriker) -> NO Emblem warning at 4-3!
        _piv_met187 = _eval_pivots(
            {"stage": "4-3", "level": 8, "gold": 40, "hp": 80, "active_traits": {_tr187: _need187}},
            _c187_emb, store,
        )
        assert not any("Sau 4-2" in w for w in _piv_met187), (_tr187, _need187, _piv_met187)
        # Line 3 at 3-2 shows soft note (NO "CẢNH BÁO PIVOT:"), while 4-3 (with core traits
        # mostly hit, only 1 short for Emblem) shows "CẢNH BÁO PIVOT: Sau 4-2...".
        _tc187_main = store.comp_trait_counts(_emb_comp)
        _emb187_main = _emb_comp.required_emblems[0]
        _tr187_main = store.resolve_trait_name(_emb187_main.replace("Emblem", "").strip(), cutoff=0.70)
        assert _tr187_main is not None
        _near_traits187 = {tr: cnt for tr, cnt in _tc187_main.items()}
        _near_traits187[_tr187_main] = max(1, _tc187_main.get(_tr187_main, 2) - 1)
        _adv187_32 = main.advice_for_snapshot_v15(
            HybridTFTCoach(store, server_url="http://127.0.0.1:9"),
            HudSnapshot(stage="3-2", level=6, gold=30, hp=80, shop=[], traits=_near_traits187),
            comp=_emb_comp, pinned=True,
            pivot_warnings=_eval_pivots({"stage": "3-2", "level": 6, "gold": 30, "hp": 80, "active_traits": _near_traits187}, _emb_comp, store),
        )
        assert "Ghi chú:" in _adv187_32["lines"][2] and "CẢNH BÁO PIVOT" not in _adv187_32["lines"][2], _adv187_32["lines"][2]
        _adv187_43 = main.advice_for_snapshot_v15(
            HybridTFTCoach(store, server_url="http://127.0.0.1:9"),
            HudSnapshot(stage="4-3", level=8, gold=30, hp=80, shop=[], traits=_near_traits187),
            comp=_emb_comp, pinned=True,
            pivot_warnings=_eval_pivots({"stage": "4-3", "level": 8, "gold": 30, "hp": 80, "active_traits": _near_traits187}, _emb_comp, store),
        )
        assert "CẢNH BÁO PIVOT:" in _adv187_43["lines"][2] and "Sau 4-2" in _adv187_43["lines"][2], _adv187_43["lines"][2]
        print("[187/206] Wave 2.4 Emblem 3-2 soft note vs 4-3+ pivot & exact MetaTFT trait threshold OK")

        # 188: Live-match realtime fixes — (a) augment reroll/repeat on 2-1 with shop=[]
        # keeps augment_pick screen instead of wiping to "chưa thấy shop (0/5)",
        # (b) detect_player_hp_rect rejects bright sand arena floor around opponent #1,
        # (c) Stage 1-3 softens outside units to GIỮ MÁU? instead of BỎ.
        _coach188 = HybridTFTCoach(store, server_url="http://127.0.0.1:9")
        _snap188_a1 = HudSnapshot(stage="2-1", level=None, gold=None, hp=None, shop=[], augments=_generic_augs)
        _snap188_a2 = HudSnapshot(stage="2-1", level=None, gold=None, hp=None, shop=[], augments=[_generic_augs[1], _generic_augs[2], _generic_augs[0]])
        _adv188_1 = main.advice_for_snapshot_v15(_coach188, _snap188_a1, comp=_comp169)
        _adv188_2 = main.advice_for_snapshot_v15(_coach188, _snap188_a2, comp=_comp169)
        assert _adv188_1["mode"] == "augment_pick" and _adv188_2["mode"] == "augment_pick", (_adv188_1["mode"], _adv188_2["mode"])
        assert "LÕI:" in _fmt_v15(_adv188_2) and "chưa thấy shop" not in _fmt_v15(_adv188_2)
        # Bright sand arena background (RGB 170,121,78) around dark opponent #1 (y=182..214) must NOT beat player's metallic-gold pill at y=586..621.
        _sand_im188 = Image.new("RGB", (1920, 1080), (170, 121, 78))
        _dr188 = _ImageDraw173(_sand_im188)
        _dr188.rectangle([1780, 182, 1834, 214], fill=(45, 40, 35))  # dark opponent #1 on sand floor
        _dr188.rectangle([1780, 586, 1834, 587], fill=(147, 114, 46))  # player top metallic gold border
        _dr188.rectangle([1780, 588, 1834, 619], fill=(35, 34, 34))    # player dark pill interior
        _dr188.rectangle([1780, 620, 1834, 621], fill=(147, 114, 46))  # player bottom metallic gold border
        _hp_sand188 = detect_player_hp_rect(_sand_im188)
        assert _hp_sand188 is not None and 584 <= _hp_sand188[1] <= 590, _hp_sand188
        # Stage 1-3 outside pair -> GIỮ MÁU? ★CẶP (not BỎ).
        _tags188_s1 = _eval_tags(
            {"stage": "1-3", "gold": 5, "hp": 100, "active_traits": {},
             "shop": [{"name": _outside169, "cost": 1, "slot": 0}, {"name": _outside169, "cost": 1, "slot": 2}]},
            _comp169, store, gold_known=True,
        )
        assert _tags188_s1[0]["tag"] == "GIỮ MÁU?" and _tags188_s1[0]["pair"] is True, _tags188_s1[0]
        print("[188/206] Live-match fixes (2-1 augment reroll, sand-arena HP, Stage 1 GIỮ MÁU?) OK")

        # 189: Section 7.1 — Real MetaTFT `augments_tiers` + `comp_augment_tiers` joined onto
        # Vietnamese names + upgraded Vietnamese augment matcher (hungp1601_TFT-Companion + noahacgn_hexlens).
        _s189 = MetaTFTStore(cache_dir=tmpdir, set_num=19)
        _s189.sync(force_refresh=False)
        _a189_1, _a189_2, _a189_3 = _generic_augs[0], _generic_augs[1], _generic_augs[2]
        _g_pay189 = {
            "content": {
                "author": {"gameName": "META Spencer"},
                "updated_at": "2026-12-09T22:26:37Z",
                "content": {
                    "tierList": [
                        {"label": "S", "content": [{"id": _a189_1["apiName"]}]},
                        {"label": "B", "content": [{"id": _a189_2["apiName"]}]},
                        {"label": "C", "content": [{"id": _a189_3["apiName"]}]},
                    ]
                },
            }
        }
        _c_pay189 = {
            "results": {
                _comp169.cluster_id: {
                    "augments": [{"id": _a189_2["apiName"], "tier": "S"}]
                }
            }
        }
        _cnt189 = _s189.index_augment_tiers_payload(global_payload=_g_pay189, comp_payload=_c_pay189)
        assert _cnt189["global_augments"] == 3 and _cnt189["comp_augments"] == 1, _cnt189
        assert _s189.api_to_augment[_a189_1["apiName"]]["tier"] == "S"
        # Global curated tier display (comp without per-comp augment tier):
        _other_comp189 = MetaComp("999189", "Other Comp", ["Jhin"], 4.5, 100)
        _adv189_g = main.advice_for_snapshot_v15(
            HybridTFTCoach(_s189, server_url="http://127.0.0.1:9"),
            HudSnapshot(stage="2-1", level=None, gold=None, hp=None,
                        augments=[_a189_1, _a189_2, _a189_3]),
            comp=_other_comp189, pinned=True,
        )
        _txt189_g = _fmt_v15(_adv189_g)
        assert "[S]" in _txt189_g and "[B]" in _txt189_g and "[C]" in _txt189_g, _txt189_g
        assert "META Spencer" in _txt189_g and "ô 1 [S]" in _txt189_g, _txt189_g
        # Per-comp S tier triggers Tier-1 ★ Hợp bài on slot 2:
        _comp189_pin = next(c for c in _s189.comps if c.cluster_id == _comp169.cluster_id)
        _adv189_c = main.advice_for_snapshot_v15(
            HybridTFTCoach(_s189, server_url="http://127.0.0.1:9"),
            HudSnapshot(stage="3-2", level=None, gold=None, hp=None,
                        augments=[_a189_1, _a189_2, _a189_3]),
            comp=_comp189_pin, pinned=True,
        )
        assert _adv189_c["augment_tier"] == 1 and _adv189_c["pick"] == 2, _adv189_c
        assert "★ Hợp bài" in _fmt_v15(_adv189_c).splitlines()[1], _fmt_v15(_adv189_c)
        # Upgraded Vietnamese augment matcher: Roman numeral OCR typos (`11`->`II`, `111`->`III`) + missing diacritics.
        _m189_ii = fuzzy_match_augment("Ma Gian Lan 11", store)
        _m189_iii = fuzzy_match_augment("Ma Gian Lan 111", store)
        assert _m189_ii is not None and _m189_ii["apiName"] == "DA_CheatCodeGold", _m189_ii
        assert _m189_iii is not None and _m189_iii["apiName"] == "DA_CheatCodePrismatic", _m189_iii
        _m189_vi = fuzzy_match_augment("Vang Khu Giao Dich", store)
        assert _m189_vi is not None and "Trade" in _m189_vi["name_en"] or "Giao" in (_m189_vi or {}).get("name_vi", ""), _m189_vi
        print("[189/206] Section 7.1 MetaTFT augments_tiers + comp_augment_tiers + VI/Roman augment matcher OK")

        # 190: Section 7.2 — Per-slot shop aHash (ported from iWorkers_TFT_auto_pick):
        # changing ONLY 1 single shop card (4/5 slots unchanged) triggers via max-per-slot
        # Hamming distance >= 6, while static shop = 0 triggers, using only 2 ROI grabs/tick.
        from tft_vn_coach.watcher import (
            ahash_64 as _ahash190,
            compute_watch_signature as _wsig190,
            watch_signature_distance as _wdist190,
        )
        _f190_a = Image.new("RGB", (1920, 1080), (15, 20, 28))
        _dr190_a = _ImageDraw173(_f190_a)
        # Draw 5 distinct patterned shop cards inside shop_1..shop_5 card rects.
        for _si, _sx in enumerate((550, 751, 953, 1155, 1357)):
            _dr190_a.rectangle([_sx + 10, 935, _sx + 95, 1015], fill=(220, 210, 190))
            _dr190_a.rectangle([_sx + 15, 1046, _sx + 120, 1068], fill=(240, 240, 240))
        _f190_b = _f190_a.copy()
        _dr190_b = _ImageDraw173(_f190_b)
        # Buy ONLY slot 3 (index 2, x=953): wipe card 3 to dark empty slot + opposite pattern;
        # slots 1, 2, 4, 5 stay 100% pixel-identical!
        _dr190_b.rectangle([953, 928, 1143, 1072], fill=(12, 16, 22))
        _dr190_b.rectangle([1045, 1005, 1135, 1068], fill=(230, 230, 230))
        _sig190_a = _wsig190(_f190_a)
        _sig190_b = _wsig190(_f190_b)
        assert len(_sig190_a.shop_slots) == 5
        # Only slot 3 changed: slots 0,1,3,4 have distance 0 while slot 2 has large distance >= 6!
        assert _sig190_a.shop_slots[0] == _sig190_b.shop_slots[0]
        assert _sig190_a.shop_slots[1] == _sig190_b.shop_slots[1]
        assert _sig190_a.shop_slots[3] == _sig190_b.shop_slots[3]
        assert _sig190_a.shop_slots[4] == _sig190_b.shop_slots[4]
        assert _wdist190(_sig190_a, _sig190_b) >= 6, _wdist190(_sig190_a, _sig190_b)
        _cur190 = [_f190_a]
        _roi190_cnt = [0]
        _trig190 = [0]
        _clk190 = [50.0]
        def _roi190(box):
            _roi190_cnt[0] += 1
            return _cur190[0].crop(box)
        _w190 = _SettleWatcher(
            frame_provider=lambda: _cur190[0],
            on_settled_frame=lambda f, force: _trig190.__setitem__(0, _trig190[0] + 1),
            foreground_provider=lambda: True,
            poll_interval_s=0.20,
            cooldown_s=0.50,
            clock=lambda: _clk190[0],
            roi_grabber=_roi190,
        )
        assert _w190.step() == "settling" and _roi190_cnt[0] == 2
        _clk190[0] = 50.20
        assert _w190.step() == "triggered" and _trig190[0] == 1
        # Unchanged shop -> 0 triggers:
        _clk190[0] = 51.00
        assert _w190.step() == "settled_unchanged" and _trig190[0] == 1
        # Single slot bought -> animating -> settled -> triggered!
        _cur190[0] = _f190_b
        _clk190[0] = 51.20
        assert _w190.step() == "animating"
        _clk190[0] = 51.40
        assert _w190.step() == "triggered" and _trig190[0] == 2
        assert _ahash190(Image.new("RGB", (10, 10), (0, 0, 0))) == 0
        print("[190/206] Section 7.2 per-slot shop aHash (max-slot distance detects 1-card buy, 2 ROI grabs/tick) OK")

        # 191: App quit controls (Shift+F5 / Tray / Quit button) + GameExitMonitor
        # (zero OpenProcess via EnumWindows, never exits before game seen, 3-miss grace period).
        from tft_vn_coach.capture import has_tft_game_window as _has_tft191
        from tft_vn_coach.watcher import GameExitMonitor as _ExitMon191
        _seq191 = iter([False, False, False, True, True, False, False, True, False, False, False, False])
        _closed191 = [0]
        _em191 = _ExitMon191(
            on_game_closed=lambda: _closed191.__setitem__(0, _closed191[0] + 1),
            game_running_provider=lambda: next(_seq191, False),
            miss_threshold=3,
        )
        # Before TFT opens: never exits even after 3 consecutive False polls!
        assert _em191.step() == "waiting_for_game"
        assert _em191.step() == "waiting_for_game"
        assert _em191.step() == "waiting_for_game"
        assert _closed191[0] == 0
        # TFT opens -> seen -> running:
        assert _em191.step() == "game_seen"
        assert _em191.step() == "game_running"
        # Brief 2-poll disappearance (loading transition) then returns -> reset grace counter!
        assert _em191.step() == "missing_grace"
        assert _em191.step() == "missing_grace"
        assert _em191.step() == "game_running" and _closed191[0] == 0
        # Now TFT closes permanently -> 3 consecutive misses -> fires on_game_closed ONCE!
        assert _em191.step() == "missing_grace"
        assert _em191.step() == "missing_grace"
        assert _em191.step() == "game_closed" and _closed191[0] == 1
        assert _em191.step() == "already_closed" and _closed191[0] == 1
        # Off-Windows / None provider never crashes or exits:
        _em191_none = _ExitMon191(on_game_closed=lambda: _closed191.__setitem__(0, 99), game_running_provider=lambda: None)
        assert _em191_none.step() == "unavailable" and _closed191[0] == 1
        # Live call to has_tft_game_window() must return bool or None without raising (0 OpenProcess):
        assert _has_tft191() in (True, False, None)
        # Overlay quit controls & auto-exit wiring signatures:
        import inspect as _insp191
        from tft_vn_coach.overlay import (
            QUIT_HOTKEY as _qhk191,
            _MOD_SHIFT as _msh191,
            _WIN32_QUIT_HOTKEY_ID as _qid191,
            install_tk_win32_hotkey as _itk191,
            install_win32_hotkey as _iwin191,
            run_overlay as _ro191,
        )
        assert _qhk191 == "f5" and _msh191 == 0x0004 and _qid191 == 5
        assert "modifiers" in _insp191.signature(_iwin191).parameters
        assert "modifiers" in _insp191.signature(_itk191).parameters
        assert "start_exit_monitor" in _insp191.signature(_ro191).parameters
        print("[191/206] App quit (Shift+F5/Tray/button) + GameExitMonitor (0 OpenProcess, grace period) OK")

        # 192: Live-match pass-2 fixes (13/12/2026):
        # (a) Vietnamese trait OCR digit-to-vowel repair ('D6Te' -> Slayer, 'C6 Die' -> Classical, '8-Bit' intact)
        # (b) match_top_comps meta+synergy balance (1-unit Stage-1 splash must not put Avg 5.28 above Avg 4.22)
        # (c) capture_and_read(skip_augments=True) skips augment OCR when shop bar is visibly open on 2-1/3-2/4-2.
        assert store.resolve_trait_name("D6Te") == "Slayer", store.resolve_trait_name("D6Te")
        assert store.resolve_trait_name("C6 Die") == "Classical", store.resolve_trait_name("C6 Die")
        assert store.resolve_trait_name("8-Bit") == "8-Bit", store.resolve_trait_name("8-Bit")
        _top192 = store.match_top_comps(
            [],
            active_traits={"Heartsteel": 1, "K/DA": 2, "Encore": 1, "Bodyguard": 1},
            limit=3,
        )
        assert _top192 and _top192[0].avg_place <= 4.50, [(c.name, c.avg_place) for c in _top192]
        _ocr192_calls = [0]
        _r192 = ScreenVisionReader(store, preprocess=False)
        def _fake_ocr192(img):
            _ocr192_calls[0] += 1
            return ("2-1", [{"text": "2-1", "conf": 0.99}], 1.0)
        _r192._run_ocr_detailed = _fake_ocr192  # type: ignore[method-assign]
        _im192 = Image.new("RGB", (1920, 1080), (20, 20, 20))
        _s192_skip = _r192.capture_and_read(frame=_im192, skip_augments=True)
        assert _s192_skip.augments == [], _s192_skip.augments
        _s192_full = _r192.capture_and_read(frame=_im192, skip_augments=False)
        assert len(_s192_full.augments) == 3, _s192_full.augments
        # (d) Trait Panel bright-text-mask per-row cache: ignores dark translucent
        # background shifts (30 -> 65), immediately invalidates when white text changes.
        _tr192_calls = [0]
        _r192_t = ScreenVisionReader(store, preprocess=False)
        def _fake_tr_ocr192(img):
            _tr192_calls[0] += 1
            return ("2 Dung Si", [{"text": "2 Dung Si", "conf": 0.99}], 1.0)
        _r192_t._run_ocr_detailed = _fake_tr_ocr192  # type: ignore[method-assign]
        _tr_im_a = Image.new("RGB", (1920, 1080), (30, 35, 45))
        _tr_dr_a = _ImageDraw173(_tr_im_a)
        _tr_dr_a.rectangle([120, 270, 215, 282], fill=(235, 235, 235))
        _tr_im_b = Image.new("RGB", (1920, 1080), (55, 65, 80))  # translucent water shifted!
        _tr_dr_b = _ImageDraw173(_tr_im_b)
        _tr_dr_b.rectangle([120, 270, 215, 282], fill=(235, 235, 235))
        _tr_im_c = _tr_im_b.copy()
        _tr_dr_c = _ImageDraw173(_tr_im_c)
        _tr_dr_c.rectangle([120, 323, 215, 336], fill=(235, 235, 235))  # row 2 text appeared!
        _r192_t._read_traits(None, frame=_tr_im_a)
        _c_after_a = _tr192_calls[0]
        assert _c_after_a >= 1
        _r192_t._read_traits(None, frame=_tr_im_b)
        assert _tr192_calls[0] == _c_after_a, "Translucent background shift must hit Trait Panel cache"
        _r192_t._read_traits(None, frame=_tr_im_c)
        assert _tr192_calls[0] > _c_after_a, "New trait row must invalidate Trait Panel cache"
        print("[192/206] Live-match fixes (D6Te->Slayer, meta-balanced comp rank, skip_augments, Trait Panel text-mask cache) OK")

        # 193: v1.6 Layer 1 anchored shop & augment badges, glowing target borders, pool/contested, stale dashed tags.
        from tft_vn_coach.overlay_state import (
            BAG_SIZES as _BAG193,
            SHOP_ODDS_BY_LEVEL as _ODDS193,
            OverlayLayoutConfig as _LayoutCfg,
            build_hex_board_cells as _build_hex,
            build_layer1_model as _build_l1,
            build_layer2_model as _build_l2,
            compute_item_queue as _item_queue,
            compute_pool_info as _pool_info,
            load_layout_config as _load_layout,
            save_layout_config as _save_layout,
        )
        _adv193_shop = {
            "mode": "v15_fast",
            "stage": "3-2",
            "level": 6,
            "gold": 40,
            "gold_known": True,
            "hp": 85,
            "econ_call": "LÊN CẤP",
            "econ_reason": "3-2 mốc chuẩn lên cấp 6",
            "shop_tags": [
                {"slot": 1, "name": "Ahri", "cost": 3, "tag": "LÕI", "affordable": True, "in_shop_pair": True, "note": ""},
                {"slot": 2, "name": "Garen", "cost": 2, "tag": "THUỘC BÀI", "affordable": True, "in_shop_pair": False, "note": "+Vệ Sĩ"},
                {"slot": 5, "name": "Kayn", "cost": 1, "tag": "BỎ", "affordable": True, "in_shop_pair": False, "note": ""},
            ],
        }
        _l1_fresh = _build_l1(
            _adv193_shop,
            now_ts=100.0,
            last_update_ts=98.0,
            contested_counts={"Ahri": 4},
        )
        assert _l1_fresh["visible"] is True and _l1_fresh["stale"] is False
        assert len(_l1_fresh["shop_badges"]) == 3
        _b0, _b1, _b2 = _l1_fresh["shop_badges"]
        assert _b0["tag"] == "LÕI" and _b0["slot"] == 0 and _b0["highlight"] is True and "Bể 14 (-4)" in _b0["sub"]
        # Zero-occlusion alignment: badge sits INSIDE top strip of shop card (y >= card_y >= 928, never covers gold/odds bar!)
        assert _b0["badge_rect"][1] >= _b0["card_rect"][1] >= 928, _b0
        assert _b1["tag"] == "THUỘC BÀI" and _b1["slot"] == 1 and _b1["highlight"] is True
        assert _b2["tag"] == "BỎ" and _b2["slot"] == 4 and _b2["highlight"] is False and _b2["compact"] is True
        # Empty / bought shop slot (`tag == '—'`, `name == ''`) must produce ZERO badge:
        _adv193_empty = dict(_adv193_shop, shop_tags=[{"slot": 3, "name": "", "tag": "—"}])
        assert _build_l1(_adv193_empty, now_ts=100.0, last_update_ts=99.0)["shop_badges"] == []
        # Stale data (>18s old) turns into dashed gray stale tag and drops glow highlight!
        _l1_stale = _build_l1(_adv193_shop, now_ts=200.0, last_update_ts=150.0)
        assert _l1_stale["stale"] is True and _l1_stale["shop_badges"][0]["tag"] == "CŨ" and _l1_stale["shop_badges"][0]["highlight"] is False
        # Augment pick Layer 1 anchored banners sit cleanly ABOVE cards (y=218) + highlight LLM pick frame:
        _adv193_aug = {
            "mode": "augment_pick",
            "stage": "2-1",
            "augments": [
                {"apiName": "A1", "name_vi": "Lõi Một", "rarity": "gold"},
                {"apiName": "A2", "name_vi": "Lõi Hai", "rarity": "gold"},
            ],
            "augment_matches": {2: "★ Hợp bài"},
            "augment_slot_tiers": {1: {"tier": "B"}, 2: {"tier": "S"}},
            "llm_pick": 1,
        }
        _l1_aug = _build_l1(_adv193_aug, now_ts=100.0, last_update_ts=99.0)
        assert _l1_aug["visible"] is True and len(_l1_aug["augment_badges"]) == 2
        assert _l1_aug["augment_badges"][0]["is_llm_pick"] is True and _l1_aug["augment_badges"][0]["highlight"] is True
        assert _l1_aug["augment_badges"][0]["badge_rect"][1] == 218 and _l1_aug["augment_badges"][0]["card_rect"][1] == 268
        assert _l1_aug["augment_badges"][1]["tier"] == "S" and _l1_aug["augment_badges"][1]["is_match"] is True
        assert _build_l1(None)["visible"] is False
        print("[193/206] v1.6.1 Layer 1 zero-occlusion shop/augment badges, empty-slot skip, LLM frame & stale OK")

        # 194: v1.6.1 Layer 2 HUD badges ('?' when unread), single Directive (incl. augment LLM & hybrid_llm) & Comp Strip.
        _comp194 = store.comps[0]
        _adv194_unk = {
            "mode": "v15_fast", "stage": "4-1", "level": 7, "gold": None, "gold_known": False,
            "hp": None, "xp": None, "xp_max": None, "econ_call": "GIỮ VÀNG", "econ_reason": "",
            "comp": _comp194.name, "comp_avg": _comp194.avg_place, "comp_pinned": True,
            "shop_tags": [{"slot": 1, "name": _comp194.units_en[0], "cost": 2, "tag": "LÕI", "affordable": True}],
            "active_traits": {}, "evidence": "63 đội hình", "latency": {"total_ms": 310.0},
        }
        _l2_unk = _build_l2(_adv194_unk, store=store, comp=_comp194)
        _hud_map = {h["label"]: h["value"] for h in _l2_unk["hud"]}
        assert _hud_map["Vàng"] == "?" and _hud_map["Máu"] == "?" and _hud_map["XP"] == "?" and _hud_map["Lãi kế"] == "?"
        assert "? vàng" in _l2_unk["directive"]["title"]
        assert _l2_unk["comp_strip"]["pinned"] is True and len(_l2_unk["comp_strip"]["units"]) >= 1
        # HP <= 35 emergency directive takes priority over everything else!
        _adv194_panic = dict(_adv194_unk, hp=28, gold=32, gold_known=True)
        _l2_panic = _build_l2(_adv194_panic, store=store, comp=_comp194)
        assert _l2_panic["directive"]["kind"] == "panic" and "KHẨN CẤP" in _l2_panic["directive"]["title"]
        # Augment LLM directive renders ★ LLM CHỌN Ô + Vietnamese reasoning!
        _l2_aug_llm = _build_l2(dict(_adv193_aug, llm_reason="Hợp bài đang chơi", llm_ms=3900.0), store=store, comp=_comp194)
        assert _l2_aug_llm["directive"]["kind"] == "augment_llm" and "LLM CHỌN Ô 1" in _l2_aug_llm["directive"]["title"]
        print("[194/206] v1.6.1 Layer 2 HUD '?' unknown, single Econ/Augment-LLM Directive & Comp Portrait Strip OK")

        # 195: v1.6.1 Layer 3 layout persistence (clamping, round-trip, legacy auto_dry_run ignored, corrupt JSON).
        with tempfile.TemporaryDirectory() as _td195:
            _lp195 = os.path.join(_td195, "overlay_layout.json")
            _cfg195 = _LayoutCfg(x=9999, y=-50, width=999, opacity=0.10, scale=2.5, collapsed=True, active_tab="board")
            assert _save_layout(_lp195, _cfg195) is True
            _reloaded195 = _load_layout(_lp195)
            assert _reloaded195.y == 0 and _reloaded195.width == 760
            assert _reloaded195.opacity == 0.45 and _reloaded195.scale == 1.60
            assert _reloaded195.collapsed is True and _reloaded195.active_tab == "board"
            # Legacy v1.6.0 config with active_tab="auto" & auto_dry_run migrates cleanly to "compact":
            Path(_lp195).write_text('{"active_tab": "auto", "auto_dry_run": true, "width": 480}', encoding="utf-8")
            _mig195 = _load_layout(_lp195)
            assert _mig195.active_tab == "compact" and _mig195.width == 480
            Path(_lp195).write_text("{corrupt", encoding="utf-8")
            _fallback195 = _load_layout(_lp195)
            assert _fallback195.width == 446 and _fallback195.scale == 1.0
        print("[195/206] v1.6.1 Layer 3 layout persistence (clamp, legacy migration, corrupt JSON fallback) OK")

        # 196: v1.6.1 Expandable Tabs logic (Hex 4x7 + mirror flip, Item Queue BiS + substitutes, Odds=100%, Pool math).
        _hex_norm = _build_hex(_comp194, store, mirror=False)
        _hex_mir = _build_hex(_comp194, store, mirror=True)
        assert len(_hex_norm) >= 3 and len(_hex_norm) == len(_hex_mir)
        for _hn, _hm in zip(_hex_norm, _hex_mir):
            assert _hn["row"] == _hm["row"] and _hm["col"] == 6 - _hn["col"]
        for _lv196, _row196 in _ODDS193.items():
            assert sum(_row196) == 100, (_lv196, _row196)
        _pi196 = _pool_info(4, 8, copies_taken=3)
        assert _pi196["bag_max"] == 10 and _pi196["remaining"] == 7 and _pi196["odds_pct"] == 30
        _iq_comp = next((c for c in store.comps if c.carry_units and c.carry_items.get(c.carry_units[0])), _comp194)
        _first_carry = _iq_comp.carry_units[0]
        _first_bis = (_iq_comp.carry_items.get(_first_carry) or [None])[0]
        _first_rec = list(store.item_en_to_recipe.get(_first_bis, [])) if _first_bis else []
        if len(_first_rec) == 2:
            _iq_res = _item_queue(_first_rec, _iq_comp, store)
            assert any(x["item_en"] == _first_bis for x in _iq_res["craftable"]), _iq_res
        _iq_alt = _item_queue(["B.F. Sword", "B.F. Sword", "Sparring Gloves"], _comp194, store)
        assert isinstance(_iq_alt.get("alternatives"), list) and len(_iq_alt["alternatives"]) >= 1, _iq_alt
        print("[196/206] v1.6.1 Tabs logic (Hex 4x7 + mirror, Item Queue BiS + alts, Odds=100%, Pool math) OK")

        # 197: v1.6.1 LLM augment selection fix — XML tag cleanup, reasoning_content extraction, gold=None hash match!
        from tft_vn_coach.coach import compute_state_hash as _csh197
        from tft_vn_coach.overlay import format_v15_overlay as _fv15_197

        _c197 = HybridTFTCoach(store)
        _augs197 = [
            {"apiName": "DA_Aug1", "name_en": "Beltsmith", "name_vi": "Thợ Rèn Đai", "rarity": "silver",
             "desc": 'Nhận <TFTCurveTable row="ItemQuantity"/> trang bị từ Đai Khổng Lồ.'},
            {"apiName": "DA_Aug2", "name_en": "Portable Forge", "name_vi": "Lò Rèn Thần Thoại", "rarity": "gold",
             "desc": "Chọn 1 trong 4 Tạo Tác."},
            {"apiName": "DA_Aug3", "name_en": "Gain 28 Gold", "name_vi": "Nhận 28 Vàng", "rarity": "gold",
             "desc": 'Nhận <TFTCurveTable row="NumGold"/> vàng.'},
        ]
        _p197 = _c197.render_augment_prompt("4-2", _augs197, _comp194)
        assert "<TFTCurveTable" not in _p197 and "<" not in _p197, _p197
        _c197.is_llm_online = lambda: True  # type: ignore[method-assign]
        _c197.ask_llm_detailed = lambda prompt, **kw: (  # type: ignore[method-assign]
            {"pick": 2}, "Lò Rèn Thần Thoại tạo đồ carry mạnh nhất → lõi 2.", None
        )
        _st197 = {"stage": "4-2", "level": 1, "gold": None, "hp": None, "shop": [], "augments": _augs197, "active_traits": {}}
        _h197 = _csh197(_st197)
        _res197 = _c197.ask_llm_if_fresh(_st197, get_current_hash=lambda: _h197, comp=_comp194, top_comps=store.comps[:3])
        assert _res197["stale"] is False and _res197["online"] is True, _res197
        _adv197 = _res197["advice"]
        assert _adv197["mode"] == "augment_pick" and _adv197["llm_pick"] == 2 and "Lò Rèn" in _adv197["llm_reason"]
        assert "★ LLM CHỌN Ô 2" in _fv15_197(_adv197)
        # Stale guard: if player picked augment while LLM was thinking -> discarded cleanly!
        _res197_stale = _c197.ask_llm_if_fresh(_st197, get_current_hash=lambda: "CHANGED_HASH", comp=_comp194)
        assert _res197_stale["stale"] is True and _res197_stale["advice"] is None
        print("[197/206] v1.6.1 LLM augment fix (XML strip, gold=None hash match, augment_pick route, stale guard) OK")

        # 198: v1.6.1 LLM augment safety — rejects unread '?' slot in 2/3 partial mode & rescues conclusion pick.
        _augs198_partial = [
            _augs197[0],
            {"apiName": "", "name_en": "?", "name_vi": "?", "desc": ""},
            _augs197[2],
        ]
        _c198 = HybridTFTCoach(store)
        _c198.ask_llm_detailed = lambda prompt, **kw: ({"pick": 2}, "", None)  # type: ignore[method-assign]
        _adv198_bad = _c198.advise_augment_llm("3-2", _augs198_partial, comp=_comp194)
        assert _adv198_bad["llm_pick"] is None and any("không hợp lệ" in w for w in _adv198_bad["warnings"]), _adv198_bad
        # Rescues valid conclusion pick when Qwen3 thinking hits max_tokens before emitting JSON:
        _c198.ask_llm_detailed = lambda prompt, **kw: (None, "So sánh 3 lõi → lõi 3 hợp kinh tế.", "no json")  # type: ignore[method-assign]
        _adv198_rescue = _c198.advise_augment_llm("3-2", _augs198_partial, comp=_comp194)
        assert _adv198_rescue["llm_pick"] == 3, _adv198_rescue
        print("[198/206] v1.6.1 LLM augment safety (rejects unread '?' slot in 2/3 partial, rescues truncated think) OK")

        # 199: v1.6.1 Pure Read-Only lock — zero auto_engine, zero SendInput/mouse_event/keybd_event/OpenProcess anywhere!
        import re as _re199

        assert not (Path(ROOT) / "tft_vn_coach" / "auto_engine.py").exists()
        for _py199 in list(Path(ROOT).glob("*.py")) + list((Path(ROOT) / "tft_vn_coach").glob("*.py")):
            _src199 = _py199.read_text(encoding="utf-8")
            for _forb199 in ("SendInput", "mouse_event", "keybd_event", "OpenProcess", "ReadProcessMemory", "WriteProcessMemory", "pyautogui", "auto_engine"):
                assert not _re199.search(rf"\b{_forb199}\b", _src199), f"Forbidden {_forb199} found in {_py199.name}"
        print("[199/206] v1.6.1 Pure Read-Only lock (0 auto_engine, 0 SendInput/input-injection, 0 OpenProcess) OK")

        # 200: v1.6.1 3-layer overlay wiring (F6 hide, layout_path, on_select_pin, RGB portrait cache in templates.py).
        from tft_vn_coach.overlay_v16 import (
            HIDE_HOTKEY as _hhk200,
            _WIN32_HIDE_HOTKEY_ID as _hid200,
            run_v16_overlay as _rv16,
        )
        assert _hhk200 == "f6" and _hid200 == 6
        assert "layout_path" in inspect.signature(_rv16).parameters
        assert "on_select_pin" in inspect.signature(_rv16).parameters
        assert "auto_engine" not in inspect.signature(_rv16).parameters
        assert os.path.exists(os.path.join(_tpl_dir, "portraits_rgb.npz"))
        print("[200/206] v1.6.1 3-layer overlay wiring (F6 hide, layout_path, on_select_pin, portraits_rgb.npz) OK")

        # 201: v1.6.1 Free-reroll silver Refresh button ("Đổi lại 0") + Gold Pill fallback in detect_shop_ui.
        from tft_vn_coach.watcher import detect_shop_ui as _detect_shop_ui201

        _free_roll_im = Image.new("RGB", (1920, 1080), (18, 22, 30))
        _fr_px = _free_roll_im.load()
        for _fy in range(1010, 1015):
            for _fx in range(360, 370):  # 50 warm gold px inside dark Refresh button (30..79 range)
                _fr_px[_fx, _fy] = (200, 160, 40)
        # Without gold pill coin -> False (rejects dark non-shop frame):
        assert _detect_shop_ui201(_free_roll_im) is False
        # With warm gold coin inside center Gold Pill (960..1095, 878..916) + dark capsule -> True:
        for _fy in range(886, 896):
            for _fx in range(980, 1010):  # 300 gold px -> pill_dark ~ 0.85
                _fr_px[_fx, _fy] = (210, 165, 45)
        for _fy in range(880, 912):
            for _fx in range(1020, 1040):  # white digits so pill_dark stays in [0.75, 0.92]
                _fr_px[_fx, _fy] = (230, 230, 230)
        assert _detect_shop_ui201(_free_roll_im) is True
        print("[201/206] v1.6.1 Free-reroll detect_shop_ui ('Đổi lại 0' + Gold Pill fallback) OK")

        # 202: v1.6.2 Fast-burst roll watcher + instant shop_changing callback +
        # Log AI reasoning entries (Rule & Qwen3 LLM) + F5/Shift+F5 hotkey lock + vision caches.
        import inspect as _insp202
        from tft_vn_coach.overlay import TOGGLE_HOTKEY as _thk202, QUIT_HOTKEY as _qhk202
        from tft_vn_coach.overlay_state import (
            OverlayLayoutConfig as _Layout202,
            build_ai_log_entry as _build_log202,
            load_layout_config as _load_l202,
            save_layout_config as _save_l202,
        )
        from tft_vn_coach.vision import ScreenVisionReader as _Reader202
        from tft_vn_coach.watcher import SettleWindowWatcher as _Watch202

        # (a) F5 / Shift+F5 hotkey migration lock (zero leftover F10 in overlay_v16.py):
        assert _thk202 == "f5" and _qhk202 == "f5"
        assert "F10" not in (Path(ROOT) / "tft_vn_coach" / "overlay_v16.py").read_text(encoding="utf-8")

        # (b) Adaptive burst polling + on_shop_changing fires once per roll transition:
        _t202 = [100.0]
        _img202_a = Image.new("RGB", (1920, 1080), (15, 18, 25))
        _img202_b = Image.new("RGB", (1920, 1080), (15, 18, 25))
        # Paint contrasting shop slot 1 cards (550..740, 926..1068) so per-slot aHash differs:
        _pa202 = _img202_a.load()
        _pb202 = _img202_b.load()
        for _y202 in range(930, 1060):
            for _x202 in range(560, 730):
                if _x202 < 645:
                    _pa202[_x202, _y202] = (230, 230, 230)
                else:
                    _pb202[_x202, _y202] = (230, 230, 230)
        _frames202 = [_img202_a, _img202_a, _img202_b, _img202_b, _img202_b]
        _idx202 = [0]
        _changing202 = [0]
        _triggered202 = [0]

        def _prov202():
            i = min(_idx202[0], len(_frames202) - 1)
            _idx202[0] += 1
            return _frames202[i]

        _w202 = _Watch202(
            frame_provider=_prov202,
            on_settled_frame=lambda im, forced: _triggered202.__setitem__(0, _triggered202[0] + 1),
            foreground_provider=lambda: True,
            on_shop_changing=lambda: _changing202.__setitem__(0, _changing202[0] + 1),
            poll_interval_s=0.20,
            fast_poll_interval_s=0.065,
            settle_frames=2,
            cooldown_s=0.20,
            clock=lambda: _t202[0],
        )
        # First 2 frames of _img202_a -> settle and trigger initial read:
        assert _w202.step() == "settling"
        _t202[0] += 0.20
        assert _w202.step() == "triggered" and _triggered202[0] == 1
        _changing_before = _changing202[0]
        # Now shop rolls to _img202_b -> animating + burst activates + on_shop_changing fires ONCE:
        _t202[0] += 0.25
        assert _w202.step() == "animating"
        assert _changing202[0] == _changing_before + 1
        assert _t202[0] < _w202._burst_until_ts  # adaptive 65ms burst window active!
        # Next frame settles _img202_b -> triggers immediately without double-firing on_shop_changing:
        _t202[0] += 0.065
        assert _w202.step() == "triggered" and _triggered202[0] == 2
        assert _changing202[0] == _changing_before + 1
        # After 2.5s quiet -> burst expires and polling returns to low-CPU 0.20s:
        _t202[0] += 2.5
        assert _t202[0] >= _w202._burst_until_ts

        # (c) AI Reasoning Log builder (Rule+MetaTFT & Qwen3 LLM round/augment) + active_tab="log":
        _log_rule = _build_log202({
            "mode": "v15_fast",
            "stage": "3-2",
            "level": 6,
            "hp": 84,
            "gold": 42,
            "comp": "Jinx Carry",
            "comp_avg": 4.18,
            "comp_pinned": True,
            "active_traits": {"Sniper": 2},
            "shop_tags": [
                {"slot": 1, "name": "Jinx", "tag": "LÕI", "in_shop_pair": True, "note": ""},
                {"slot": 2, "name": "Vi", "tag": "THUỘC BÀI", "in_shop_pair": False, "note": "+Đấu Sĩ"},
                {"slot": 3, "name": "Garen", "tag": "BỎ", "in_shop_pair": False, "note": ""},
            ],
            "latency": {"total_ms": 108.4},
        })
        assert _log_rule is not None and _log_rule["source"] == "RULE" and _log_rule["stage"] == "3-2"
        assert any("Phân tích Shop" in s and "LÕI" in s for s in _log_rule["steps"]), _log_rule["steps"]
        assert any("Jinx Carry" in s and "đã ghim" in s for s in _log_rule["steps"]), _log_rule["steps"]

        _log_aug_llm = _build_log202({
            "mode": "augment_pick",
            "stage": "3-2",
            "comp": "Jinx Carry",
            "comp_avg": 4.18,
            "augments": [
                {"apiName": "DA_Aug1", "name_vi": "Lõi Một", "name_en": "Aug 1"},
                {"apiName": "DA_Aug2", "name_vi": "Lõi Hai", "name_en": "Aug 2"},
                {"apiName": "DA_Aug3", "name_vi": "Lõi Ba", "name_en": "Aug 3"},
            ],
            "augment_slot_tiers": {2: {"tier": "S"}},
            "llm_pick": 2,
            "llm_reason": "Hợp carry chính",
            "llm_reasoning_full": "So sánh 3 lõi: lõi 2 cho tốc đánh lớn cho Jinx carry nên chọn 2.",
            "llm_ms": 3850.0,
        })
        assert _log_aug_llm is not None and _log_aug_llm["source"] == "LLM"
        assert "Lõi Hai" in _log_aug_llm["headline"], _log_aug_llm
        assert any("Suy luận Qwen3:" in s and "Jinx carry" in s for s in _log_aug_llm["steps"])

        _log_rnd_llm = _build_log202({
            "mode": "hybrid_llm",
            "stage": "4-2",
            "comp": "Jinx Carry",
            "comp_avg": 4.18,
            "plan": {"action": "roll", "buy": ["Jinx"], "sell": [], "in": [], "front": ["Vi"]},
            "llm_reasoning_full": "Máu 62 ở 4-2 cần ổn định bàn trước vòng quái.",
            "llm_ms": 2910.0,
            "warnings": ["Carry chính đang bị tranh 4 bản"],
        })
        assert _log_rnd_llm is not None and _log_rnd_llm["source"] == "LLM"
        assert any("Suy luận Qwen3:" in s for s in _log_rnd_llm["steps"])
        assert any("Plan sau Validator:" in s and "ROLL" in s for s in _log_rnd_llm["steps"])
        assert _log_rnd_llm["warnings"] == ["Carry chính đang bị tranh 4 bản"]

        with tempfile.TemporaryDirectory() as _td202:
            _lp202 = os.path.join(_td202, "layout.json")
            _save_l202(_lp202, _Layout202(active_tab="log"))
            assert _load_l202(_lp202).active_tab == "log"

        # (d) Vision caches & on_shop_changing wiring exist:
        _r202 = _Reader202(store, ocr_fn=lambda im: "")
        assert hasattr(_r202, "_hud_region_cache") and hasattr(_r202, "_trait_row_cache")
        assert hasattr(_r202, "_slot_template_cache") and hasattr(_r202, "_slot_ocr_cache")
        assert "on_shop_changing" in _insp202.signature(_Watch202.__init__).parameters
        print("[202/206] v1.6.2 Fast-burst watcher + shop_changing + Log AI (Rule & LLM) + F5/Shift+F5 + vision caches OK")

        # 203: v1.6.3 Realtime match fixes (Stage 3-5 & 4-3):
        # (a) Shop dHash cache poisoning guard (1-frame Sell Bar must NOT poison open-shop cache with [])
        # (b) Unaffordable target unit in shop -> amber 'short_gold' directive & Line 1 (never 'Shop không có bài')
        # (c) Single parentheses in Log AI note ('(thiếu 1v)', never '((thiếu 1v))')
        # (d) advice_for_snapshot_v15 populates HUD fields directly + vision HP/trait-cache v1.6.3 attributes.
        from tft_vn_coach.overlay_state import (
            build_ai_log_entry as _build_log203,
            build_econ_directive as _build_dir203,
        )
        from tft_vn_coach.vision import (
            HudSnapshot as _Snap203,
            ScreenVisionReader as _Reader203,
            TRAIT_SLOT_MIN_STD as _tstd203,
        )

        # (a) 1-frame Sell Bar between identical open-shop frames must NOT return []:
        _im203_open = Image.new("RGB", (1920, 1080), (16, 20, 28))
        _po203 = _im203_open.load()
        for _y203 in range(1044, 1072):
            for _x203 in range(550, 695):
                if (_x203 + _y203) % 7 < 3:
                    _po203[_x203, _y203] = (230, 230, 230)
        _im203_sell = Image.new("RGB", (1920, 1080), (10, 12, 16))  # dark Sell Bar ("Bán được 3 vàng")

        _ocr_call203 = [0]

        def _fake_ocr203(im_crop):
            _ocr_call203[0] += 1
            # Open-shop slot 1 crop has bright pixels; dark Sell Bar crop does not:
            import numpy as _np203
            if float(_np203.asarray(im_crop.convert("L")).mean()) > 40.0:
                return "Thresh"
            return ""

        _r203 = _Reader203(store, ocr_fn=_fake_ocr203)
        _s203_1 = _r203.capture_and_read(_im203_open, skip_augments=True)
        assert len(_s203_1.shop) >= 1 and _s203_1.shop[0]["name"] == "Thresh", _s203_1.shop
        _s203_2 = _r203.capture_and_read(_im203_sell, skip_augments=True)
        assert _s203_2.shop == [], _s203_2.shop
        # Frame 3 returns to open shop: MUST still return Thresh (NOT poisoned [] from frame 2!):
        _s203_3 = _r203.capture_and_read(_im203_open, skip_augments=True)
        assert len(_s203_3.shop) >= 1 and _s203_3.shop[0]["name"] == "Thresh", _s203_3.shop

        # (b) & (c) Unaffordable Thresh (4v) when gold=3 -> short_gold directive + honest Line 1 + no double parens:
        _c203 = HybridTFTCoach(store)
        _comp203 = next((c for c in store.comps if "Thresh" in c.units_en), store.comps[0])
        _t_unit203 = next((u for u in _comp203.units_en if (store.unit_en_to_cost.get(u) or 0) >= 4), _comp203.units_en[0])
        _t_cost203 = store.unit_en_to_cost.get(_t_unit203, 4)
        _snap203 = _Snap203(
            stage="4-3",
            gold=max(0, _t_cost203 - 1),
            level=8,
            xp=6,
            xp_max=68,
            hp=54,
            shop=[{"slot": 4, "name": _t_unit203, "cost": _t_cost203}],
            traits={"Classical": 2, "Jazz": 2},
        )
        _adv203 = main.advice_for_snapshot_v15(_c203, _snap203, comp=_comp203)
        assert _adv203["gold"] == max(0, _t_cost203 - 1) and _adv203["gold_known"] is True
        assert _adv203["hp"] == 54 and _adv203["level"] == 8 and _adv203["active_traits"] == {"Classical": 2, "Jazz": 2}
        assert "thiếu vàng" in _adv203["lines"][0] and "Shop không có bài" not in _adv203["lines"][0], _adv203["lines"][0]
        _dir203 = _build_dir203(_adv203)
        assert _dir203["kind"] == "short_gold" and "CÓ BÀI THIẾU VÀNG" in _dir203["title"], _dir203
        _log203 = _build_log203(_adv203)
        assert _log203 is not None and "((" not in " ".join(_log203["steps"]), _log203["steps"]

        # (d) Vision v1.6.3 dimmed-trait & HP-continuity attributes:
        assert _tstd203 <= 5.0
        assert hasattr(_r203, "_last_valid_hp") and hasattr(_r203, "_last_valid_hp_stage")
        assert hasattr(_r203, "_last_trait_active_rows")
        print("[203/206] v1.6.3 Realtime fixes (Sell-Bar cache guard, short_gold directive, Log AI parens, HUD self-fill, dimmed traits/HP) OK")

        # 204: v1.6.4 Reference-repo performance, RAM/CPU & OCR accuracy optimizations:
        # (a) 1-SGEMM BLAS match_shop_slots_batch agrees with match_shop_slot to 1e-3 + _templates_norm_T contiguous
        # (b) InMemoryOcrMemo + same_pixels adaptive dimming + NO_MEMO_KEYS ('level') + empty/low-conf guard
        # (c) preprocess_inverted_contrast (iWorkers v2 white-on-dark -> black-on-white stretch)
        # (d) _normalize_augment_ocr trailing '十'/'﹢' -> '+' (ZhongliangGuo) + _dice_similarity (BrickComp)
        # (e) _tune_rapidocr_onnx & _build_rec_only_ocr exist and return callable.
        import numpy as _np204
        from tft_vn_coach.vision import (
            InMemoryOcrMemo as _Memo204,
            _build_rec_only_ocr as _build_rec204,
            _dice_similarity as _dice204,
            _normalize_augment_ocr as _norm_aug204,
            _tune_rapidocr_onnx as _tune_ort204,
            preprocess_inverted_contrast as _inv204,
            same_pixels as _same_px204,
        )

        # (a) 1-SGEMM batch template matcher matches single-slot exact NCC (and empty slots cleanly):
        if _lib.available:
            assert _lib._templates_norm_T is not None and _lib._templates_norm_T.flags["C_CONTIGUOUS"]
            _s204_a = _lib.match_shop_slot(_slot, use_cv2=False)
            _s204_cv = _lib.match_shop_slot(_slot, use_cv2=True)
            _b204 = _lib.match_shop_slots_batch([_slot, Image.new("RGB", (190, 110), (14, 14, 18)), None])
            assert _b204[0] is not None and _s204_a is not None
            assert _b204[0]["key"] == _s204_a["key"]
            assert abs(_b204[0]["score"] - _s204_a["score"]) < 1e-3
            if _s204_cv is not None:
                assert _b204[0]["key"] == _s204_cv["key"]
                assert abs(_b204[0]["score"] - _s204_cv["score"]) < 2e-3
            assert _b204[1] is not None and _b204[1]["is_empty"] is True
            assert _b204[2] is None

        # (b) InMemoryOcrMemo + same_pixels:
        _im204_1 = Image.new("RGB", (60, 24), (20, 24, 30))
        _p204_1 = _im204_1.load()
        for _x204 in range(10, 30):
            _p204_1[_x204, 12] = (235, 235, 235)
        _im204_2 = Image.new("RGB", (60, 24), (20, 24, 30))
        _p204_2 = _im204_2.load()
        for _x204 in range(30, 50):
            _p204_2[_x204, 12] = (235, 235, 235)
        assert _same_px204(_np204.asarray(_im204_1), _np204.asarray(_im204_1)) is True
        assert _same_px204(_np204.asarray(_im204_1), _np204.asarray(_im204_2)) is False

        _memo204 = _Memo204(max_per_key=16)
        # Never caches 'level', empty text, or low confidence:
        _memo204.put("level", _im204_1, "Cấp 6", [{"confidence": 0.99}])
        assert _memo204.get("level", _im204_1) is None
        _memo204.put("shop", _im204_1, "", [{"confidence": 0.99}])
        assert _memo204.get("shop", _im204_1) is None
        _memo204.put("shop", _im204_1, "Swain", [{"confidence": 0.60}])
        assert _memo204.get("shop", _im204_1) is None
        # High confidence caches cleanly & differentiates distinct crops:
        _memo204.put("shop", _im204_1, "Swain", [{"confidence": 0.96}])
        _hit204 = _memo204.get("shop", _im204_1)
        assert _hit204 is not None and _hit204[0] == "Swain" and _memo204.hits == 1
        assert _memo204.get("shop", _im204_2) is None

        # (c) Variant-2 inverted contrast stretch flips dark background -> bright (>180) & bright text -> dark (<60):
        _v2_204 = _inv204(_im204_1)
        assert _v2_204.size == (120, 48)
        _v2_arr = _np204.asarray(_v2_204.convert("L"))
        assert float(_v2_arr[0, 0]) > 180.0 and float(_v2_arr[24, 30]) < 60.0

        # (d) Augment '+' / '十' normalization + Dice bigram similarity:
        assert _norm_aug204("Hộp Pandora +十").endswith("++"), _norm_aug204("Hộp Pandora +十")
        assert _norm_aug204("Vay Tạm Ứng ﹢").endswith("+"), _norm_aug204("Vay Tạm Ứng ﹢")
        assert _dice204("tang toc", "tang toc") == 1.0
        assert _dice204("tang toc", "tang to") > 0.80
        assert _dice204("abc", "xyz") == 0.0

        # (e) ORT tuning & rec-only builder callable:
        assert callable(_tune_ort204) and callable(_build_rec204)
        print("[204/206] v1.6.4 Perf/RAM/OCR upgrades (1-SGEMM 9.5x, TextRecognizer-only + no-spin ORT, OcrMemo, Variant-2 invert, 十->+/Dice) OK")

        # 205: v1.6.5 Item Bench vision (jcc_s18 3-feature matcher re-calibrated for VN 1920x1080):
        # (a) Offline / missing item_icons.npz degrades cleanly (available=False, returns [])
        # (b) 10-slot VN grid geometry + scaling + region override
        # (c) Empty-slot detection (empty dark vs low-sat filled) + yellow stack-badge detection
        # (d) Sync with synthetic icons + read_item_bench on full frame AND strip_origin ROI:
        #     matches known items accurately, skips empty slots, reports unreadable slot honestly as '?'!
        import io as _io205
        import numpy as _np205
        from PIL import ImageDraw as _Draw205
        from tft_vn_coach.item_bench import (
            ItemBenchLibrary as _IBLib205,
            has_stack_badge as _has_sb205,
            is_item_slot_empty as _is_empty205,
            item_bench_slot_rects as _ib_rects205,
            item_bench_strip_rect as _ib_strip205,
        )

        # (a) Missing cache -> silent clean degradation
        with tempfile.TemporaryDirectory() as _td205_off:
            _ib_off = _IBLib205(_td205_off)
            assert _ib_off.available is False
            assert _ib_off.read_item_bench(Image.new("RGB", (1920, 1080), (5, 5, 5))) == []

        # (b) VN 10-slot grid geometry & scaling
        _rects1080 = _ib_rects205((1920, 1080))
        assert len(_rects1080) == 10 and _rects1080[0] == (13, 261, 51, 299)
        assert _rects1080[1][1] - _rects1080[0][1] == 54
        _rects720 = _ib_rects205((1280, 720))
        assert len(_rects720) == 10 and _rects720[0][0] < _rects1080[0][0]
        _rects_ov = _ib_rects205((1920, 1080), regions={"item_bench": {"x0": 20, "y0": 250, "w": 40, "h": 40, "pitch": 50, "rows": 9}})
        assert len(_rects_ov) == 9 and _rects_ov[0] == (20, 250, 60, 290)

        # (c) Empty slot vs filled low-saturation slot + yellow stack-count badge
        assert _is_empty205(Image.new("RGB", (38, 38), (5, 5, 6))) is True
        _filled_low_sat = Image.new("RGB", (38, 38), (35, 32, 30))
        _d205 = _Draw205.Draw(_filled_low_sat)
        _d205.rectangle([8, 8, 30, 30], fill=(165, 145, 125))
        assert _is_empty205(_filled_low_sat) is False
        assert _has_sb205(_filled_low_sat) is False
        _stacked_im = _filled_low_sat.copy()
        _Draw205.Draw(_stacked_im).rectangle([1, 1, 13, 12], fill=(220, 175, 25))
        assert _has_sb205(_stacked_im) is True

        # (d) Full sync + batch match + honest '?' unknown + strip_origin ROI
        def _mk_icon205(seed: int) -> bytes:
            im = Image.new("RGB", (64, 64), (12, 14, 18))
            dr = _Draw205.Draw(im)
            r = (seed * 67 + 40) % 210 + 40
            g = (seed * 113 + 70) % 210 + 40
            b = (seed * 157 + 90) % 210 + 40
            if seed % 3 == 0:
                dr.polygon([(32, 6), (56, 32), (32, 58), (8, 32)], fill=(r, g, b))
                dr.line([(10, 10), (54, 54)], fill=(255 - r, 255 - g, 255 - b), width=6)
            elif seed % 3 == 1:
                dr.ellipse([8, 8, 56, 56], fill=(r, g, b))
                dr.rectangle([20, 10, 44, 54], fill=(255 - r, g, 255 - b))
            else:
                dr.rectangle([6, 6, 58, 30], fill=(r, g, b))
                dr.polygon([(10, 34), (54, 34), (32, 58)], fill=(255 - r, 255 - g, b))
            buf = _io205.BytesIO()
            im.save(buf, format="PNG")
            return buf.getvalue()

        _fake_items_en205 = {}
        _fake_items_vi205 = {}
        _fake_pngs205 = {}
        _catalog205 = [
            ("DA_Component_BFSword", "B.F. Sword", "Kiếm B.F."),
            ("DA_Component_RecurveBow", "Recurve Bow", "Cung Gỗ"),
            ("DA_Component_ChainVest", "Chain Vest", "Giáp Lưới"),
            ("DA_Component_NegatronCloak", "Negatron Cloak", "Áo Choàng Bạc"),
            ("DA_Consumable_ItemRemover", "Item Remover", "Nam Châm Ma Thuật"),
            ("DA_Pentakill19_Emblem", "Pentakill Emblem", "Ấn Pentakill"),
            ("DA_Bloodthirster", "Bloodthirster", "Huyết Kiếm"),
        ] + [(f"DA_FillerItem_{k}", f"Filler {k}", f"Đồ phụ {k}") for k in range(16)]
        for _idx205, (_ak, _en, _vi) in enumerate(_catalog205):
            _fn = f"{_ak}.png"
            _fake_items_en205[_ak] = {"name": _en, "image": {"full": _fn}}
            _fake_items_vi205[_ak] = {"name": _vi, "image": {"full": _fn}}
            _fake_pngs205[_fn] = _mk_icon205(_idx205 + 1)

        with tempfile.TemporaryDirectory() as _td205:
            _ib205 = _IBLib205(_td205)

            def _fj205(url: str):
                if "versions.json" in url:
                    return ["16.24.1"]
                if "vi_VN" in url:
                    return {"data": _fake_items_vi205}
                return {"data": _fake_items_en205}

            def _fb205(url: str) -> bytes:
                return _fake_pngs205[url.rsplit("/", 1)[-1]]

            _man205 = _ib205.sync(fetch_json=_fj205, fetch_bytes=_fb205, max_workers=2)
            assert _ib205.available is True and _man205["count"] == len(_catalog205)

            _frame205 = Image.new("RGB", (1920, 1080), (5, 5, 6))
            for _sl205, _ak205 in [(1, "DA_Component_BFSword"), (3, "DA_Component_NegatronCloak")]:
                _ic205 = Image.open(_io205.BytesIO(_fake_pngs205[f"{_ak205}.png"])).crop((3, 3, 61, 61)).resize((38, 38), Image.Resampling.LANCZOS)
                _bx205 = _rects1080[_sl205]
                _frame205.paste(_ic205, (_bx205[0], _bx205[1]))
            _rng205 = _np205.random.default_rng(7)
            _noise205 = Image.fromarray(_rng205.integers(20, 235, size=(38, 38, 3), dtype=_np205.uint8), mode="RGB")
            _frame205.paste(_noise205, (_rects1080[5][0], _rects1080[5][1]))

            _res205 = _ib205.read_item_bench(_frame205)
            _by_sl205 = {r["slot"]: r for r in _res205}
            assert set(_by_sl205.keys()) == {1, 3, 5}, _res205
            assert _by_sl205[1]["status"] == "matched" and _by_sl205[1]["name_en"] == "B.F. Sword" and _by_sl205[1]["kind"] == "component"
            assert _by_sl205[3]["status"] == "matched" and _by_sl205[3]["name_en"] == "Negatron Cloak"
            assert _by_sl205[5]["status"] == "unknown" and _by_sl205[5]["name_vi"] == "?", _by_sl205[5]

            _sr205 = _ib_strip205((1920, 1080))
            _strip205 = _frame205.crop(_sr205)
            _res205_s = _ib205.read_item_bench(_strip205, strip_origin=(_sr205[0], _sr205[1]), frame_size=(1920, 1080))
            assert [(r["slot"], r["status"], r["name_en"]) for r in _res205_s] == [(r["slot"], r["status"], r["name_en"]) for r in _res205]
        print("[205/206] v1.6.5 Item Bench vision (10-slot VN grid, empty/stack badge, 3-feature match, honest '?' unknown, offline safe) OK")

        # 206: v1.6.5 28-Hex Arena Projection + Combat Auto-Hide + Item Bench Badges + Layer 2/3 & Pin Fix:
        from tft_vn_coach.overlay_state import (
            OverlayLayoutConfig as _Layout206,
            arena_hex_geometry as _hex_geom206,
            build_arena_hex_overlays as _arena_ov206,
            build_layer1_model as _l1_206,
            build_layer2_model as _l2_206,
            is_carousel_stage as _is_car206,
            load_layout_config as _load_l206,
            save_layout_config as _save_l206,
        )
        from tft_vn_coach.vision import detect_combat_phase as _det_combat206

        # (a) 28-hex geometry across all 4 rows x 7 cols + carousel stage detection
        for _r206 in range(4):
            for _c206 in range(7):
                _g206 = _hex_geom206(_r206, _c206)
                assert len(_g206["points"]) == 6 and 400 <= _g206["cx"] <= 1450 and 400 <= _g206["cy"] <= 720
        assert _is_car206("2-4") is True and _is_car206("4-4") is True
        assert _is_car206("1-4") is False and _is_car206("4-2") is False

        # (b) Full 28-hex map coverage + all comp units (MetaTFT comp_details positions) + mirror + auto-hide
        _comp206 = next((c for c in store.comps if c.carry_units and c.frontline), store.comps[0])
        _hex_plan = _arena_ov206(_comp206, store, stage="3-5", mode="v15_fast", in_combat=False, mirror=False)
        _hex_mirr = _arena_ov206(_comp206, store, stage="3-5", mode="v15_fast", in_combat=False, mirror=True)
        assert len(_hex_plan) == 28 and len(_hex_mirr) == 28, len(_hex_plan)
        _u_plan206 = [x for x in _hex_plan if x["kind"] != "grid"]
        _u_mirr206 = [x for x in _hex_mirr if x["kind"] != "grid"]
        assert len(_u_plan206) == min(9, len(_comp206.units_en))
        assert _u_plan206[0]["col"] == 6 - _u_mirr206[0]["col"]
        assert len(_arena_ov206(_comp206, store, stage="3-5", mode="v15_fast", in_combat=False, show_full_grid=False)) == len(_u_plan206)
        assert _arena_ov206(_comp206, store, stage="3-5", mode="v15_fast", in_combat=True) == []
        assert _arena_ov206(_comp206, store, stage="3-2", mode="augment_pick", in_combat=False) == []
        assert _arena_ov206(_comp206, store, stage="3-4", mode="v15_fast", in_combat=False) == []
        assert _arena_ov206(_comp206, store, stage="3-5", mode="v15_fast", in_combat=False, stale=True) == []

        # (c) detect_combat_phase: planning cyan -> False, 0s dark track -> True, red overtime -> True, damage meter -> True
        _plan_bar206 = Image.new("RGB", (280, 6), (60, 210, 215))
        _zero_bar206 = Image.new("RGB", (280, 6), (8, 10, 12))
        _red_bar206 = Image.new("RGB", (280, 6), (210, 40, 40))
        _dm_open206 = Image.new("RGB", (165, 240), (14, 24, 28))
        _dm_norm206 = Image.new("RGB", (165, 240), (120, 150, 160))
        assert _det_combat206(_plan_bar206, is_bar_strip=True, dm_strip=_dm_norm206) is False
        assert _det_combat206(_zero_bar206, is_bar_strip=True) is True
        assert _det_combat206(_red_bar206, is_bar_strip=True) is True
        assert _det_combat206(_plan_bar206, is_bar_strip=True, dm_strip=_dm_open206) is True
        # Dark-bordered crimson enemy HP bar inside arena catches PvP combat even when Damage Meter is closed:
        _ar_plan206 = Image.new("RGB", (200, 120), (140, 150, 130))
        _ar_comb206 = _ar_plan206.copy()
        _Draw205.Draw(_ar_comb206).rectangle([40, 40, 120, 44], fill=(12, 12, 12))
        _Draw205.Draw(_ar_comb206).rectangle([40, 44, 120, 52], fill=(205, 32, 32))
        assert _det_combat206(_plan_bar206, is_bar_strip=True, dm_strip=_dm_norm206, arena_strip=_ar_plan206) is False
        assert _det_combat206(_plan_bar206, is_bar_strip=True, dm_strip=_dm_norm206, arena_strip=_ar_comb206) is True

        # (d) Item bench badges (GHÉP TRƯỚC + ★ ẤN BÀI + dashed '?') & Layer 2 auto-merged item queue
        _carry206 = _comp206.carry_units[0]
        _bis206 = (_comp206.carry_items.get(_carry206) or store.unit_bis_items.get(_carry206) or [])
        _craft_rec206 = next((store.item_en_to_recipe[it] for it in _bis206 if it in store.item_en_to_recipe and len(store.item_en_to_recipe[it]) == 2), ["B.F. Sword", "Negatron Cloak"])
        _comp_tc206 = list(store.comp_trait_counts(_comp206).keys()) if hasattr(store, "comp_trait_counts") else []
        _comp_tr206 = (_comp206.core_traits[0] if getattr(_comp206, "core_traits", None) else (_comp_tc206[0] if _comp_tc206 else "Pentakill"))
        _bench206 = [
            {"slot": 1, "box": [13, 315, 51, 353], "status": "matched", "name_en": _craft_rec206[0], "name_vi": store.item_name_vi(_craft_rec206[0]), "kind": "component", "score": 0.78},
            {"slot": 2, "box": [13, 369, 51, 407], "status": "matched", "name_en": _craft_rec206[1], "name_vi": store.item_name_vi(_craft_rec206[1]), "kind": "component", "score": 0.74},
            {"slot": 4, "box": [13, 477, 51, 515], "status": "matched", "name_en": f"{_comp_tr206} Emblem", "name_vi": f"Ấn {_comp_tr206}", "kind": "emblem", "score": 0.77},
            {"slot": 6, "box": [13, 585, 51, 623], "status": "unknown", "name_en": "?", "name_vi": "?", "kind": "unknown", "score": 0.31},
        ]
        _adv206 = {
            "mode": "v15_fast",
            "stage": "3-5",
            "gold": 40,
            "gold_known": True,
            "hp": 72,
            "level": 7,
            "comp": _comp206.name,
            "comp_avg": _comp206.avg_place,
            "shop_tags": [],
            "bench_items": _bench206,
            "in_combat": False,
        }
        _l1m206 = _l1_206(_adv206, comp=_comp206, store=store, show_arena_hex=True, show_item_bench_badges=True)
        assert len(_l1m206["arena_hexes"]) >= 1
        _ib_kinds206 = {b["slot"]: b["kind"] for b in _l1m206["item_bench_badges"]}
        assert _ib_kinds206.get(1) == "craft_hot" and _ib_kinds206.get(2) == "craft_hot", _ib_kinds206
        assert _ib_kinds206.get(4) == "emblem_hot" and _ib_kinds206.get(6) == "unknown", _ib_kinds206
        _l1m206_off = _l1_206(_adv206, comp=_comp206, store=store, show_arena_hex=False, show_item_bench_badges=False)
        assert _l1m206_off["arena_hexes"] == [] and _l1m206_off["item_bench_badges"] == []

        _l2m206 = _l2_206(_adv206, store=store, comp=_comp206)
        assert len(_l2m206["item_queue"]["craftable"]) >= 1
        assert "Đồ:" in _l2m206["quick_queue_line"], _l2m206["quick_queue_line"]

        # (e) Layout persistence for show_arena_hex & show_item_bench_badges + V15LiveSession.on_select_pin fix
        with tempfile.TemporaryDirectory() as _td206:
            _lp206 = os.path.join(_td206, "layout.json")
            _save_l206(_lp206, _Layout206(show_arena_hex=False, show_item_bench_badges=False))
            _ld206 = _load_l206(_lp206)
            assert _ld206.show_arena_hex is False and _ld206.show_item_bench_badges is False

        _sess206 = main.V15LiveSession(reader=ScreenVisionReader(store, ocr_fn=lambda im: ""), coach=HybridTFTCoach(store), store=store)
        _sess206.pin_mgr.update_candidates()
        if len(_sess206.pin_mgr.top3) >= 2:
            _sess206.on_select_pin(2)
            assert _sess206.pin_mgr.pinned_id == _sess206.pin_mgr.top3[1].cluster_id
            _sess206.on_select_pin(2)
            assert _sess206.pin_mgr.pinned_id is None
        print("[206/206] v1.6.5 28-hex arena projection + combat/carousel auto-hide + GHÉP TRƯỚC/? bench badges + L2 auto queue + layout/pin OK")

        # Round-4 P2-11 (end of suite): restore the pre-[7] sys.modules
        # state — the [7]/[8] fake mss was a suite-wide fixture, not a leak,
        # but it must not persist past run_tests() for later imports in a
        # longer-lived process. Round-5 (P2-7, code): via the module-level
        # helper, so the __main__ try/finally restores it even on a
        # mid-suite failure.
        _restore_mss_fixture()

        _mode_label = "OFFLINE" if offline else "FULL"
        print(f"\nALL TFT-VN-COACH TESTS PASSED ({TOTAL_TESTS} checks, mode={_mode_label})!")


if __name__ == "__main__":
    import argparse as _argparse

    _ap = _argparse.ArgumentParser(description="TFT VN Coach test suite")
    _ap.add_argument(
        "--offline",
        action="store_true",
        help="Dùng cache đóng gói sẵn thay vì tải live MetaTFT (chạy được không cần mạng).",
    )
    _cli_args = _ap.parse_args()
    # Round-5 fix (P2-7, code): a mid-suite failure used to leak the [7]
    # fake mss into the importing process — restore in try/finally too.
    try:
        run_tests(offline=_cli_args.offline)
    finally:
        _restore_mss_fixture()
