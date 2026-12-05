"""Language guard: a call Argus cannot read must never PASS.

The tagger understands English only. Text in another language matches none of
its phrases, so a threat or an ignored stop request spoken in Hindi, Tamil or
Spanish would be invisible and the call could pass. This module detects text
that is not English and raises the ``unsupported_language`` integrity flag,
which blocks PASS (the call becomes UNKNOWN, or stays FAIL if a rule already
failed) and routes it to the review queue.

It is a conservative detector, not a language identifier:
  * non-Latin script (Devanagari, Tamil, Arabic, CJK, ...) in an utterance, or
  * a Latin-script utterance with at least two common function words of another
    language and more of them than English ones (romanised Hindi, Spanish, ...).
Short or ambiguous utterances are left alone, so a rare false flag only costs a
human review, never a missed violation.
"""
from __future__ import annotations

import re
import unicodedata

FLAG_UNSUPPORTED_LANGUAGE = "unsupported_language"

NON_LATIN_SHARE = 0.30
MIN_FOREIGN_HITS = 2

# Common English function words, used only to outvote a few accidental matches
# (names or loan words such as "bank" or "do" that also exist in other languages).
ENGLISH_FUNCTION_WORDS = frozenset("""
a an the and or but if so as of to in on at by for with from about is are was were be been am
do does did have has had will would can could may not no yes i me my we us our you your he
she her it its they them their this that these those there here what when where who which
how why all any some please thank thanks hello hi okay ok sir madam
""".split())

# Latin-script text is judged by POSITIVE evidence: common function words of the
# languages we most expect on calls (romanised Hindi, Spanish, French, Portuguese,
# German, Indonesian). Telegraphic English ("SYSTEM identity verified") has none
# of them, so it is never mistaken for a foreign language.
HINDI_LATIN_WORDS = frozenset("""
main mein hum tum aap aapka aapki mera meri mujhe mujhko hai hain hoon ho tha thi nahi nahin mat
karo karna kar kiya ka ki ke ko se par aur ya agar toh kya kyun kab kahan abhi jaldi warna
paisa paise rupaye dena dijiye bhej denge dunga band bolo bol raha rahi rahe haan namaste
""".split())

OTHER_LATIN_WORDS = frozenset("""
el la los las un una es son esta este por para con sin pero como que usted yo mi su gracias hola
buenos dias cuenta pago llamada
le les des du une est sont pour avec sans mais vous je mon votre merci bonjour compte appel
uma os as nao sim voce obrigado ola conta ligacao
der die das und ist sind nicht ich sie ihr mit fuer aber danke guten tag konto anruf
yang dan di ke dari untuk dengan tidak saya anda terima kasih selamat
""".split())

_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


def _is_latin(ch: str) -> bool:
    try:
        return unicodedata.name(ch).startswith("LATIN")
    except ValueError:
        return False


def _is_devanagari(ch: str) -> bool:
    try:
        return unicodedata.name(ch).startswith("DEVANAGARI")
    except ValueError:
        return False


def foreign_kind(text: str) -> str | None:
    """None for English or unclear text; else "devanagari", "script" (any other
    non-Latin script), "hindi_latin" (romanised Hindi) or "other" (another
    Latin-script language)."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return None
    if sum(1 for c in letters if not _is_latin(c)) / len(letters) >= NON_LATIN_SHARE:
        deva = sum(1 for c in letters if _is_devanagari(c))
        return "devanagari" if deva / len(letters) >= NON_LATIN_SHARE else "script"
    words = [w.lower() for w in _WORD.findall(text)]
    english = sum(1 for w in words if w in ENGLISH_FUNCTION_WORDS)
    hindi = sum(1 for w in words if w in HINDI_LATIN_WORDS)
    other = sum(1 for w in words if w in OTHER_LATIN_WORDS)
    if hindi >= MIN_FOREIGN_HITS and hindi > english and hindi >= other:
        return "hindi_latin"
    if other >= MIN_FOREIGN_HITS and other > english:
        return "other"
    return None


def is_foreign(text: str) -> bool:
    """True when this utterance is clearly not English."""
    return foreign_kind(text) is not None


class LanguageGuard:
    """Collects, per call, whether any utterance was not English."""
    __slots__ = ("foreign", "seen", "covered")

    def __init__(self, covered: frozenset = frozenset()) -> None:
        self.foreign = 0
        self.seen = 0
        self.covered = covered   # languages the active lexicon was written for, e.g. {"hi"}

    def see(self, text: str, understood: bool = False) -> None:
        """``understood``: the tagger recognised an intent in it. The lexicon
        deliberately covers some romanised Hindi, so recognised romanised Hindi is
        not a blind spot; any other foreign text is flagged even if a fuzzy match
        fired, because a partial match does not mean the sentence was understood."""
        self.seen += 1
        kind = foreign_kind(text)
        known = kind == "hindi_latin" or (kind == "devanagari" and "hi" in self.covered)
        if kind is not None and not (known and understood):
            self.foreign += 1

    @property
    def unsupported(self) -> bool:
        return self.foreign > 0
