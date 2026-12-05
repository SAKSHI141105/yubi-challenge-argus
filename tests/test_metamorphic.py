"""Metamorphic relations: transformations that must not change a verdict's
meaning (status, violated rules, unknown rules)."""
import copy

import pytest

from argus.generator import GenConfig, generate
from helpers import flat_events, judge, judge_calls, judge_text, to_jsonl

DAY = 86_400


@pytest.fixture(scope="module")
def corpus():
    # only DST-free zones so whole-day shifts are exact
    cfg = GenConfig(n_calls=250, seed=21, tzs=(("Asia/Kolkata", 0.6), ("Asia/Dubai", 0.2), ("Asia/Singapore", 0.2)),
                    p_lossy=0, asr_noise=0)
    calls, _ = generate(cfg)
    return calls


def meaning(v):
    return (v.status, tuple(sorted(v.violated_rules())), tuple(v.unknown_rules), tuple(v.integrity))


def _all(engine, calls):
    return {cid: meaning(v) for cid, v in judge_calls(engine, calls).items()}


def test_uppercase_and_trailing_punctuation(engine, corpus):
    mutated = copy.deepcopy(corpus)
    for c in mutated:
        for e in c["events"]:
            if e["text"]:
                e["text"] = e["text"].upper() + " !!!"
    assert _all(engine, mutated) == _all(engine, corpus)


def test_renaming_ids(engine, corpus):
    want = _all(engine, corpus)
    mutated = copy.deepcopy(corpus)
    for c in mutated:
        c["call_id"] = "renamed::" + c["call_id"][::-1]
        c["customer_id"] = "cust::" + c["customer_id"][::-1]
    got = _all(engine, mutated)
    assert {("renamed::" + k[::-1]): v for k, v in want.items()} == got


@pytest.mark.parametrize("days", [1, -3, 30])
def test_shift_all_timestamps_by_whole_days(engine, corpus, days):
    mutated = copy.deepcopy(corpus)
    for c in mutated:
        for e in c["events"]:
            e["ts"] += days * DAY
    assert _all(engine, mutated) == _all(engine, corpus)


def test_shuffled_arrival_of_flat_events(engine, corpus):
    import random
    want = _all(engine, corpus)
    lines = [l for c in corpus for l in flat_events(c)]
    random.Random(9).shuffle(lines)
    got = {cid: meaning(v) for cid, v in judge_text(engine, to_jsonl(lines)).items()}
    assert got == want


def test_customer_filler_after_call_start(engine, corpus):
    """Inserting a neutral customer turn right after the first event shifts every
    later seq by one; no rule outcome may change (R01 counts agent turns; all
    response windows open later and move together)."""
    want = _all(engine, corpus)
    mutated = copy.deepcopy(corpus)
    for c in mutated:
        evs = c["events"]
        if not evs:
            continue
        filler = {"seq": 1, "ts": evs[0]["ts"] + 0.1, "speaker": "customer", "text": "Hello?"}
        for e in evs[1:]:
            e["seq"] += 1
        evs.insert(1, filler)
        c["expected_events"] = len(evs)
    assert _all(engine, mutated) == want
