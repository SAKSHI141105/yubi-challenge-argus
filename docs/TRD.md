# Argus: Technical Requirements & Exact Semantics

This document is the contract the code implements. Every statement here is pinned by a test.
The test file is named in brackets.

## 1. Data model (`schema.py`)

**Event**: `call_id: str`, `seq: int >= 0`, `ts: float` (finite epoch seconds),
`speaker ∈ {agent, customer, system}`, `text: str` (≤ 200,000 chars), `tool: str | null`,
`args: object | null`. Parsing is strict. Wrong types are rejected and never coerced
(`"3"` is not a seq, `true` is not a number). [test_adversarial, test_unit_dsl_tagger]

**CallMeta**: `customer_id, agent_version, tz (IANA name), dnc (bool), campaign,
expected_events (int >= 0)`. Every field may be absent, and absence means *unknown*. Metadata may
arrive on any event line. If two lines disagree on a field, that field becomes unknown and the
call gets `meta_conflict`. The result is the same in either arrival order.

**Verdict**: `status ∈ {PASS, FAIL, UNKNOWN}`, `violations: [(rule_id, seq, evidence)]`,
`unknown_rules`, `integrity` flags, plus metadata echoes. Call-level violations (R04) use
`seq = -1`.

## 2. Ingest guarantees (`ingest.py`) [test_invariants, test_adversarial]

1. Monitors receive each `seq` **at most once, in strictly increasing order**, starting at 0.
2. An exact duplicate (same seq, same content fingerprint) is dropped and counted.
3. A same-seq record with different content raises `conflict`, whichever copy came first.
   Fingerprints of already-released events are kept for this check.
4. An event is released only after every lower seq has been released. A stream that is
   1-based or has a hole is held back, then flushed in order at close with `seq_gap`.
5. The reorder buffer holds at most 256 events per call (the cap is pinned exactly: 256 held is
   allowed, the 257th flushes). Overflow flushes in order and raises `buffer_overflow` +
   `seq_gap`.
6. A call with zero released events is `empty_call`. A malformed line attributed to a call is
   `rejected_events`.
7. If `expected_events` is attested and differs from the released count: `count_mismatch`. This
   is the **only** way loss of a call's final event can be detected.

Arrival order, duplication and interleaving of calls never change a verdict (property test with
random shuffles and duplicates).

## 3. Tagging (`features.py`, `policies/lexicon.yaml`) [test_unit_dsl_tagger, test_golden]

1. NFKC normalisation, lower-casing, apostrophe folding (`don't` → `dont`), then **clause split**
   on punctuation (`, . ; : ! ?` and newlines) *before* matching. A phrase never spans
   clauses, and a negator never reaches across a clause.
2. Token-sequence phrase matching per intent. Each intent declares which speakers can produce it.
   For example, `identity_verified` is system-only, so a customer saying "I am verified" never
   satisfies R05.
3. **Negation**: for a negatable intent, a negator within the 3 tokens before the phrase start
   suppresses the match ("No one will be arrested" is not a false legal threat). Negators are a
   data list. Non-string entries are rejected at load, which prevents the YAML `no` → `False` trap.
4. **ASR recovery**: a token that is not in the vocabulary, is alphabetic, has length ≥ 5, and
   is not on the `no_fuzz` guard list is replaced by the vocabulary word within
   Optimal-String-Alignment distance 1, **only if exactly one candidate exists**. Lookup uses a
   delete-1 index (O(L) keys per token). Ambiguous or short tokens are never guessed.
5. `tag(text, speaker)` is deterministic and LRU-cached (65,536 entries).

## 4. Rule kinds (`dsl.py`, `engine.py`, `reference.py`)

**Turns.** Every non-system event advances the dialogue turn by 1 (agent and customer
both). A system event shares the turn of the latest dialogue event. Predicates are built from
`intent`, `tool`, `speaker`, `any_of`, `all_of`, `not`.

| Kind | Violation | UNKNOWN |
|---|---|---|
| `forbid` | each event matching `predicate` | n/a |
| `forbid_after` | each `predicate` event strictly after the first `trigger` event | n/a |
| `requires_prior` | each `trigger` event with no **strictly earlier** `prior` event (an event never satisfies its own requirement) | a `soft_cue` was seen earlier and no prior |
| `first_n_agent_turns` | none of the first `n` agent events matches. Evidence is the n-th agent event. A call with 1..n-1 agent events and no match is also a violation. Zero agent events is not a violation. | a `soft_cue` appeared in those turns |
| `response` | `trigger` at turn t opens an obligation with deadline t+n. A `response` event at turn > t closes it. **Expiry is checked first**: an event at turn > t+n expires it before it can count as a response. A `forbid_between` event while open is its own violation, and the closing event is exempt. At call end an open obligation is a violation **only if the agent spoke after the trigger** (otherwise the customer hung up and the agent had no chance). | a `soft_cue` was seen while open |
| `tool_limit` | `tool` called with numeric `arg` > `max` (equal is allowed) | arg missing, non-numeric, bool, NaN/inf, or negative |
| `call_start_window` | first event's local time-of-day ∉ [lo, hi) in the **customer's** tz | tz missing/invalid, no events |
| `meta_forbid` | metadata `field == value` (type-exact) | field missing (absence is not permission) |
| `call_frequency_cap` | calls grouped by (customer_id, customer-local date of first event), ordered by (start_ts, call_id). The (max+1)-th and later violate. | customer or local date undeterminable (not counted) |

