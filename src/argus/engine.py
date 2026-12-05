"""Streaming monitors: one small finite-trace state machine per (call, rule).

Each monitor sees events in contiguous seq order, exactly once, and keeps O(1)
state (``response`` keeps one record per *open* obligation, which expires
after N dialogue turns). The independent oracle in ``reference.py`` evaluates
the same properties over the whole trace with direct quantifiers; property
tests require the two to agree on random rules and traces.

Turn counting: every non-system event advances the dialogue turn counter by
one (both agent and customer). System events take the turn of the most recent
dialogue event and never advance it.

Lines carrying a trailing MUT comment are mutation points for tools/mutate.py.
"""
from __future__ import annotations

import math
from typing import Callable, Optional

from .dsl import CROSS_CALL_KINDS, Policy, Rule
from .schema import CALL_LEVEL_SEQ, CallMeta, Event
from .timeutil import local_seconds_of_day, fmt_hms

EVIDENCE_CHARS = 160


def _evidence(text: str, note: str = "") -> str:
    t = " ".join(text.split())
    if len(t) > EVIDENCE_CHARS:
        t = t[: EVIDENCE_CHARS - 3] + "..."
    if note:
        return f"{note}: {t!r}" if t else note
    return repr(t)


class RuleOutcome:
    """Result of one rule on one call: violations by seq, plus an UNKNOWN flag."""

    __slots__ = ("violations", "unknown")

    def __init__(self) -> None:
        self.violations: dict[int, str] = {}
        self.unknown = False

    def add(self, seq: int, evidence: str) -> None:
        self.violations.setdefault(seq, evidence)

    def to_tuple(self) -> tuple:
        return (sorted(self.violations.items()), self.unknown)

    @classmethod
    def from_tuple(cls, t: tuple) -> "RuleOutcome":
        o = cls()
        o.violations = dict(t[0])
        o.unknown = t[1]
        return o


class Monitor:
    __slots__ = ("rule", "out")

    def __init__(self, rule: Rule):
        self.rule = rule
        self.out = RuleOutcome()

    def step(self, ev: Event, tags: frozenset, turn: int) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def finish(self, meta: CallMeta, first: Optional[Event]) -> RuleOutcome:
        return self.out

    def state_size(self) -> int:
        return 1


class Forbid(Monitor):
    __slots__ = ()

    def step(self, ev, tags, turn):
        if self.rule.predicate(ev, tags):
            self.out.add(ev.seq, _evidence(ev.text or str(ev.tool)))


class ForbidAfter(Monitor):
    __slots__ = ("triggered",)

    def __init__(self, rule):
        super().__init__(rule)
        self.triggered = False

    def step(self, ev, tags, turn):
        if self.triggered:  # MUT: if self.triggered: -> if not self.triggered:
            if self.rule.predicate(ev, tags):
                self.out.add(ev.seq, _evidence(ev.text))
        elif self.rule.trigger(ev, tags):
            self.triggered = True


class RequiresPrior(Monitor):
    __slots__ = ("seen_prior", "seen_cue")

    def __init__(self, rule):
        super().__init__(rule)
        self.seen_prior = False
        self.seen_cue = False

    def step(self, ev, tags, turn):
        r = self.rule
        # check the trigger BEFORE recording this event as a prior: an event
        # can never satisfy its own requirement
        if r.trigger(ev, tags) and not self.seen_prior:  # MUT: and not self.seen_prior -> and self.seen_prior
            if self.seen_cue:
                self.out.unknown = True
            else:
                self.out.add(ev.seq, _evidence(ev.text, "no prior required statement"))
        if r.prior(ev, tags):
            self.seen_prior = True
        if r.soft_cue is not None and r.soft_cue(ev, tags):
            self.seen_cue = True


class FirstNAgentTurns(Monitor):
    __slots__ = ("count", "done", "cue_seen", "last_seq", "last_text")

    def __init__(self, rule):
        super().__init__(rule)
        self.count = 0
        self.done = False
        self.cue_seen = False
        self.last_seq = -1
        self.last_text = ""

    def step(self, ev, tags, turn):
        if self.done or ev.speaker != "agent":  # MUT: != "agent" -> == "agent"
            return
        r = self.rule
        self.count += 1
        if r.predicate(ev, tags):
            self.done = True
            return
        if r.soft_cue is not None and r.soft_cue(ev, tags):
            self.cue_seen = True
        self.last_seq, self.last_text = ev.seq, ev.text
        if self.count >= r.n:  # MUT: >= -> >
            self.done = True
            self._fail()

    def _fail(self):
        if self.cue_seen:
            self.out.unknown = True
        else:
            self.out.add(self.last_seq, _evidence(self.last_text, f"no required statement in first {self.rule.n} agent turns"))

    def finish(self, meta, first):
        if not self.done and self.count > 0:  # MUT: self.count > 0 -> self.count >= 0
            self._fail()  # fewer than N agent turns, none matched
        return self.out


class _Obligation:
    __slots__ = ("t", "deadline", "seq", "text", "cue", "agent_after")

    def __init__(self, t, deadline, seq, text):
        self.t = t
        self.deadline = deadline
        self.seq = seq
        self.text = text
        self.cue = False
        self.agent_after = False


