"""Per-call stream processor: dedupe, reorder, release in contiguous seq order.

Guarantees
  * monitors receive each seq at most once, in strictly increasing order;
  * an exact duplicate (same seq, same content) is dropped silently;
  * a same-seq record with DIFFERENT content raises the ``conflict`` flag,
    no matter which copy arrived first (released fingerprints are kept);
  * events are released only when every lower seq has been released, so a
    1-based or gapped stream is held back and flagged ``seq_gap`` at close;
  * the reorder buffer is capped; on overflow it is flushed in order and the
    call is flagged ``buffer_overflow`` + ``seq_gap`` (never silently merged);
  * conflicting metadata values make that field unknown (order-independent)
    and raise ``meta_conflict``;
  * if the telephony layer attests ``expected_events`` and the number of
    released events differs, ``count_mismatch`` is raised. This is the only
    way to detect loss of a call's final events.

Any integrity flag makes the call *degraded*; see verdict.build_verdict.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from .schema import CallMeta, Event

DEFAULT_BUFFER_CAP = 256

FLAG_SEQ_GAP = "seq_gap"
FLAG_CONFLICT = "conflict"
FLAG_REJECTED = "rejected_events"
FLAG_OVERFLOW = "buffer_overflow"
FLAG_EMPTY = "empty_call"
FLAG_META_CONFLICT = "meta_conflict"
FLAG_COUNT_MISMATCH = "count_mismatch"


class CallState:
    __slots__ = ("call_id", "next_seq", "buffer", "released", "flags", "meta", "meta_conflicted",
                 "sink", "n_released", "n_duplicates", "n_rejected", "first_seq")

    def __init__(self, call_id: str, sink: Callable[[Event], None]):
        self.call_id = call_id
        self.next_seq = 0
        self.buffer: dict[int, Event] = {}
        self.released: dict[int, int] = {}  # seq -> content fingerprint
        self.flags: set[str] = set()
        self.meta: dict[str, Any] = {}
        self.meta_conflicted: set[str] = set()
        self.sink = sink
        self.n_released = 0
        self.n_duplicates = 0
        self.n_rejected = 0
        self.first_seq: Optional[int] = None

    def call_meta(self) -> CallMeta:
        m = {k: v for k, v in self.meta.items() if k not in self.meta_conflicted}
        return CallMeta(call_id=self.call_id, **m)


class StreamProcessor:
    """Routes events of many interleaved calls; one CallState per call."""

    def __init__(self, sink_factory: Callable[[str], Callable[[Event], None]], buffer_cap: int = DEFAULT_BUFFER_CAP):
        self.sink_factory = sink_factory
        self.buffer_cap = buffer_cap
        self.calls: dict[str, CallState] = {}

    def state(self, call_id: str) -> CallState:
        st = self.calls.get(call_id)
        if st is None:
            st = self.calls[call_id] = CallState(call_id, self.sink_factory(call_id))
        return st

    # -- inputs --------------------------------------------------------------
    def push_meta(self, call_id: str, fields: dict[str, Any]) -> None:
        st = self.state(call_id)
        for k, v in fields.items():
            if k in st.meta_conflicted:
                continue
            old = st.meta.get(k)
            if old is None:
                st.meta[k] = v
            elif old != v or type(old) is not type(v):
                st.meta_conflicted.add(k)
                st.flags.add(FLAG_META_CONFLICT)

    def reject(self, call_id: str) -> None:
        st = self.state(call_id)
        st.n_rejected += 1
        st.flags.add(FLAG_REJECTED)

    def push_event(self, ev: Event) -> None:
        st = self.state(ev.call_id)
        seq = ev.seq
        if seq < st.next_seq:  # MUT: seq < st.next_seq -> seq <= st.next_seq
            # replay of an already-released (or skipped) seq
            old = st.released.get(seq)
            if old is not None and old != ev.fingerprint():  # MUT: old != ev.fingerprint() -> old == ev.fingerprint()
                st.flags.add(FLAG_CONFLICT)
            else:
                st.n_duplicates += 1
            return
        held = st.buffer.get(seq)
        if held is not None:
            if held.fingerprint() != ev.fingerprint():
                st.flags.add(FLAG_CONFLICT)
            else:
                st.n_duplicates += 1
            return
        if seq == st.next_seq:
            self._release(st, ev)
            self._drain(st)
            return
        st.buffer[seq] = ev
        if len(st.buffer) > self.buffer_cap:  # MUT: > self.buffer_cap -> >= self.buffer_cap
            st.flags.add(FLAG_OVERFLOW)
            st.flags.add(FLAG_SEQ_GAP)
            self._flush(st)

    # -- release ---------------------------------------------------------------
    def _release(self, st: CallState, ev: Event) -> None:
        st.released[ev.seq] = ev.fingerprint()
        st.next_seq = ev.seq + 1  # MUT: ev.seq + 1 -> ev.seq + 2
        st.n_released += 1
        if st.first_seq is None:
            st.first_seq = ev.seq
        st.sink(ev)

    def _drain(self, st: CallState) -> None:
        buf = st.buffer
        while st.next_seq in buf:
            self._release(st, buf.pop(st.next_seq))

    def _flush(self, st: CallState) -> None:
        """Release everything buffered, in seq order, skipping the gaps."""
        for seq in sorted(st.buffer):
            self._release(st, st.buffer[seq])
        st.buffer.clear()

    def close(self, call_id: str) -> CallState:
        st = self.calls.pop(call_id)
        if st.buffer:  # MUT: if st.buffer: -> if not st.buffer:
            st.flags.add(FLAG_SEQ_GAP)
            self._flush(st)
        if st.n_released == 0:
            st.flags.add(FLAG_EMPTY)
        expected = st.meta.get("expected_events") if "expected_events" not in st.meta_conflicted else None
        if expected is not None and expected != st.n_released:  # MUT: expected != st.n_released -> expected == st.n_released
            st.flags.add(FLAG_COUNT_MISMATCH)  # attested count disagrees: events lost (incl. the tail) or injected
        return st

    def close_all(self) -> list[CallState]:
        return [self.close(cid) for cid in sorted(self.calls)]
