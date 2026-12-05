"""Command-line interface.

  argus demo           synthetic labelled data -> full pipeline -> report (one command)
  argus check FILE     evaluate a transcript file (JSONL call objects, flat JSONL events, or CSV)
  argus lint           statically check policy + lexicon, print the compiled rules
  argus explain TEXT   show how the tagger reads one utterance (normalisation, intents)
  argus generate       write a labelled synthetic dataset
  argus verify-audit   verify a hash-chained audit log (exit 1 if tampered)
  argus replay FILE    re-evaluate FILE and prove the audit head hash is reproduced
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from . import __version__


def _utf8_stdout() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _engine(args):
    from .dsl import PolicyError
    from .features import LexiconError
    from .pipeline import load_engine
    try:
        return load_engine(args.policy, args.lexicon)
    except (PolicyError, LexiconError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(2)


def _print_summary(summary: dict, out_dir: Path) -> None:
    st = summary["status"]
    n = st["n_calls"]
    s = st["status"]
    print(f"calls={n:,} events={st['n_events']:,}  FAIL={s.get('FAIL', 0):,}  UNKNOWN={s.get('UNKNOWN', 0):,}  PASS={s.get('PASS', 0):,}")
    if st["integrity"]:
        print(f"integrity flags: {json.dumps(st['integrity'])}")
    q = summary.get("quality")
    if q:
        print("quality by wording slice (call level; precision / recall / unknown):")
        for slc in ("seen", "held", "test"):
            c = q["by_slice"][slc]["calls"]
            fmt = lambda d: "n/a" if d["rate"] is None else f"{100 * d['rate']:.1f}%"
            print(f"  {slc:<5} n={q['slice_sizes'][slc]:<5} P={fmt(c['precision'])}  R={fmt(c['recall'])}  UNK={fmt(c['unknown_rate'])}")
        fc = q["fail_closed"]
        print(f"fail-closed: degraded calls that PASSED = {fc['engine_degraded_pass'] + fc['generator_degraded_pass']} "
              f"(of {fc['engine_degraded']} flagged, {fc['generator_degraded']} generator-degraded)")
    for r in summary["cusum"]["results"]:
        if r["alarm_index"] is not None:
            print(f"CUSUM alarm: {r['rule']} [{r['scope']}] at {100 * r['alarm_position']:.1f}% of stream ({r['alarm_call']})")
    for t in summary["drift"]["tests"]:
        if t["significant"]:
            print(f"drift: {t['rule']} {t['version']} {100 * t['rate']:.2f}% vs {100 * t['rate0']:.2f}% "
                  f"(Fisher p={t['p_value']:.2e}, BH-adj={t['p_adj']:.2e})")
    run = summary.get("run", {})
    if run.get("timings"):
        print("timings: " + "  ".join(f"{k}={v:.2f}s" for k, v in run["timings"].items()))
    print(f"audit head: {run.get('audit_head')}")
    print(f"report: {out_dir / 'report.html'}")


def cmd_demo(args) -> int:
    from .evaluate import demo
    from .generator import GenConfig
    from .report import write
    t0 = time.perf_counter()
    engine = _engine(args)
    cfg = GenConfig(n_calls=args.calls, seed=args.seed, unseen_share=args.unseen_share)
    out = Path(args.out)
    summary = demo(engine, out, cfg)
    write(summary, out / "report.html")
    with open(out / "summary.json", "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, default=str)
    _print_summary(summary, out)
    print(f"total wall time: {time.perf_counter() - t0:.2f}s")
    return 0


def cmd_check(args) -> int:
    from .evaluate import check_file
    from .report import write
    engine = _engine(args)
    out = Path(args.out)
    verdicts, summary = check_file(Path(args.input), engine, out)
    write(summary, out / "report.html")
    with open(out / "summary.json", "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, default=str)
    _print_summary(summary, out)
    if summary["run"]["unattributed_rejects"]:
        print(f"warning: {summary['run']['unattributed_rejects']} input line(s) could not be attributed to any call "
              "and were quarantined", file=sys.stderr)
    return 1 if args.fail_on_violation and any(v.status != "PASS" for v in verdicts) else 0


def cmd_lint(args) -> int:
    engine = _engine(args)
    p = engine.policy
    print(f"policy {p.version}  sha256={p.digest}")
    print(f"lexicon sha256={engine.tagger.lexicon.digest}  intents={len(engine.tagger.lexicon.intents)}  vocab={len(engine.tagger.vocab)}")
    for r in p.rules:
        print(f"  {r.id:<4} {r.kind:<20} {r.severity:<8} {r.title}")
    for w in p.warnings:
        print(f"warning: {w}")
    print("OK: all rules compiled and passed static checks")
    return 0


def cmd_explain(args) -> int:
    from .features import split_clauses
    engine = _engine(args)
    t = engine.tagger
    for clause in split_clauses(args.text):
        fixed = [t.correct(tok) for tok in clause]
        note = "" if fixed == clause else f"   (ASR-corrected: {' '.join(fixed)})"
        print(f"clause: {' '.join(clause)}{note}")
    m = t.matches(args.text, args.speaker)
    print(f"intents for speaker={args.speaker}: {sorted(set(i for i, _ in m)) or 'none'}")
    for intent, phrase in m:
        print(f"  {intent:<22} <- '{phrase}'")
    return 0


def cmd_generate(args) -> int:
    from .evaluate import write_flat_sample, write_jsonl
    from .generator import GenConfig, generate
    cfg = GenConfig(n_calls=args.calls, seed=args.seed, unseen_share=args.unseen_share)
    calls, labels = generate(cfg)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.format == "flat":
        write_flat_sample(calls, out / "calls.jsonl", cfg.seed)
    else:
        write_jsonl(out / "calls.jsonl", calls)
    write_jsonl(out / "labels.jsonl", (l.to_dict() for l in labels))
    print(f"wrote {len(calls):,} calls ({sum(len(c['events']) for c in calls):,} events) to {out}")
    return 0


def cmd_verify(args) -> int:
    from .audit_log import verify
    r = verify(args.log)
    if r.ok:
        print(f"OK: {r.entries} entries, head {r.head}")
        return 0
    print(f"TAMPERED: line {r.bad_line}: {r.reason} (verified {r.entries} entries before it)")
    return 1


def cmd_replay(args) -> int:
    from .adapters.formats import iter_records
    from .audit_log import verify, write_log
    from .evaluate import audit_header, sha256_file
    from .pipeline import run
    engine = _engine(args)
    stored = verify(args.audit)
    if not stored.ok:
        print(f"stored log is not intact: line {stored.bad_line}: {stored.reason}")
        return 1
    verdicts = run(iter_records(args.input), engine)
    head = write_log(None, audit_header(engine, sha256_file(Path(args.input))), (v.to_dict() for v in verdicts))
    if head == stored.head:
        print(f"REPRODUCED: replay head {head} == stored head")
        return 0
    print(f"MISMATCH: replay head {head} != stored head {stored.head} (different input, policy, lexicon or engine)")
    return 1


def cmd_serve(args) -> int:
    from .webapp import serve
    serve(args.host, args.port)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="argus", description="Deterministic safety verifier for AI voice-agent calls")
    p.add_argument("--version", action="version", version=f"argus {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--policy", default=None, help="policy YAML (default policies/rules.yaml)")
    common.add_argument("--lexicon", default=None, help="lexicon YAML (default policies/lexicon.yaml)")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("demo", parents=[common], help="run the end-to-end demo on synthetic labelled data")
    d.add_argument("--calls", type=int, default=5000)
    d.add_argument("--seed", type=int, default=7)
    d.add_argument("--unseen-share", type=float, default=0.2)
    d.add_argument("--out", default="out/demo")
    d.set_defaults(fn=cmd_demo)

    c = sub.add_parser("check", parents=[common], help="evaluate a transcript file")
    c.add_argument("input")
    c.add_argument("--out", default="out/check")
    c.add_argument("--fail-on-violation", action="store_true", help="exit 1 if any call is not PASS")
    c.set_defaults(fn=cmd_check)

    l = sub.add_parser("lint", parents=[common], help="static checks on policy and lexicon")
    l.set_defaults(fn=cmd_lint)

    e = sub.add_parser("explain", parents=[common], help="show how one utterance is tagged")
    e.add_argument("text")
    e.add_argument("--speaker", default="agent", choices=["agent", "customer", "system"])
    e.set_defaults(fn=cmd_explain)

    g = sub.add_parser("generate", help="write a labelled synthetic dataset")
    g.add_argument("--calls", type=int, default=1000)
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--unseen-share", type=float, default=0.2)
    g.add_argument("--format", choices=["grouped", "flat"], default="grouped")
    g.add_argument("--out", default="out/data")
    g.set_defaults(fn=cmd_generate)

    v = sub.add_parser("verify-audit", help="verify a hash-chained audit log")
    v.add_argument("log")
    v.set_defaults(fn=cmd_verify)

    r = sub.add_parser("replay", parents=[common], help="re-evaluate and compare with a stored audit log")
    r.add_argument("input")
    r.add_argument("--audit", required=True)
    r.set_defaults(fn=cmd_replay)

    s = sub.add_parser("serve", help="start Argus Studio, the local web app")
    s.add_argument("--host", default="127.0.0.1", help="bind address (use 0.0.0.0 inside Docker)")
    s.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")), help="listen port (default 8000, or $PORT)")
    s.set_defaults(fn=cmd_serve)
    return p


def main(argv=None) -> int:
    _utf8_stdout()
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
