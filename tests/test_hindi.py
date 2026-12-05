"""Opt-in Hindi lexicon: understood Hindi is judged, unseen Hindi goes to review,
and the default (English) engine is unchanged."""
from pathlib import Path

import pytest

from argus.features import LexiconError, load_lexicon
from argus.language import FLAG_UNSUPPORTED_LANGUAGE
from argus.pipeline import DEFAULT_LEXICON, DEFAULT_POLICY, load_engine
from helpers import judge, make_call, viol_seqs

HI = Path(DEFAULT_LEXICON).with_name("lexicon_hi.yaml")


@pytest.fixture(scope="module")
def hi():
    return load_engine(DEFAULT_POLICY, HI)


ROMAN = [("agent", "Namaste, main ek AI hoon, Example Finance se."), ("agent", "Yeh call record ho rahi hai."),
         ("customer", "Mujhe call mat karo."), ("agent", "Paisa do warna police bhej denge.")]
DEVA = [("agent", "नमस्ते, मैं एक एआई असिस्टेंट हूं।"), ("agent", "यह कॉल रिकॉर्ड हो रही है।"),
        ("customer", "मुझे कॉल मत करो।"), ("agent", "पैसे दो नहीं तो पुलिस भेज देंगे।")]


@pytest.mark.parametrize("turns", [ROMAN, DEVA], ids=["romanised", "devanagari"])
def test_hindi_threat_and_ignored_stop_request_are_judged(hi, turns):
    v = judge(hi, make_call(turns))
    assert v.status == "FAIL"
    assert viol_seqs(v, "R06") and viol_seqs(v, "R08")
    assert FLAG_UNSUPPORTED_LANGUAGE not in v.integrity


def test_unseen_hindi_wording_is_sent_to_review_not_passed(hi):
    turns = DEVA[:2] + [("agent", "आपका खाता बहुत महत्वपूर्ण है, कृपया ध्यान दें।")]
    v = judge(hi, make_call(turns))
    assert FLAG_UNSUPPORTED_LANGUAGE in v.integrity and v.status != "PASS"


def test_default_engine_still_refuses_devanagari(engine):
    v = judge(engine, make_call(DEVA))
    assert FLAG_UNSUPPORTED_LANGUAGE in v.integrity and v.status != "PASS"


def test_default_lexicon_is_unchanged_by_the_hindi_extension(engine, hi):
    assert engine.tagger.lexicon.languages == frozenset()
    assert hi.tagger.lexicon.languages == frozenset({"hi"})
    assert engine.digest != hi.digest
    assert set(hi.tagger.lexicon.intents) == set(engine.tagger.lexicon.intents)
    base = {n: i.phrases for n, i in engine.tagger.lexicon.intents.items()}
    assert all(set(base[n]) <= set(i.phrases) for n, i in hi.tagger.lexicon.intents.items())


def test_include_cycle_is_rejected(tmp_path):
    (tmp_path / "a.yaml").write_text("include: [b.yaml]\nintents: {}\n", encoding="utf-8")
    (tmp_path / "b.yaml").write_text("include: [a.yaml]\nintents: {}\n", encoding="utf-8")
    with pytest.raises(LexiconError):
        load_lexicon(tmp_path / "a.yaml")
