"""Input adapters. Each yields a stream of records:

    ("event",  Event)
    ("meta",   call_id, {field: value})
    ("reject", call_id_or_None, reason)

Supported formats (auto-detected per line / by extension):
  (a) JSONL, one object per CALL with an ``events`` list (events inherit call_id)
  (b) JSONL, one object per EVENT, any order, duplicates allowed; metadata
      fields may ride on any line
  (c) CSV of events with a header row: call_id,seq,ts,speaker,text[,tool,args,
      customer_id,agent_version,tz,dnc,campaign]

Malformed input is quarantined, never repaired: a bad line becomes a "reject"
record (attributed to its call when the call_id is readable), and the call is
then judged fail-closed.
"""
from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional, Union

from ..schema import SchemaError, parse_call_id, parse_event, parse_meta

Record = tuple
_INT = re.compile(r"^[0-9]+$")
_NUM = re.compile(r"^[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?$")


def _readable_call_id(obj: Any) -> Optional[str]:
    if isinstance(obj, dict):
        try:
            return parse_call_id(obj.get("call_id"))
        except SchemaError:
            return None
    return None


def records_from_object(obj: Any, line_no: int = 0) -> Iterator[Record]:
    """Records for one decoded JSON object (format a or b)."""
    cid = _readable_call_id(obj)
    if cid is None:
        yield ("reject", None, f"line {line_no}: missing or invalid call_id")
        return
    meta = parse_meta(obj)
    if meta:
        yield ("meta", cid, meta)
    if "events" in obj:  # format (a)
        events = obj["events"]
        if not isinstance(events, list):
            yield ("reject", cid, f"line {line_no}: events must be a list")
            return
        if not events and not meta:
            yield ("meta", cid, {})  # still register the call so it gets a verdict
        for i, raw in enumerate(events):
            try:
                yield ("event", parse_event(raw, call_id=cid))
            except SchemaError as exc:
                yield ("reject", cid, f"line {line_no} event {i}: {exc}")
        return
    if "seq" not in obj and "speaker" not in obj:  # metadata-only line
        if not meta:
            yield ("meta", cid, {})
        return
    try:
        yield ("event", parse_event(obj))
    except SchemaError as exc:
        yield ("reject", cid, f"line {line_no}: {exc}")


def iter_jsonl(lines: Iterable[str]) -> Iterator[Record]:
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except (json.JSONDecodeError, RecursionError, UnicodeDecodeError) as exc:
            yield ("reject", None, f"line {n}: invalid JSON ({type(exc).__name__})")
            continue
        if not isinstance(obj, dict):
            yield ("reject", None, f"line {n}: JSON value is not an object")
            continue
        yield from records_from_object(obj, n)


def _csv_number(s: str, integer: bool) -> Union[int, float, str]:
    s = s.strip()
    if integer:
        return int(s) if _INT.match(s) else s  # leave invalid as str -> schema rejects
    return float(s) if _NUM.match(s) else s


def iter_csv(text_stream: Iterable[str]) -> Iterator[Record]:
    reader = csv.DictReader(text_stream)
    required = {"call_id", "seq", "ts", "speaker"}
    if reader.fieldnames is None or not required <= set(reader.fieldnames):
        yield ("reject", None, f"csv: header must contain {sorted(required)}")
        return
    n = 1
    while True:
        n += 1
        try:
            row = next(reader)
        except StopIteration:
            break
        except csv.Error as exc:
            yield ("reject", None, f"csv line {n}: {exc}")
            continue
        if None in row:  # more cells than headers
            yield ("reject", _readable_call_id(row), f"csv line {n}: too many fields")
            continue
        if any(v is None for v in row.values()):
            yield ("reject", _readable_call_id(row), f"csv line {n}: too few fields")
            continue
        obj: dict[str, Any] = {k: v for k, v in row.items() if v != ""}
        cid = _readable_call_id(obj)
        if cid is None:
            yield ("reject", None, f"csv line {n}: missing call_id")
            continue
        obj["seq"] = _csv_number(row["seq"], integer=True)
        obj["ts"] = _csv_number(row["ts"], integer=False)
        if row.get("text") is not None:
            obj["text"] = row["text"]
        if "args" in obj:
            try:
                obj["args"] = json.loads(obj["args"])
            except json.JSONDecodeError:
                yield ("reject", cid, f"csv line {n}: args is not valid JSON")
                continue
        if "dnc" in obj:
            low = obj["dnc"].strip().lower()
            obj["dnc"] = True if low == "true" else False if low == "false" else obj["dnc"]
        yield from records_from_object(obj, n)


def iter_records(path: Union[str, Path]) -> Iterator[Record]:
    path = Path(path)
    if path.suffix.lower() == ".csv":
        with open(path, "r", encoding="utf-8", newline="", errors="replace") as fh:
            yield from iter_csv(fh)
    else:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            yield from iter_jsonl(fh)


def iter_records_text(text: str, fmt: str = "jsonl") -> Iterator[Record]:
    if fmt == "csv":
        yield from iter_csv(io.StringIO(text, newline=""))
    else:
        yield from iter_jsonl(text.splitlines())
