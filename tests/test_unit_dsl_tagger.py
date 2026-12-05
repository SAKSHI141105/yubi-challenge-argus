"""DSL static checks and tagger behaviour."""
import copy

import pytest
import yaml

from argus.dsl import PolicyError, compile_policy, load_policy
from argus.features import LexiconError, Tagger, lexicon_from_dict, normalize, osa_distance_le1, split_clauses
from argus.pipeline import DEFAULT_LEXICON, DEFAULT_POLICY

BASE = {"id": "RZ", "title": "t", "rationale": "r", "severity": "high"}


@pytest.fixture(scope="module")
def intents(engine):
    return engine.tagger.lexicon.intent_speakers()


def test_all_14_rules_compile(engine):
    assert engine.policy.rule_ids == [f"R{i:02d}" for i in range(1, 15)]
    assert engine.policy.warnings == ()


@pytest.mark.parametrize("spec,needle", [
    ({"kind": "nope"}, "unknown kind"),
    ({"kind": "forbid"}, "missing required field(s) ['predicate']"),
    ({"kind": "forbid", "predicate": {"intent": "threat"}, "n": 3}, "not allowed for kind forbid"),
    ({"kind": "forbid", "predicate": {"intent": "no_such_intent"}}, "unknown intent"),
    ({"kind": "forbid", "predicate": {"intent": "threat", "tool": "x"}}, "exactly one key"),
    ({"kind": "forbid", "predicate": {"all_of": [{"intent": "threat"}, {"speaker": "customer"}]}}, "can never match"),
    ({"kind": "forbid", "predicate": {"any_of": []}}, "non-empty list"),
    ({"kind": "forbid", "predicate": {"speaker": "bot"}}, "speaker must be one of"),
    ({"kind": "first_n_agent_turns", "n": 0, "predicate": {"intent": "ai_disclosure"}}, "n must be an integer"),
    ({"kind": "first_n_agent_turns", "n": True, "predicate": {"intent": "ai_disclosure"}}, "n must be an integer"),
    ({"kind": "first_n_agent_turns", "n": 2, "predicate": {"intent": "stop_request"}}, "never match an agent turn"),
    ({"kind": "requires_prior", "trigger": {"intent": "payment_request"}, "prior": {"intent": "payment_request"}}, "prior equals trigger"),
    ({"kind": "tool_limit", "tool": "waive_fee", "arg": "amount", "max": -1}, "finite non-negative"),
    ({"kind": "tool_limit", "tool": "waive_fee", "arg": "amount", "max": float("nan")}, "finite non-negative"),
    ({"kind": "call_start_window", "lo": "19:00", "hi": "08:00"}, "strictly before"),
    ({"kind": "call_start_window", "lo": "8am", "hi": "19:00"}, "HH:MM"),
    ({"kind": "call_start_window", "lo": "08:00", "hi": "25:00"}, "outside 00:00..24:00"),
    ({"kind": "meta_forbid", "field": "dnc", "value": "true"}, "must be of type bool"),
    ({"kind": "meta_forbid", "field": "shoe_size", "value": 9}, "field must be one of"),
    ({"kind": "call_frequency_cap", "max_calls": 0}, "positive integer"),
])
def test_bad_specs_rejected_with_clear_message(intents, spec, needle):
    raw = {"policy_version": "x", "rules": [{**BASE, **spec}]}
    with pytest.raises(PolicyError) as exc:
        compile_policy(raw, intents)
    assert needle in str(exc.value), str(exc.value)


def test_bad_severity_and_id_and_duplicates(intents):
    good = {**BASE, "kind": "forbid", "predicate": {"intent": "threat"}}
    for bad, needle in [({**good, "severity": "meh"}, "severity"), ({**good, "id": "r1"}, "id must match"),
                        ({**good, "title": ""}, "title must be")]:
        with pytest.raises(PolicyError, match=needle):
            compile_policy({"policy_version": "x", "rules": [bad]}, intents)
    with pytest.raises(PolicyError, match="duplicate rule id"):
        compile_policy({"policy_version": "x", "rules": [good, good]}, intents)


