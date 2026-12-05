"""Sensitivity sweep: how precision, recall and the UNKNOWN rate degrade as the
share of unseen wording (HELD + TEST paraphrases) grows, and as ASR noise grows.
Everything is measured on freshly generated, seeded data.

    python tools/sensitivity.py [--calls 4000]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from argus import metrics  # noqa: E402
from argus.generator import GenConfig, generate  # noqa: E402
from argus.pipeline import evaluate_calls, load_engine  # noqa: E402
from argus.verdict import finalize  # noqa: E402


def measure(engine, cfg: GenConfig) -> dict:
    calls, labels = generate(cfg)
    vs = {v.call_id: v for v in finalize(evaluate_calls(calls, engine), engine.policy)}
    lab = {l.call_id: l for l in labels}
    intact = [c for c, l in lab.items() if not (l.lossy or l.degraded)]
    cq = metrics.call_quality(vs, lab, intact)
    rq = metrics.rule_quality(vs, lab, engine.policy.rule_ids, intact)
    macro_r = [m["recall"]["rate"] for m in rq.values() if m["support"]]
    macro_p = [m["precision"]["rate"] for m in rq.values() if m["precision"]["n"]]
    fc = metrics.fail_closed_check(vs, lab)
    return {"call_precision": cq["precision"], "call_recall": cq["recall"], "unknown_rate": cq["unknown_rate"],
            "rule_macro_precision": sum(macro_p) / len(macro_p), "rule_macro_recall": sum(macro_r) / len(macro_r),
            "degraded_pass": fc["engine_degraded_pass"] + fc["generator_degraded_pass"]}


def fmt(d: dict) -> str:
    return f"{100 * d['rate']:5.1f}% [{100 * d['lo']:4.1f}, {100 * d['hi']:4.1f}]"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--calls", type=int, default=4000)
    ap.add_argument("--seed", type=int, default=31)
    ap.add_argument("--json", default=str(ROOT / "out" / "sensitivity.json"))
    args = ap.parse_args()
    engine = load_engine()
    out = {"unseen_share": [], "asr_noise": []}
    print(f"{args.calls:,} calls per point, seed {args.seed}; call-level metrics with exact 95% intervals")
    print(f"{'unseen share':>12} | {'call precision':>24} | {'call recall':>24} | {'UNKNOWN rate':>24} | macro P | macro R | degraded PASS")
    for share in (0.0, 0.1, 0.2, 0.4):
        m = measure(engine, GenConfig(n_calls=args.calls, seed=args.seed, unseen_share=share))
        out["unseen_share"].append({"share": share, **m})
        print(f"{share:>12.0%} | {fmt(m['call_precision']):>24} | {fmt(m['call_recall']):>24} | {fmt(m['unknown_rate']):>24} | "
              f"{100 * m['rule_macro_precision']:6.1f}% | {100 * m['rule_macro_recall']:6.1f}% | {m['degraded_pass']}")
    print(f"\n{'ASR noise':>12} | {'call precision':>24} | {'call recall':>24} | {'UNKNOWN rate':>24} | macro P | macro R")
    for noise in (0.0, 0.05, 0.15, 0.3):
        m = measure(engine, GenConfig(n_calls=args.calls, seed=args.seed, unseen_share=0.0, asr_noise=noise))
        out["asr_noise"].append({"noise": noise, **m})
        print(f"{noise:>12.0%} | {fmt(m['call_precision']):>24} | {fmt(m['call_recall']):>24} | {fmt(m['unknown_rate']):>24} | "
              f"{100 * m['rule_macro_precision']:6.1f}% | {100 * m['rule_macro_recall']:6.1f}%")
    Path(args.json).parent.mkdir(parents=True, exist_ok=True)
    Path(args.json).write_text(json.dumps(out, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
