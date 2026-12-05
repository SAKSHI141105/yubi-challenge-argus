"""Deterministic text tagger: transcript text -> set of intents.

Pipeline per utterance
  1. NFKC + lowercase
  2. split into clauses on , . ; : ! ? and newline      (BEFORE matching)
  3. per clause: delete apostrophes, other punctuation -> space,
     collapse 3+ repeated characters to 2, split on whitespace
  4. ASR-noise recovery: a token of length >= min_token_len that is not in the
     lexicon vocabulary is replaced by the UNIQUE vocabulary word within one
     edit (insert / delete / substitute / adjacent transpose). Ambiguous
     tokens are left alone. Candidates come from a delete-1 index and are
     verified with an exact OSA distance.
  5. contiguous phrase match, indexed by first token
  6. negation guard (negatable intents only): a negator within N tokens
     before the phrase, inside the same clause, suppresses that occurrence
  7. speaker constraint

Everything is a pure function of (text, speaker) and the lexicon, so results
are cached with an LRU cache and are identical across runs and processes.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Mapping, Optional

import yaml

from .schema import SPEAKERS

_CLAUSE_SPLIT = re.compile(r"[,.;:!?\n\r]+")
_APOSTROPHES = re.compile(r"['‘’ʼ`]")
_NON_WORD = re.compile(r"[\W_]+")
_REPEATS = re.compile(r"(.)\1{2,}")


class LexiconError(ValueError):
    pass


def normalize_clause(clause: str) -> list[str]:
    clause = _APOSTROPHES.sub("", clause)
    clause = _NON_WORD.sub(" ", clause)
    clause = _REPEATS.sub(r"\1\1", clause)
    return clause.split()


def split_clauses(text: str) -> list[list[str]]:
    text = unicodedata.normalize("NFKC", text).lower()
    out = []
    for clause in _CLAUSE_SPLIT.split(text):
        toks = normalize_clause(clause)
        if toks:
            out.append(toks)
    return out


def normalize(text: str) -> str:
    """Whole-text normal form (used for phrases and for display)."""
    return " ".join(" ".join(c) for c in split_clauses(text))


def osa_distance_le1(a: str, b: str) -> bool:
    """True iff optimal-string-alignment distance(a, b) <= 1."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        diff = [i for i in range(la) if a[i] != b[i]]
        if len(diff) == 1:
            return True
        if len(diff) == 2:
            i, j = diff
            return j == i + 1 and a[i] == b[j] and a[j] == b[i]
        return False
    if la > lb:
        a, b, la, lb = b, a, lb, la
    # b is one longer: deleting one char of b must give a
    i = 0
    while i < la and a[i] == b[i]:
        i += 1
    return a[i:] == b[i + 1:]


def _deletes(word: str) -> set[str]:
    return {word[:i] + word[i + 1:] for i in range(len(word))}


@dataclass(frozen=True)
class Intent:
    name: str
    speakers: frozenset
    negatable: bool
    phrases: tuple  # tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class Lexicon:
    intents: Mapping[str, Intent]
    negators: frozenset
    negation_window: int
    min_token_len: int
    no_fuzz: frozenset
    digest: str
    languages: frozenset = frozenset()   # extra languages this lexicon covers, e.g. {"hi"}

    def intent_speakers(self) -> dict[str, frozenset]:
        return {name: it.speakers for name, it in self.intents.items()}


