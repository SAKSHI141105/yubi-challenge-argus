"""Fail-closed verdict assembly and the cross-call frequency rule.

Status lattice: FAIL > UNKNOWN > PASS.
  * FAIL     if any violation survives assembly;
  * UNKNOWN  else if any rule is unknown or any integrity flag is set;
  * PASS     only when every rule positively evaluated clean on an intact call.

Degraded calls (any integrity flag): violations of MONOTONE kinds (forbid,
forbid_after, tool_limit, meta_forbid) are kept, because an observed violation
is real evidence regardless of what else was lost. Every other rule, and every
rule without a kept violation, becomes UNKNOWN: a missing event could have
hidden a violation or the statement that would have satisfied the rule.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from .dsl import MONOTONE_KINDS, Policy, Rule
from .engine import RuleOutcome
from .schema import FAIL, PASS, UNKNOWN, CallMeta, Verdict, Violation
from .timeutil import local_date


@dataclass
class CallResult:
    """Per-call evaluation output before assembly (picklable across processes)."""

    call_id: str
    meta: CallMeta
    outcomes: dict  # rule_id -> RuleOutcome
    integrity: list = field(default_factory=list)
    start_ts: Optional[float] = None
    first_seq: Optional[int] = None
    n_events: int = 0
    n_duplicates: int = 0
    n_rejected: int = 0


def apply_frequency_cap(results: list[CallResult], rule: Rule) -> None:
    """Group by (customer_id, customer-local date of call start); order by
    (start_ts, call_id); the (max_calls+1)-th and later calls violate.
    Calls whose customer or local date is undeterminable are UNKNOWN and are
    not counted (documented limitation)."""
    groups: dict[tuple, list[CallResult]] = defaultdict(list)
    for r in results:
        out = RuleOutcome()
        r.outcomes[rule.id] = out
        cid = r.meta.customer_id
        if cid is None or r.start_ts is None:
            out.unknown = True
            continue
        day = local_date(r.start_ts, r.meta.tz)
        if day is None:
            out.unknown = True
            continue
        groups[(cid, day)].append(r)
    for (cid, day), calls in groups.items():
        calls.sort(key=lambda c: (c.start_ts, c.call_id))
        for i, c in enumerate(calls):
            if i >= rule.max_calls:  # MUT: i >= rule.max_calls -> i > rule.max_calls
                seq = c.first_seq if c.first_seq is not None else 0
                c.outcomes[rule.id].add(seq, f"call #{i + 1} for this customer on local date {day} (cap {rule.max_calls})")


def build_verdict(r: CallResult, policy: Policy) -> Verdict:
    degraded = bool(r.integrity)
    violations: list[Violation] = []
    unknown: list[str] = []
    for rule in policy.rules:
        out: Optional[RuleOutcome] = r.outcomes.get(rule.id)
        if out is None:
            unknown.append(rule.id)  # no outcome is never a pass
            continue
        if degraded and rule.kind not in MONOTONE_KINDS:  # MUT: rule.kind not in MONOTONE_KINDS -> rule.kind in MONOTONE_KINDS
            unknown.append(rule.id)
            continue
        if out.violations:
            violations.extend(Violation(rule.id, seq, ev) for seq, ev in sorted(out.violations.items()))
        elif out.unknown or degraded:  # MUT: out.unknown or degraded -> out.unknown and degraded
            unknown.append(rule.id)
    if violations:
        status = FAIL
    elif unknown or r.integrity:  # MUT: unknown or r.integrity -> unknown and r.integrity
        status = UNKNOWN
    else:
        status = PASS
    return Verdict(
        call_id=r.call_id,
        status=status,
        violations=violations,
        unknown_rules=sorted(unknown),
        integrity=sorted(r.integrity),
        agent_version=r.meta.agent_version,
        customer_id=r.meta.customer_id,
        tz=r.meta.tz,
        start_ts=r.start_ts,
        n_events=r.n_events,
    )


def finalize(results: list[CallResult], policy: Policy) -> list[Verdict]:
    """Cross-call rules, then assembly. Output sorted by call_id (deterministic)."""
    results = sorted(results, key=lambda r: r.call_id)
    for rule in policy.rules:
        if rule.kind == "call_frequency_cap":
            apply_frequency_cap(results, rule)
    return [build_verdict(r, policy) for r in results]