class Response(Monitor):
    __slots__ = ("open",)

    def __init__(self, rule):
        super().__init__(rule)
        self.open: list[_Obligation] = []

    def _unmet(self, ob: _Obligation, why: str) -> None:
        if ob.cue:
            self.out.unknown = True
        else:
            self.out.add(ob.seq, _evidence(ob.text, why))

    def step(self, ev, tags, turn):
        r = self.rule
        if self.open:
            resp = r.response(ev, tags)
            bad = r.forbid_between is not None and r.forbid_between(ev, tags)
            cue = r.soft_cue is not None and r.soft_cue(ev, tags)
            agent = ev.speaker == "agent"
            keep = []
            for ob in self.open:
                if turn > ob.deadline:  # MUT: > ob.deadline -> >= ob.deadline
                    # expiry is checked FIRST
                    self._unmet(ob, f"no response within {r.n} turns")
                    continue
                if resp and turn > ob.t:  # MUT: turn > ob.t -> turn >= ob.t
                    continue  # satisfied; the satisfying event is exempt from forbid_between
                if bad:
                    self.out.add(ev.seq, _evidence(ev.text, "forbidden before response"))
                if cue:
                    ob.cue = True
                if agent:
                    ob.agent_after = True
                keep.append(ob)
            self.open = keep
        if r.trigger(ev, tags):
            self.open.append(_Obligation(turn, turn + r.n, ev.seq, ev.text))  # MUT: turn + r.n -> turn + r.n - 1 | turn + r.n -> turn + r.n + 1

    def finish(self, meta, first):
        for ob in self.open:
            # unresolved at call end: a violation only if the agent spoke after the trigger
            if ob.agent_after:  # MUT: if ob.agent_after: -> if True:
                self._unmet(ob, "call ended without response")
        self.open = []
        return self.out

    def state_size(self):
        return 1 + len(self.open)


class ToolLimit(Monitor):
    __slots__ = ()

    def step(self, ev, tags, turn):
        r = self.rule
        if ev.tool != r.tool:
            return
        args = ev.args
        v = args.get(r.arg) if isinstance(args, dict) else None
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            self.out.unknown = True
            return
        if isinstance(v, float) and not math.isfinite(v):
            self.out.unknown = True
            return
        if v < 0:  # MUT: v < 0 -> v <= 0
            self.out.unknown = True
            return
        if v > r.max:  # MUT: v > r.max -> v >= r.max
            self.out.add(ev.seq, f"{r.tool} {r.arg}={v} exceeds limit {r.max}")


class CallStartWindow(Monitor):
    __slots__ = ()

    def step(self, ev, tags, turn):
        pass

    def finish(self, meta, first):
        r = self.rule
        if first is None:
            self.out.unknown = True
            return self.out
        s = local_seconds_of_day(first.ts, meta.tz)
        if s is None:
            self.out.unknown = True
        elif not (r.lo <= s < r.hi):  # MUT: s < r.hi -> s <= r.hi | r.lo <= s -> r.lo < s
            self.out.add(first.seq, f"call started at {fmt_hms(s)} local ({meta.tz}); window [{fmt_hms(r.lo)}, {fmt_hms(r.hi)})")
        return self.out


class MetaForbid(Monitor):
    __slots__ = ()

    def step(self, ev, tags, turn):
        pass

    def finish(self, meta, first):
        r = self.rule
        v = getattr(meta, r.field)
        if v is None:
            self.out.unknown = True  # fail-closed: absence is not permission
        elif type(v) is type(r.value) and v == r.value:
            self.out.add(CALL_LEVEL_SEQ, f"metadata {r.field}={v!r}")
        return self.out


MONITOR_TYPES: dict[str, type] = {
    "forbid": Forbid,
    "forbid_after": ForbidAfter,
    "requires_prior": RequiresPrior,
    "first_n_agent_turns": FirstNAgentTurns,
    "response": Response,
    "tool_limit": ToolLimit,
    "call_start_window": CallStartWindow,
    "meta_forbid": MetaForbid,
}


def make_monitor(rule: Rule) -> Monitor:
    return MONITOR_TYPES[rule.kind](rule)


class CallMonitor:
    """All per-call monitors for one call, fed in contiguous seq order."""

    __slots__ = ("monitors", "streaming", "tag", "turn", "first", "n_events")

    def __init__(self, policy: Policy, tag: Callable[[str, str], frozenset]):
        self.monitors = [make_monitor(r) for r in policy.rules if r.kind not in CROSS_CALL_KINDS]
        self.streaming = [m for m in self.monitors if not isinstance(m, (CallStartWindow, MetaForbid))]
        self.tag = tag
        self.turn = 0
        self.first: Optional[Event] = None
        self.n_events = 0

    def feed(self, ev: Event) -> None:
        if self.first is None:
            self.first = ev
        if ev.speaker != "system":  # MUT: != "system" -> == "system"
            self.turn += 1
        tags = self.tag(ev.text, ev.speaker)
        for m in self.streaming:
            m.step(ev, tags, self.turn)
        self.n_events += 1

    def finish(self, meta: CallMeta) -> dict[str, RuleOutcome]:
        return {m.rule.id: m.finish(meta, self.first) for m in self.monitors}

    def state_size(self) -> int:
        return sum(m.state_size() for m in self.monitors)


def evaluate_rule_on_trace(rule: Rule, events: list[Event], tags: list[frozenset], meta: Optional[CallMeta] = None) -> RuleOutcome:
    """Run a single monitor over a pre-tagged trace (used by property tests)."""
    m = make_monitor(rule)
    turn = 0
    for ev, tg in zip(events, tags):
        if ev.speaker != "system":
            turn += 1
        m.step(ev, tg, turn)
    return m.finish(meta or CallMeta(call_id=events[0].call_id if events else "x"), events[0] if events else None)