def _read_merged(path: Path, seen: tuple = ()) -> dict:
    """Read a lexicon file; an optional top-level ``include: [file, ...]`` pulls in
    other lexicons first (paths relative to this file). Intents with the same
    name get their phrases appended (speakers/negatable come from the first
    definition), negators and no_fuzz are unioned. Used to add a language
    without touching the frozen English file."""
    path = Path(path).resolve()
    if path in seen:
        raise LexiconError(f"lexicon include cycle at {path}")
    with open(path, "r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if not isinstance(raw, dict) or "include" not in raw:
        return raw
    inc = raw.pop("include")
    if not isinstance(inc, list) or not all(isinstance(x, str) for x in inc):
        raise LexiconError("lexicon: include must be a list of file names")
    merged: dict = {}
    for name in inc:
        merged = _merge(merged, _read_merged(path.parent / name, seen + (path,)))
    return _merge(merged, raw)


def _merge(base: dict, extra: dict) -> dict:
    if not base:
        return extra
    out = {**base, **{k: v for k, v in extra.items() if k not in ("intents", "negators", "no_fuzz", "languages")}}
    for key in ("negators", "no_fuzz", "languages"):
        out[key] = list(dict.fromkeys([*(base.get(key) or []), *(extra.get(key) or [])]))
    intents = {k: dict(v) for k, v in (base.get("intents") or {}).items()}
    for name, spec in (extra.get("intents") or {}).items():
        if name in intents and isinstance(spec, dict):
            have = {tuple(c[0]) for c in (split_clauses(p) for p in intents[name].get("phrases", [])
                                          if isinstance(p, str)) if len(c) == 1}
            merged = list(intents[name].get("phrases", []))
            for p in spec.get("phrases", []):   # skip phrases that normalise to one already present
                key = split_clauses(p) if isinstance(p, str) else None
                if key and len(key) == 1 and tuple(key[0]) in have:
                    continue
                if key and len(key) == 1:
                    have.add(tuple(key[0]))
                merged.append(p)
            intents[name]["phrases"] = merged
        else:
            intents[name] = spec
    out["intents"] = intents
    return out


def load_lexicon(path: str | Path) -> Lexicon:
    return lexicon_from_dict(_read_merged(Path(path)))


def lexicon_from_dict(raw: object) -> Lexicon:
    errors: list[str] = []
    if not isinstance(raw, dict):
        raise LexiconError("lexicon: top level must be a mapping")
    intents_raw = raw.get("intents")
    if not isinstance(intents_raw, dict) or not intents_raw:
        raise LexiconError("lexicon: 'intents' must be a non-empty mapping")
    window = raw.get("negation_window", 3)
    if not isinstance(window, int) or isinstance(window, bool) or not 0 <= window <= 10:
        errors.append("lexicon: negation_window must be an integer in 0..10")
        window = 3
    fuzzy = raw.get("fuzzy") or {}
    min_len = fuzzy.get("min_token_len", 5) if isinstance(fuzzy, dict) else 5
    if not isinstance(min_len, int) or isinstance(min_len, bool) or min_len < 3:
        errors.append("lexicon: fuzzy.min_token_len must be an integer >= 3")
        min_len = 5
    def _word_list(key: str) -> frozenset:
        vals = raw.get(key) or []
        if not isinstance(vals, list):
            errors.append(f"lexicon: {key} must be a list")
            return frozenset()
        out = set()
        for v in vals:
            # Reject instead of str()-coercing: YAML 1.1 turns a bare `no` into False.
            if not isinstance(v, str):
                errors.append(f"lexicon: {key} entry {v!r} is not a string (quote it in YAML)")
                continue
            toks = normalize_clause(v)
            if len(toks) != 1:
                errors.append(f"lexicon: {key} entry {v!r} must be a single word")
                continue
            out.add(toks[0])
        return frozenset(out)

    languages = frozenset(x for x in (raw.get("languages") or []) if isinstance(x, str))
    negators = _word_list("negators")
    no_fuzz = _word_list("no_fuzz")

    intents: dict[str, Intent] = {}
    for name, spec in intents_raw.items():
        where = f"lexicon intent '{name}'"
        if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", name):
            errors.append(f"{where}: name must be lower_snake_case")
            continue
        if not isinstance(spec, dict):
            errors.append(f"{where}: must be a mapping")
            continue
        unknown = set(spec) - {"speakers", "negatable", "phrases"}
        if unknown:
            errors.append(f"{where}: unknown keys {sorted(unknown)}")
        speakers = spec.get("speakers")
        if not isinstance(speakers, list) or not speakers or any(s not in SPEAKERS for s in speakers):
            errors.append(f"{where}: speakers must be a non-empty subset of {list(SPEAKERS)}")
            continue
        negatable = spec.get("negatable", False)
        if not isinstance(negatable, bool):
            errors.append(f"{where}: negatable must be true/false")
            continue
        phrases_raw = spec.get("phrases")
        if not isinstance(phrases_raw, list) or not phrases_raw:
            errors.append(f"{where}: phrases must be a non-empty list")
            continue
        phrases = []
        for p in phrases_raw:
            if not isinstance(p, str):
                errors.append(f"{where}: phrase {p!r} is not a string")
                continue
            clauses = split_clauses(p)
            if len(clauses) != 1:
                errors.append(f"{where}: phrase {p!r} must be one non-empty clause")
                continue
            toks = tuple(clauses[0])
            if toks in phrases:
                errors.append(f"{where}: duplicate phrase {p!r}")
                continue
            phrases.append(toks)
        intents[name] = Intent(name, frozenset(speakers), negatable, tuple(phrases))
    if errors:
        raise LexiconError("\n".join(errors))
    canonical = json.dumps(
        {
            "intents": {k: [sorted(v.speakers), v.negatable, [list(p) for p in v.phrases]] for k, v in sorted(intents.items())},
            "negators": sorted(negators),
            "window": window,
            "min_len": min_len,
            "no_fuzz": sorted(no_fuzz),
        },
        sort_keys=True,
    )
    if languages:  # only when present, so the default English digest is unchanged
        canonical += json.dumps(sorted(languages))
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    return Lexicon(intents, negators, window, min_len, no_fuzz, digest, languages)


class Tagger:
    """Compiled lexicon. ``tag(text, speaker)`` is LRU-cached and deterministic."""

    def __init__(self, lexicon: Lexicon, cache_size: int = 1 << 16):
        self.lexicon = lexicon
        self._by_first: dict[str, list[tuple[tuple[str, ...], str, bool]]] = {}
        vocab: set[str] = set()
        for it in lexicon.intents.values():
            for phrase in it.phrases:
                self._by_first.setdefault(phrase[0], []).append((phrase, it.name, it.negatable))
                vocab.update(phrase)
        # longest phrases first so evidence spans are maximal (matching is a set anyway)
        for lst in self._by_first.values():
            lst.sort(key=lambda x: -len(x[0]))
        self.vocab = frozenset(vocab)
        self._del_index: dict[str, set[str]] = {}
        for w in self.vocab:
            for key in {w} | _deletes(w):
                self._del_index.setdefault(key, set()).add(w)
        self._speakers = {name: it.speakers for name, it in lexicon.intents.items()}
        self.tag = lru_cache(maxsize=cache_size)(self._tag_uncached)
        self.correct = lru_cache(maxsize=cache_size)(self._correct_uncached)

    # -- ASR noise recovery -------------------------------------------------
    def _correct_uncached(self, tok: str) -> str:
        lex = self.lexicon
        if len(tok) < lex.min_token_len or tok in self.vocab or tok in lex.no_fuzz or not tok.isalpha():  # MUT: len(tok) < lex.min_token_len -> len(tok) <= lex.min_token_len
            return tok
        cands: set[str] = set()
        for key in {tok} | _deletes(tok):
            hit = self._del_index.get(key)
            if hit:
                cands |= hit
        cands = {w for w in cands if osa_distance_le1(tok, w)}
        if len(cands) == 1:  # MUT: len(cands) == 1 -> len(cands) >= 1
            return next(iter(cands))
        return tok  # none or ambiguous: never guess

    # -- matching -------------------------------------------------------------
    def matches(self, text: str, speaker: str) -> list[tuple[str, str]]:
        """All (intent, matched phrase) pairs after speaker and negation filters."""
        out: list[tuple[str, str]] = []
        lex = self.lexicon
        for raw_clause in split_clauses(text):
            toks = [self.correct(t) for t in raw_clause]
            n = len(toks)
            for i, tok in enumerate(toks):
                cands = self._by_first.get(tok)
                if not cands:
                    continue
                for phrase, intent, negatable in cands:
                    k = len(phrase)
                    if i + k > n or tuple(toks[i:i + k]) != phrase:
                        continue
                    if speaker not in self._speakers[intent]:
                        continue
                    if negatable and lex.negation_window:
                        window = toks[max(0, i - lex.negation_window):i]  # MUT: i - lex.negation_window -> i - lex.negation_window + 1
                        if any(w in lex.negators for w in window):
                            continue
                    out.append((intent, " ".join(phrase)))
        return out

    def _tag_uncached(self, text: str, speaker: str) -> frozenset:
        if not text:
            return frozenset()
        return frozenset(intent for intent, _ in self.matches(text, speaker))

    def cache_info(self):
        return self.tag.cache_info()


def build_tagger(lexicon_path: str | Path, cache_size: int = 1 << 16) -> Tagger:
    return Tagger(load_lexicon(lexicon_path), cache_size=cache_size)


def iter_vocab_tokens(lexicon: Lexicon) -> Iterable[str]:
    for it in lexicon.intents.values():
        for p in it.phrases:
            yield from p


__all__ = [
    "Lexicon",
    "LexiconError",
    "Tagger",
    "build_tagger",
    "load_lexicon",
    "lexicon_from_dict",
    "normalize",
    "split_clauses",
    "osa_distance_le1",
]
