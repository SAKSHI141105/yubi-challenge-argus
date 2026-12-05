"""Quality metrics (verdicts vs ground-truth labels) and operational analytics
(verdicts only: rates, version drift, sequential alarms, review sampling).

All interval estimates are exact (Clopper-Pearson). Lookups use .get so a
metric computed on a subset never touches calls outside it.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Iterable, Optional

from . import stats
from .schema import FAIL, PASS, UNKNOWN, Verdict


def _rate(k: int, n: int, alpha: float = 0.05) -> dict:
    lo, hi = stats.clopper_pearson(k, n, alpha)
    return {"k": k, "n": n, "rate": (k / n) if n else None, "lo": lo, "hi": hi}


# --------------------------------------------------------------------------- quality
def rule_quality(verdicts: dict, labels: dict, rule_ids: list[str], call_ids: Optional[Iterable[str]] = None) -> dict:
    """Per-rule confusion counts. Positive prediction = rule in violations.
    A labelled violation the engine routed to UNKNOWN is counted separately
    (fn_unknown): it is a miss for the automated verdict but reaches review."""
    ids = list(call_ids) if call_ids is not None else list(verdicts)
    out = {}
    for rid in rule_ids:
        tp = fp = fn_missed = fn_unknown = unk_neg = 0
        for cid in ids:
            v, lab = verdicts.get(cid), labels.get(cid)
            if v is None or lab is None:
                continue
            truth = rid in lab.labels
            pred = rid in v.violated_rules()
            unk = rid in v.unknown_rules
            if truth and pred:
                tp += 1
            elif truth and unk:
                fn_unknown += 1
            elif truth:
                fn_missed += 1
            elif pred:
                fp += 1
            elif unk:
                unk_neg += 1
        support = tp + fn_missed + fn_unknown
        out[rid] = {
            "tp": tp, "fp": fp, "fn_missed": fn_missed, "fn_unknown": fn_unknown, "unknown_on_negatives": unk_neg,
            "support": support,
            "precision": _rate(tp, tp + fp),
            "recall": _rate(tp, support),
            "review_recall": _rate(tp + fn_unknown, support),
        }
    return out


def call_quality(verdicts: dict, labels: dict, call_ids: Optional[Iterable[str]] = None) -> dict:
    ids = list(call_ids) if call_ids is not None else list(verdicts)
    c = Counter()
    for cid in ids:
        v, lab = verdicts.get(cid), labels.get(cid)
        if v is None or lab is None:
            continue
        truth = bool(lab.labels)
        c[(truth, v.status)] += 1
    tp, fp = c[(True, FAIL)], c[(False, FAIL)]
    fn_pass, fn_unk = c[(True, PASS)], c[(True, UNKNOWN)]
    neg_unk = c[(False, UNKNOWN)]
    n = sum(c.values())
    return {
        "n": n, "tp": tp, "fp": fp, "fn_pass": fn_pass, "fn_unknown": fn_unk, "tn": c[(False, PASS)],
        "unknown_on_negatives": neg_unk,
        "precision": _rate(tp, tp + fp), "recall": _rate(tp, tp + fn_pass + fn_unk),
        "unknown_rate": _rate(c[(True, UNKNOWN)] + neg_unk, n),
        "miss_rate_among_pass": _rate(fn_pass, fn_pass + c[(False, PASS)]),
    }


def fail_closed_check(verdicts: dict, labels: dict) -> dict:
    """Degraded input must never PASS: engine-degraded (integrity flags) and
    generator-degraded (lossy, missing tz) calls."""
    engine_deg = [v for v in verdicts.values() if v.integrity]
    gen_deg = [verdicts[c] for c, l in labels.items() if (l.lossy or l.degraded) and c in verdicts]
    return {
        "engine_degraded": len(engine_deg),
        "engine_degraded_pass": sum(v.status == PASS for v in engine_deg),
        "generator_degraded": len(gen_deg),
        "generator_degraded_pass": sum(v.status == PASS for v in gen_deg),
    }


def miss_rate_audit(verdicts: dict, labels: dict, sample_size: int, seed: str, alpha: float = 0.05) -> dict:
    """Simulate a human review of an SRS of PASS calls; exact CI on the miss
    rate. The true miss rate (knowable only on synthetic data) is reported next
    to it so the reader can check the interval."""
    passed = sorted(c for c, v in verdicts.items() if v.status == PASS)
    sample = stats.simple_random_sample(passed, sample_size, seed)
    k = sum(1 for c in sample if labels.get(c) is not None and labels[c].labels)
    true_k = sum(1 for c in passed if labels.get(c) is not None and labels[c].labels)
    est = _rate(k, len(sample), alpha)
    est["upper_one_sided"] = stats.upper_bound(k, len(sample), alpha)
    return {"sample": est, "population": {"k": true_k, "n": len(passed), "rate": true_k / len(passed) if passed else None},
            "covered": est["lo"] <= (true_k / len(passed) if passed else 0) <= est["hi"]}


# --------------------------------------------------------------------------- operations
def status_summary(verdicts: list[Verdict]) -> dict:
    st = Counter(v.status for v in verdicts)
    integ = Counter(f for v in verdicts for f in v.integrity)
    n = len(verdicts)
    return {"n_calls": n, "status": dict(st), "integrity": dict(integ),
            "n_events": sum(v.n_events for v in verdicts),
            "unknown_rate": _rate(st[UNKNOWN], n), "fail_rate": _rate(st[FAIL], n)}


def rule_rates(verdicts: list[Verdict], rule_ids: list[str], alpha: float = 0.05) -> dict:
    out = {}
    for rid in rule_ids:
        k = sum(1 for v in verdicts if rid in v.violated_rules())
        unk = sum(1 for v in verdicts if rid in v.unknown_rules and rid not in v.violated_rules())
        n = len(verdicts) - unk
        d = _rate(k, n, alpha)
        d["unknown"] = unk
        d["upper_one_sided"] = stats.upper_bound(k, n, alpha)
        out[rid] = d
    return out


def version_drift(verdicts: list[Verdict], rule_ids: list[str], baseline: Optional[str] = None, q: float = 0.05) -> dict:
    """One-sided Fisher exact test per (rule, version) against the baseline
    version, then Benjamini-Hochberg FDR control across all tests.

    The exact binomial tail against a smoothed baseline rate p0=(k0+1)/(n0+2)
    is also reported, but it treats p0 as known and is anti-conservative when
    the baseline sample is not much larger than the tested one (measured: it
    flagged two null rules at BH 5%). It is only valid against a long-run
    historical rate."""
    by_ver: dict[str, list[Verdict]] = defaultdict(list)
    for v in verdicts:
        if v.agent_version is not None:
            by_ver[v.agent_version].append(v)
    versions = sorted(by_ver)
    if not versions:
        return {"baseline": None, "tests": []}
    baseline = baseline if baseline in by_ver else versions[0]

    def kn(vs, rid):
        k = sum(1 for v in vs if rid in v.violated_rules())
        n = sum(1 for v in vs if rid in v.violated_rules() or rid not in v.unknown_rules)
        return k, n

    tests = []
    for rid in rule_ids:
        k0, n0 = kn(by_ver[baseline], rid)
        p0 = stats.smoothed_rate(k0, n0)
        for ver in versions:
            if ver == baseline:
                continue
            k, n = kn(by_ver[ver], rid)
            tests.append({"rule": rid, "version": ver, "k": k, "n": n, "k0": k0, "n0": n0, "p0": p0,
                          "rate": k / n if n else None, "rate0": k0 / n0 if n0 else None,
                          "p_value": stats.fisher_greater(k, n, k0, n0),
                          "p_binom_fixed_baseline": stats.binom_sf(k, n, p0)})
    rejected, adjusted = stats.benjamini_hochberg([t["p_value"] for t in tests], q)
    for t, r, a in zip(tests, rejected, adjusted):
        t["p_adj"] = a
        t["significant"] = r
    return {"baseline": baseline, "q": q, "tests": tests}


def cusum_alarms(verdicts: list[Verdict], rule_ids: list[str], arl0: float = 100_000, baseline_frac: float = 0.3,
                 by_version: bool = True, keep_path_for: Iterable[str] = ()) -> dict:
    """Sequential change detection per rule (and per rule x version) on the
    0/1 violation stream ordered by (start_ts, call_id). Calls where the rule is
    UNKNOWN are skipped. h = ln(ARL0): by Lorden's bound the in-control average
    run length to a false alarm is at least e^h = ARL0 calls."""
    h = math.log(arl0)
    ordered = sorted(verdicts, key=lambda v: (v.start_ts if v.start_ts is not None else math.inf, v.call_id))
    streams: dict[tuple, list[tuple[str, int]]] = defaultdict(list)
    for v in ordered:
        viol = v.violated_rules()
        for rid in rule_ids:
            if rid in v.unknown_rules and rid not in viol:
                continue
            x = 1 if rid in viol else 0
            streams[(rid, "all")].append((v.call_id, x))
            if by_version and v.agent_version is not None:
                streams[(rid, v.agent_version)].append((v.call_id, x))
    keep = set(keep_path_for)
    results = []
    for (rid, scope), xs in sorted(streams.items()):
        n0 = int(len(xs) * baseline_frac)
        if n0 < 30:
            continue
        k0 = sum(x for _, x in xs[:n0])
        p0 = stats.smoothed_rate(k0, n0)
        p1 = stats.cusum_shift(p0)
        if not p0 < p1 < 1:
            continue
        path, alarm = stats.cusum_bernoulli((x for _, x in xs[n0:]), p0, p1, h)
        r = {"rule": rid, "scope": scope, "p0": p0, "p1": p1, "h": h, "n_baseline": n0, "n_monitored": len(xs) - n0,
             "alarm_index": None if alarm is None else n0 + alarm,
             "alarm_call": None if alarm is None else xs[n0 + alarm][0],
             "alarm_position": None if alarm is None else (n0 + alarm) / len(xs)}
        if rid in keep:
            step = max(1, len(path) // 400)
            r["path"] = [round(p, 4) for p in path[::step]]
            r["path_step"] = step
        results.append(r)
    return {"h": h, "arl0": arl0, "baseline_frac": baseline_frac, "results": results}


def review_queue(verdicts: list[Verdict], budget: int, seed: str, unknown_cap_frac: float = 0.5) -> dict:
    """Deterministic stratified review queue: UNKNOWN calls first (capped at a
    fraction of the budget), the rest split proportionally across
    (agent_version, status) strata of PASS/FAIL calls, hash-ordered within
    each stratum."""
    unknown = stats.hash_order([v.call_id for v in verdicts if v.status == UNKNOWN], seed)
    take_unk = unknown[: int(budget * unknown_cap_frac)]
    rest = budget - len(take_unk)
    strata: dict[tuple, list[str]] = defaultdict(list)
    for v in verdicts:
        if v.status in (PASS, FAIL):
            strata[(v.agent_version or "?", v.status)].append(v.call_id)
    alloc = stats.largest_remainder(rest, {k: len(ids) for k, ids in strata.items()})
    picks = {f"{k[0]}|{k[1]}": stats.hash_order(ids, seed)[: alloc[k]] for k, ids in sorted(strata.items())}
    return {"budget": budget, "unknown_total": len(unknown), "unknown_taken": take_unk,
            "strata": {k: {"size": len(strata[tuple(k.split("|"))]), "taken": v} for k, v in picks.items()}}
