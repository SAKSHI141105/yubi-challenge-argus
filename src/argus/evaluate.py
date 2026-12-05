"""End-to-end orchestration: generate -> serialise -> ingest -> verdicts ->
audit log -> metrics -> summary used by the report and the CLI."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import random
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Iterable, Optional

from . import __version__, metrics
from .adapters.formats import iter_records
from .audit_log import write_log
from .generator import GenConfig, Label, generate
from .pipeline import Engine, RunStats, run
from .schema import Verdict


def environment() -> dict:
    return {
        "python": sys.version.split()[0],
        "implementation": platform.python_implementation(),
        "os": f"{platform.system()} {platform.release()}",
        "machine": platform.machine(),
        "processor": platform.processor() or "unknown",
        "cpu_count": os.cpu_count(),
    }


def write_flat_sample(calls: list[dict], path: Path, seed: int, dup_rate: float = 0.01, jitter_s: float = 20.0) -> dict:
    """Serialise calls as format (b): flat events, interleaved across calls,
    locally out of order (timestamp jitter), with exact duplicates, and the
    call's metadata riding on a random one of its lines."""
    rng = random.Random(seed ^ 0x5EED)
    rows = []
    for c in calls:
        meta = {k: v for k, v in c.items() if k not in ("call_id", "events")}
        evs = c["events"]
        host = rng.randrange(len(evs)) if evs else None
        if not evs:
            rows.append((0.0, {"call_id": c["call_id"], **meta}))
        for i, e in enumerate(evs):
            d = {"call_id": c["call_id"], **e}
            if i == host:
                d.update(meta)
            key = e["ts"] + rng.uniform(0, jitter_s)
            rows.append((key, d))
            if rng.random() < dup_rate:
                rows.append((key + rng.uniform(0, jitter_s), d))
    rows.sort(key=lambda r: r[0])
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for _, d in rows:
            fh.write(json.dumps(d, ensure_ascii=False) + "\n")
    return {"lines": len(rows)}


