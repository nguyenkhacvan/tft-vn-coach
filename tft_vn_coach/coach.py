"""LLM_TFT bridge + MetaTFT hybrid validator/post-processor (read-only coach)."""
from __future__ import annotations

import ipaddress
import json
import re
import time
from collections import Counter
from typing import Any, Callable
from urllib.parse import urlparse

import requests

from .metatft import MetaComp, MetaTFTStore

DEFAULT_SERVER = "http://127.0.0.1:8080"

# v1.3.1 (Q1, Gemini consensus review): restored VERBATIM from the
# LLM_TFT trained format (README §"System prompts" + tft-auto-vn
# state_builder.py:44). The v1.2/v1.3 reword ("Bạn chỉ đưa ra gợi ý...,
# không điều khiển game") was never tested against the trained weights and
# the LLM_TFT README warns the model "only answers well in the prompt
# formats above" — a reword can silently degrade JSON output. The string
# says "điều khiển tool tự chơi" but the coach itself is 100% READ-ONLY:
# there is no click/input/memory code anywhere in this repo (see README),
# so the wording cannot cause the coach to act — it only matches what the
# model was trained on. An offline A-B harness (tft_vn_coach/ab_test.py)
# measures verbatim vs reword on the real model; run it on the PC.
SYSTEM_DECISION = (
    "Bạn là huấn luyện viên TFT Set 19 cấp Thách Đấu, điều khiển tool "
    "tự chơi. Đọc trạng thái và chỉ trả lời đúng một object JSON theo "
    "yêu cầu."
)
# The v1.2/v1.3 reword, kept ONLY as the A-B comparison arm in ab_test.py
# (never sent by default). Do not "fix" SYSTEM_DECISION back to this.
REWORD_DECISION = (
    "Bạn là huấn luyện viên TFT Set 19 cấp Thách Đấu. Bạn chỉ đưa ra "
    "gợi ý cho người chơi tự thực hiện, không điều khiển game, không "
    "tự bấm chuột. Đọc trạng thái và chỉ trả lời đúng một object "
    "JSON theo yêu cầu."
)
PLAN_INSTRUCTION = (
    "Kế hoạch vòng chuẩn bị: tiết kiệm/lên cấp/roll, mua tướng nào trong shop, "
    "bán tướng nào ở hàng chờ, tướng nào vào sân (in), tướng nào ra hàng chờ "
    "(out), ai là carry, ghép đồ gì cho ai (items), ai đứng hàng trước (front). "
    'Nghĩ ngắn rồi trả JSON {"action": "save|level|roll", "buy": [], '
    '"sell": [], "in": [], "out": [], "carry": "", "items": {}, '
    '"front": []}.'
)
PLAN_FIELDS = ["action", "buy", "sell", "in", "out", "carry", "items", "front"]


def _coerce_int(value: Any, default: int | None) -> int | None:
    """int(value) that never raises: None / garbage / wrong types fall back
    to `default` (P1-4: gold=None used to raise TypeError from int(None))."""
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _normalise_state(state: Any) -> dict[str, Any]:
    """Normalise a game state once, at the top of advise_round /
    validate_and_enhance_plan (P1-3/P1-4): .get with defaults, entries
    without "name" skipped, gold/level/board_max coerced defensively.
    Callers (and future callers) may pass {} or partial states — none of
    those may raise KeyError/TypeError downstream."""
    if not isinstance(state, dict):
        state = {}
    level = max(1, _coerce_int(state.get("level"), 1) or 1)
    board_max = _coerce_int(state.get("board_max"), None)
    if board_max is None:
        board_max = level
    board_max = max(1, board_max)

    def _units(key: str) -> list[dict[str, Any]]:
        raw = state.get(key)
        if not isinstance(raw, list):
            return []
        out: list[dict[str, Any]] = []
        for u in raw:
            if isinstance(u, dict) and u.get("name"):
                u = dict(u)
                # v1.3.1 r3 (P2): stars may arrive as a string ("2") from
                # OCR/LLM-shaped states — coerce once here so every
                # downstream `stars >= 3` / `stars + 1` is safe.
                # v1.3.1 r4 (P1-2/P2-4): clamp stars to 1..3 (a negative or
                # huge value used to pass through and produce nonsense
                # warnings like "vượt tối đa -5"), and drop non-string
                # items once here so no downstream ", ".join /
                # canonical_item_name / emblem check can raise
                # TypeError/AttributeError on them.
                u["stars"] = max(1, min(3, _coerce_int(u.get("stars"), 1) or 1))
                u["items"] = [i for i in (u.get("items") or []) if isinstance(i, str)]
                out.append(u)
        return out

    def _shop(key: str) -> list[dict[str, Any]]:
        raw = state.get(key)
        if not isinstance(raw, list):
            return []
        return [s for s in raw if isinstance(s, dict) and s.get("name")]

    waiting = state.get("waiting_items")
    norm: dict[str, Any] = {
        "stage": state.get("stage") or "?",
        "level": level,
        "xp": _coerce_int(state.get("xp"), None),
        "xp_max": _coerce_int(state.get("xp_max"), None),
        "gold": _coerce_int(state.get("gold"), 0) or 0,
        "hp": _coerce_int(state.get("hp"), None),
        "board_max": board_max,
        "board": _units("board"),
        "bench": _units("bench"),
        "waiting_items": [w for w in waiting if isinstance(w, str)]
        if isinstance(waiting, list)
        else [],
        "shop": _shop("shop"),
    }
    # Keep any extra caller keys (e.g. augments) untouched.
    for key, value in state.items():
        if key not in norm:
            norm[key] = value
    return norm