Static analysis at load (`argus lint`) rejects unknown kinds, missing or extra fields, wrong
field types, unknown intents, and **unsatisfiable speaker combinations**. Example: `all_of`
of a system-only intent and an agent-only intent can never match, so it is a policy error,
not a silent always-pass.

`reference.py` re-implements every kind as direct quantifiers over the whole trace ("exists
an earlier prior", "for all obligations, exists a response in (t, t+n]"), with no shared
state-machine code. Hypothesis generates random rules of every kind and random tagged traces.
The engine and the oracle must agree on violation seqs and on UNKNOWN: 1,400 cases per run, with
derandomized examples so every machine runs the same cases. [test_property]

## 5. Fail-closed assembly (`verdict.py`) [test_invariants]

Status lattice FAIL > UNKNOWN > PASS.

- **Degraded** means at least one integrity flag. For a degraded call, violations of
  **monotone** kinds (`forbid, forbid_after, tool_limit, meta_forbid`) are kept. An observed
  threat is real evidence whatever else was lost, and adding events can only add such
  violations. Every other rule becomes UNKNOWN, because a missing event could have hidden a
  violation or held the satisfying statement.
- A rule with no outcome is UNKNOWN, never PASS.
- PASS requires: no integrity flag, every rule evaluated, and no violation and no unknown.

**Invariant (tested):** no call with an integrity flag, and no call where the generator
dropped, corrupted or conflicted an event, ever returns PASS.

## 6. Statistics (`stats.py`, `metrics.py`) [test_unit_stats]

Everything is pure Python and unit-tested against known values.

- **Rates**: Clopper–Pearson exact 95% intervals, via a regularised incomplete beta (Lentz
  continued fraction) and bisection. One-sided upper bounds for "at most" claims.
- **Version drift**: per (rule, version) against the baseline version, a one-sided Fisher exact
  test, then Benjamini–Hochberg FDR at q = 0.05 across all tests. Denominator = calls where the
  rule was evaluated (not UNKNOWN). The binomial test against a fixed smoothed baseline is
  reported too, but is anti-conservative for comparable sample sizes (AI_MISTAKES #5).
- **CUSUM**: per rule and per rule×version on the 0/1 stream ordered by (start_ts, call_id),
  skipping UNKNOWN. The first 30% is the baseline, p0 = (k+1)/(n+2), p1 = min(0.5, max(2·p0,
  p0+0.04)). Bernoulli log-likelihood-ratio CUSUM with h = ln(ARL0), ARL0 = 100,000. By
  Lorden's bound, the in-control mean run length to a false alarm is ≥ ARL0. Schedule and
  metadata kinds (R03, R04, R13) are excluded because their streams are periodic, not
  exchangeable (AI_MISTAKES #6).
- **Miss-rate audit**: a hash-ordered simple random sample of PASS verdicts is checked against
  labels, giving an exact one-sided upper bound on misses among PASS.
- **Review queue**: deterministic and stratified. UNKNOWN calls first (at most 50% of budget),
  the remainder split across (version, status) strata by largest remainder, hash-ordered in
  each stratum (sha256(seed‖id)).

## 7. Audit log (`audit_log.py`) [test_invariants, test_adversarial]

JSONL entry `{i, kind, payload, prev, hash}` with `hash = sha256(prev ‖ canonical_json({i,
kind, payload}))`, chained from 64 zeros. The header records the policy and lexicon sha256 and
the policy version. Entries contain no wall-clock time, so the same input and policy always
give the same head hash, and `argus replay` checks this. Editing, deleting, reordering or
truncating any entry is detected. `verify` never raises: garbage lines are reported as tampering.

## 8. Synthetic data (`generator.py`, `data/`) [test_data_and_generator]

Labels are assigned **by construction**: the generator decides "this call violates R08"
and then writes the statements that make it so. The engine is never used to label. Statements
come from three wording pools. SEEN was used while writing the lexicon. HELD was written
alongside it but never used for tuning. TEST was committed after the lexicon freeze commit
(643dbdf → 29ddb27). The run also injects ASR noise, lossy calls (one event dropped, possibly the final one, with the
telephony count attested), calls with the time zone removed, missing DNC flags, DNC customers, heavy-contact bursts for R13, and a distress-handling regression in
agent v2.1 starting at 60% of the timeline. Each label carries `expect_unknown` for calls
where the generator knows the engine cannot decide. Generation is fully seeded.

## 9. Concurrency & performance (`pipeline.py`)

Calls are independent until the cross-call step, so the work is embarrassingly parallel by
call. `evaluate_lines` takes one complete call per JSONL line and sends chunks of 2,000 raw lines
to worker processes (`ProcessPoolExecutor`), which do the JSON parsing as well as the
evaluation, so the parent only reads bytes. Results are merged, sorted by call_id, and
passed to `finalize`, which is single-threaded and O(calls · log) for R13. Per-call monitor
state is O(rules + open obligations). The reorder buffer is bounded at 256 events per call.
Verdicts do not depend on worker count or chunking (tested with 1 vs 3 workers).
