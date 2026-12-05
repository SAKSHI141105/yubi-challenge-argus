"""Evaluation pipeline: records -> per-call results -> cross-call -> verdicts.

Two entry points produce identical verdicts (tested):
  * ``evaluate_records``: true streaming over an interleaved record stream,
    single process, memory proportional to the number of OPEN calls.
  * ``evaluate_calls``: call-grouped input partitioned by call across a
    process pool. Calls are independent, so partitioning by call_id needs no
    coordination; the only cross-call rule runs afterwards in the parent.
"""
from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

from .adapters.formats import records_from_object
from .dsl import Policy, load_policy
from .engine import CallMonitor
from .features import Tagger, load_lexicon
from .ingest import DEFAULT_BUFFER_CAP, CallState, StreamProcessor
from .language import FLAG_UNSUPPORTED_LANGUAGE, LanguageGuard
from .verdict import CallResult, finalize
from .schema import Verdict

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_POLICY = ROOT / "policies" / "rules.yaml"
DEFAULT_LEXICON = ROOT / "policies" / "lexicon.yaml"


@dataclass
class Engine:
    policy: Policy
    tagger: Tagger
    policy_path: str
    lexicon_path: str

    @property
    def digest(self) -> str:
        return f"{self.policy.digest[:16]}:{self.tagger.lexicon.digest[:16]}"


def load_engine(policy_path: Optional[str | Path] = None, lexicon_path: Optional[str | Path] = None) -> Engine:
    policy_path = Path(policy_path or DEFAULT_POLICY)
    lexicon_path = Path(lexicon_path or os.environ.get("ARGUS_LEXICON") or DEFAULT_LEXICON)
    lexicon = load_lexicon(lexicon_path)
    policy = load_policy(policy_path, lexicon.intent_speakers())
    return Engine(policy, Tagger(lexicon), str(policy_path), str(lexicon_path))


@dataclass
class RunStats:
    records: int = 0
    events: int = 0
    unattributed_rejects: int = 0
    attributed_rejects: int = 0


def _result(st: CallState, mon: CallMonitor, guard: Optional[LanguageGuard] = None) -> CallResult:
    meta = st.call_meta()
    flags = set(st.flags)
    if guard is not None and guard.unsupported:
        flags.add(FLAG_UNSUPPORTED_LANGUAGE)  # text we cannot read must never PASS
    return CallResult(
        call_id=st.call_id,
        meta=meta,
        outcomes=mon.finish(meta),
        integrity=sorted(flags),
        start_ts=mon.first.ts if mon.first is not None else None,
        first_seq=st.first_seq,
        n_events=st.n_released,
        n_duplicates=st.n_duplicates,
        n_rejected=st.n_rejected,
    )


def evaluate_records(records: Iterable[tuple], engine: Engine, stats: Optional[RunStats] = None,
                     buffer_cap: int = DEFAULT_BUFFER_CAP) -> list[CallResult]:
    """Streaming evaluation of an interleaved record stream (any arrival order)."""
    monitors: dict[str, CallMonitor] = {}
    guards: dict[str, LanguageGuard] = {}

    def sink_factory(call_id: str):
        guard = guards[call_id] = LanguageGuard(engine.tagger.lexicon.languages)
        tag = engine.tagger.tag

        def guarded_tag(text, speaker):
            tags = tag(text, speaker)
            guard.see(text, bool(tags))
            return tags
        mon = monitors[call_id] = CallMonitor(engine.policy, guarded_tag)
        return mon.feed

    sp = StreamProcessor(sink_factory, buffer_cap=buffer_cap)
    stats = stats if stats is not None else RunStats()
    for rec in records:
        stats.records += 1
        kind = rec[0]
        if kind == "event":
            stats.events += 1
            sp.push_event(rec[1])
        elif kind == "meta":
            sp.push_meta(rec[1], rec[2])
        elif kind == "reject":
            if rec[1] is None:
                stats.unattributed_rejects += 1
            else:
                stats.attributed_rejects += 1
                sp.reject(rec[1])
    return [_result(st, monitors.pop(st.call_id), guards.pop(st.call_id, None)) for st in sp.close_all()]


# --- process-pool path ---------------------------------------------------------
_WORKER_ENGINE: Optional[Engine] = None


def _init_worker(policy_path: str, lexicon_path: str) -> None:
    global _WORKER_ENGINE
    _WORKER_ENGINE = load_engine(policy_path, lexicon_path)


def _eval_chunk(chunk: list[dict]) -> list[CallResult]:
    assert _WORKER_ENGINE is not None
    return evaluate_call_objects(chunk, _WORKER_ENGINE)


def evaluate_call_objects(calls: Iterable[dict], engine: Engine) -> list[CallResult]:
    """Evaluate format-(a) call objects one call at a time (bounded memory)."""
    out: list[CallResult] = []
    for obj in calls:
        out.extend(evaluate_records(records_from_object(obj), engine))
    return out


def _chunks(it: Iterable[Any], size: int) -> Iterator[list]:
    buf: list = []
    for x in it:
        buf.append(x)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf


def evaluate_calls(calls: Iterable[dict], engine: Engine, workers: int = 1, chunk_size: int = 1000) -> list[CallResult]:
    """Evaluate call objects, optionally partitioned across worker processes.

    NOTE: each call object must contain the call's complete record set (format a);
    records for one call_id must not be split across objects."""
    if workers <= 1:
        return evaluate_call_objects(calls, engine)
    results: list[CallResult] = []
    with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker,
                             initargs=(engine.policy_path, engine.lexicon_path)) as pool:
        for part in pool.map(_eval_chunk, _chunks(calls, chunk_size)):
            results.extend(part)
    return results


def _eval_lines(lines: list[str]) -> list[CallResult]:
    assert _WORKER_ENGINE is not None
    return evaluate_lines_local(lines, _WORKER_ENGINE)


def evaluate_lines_local(lines: Iterable[str], engine: Engine) -> list[CallResult]:
    """Format-(a) JSONL lines (one complete call per line), parsed and evaluated here."""
    from .adapters.formats import iter_jsonl
    out: list[CallResult] = []
    for line in lines:
        out.extend(evaluate_records(iter_jsonl([line]), engine))
    return out


def evaluate_lines(lines: Iterable[str], engine: Engine, workers: int = 1, chunk_size: int = 2000) -> list[CallResult]:
    """Partition raw call lines across processes; JSON parsing happens in the
    workers, so the parent only reads bytes (no pickled dicts on the way in)."""
    if workers <= 1:
        return evaluate_lines_local(lines, engine)
    results: list[CallResult] = []
    with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker,
                             initargs=(engine.policy_path, engine.lexicon_path)) as pool:
        for part in pool.map(_eval_lines, _chunks(lines, chunk_size)):
            results.extend(part)
    return results


def run(records: Iterable[tuple], engine: Engine, stats: Optional[RunStats] = None) -> list[Verdict]:
    return finalize(evaluate_records(records, engine, stats), engine.policy)


def default_workers() -> int:
    return max(1, os.cpu_count() or 1)
