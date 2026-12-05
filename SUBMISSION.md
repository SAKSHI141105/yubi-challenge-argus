**Submission Header:** Problem 4 – AI Voice Agent Safety & Invariant Verification (Argus)
**Candidate Name:** Sakshi Pareek
**Institution & Roll Identifier:** Vellore Institute of Technology, Vellore | 23BCT0183
**GitHub Repository Link:** https://github.com/SAKSHI141105/yubi-challenge-argus
**Target Commit Hash:** d0ae3f24359ce90c9847c069a5db4991e8c174a0

## 1. Problem Definition
Verify every one of about 100,000 daily AI-agent calls against conduct rules (AI disclosure, consent, calling hours, do-not-call, stop requests, distress escalation, contact caps). Output: a defensible per-call verdict, trustworthy rates, regression alarms. The hard parts are noisy transcripts, out-of-order, duplicated or missing events, unseen phrasing, and silent false PASSes.

## 2. Solution Approach with use case
1. The policy owner writes rules as YAML. `argus lint` rejects malformed or unsatisfiable rules.
2. Transcripts and events (JSONL/CSV, any order) stream through `argus check`.
3. Each call gets **PASS / FAIL / UNKNOWN**. A FAIL cites the rule, the event seq and the quoted evidence. UNKNOWN goes to human review.
4. Fleet statistics, drift tests and CUSUM alarms go to an HTML report. A hash-chained audit log replays bit-for-bit.

**Trade-offs:** a deterministic lexical tagger, not an LLM, is explainable, reproducible and cheap (12.6 µs/utterance) but weaker on paraphrase. **Fail-closed** means no silent passes on bad data, paid for with more UNKNOWNs.

## 3. User Interface Design
CLI (`check, explain, lint, generate, verify-audit, replay`) and a static HTML report: status mix, rule rates with interval bars, drift table, CUSUM chart, slice quality, review queue and evidence.

## 4. System Architecture & Technical Approach
Each rule is a **finite-trace temporal property** compiled into an O(1)-state monitor. There are 9 kinds, including requires_prior, response-within-n-turns, tool_limit, a customer-local time window and a cross-call frequency cap. Ingest reorders by seq with a bounded buffer, drops exact duplicates, and flags conflicts, gaps, overflow and count mismatch. The tagger uses NFKC normalisation, clause-scoped negation, and unique-candidate edit-distance-1 ASR recovery. An **independent whole-trace oracle** re-states every kind with quantifiers, and 1,400 Hypothesis cases require it to agree with the engine. Statistics are pure Python: Clopper–Pearson, Fisher plus Benjamini–Hochberg, and Bernoulli CUSUM with h = ln(ARL0). Calls run in parallel processes.

## 5. Invariants, Concurrency & Edge Conditions
- A call with any integrity flag **never PASSes**. Only forbid-type violations survive degradation, and other rules become UNKNOWN.
- Each seq reaches a monitor at most once, in increasing order. Verdicts do not depend on arrival order, duplicates, worker count or chunking.
- Same input + policy gives the same audit hash. Log edits are detected.
- Tested edges: turn-deadline off-by-ones, expiry before response, exact window boundaries across time zones, waiver equal to the limit, NaN/negative/bool arguments, Unicode and bidi tricks, negation, ASR typos, 1-based seqs, tail loss, buffer-cap boundary, and a tampered log.
- 315 tests plus 5 strict-xfail limitations. Mutation testing: **28/28** killed.

## 6. Empirical Benchmarks & Performance Metrics
Environment: i7, 16 logical CPUs, Windows 11, CPython 3.13.14 (3.10 also passes, same audit hash). Data: a seeded generator with labels **by construction**. 20% of calls use unseen wording, including a TEST pool committed after the lexicon freeze.
- SEEN wording: precision/recall 100%/100%. HELD and TEST paraphrases: about 40%/83%, with about 29% UNKNOWN.
- 0 of 132 degraded calls PASSed. Miss-rate among PASS: 0/300 sampled, at most 0.99% (95% one-sided).
- Injected v2.1 regression: drift flags only R12 (Fisher p = 1.1e-8). CUSUM alarms at 70.9% of the stream (onset 60%).
- Throughput, 100k calls (1.2M events): 2,700 calls/s on 1 process, 13,113 on 16. The superlinear 4-process speedup (4.2×) is measured but unexplained.
- Latency per call (cold cache): p50 212 µs, p99 433 µs. Fresh-clone `make run`: 39 s.

## 7. Trade-Off Analysis & Scalability Limits
At **10× load** (1M calls/day, 11.6 calls/s) throughput is fine. The limits are the single-threaded cross-call step (about 2 s per 100k calls) and all results held in one process's memory. Remedy: shard R13 by customer-id hash, stream verdicts to disk, partition ingestion by call_id on a log-based queue. The accuracy bottleneck is unseen paraphrase. Remedy: grow the lexicon from reviewed UNKNOWNs, or add an ML intent layer that can only raise review candidates, never grant PASS.

## 8. AI Assistance Audit Log
Tool: **Claude Code (Anthropic Claude Opus)** for code and review. Full log: `docs/AI_MISTAKES.md` (8 entries, each caught by a test).
- **YAML boolean:** the AI wrote the negators as `[not, no, ...]`. YAML parses `no` as `False`, which the loader stringified, so "No one will be arrested" was flagged as a threat. A golden test caught it. Fix: quote it, and reject non-string entries at load.
- **Anti-conservative drift test:** a binomial test against a fixed baseline rate flagged two unchanged rules. Diagnosis: it treats the baseline as known. Fix: Fisher exact test, which conditions on both samples.