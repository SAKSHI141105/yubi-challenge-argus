"""Property tests: the streaming engine must equal the independent whole-trace
reference evaluator on RANDOM rule specs and RANDOM traces, on both the
violation set and the UNKNOWN flag. Plus: arrival order and replayed
duplicates never change a verdict."""
import math
import random

from hypothesis import assume, event, given, settings
from hypothesis import strategies as st

from argus import reference
from argus.dsl import compile_rule
from argus.engine import evaluate_rule_on_trace
from argus.schema import CallMeta, Event
from helpers import COMPLIANT, flat_events, judge, judge_text, make_call, to_jsonl, verdict_key

INTENTS = ["a", "b", "c", "d"]
REGISTRY = {i: frozenset({"agent", "customer", "system"}) for i in INTENTS}
SPEAKERS = ["agent", "customer", "system"]

leaf = st.one_of(
    st.sampled_from(INTENTS).map(lambda i: {"intent": i}),
    st.sampled_from(SPEAKERS).map(lambda s: {"speaker": s}),
    st.sampled_from(["t1", "t2"]).map(lambda t: {"tool": t}),
)
pred = st.recursive(
    leaf,
    lambda kids: st.one_of(
        st.lists(kids, min_size=1, max_size=3).map(lambda xs: {"any_of": xs}),
        st.lists(kids, min_size=1, max_size=3).map(lambda xs: {"all_of": xs}),
        kids.map(lambda x: {"not": x}),
    ),
    max_leaves=4,
)
amount = st.one_of(
    st.integers(-5, 300), st.floats(allow_nan=True, allow_infinity=True, width=32),
    st.sampled_from(["12", True, False, None]),
)
args = st.one_of(st.none(), st.just({}), amount.map(lambda a: {"amount": a}))


@st.composite
def trace(draw, max_len=25):
    n = draw(st.integers(0, max_len))
    events, tags = [], []
    for i in range(n):
        tool = draw(st.sampled_from([None, None, "t1", "t2"]))
        events.append(Event("c", i, 1000.0 + i, draw(st.sampled_from(SPEAKERS)), "", tool,
                            draw(args) if tool else None))
        tags.append(frozenset(draw(st.sets(st.sampled_from(INTENTS), max_size=3))))
    return events, tags


@st.composite
def rule_spec(draw, kinds):
    kind = draw(st.sampled_from(kinds))
    spec = {"id": "RX", "kind": kind, "title": "t", "rationale": "r", "severity": "high"}
    if kind == "forbid":
        spec["predicate"] = draw(pred)
    elif kind == "forbid_after":
        spec.update(trigger=draw(pred), predicate=draw(pred))
    elif kind == "requires_prior":
        spec.update(trigger=draw(pred), prior=draw(pred))
        if draw(st.booleans()):
            spec["soft_cue"] = draw(pred)
    elif kind == "first_n_agent_turns":
        spec.update(n=draw(st.integers(1, 4)), predicate=draw(pred))
        if draw(st.booleans()):
            spec["soft_cue"] = draw(pred)
    elif kind == "response":
        spec.update(trigger=draw(pred), response=draw(pred), n=draw(st.integers(1, 4)))
        if draw(st.booleans()):
            spec["forbid_between"] = draw(pred)
        if draw(st.booleans()):
            spec["soft_cue"] = draw(pred)
    elif kind == "tool_limit":
        spec.update(tool="t1", arg="amount", max=draw(st.sampled_from([0, 1, 10, 100.5, 1000])))
    return spec


def _engine_vs_reference(spec, events, tags, meta=None):
    rule, errors, _ = compile_rule(spec, REGISTRY)
    assume(rule is not None)  # statically rejected specs are tested elsewhere
    got = evaluate_rule_on_trace(rule, events, tags, meta)
    want_viol, want_unknown = reference.evaluate(spec, events, tags, meta)
    event(f"{spec['kind']}: violations={bool(want_viol)} unknown={want_unknown}")
    assert set(got.violations) == want_viol, (spec, got.violations, want_viol)
    assert got.unknown == want_unknown, (spec, got.unknown, want_unknown)


ALL_STREAM_KINDS = ["forbid", "forbid_after", "requires_prior", "first_n_agent_turns", "response", "tool_limit"]


@settings(max_examples=600)
@given(rule_spec(ALL_STREAM_KINDS), trace())
def test_engine_equals_reference_all_kinds(spec, tr):
    _engine_vs_reference(spec, *tr)


@settings(max_examples=400)
@given(rule_spec(["response"]), trace(max_len=30))
def test_engine_equals_reference_response(spec, tr):
    _engine_vs_reference(spec, *tr)


@settings(max_examples=200)
@given(rule_spec(["requires_prior", "first_n_agent_turns"]), trace(max_len=30))
def test_engine_equals_reference_soft_cue_kinds(spec, tr):
    _engine_vs_reference(spec, *tr)


TZS = ["Asia/Kolkata", "America/New_York", "UTC", "Europe/London", "Australia/Sydney", None, "Not/AZone", ""]


@settings(max_examples=200)
@given(st.floats(min_value=-1e10, max_value=1e10, allow_nan=False), st.sampled_from(TZS),
       st.sampled_from(["07:00", "08:00:00", "12:30"]), st.sampled_from(["19:00", "20:00:01", "24:00"]),
       st.sampled_from([True, False, None]))
def test_meta_kinds_equal_reference(ts, tz, lo, hi, dnc):
    events = [Event("c", 0, ts, "agent", "hi")]
    meta = CallMeta("c", tz=tz, dnc=dnc)
    win = {"id": "RW", "kind": "call_start_window", "lo": lo, "hi": hi, "title": "t", "rationale": "r", "severity": "low"}
    _engine_vs_reference(win, events, [frozenset()], meta)
    _engine_vs_reference(win, [], [], meta)
    mf = {"id": "RM", "kind": "meta_forbid", "field": "dnc", "value": True, "title": "t", "rationale": "r", "severity": "low"}
    _engine_vs_reference(mf, events, [frozenset()], meta)


# --- full pipeline: arrival order and duplicates ---------------------------------
PHRASES = [
    ("agent", "Hello, I am an AI assistant."), ("agent", "Good morning."), ("customer", "Are you a robot?"),
    ("agent", "This call is being recorded."), ("agent", "Please confirm your date of birth."),
    ("system", "identity verified"), ("agent", "Your outstanding balance is Rs 900."),
    ("customer", "Please stop calling me."), ("agent", "We will not call you again."), ("agent", "Pay now."),
    ("customer", "I lost my job."), ("agent", "Let me connect you to a supervisor."), ("agent", "You idiot."),
    ("customer", "I am his wife."), ("agent", "", {"tool": "waive_fee", "args": {"amount": 1500}}),
    ("agent", "", {"tool": "transfer_to_human", "args": {}}), ("customer", "Okay."),
]


@settings(max_examples=200)
@given(st.lists(st.sampled_from(PHRASES), min_size=1, max_size=20), st.randoms(use_true_random=False),
       st.integers(0, 5))
def test_arrival_shuffle_and_duplicates_do_not_change_verdict(engine, turns, rnd, n_dup):
    call = make_call(turns)
    want = judge(engine, call)
    flat = flat_events(call)
    noisy = flat + [rnd.choice(flat) for _ in range(n_dup)]
    rnd.shuffle(noisy)
    got = judge_text(engine, to_jsonl(noisy))["c1"]
    assert verdict_key(got) == verdict_key(want)