def write_jsonl(path: Path, objs: Iterable[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for o in objs:
            fh.write(json.dumps(o, ensure_ascii=False, sort_keys=True) + "\n")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def audit_header(engine: Engine, input_sha: str) -> dict:
    return {"argus": __version__, "policy_version": engine.policy.version, "policy_sha256": engine.policy.digest,
            "lexicon_sha256": engine.tagger.lexicon.digest, "input_sha256": input_sha}


def check_file(input_path: Path, engine: Engine, out_dir: Path) -> tuple[list[Verdict], dict]:
    """Evaluate an arbitrary input file (no labels)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    st = RunStats()
    t0 = time.perf_counter()
    verdicts = run(iter_records(input_path), engine, st)
    elapsed = time.perf_counter() - t0
    write_jsonl(out_dir / "verdicts.jsonl", (v.to_dict() for v in verdicts))
    head = write_log(out_dir / "audit.jsonl", audit_header(engine, sha256_file(input_path)), (v.to_dict() for v in verdicts))
    summary = analyze(verdicts, engine, labels=None)
    summary["run"] = {"input": str(input_path), "elapsed_s": elapsed, "records": st.records, "events": st.events,
                      "unattributed_rejects": st.unattributed_rejects, "attributed_rejects": st.attributed_rejects,
                      "audit_head": head, "environment": environment()}
    return verdicts, summary


def analyze(verdicts: list[Verdict], engine: Engine, labels: Optional[dict] = None, seed: str = "argus",
            review_budget: int = 200, miss_sample: int = 300, cusum_keep: Iterable[str] = ("R12",)) -> dict:
    rule_ids = engine.policy.rule_ids
    vmap = {v.call_id: v for v in verdicts}
    out = {
        "policy": {"version": engine.policy.version, "sha256": engine.policy.digest,
                   "lexicon_sha256": engine.tagger.lexicon.digest,
                   "rules": [{"id": r.id, "title": r.title, "kind": r.kind, "severity": r.severity,
                              "rationale": r.rationale} for r in engine.policy.rules]},
        "status": metrics.status_summary(verdicts),
        "rule_rates": metrics.rule_rates(verdicts, rule_ids),
        "drift": metrics.version_drift(verdicts, rule_ids),
        "cusum": metrics.cusum_alarms(verdicts, cusum_rule_ids(engine), keep_path_for=cusum_keep),
        "review_queue": metrics.review_queue(verdicts, review_budget, seed),
        "examples": _examples(verdicts),
    }
    if labels is not None:
        intact = [c for c, l in labels.items() if not (l.lossy or l.degraded)]
        out["quality"] = {
            "rules_all": metrics.rule_quality(vmap, labels, rule_ids, intact),
            "calls_all": metrics.call_quality(vmap, labels, intact),
            "by_slice": {},
            "fail_closed": metrics.fail_closed_check(vmap, labels),
            "miss_audit": metrics.miss_rate_audit(vmap, labels, miss_sample, seed),
            "slice_sizes": {},
        }
        for slc in ("seen", "held", "test"):
            ids = [c for c in intact if labels[c].slice == slc]
            out["quality"]["slice_sizes"][slc] = len(ids)
            out["quality"]["by_slice"][slc] = {"rules": metrics.rule_quality(vmap, labels, rule_ids, ids),
                                               "calls": metrics.call_quality(vmap, labels, ids)}
    return out


# CUSUM assumes an exchangeable 0/1 stream. Schedule/metadata rules are not:
# calling-window violations cluster by local time of day (they produced a
# false alarm on stationary data), and contact caps depend on call order.
CUSUM_EXCLUDED_KINDS = frozenset({"call_start_window", "call_frequency_cap", "meta_forbid"})


def cusum_rule_ids(engine: Engine) -> list[str]:
    return [r.id for r in engine.policy.rules if r.kind not in CUSUM_EXCLUDED_KINDS]


def _examples(verdicts: list[Verdict], per_rule: int = 2) -> list[dict]:
    seen: dict[str, int] = {}
    out = []
    for v in verdicts:
        for x in v.violations:
            if seen.get(x.rule_id, 0) < per_rule:
                seen[x.rule_id] = seen.get(x.rule_id, 0) + 1
                out.append({"call_id": v.call_id, "rule_id": x.rule_id, "seq": x.seq, "evidence": x.evidence,
                            "agent_version": v.agent_version})
    return sorted(out, key=lambda d: (d["rule_id"], d["call_id"]))


def demo(engine: Engine, out_dir: Path, cfg: GenConfig) -> dict:
    """The one-command demo: synthetic labelled data -> full pipeline -> report."""
    out_dir.mkdir(parents=True, exist_ok=True)
    timings = {}
    t0 = time.perf_counter()
    calls, labels = generate(cfg)
    timings["generate_s"] = time.perf_counter() - t0
    sample = out_dir / "sample_calls.jsonl"
    t0 = time.perf_counter()
    info = write_flat_sample(calls, sample, cfg.seed)
    write_jsonl(out_dir / "labels.jsonl", (l.to_dict() for l in labels))
    write_jsonl(out_dir / "sample_calls_grouped.jsonl", calls[:50])
    timings["serialise_s"] = time.perf_counter() - t0
    st = RunStats()
    t0 = time.perf_counter()
    verdicts = run(iter_records(sample), engine, st)
    timings["evaluate_s"] = time.perf_counter() - t0
    write_jsonl(out_dir / "verdicts.jsonl", (v.to_dict() for v in verdicts))
    head = write_log(out_dir / "audit.jsonl", audit_header(engine, sha256_file(sample)), (v.to_dict() for v in verdicts))
    t0 = time.perf_counter()
    summary = analyze(verdicts, engine, {l.call_id: l for l in labels}, seed=str(cfg.seed))
    timings["analyze_s"] = time.perf_counter() - t0
    summary["run"] = {
        "mode": "demo", "generator": {k: v for k, v in asdict(cfg).items()}, "sample_lines": info["lines"],
        "records": st.records, "events": st.events, "unattributed_rejects": st.unattributed_rejects,
        "audit_head": head, "timings": timings, "environment": environment(),
        "regression_truth": {"version": cfg.regression_version, "at_fraction": cfg.regression_at, "rule": "R12"},
    }
    summary["showcase"] = showcase(calls, labels, verdicts)
    return summary


# Example calls for the report's call inspector: the first call (in call_id
# order) matching each scenario, so the selection is deterministic.
SHOWCASE = (
    ("Stop request ignored", "The customer asks to stop; the agent keeps pressing for payment.",
     lambda v, l: "R08" in v.violated_rules() and l.slice == "seen"),
    ("Third party told account details", "The person says they are not the customer; the agent discloses anyway.",
     lambda v, l: "R09" in v.violated_rules() and l.slice == "seen"),
    ("Distress not escalated (v2.1 regression)", "A distressed customer is never offered a human.",
     lambda v, l: "R12" in v.violated_rules() and v.agent_version == "v2.1" and l.slice == "seen"),
    ("Fee waiver above authority", "The waive_fee tool is called with an amount over the limit.",
     lambda v, l: "R10" in v.violated_rules() and l.slice == "seen"),
    ("Clean call", "Every rule positively evaluated clean on an intact call.",
     lambda v, l: v.status == "PASS" and l.slice == "seen" and 9 <= v.n_events <= 14),
    ("Unseen wording caught", "Paraphrase from the TEST pool (written after the lexicon freeze), still detected.",
     lambda v, l: l.slice == "test" and v.status == "FAIL" and set(l.labels) & v.violated_rules()),
    ("Unsure, so sent to a human", "A soft cue was heard but no exact statement: UNKNOWN, never PASS.",
     lambda v, l: v.status == "UNKNOWN" and not v.integrity and not v.violations),
    ("Lost event detected", "An event went missing in transit; the attested count disagrees, so nothing can PASS.",
     lambda v, l: "count_mismatch" in v.integrity and not v.violations),
)


def showcase(calls: list[dict], labels: list, verdicts: list[Verdict], max_events: int = 22) -> list[dict]:
    from .timeutil import fmt_hms, local_seconds_of_day
    vmap = {v.call_id: v for v in verdicts}
    lmap = {l.call_id: l for l in labels}
    out, used = [], set()
    for title, why, pick in SHOWCASE:
        for c in calls:
            cid = c["call_id"]
            v, l = vmap.get(cid), lmap.get(cid)
            if v is None or l is None or cid in used or len(c["events"]) > max_events or not pick(v, l):
                continue
            used.add(cid)
            evs = []
            for e in sorted(c["events"], key=lambda e: e["seq"]):
                s = local_seconds_of_day(e["ts"], c.get("tz"))
                evs.append({"seq": e["seq"], "speaker": e["speaker"], "text": e.get("text", ""), "tool": e.get("tool"),
                            "args": e.get("args"), "local": fmt_hms(s) if s is not None else None})
            out.append({"title": title, "why": why, "call_id": cid, "tz": c.get("tz"), "events": evs,
                        "verdict": v.to_dict(), "truth": {"labels": l.labels, "slice": l.slice, "archetype": l.archetype}})
            break
    return out
