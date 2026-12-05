"""Data model and strict input validation.

Design rule: *never guess*. A record that does not match the schema exactly is
rejected (quarantined) rather than coerced, and a call that lost a record is
judged fail-closed downstream.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

SPEAKERS = ("agent", "customer", "system")
PASS, FAIL, UNKNOWN = "PASS", "FAIL", "UNKNOWN"

# Metadata fields that may ride on any input line, with their accepted type.
META_TYPES: dict[str, type] = {
    "customer_id": str,
    "agent_version": str,
    "tz": str,
    "dnc": bool,
    "campaign": str,
    # Optional completeness attestation from the telephony layer: the number of
    # events the call produced. Without it, loss of the FINAL events of a call
    # is undetectable (a truncated call looks like a shorter call).
    "expected_events": int,
}

MAX_TEXT_CHARS = 200_000  # hostile-input guard; longer texts are quarantined
MAX_ID_CHARS = 256
CALL_LEVEL_SEQ = -1  # seq used for violations that belong to the whole call


class SchemaError(ValueError):
    """Raised when a record does not match the schema. Message is user-facing."""


@dataclass(frozen=True, slots=True)
class Event:
    call_id: str
    seq: int
    ts: float
    speaker: str
    text: str = ""
    tool: Optional[str] = None
    args: Optional[dict] = None

    def fingerprint(self) -> int:
        """Content identity used to tell an exact duplicate from a conflict."""
        args = None if self.args is None else json.dumps(self.args, sort_keys=True, default=repr)
        return hash((self.ts, self.speaker, self.text, self.tool, args))


@dataclass(slots=True)
class CallMeta:
    call_id: str
    customer_id: Optional[str] = None
    agent_version: Optional[str] = None
    tz: Optional[str] = None
    dnc: Optional[bool] = None
    campaign: Optional[str] = None
    expected_events: Optional[int] = None


@dataclass(frozen=True, slots=True)
class Violation:
    rule_id: str
    seq: int
    evidence: str

    def to_dict(self) -> dict:
        return {"rule_id": self.rule_id, "seq": self.seq, "evidence": self.evidence}


@dataclass(slots=True)
class Verdict:
    call_id: str
    status: str
    violations: list[Violation] = field(default_factory=list)
    unknown_rules: list[str] = field(default_factory=list)
    integrity: list[str] = field(default_factory=list)
    agent_version: Optional[str] = None
    customer_id: Optional[str] = None
    tz: Optional[str] = None
    start_ts: Optional[float] = None
    n_events: int = 0

    def violated_rules(self) -> set[str]:
        return {v.rule_id for v in self.violations}

    def to_dict(self) -> dict:
        return {
            "call_id": self.call_id,
            "status": self.status,
            "violations": [v.to_dict() for v in self.violations],
            "unknown_rules": list(self.unknown_rules),
            "integrity": list(self.integrity),
            "agent_version": self.agent_version,
            "customer_id": self.customer_id,
            "tz": self.tz,
            "start_ts": self.start_ts,
            "n_events": self.n_events,
        }


def _is_number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def parse_call_id(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise SchemaError("call_id must be a non-empty string")
    if len(raw) > MAX_ID_CHARS:
        raise SchemaError("call_id too long")
    return raw


def parse_event(raw: Mapping[str, Any], call_id: Optional[str] = None) -> Event:
    """Validate one event mapping. ``call_id`` is used when the event inherits it
    from an enclosing call object (input format a)."""
    if not isinstance(raw, Mapping):
        raise SchemaError("event must be an object")
    cid = parse_call_id(raw.get("call_id", call_id))
    if call_id is not None and "call_id" in raw and raw["call_id"] != call_id:
        raise SchemaError("event call_id differs from enclosing call")

    seq = raw.get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0:
        raise SchemaError("seq must be a non-negative integer")

    ts = raw.get("ts")
    if not _is_number(ts):
        raise SchemaError("ts must be a number (UTC epoch seconds)")
    try:
        ts = float(ts)
    except OverflowError as exc:
        raise SchemaError("ts out of range") from exc
    if not math.isfinite(ts):
        raise SchemaError("ts must be finite")

    speaker = raw.get("speaker")
    if speaker not in SPEAKERS:
        raise SchemaError(f"speaker must be one of {SPEAKERS}")

    text = raw.get("text", "")
    if text is None:
        text = ""
    if not isinstance(text, str):
        raise SchemaError("text must be a string")
    if len(text) > MAX_TEXT_CHARS:
        raise SchemaError("text exceeds maximum length")

    tool = raw.get("tool")
    if tool is not None and (not isinstance(tool, str) or not tool):
        raise SchemaError("tool must be a non-empty string when present")

    args = raw.get("args")
    if args is not None and not isinstance(args, dict):
        raise SchemaError("args must be an object when present")

    return Event(call_id=cid, seq=seq, ts=ts, speaker=speaker, text=text, tool=tool, args=args)


def parse_meta(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Extract metadata fields that are present *and* well typed.

    Ill-typed values are dropped (the field stays unknown), so a downstream rule
    that needs the field returns UNKNOWN rather than silently passing.
    """
    out: dict[str, Any] = {}
    for name, typ in META_TYPES.items():
        if name not in raw:
            continue
        val = raw[name]
        if val is None:
            continue
        if typ is bool:
            if isinstance(val, bool):
                out[name] = val
        elif typ is int:
            if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
                out[name] = val
        elif isinstance(val, str) and val.strip() and len(val) <= MAX_ID_CHARS:
            out[name] = val
    return out