class HybridTFTCoach:
    """Combines MetaTFT live statistics with local LLM_TFT (Qwen3-0.6B)."""

    def __init__(self, store: MetaTFTStore, server_url: str = DEFAULT_SERVER, timeout: int = 15,
                 allow_remote_server: bool = False):
        self.store = store
        self.server_url = self._validate_server_url(server_url, allow_remote_server)
        self.timeout = timeout
        # Roll discipline (auto RoundLoopService pattern): max 3 advised rolls
        # per stage-round. P2-5: the cap counts *advised* rolls — an
        # approximation, because the coach cannot observe real rolls (a user
        # who ignores a roll suggestion still burns cap). The spec's "only
        # real rolls count" is not implementable from screen reads alone.
        self._roll_counts: dict[str, int] = {}
        # Augment gate: one advised augment pick per augment stage.
        # v1.3.1 review round (P2-4): a PARTIAL 2/3 pick does not consume
        # the gate for a later FULL 3/3 pick in the same stage — the user
        # pressed F9 early (2 slots readable), then the third slot becomes
        # readable; the full pick must still be offered. _last_augment_partial
        # tracks whether the recorded stage was only a partial pick.
        self._last_augment_stage: str | None = None
        self._last_augment_partial: bool = False
        # Roll observation (v1.3.1, Q10): after advising a roll, remember the
        # gold + shop seen, so the next advise_round can cross-check whether
        # a real roll happened (gold -2g + shop changed). Log-only signal —
        # it never changes the suggestion-count cap.
        self._roll_observation: dict[str, Any] | None = None
        # Gold trajectory telemetry (v1.4): (timestamp, stage, gold, level,
        # hp) per F9 refresh. TELEMETRY ONLY — explicitly NOT used for
        # board inference or advice yet (Gemini critique 12/12/2026: inferring
        # board/bench from gold/shop history drifts; bench is 3D and unread).
        # It exists so a later economy-advice phase has real data to design
        # against instead of guessing.
        self._telemetry: list[dict[str, Any]] = []

    def _record_telemetry(self, state: dict[str, Any]) -> None:
        """Append one F9 telemetry point (deduped on identical stage+gold+
        level+hp so F9 mashing does not flood the log). Never raises."""
        import time as _time

        point = {
            "ts": _time.time(),
            "stage": state.get("stage"),
            "gold": state.get("gold"),
            "level": state.get("level"),
            "hp": state.get("hp"),
        }
        last = self._telemetry[-1] if self._telemetry else None
        if last and all(last[k] == point[k] for k in ("stage", "gold", "level", "hp")):
            return
        self._telemetry.append(point)
        del self._telemetry[:-200]  # cap: one match is well under 200 F9s

    def telemetry_summary(self, last_n: int = 5) -> str:
        """One-line gold trajectory for log/evidence display only."""
        pts = self._telemetry[-last_n:]
        if not pts:
            return ""
        return " → ".join(f"{p['stage']}:{p['gold']}v" for p in pts)

    @staticmethod
    def _validate_server_url(server_url: str, allow_remote_server: bool) -> str:
        """Localhost-only server URLs (v1.3.1 r3, safety P1).

        The coach POSTs prompts (game state) to llama-server; `--server`
        used to accept any URL while the docs said localhost-only, so a
        typo (or a pasted remote URL) could send game state to a remote
        host. Refuse anything whose host is not loopback (127.0.0.0/8,
        ::1, localhost) unless the caller explicitly opts in with
        allow_remote_server=True (main.py exposes this as
        --allow-remote-server; ab_test.py too — same parameter name so
        the two halves agree).

        Accepted host spellings (v1.3.1 r5, P2-4): only a dotted-quad
        127.x.x.x, ::1, or localhost. Short forms (127.1) and
        IPv4-mapped IPv6 (::ffff:127.0.0.1) are rejected even though
        they resolve to loopback — fail-closed, over-strict on purpose.
        A URL with no host, a username/password, or a path component is
        rejected outright (opt-in does not rescue a host-less URL), and
        the scheme is normalised to lowercase before storing.
        """
        # v1.3.1 r5 (P2-4): a non-str input used to raise AttributeError
        # out of .strip() — it is a bad URL, so ValueError like the rest.
        if not isinstance(server_url, str):
            raise ValueError(
                f"Refusing llama-server URL {server_url!r}: expected a string URL "
                "(accepted hosts: dotted-quad 127.x.x.x, ::1, or localhost)."
            )
        url = server_url.strip()
        parsed = urlparse(url)
        # v1.3.1 r4 (P2-13): require an http(s):// scheme up front. A
        # scheme-relative URL ("//127.0.0.1:8080") used to pass the loopback
        # check (urlparse finds the host) and was stored verbatim, only to
        # fail closed downstream in requests with MissingSchema.
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https"):
            raise ValueError(
                f"Refusing llama-server URL {url!r}: an http:// or https:// "
                "scheme is required (the coach only talks to a local "
                "llama-server on 127.0.0.1, ::1 or localhost unless "
                "allow_remote_server=True)."
            )
        # v1.3.1 r5 (P2-1 safety): a host-less URL ("http://",
        # "http://:8080") has no host at all — reject it BEFORE the
        # opt-in branch, or opt-in would "fix" a URL that points nowhere.
        try:
            host = parsed.hostname
        except ValueError:
            host = None
        if not host:
            raise ValueError(
                f"Refusing llama-server URL {url!r}: the URL has no host "
                "(accepted hosts: dotted-quad 127.x.x.x, ::1, or localhost)."
            )
        # v1.3.1 r5 (P2-3 safety): userinfo (user@ / user:pass@) is never
        # accepted — credentials do not belong in a server URL.
        if parsed.username is not None or parsed.password is not None:
            raise ValueError(
                f"Refusing llama-server URL {url!r}: a username/password in the URL "
                "is not allowed (accepted hosts: dotted-quad 127.x.x.x, ::1, "
                "or localhost)."
            )
        # v1.3.1 r5 (P2-4): a path component (http://127.0.0.1:8080/foo)
        # would turn the /health probe into /foo/health (404) and make
        # the LLM look silently "offline" — reject it, and likewise any
        # query or fragment, which would break the probe the same way.
        if parsed.path not in ("", "/"):
            raise ValueError(
                f"Refusing llama-server URL {url!r}: a path component "
                f"({parsed.path!r}) is not allowed — pass just the server "
                "origin, e.g. http://127.0.0.1:8080 (accepted hosts: "
                "dotted-quad 127.x.x.x, ::1, or localhost)."
            )
        if parsed.query or parsed.fragment:
            raise ValueError(
                f"Refusing llama-server URL {url!r}: a query/fragment is not "
                "allowed — pass just the server origin, e.g. "
                "http://127.0.0.1:8080 (accepted hosts: dotted-quad "
                "127.x.x.x, ::1, or localhost)."
            )
        # v1.3.1 r5 post-review (P2-1, code): the port was never validated —
        # "http://127.0.0.1:abc" and ":99999" were accepted and only failed
        # later in is_llm_online(), which swallows the error and reports
        # the server "offline" — a typo'd port looked identical to a
        # stopped server. parsed.port raises ValueError for a non-numeric
        # or out-of-range port; reject both here, up front.
        try:
            port = parsed.port
        except ValueError:
            raise ValueError(
                f"Refusing llama-server URL {url!r}: the port is not a valid "
                "number (accepted hosts: dotted-quad 127.x.x.x, ::1, or "
                "localhost)."
            )
        if port is not None and not 1 <= port <= 65535:
            raise ValueError(
                f"Refusing llama-server URL {url!r}: port {port} is out of "
                "range (1–65535) (accepted hosts: dotted-quad 127.x.x.x, "
                "::1, or localhost)."
            )
        loopback = False
        h = host.strip().lower().rstrip(".")
        if h in ("localhost", "::1"):
            loopback = True
        elif re.fullmatch(r"\d+\.\d+\.\d+\.\d+", h):
            # Dotted-quad only: 127.1 and ::ffff:127.0.0.1 stay rejected
            # (fail-closed — see the docstring above).
            try:
                loopback = ipaddress.ip_address(h).is_loopback
            except ValueError:
                loopback = False
        if not loopback:
            if allow_remote_server:
                print(
                    f"[CẢNH BÁO] llama-server từ xa được cho phép: {host or url} — "
                    "trạng thái game sẽ được gửi tới host này, chỉ dùng khi bạn tin host đó."
                )
            else:
                raise ValueError(
                    f"Refusing non-loopback llama-server host {host!r}: the coach only "
                    "talks to a local llama-server (accepted hosts: dotted-quad "
                    "127.x.x.x, ::1, or localhost). Pass allow_remote_server=True "
                    "(--allow-remote-server on the CLI) to opt in explicitly."
                )
        # v1.3.1 r5 (P2-3): normalise the scheme to lowercase before
        # storing, so "HTTP://127.0.0.1:8080" stores as
        # "http://127.0.0.1:8080".
        return parsed._replace(scheme=scheme).geturl().rstrip("/")

    # -- roll cap / augment gate (v1.3) ----------------------------------------
    def _apply_roll_cap(
        self, plan: dict[str, Any], stage: str, warnings: list[str]
    ) -> dict[str, Any]:
        """Cap advised rolls at 3 per round; once hit, downgrade to `save`
        (buy/sell/in/out/items/front still apply)."""
        if plan.get("action") != "roll":
            return plan
        key = str(stage or "?")
        # Prune other rounds so the dict never grows unboundedly.
        for old in [k for k in self._roll_counts if k != key]:
            del self._roll_counts[old]
        count = self._roll_counts.get(key, 0)
        if count >= 3:
            plan["action"] = "save"
            warnings.append("Đã gợi ý roll 3 lần vòng này — chuyển sang giữ vàng (save).")
        else:
            self._roll_counts[key] = count + 1
        return plan

    def roll_count_for(self, stage: str) -> int:
        return self._roll_counts.get(str(stage or "?"), 0)

    AUGMENT_STAGES: tuple[str, ...] = ("2-1", "3-2", "4-2")

    def augment_gate_ok(self, stage: str, augments: list[dict[str, str]]) -> bool:
        """Augment advice only on 2-1/3-2/4-2, once per stage, and only when
        all 3 names were read AND all 3 recognised in the augment map.
        A partial 2/3 pick earlier in the same stage does NOT block the full
        3/3 pick (review round P2-4) — only a full pick consumes the gate.
        """
        if stage not in self.AUGMENT_STAGES:
            return False
        if stage == self._last_augment_stage and not self._last_augment_partial:
            return False
        # v1.3.1 r5 (P2-2): non-dict slots used to raise AttributeError
        # out of .get — drop them; a gate with junk slots is a gate with
        # fewer than 3 recognised slots, so it stays closed.
        # v1.3.1 r5 post-review (P2-3, code): the filter alone never
        # checked the TOTAL — a 4-slot list with 3 recognised + 1 junk
        # passed, and the prompt then listed 4 numbered slots while
        # instructing pick 1|2|3. Production OCR always yields exactly
        # 3 slots, so require exactly 3 in total.
        slots = augments if isinstance(augments, (list, tuple)) else []
        if len(slots) != 3:
            return False
        recs = [a for a in slots if isinstance(a, dict)]
        if len(recs) != 3:
            return False
        return all(a.get("apiName") for a in recs)

    def advise_augment(
        self, stage: str, augments: list[dict[str, str]], comp: MetaComp | None = None
    ) -> dict[str, Any] | None:
        """Return the augment-pick prompt if the augment gate passes, else None
        (wait for the next poll — the augment screen lasts ~30s)."""
        if not self.augment_gate_ok(stage, augments):
            return None
        self._last_augment_stage = stage
        self._last_augment_partial = False
        return {"stage": stage, "augments": augments, "prompt": self.render_augment_prompt(stage, augments, comp)}

    _EMBLEM_EN_SUFFIXES: tuple[str, ...] = (
        " crown", " circlet", " crest", " emblem", " heart", " soul",
    )
    _EMBLEM_VI_PREFIXES: tuple[str, ...] = (
        "ấn ", "vương miện ", "vòng tròn ", "huy hiệu ", "trái tim ",
    )

    def _match_trait_emblem_augment(
        self, aug: dict[str, Any], core_traits: list[str]
    ) -> str | None:
        """Return the matching canonical core trait ONLY when `aug` is an
        explicit trait Emblem/Crown/Circlet/Crest/Heart/Soul augment for one
        of `core_traits`. Zero false positives on generic augments such as
        Cursed Crown or Heart of Steel (Wave 2.1)."""
        if not core_traits or not isinstance(aug, dict):
            return None
        core_lower_to_canon = {tr.strip().lower(): tr for tr in core_traits if isinstance(tr, str) and tr.strip()}
        core_vi_to_canon = {
            self.store.trait_name_vi(tr).strip().lower(): tr
            for tr in core_traits
            if isinstance(tr, str) and tr.strip()
        }
        name_en = str(aug.get("name_en") or "").strip().lower()
        for suf in self._EMBLEM_EN_SUFFIXES:
            if name_en.endswith(suf):
                prefix = name_en[: -len(suf)].strip()
                if prefix in core_lower_to_canon:
                    return core_lower_to_canon[prefix]
                canon = self.store.canonical_trait_name(prefix)
                if canon and canon.strip().lower() in core_lower_to_canon:
                    return core_lower_to_canon[canon.strip().lower()]
        name_vi = str(aug.get("name_vi") or "").strip().lower()
        for pre in self._EMBLEM_VI_PREFIXES:
            if name_vi.startswith(pre):
                rest = name_vi[len(pre):].strip()
                if rest in core_vi_to_canon:
                    return core_vi_to_canon[rest]
                if rest in core_lower_to_canon:
                    return core_lower_to_canon[rest]
        return None

    def evaluate_augments_v15(
        self,
        augments: list[dict[str, str]] | None,
        comp: MetaComp | None = None,
        top_comps: list[MetaComp] | None = None,
    ) -> dict[str, Any]:
        """Two-tier evidence-backed augment evaluation (Wave 2.1 + Section 7.1).

        - Real S/A/B/C/D tiers from MetaTFT `augments_tiers` (global curated) &
          `comp_augment_tiers` (per-comp) are attached per slot in `slot_tiers`
          whenever present in cache (`{slot: {"tier": "S", "source": "comp"|"global"}}`).
          Never fabricates tiers when absent.
        - Tier 1 (`tier == 1`): slot matches `top_augments_api` of the pinned
          comp / Top-3 comps, OR has per-comp `comp_augment_tiers` tier `'S'`/`'A'`
          for `comp`, OR is a real trait Emblem/Crown/Circlet/Crest/Heart/Soul
          augment matching `comp.core_traits`. Attaches `★ Hợp bài` ONLY to
          verified matches.
        - Tier 2 (`tier == 2`): no comp-specific Tier-1 match -> `pick = None`,
          `matched_slots = {}` (never picks slot 1 blindly, never ranks by rarity).
          Real global S/A/B/C/D badges are still shown when available; otherwise
          displays `(chưa có dữ liệu tier S/A/B/C)`.
        """
        if not isinstance(augments, (list, tuple)):
            return {"tier": 2, "pick": None, "matched_slots": {}, "slot_tiers": {}, "tier_author": ""}

        comp_top_augs = set(comp.top_augments_api) if (comp and comp.top_augments_api) else set()
        top3_aug_to_comp: dict[str, str] = {}
        for c in (top_comps or [])[:3]:
            if c is None or not getattr(c, "top_augments_api", None):
                continue
            for api in c.top_augments_api:
                if api and api not in top3_aug_to_comp:
                    top3_aug_to_comp[api] = c.name
        core_traits = list(comp.core_traits) if (comp and comp.core_traits) else []

        matched_slots: dict[int, str] = {}
        slot_tiers: dict[int, dict[str, str]] = {}
        for i, a in enumerate(augments, 1):
            if not isinstance(a, dict) or not a.get("apiName"):
                continue
            api = str(a.get("apiName") or "")
            t_letter, t_src = self.store.augment_tier_for(api, comp=comp)
            if t_letter:
                slot_tiers[i] = {"tier": t_letter, "source": t_src}
            if api in comp_top_augs:
                matched_slots[i] = f"top_augments ({comp.name})" if comp else "top_augments"
                continue
            if api in top3_aug_to_comp:
                matched_slots[i] = f"top_augments ({top3_aug_to_comp[api]})"
                continue
            if t_src == "comp" and t_letter in ("S", "A") and comp is not None:
                matched_slots[i] = f"tier {t_letter} riêng cho {comp.name}"
                continue
            tr_match = self._match_trait_emblem_augment(a, core_traits)
            if tr_match:
                matched_slots[i] = f"Ấn/Vương Miện {self.store.trait_name_vi(tr_match)}"

        tier_author = str((getattr(self.store, "augment_tiers_meta", None) or {}).get("author") or "")
        if matched_slots:
            return {
                "tier": 1,
                "pick": min(matched_slots.keys()),
                "matched_slots": matched_slots,
                "slot_tiers": slot_tiers,
                "tier_author": tier_author,
            }
        return {
            "tier": 2,
            "pick": None,
            "matched_slots": {},
            "slot_tiers": slot_tiers,
            "tier_author": tier_author,
        }

    def choose_augment(
        self,
        augments: list[dict[str, str]] | None,
        comp: MetaComp | None = None,
        top_comps: list[MetaComp] | None = None,
    ) -> int | None:
        """1-based index of an evidence-backed augment match, or None (Wave 2.1).

        Removes the legacy v1.3.1 blind first-recognised-slot pick: returns
        1..3 ONLY when Tier-1 evidence matches (`top_augments_api` or trait
        Emblem/Crown/Circlet/Heart matching `comp.core_traits`). Returns None
        when no evidence exists (never picks blindly, never crashes on None/junk).
        """
        return self.evaluate_augments_v15(augments, comp=comp, top_comps=top_comps)["pick"]

    def augment_partial_ok(self, stage: str, recognised: int) -> bool:
        """Partial augment advice (v1.3.1, Q8): exactly 2/3 augments
        recognised on an augment stage, once per stage. 3/3 uses the full
        gate; below 2/3 there is no augment advice at all (general round
        advice instead — never guess augment names)."""
        if stage not in self.AUGMENT_STAGES:
            return False
        if stage == self._last_augment_stage:
            return False
        return recognised == 2

    def advise_augment_partial(
        self, stage: str, augments: list[dict[str, str]], comp: MetaComp | None = None
    ) -> dict[str, Any] | None:
        """Augment-pick advice from 2 recognised augments + 1 unknown slot.

        `augments` must be the 3 display slots in order (unknown slot as
        {"apiName": "", "name_en": "?", ...}). The pick is chosen among the
        known two only; the advice carries the "2/3" label in `warnings` so
        the overlay shows it next to the pick."""
        # v1.3.1 r5 (P2-2): non-dict slots used to raise AttributeError
        # out of .get — drop them (a junk slot counts as unrecognised).
        # v1.3.1 r5 post-review (P2-3, code): same total-length guard as
        # the full gate — a 4-slot list must not produce a prompt listing
        # 4 numbered slots.
        augments = augments if isinstance(augments, (list, tuple)) else []
        if len(augments) != 3:
            return None
        recognised = [a for a in augments if isinstance(a, dict) and a.get("apiName")]
        if not self.augment_partial_ok(stage, len(recognised)):
            return None
        self._last_augment_stage = stage
        self._last_augment_partial = True
        return {
            "stage": stage,
            "augments": augments,
            "prompt": self.render_augment_prompt(stage, augments, comp),
            "warnings": [
                "Chỉ nhận diện được 2/3 lõi — ô thứ 3 chưa rõ, tự đối chiếu thêm trên màn hình."
            ],
        }

    def is_llm_online(self) -> bool:
        try:
            r = requests.get(f"{self.server_url}/health", timeout=2)
            return r.status_code == 200
        except Exception:
            return False

    def compute_traits(self, board: list[dict[str, Any]], comp: MetaComp | None = None) -> dict[str, int]:
        """Trait counts on the board (v1.3.1, Q7: contributing traits, not
        the union). Multi-variant units (Akali) contribute ONE variant's
        traits — the variant overlapping the other comp units' traits most,
        else the first variant — so trait counting never adds all 3 Akali
        traits at once. Emblems still add their trait."""
        counts: Counter[str] = Counter()
        for u in board or []:
            if not isinstance(u, dict) or not u.get("name"):
                continue
            # Review round (P1-1): the context is the traits of the OTHER
            # units actually ON THE BOARD with this unit — the old code
            # subtracted the unit's OWN traits from the comp union, which by
            # construction left zero overlap for a multi-variant unit, so
            # Akali always fell through to variant 0 ([K/DA]) even on a True
            # Damage comp. (The comp-wide context was tried first and is
            # wrong here: the True Damage Yasuo comp contains Leona, whose
            # K/DA ties the overlap 1-1 and the shorter-variant tie-break
            # then picks [K/DA] anyway.) Only when the board gives no context
            # (single unit on board) do we fall back to the other comp units.
            # v1.3.1 r3: the context is a frequency Counter, not a set —
            # contributing_traits breaks variant ties by how many other
            # units carry each trait (True Damage ×4 vs K/DA ×1 on a True
            # Damage Yasuo comp picks Akali's True Damage variant; a set
            # tied 1–1 and the shorter variant [K/DA] won).
            ctx: Counter[str] = Counter()
            for w in board or []:
                if isinstance(w, dict) and w.get("name") and w["name"] != u["name"]:
                    ctx.update(self.store.unit_en_to_traits.get(w["name"], []))
            if not ctx and comp:
                for w in comp.units_en:
                    if w != u["name"]:
                        ctx.update(self.store.unit_en_to_traits.get(w, []))
            for t in self.store.contributing_traits(u["name"], ctx or None):
                counts[t] += 1
            for it in u.get("items") or []:
                if isinstance(it, str) and it.endswith(" Emblem"):
                    counts[it[: -len(" Emblem")]] += 1
        return dict(counts)

    def _sell_value(self, unit: dict[str, Any]) -> int:
        """Gold from selling a bench unit (TFT sell prices): 1★ = cost,
        2★ = 3×cost − 1, 3★ = 9×cost − 1. Unknown cost -> 0."""
        cost = self.store.unit_en_to_cost.get(unit.get("name", ""), 0) or 0
        if cost <= 0:
            return 0
        stars = _coerce_int(unit.get("stars"), 1) or 1
        if stars >= 3:
            return 9 * cost - 1
        if stars == 2:
            return 3 * cost - 1
        return cost

    def _check_roll_observation(self, state: dict[str, Any], warnings: list[str]) -> None:
        """Cross-check a previously advised roll (v1.3.1, Q10, log-only):
        if the last advice was a roll and the player now shows gold exactly
        2g lower AND a different shop, a real roll probably happened. This
        never changes the suggestion-count cap — it is only a note, because
        gold can also drop 2g by buying a 2-cost unit (shop change alone is
        not proof either; both signals together are the cross-check)."""
        obs = self._roll_observation
        self._roll_observation = None
        if not obs:
            return
        gold_now = state.get("gold")
        shop_now = {s["name"] for s in state.get("shop", [])}
        if (
            isinstance(gold_now, int)
            and gold_now == obs["gold"] - 2
            and shop_now
            and shop_now != obs["shop"]
        ):
            warnings.append(
                "Đã thấy vàng -2g và shop đổi sau gợi ý roll — có thể bạn đã "
                "roll thật (chỉ để đối chiếu, cap roll không đổi)."
            )

    def _remember_roll_observation(self, plan: dict[str, Any], state: dict[str, Any]) -> None:
        if plan.get("action") == "roll":
            self._roll_observation = {
                "gold": state.get("gold") or 0,
                "shop": {s["name"] for s in state.get("shop", [])},
            }

    def render_plan_prompt(self, state: dict[str, Any], comp: MetaComp | None) -> str:
        # Defensive: render_plan_prompt is also called directly (tests, LLM
        # debugging) — normalise here too so a partial state never raises.
        state = _normalise_state(state)
        lines = [PLAN_INSTRUCTION]
        xp_txt = f" (XP {state['xp']}/{state['xp_max']})" if state.get("xp") is not None else ""
        hp_txt = state["hp"] if state.get("hp") is not None else "?"
        lines.append(
            f"Vòng {state.get('stage', '?')}. Level {state.get('level', 1)}{xp_txt}, vàng {state.get('gold', 0)}, "
            f"máu {hp_txt}, ra sân tối đa {state.get('board_max', state.get('level', 1))}."
        )
        if comp:
            lines.append(f"Đội meta: {comp.name} ({', '.join(comp.units_en)}).")

        def fmt_u(u: dict[str, Any]) -> str:
            s = f"{u.get('name', '?')} {u.get('stars', 1)}★"
            if u.get("items"):
                s += " [" + ", ".join(u["items"]) + "]"
            return s

        board = state.get("board", [])
        bench = state.get("bench", [])
        waiting = state.get("waiting_items", [])
        shop = state.get("shop", [])

        lines.append("Trên sàn: " + (", ".join(fmt_u(u) for u in board) + "." if board else "trống."))
        lines.append("Hàng chờ: " + (", ".join(fmt_u(u) for u in bench) + "." if bench else "trống."))
        lines.append("Đồ chờ: " + (", ".join(waiting) + "." if waiting else "không có."))
        shop_txt = ", ".join(
            (f"{s.get('name', '?')} {s['cost']}v" if s.get("cost") is not None else s.get("name", "?"))
            # v1.4 annotations: Akali variant decided by template (OCR
            # cannot tell them apart) and grayed slot (secondary signal —
            # the exact gold<cost check stays primary in the fallback).
            + (f" [{s['variant']}]" if s.get("variant") else "")
            + (" (ô xám)" if s.get("grayed") else "")
            for s in shop
        )
        lines.append("Shop: " + (shop_txt + "." if shop_txt else "trống."))
        traits = self.compute_traits(board, comp)
        if not traits and isinstance(state.get("active_traits"), dict):
            traits = {
                str(k): int(v)
                for k, v in state["active_traits"].items()
                if isinstance(k, str)
                and isinstance(v, (int, float))
                and not isinstance(v, bool)
                and int(v) > 0
            }
        trait_txt = ", ".join(f"{t} {c}" for t, c in sorted(traits.items(), key=lambda kv: (-kv[1], kv[0])))
        lines.append("Tộc/hệ: " + (trait_txt + "." if trait_txt else "không có."))
        return "\n".join(lines)

    @staticmethod
    def _clean_augment_desc(desc: str) -> str:
        """Strip raw Riot XML/HTML curve placeholders like `<TFTCurveTable .../>`
        from MetaTFT augment descriptions so the LLM sees clean Vietnamese text."""
        txt = str(desc or "").strip()
        if not txt:
            return ""
        txt = re.sub(r"<TFTCurveTable[^>]*/>", "một lượng", txt, flags=re.I)
        txt = re.sub(r"<[^>]+>", " ", txt)
        txt = re.sub(r"\s+", " ", txt).strip()
        return txt

    def render_augment_prompt(
        self, stage: str, augments: list[dict[str, str]], comp: MetaComp | None
    ) -> str:
        comp_txt = f"{comp.name} ({', '.join(comp.units_en)})" if comp else "chưa rõ"
        lines = [f"Vòng {stage}. Đội hình đang theo: {comp_txt}.", "Lõi được chọn:"]
        has_unknown = False
        # v1.3.1 r5 (P2-2): a non-dict slot used to raise AttributeError
        # out of .get — render it as an unread slot, like an
        # apiName-less record.
        augments = augments if isinstance(augments, (list, tuple)) else []
        for i, aug in enumerate(augments, 1):
            if not isinstance(aug, dict):
                has_unknown = True
                lines.append(f"{i}) ? (chưa đọc được — không chọn ô này)")
                continue
            if not aug.get("apiName"):
                # Review round (P2-8): mark the unread slot explicitly — the
                # old prompt rendered it as "N) ?" and still asked for a pick
                # of 1|2|3, so a model could pick the slot nobody read.
                has_unknown = True
                lines.append(f"{i}) ? (chưa đọc được — không chọn ô này)")
                continue
            # Include real MetaTFT S/A/B/C/D tier when available in cache (never fabricated).
            tier_tag = ""
            if hasattr(self.store, "augment_tier_for"):
                t_letter, _ = self.store.augment_tier_for(str(aug.get("apiName") or ""), comp=comp)
                if t_letter:
                    tier_tag = f" [Tier {t_letter}]"
            clean_desc = self._clean_augment_desc(aug.get("desc") or "")
            desc = f": {clean_desc}" if clean_desc else ""
            # v1.3.1 r4 (P2-2): name_en is not guaranteed — an augment
            # record with only apiName used to raise KeyError here.
            # Fall back to the Vietnamese name, then "?" (as overlay.py does).
            aug_name = aug.get("name_en") or aug.get("name_vi") or "?"
            lines.append(f"{i}) {aug_name}{tier_tag}{desc}")
        if has_unknown:
            lines.append('Chọn 1 lõi trong các ô đã đọc được. Nghĩ ngắn rồi trả JSON: {"pick": 1|2|3}')
        else:
            lines.append('Chọn 1 lõi. Nghĩ ngắn rồi trả JSON: {"pick": 1|2|3}')
        return "\n".join(lines)

    @staticmethod
    def _extract_reasoning_full(content: str, reasoning_content: str = "", max_chars: int = 650) -> str:
        """Extract clean full Vietnamese reasoning for the AI Reasoning Log panel."""
        raw = str(reasoning_content or "").strip()
        if not raw and "<think>" in str(content or ""):
            m = re.search(r"<think>(.*?)(?:</think>|$)", str(content), re.S)
            if m:
                raw = m.group(1).strip()
        raw = re.sub(r"<[^>]+>", " ", raw)
        raw = re.sub(r"\s+", " ", raw).strip()
        if len(raw) > max_chars:
            raw = raw[: max_chars - 3].rstrip() + "..."
        return raw

    @staticmethod
    def _extract_reasoning_snippet(content: str, reasoning_content: str = "") -> str:
        """Extract concise Vietnamese reasoning from Qwen3 `reasoning_content` or
        inline `<think>...</think>` without leaking raw tags."""
        raw = HybridTFTCoach._extract_reasoning_full(content, reasoning_content, max_chars=900)
        if len(raw) > 170:
            # Prefer the conclusion sentences at the end where Qwen3 states its pick rationale
            parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", raw) if p.strip()]
            tail = " ".join(parts[-2:]) if len(parts) >= 2 else raw[-167:]
            raw = tail if len(tail) <= 170 else ("..." + tail[-167:].lstrip())
        return raw

    def ask_llm_detailed(
        self,
        prompt: str,
        max_tokens: int = 260,
        temperature: float = 0.2,
        system_prompt: str | None = None,
    ) -> tuple[dict | None, str, str | None]:
        """Ask llama-server and return `(parsed_json, reasoning_snippet, error)`.

        Supports BOTH standard `content` (`<think>...</think>{...}`) AND modern
        llama-server Qwen3 split output (`reasoning_content` + `content`).
        """
        try:
            r = requests.post(
                f"{self.server_url}/v1/chat/completions",
                json={
                    "messages": [
                        {"role": "system", "content": system_prompt or SYSTEM_DECISION},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                },
                timeout=self.timeout,
            )
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]
            content = str(msg.get("content") or "")
            raw_rc = str(msg.get("reasoning_content") or "")
            reasoning = self._extract_reasoning_snippet(content, raw_rc)
            self._last_llm_reasoning_full = self._extract_reasoning_full(content, raw_rc)
            after = content.split("</think>")[-1] if "</think>" in content else content
            m = re.search(r"\{.*\}", after, re.S)
            if m:
                try:
                    return json.loads(m.group(0)), reasoning, None
                except Exception:
                    pass
            # Fallback: look for a JSON object inside full content or reasoning_content
            # (handles cases where Qwen3 hits max_tokens right before emitting content).
            for blob in (content, str(msg.get("reasoning_content") or "")):
                matches = re.findall(r"\{[^{}]*\}", blob, re.S)
                for cand in reversed(matches):
                    try:
                        obj = json.loads(cand)
                        if isinstance(obj, dict):
                            return obj, reasoning, None
                    except Exception:
                        continue
            return None, reasoning, "Không tìm thấy JSON trong phản hồi model"
        except Exception as ex:
            return None, "", str(ex)

    def ask_llm(
        self, prompt: str, max_tokens: int = 260, temperature: float = 0.2,
        system_prompt: str | None = None,
    ) -> tuple[dict | None, str | None]:
        """Ask llama-server for a JSON plan. `system_prompt` overrides the
        default SYSTEM_DECISION — used ONLY by the offline A-B harness
        (ab_test.py) to compare verbatim vs reword; production always sends
        the verbatim trained string (Q1)."""
        parsed, _reason, err = self.ask_llm_detailed(
            prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            system_prompt=system_prompt,
        )
        return parsed, err

    def advise_augment_llm(
        self,
        stage: str,
        augments: list[dict[str, str]],
        comp: MetaComp | None = None,
        top_comps: list[MetaComp] | None = None,
    ) -> dict[str, Any]:
        """On-demand local LLM augment selection (F8 on 2-1/3-2/4-2).

        Uses `render_augment_prompt` with verbatim `SYSTEM_DECISION`, captures
        Qwen3 reasoning, validates `pick` strictly against recognised slots
        (rejecting unread `?` slots in 2/3 partial mode), and merges with
        real MetaTFT `evaluate_augments_v15` metadata.
        """
        t0 = time.perf_counter()
        display = list((augments or [])[:3])
        while len(display) < 3:
            display.append({"apiName": "", "name_en": "?", "name_vi": "?", "desc": ""})
        valid_slots = {
            i for i, a in enumerate(display, 1)
            if isinstance(a, dict) and bool(a.get("apiName"))
        }
        aug_eval = self.evaluate_augments_v15(display, comp=comp, top_comps=top_comps)
        prompt = self.render_augment_prompt(stage, display, comp)
        parsed, reason, err = self.ask_llm_detailed(prompt, max_tokens=360, temperature=0.2)
        llm_ms = round((time.perf_counter() - t0) * 1000.0, 1)

        llm_pick: int | None = None
        warnings: list[str] = []
        if isinstance(parsed, dict):
            raw_p = parsed.get("pick")
            if isinstance(raw_p, str) and raw_p.strip().isdigit():
                raw_p = int(raw_p.strip())
            if isinstance(raw_p, int) and not isinstance(raw_p, bool) and raw_p in valid_slots:
                llm_pick = raw_p
            elif raw_p is not None:
                warnings.append(f"LLM trả ô lõi không hợp lệ ({raw_p}) — giữ kết quả MetaTFT.")
        if llm_pick is None and reason:
            # Rescue pick from clear conclusion arrow in Qwen3 thinking if max_tokens cut JSON
            m_pick = re.search(r"(?:→|->|chọn)\s*(?:lõi|ô)?\s*([123])\b", reason, re.I)
            if m_pick:
                cand_slot = int(m_pick.group(1))
                if cand_slot in valid_slots:
                    llm_pick = cand_slot
                    err = None
        if err and llm_pick is None:
            warnings.append(f"LLM chọn lõi chưa trả JSON ({err}) — giữ tier MetaTFT.")
        if len(valid_slots) == 2:
            warnings.append("Chỉ nhận diện được 2/3 lõi — ô thứ 3 chưa rõ, tự đối chiếu thêm trên màn hình.")

        return {
            "mode": "augment_pick",
            "stage": stage,
            "comp": comp.name if comp else "",
            "comp_avg": comp.avg_place if comp else None,
            "augments": display,
            "pick": llm_pick if llm_pick is not None else aug_eval["pick"],
            "llm_pick": llm_pick,
            "llm_reason": reason,
            "llm_reasoning_full": str(getattr(self, "_last_llm_reasoning_full", "") or reason),
            "llm_online": True,
            "llm_status": "online",
            "llm_ms": llm_ms,
            "latency": {"ocr_ms": 0.0, "llm_ms": llm_ms, "total_ms": llm_ms},
            "augment_tier": aug_eval["tier"],
            "augment_matches": aug_eval["matched_slots"],
            "augment_slot_tiers": aug_eval.get("slot_tiers") or {},
            "augment_tier_author": aug_eval.get("tier_author") or "",
            "prompt": prompt,
            "evidence": self.store.evidence_summary(),
            "warnings": warnings,
        }

    def validate_and_enhance_plan(
        self, plan: dict[str, Any], state: dict[str, Any], comp: MetaComp | None
    ) -> tuple[dict[str, Any], list[str]]:
        """Validate LLM plan against real state and repair invalid items using MetaTFT BiS.

        Port of the prioritized checks from tft-auto-vn state_builder.py
        validate_plan (patterns only, reimplemented): in/out membership,
        carry/front on the board AFTER in/out, board_max, 3-item cap, roll/level
        gold cost, and distinct diagnostics for loose-component / Emblem /
        Radiant / unknown items. Nothing is filtered or coerced silently:
        every drop/coercion emits a warning. Validator and fallback advice
        generator share this one rule set; item crafting stays Counter(recipe).

        v1.3.1 (Q4): the plan is validated as a stepwise simulation in TFT
        order sell -> buy -> out -> in -> items -> front -> action, with a
        running gold balance (sells add their sell value before buys spend
        it), bench overflow checks (9 slots, with combine collapsing
        triples), sell/in conflict resolution, and a cumulative budget check
        (buys + level 4g / roll 2g vs gold + sell income).
        """
        warnings: list[str] = []
        state = _normalise_state(state)
        if not isinstance(plan, dict):
            warnings.append("Plan LLM không phải JSON object — dùng plan rỗng.")
            plan = {}
        clean: dict[str, Any] = {}
        for f in PLAN_FIELDS:
            if f not in plan:
                warnings.append(f"Plan thiếu trường '{f}' — dùng giá trị mặc định.")
                clean[f] = [] if f in ("buy", "sell", "in", "out", "front") else ({} if f == "items" else "")
            else:
                clean[f] = plan[f]
        for f in ("buy", "sell", "in", "out", "front"):
            if not isinstance(clean.get(f), list):
                warnings.append(f"Trường '{f}' không phải danh sách — bỏ qua.")
                clean[f] = []
        # Review round (P1-5): list elements must be strings — an untrusted
        # LLM plan can contain nested lists/ints, which used to raise
        # TypeError out of the set operations below (e.g. set(clean["sell"])
        # with a list element). Drop non-strings with a warning each.
        for f in ("buy", "sell", "in", "out", "front"):
            kept: list[str] = []
            for el in clean[f]:
                if isinstance(el, str):
                    kept.append(el)
                else:
                    warnings.append(
                        f"Trường '{f}' có phần tử không phải chuỗi ({type(el).__name__}) — bỏ qua."
                    )
            clean[f] = kept
        if not isinstance(clean.get("items"), dict):
            warnings.append("Trường 'items' không phải object — bỏ qua.")
            clean["items"] = {}
        else:
            items_clean: dict[str, list[str]] = {}
            for k, v in clean["items"].items():
                if not isinstance(k, str):
                    warnings.append(f"Trường 'items' có key không phải chuỗi ({type(k).__name__}) — bỏ qua.")
                    continue
                if not isinstance(v, list):
                    warnings.append(f"Bỏ đồ cho {k}: danh sách đồ không phải list.")
                    continue
                kept_items = [x for x in v if isinstance(x, str)]
                if len(kept_items) != len(v):
                    warnings.append(f"Bỏ {len(v) - len(kept_items)} đồ không phải chuỗi cho {k}.")
                items_clean[k] = kept_items
            clean["items"] = items_clean
        if not isinstance(clean.get("action"), str):
            clean["action"] = "save"
        if clean.get("action") not in ("save", "level", "roll"):
            warnings.append(f"Action lạ '{clean.get('action')}' — chuyển về save.")
            clean["action"] = "save"
        if not isinstance(clean.get("carry"), str):
            clean["carry"] = ""

        # Shop slots as a MULTISET (review round P1-4): the old `set` never
        # got consumed, so buy ['Galio', 'Galio'] with one Galio in the shop
        # was kept in full and charged twice. Buying the same champion twice
        # IS legal when it occupies two shop slots — the Counter models that.
        shop_counts = Counter(s["name"] for s in state.get("shop", []))
        board_max = state.get("board_max") or 1

        # --- Stepwise simulation (v1.3.1, Q4): the plan is validated step by
        # step in TFT order sell -> buy -> out -> in -> items -> front ->
        # action, and every check reads the UPDATED state (gold after sells
        # and buys, bench after sells/buys/outs, board after outs/ins) — not
        # the static pre-plan state. A plan that overspends its total budget
        # (gold + sell income) is downgraded step by step, never silently
        # accepted.
        sim_gold = state.get("gold") or 0
        sim_board: list[dict[str, Any]] = [dict(u) for u in state.get("board", [])]
        sim_bench: list[dict[str, Any]] = [dict(u) for u in state.get("bench", [])]
        sell_income = 0
        # Waiting components, defined BEFORE the sim steps (review round
        # P2-3): _combine_bench returns excess items here, so the items step
        # below sees them as craftable — in-game they pop to the item bench.
        waiting = Counter(self.store.canonical_item_name(w) for w in state.get("waiting_items", []))

        def _bench_index(units: list[dict[str, Any]], name: str) -> int | None:
            for i, u in enumerate(units):
                if u.get("name") == name:
                    return i
            return None

        def _combine_bench(bench: list[dict[str, Any]], name: str) -> list[str]:
            """Collapse triples of `name` on a bench after a buy (the game
            auto-combines 3x 1* -> 1x 2*, 3x 2* -> 1x 3*). Items on the
            combined copies carry over to the combined unit (cap 3). Only
            the bought name can newly combine — the pre-plan bench already
            reflects the game's own combines. Returns excess item names
            (beyond the 3 the combined unit keeps) so the CALLER can return
            them to the waiting pool only if the buy is accepted — the trial
            bench may still be rejected for overflow, and a rejected trial
            must not leak items into the sim (review round P2-3)."""
            excess_total: list[str] = []
            changed = True
            while changed:
                changed = False
                by_stars: dict[int, list[dict[str, Any]]] = {}
                for u in bench:
                    if u.get("name") == name:
                        by_stars.setdefault(u.get("stars", 1) or 1, []).append(u)
                for stars, copies in by_stars.items():
                    if len(copies) >= 3 and stars < 3:
                        items: list[str] = []
                        for u in copies[:3]:
                            items.extend(u.get("items") or [])
                            bench.remove(u)
                        excess_total.extend(
                            self.store.canonical_item_name(e) for e in items[3:]
                        )
                        bench.append({"name": name, "stars": stars + 1, "items": items[:3]})
                        changed = True
                        break
            return excess_total

        # Conflict (Q4-d): the same unit in both sell and in is
        # contradictory (both act on bench copies) — fielding wins.
        _conflict = set(clean["sell"]) & set(clean["in"])
        for name in sorted(_conflict):
            clean["sell"] = [n for n in clean["sell"] if n != name]
            warnings.append(f"{name} vừa bán vừa vào sân — ưu tiên vào sân, bỏ khỏi bán.")

        # Step 1 — SELL (bench only). Selling funds the rest of the plan.
        valid_sell = []
        for name in clean["sell"]:
            idx = _bench_index(sim_bench, name)
            if idx is None:
                warnings.append(f"Bỏ bán {name}: không có ở hàng chờ.")
                continue
            sold = sim_bench.pop(idx)
            income = self._sell_value(sold)
            sim_gold += income
            sell_income += income
            valid_sell.append(name)
            # v1.3.1 r3 (P2): in-game a sold unit's held items return to
            # the item bench — the old code dropped them from the sim, so a
            # later combine could never use them. Return them to the
            # waiting pool (canonical names) before the items step runs.
            sold_items = [
                self.store.canonical_item_name(it)
                for it in (sold.get("items") or [])
                if isinstance(it, str)
            ]
            if sold_items:
                waiting.update(sold_items)
                warnings.append(
                    f"Bán {name}: {len(sold_items)} đồ ({', '.join(sold_items)}) trả lại đồ chờ."
                )
        clean["sell"] = valid_sell

        # Step 2 — BUY: in shop, known Set 19 shop unit, bench space (with
        # combine), affordable from gold + sell income so far.
        valid_buy: list[str] = []
        for name in clean["buy"]:
            if shop_counts.get(name, 0) <= 0:
                warnings.append(f"Bỏ mua {name}: không có trong shop (hoặc đã mua hết các ô có tướng này).")
                continue
            if not self.store.is_shop_unit(name):
                warnings.append(f"Bỏ mua {name}: không phải tướng Set 19 trong shop.")
                continue
            cost = self.store.unit_en_to_cost.get(name, 0)
            if cost > sim_gold:
                warnings.append(f"Bỏ mua {name}: cần {cost}v, chỉ còn {sim_gold}v.")
                continue
            trial = [dict(u) for u in sim_bench]
            trial.append({"name": name, "stars": 1, "items": []})
            excess = _combine_bench(trial, name)
            if len(trial) > 9:
                warnings.append(
                    f"Bỏ mua {name}: hàng chờ đầy (9 ô) — bán bớt hoặc vào sân trước."
                )
                continue
            if excess:
                # Review round (P2-3): the excess items pop to the item
                # bench in-game — only now (buy accepted) do they join the
                # waiting pool, where the items step can craft with them.
                waiting.update(excess)
                warnings.append(
                    f"Ghép {name}: {len(excess)} đồ thừa ({', '.join(excess)}) trả lại đồ chờ."
                )
            sim_bench = trial
            shop_counts[name] -= 1
            sim_gold -= cost
            valid_buy.append(name)
        clean["buy"] = valid_buy

        # Step 3 — OUT: board -> bench (needs a free bench slot).
        valid_out = []
        for name in clean["out"]:
            idx = _bench_index(sim_board, name)
            if idx is None:
                warnings.append(f"Bỏ ra sân {name}: không có trên bàn.")
                continue
            if len(sim_bench) >= 9:
                warnings.append(f"Bỏ ra sân {name}: hàng chờ đầy (9 ô) — không có chỗ.")
                continue
            sim_bench.append(sim_board.pop(idx))
            valid_out.append(name)
        clean["out"] = valid_out

        # Step 4 — IN: bench (bought units are on the sim bench now, so the
        # old "on bench or just bought" check is the same membership test).
        valid_in = []
        for name in clean["in"]:
            idx = _bench_index(sim_bench, name)
            if idx is None:
                warnings.append(f"Bỏ vào sân {name}: không có ở hàng chờ và không vừa mua.")
                continue
            sim_board.append(sim_bench.pop(idx))
            valid_in.append(name)
        clean["in"] = valid_in

        # Board AFTER in/out (this is the board items/front/carry are checked on).
        board_after = [u["name"] for u in sim_board]
        if len(board_after) > board_max:
            # v1.3.1 r3 (P2): the old warning claimed a unit "was dropped"
            # even when valid_in was empty (board already overfull before
            # the plan) and nothing was dropped. Only claim a drop when one
            # actually happened; otherwise say the board was already overfull.
            n_before = len(board_after)
            dropped: list[str] = []
            while len(board_after) > board_max and valid_in:
                dropped_unit = valid_in.pop()
                board_after.remove(dropped_unit)
                for i in range(len(sim_board) - 1, -1, -1):
                    if sim_board[i]["name"] == dropped_unit:
                        sim_bench.append(sim_board.pop(i))
                        break
                dropped.append(dropped_unit)
            if dropped:
                warnings.append(
                    f"Bàn sau in/out có {n_before} tướng, vượt tối đa {board_max} — "
                    "bỏ bớt tướng vào sân cuối cùng."
                )
                for dropped_unit in dropped:
                    warnings.append(f"Bỏ vào sân {dropped_unit}: bàn đã đủ {board_max} slot.")
            else:
                warnings.append(
                    f"Bàn sau in/out có {n_before} tướng, vượt tối đa {board_max} — "
                    "bàn đã quá tải từ trước, không có tướng nào mới vào sân để bỏ."
                )
        board_after_set = set(board_after)

        carry = clean.get("carry") or ""
        if carry and carry not in board_after_set:
            # P2-4: an invalid carry used to be warned but kept, so the
            # overlay still printed "Carry: <unit not on board>". Clear it
            # (the warning stays); BiS below falls back to the comp's first
            # unit when carry is empty.
            warnings.append(f"Carry {carry} không có trên bàn sau in/out — bỏ carry.")
            clean["carry"] = ""
            carry = ""

        # Front: every front unit must be on the board after in/out; when the
        # matched comp's frontline is known, flag units outside it (soft check).
        valid_front = []
        for name in clean["front"]:
            if name not in board_after_set:
                warnings.append(f"Bỏ hàng trước {name}: không có trên bàn sau in/out.")
                continue
            if comp and comp.frontline and name not in comp.frontline:
                warnings.append(
                    f"{name} không thuộc hàng trước meta của đội "
                    f"(MetaTFT frontline: {', '.join(comp.frontline)})."
                )
            valid_front.append(name)
        clean["front"] = valid_front

        # Step 7 — action gold cost, charged against the simulated gold (buys
        # + sells already applied). This IS the cumulative budget check:
        # total spend (buys + level 4g / roll 2g) vs gold + sell income.
        if clean["action"] == "roll" and sim_gold < 2:
            warnings.append(f"Không roll được: cần 2v, chỉ còn {sim_gold}v — chuyển về save.")
            clean["action"] = "save"
        elif clean["action"] == "level" and sim_gold < 4:
            warnings.append(f"Không lên cấp được: cần 4v, chỉ còn {sim_gold}v — chuyển về save.")
            clean["action"] = "save"
        action_cost = {"roll": 2, "level": 4}.get(clean["action"], 0)
        sim_gold -= action_cost
        # Safety net: the stepwise checks above already enforce the budget,
        # but assert it once explicitly — if this ever fires, the sim has a bug.
        total_spend = sum(self.store.unit_en_to_cost.get(n, 0) for n in clean["buy"]) + action_cost
        budget = (state.get("gold") or 0) + sell_income
        if total_spend > budget:
            warnings.append(
                f"Tổng chi {total_spend}v vượt ngân sách {budget}v (vàng + bán) — kiểm tra lại plan."
            )

        # Step 5 (items) is validated against the board AFTER in/out, from
        # the simulated board — bought units are real dicts now (with their
        # items), not placeholder fallbacks. `waiting` was built before the
        # sim steps (P2-3: combines during buys already returned excess
        # items to it) — do NOT reset it here.
        board_after_map: dict[str, dict[str, Any]] = {}
        for u in sim_board:
            if u["name"] in board_after_map:
                # Review round (P2-6): two copies of one unit on the board
                # (e.g. a 2* duplicate fielded) — merge held items so item
                # validation sees both copies' items instead of only the
                # first copy's.
                existing = board_after_map[u["name"]]
                existing["items"] = list(existing.get("items") or []) + list(u.get("items") or [])
            else:
                board_after_map[u["name"]] = u
        held_by_unit: dict[str, list[str]] = {
            n: [self.store.canonical_item_name(i) for i in (u.get("items") or [])]
            for n, u in board_after_map.items()
        }
        valid_items: dict[str, list[str]] = {}
        for unit, item_list in (clean.get("items") or {}).items():
            if not isinstance(item_list, list):
                warnings.append(f"Bỏ đồ cho {unit}: danh sách đồ không phải list.")
                continue
            if unit not in board_after_map:
                warnings.append(f"Bỏ đồ cho {unit}: tướng không có trên bàn sau in/out.")
                continue
            held = list(held_by_unit.get(unit, []))
            accepted: list[str] = []
            for raw_it in item_list:
                it = self.store.canonical_item_name(raw_it)
                if it in held:
                    warnings.append(f"Bỏ {it} cho {unit}: tướng đã cầm sẵn.")
                    continue
                # v1.3.1 r4 (P1-1): the cap is `len(held) >= 3` — held
                # already includes every accepted item (each accept does
                # held.append + accepted.append), so the old
                # `len(held) + len(accepted) >= 3` double-counted and a
                # bare unit could only ever receive 2 items.
                if len(held) >= 3:
                    warnings.append(f"Bỏ {it} cho {unit}: tướng đã đủ 3 đồ.")
                    continue
                if it in self.store.component_names_en:
                    warnings.append(
                        f"Bỏ {it} cho {unit}: đây là mảnh lẻ, chưa phải đồ hoàn chỉnh — "
                        "chờ đủ cặp mới ghép."
                    )
                    continue
                if it.endswith(" Emblem"):
                    warnings.append(
                        f"Bỏ {it} cho {unit}: Ấn (Emblem) không ghép được từ đồ chờ "
                        "(lấy từ lõi/rương)."
                    )
                    continue
                if it.startswith("Radiant "):
                    warnings.append(
                        f"Bỏ {it} cho {unit}: đồ Radiant không ghép được từ đồ chờ."
                    )
                    continue
                recipe = self.store.recipe_for(it)
                if recipe is None:
                    if it not in self.store.api_to_item_en.values():
                        warnings.append(f"Bỏ {it} cho {unit}: đồ không rõ trong Set 19.")
                    else:
                        warnings.append(
                            f"Bỏ {it} cho {unit}: đồ đã biết nhưng không ghép được "
                            "từ đồ chờ (quest/rương/đặc biệt)."
                        )
                    continue
                need = Counter(recipe)
                if all(waiting[c] >= n for c, n in need.items()):
                    for c, n in need.items():
                        waiting[c] -= n
                    held.append(it)
                    accepted.append(it)
                else:
                    warnings.append(f"Bỏ {it} cho {unit}: thiếu mảnh ({recipe[0]} + {recipe[1]}).")
            if accepted:
                valid_items[unit] = accepted

        # MetaTFT BiS enhancement for carry if waiting components remain
        bis_carry = carry or (comp.units_en[0] if comp and comp.units_en else "")
        if bis_carry and bis_carry in board_after_map and not valid_items.get(bis_carry):
            rem = list(waiting.elements())
            bis = self.store.suggest_craftable_bis(bis_carry, rem, board_after_map[bis_carry].get("items", []))
            if bis:
                valid_items[bis_carry] = bis
                warnings.append(f"MetaTFT BiS gợi ý ghép {', '.join(bis)} cho {bis_carry}.")

        clean["items"] = valid_items
        return clean, warnings

    def advise_round(self, state: dict[str, Any], use_llm: bool = True) -> dict[str, Any]:
        """Generate round advice (LLM + MetaTFT hybrid, or MetaTFT-only fallback).

        Advice order everywhere (advice display order (sell -> buy -> out ->
        in -> items -> front -> action), read-only — never executed). The fallback follows the
        same rule set as the validator: it fields what it buys, gold-checks
        every buy, and only suggests level after the board has settled and at
        least 4g remains (the real level cost) — no arbitrary gold threshold.
        P1-7: comp_details is read from cache only during play (no network
        in the F9 path); details are prefetched at --sync/startup instead.
        """
        state = _normalise_state(state)
        # v1.4 telemetry (log only, never advice — see __init__ note).
        self._record_telemetry(state)
        # Q10: cross-check a previously advised roll against this snapshot
        # (gold -2g + shop changed) — log-only, never changes the cap.
        obs_warnings: list[str] = []
        self._check_roll_observation(state, obs_warnings)
        owned = [u["name"] for u in state.get("board", [])] + [u["name"] for u in state.get("bench", [])]
        comp = self.store.match_best_comp(owned, active_traits=state.get("active_traits"))
        if comp is not None:
            # Best-effort positioning for the fallback's `front` (cache-only;
            # a missing cache just leaves frontline empty).
            self.store.enrich_comp_with_details(comp, allow_network=False)
        prompt = self.render_plan_prompt(state, comp)
        evidence = self.store.evidence_summary()

        if use_llm and self.is_llm_online():
            import time as _time

            self._last_llm_reasoning_full = ""
            _llm_t0 = _time.perf_counter()
            plan, err = self.ask_llm(prompt)
            _llm_ms = round((_time.perf_counter() - _llm_t0) * 1000.0, 3)
            if plan and not err:
                enhanced, warnings = self.validate_and_enhance_plan(plan, state, comp)
                enhanced = self._apply_roll_cap(enhanced, state.get("stage", "?"), warnings)
                warnings.extend(obs_warnings)
                self._remember_roll_observation(enhanced, state)
                _full_r = str(getattr(self, "_last_llm_reasoning_full", "") or "")
                return {
                    "mode": "hybrid_llm",
                    "stage": state.get("stage", "?"),
                    "llm_status": "online",
                    "llm_ms": _llm_ms,
                    "llm_reason": _full_r[:170] if _full_r else "",
                    "llm_reasoning_full": _full_r,
                    "comp": comp.name if comp else "",
                    "comp_avg": comp.avg_place if comp else None,
                    "plan": enhanced,
                    "warnings": warnings,
                    "prompt": prompt,
                    "evidence": evidence,
                    "telemetry": self.telemetry_summary(),
                }

        # MetaTFT-only offline fallback (works even without llama-server!)
        target_set = set(comp.units_en) if comp else set()
        board_names = [u["name"] for u in state.get("board", [])]
        bench_units = state.get("bench", [])
        board_max = state.get("board_max") or 1
        gold_left = state.get("gold") or 0

        # sell first: bench units that are not part of the target comp.
        # Sum sell values per actual bench copy (not next() by name, which
        # miscounted when two copies of different star levels sat on bench).
        sell_units = [u for u in bench_units if u.get("name") not in target_set]
        sell = [u["name"] for u in sell_units]
        for unit in sell_units:
            gold_left += self._sell_value(unit)
        # buy with a gold check on every purchase (same rule as the validator).
        shop_buys: list[str] = []
        for s in state.get("shop", []):
            name = s["name"]
            if name not in target_set or not self.store.is_shop_unit(name):
                continue
            cost = self.store.unit_en_to_cost.get(name, s.get("cost") or 0)
            if cost > gold_left:
                continue
            gold_left -= cost
            shop_buys.append(name)
        # out before in: free a board slot before filling it.
        board_after = list(board_names)
        out: list[str] = []
        inn: list[str] = []
        for name in shop_buys:
            if name in board_after:
                continue
            if len(board_after) >= board_max:
                victim = next((b for b in board_after if b not in target_set), None)
                if victim is None:
                    break
                out.append(victim)
                board_after.remove(victim)
            inn.append(name)
            board_after.append(name)
        # front from comp_details positioning (units actually on the board).
        front = [u for u in (comp.frontline if comp else []) if u in board_after]
        # carry + BiS items for the carry on the settled board.
        carry = ""
        for u in board_after:
            if u in target_set:
                carry = u
                break
        bis_items: dict[str, list[str]] = {}
        if carry:
            board_u = next((u for u in state.get("board", []) if u.get("name") == carry), None)
            bis = self.store.suggest_craftable_bis(
                carry, state.get("waiting_items", []), (board_u or {}).get("items", [])
            )
            if bis:
                bis_items[carry] = bis
        # P2-9: when the board is full, a bought unit that cannot be fielded
        # stays in `buy` with `in: []` — buying-to-bench for a future 2★ is
        # legitimate, but it must be said out loud instead of looking like
        # the "buy without fielding" bug.
        # Review round (P1-3): the fallback used to bypass the validator —
        # its buys ignored bench capacity (9 slots) and combines, so the
        # default MetaTFT-only path (llama-server off) could advise
        # impossible buys. Run the fallback plan through the same validator
        # as LLM plans; the bench-overflow/combine/budget rules now apply.
        # level only after the board has settled and >= 4g remains (the real
        # level cost), and only when the board is full so the extra slot is
        # actually useful; otherwise save for econ.
        action = "level" if (gold_left >= 4 and len(board_after) >= board_max) else "save"
        plan = {
            "action": action,
            "buy": shop_buys,
            "sell": sell,
            "in": inn,
            "out": out,
            "carry": carry,
            "items": bis_items,
            "front": front,
        }
        plan, v_warnings = self.validate_and_enhance_plan(plan, state, comp)
        plan = self._apply_roll_cap(plan, state.get("stage", "?"), v_warnings)
        self._remember_roll_observation(plan, state)
        bench_buys = [n for n in plan["buy"] if n not in plan["in"]]
        # v1.4 grayed cross-check (SECONDARY signal): the primary
        # unaffordable check above is exact (gold + sell income < cost ->
        # not bought). The grayed flag only logs disagreements — e.g. slot
        # looks grayed but gold suffices (suspect rect/metric), or gold is
        # short but the slot does not look grayed (suspect gold OCR).
        for s in state.get("shop", []):
            if "grayed" not in s:
                continue
            cost = self.store.unit_en_to_cost.get(s["name"], s.get("cost") or 0)
            affordable = (state.get("gold") or 0) >= cost
            if s["grayed"] and affordable:
                fallback_warnings_note = (
                    f"Ô {s['name']} trông xám nhưng vàng đủ ({state.get('gold')}v ≥ {cost}v) "
                    "— tín hiệu xám chỉ để đối chiếu, vẫn gợi ý theo vàng OCR."
                )
                obs_warnings.append(fallback_warnings_note)
            elif not s["grayed"] and not affordable and cost > 0:
                obs_warnings.append(
                    f"Ô {s['name']} không xám nhưng vàng OCR ({state.get('gold')}v) "
                    f"< giá {cost}v — có thể OCR vàng sai, kiểm tra lại."
                )
        fallback_warnings = (
            obs_warnings
            + ["llama-server chưa bật: đang dùng gợi ý trực tiếp từ MetaTFT."]
            + v_warnings
        )
        if bench_buys:
            fallback_warnings.append(
                f"Mua {', '.join(bench_buys)} để chờ lên 2★, chưa vào sân (bàn đã đầy)."
            )
        return {
            "mode": "metatft_fallback",
            "llm_status": "offline",
            "comp": comp.name if comp else "",
            "comp_avg": comp.avg_place if comp else None,
            "plan": plan,
            "warnings": fallback_warnings,
            "prompt": prompt,
            "evidence": evidence,
            "telemetry": self.telemetry_summary(),
        }

    # --- v1.5 deterministic hot-path (no LLM, target <0.5s total with OCR) ---

    def advise_v15_fast(
        self,
        state: dict[str, Any],
        comp: MetaComp | None = None,
        pinned: bool = False,
        shop_slots: list[dict[str, Any]] | None = None,
        pivot_warnings: list[str] | None = None,
    ) -> dict[str, Any]:
        """Build a 4-line v1.5 overlay verdict purely from deterministic rules
        and MetaTFT data (NEVER calls llama-server on the hot path).

        Every generated action plan still passes through
        `validate_and_enhance_plan` (Law 4). Shop tags stay strictly faithful
        to observed data (never claims bench pairs or board state not read).
        """
        raw_gold = state.get("gold") if isinstance(state, dict) else None
        raw_hp = state.get("hp") if isinstance(state, dict) else None
        norm_state = _normalise_state(state)
        self._record_telemetry(norm_state)
        owned = [u["name"] for u in norm_state.get("board", [])] + [
            u["name"] for u in norm_state.get("bench", [])
        ]
        if comp is None:
            comp = self.store.match_best_comp(
                owned, active_traits=norm_state.get("active_traits")
            )
        if comp is not None:
            self.store.enrich_comp_with_details(comp, allow_network=False)

        stage = str(norm_state.get("stage") or "?")
        st_num, rd_num = parse_stage_tuple(stage)
        stage2 = is_stage2_phase(stage)
        gold = norm_state.get("gold") or 0
        gold_known = isinstance(raw_gold, int) and not isinstance(raw_gold, bool) and 0 <= raw_gold <= 300
        hp_cand = raw_hp if isinstance(raw_hp, int) and not isinstance(raw_hp, bool) else norm_state.get("hp")
        hp = hp_cand if (isinstance(hp_cand, int) and not isinstance(hp_cand, bool) and 1 <= hp_cand <= 100) else None
        level = norm_state.get("level") or 1
        low_hp = hp is not None and hp <= 35

        tags = evaluate_shop_tags(
            norm_state,
            comp,
            self.store,
            shop_slots=shop_slots,
            gold_known=gold_known,
        )
        shop_read = sum(1 for t in tags if t.get("name"))

        # Run the deterministic shop buys + economy call through the validator
        # (Law 4: no bypass of validate_and_enhance_plan).
        buy_candidates: list[str] = []
        gold_sim = gold
        for t in tags:
            if t["tag"] in ("LÕI", "THUỘC BÀI") and t.get("affordable", True) and t.get("name"):
                c = t.get("cost") or 0
                if not gold_known or c <= gold_sim:
                    buy_candidates.append(t["name"])
                    gold_sim = max(0, gold_sim - c)

        # Single economy call with explicit numeric justification (Spec §4.1 & §4.6).
        econ_call, econ_reason, action_key = _v15_economy_call(
            stage_num=st_num,
            round_num=rd_num,
            level=level,
            gold=gold_sim,
            hp=hp,
            comp=comp,
            has_buys=bool(buy_candidates),
            shop_read=shop_read,
            stage2=stage2,
        )
        draft_plan = {
            "action": action_key,
            "buy": buy_candidates,
            "sell": [],
            "in": [],
            "out": [],
            "carry": "",
            "items": {},
            "front": [],
        }
        validated_plan, v_warnings = self.validate_and_enhance_plan(draft_plan, norm_state, comp)
        validated_plan = self._apply_roll_cap(validated_plan, stage, v_warnings)
        # If roll cap downgraded a roll to save, reflect it honestly in Line 1.
        if action_key == "roll" and validated_plan.get("action") == "save":
            econ_call = "GIỮ VÀNG"
            econ_reason = "đã chạm giới hạn 3 roll/vòng"

        # Line 1: concise data-backed verdict, neutral wording (Spec §4.1 & §4.6, Wave 1.4).
        hp_txt = f"{hp} máu" if hp is not None else "? máu"
        gold_txt = f"{gold} vàng" if gold_known else "(? vàng)"
        buy_slots = [
            str(t["slot"])
            for t in tags
            if t["tag"] in ("LÕI", "THUỘC BÀI") and (not gold_known or t.get("affordable", False))
        ]
        unaffordable_slots = [
            str(t["slot"])
            for t in tags
            if gold_known and t["tag"] in ("LÕI", "THUỘC BÀI") and not t.get("affordable", False)
        ]
        if is_carousel_stage(stage) and shop_read == 0:
            line1 = f"{stage} · {gold_txt} · {hp_txt} → Vòng đi chợ (ưu tiên mảnh đồ carry)"
        elif not gold_known:
            # Wave 1.4: when gold is unread/unknown, NEVER affirmatively tell
            # the player "bắt ô ..." as if affordability were verified.
            hp_part = f"MÁU THẤP {hp}" if low_hp else hp_txt
            if buy_slots:
                line1 = (
                    f"{stage} · {gold_txt} · {hp_part} → "
                    f"có bài ở ô {','.join(buy_slots)} (kiểm tra vàng trước khi mua)"
                )
            elif shop_read == 0:
                line1 = f"{stage} · {gold_txt} · {hp_part} → chưa thấy shop (? vàng)"
            else:
                line1 = f"{stage} · {gold_txt} · {hp_part} → Shop không có bài (? vàng)"
        elif low_hp:
            if buy_slots:
                line1 = (
                    f"{stage} · {gold_txt} · MÁU THẤP {hp} → "
                    f"bắt ô {','.join(buy_slots)}, {econ_call} ({econ_reason})"
                )
            elif unaffordable_slots:
                line1 = (
                    f"{stage} · {gold_txt} · MÁU THẤP {hp} → "
                    f"có bài ở ô {','.join(unaffordable_slots)} (thiếu vàng — cân nhắc bán ghế/khóa shop)"
                )
            else:
                line1 = f"{stage} · {gold_txt} · MÁU THẤP {hp} → {econ_call} ({econ_reason})"
        elif buy_slots:
            line1 = (
                f"{stage} · {gold_txt} · {hp_txt} → "
                f"bắt ô {','.join(buy_slots)}, {econ_call} ({econ_reason})"
            )
        elif unaffordable_slots:
            line1 = (
                f"{stage} · {gold_txt} · {hp_txt} → "
                f"có bài ở ô {','.join(unaffordable_slots)} (thiếu vàng — cân nhắc bán ghế/khóa shop)"
            )
        else:
            # Neutral wording (§4.6): never say "Ổn — giữ vàng" when only shop+HUD is seen.
            if shop_read == 0:
                line1 = f"{stage} · {gold_txt} · {hp_txt} → chưa thấy shop — {econ_call} ({econ_reason})"
            else:
                line1 = f"{stage} · {gold_txt} · {hp_txt} → Shop không có bài — {econ_call} ({econ_reason})"

        # Line 2: 5 shop slot tags + trust stamp (Spec §4.1 & §4.2).
        if is_carousel_stage(stage) and shop_read == 0:
            line2 = "Vòng đi chợ — không có shop (shop đọc 0/5)"
        else:
            slot_parts: list[str] = []
            for t in tags:
                lbl = t["tag"]
                if t.get("pair"):
                    lbl = f"{lbl} ★CẶP"
                if t.get("note"):
                    lbl = f"{lbl} {t['note']}"
                slot_parts.append(f"[{t['slot']} {lbl}]")
            line2 = " ".join(slot_parts) + f" (shop đọc {shop_read}/5)"

        # Line 3: pinned/auto comp + key units or hard-evidence pivot alert.
        pivots = list(pivot_warnings or [])
        if comp is not None:
            pin_lbl = "đã pin" if pinned else "gợi ý"
            key_units = _v15_comp_key_units(comp, self.store)
            key_txt = ", ".join(key_units[:4])
            if pivots:
                if str(pivots[0]).startswith("Ghi chú:"):
                    line3 = f"{comp.name} ({pin_lbl}) · {pivots[0]}"
                else:
                    line3 = f"{comp.name} ({pin_lbl}) · CẢNH BÁO PIVOT: {pivots[0]}"
            else:
                line3 = f"{comp.name} ({pin_lbl}, Avg {comp.avg_place:.2f}) — khung: {key_txt}"
                if stage2:
                    line3 += " · Stage 2: ưu tiên giữ máu"
        else:
            line3 = "Chưa có đội hình MetaTFT — kiểm tra đồng bộ dữ liệu."

        # Line 4: carry + Vietnamese BiS items (Spec §4.1).
        carry_name, bis_vi = _v15_carry_bis_vi(comp, self.store)
        if carry_name and bis_vi:
            line4 = f"{carry_name}: " + " · ".join(bis_vi[:3])
        elif carry_name:
            line4 = f"{carry_name}: chưa có dữ liệu đồ BiS"
        else:
            line4 = "Đồ carry: chưa có dữ liệu MetaTFT"

        return {
            "mode": "v15_fast",
            "stage": stage,
            "state_hash": compute_state_hash(norm_state),
            "comp": comp.name if comp else "",
            "comp_id": comp.cluster_id if comp else "",
            "comp_avg": comp.avg_place if comp else None,
            "pinned": pinned,
            "shop_tags": tags,
            "shop_read": shop_read,
            "low_hp": low_hp,
            "stage2": stage2,
            "econ_call": econ_call,
            "plan": validated_plan,
            "pivot_warnings": pivots,
            "warnings": v_warnings,
            "evidence": self.store.evidence_summary(),
            "lines": [line1, line2, line3, line4],
        }

    def ask_llm_if_fresh(
        self,
        state: dict[str, Any],
        get_current_hash: Callable[[], str] | None = None,
        comp: MetaComp | None = None,
        top_comps: list[MetaComp] | None = None,
    ) -> dict[str, Any]:
        """Explicit on-demand LLM consultation (secondary hotkey F8 / augment
        screen ONLY — never on the hot path).

        Routes augment selection screens (`stage in 2-1/3-2/4-2`, >=2 recognised
        augments, shop hidden) to `advise_augment_llm`, and normal shop rounds
        to `advise_round(use_llm=True)`. Verifies `state_hash` after the LLM
        returns so stale responses are discarded instead of overwriting fresh
        advice (Spec §4.3).
        """
        norm_state = _normalise_state(state)
        raw_augs = state.get("augments") if isinstance(state, dict) else None
        augs_list = list(raw_augs) if isinstance(raw_augs, (list, tuple)) else []
        if augs_list:
            norm_state["augments"] = augs_list
        # Compute start_hash on the raw state (preserving gold=None on augment
        # screens) so it matches V15LiveSession.latest_state_hash() exactly!
        start_hash = compute_state_hash(state if isinstance(state, dict) else norm_state)
        if not self.is_llm_online():
            return {
                "stale": False,
                "online": False,
                "state_hash": start_hash,
                "error": "llama-server chưa bật (127.0.0.1:8080).",
                "advice": None,
            }

        recognised_augs = [a for a in augs_list if isinstance(a, dict) and a.get("apiName")]
        is_augment_screen = (
            norm_state.get("stage") in self.AUGMENT_STAGES
            and len(recognised_augs) >= 2
            and not norm_state.get("shop")
        )
        if is_augment_screen:
            use_comp = comp or self.store.match_best_comp(
                [], active_traits=norm_state.get("active_traits")
            )
            adv = self.advise_augment_llm(
                str(norm_state.get("stage")),
                augs_list,
                comp=use_comp,
                top_comps=top_comps,
            )
        else:
            adv = self.advise_round(norm_state, use_llm=True)

        if get_current_hash is not None:
            try:
                now_hash = get_current_hash()
            except Exception:
                now_hash = start_hash
            if now_hash and now_hash != start_hash:
                return {
                    "stale": True,
                    "online": True,
                    "state_hash": start_hash,
                    "current_hash": now_hash,
                    "error": "Trạng thái shop/vòng đã đổi trong lúc LLM suy luận — đã hủy kết quả cũ.",
                    "advice": None,
                }
        return {
            "stale": False,
            "online": True,
            "state_hash": start_hash,
            "error": None,
            "advice": adv,
        }


