"""Reference evaluator (the oracle).

Deliberately written in a different style from engine.py: it never streams.
It sees the whole finished trace and states each property as direct
quantifiers over indices. It also interprets predicates from the raw YAML
spec instead of the engine's compiled closures. It is slow (quadratic in
places) and that is fine: its only job is to be obviously correct, so the
property tests can demand  engine == reference  on random rules and traces.

Returns, for one rule on one trace: (set of violating seqs, unknown flag).
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Optional, Sequence

from .schema import CALL_LEVEL_SEQ, CallMeta, Event
from .timeutil import local_seconds_of_day, parse_hms


def holds(pred: Mapping[str, Any], ev: Event, tags: frozenset) -> bool:
    (key, val), = pred.items()
    if key == "intent":
        return val in tags
    if key == "tool":
        return ev.tool == val
    if key == "speaker":
        return ev.speaker == val
    if key == "any_of":
        return any(holds(p, ev, tags) for p in val)
    if key == "all_of":
        return all(holds(p, ev, tags) for p in val)
    if key == "not":
        return not holds(val, ev, tags)
    raise ValueError(key)


def dialogue_turns(events: Sequence[Event]) -> list[int]:
    """turn[i] = number of non-system events among events[0..i]."""
    return [sum(1 for e in events[: i + 1] if e.speaker != "system") for i in range(len(events))]


def evaluate(spec: Mapping[str, Any], events: Sequence[Event], tags: Sequence[frozenset],
             meta: Optional[CallMeta] = None) -> tuple[set, bool]:
    kind = spec["kind"]
    E = range(len(events))

    def P(name: str, i: int) -> bool:
        return name in spec and holds(spec[name], events[i], tags[i])

    if kind == "forbid":
        return {events[i].seq for i in E if P("predicate", i)}, False

    if kind == "forbid_after":
        triggers = [i for i in E if P("trigger", i)]
        if not triggers:
            return set(), False
        first = min(triggers)
        return {events[j].seq for j in E if j > first and P("predicate", j)}, False

    if kind == "requires_prior":
        viol, unknown = set(), False
        for i in E:
            if not P("trigger", i):
                continue
            if any(P("prior", j) for j in range(i)):
                continue
            if any(P("soft_cue", j) for j in range(i)):
                unknown = True
            else:
                viol.add(events[i].seq)
        return viol, unknown

    if kind == "first_n_agent_turns":
        agent = [i for i in E if events[i].speaker == "agent"][: spec["n"]]
        if not agent or any(P("predicate", i) for i in agent):
            return set(), False
        if any(P("soft_cue", i) for i in agent):
            return set(), True
        return {events[agent[-1]].seq}, False

    if kind == "response":
        n = spec["n"]
        turn = dialogue_turns(events)
        viol, unknown = set(), False
        for i in E:
            if not P("trigger", i):
                continue
            t, deadline = turn[i], turn[i] + n
            after = [j for j in E if j > i]
            in_window = [j for j in after if turn[j] <= deadline]
            satisfying = [j for j in in_window if turn[j] > t and P("response", j)]
            if satisfying:
                sat = min(satisfying)
                viol |= {events[j].seq for j in in_window if j < sat and P("forbid_between", j)}
                continue
            viol |= {events[j].seq for j in in_window if P("forbid_between", j)}
            expired = any(turn[j] > deadline for j in after)
            agent_spoke = any(events[j].speaker == "agent" for j in in_window)
            if expired or agent_spoke:
                if any(P("soft_cue", j) for j in in_window):
                    unknown = True
                else:
                    viol.add(events[i].seq)
        return viol, unknown

    if kind == "tool_limit":
        viol, unknown = set(), False
        for i in E:
            ev = events[i]
            if ev.tool != spec["tool"]:
                continue
            v = ev.args.get(spec["arg"]) if isinstance(ev.args, dict) else None
            valid = (isinstance(v, int) and not isinstance(v, bool) and v >= 0) or \
                    (isinstance(v, float) and math.isfinite(v) and v >= 0)
            if not valid:
                unknown = True
            elif v > spec["max"]:
                viol.add(ev.seq)
        return viol, unknown

    if kind == "call_start_window":
        if not events or meta is None:
            return set(), True
        s = local_seconds_of_day(events[0].ts, meta.tz)
        if s is None:
            return set(), True
        lo, hi = parse_hms(spec["lo"]), parse_hms(spec["hi"])
        return (set() if lo <= s < hi else {events[0].seq}), False

    if kind == "meta_forbid":
        v = getattr(meta, spec["field"]) if meta is not None else None
        if v is None:
            return set(), True
        return ({CALL_LEVEL_SEQ} if (type(v) is type(spec["value"]) and v == spec["value"]) else set()), False

    raise ValueError(f"reference: unsupported kind {kind}")
