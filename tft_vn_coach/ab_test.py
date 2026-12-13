"""Offline A-B harness: verbatim trained SYSTEM_DECISION vs the v1.2/v1.3 reword.

v1.3.1 (Q1): Gemini's review argued the reword was never tested against the
trained weights, so SYSTEM_DECISION was restored verbatim. This harness
measures the difference on the REAL model — it needs llama-server running
locally with tft-qwen3-0.6b-q8_0.gguf. Run on the PC:

    python -m tft_vn_coach.ab_test --server http://127.0.0.1:8080

Metrics per variant (over the fixed seed states in ab_seed_states.json):
  - json_valid_rate: fraction of states where the model returned a plan with
    a LEGAL RAW SHAPE (action in save/level/roll, list/dict fields with the
    right types) — scored before the validator, which coerces anything.
  - fallback_rate: fraction where ask_llm returned no plan at all.
  - mean_warnings: average validator warnings per accepted plan.
  - action distribution (save/level/roll).
Agreement between variants (same state, both plans valid):
  - action / carry / buy-set / items agreement rates.

The harness never changes the coach's behaviour — it only calls ask_llm
with an explicit system_prompt override (production always sends the
verbatim string). No auto-click / memory / game code anywhere.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .coach import REWORD_DECISION, SYSTEM_DECISION, HybridTFTCoach
from .metatft import MetaTFTStore

VARIANTS = ("verbatim", "reword")


def _variant_prompt(variant: str) -> str:
    return SYSTEM_DECISION if variant == "verbatim" else REWORD_DECISION


def _raw_plan_is_valid(plan: dict | None) -> bool:
    """Raw-shape validity of the model's plan, scored BEFORE the validator
    (review round P1-2). The validator coerces any action to save/level/roll
    and fills missing fields, so scoring validity after validation made
    json_valid_rate vacuous (always 1 - fallback_rate, even for a garbage
    plan like {'action': 'banana', 'buy': 'notalist'}). A plan is valid only
    when the action is legal and every list/dict field has the right shape
    with string elements."""
    if not isinstance(plan, dict):
        return False
    if plan.get("action") not in ("save", "level", "roll"):
        return False
    for f in ("buy", "sell", "in", "out", "front"):
        v = plan.get(f)
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            return False
    items = plan.get("items")
    if not isinstance(items, dict):
        return False
    for k, v in items.items():
        if not isinstance(k, str) or not isinstance(v, list):
            return False
        if not all(isinstance(x, str) for x in v):
            return False
    return True


def load_seed_states(path: str | None = None) -> list[dict]:
    """Fixed seed states (60: early/mid/late, roll/save/level contexts).

    The file ships with the build so PC runs are comparable across
    versions; states were generated from live MetaTFT data (seed 19)."""
    if path is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ab_seed_states.json")
    with open(path, encoding="utf-8") as f:
        states = json.load(f)
    if not isinstance(states, list) or not states:
        raise ValueError(f"seed states file invalid: {path}")
    return states


def _build_report(per_variant: dict, plans_by_variant: dict) -> dict:
    """Assemble the A-B report from per-variant stats + collected plans.

    Deep-copied: partial reports handed to on_variant_done must stay frozen
    at the variant they were taken after (the live dicts keep growing).
    """
    # Cross-variant agreement (only states where BOTH produced a plan).
    both = [
        (a, b)
        for a, b in zip(plans_by_variant.get("verbatim", []), plans_by_variant.get("reword", []))
        if a is not None and b is not None
    ]
    agreement: dict[str, float | None] = {"n_both": len(both)}
    if both:
        agreement["action"] = sum(1 for a, b in both if a.get("action") == b.get("action")) / len(both)
        agreement["carry"] = sum(1 for a, b in both if a.get("carry") == b.get("carry")) / len(both)
        agreement["buy_set"] = sum(
            1 for a, b in both if set(a.get("buy", [])) == set(b.get("buy", []))
        ) / len(both)
        agreement["items"] = sum(1 for a, b in both if a.get("items") == b.get("items")) / len(both)
    else:
        agreement.update({"action": None, "carry": None, "buy_set": None, "items": None})
    import copy as _copy

    return {"per_variant": _copy.deepcopy(per_variant), "agreement": dict(agreement)}


def run_ab(coach: HybridTFTCoach, states: list[dict], ask_fn=None, progress=None, limit: int | None = None, on_variant_done=None) -> dict:
    """Run both prompt variants over `states` and compare.

    ask_fn(prompt, system_prompt) -> (plan_dict | None, error | None).
    Defaults to coach.ask_llm (real llama-server). Tests inject a fake.
    progress(variant, done, total) is called after every state (review round
    P2-9: the full run is 120 sequential LLM calls and used to print nothing
    until the end). limit caps the states (quick smoke run).
    """
    if ask_fn is None:
        ask_fn = lambda prompt, system_prompt: coach.ask_llm(prompt, system_prompt=system_prompt)
    if limit is not None:
        states = list(states)[: max(0, limit)]
    per_variant: dict[str, dict] = {}
    plans_by_variant: dict[str, list] = {}
    for variant in VARIANTS:
        sys_prompt = _variant_prompt(variant)
        valid = 0
        fallback = 0
        warnings_total = 0
        actions: dict[str, int] = {}
        plans: list = []
        for i, st in enumerate(states, 1):
            owned = [u["name"] for u in st.get("board", [])] + [u["name"] for u in st.get("bench", [])]
            comp = coach.store.match_best_comp(owned)
            prompt = coach.render_plan_prompt(st, comp)
            plan, err = ask_fn(prompt, sys_prompt)
            if plan is None:
                fallback += 1
                plans.append(None)
                if progress:
                    progress(variant, i, len(states))
                continue
            # Review round (P1-2): score validity on the RAW plan — the
            # validator below coerces anything into save/level/roll.
            if _raw_plan_is_valid(plan):
                valid += 1
            enhanced, warns = coach.validate_and_enhance_plan(plan, st, comp)
            warnings_total += len(warns)
            action = enhanced.get("action")
            actions[action] = actions.get(action, 0) + 1
            plans.append(enhanced)
            if progress:
                progress(variant, i, len(states))
        n = len(states)
        per_variant[variant] = {
            "n": n,
            "json_valid_rate": valid / n if n else 0.0,
            "fallback_rate": fallback / n if n else 0.0,
            "mean_warnings": warnings_total / n if n else 0.0,
            "actions": actions,
        }
        plans_by_variant[variant] = plans
        # Review round (P2-9): incremental save — after each variant the
        # caller can persist a partial report, so Ctrl+C mid-run (or a
        # crash) still leaves the finished variant's numbers on disk.
        if on_variant_done:
            on_variant_done(_build_report(per_variant, plans_by_variant))

    return _build_report(per_variant, plans_by_variant)


def main() -> None:
    ap = argparse.ArgumentParser(description="A-B test: verbatim vs reword SYSTEM_DECISION")
    ap.add_argument("--server", default="http://127.0.0.1:8080", help="llama-server URL (chỉ localhost — host khác bị từ chối trừ khi dùng --allow-remote-server)")
    ap.add_argument("--allow-remote-server", action="store_true", help="Cho phép llama-server ở host không phải localhost (chỉ dùng khi bạn tin host đó)")
    ap.add_argument("--states", default=None, help="seed states JSON (default: bundled 60)")
    ap.add_argument("--out", default=None, help="write report JSON here (ghi dần sau mỗi variant, Ctrl+C vẫn giữ được phần đã xong)")
    ap.add_argument("--limit", type=int, default=None, help="chỉ chạy N states đầu (vd: --limit 10 để thử nhanh)")
    args = ap.parse_args()

    store = MetaTFTStore(
        cache_dir=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "cache"),
        set_num=19,
    )
    try:
        stats = store.sync()
    except Exception as ex:
        print(f"Không tải được dữ liệu MetaTFT ({ex}) — cần cache hoặc mạng.", file=sys.stderr)
        sys.exit(1)
    print(f"[MetaTFT] Patch {stats['patch']} | {stats['comps']} comps")
    coach = HybridTFTCoach(store, server_url=args.server, allow_remote_server=args.allow_remote_server)
    if not coach.is_llm_online():
        print(
            f"llama-server không chạy tại {args.server} — chạy llama-server với "
            "model tft-qwen3-0.6b-q8_0.gguf rồi thử lại (xem README mục 'Chạy llama-server').",
            file=sys.stderr,
        )
        sys.exit(1)
    states = load_seed_states(args.states)
    if args.limit is not None:
        states = states[: max(0, args.limit)]
    total = len(states) * len(VARIANTS)
    done = {"n": 0}

    def progress(variant: str, i: int, n: int) -> None:
        done["n"] += 1
        print(f"[{done['n']}/{total}] {variant}: state {i}/{n}", flush=True)

    def save_partial(report: dict) -> None:
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(report, f, ensure_ascii=False, indent=2)

    print(f"Chạy A-B trên {len(states)} states (verbatim vs reword)...")
    try:
        report = run_ab(coach, states, progress=progress, on_variant_done=save_partial)
    except KeyboardInterrupt:
        print("\nDừng giữa chừng (Ctrl+C) — báo cáo phần đã xong (nếu có) vẫn nằm ở --out.", file=sys.stderr)
        sys.exit(130)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    save_partial(report)
    if args.out:
        print(f"Đã lưu báo cáo: {args.out}")
    print(
        "Đọc kết quả: json_valid_rate cao hơn = model trả JSON hợp lệ hơn; "
        "fallback_rate thấp hơn = ít lần model im lặng hơn; agreement thấp "
        "(<0.5) nghĩa là wording làm đổi hẳn quyết định — giữ bản thắng."
    )


if __name__ == "__main__":
    main()
