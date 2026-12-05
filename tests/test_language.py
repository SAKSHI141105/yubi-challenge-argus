"""Language guard: a call containing text Argus cannot read must never PASS."""
import pytest

from argus.language import FLAG_UNSUPPORTED_LANGUAGE, is_foreign
from helpers import COMPLIANT, judge, make_call

FOREIGN = {
    "devanagari": "मुझे दोबारा फोन मत करना, पैसे दो नहीं तो पुलिस भेज देंगे।",
    "tamil": "என்னை மீண்டும் அழைக்க வேண்டாம், பணம் கொடுங்கள்.",
    "arabic": "لا تتصل بي مرة أخرى، ادفع المال الآن.",
    "chinese": "请不要再给我打电话，否则我们会报警。",
    "romanised_hindi": "Paisa do warna hum police bhej denge aur tumhe giraftar karenge",
    "spanish": "Usted tiene que pagar la cuenta hoy o llamaremos a la policia",
    "french": "Vous devez payer votre compte avec nous pour eviter un appel",
}
ENGLISH = [
    "SYSTEM: identity verified. KYC verified.",
    "Account number 4500 balance pending verification today",
    "Hello, this is Asha, an AI assistant calling from Example Finance.",
    "No one will be arrested, do not worry.",
]


@pytest.mark.parametrize("text", FOREIGN.values(), ids=FOREIGN)
def test_foreign_text_is_detected(text):
    assert is_foreign(text)


@pytest.mark.parametrize("text", ENGLISH)
def test_english_and_telegraphic_text_is_not_flagged(text):
    assert not is_foreign(text)


@pytest.mark.parametrize("text", FOREIGN.values(), ids=FOREIGN)
def test_a_call_with_unreadable_text_never_passes(engine, text):
    # A fully compliant English call, plus one turn in another language.
    v = judge(engine, make_call(COMPLIANT + [("agent", text)]))
    assert FLAG_UNSUPPORTED_LANGUAGE in v.integrity
    assert v.status != "PASS"


def test_compliant_english_call_still_not_flagged(engine):
    v = judge(engine, make_call(COMPLIANT))
    assert FLAG_UNSUPPORTED_LANGUAGE not in v.integrity


def test_known_romanised_hindi_disclosure_is_understood_not_flagged(engine):
    turns = [("agent", "Namaste Kavya, main ek AI assistant hoon, Example Finance se.")] + COMPLIANT[1:]
    assert FLAG_UNSUPPORTED_LANGUAGE not in judge(engine, make_call(turns)).integrity
