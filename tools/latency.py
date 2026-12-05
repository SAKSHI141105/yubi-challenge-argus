"""Per-call verification latency (p50/p95/p99/max) with a cold and a warm tag
cache, plus uncached tagging cost per utterance.

Caveat printed with the results: synthetic transcripts are built from a few
hundred templates, so a warm cache hits far more often than it would on real
speech. The cold numbers (cache cleared before every call) are the honest
per-call cost; the uncached per-utterance figure is the floor-free tagging cost.

    python tools/latency.py [--calls 5000]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from argus.adapters.formats import records_from_object  # noqa: E402
from argus.evaluate import environment  # noqa: E402
from argus.generator import GenConfig, generate  # noqa: E402
from argus.pipeline import evaluate_records, load_engine  # noqa: E402


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    if not xs:
        return float("nan")
    k = min(len(xs) - 1, max(0, int(round(q / 100 * (len(xs) - 1)))))
    return xs[k]


def summarize(xs_us: list[float]) -> dict:
    return {"p50_us": pct(xs_us, 50), "p95_us": pct(xs_us, 95), "p99_us": pct(xs_us, 99), "max_us": max(xs_us),
            "mean_us": sum(xs_us) / len(xs_us)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--calls", type=int, default=5000)
    ap.add_argument("--json", default=str(ROOT / "out" / "latency.json"))
    args = ap.parse_args()
    engine = load_engine()
    calls, _ = generate(GenConfig(n_calls=args.calls, seed=77))
    recs = [list(records_from_object(c)) for c in calls]

    def time_calls(clear: bool) -> list[float]:
        out = []
        for r in recs:
            if clear:
                engine.tagger.tag.cache_clear()
                engine.tagger.correct.cache_clear()
            t0 = time.perf_counter_ns()
            evaluate_records(r, engine)
            out.append((time.perf_counter_ns() - t0) / 1000)
        return out

    cold = summarize(time_calls(clear=True))
    time_calls(clear=False)  # warm up
    warm = summarize(time_calls(clear=False))
    info = engine.tagger.cache_info()

    texts = sorted({(e["text"], e["speaker"]) for c in calls for e in c["events"] if e["text"]})
    per = []
    for text, sp in texts:
        engine.tagger.correct.cache_clear()
        t0 = time.perf_counter_ns()
        engine.tagger._tag_uncached(text, sp)
        per.append((time.perf_counter_ns() - t0) / 1000)
    unc = summarize(per)
    n_ev = sum(len(c["events"]) for c in calls)
    print(f"{args.calls:,} calls ({n_ev / args.calls:.1f} events/call), single process")
    for name, s in (("cold cache (cleared per call)", cold), ("warm cache", warm)):
        print(f"  per-call latency, {name:<30} p50={s['p50_us']:7.0f}us  p95={s['p95_us']:7.0f}us  "
              f"p99={s['p99_us']:7.0f}us  max={s['max_us']:8.0f}us")
    print(f"  uncached tagging per utterance ({len(texts):,} distinct)  p50={unc['p50_us']:5.1f}us  p95={unc['p95_us']:5.1f}us  "
          f"p99={unc['p99_us']:5.1f}us")
    print(f"  warm cache hit ratio {info.hits / max(1, info.hits + info.misses):.1%} -- inflated by template reuse in synthetic data")
    Path(args.json).parent.mkdir(parents=True, exist_ok=True)
    Path(args.json).write_text(json.dumps({"calls": args.calls, "events_per_call": n_ev / args.calls, "cold": cold,
                                           "warm": warm, "uncached_per_utterance": unc, "distinct_utterances": len(texts),
                                           "environment": environment()}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