def parse_stage_tuple(stage: str | None) -> tuple[int | None, int | None]:
    """Parse '3-2' into (3, 2); returns (None, None) when invalid."""
    if not isinstance(stage, str):
        return None, None
    m = re.match(r"^\s*([1-9])\s*-\s*([1-9])\s*$", stage)
    if not m:
        return None, None
    return int(m.group(1)), int(m.group(2))


def is_stage2_phase(stage: str | None) -> bool:
    """True for early game Stage 1-2 through 3-1 (Spec §4.2 + live-match fix:
    soften BỎ to GIỮ MÁU? so early PvE/Stage 2 pairs are not harshly dismissed)."""
    st, rd = parse_stage_tuple(stage)
    if st is None or rd is None:
        return False
    return (st == 1 and rd >= 2) or (st == 2 and 1 <= rd <= 7) or (st == 3 and rd == 1)


def is_carousel_stage(stage: str | None) -> bool:
    """True for carousel rounds (1-1, 2-4, 3-4, 4-4, 5-4, 6-4)."""
    st, rd = parse_stage_tuple(stage)
    if st is None or rd is None:
        return False
    return (st == 1 and rd == 1) or (st >= 2 and rd == 4)


def compute_state_hash(state: dict[str, Any]) -> str:
    """Deterministic short hash of (stage, level, gold, shop, augments) used
    to invalidate stale on-demand LLM results (Spec §4.3)."""
    import hashlib

    s = state if isinstance(state, dict) else {}
    shop_names = [
        str(x.get("name", ""))
        for x in (s.get("shop") or [])
        if isinstance(x, dict)
    ]
    aug_apis = [
        str(x.get("apiName", ""))
        for x in (s.get("augments") or [])
        if isinstance(x, dict) and x.get("apiName")
    ]
    payload = json.dumps(
        {
            "stage": s.get("stage"),
            "level": s.get("level"),
            "gold": s.get("gold"),
            "shop": shop_names,
            "augments": aug_apis,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def _v15_comp_core_set(comp: MetaComp | None, store: MetaTFTStore) -> set[str]:
    """Identify core carry + main tank units of `comp` from real MetaTFT data."""
    if comp is None:
        return set()
    core: set[str] = set()
    # Top 2 build carries (real MetaTFT builds data)
    for u in (comp.carry_units or [])[:2]:
        core.add(u)
    # Main frontline tank(s) from comp_details
    for u in (comp.frontline or [])[:2]:
        if len(core) < 3:
            core.add(u)
    # Fallback when builds/frontline absent: highest-cost comp units
    if not core and comp.units_en:
        by_cost = sorted(
            comp.units_en,
            key=lambda u: (-store.unit_en_to_cost.get(u, 0), u),
        )
        core.update(by_cost[:2])
    return core


def _v15_comp_key_units(comp: MetaComp, store: MetaTFTStore) -> list[str]:
    """Ordered key units of a comp (carries first, then highest-cost units)."""
    ordered: list[str] = []
    for u in list(comp.carry_units or []) + sorted(
        comp.units_en, key=lambda x: (-store.unit_en_to_cost.get(x, 0), x)
    ):
        if u and u not in ordered:
            ordered.append(u)
    return ordered


def _v15_carry_bis_vi(comp: MetaComp | None, store: MetaTFTStore) -> tuple[str, list[str]]:
    """Pick primary carry + up to 3 Vietnamese BiS item names from MetaTFT."""
    if comp is None:
        return "", []
    carry = ""
    items_en: list[str] = []
    for u in (comp.carry_units or []):
        if comp.carry_items.get(u):
            carry = u
            items_en = list(comp.carry_items[u])[:3]
            break
    if not carry:
        key_units = _v15_comp_key_units(comp, store)
        for u in key_units:
            bis = store.unit_bis_items.get(u)
            if bis:
                carry = u
                items_en = list(bis)[:3]
                break
        if not carry and key_units:
            carry = key_units[0]
    items_vi = [store.item_name_vi(it) for it in items_en]
    return carry, items_vi


def evaluate_shop_tags(
    state: dict[str, Any],
    comp: MetaComp | None,
    store: MetaTFTStore,
    shop_slots: list[dict[str, Any]] | None = None,
    gold_known: bool = True,
) -> list[dict[str, Any]]:
    """Assign truthful role tags (LÕI / THUỘC BÀI / BỎ / GIỮ MÁU?) to all 5
    shop slots purely from observed shop + active_traits + MetaTFT comp.

    Never claims bench pairs or board state not actually observed.
    `★CẶP` is attached ONLY when >= 2 copies of the same champion appear in
    the current shop frame.
    """
    gold = state.get("gold") if isinstance(state.get("gold"), int) else 0
    stage = state.get("stage")
    stage2 = is_stage2_phase(stage)
    active_traits = state.get("active_traits") if isinstance(state.get("active_traits"), dict) else {}

    # Map slot index (0..4) -> shop entry
    slot_map: dict[int, dict[str, Any]] = {}
    for idx, entry in enumerate(state.get("shop") or []):
        if not isinstance(entry, dict) or not entry.get("name"):
            continue
        s_idx = entry.get("slot")
        if isinstance(s_idx, int) and 0 <= s_idx <= 4 and s_idx not in slot_map:
            slot_map[s_idx] = entry
        else:
            for free_i in range(5):
                if free_i not in slot_map:
                    slot_map[free_i] = entry
                    break
    if shop_slots:
        for sl in shop_slots:
            if not isinstance(sl, dict):
                continue
            s_idx = sl.get("slot")
            if isinstance(s_idx, int) and 0 <= s_idx <= 4 and s_idx not in slot_map and sl.get("name"):
                if store.is_shop_unit(sl["name"]):
                    slot_map[s_idx] = sl

    shop_name_counts = Counter(
        e["name"] for e in slot_map.values() if isinstance(e.get("name"), str)
    )
    comp_units = set(comp.units_en) if comp else set()
    core_units = _v15_comp_core_set(comp, store)
    comp_traits = set(store.comp_trait_counts(comp).keys()) if comp else set()

    results: list[dict[str, Any]] = []
    for i in range(5):
        entry = slot_map.get(i)
        if not entry or not entry.get("name"):
            results.append({
                "slot": i + 1,
                "name": None,
                "cost": None,
                "tag": "—",
                "pair": False,
                "affordable": False,
                "note": "",
            })
            continue
        name = str(entry["name"])
        cost = store.unit_en_to_cost.get(name, entry.get("cost") or 0)
        affordable = (gold >= cost) if gold_known else False
        in_shop_pair = shop_name_counts[name] >= 2
        note = ""
        if name in core_units:
            if (not gold_known) or affordable:
                tag = "LÕI"
            else:
                tag = "THUỘC BÀI"
                note = f"(thiếu {cost - gold}v)"
        elif name in comp_units:
            tag = "THUỘC BÀI"
            # Note an unactivated comp trait only if left Trait Panel does not
            # already show >=2 on that trait (truthful to observed traits).
            # Wave 1.4: show BOTH +Hệ AND (thiếu Xv) when both apply (not elif).
            u_traits = store.unit_en_to_traits.get(name, [])
            missing_tr = [
                tr for tr in u_traits
                if tr in comp_traits and int(active_traits.get(tr, 0)) < 2
            ]
            notes: list[str] = []
            if missing_tr:
                notes.append(f"+{store.trait_name_vi(missing_tr[0])}")
            if gold_known and not affordable:
                notes.append(f"(thiếu {cost - gold}v)")
            note = " ".join(notes)
        else:
            # Spec §4.2: soften BỎ on Stage 2 (2-1..3-1) so early HP-saving
            # units are not harshly dismissed before a late-game comp forms.
            tag = "GIỮ MÁU?" if stage2 else "BỎ"

        results.append({
            "slot": i + 1,
            "name": name,
            "cost": cost,
            "tag": tag,
            "pair": in_shop_pair,
            "affordable": affordable,
            "note": note,
        })
    return results


def _v15_economy_call(
    stage_num: int | None,
    round_num: int | None,
    level: int,
    gold: int,
    hp: int | None,
    comp: MetaComp | None,
    has_buys: bool,
    shop_read: int,
    stage2: bool,
) -> tuple[str, str, str]:
    """Return (call_label, short_numeric_reason, plan_action_key) for Line 1.

    Strictly single economy call (`GIỮ VÀNG` / `LÊN CẤP` / `ROLL` / `ỔN ĐỊNH`)
    backed by concrete stage/gold/HP thresholds. Disables passive save when
    HP <= 35 (Spec §4.6).
    """
    levelling = (comp.levelling if comp else "") or ""
    # 1) Critical low HP (<= 35): disable quiet save mode immediately.
    if hp is not None and hp <= 35:
        if gold >= 2:
            return "ROLL", f"máu {hp} ≤ 35, ưu tiên giữ top 4", "roll"
        return "ỔN ĐỊNH", f"máu {hp} ≤ 35, hết vàng roll", "save"

    # 2) Stage 4-2+ on Fast 8/9 or standard lvl < 8 with excess gold -> level.
    if stage_num is not None and stage_num >= 4:
        if "Fast 8" in levelling and level < 8 and gold >= 34:
            return "LÊN CẤP", f"bài {levelling}, cấp {level} dư {gold}v", "level"
        if "Fast 9" in levelling and level < 9 and gold >= 54:
            return "LÊN CẤP", f"bài {levelling}, cấp {level} dư {gold}v", "level"
        if level >= 8 and gold >= 32 and not has_buys:
            return "ROLL", f"cấp {level}, {gold}v tìm khung chính", "roll"

    # 3) Slow-roll comps (lvl 5 / lvl 6 / lvl 7) at target level with > 50g.
    if levelling in ("lvl 5", "lvl 6", "lvl 7"):
        target_lv = int(levelling.split()[-1])
        if level == target_lv and gold >= 52:
            return "ROLL", f"slow-roll cấp {target_lv} trên mốc 50v", "roll"

    # 4) Stage 2 (2-1..3-1): protect HP + build interest cleanly.
    if stage2:
        if stage_num == 2 and round_num in (1, 2) and level < 4 and gold >= 4:
            return "LÊN CẤP", f"2-{round_num} lên cấp 4 giữ chuỗi/máu", "level"
        if stage_num == 2 and round_num == 5 and level < 5 and gold >= 8:
            return "LÊN CẤP", "2-5 lên cấp 5 giữ máu", "level"
        next_int = min(50, ((gold // 10) + 1) * 10)
        if gold >= 50:
            return "GIỮ VÀNG", "đạt mốc lãi tối đa 50v", "save"
        return "GIỮ VÀNG", f"tích lên mốc {next_int}v", "save"

    # 5) Stage 3+ general economy thresholds.
    if stage_num == 3 and round_num == 2 and level < 6 and gold >= 12:
        return "LÊN CẤP", "3-2 mốc chuẩn lên cấp 6", "level"
    if gold >= 54 and level < 8:
        return "LÊN CẤP", f"dư {gold - 50}v trên mốc lãi 50v", "level"
    if gold >= 50:
        return "GIỮ VÀNG", "giữ mốc lãi 50v", "save"
    next_int = min(50, ((gold // 10) + 1) * 10)
    return "GIỮ VÀNG", f"tích lên mốc {next_int}v", "save"


def evaluate_pivot_warnings(
    state: dict[str, Any],
    comp: MetaComp | None,
    store: MetaTFTStore,
) -> list[str]:
    """Emit pivot warnings ONLY when backed by hard observed evidence (Spec §4.5):

    1. Stage 4-1+ and left Trait Panel shows a core trait of `comp` at 0 or
       missing >= 2 from its comp count (when observed traits are non-empty).
    2. Stage 4-2+, HP <= 30, and `comp` is Fast 8/9 while level < 8 and gold < 30.
    3. Stage 3-2+ and a pinned comp requires an Emblem, while the emblem's
       associated trait has not been activated/reached in observed traits.
    """
    if comp is None or not isinstance(state, dict):
        return []
    st, rd = parse_stage_tuple(state.get("stage"))
    if st is None or rd is None:
        return []
    warnings: list[str] = []
    active_traits = state.get("active_traits") if isinstance(state.get("active_traits"), dict) else {}
    norm_active: dict[str, int] = {}
    for k, v in active_traits.items():
        if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool) and int(v) > 0:
            canon = store.canonical_trait_name(k)
            norm_active[canon] = max(norm_active.get(canon, 0), int(v))

    hp_raw = state.get("hp")
    hp = hp_raw if (isinstance(hp_raw, int) and not isinstance(hp_raw, bool) and 1 <= hp_raw <= 100) else None
    level = state.get("level") or 1
    gold = state.get("gold") if isinstance(state.get("gold"), int) else 0

    # Condition 2: HP <= 30 at 4-2+ on Fast 8/9 without enough level/gold.
    if (
        ((st == 4 and rd >= 2) or st >= 5)
        and hp is not None
        and hp <= 30
        and any(tag in (comp.levelling or "") for tag in ("Fast 8", "Fast 9"))
        and level < 8
        and gold < 30
    ):
        warnings.append(
            f"HP {hp} ≤ 30, bài {comp.levelling} thiếu cấp/vàng ({level}/{gold}v) — ưu tiên giữ top 4"
        )

    # Condition 1: Stage 4-1+ and a core trait is 0 or missing >= 2 vs comp count.
    if st >= 4 and norm_active and comp.core_traits:
        comp_tc = store.comp_trait_counts(comp)
        for tr in comp.core_traits:
            need = comp_tc.get(tr, 0)
            obs = norm_active.get(tr, 0)
            if need >= 2 and (obs == 0 or (need - obs) >= 2):
                warnings.append(
                    f"4-1+ thiếu hệ chính {store.trait_name_vi(tr)} ({obs}/{need}) — cân nhắc xoay bài"
                )
                break

    # Condition 3 (Wave 2.4): Emblem requirement timing.
    # - Stage 3-2..4-2: soft reminder ONLY ("cần Ấn ... ở 4-2") — 4-2 augment can
    #   still offer the Emblem, so emitting a pivot-out warning early causes false
    #   unpins.
    # - After 4-2 (4-3+ / Stage 5+): real pivot warning if observed trait count is
    #   still below the comp's own MetaTFT trait count `comp_tc.get(tr_guess, 0)`
    #   (no arbitrary `max(3, ...)` floor).
    if ((st == 3 and rd >= 2) or st >= 4) and comp.required_emblems and norm_active:
        comp_tc = store.comp_trait_counts(comp)
        emb = comp.required_emblems[0]
        # Match emblem name (e.g. "Pentakill Emblem") to its trait.
        tr_guess = store.resolve_trait_name(emb.replace("Emblem", "").strip(), cutoff=0.70)
        if tr_guess:
            need = comp_tc.get(tr_guess, 0)
            obs = norm_active.get(tr_guess, 0)
            if need >= 1 and obs < need:
                emb_vi = store.item_name_vi(emb)
                tr_vi = store.trait_name_vi(tr_guess)
                if (st == 4 and rd >= 3) or st >= 5:
                    warnings.append(
                        f"Sau 4-2 chưa đủ {emb_vi} (hệ {tr_vi} mới {obs}/{need}) — cân nhắc bỏ pin"
                    )
                else:
                    warnings.append(
                        f"Ghi chú: cần {emb_vi} ở 4-2 (hệ {tr_vi} hiện {obs}/{need})"
                    )
    return warnings


class CompPinManager:
    """Quick Top-3 comp recommender + 1-key pin/cycle manager (Spec §4.5).

    Hides conditional (Emblem / Hero Augment) comps from automatic Top-3
    proposals by default so the player always gets playable lines.
    Cycling order on F7: auto -> pin #1 -> pin #2 -> pin #3 -> auto.
    """

    def __init__(self, store: MetaTFTStore, hide_conditional: bool = True):
        self.store = store
        self.hide_conditional = hide_conditional
        self.top3: list[MetaComp] = []
        self.pinned_id: str | None = None
        self._pin_slot: int = 0  # 0 = auto, 1..len(top3) = pinned index

    def update_candidates(
        self,
        owned_units_en: list[str] | None = None,
        active_traits: dict[str, int] | None = None,
    ) -> list[MetaComp]:
        self.top3 = self.store.match_top_comps(
            owned_units_en or [],
            active_traits=active_traits,
            limit=3,
            hide_conditional=self.hide_conditional,
        )
        return list(self.top3)

    def active_comp(self) -> tuple[MetaComp | None, bool]:
        if self.pinned_id:
            for c in self.store.comps:
                if c.cluster_id == self.pinned_id:
                    return c, True
            self.pinned_id = None
            self._pin_slot = 0
        if not self.top3:
            self.update_candidates()
        return (self.top3[0], False) if self.top3 else (None, False)

    def pin_comp_id(self, cluster_id: str | None) -> tuple[MetaComp | None, bool]:
        self.pinned_id = cluster_id
        self._pin_slot = 0
        if cluster_id:
            for idx, c in enumerate(self.top3, 1):
                if c.cluster_id == cluster_id:
                    self._pin_slot = idx
                    break
        return self.active_comp()

    def cycle_pin(self) -> tuple[MetaComp | None, bool, str]:
        """Cycle auto -> pin #1 -> pin #2 -> pin #3 -> auto.

        Returns `(comp, is_pinned, status_summary)` including the 2 alternative
        options with 'khi nào nên chọn' hints (Spec §4.5).
        """
        if not self.top3:
            self.update_candidates()
        if not self.top3:
            return None, False, "Chưa có dữ liệu đội hình MetaTFT."
        self._pin_slot = (self._pin_slot + 1) % (len(self.top3) + 1)
        if self._pin_slot == 0:
            self.pinned_id = None
            comp = self.top3[0]
            alts = [
                f"{c.name} ({self.store.when_to_pick_hint(c)})"
                for c in self.top3[1:3]
            ]
            alt_txt = f" | Khác: {' ; '.join(alts)}" if alts else ""
            return comp, False, f"Mở khóa pin (tự động: {comp.name}){alt_txt}"
        comp = self.top3[self._pin_slot - 1]
        self.pinned_id = comp.cluster_id
        alts = [
            f"{c.name} ({self.store.when_to_pick_hint(c)})"
            for i, c in enumerate(self.top3, 1)
            if i != self._pin_slot
        ][:2]
        alt_txt = f" | Hướng phụ: {' ; '.join(alts)}" if alts else ""
        return comp, True, f"Đã pin #{self._pin_slot}: {comp.name}{alt_txt}"
