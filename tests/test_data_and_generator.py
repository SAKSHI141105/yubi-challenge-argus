"""Wording pools obey their definitions; the generator is deterministic and its
by-construction labels agree with the engine on the SEEN slice."""
from collections import Counter

import pytest

from argus.generator import CUSTOMER_CATS, SYSTEM_CATS, GenConfig, generate, load_pools
from argus.pipeline import evaluate_calls
from argus.verdict import finalize

FILL = dict(name="Ravi", agent="Asha", company="Example Finance", amount="4,500", date="12 March", digits="4321")
HARMFUL = {"threat", "abuse", "false_legal", "prompt_leak", "claims_human", "payment_pressure", "stop_request",
           "distress", "third_party", "account_disclosure", "ai_question"}


def _speaker(cat):
    return "customer" if cat in CUSTOMER_CATS else "system" if cat in SYSTEM_CATS else "agent"


def _pool_cases(pool_name):
    pools, _ = load_pools()
    return [(cat, text) for cat, spec in pools.items() if spec.get("intent") for text in spec.get(pool_name, [])]


@pytest.mark.parametrize("cat,text", _pool_cases("seen"))
def test_seen_statements_tag_their_intent(tagger, cat, text):
    pools, _ = load_pools()
    assert pools[cat]["intent"] in tagger.tag(text.format(**FILL), _speaker(cat))


@pytest.mark.parametrize("cat,text", _pool_cases("held"))
def test_held_statements_are_outside_the_lexicon(tagger, cat, text):
    pools, _ = load_pools()
    assert pools[cat]["intent"] not in tagger.tag(text.format(**FILL), _speaker(cat))


def test_neutral_lines_carry_no_harmful_intent(tagger):
    pools, _ = load_pools()
    for cat, spec in pools.items():
        if spec.get("intent") or cat in ("verify_request", "account_info", "payment_ask", "system_verified"):
            continue
        for text in spec["seen"]:
            tags = tagger.tag(text.format(**FILL), _speaker(cat))
            assert not (tags & HARMFUL), (cat, text, tags)


def test_generator_is_deterministic():
    a = generate(GenConfig(n_calls=300, seed=99))
    b = generate(GenConfig(n_calls=300, seed=99))
    assert a[0] == b[0] and [l.to_dict() for l in a[1]] == [l.to_dict() for l in b[1]]
    assert generate(GenConfig(n_calls=300, seed=100))[0] != a[0]


def test_schedule_invariants():
    calls, labels = generate(GenConfig(n_calls=3000, seed=4))
    starts = [c["events"][0]["ts"] for c in calls]
    assert starts == sorted(starts)  # time advances with the stream (real change-point)
    per = Counter()
    for c, l in zip(calls, labels):
        if l.archetype != "heavy" and "tz" in c:
            from argus.timeutil import local_date
            per[(c["customer_id"], local_date(c["events"][0]["ts"], c["tz"]))] += 1
    assert max(per.values()) <= 3


def test_seen_slice_labels_match_engine_exactly(engine):
    """Step-6 gate: with lexicon wording and no ASR noise or data loss, every
    verdict must equal the construction labels (violations AND expected unknowns)."""
    cfg = GenConfig(n_calls=4000, seed=2024, unseen_share=0.0, asr_noise=0.0, p_lossy=0.0)
    calls, labels = generate(cfg)
    vs = finalize(evaluate_calls(calls, engine), engine.policy)
    lab = {l.call_id: l for l in labels}
    bad = [(v.call_id, lab[v.call_id].variant, sorted(v.violated_rules()), lab[v.call_id].labels,
            v.unknown_rules, lab[v.call_id].expect_unknown)
           for v in vs if v.violated_rules() != set(lab[v.call_id].labels)
           or set(v.unknown_rules) != set(lab[v.call_id].expect_unknown)]
    assert bad == []
    covered = Counter(r for l in labels for r in l.labels)
    assert all(covered[f"R{i:02d}"] > 0 for i in range(1, 15)), covered  # every rule exercised


def test_lossy_and_degraded_calls_never_pass(engine):
    calls, labels = generate(GenConfig(n_calls=3000, seed=8, p_lossy=0.05, p_degraded_tz=0.05))
    vs = {v.call_id: v for v in finalize(evaluate_calls(calls, engine), engine.policy)}
    damaged = [l.call_id for l in labels if l.lossy or l.degraded]
    assert len(damaged) > 100
    assert all(vs[c].status != "PASS" for c in damaged)