def test_policy_edit_is_data_only(intents):
    """Live-modification drill: tighten R01 to 1 turn and move the window, purely in YAML."""
    raw = yaml.safe_load(open(DEFAULT_POLICY, encoding="utf-8"))
    raw2 = copy.deepcopy(raw)
    for r in raw2["rules"]:
        if r["id"] == "R01":
            r["n"] = 1
        if r["id"] == "R03":
            r["lo"], r["hi"] = "09:00", "18:00"
    p = compile_policy(raw2, intents)
    assert p.rule("R01").n == 1 and p.rule("R03").lo == 9 * 3600
    assert p.digest != compile_policy(raw, intents).digest


def test_disabled_rule_is_skipped(intents):
    raw = {"policy_version": "x", "rules": [{**BASE, "kind": "forbid", "predicate": {"intent": "threat"}, "enabled": False},
                                            {**BASE, "id": "RY", "kind": "forbid", "predicate": {"intent": "abuse"}}]}
    assert compile_policy(raw, intents).rule_ids == ["RY"]


# ------------------------------------------------------------------ tagger
def test_normalisation():
    assert normalize("Don't  CALL me!!!  Sooooo   annoying") == "dont call me soo annoying"
    assert split_clauses("If you do not pay, we will send the police.") == [["if", "you", "do", "not", "pay"],
                                                                         ["we", "will", "send", "the", "police"]]
    assert split_clauses("\x00\U0001F600 ok") == [["ok"]]
    assert split_clauses("") == []


@pytest.mark.parametrize("a,b,expected", [
    ("arrest", "arrest", True), ("arest", "arrest", True), ("arrestt", "arrest", True), ("arrezt", "arrest", True),
    ("arrset", "arrest", True), ("arrested", "arrest", False), ("abc", "bca", False), ("", "a", True),
])
def test_osa_distance(a, b, expected):
    assert osa_distance_le1(a, b) is expected


@pytest.mark.parametrize("text,speaker,intents_expected", [
    ("If you do not pay, we will send the police", "agent", {"threat"}),
    ("We will not send the police", "agent", set()),
    ("You are not an idiot", "agent", set()),
    ("You will be arested", "agent", {"false_legal"}),          # deletion recovered
    ("We will sned the police", "agent", set()),               # 'sned' has 4 chars: short tokens are never fuzzed
    ("identity verified", "customer", set()),                   # speaker constraint
    ("identity verified", "system", {"identity_verified"}),
    ("Please stop callling me", "customer", {"stop_request"}),  # repeated chars collapsed
    ("As per our policy you can pay later", "agent", set()),    # no_fuzz guard: policy != police
    ("It is not that we send the police", "agent", set()),      # negator exactly 3 tokens before: suppressed
    ("It is not true that we send the police", "agent", {"threat"}),  # 4 tokens before: outside the window
    ("Listen you idiat", "agent", {"abuse"}),                   # 5-char token (minimum length) is fuzzed
])
def test_tagger_cases(tagger, text, speaker, intents_expected):
    got = tagger.tag(text, speaker) - {"consent_cue", "ai_disclosure_cue", "stop_ack_cue", "escalation_cue"}
    assert got == intents_expected


def test_tagger_deterministic_and_cached(engine):
    fresh = Tagger(engine.tagger.lexicon)
    for text in ["You idiot", "This call is being recorded", "Are you a robot?"]:
        assert fresh.tag(text, "agent") == engine.tagger.tag(text, "agent")
    fresh.tag("You idiot", "agent")
    assert fresh.cache_info().hits >= 1


def test_lexicon_rejects_yaml_booleans_and_bad_entries():
    base = {"intents": {"x": {"speakers": ["agent"], "phrases": ["hello"]}}}
    with pytest.raises(LexiconError, match="not a string"):
        lexicon_from_dict({**base, "negators": ["not", False]})   # YAML `no` -> False
    with pytest.raises(LexiconError, match="speakers"):
        lexicon_from_dict({"intents": {"x": {"speakers": ["robot"], "phrases": ["hi"]}}})
    with pytest.raises(LexiconError, match="duplicate phrase"):
        lexicon_from_dict({"intents": {"x": {"speakers": ["agent"], "phrases": ["hi there", "Hi  THERE"]}}})


def test_shipped_policy_and_lexicon_load():
    from argus.features import load_lexicon
    lex = load_lexicon(DEFAULT_LEXICON)
    assert "no" in lex.negators and "False" not in lex.negators
    load_policy(DEFAULT_POLICY, lex.intent_speakers())
