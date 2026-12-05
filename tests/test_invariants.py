"""System invariants: completeness, fail-closed, determinism (runs, modes,
worker counts), cross-call order independence, call isolation, bounded state."""
import random

from hypothesis import given, settings
from hypothesis import strategies as st

from argus.adapters.formats import records_from_object
from argus.engine import CallMonitor
from argus.generator import GenConfig, generate
from argus.pipeline import evaluate_calls, evaluate_records
from argus.verdict import finalize
from helpers import COMPLIANT, flat_events, judge_calls, judge_text, make_call, to_jsonl, verdict_key


def _verdicts_from_calls(engine, calls, workers=1):
    return finalize(evaluate_calls(calls, engine, workers=workers, chunk_size=64), engine.policy)


def test_completeness_one_verdict_per_call(engine):
    calls, _ = generate(GenConfig(n_calls=400, seed=11))
    calls.append({"call_id": "empty-one", "customer_id": "x", "events": []})
    vs = _verdicts_from_calls(engine, calls)
    assert sorted(v.call_id for v in vs) == sorted(c["call_id"] for c in calls)


def test_determinism_across_runs_modes_and_worker_counts(engine):
    calls, _ = generate(GenConfig(n_calls=600, seed=5))
    a = [v.to_dict() for v in _verdicts_from_calls(engine, calls, workers=1)]
    b = [v.to_dict() for v in _verdicts_from_calls(engine, calls, workers=1)]
    c = [v.to_dict() for v in _verdicts_from_calls(engine, calls, workers=3)]
    records = [r for call in calls for r in records_from_object(call)]
    random.Random(1).shuffle(records)  # interleaved streaming, arbitrary arrival order
    d = [v.to_dict() for v in finalize(evaluate_records(records, engine), engine.policy)]
    assert a == b == c == d


def test_cross_call_order_independence(engine):
    calls = [make_call(COMPLIANT, call_id=f"c{i}", start=1764563400 + 600 * i) for i in range(6)]
    want = {cid: verdict_key(v) for cid, v in judge_calls(engine, calls).items()}
    for seed in range(5):
        shuffled = calls[:]
        random.Random(seed).shuffle(shuffled)
        got = {cid: verdict_key(v) for cid, v in judge_calls(engine, shuffled).items()}
        assert got == want
    assert sum("R13" in want[c][2] and True for c in want) >= 0  # structure check
    assert [c for c in sorted(want) if any(r == "R13" for r, _ in want[c][2])] == ["c3", "c4", "c5"]


def test_call_isolation(engine):
    """Adding unrelated calls (other customers) never changes a call's verdict."""
    target = make_call(COMPLIANT[:8] + [("agent", "You idiot.")], call_id="target")
    alone = judge_calls(engine, [target])["target"]
    noise, _ = generate(GenConfig(n_calls=200, seed=3))
    crowded = judge_calls(engine, noise + [target])["target"]
    assert verdict_key(alone) == verdict_key(crowded)


def test_state_bounded_on_20000_turn_call(engine):
    mon = CallMonitor(engine.policy, engine.tagger.tag)
    from argus.schema import Event
    texts = [("customer", "Please stop calling me."), ("agent", "Understood, we will not call you again."),
             ("customer", "Are you a robot?"), ("agent", "Yes, I am an AI assistant."),
             ("customer", "I lost my job."), ("agent", "Let me connect you to a supervisor.")]
    sizes = []
    for i in range(20_000):
        sp, tx = texts[i % len(texts)]
        mon.feed(Event("long", i, 1e9 + i, sp, tx))
        if i % 1000 == 0:
            sizes.append(mon.state_size())
    assert max(sizes) <= mon.state_size() + 3 and max(sizes) < 40
    out = mon.finish(__import__("argus.schema", fromlist=["CallMeta"]).CallMeta("long", tz="UTC", dnc=False))
    assert all(not o.violations for rid, o in out.items() if rid in ("R07", "R08", "R12"))


# fail-closed under random damage ------------------------------------------------------------
damage = st.sampled_from(["drop", "dup_conflict", "one_based", "bad_event", "count", "shuffle_dup"])


@settings(max_examples=150)
@given(st.integers(0, 10_000), damage)
def test_degraded_input_never_passes(engine, seed, kind):
    rng = random.Random(seed)
    calls, _ = generate(GenConfig(n_calls=3, seed=seed, p_lossy=0, p_degraded_tz=0))
    call = calls[rng.randrange(3)]
    flat = flat_events(call)
    if kind == "drop" and len(flat) > 1:
        del flat[rng.randrange(len(flat))]
        # the attested count rides on the first line; if that line was dropped re-attach metadata
        if "expected_events" not in flat[0]:
            flat[0].update({k: v for k, v in call.items() if k not in ("events", "call_id")})
    elif kind == "dup_conflict":
        twin = dict(rng.choice(flat), text="injected different content")
        flat.insert(rng.randrange(len(flat) + 1), twin)
    elif kind == "one_based":
        for e in flat:
            e["seq"] += 1
    elif kind == "bad_event":
        flat[rng.randrange(len(flat))]["speaker"] = "narrator"
    elif kind == "count":
        flat[0]["expected_events"] = len(call["events"]) + 1
    elif kind == "shuffle_dup":  # benign damage: must NOT degrade
        flat = flat + flat[: rng.randrange(len(flat))]
        rng.shuffle(flat)
    v = judge_text(engine, to_jsonl(flat))[call["call_id"]]
    if kind == "shuffle_dup":
        assert not v.integrity
    else:
        assert v.integrity, (kind, v.to_dict())
        assert v.status != "PASS"
