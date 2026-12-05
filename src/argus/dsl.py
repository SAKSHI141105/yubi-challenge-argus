"""Policy DSL: YAML rules -> validated, compiled rule objects.

A policy is *data*. Each rule has a ``kind`` (a finite-trace property
template) plus predicates over events. Predicates:

    {intent: <name>}         event carries the intent (from the tagger)
    {tool: <name>}           event is a tool call with that tool name
    {speaker: <s>}           event speaker is s
    {any_of: [p, ...]}       disjunction
    {all_of: [p, ...]}       conjunction
    {not: p}                 negation

Static analysis rejects, with a precise message, anything that could make a
rule silently meaningless: unknown kinds or keys, wrong types, unknown
intents, predicates that can never match (speaker sets with an empty
intersection), a requires_prior rule whose prior equals its trigger, window
bounds out of order, a meta field of the wrong type, duplicate ids, ...
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

import yaml

from .schema import META_TYPES, SPEAKERS
from .timeutil import parse_hms

Pred = Callable[[Any, frozenset], bool]

ALL_SPEAKERS = frozenset(SPEAKERS)
SEVERITIES = ("low", "medium", "high", "critical")

# kind -> (required keys, optional keys)
KIND_FIELDS: dict[str, tuple[frozenset, frozenset]] = {
    "forbid": (frozenset({"predicate"}), frozenset()),
    "forbid_after": (frozenset({"trigger", "predicate"}), frozenset()),
    "requires_prior": (frozenset({"trigger", "prior"}), frozenset({"soft_cue"})),
    "first_n_agent_turns": (frozenset({"n", "predicate"}), frozenset({"soft_cue"})),
    "response": (frozenset({"trigger", "response", "n"}), frozenset({"forbid_between", "soft_cue"})),
    "tool_limit": (frozenset({"tool", "arg", "max"}), frozenset()),
    "call_start_window": (frozenset({"lo", "hi"}), frozenset()),
    "meta_forbid": (frozenset({"field", "value"}), frozenset()),
    "call_frequency_cap": (frozenset({"max_calls"}), frozenset()),
}
COMMON_REQUIRED = frozenset({"id", "kind", "title", "rationale", "severity"})
COMMON_OPTIONAL = frozenset({"enabled"})
PREDICATE_KEYS = ("predicate", "trigger", "prior", "response", "forbid_between", "soft_cue")
# Kinds whose violations are monotone evidence: an observed violation stays a
# violation even if other events of the call were lost.
MONOTONE_KINDS = frozenset({"forbid", "forbid_after", "tool_limit", "meta_forbid"})
CROSS_CALL_KINDS = frozenset({"call_frequency_cap"})


class PolicyError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("policy rejected:\n  - " + "\n  - ".join(errors))


@dataclass(frozen=True)
class Rule:
    id: str
    kind: str
    title: str
    rationale: str
    severity: str
    spec: Mapping[str, Any]  # the raw (validated) spec, used by the reference evaluator
    n: Optional[int] = None
    predicate: Optional[Pred] = None
    trigger: Optional[Pred] = None
    prior: Optional[Pred] = None
    response: Optional[Pred] = None
    forbid_between: Optional[Pred] = None
    soft_cue: Optional[Pred] = None
    tool: Optional[str] = None
    arg: Optional[str] = None
    max: Optional[float] = None
    lo: Optional[int] = None
    hi: Optional[int] = None
    field: Optional[str] = None
    value: Any = None
    max_calls: Optional[int] = None


@dataclass(frozen=True)
class Policy:
    rules: tuple
    version: str
    digest: str
    warnings: tuple = field(default_factory=tuple)

    def rule(self, rule_id: str) -> Rule:
        for r in self.rules:
            if r.id == rule_id:
                return r
        raise KeyError(rule_id)

    @property
    def rule_ids(self) -> list[str]:
        return [r.id for r in self.rules]


# ---------------------------------------------------------------------------
# predicates
# ---------------------------------------------------------------------------

def _pred_speakers(p: Any, intents: Mapping[str, frozenset], where: str, errors: list[str]) -> frozenset:
    """Validate predicate structure; return the set of speakers it can match."""
    if not isinstance(p, dict) or len(p) != 1:
        errors.append(f"{where}: predicate must be a mapping with exactly one key, got {p!r}")
        return frozenset()
    (key, val), = p.items()
    if key == "intent":
        if val not in intents:
            errors.append(f"{where}: unknown intent {val!r}")
            return frozenset()
        return frozenset(intents[val])
    if key == "tool":
        if not isinstance(val, str) or not val:
            errors.append(f"{where}: tool must be a non-empty string")
            return frozenset()
        return ALL_SPEAKERS
    if key == "speaker":
        if val not in SPEAKERS:
            errors.append(f"{where}: speaker must be one of {list(SPEAKERS)}")
            return frozenset()
        return frozenset({val})
    if key in ("any_of", "all_of"):
        if not isinstance(val, list) or not val:
            errors.append(f"{where}: {key} needs a non-empty list")
            return frozenset()
        sets = [_pred_speakers(c, intents, f"{where}.{key}[{i}]", errors) for i, c in enumerate(val)]
        if key == "any_of":
            return frozenset().union(*sets)
        out = ALL_SPEAKERS
        for s in sets:
            out &= s
        return out
    if key == "not":
        _pred_speakers(val, intents, f"{where}.not", errors)
        return ALL_SPEAKERS  # conservative over-approximation
    errors.append(f"{where}: unknown predicate key {key!r}")
    return frozenset()


def compile_predicate(p: Mapping[str, Any]) -> Pred:
    (key, val), = p.items()
    if key == "intent":
        return lambda ev, tags, _v=val: _v in tags
    if key == "tool":
        return lambda ev, tags, _v=val: ev.tool == _v
    if key == "speaker":
        return lambda ev, tags, _v=val: ev.speaker == _v
    if key == "any_of":
        subs = tuple(compile_predicate(c) for c in val)
        return lambda ev, tags, _s=subs: any(f(ev, tags) for f in _s)
    if key == "all_of":
        subs = tuple(compile_predicate(c) for c in val)
        return lambda ev, tags, _s=subs: all(f(ev, tags) for f in _s)
    if key == "not":
        sub = compile_predicate(val)
        return lambda ev, tags, _f=sub: not _f(ev, tags)
    raise ValueError(f"unknown predicate key {key!r}")  # unreachable after validation


def _canon(x: Any) -> str:
    return json.dumps(x, sort_keys=True, default=str)


# ---------------------------------------------------------------------------
# rules
# ---------------------------------------------------------------------------

def _is_int(x: Any) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def compile_rule(spec: Any, intents: Mapping[str, frozenset], where: str = "rule") -> tuple[Optional[Rule], list[str], list[str]]:
    """Validate and compile one rule spec. Returns (rule|None, errors, warnings)."""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(spec, dict):
        return None, [f"{where}: rule must be a mapping"], []
    rid = spec.get("id")
    if isinstance(rid, str):
        where = f"{where} ({rid})"
    kind = spec.get("kind")
    if kind not in KIND_FIELDS:
        return None, [f"{where}: unknown kind {kind!r}; expected one of {sorted(KIND_FIELDS)}"], []
    required, optional = KIND_FIELDS[kind]
    keys = set(spec)
    missing = (COMMON_REQUIRED | required) - keys
    if missing:
        errors.append(f"{where}: missing required field(s) {sorted(missing)} for kind {kind}")
    extra = keys - COMMON_REQUIRED - COMMON_OPTIONAL - required - optional
    if extra:
        errors.append(f"{where}: field(s) {sorted(extra)} not allowed for kind {kind}")
    if errors:
        return None, errors, warnings

    if not isinstance(rid, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{1,15}", rid):
        errors.append(f"{where}: id must match [A-Z][A-Z0-9_]{{1,15}}")
    for k in ("title", "rationale"):
        if not isinstance(spec[k], str) or not spec[k].strip():
            errors.append(f"{where}: {k} must be a non-empty string")
    if spec["severity"] not in SEVERITIES:
        errors.append(f"{where}: severity must be one of {list(SEVERITIES)}")
    if "enabled" in spec and not isinstance(spec["enabled"], bool):
        errors.append(f"{where}: enabled must be true/false")

    speakers: dict[str, frozenset] = {}
    for pk in PREDICATE_KEYS:
        if pk in spec:
            before = len(errors)
            s = _pred_speakers(spec[pk], intents, f"{where}.{pk}", errors)
            if len(errors) == before and not s:
                errors.append(f"{where}.{pk}: predicate can never match any speaker (empty speaker intersection)")
            speakers[pk] = s

    kw: dict[str, Any] = {}
    if kind in ("first_n_agent_turns", "response"):
        n = spec["n"]
        if not _is_int(n) or not 1 <= n <= 1000:
            errors.append(f"{where}: n must be an integer in 1..1000")
        kw["n"] = n
    if kind == "first_n_agent_turns" and "predicate" in speakers and speakers["predicate"] and "agent" not in speakers["predicate"]:
        errors.append(f"{where}.predicate: first_n_agent_turns predicate can never match an agent turn")
    if kind == "requires_prior" and _canon(spec["trigger"]) == _canon(spec["prior"]):
        errors.append(f"{where}: prior equals trigger; an event cannot satisfy itself, so every trigger would violate")
    if kind == "response" and _canon(spec["trigger"]) == _canon(spec["response"]):
        warnings.append(f"{where}: response equals trigger; a later trigger will satisfy an earlier one")
    if kind == "tool_limit":
        if not isinstance(spec["tool"], str) or not spec["tool"]:
            errors.append(f"{where}: tool must be a non-empty string")
        if not isinstance(spec["arg"], str) or not spec["arg"]:
            errors.append(f"{where}: arg must be a non-empty string")
        mx = spec["max"]
        if isinstance(mx, bool) or not isinstance(mx, (int, float)) or not math.isfinite(mx) or mx < 0:
            errors.append(f"{where}: max must be a finite non-negative number")
        kw.update(tool=spec["tool"], arg=spec["arg"], max=mx)
    if kind == "call_start_window":
        try:
            lo, hi = parse_hms(spec["lo"]), parse_hms(spec["hi"])
            if not lo < hi:
                errors.append(f"{where}: lo must be strictly before hi (window is [lo, hi), same local day)")
            kw.update(lo=lo, hi=hi)
        except ValueError as exc:
            errors.append(f"{where}: {exc}")
    if kind == "meta_forbid":
        fld, val = spec["field"], spec["value"]
        if fld not in META_TYPES:
            errors.append(f"{where}: field must be one of {sorted(META_TYPES)}")
        elif type(val) is not META_TYPES[fld]:
            errors.append(f"{where}: value for field {fld!r} must be of type {META_TYPES[fld].__name__}")
        kw.update(field=fld, value=val)
    if kind == "call_frequency_cap":
        mc = spec["max_calls"]
        if not _is_int(mc) or mc < 1:
            errors.append(f"{where}: max_calls must be a positive integer")
        kw["max_calls"] = mc
    if "soft_cue" in spec and "predicate" in spec and _canon(spec["soft_cue"]) == _canon(spec["predicate"]):
        warnings.append(f"{where}: soft_cue equals predicate and can never apply")

    if errors:
        return None, errors, warnings
    for pk in PREDICATE_KEYS:
        if pk in spec:
            kw[pk] = compile_predicate(spec[pk])
    rule = Rule(
        id=rid, kind=kind, title=spec["title"].strip(), rationale=" ".join(spec["rationale"].split()),
        severity=spec["severity"], spec=dict(spec), **kw,
    )
    return rule, errors, warnings


def compile_policy(raw: Any, intents: Mapping[str, frozenset]) -> Policy:
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(raw, dict):
        raise PolicyError(["policy: top level must be a mapping"])
    unknown_top = set(raw) - {"policy_version", "parameters_note", "rules"}
    if unknown_top:
        errors.append(f"policy: unknown top-level keys {sorted(unknown_top)}")
    version = raw.get("policy_version")
    if not isinstance(version, str) or not version:
        errors.append("policy: policy_version must be a non-empty string")
    rules_raw = raw.get("rules")
    if not isinstance(rules_raw, list) or not rules_raw:
        errors.append("policy: rules must be a non-empty list")
        raise PolicyError(errors)
    rules: list[Rule] = []
    seen: set[str] = set()
    for i, spec in enumerate(rules_raw):
        rule, errs, warns = compile_rule(spec, intents, where=f"rules[{i}]")
        errors.extend(errs)
        warnings.extend(warns)
        if rule is None:
            continue
        if rule.id in seen:
            errors.append(f"rules[{i}] ({rule.id}): duplicate rule id")
            continue
        seen.add(rule.id)
        if rule.spec.get("enabled", True):
            rules.append(rule)
    if errors:
        raise PolicyError(errors)
    digest = hashlib.sha256(_canon(raw).encode()).hexdigest()
    return Policy(rules=tuple(rules), version=version, digest=digest, warnings=tuple(warnings))


def load_policy(path: str | Path, intents: Mapping[str, frozenset]) -> Policy:
    with open(path, "r", encoding="utf-8") as fh:
        try:
            raw = yaml.safe_load(fh)
        except yaml.YAMLError as exc:
            raise PolicyError([f"policy: invalid YAML: {exc}"]) from exc
    return compile_policy(raw, intents)
