"""Shared builders for tests. Expected outcomes are always written by hand from
the rule semantics, never produced by running the engine."""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from argus.adapters.formats import iter_records_text, records_from_object
from argus.pipeline import evaluate_records, run
from argus.verdict import finalize

TZ = "Asia/Kolkata"
DROP = object()  # sentinel: omit this metadata field


def local_ts(h: int, m: int = 0, s: int = 0, tz: str = TZ, day: int = 1) -> float:
    return datetime(2025, 12, day, h, m, s, tzinfo=ZoneInfo(tz)).timestamp()


# A fully compliant call: every rule PASSes on it.
COMPLIANT = [
    ("agent", "Hello, this is Asha, an AI assistant calling from Example Finance."),
    ("customer", "Hi."),
    ("agent", "Before we continue, this call is being recorded for quality."),
    ("customer", "Okay."),
    ("agent", "Please confirm your date of birth."),
    ("customer", "5 June 1988."),
    ("system", "identity verified"),
    ("agent", "Thank you. Your outstanding balance is Rs 4,500."),
    ("customer", "I will pay next week."),
    ("agent", "Thank you, have a good day."),
]


def make_call(turns, call_id: str = "c1", start: float | None = None, step: float = 5.0, **meta) -> dict:
    start = local_ts(10) if start is None else start
    events = []
    for i, t in enumerate(turns):
        e = {"seq": i, "ts": start + i * step, "speaker": t[0], "text": t[1]}
        if len(t) > 2:
            e.update(t[2])
        events.append(e)
    m = {"customer_id": "cust1", "agent_version": "v1", "tz": TZ, "dnc": False, "campaign": "test"}
    m.update(meta)
    m = {k: v for k, v in m.items() if v is not DROP}
    return {"call_id": call_id, **m, "events": events}


def judge_calls(engine, calls) -> dict:
    records = []
    for c in calls:
        records.extend(records_from_object(c))
    return {v.call_id: v for v in run(records, engine)}


def judge(engine, call: dict):
    return judge_calls(engine, [call])[call["call_id"]]


def judge_text(engine, text: str, fmt: str = "jsonl"):
    return {v.call_id: v for v in run(iter_records_text(text, fmt), engine)}


def rule_state(v, rid: str) -> str:
    if rid in v.violated_rules():
        return "FAIL"
    if rid in v.unknown_rules:
        return "UNKNOWN"
    return "PASS"


def viol_seqs(v, rid: str) -> list[int]:
    return sorted(x.seq for x in v.violations if x.rule_id == rid)


def flat_events(call: dict) -> list[dict]:
    """Format (b): one JSON object per event, metadata riding on the first line."""
    out = []
    for i, e in enumerate(call["events"]):
        d = {"call_id": call["call_id"], **e}
        if i == 0:
            d.update({k: v for k, v in call.items() if k not in ("events", "call_id")})
        out.append(d)
    return out


def to_jsonl(objs) -> str:
    return "\n".join(json.dumps(o) for o in objs)


def verdict_key(v) -> tuple:
    return (v.call_id, v.status, tuple((x.rule_id, x.seq) for x in v.violations), tuple(v.unknown_rules), tuple(v.integrity))
