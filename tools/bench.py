"""Throughput benchmark: N generated calls written to disk as JSONL, then read,
parsed, verified and cross-call-finalised, with 1 vs several worker processes.
Every number printed is measured on this machine; nothing is extrapolated
except the clearly labelled headroom ratio.

    python tools/bench.py --calls 100000 [--workers 1,4,8,16] [--repeat 2]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from argus.evaluate import environment  # noqa: E402
from argus.generator import GenConfig, generate  # noqa: E402
from argus.pipeline import evaluate_lines, load_engine  # noqa: E402
from argus.verdict import finalize  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--calls", type=int, default=100_000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--workers", default=None, help="comma list, default 1,4,cpu_count")
    ap.add_argument("--repeat", type=int, default=2, help="runs per worker count; best and all are reported")
    ap.add_argument("--json", default=str(ROOT / "out" / "bench.json"))
    args = ap.parse_args()
    cpus = os.cpu_count() or 1
    workers = sorted({int(w) for w in args.workers.split(",")}) if args.workers else sorted({1, min(4, cpus), cpus})

    t0 = time.perf_counter()
    calls, _ = generate(GenConfig(n_calls=args.calls, seed=args.seed))
    gen_s = time.perf_counter() - t0
    n_events = sum(len(c["events"]) for c in calls)
    data = ROOT / "out" / f"bench_{args.calls}.jsonl"
    data.parent.mkdir(parents=True, exist_ok=True)
    with open(data, "w", encoding="utf-8", newline="\n") as fh:
        for c in calls:
            fh.write(json.dumps(c, ensure_ascii=False) + "\n")
    del calls
    size_mb = data.stat().st_size / 1e6
    engine = load_engine()
    print(f"dataset: {args.calls:,} calls, {n_events:,} events, {size_mb:.1f} MB JSONL (generated in {gen_s:.1f}s)")
    env = environment()
    print("environment: " + ", ".join(f"{k}={v}" for k, v in env.items()))

    rows = []
    for w in workers:
        runs = []
        for _ in range(args.repeat):
            t0 = time.perf_counter()
            with open(data, "r", encoding="utf-8") as fh:
                results = evaluate_lines(fh, engine, workers=w)
            t_eval = time.perf_counter() - t0
            t1 = time.perf_counter()
            verdicts = finalize(results, engine.policy)
            t_fin = time.perf_counter() - t1
            assert len(verdicts) == args.calls
            runs.append((t_eval + t_fin, t_eval, t_fin))
        best = min(runs)
        row = {"workers": w, "wall_s": best[0], "eval_s": best[1], "finalize_s": best[2],
               "calls_per_s": args.calls / best[0], "events_per_s": n_events / best[0],
               "all_wall_s": [round(r[0], 3) for r in runs]}
        rows.append(row)
        print(f"workers={w:<3} wall={best[0]:7.2f}s (eval {best[1]:.2f}s + cross-call {best[2]:.2f}s)  "
              f"{row['calls_per_s']:9,.0f} calls/s  {row['events_per_s']:11,.0f} events/s   runs={row['all_wall_s']}")
    base = rows[0]["wall_s"]
    for r in rows:
        r["speedup_vs_1"] = base / r["wall_s"]
    target = 100_000 / 86_400
    best = max(rows, key=lambda r: r["calls_per_s"])
    print(f"\ntarget load 100,000 calls/day = {target:.2f} calls/s; best measured {best['calls_per_s']:,.0f} calls/s "
          f"=> headroom x{best['calls_per_s'] / target:,.0f} (ratio of two measured/target numbers)")
    out = {"calls": args.calls, "events": n_events, "jsonl_mb": size_mb, "generate_s": gen_s, "environment": env, "rows": rows}
    Path(args.json).write_text(json.dumps(out, indent=1))
    data.unlink()
    return 0


if __name__ == "__main__":
    sys.exit(main())
