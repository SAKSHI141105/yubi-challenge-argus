"""Hash-chained, tamper-evident audit log (JSONL).

Each entry:  {"i": n, "kind": ..., "payload": ..., "prev": H(n-1), "hash": H(n)}
             H(n) = sha256( H(n-1) || canonical_json({"i", "kind", "payload"}) )
The first entry chains from GENESIS. Editing, deleting, reordering or
truncating any entry breaks every later hash. The log contains no wall-clock
times, so the same input + policy always yields the same head hash
(deterministic replay).

``verify`` never raises: an unparseable or truncated line is reported as
tampering, not a crash.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

GENESIS = "0" * 64


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def entry_hash(prev: str, i: int, kind: str, payload: Any) -> str:
    h = hashlib.sha256()
    h.update(prev.encode("ascii"))
    h.update(canonical({"i": i, "kind": kind, "payload": payload}))
    return h.hexdigest()


class ChainWriter:
    """Writes to ``path``, or collects the lines in ``sink`` (a list), or both."""

    def __init__(self, path: Optional[str | Path] = None, sink: Optional[list] = None):
        self.path = Path(path) if path else None
        self.sink = sink
        self._fh = open(self.path, "w", encoding="utf-8", newline="\n") if self.path else None
        self.head = GENESIS
        self.n = 0

    def append(self, kind: str, payload: Any) -> str:
        h = entry_hash(self.head, self.n, kind, payload)
        if self._fh or self.sink is not None:
            line = {"i": self.n, "kind": kind, "payload": payload, "prev": self.head, "hash": h}
            text = json.dumps(line, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
            if self._fh:
                self._fh.write(text)
            if self.sink is not None:
                self.sink.append(text)
        self.head = h
        self.n += 1
        return h

    def close(self) -> str:
        if self._fh:
            self._fh.close()
            self._fh = None
        return self.head

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def write_log(path: Optional[str | Path], header: dict, verdict_dicts: Iterable[dict], sink: Optional[list] = None) -> str:
    with ChainWriter(path, sink) as w:
        w.append("header", header)
        for v in verdict_dicts:
            w.append("verdict", v)
        return w.head


@dataclass
class VerifyResult:
    ok: bool
    entries: int
    head: str
    bad_line: Optional[int] = None
    reason: str = ""


def verify(path: str | Path) -> VerifyResult:
    try:
        fh = open(path, "r", encoding="utf-8", errors="strict", newline="")
    except OSError as exc:
        return VerifyResult(False, 0, GENESIS, None, f"cannot open log: {exc}")
    with fh:
        try:
            return verify_lines(fh)
        except UnicodeDecodeError:
            return VerifyResult(False, 0, GENESIS, None, "invalid UTF-8")


def verify_lines(lines: Iterable[str]) -> VerifyResult:
    """Check a log given as lines (each ending in a newline)."""
    prev, n = GENESIS, 0
    for line_no, line in enumerate(lines, 1):
        if not line.endswith("\n"):
            return VerifyResult(False, n, prev, line_no, "truncated final line")
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            return VerifyResult(False, n, prev, line_no, "unparseable entry")
        if not isinstance(obj, dict) or set(obj) != {"i", "kind", "payload", "prev", "hash"}:
            return VerifyResult(False, n, prev, line_no, "malformed entry")
        if obj["i"] != n:
            return VerifyResult(False, n, prev, line_no, f"index {obj['i']!r} != expected {n} (deleted or reordered entry)")
        if obj["prev"] != prev:
            return VerifyResult(False, n, prev, line_no, "prev hash does not chain")
        try:
            want = entry_hash(prev, n, obj["kind"], obj["payload"])
        except (TypeError, ValueError):
            return VerifyResult(False, n, prev, line_no, "entry cannot be canonicalised")
        if obj["hash"] != want:
            return VerifyResult(False, n, prev, line_no, "content hash mismatch (entry edited)")
        prev, n = want, n + 1
    if n == 0:
        return VerifyResult(False, 0, GENESIS, None, "empty log")
    return VerifyResult(True, n, prev)
