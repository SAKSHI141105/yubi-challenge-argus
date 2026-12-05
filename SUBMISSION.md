**Submission Header:** Problem 4 – AI Voice Agent Safety & Invariant Verification (Argus)
**Candidate Name:** Sakshi Pareek
**Institution & Roll Identifier:** Vellore Institute of Technology, Vellore | 23BCT0183
**GitHub Repository Link:** https://github.com/SAKSHI141105/yubi-challenge-argus
**Target Commit Hash:** 6e2fcc4abaf6904aba1c6034377874e923d7df96

## 1. Problem Definition
Verify every one of about 100,000 daily AI-agent calls against conduct rules (AI disclosure, consent, calling hours, do-not-call, stop requests, distress escalation, contact caps), with a defensible per-call verdict, trustworthy rates and regression alarms. Hard parts: noisy transcripts, out-of-order, duplicated or missing events, unseen phrasing, silent false PASSes.

## 2. Solution Approach with use case
1. A compliance analyst opens **Argus Studio** (`make app`), pastes a call and presses Verify: **PASS / FAIL / UNKNOWN**, the broken rule, the offending line highlighted and a sealed receipt. Or they watch the call replay live while the guardrails trip. Reviewers clear the UNKNOWN queue with keyboard shortcuts; each decision is appended to a hash-chained log.
2. QA uploads a day's file (JSONL/CSV, any order); every call is verified, searchable and written to a hash-chained audit log that can be re-verified.
3. The policy owner changes a threshold live; invalid rules are rejected before activation.
4. Platform engineers watch per-version violation rates, a regression test and a live CUSUM alarm.

**Trade-offs:** deterministic lexical rules (explainable, reproducible, 12.6 µs/utterance) decide verdicts; an ML model adds review recommendations for unseen paraphrases but never decides. **Fail-closed**: no silent passes on bad data, paid for with more UNKNOWNs.

## 3. User Interface Design
Argus Studio, a local offline web app (stdlib HTTP server, no framework, light and dark themes, Ctrl+K palette): Overview dashboard, Review queue (keyboard triage), Live monitor (turn-by-turn replay, guardrails flip to Breach), Call inspector, Batch audit, Analytics, Policies, Audit & proofs (tamper tests), Sentence lab.

## 4. System Architecture & Technical Approach
Each rule is a **finite-trace temporal property** compiled into an O(1)-state monitor (9 kinds, including requires_prior, response-within-n-turns, tool limits, customer-local time window, cross-call cap). Ingest reorders by seq with a bounded buffer, drops duplicates, flags conflicts, gaps and count mismatch. Tagger: NFKC, clause-scoped negation, unique-candidate edit-distance-1 ASR repair. An **independent oracle** must agree with the engine on 1,400 Hypothesis cases. Statistics are pure Python: Clopper–Pearson, Fisher plus Benjamini–Hochberg, Bernoulli CUSUM. **ML second opinion:** class-balanced softmax regression on word/character n-grams, trained on SEEN+HELD wording, tested on the post-freeze TEST pool.

## 5. Invariants, Concurrency & Edge Conditions
- A call with any integrity flag **never PASSes**; the ML can only add reviews.
- Each seq reaches a monitor once, in order. Verdicts are independent of arrival order, duplicates, worker count; Studio verdicts equal CLI verdicts.
- Same input + policy, same audit hash. **Cryptography:** SHA-256 hash chain over all verdicts (edit, delete or reorder is detected at the exact entry) and HMAC-SHA256 receipts binding a verdict to its transcript and policy hash. Limit: a cut tail is caught only against the published head hash; HMAC needs the server key.
- Tested edges: turn off-by-ones, window boundaries across time zones, waiver at the limit, NaN/bool arguments, Unicode tricks, negation, ASR typos, tail loss, tampered log, invalid live policies, ML train/test leakage.
- 363 tests plus 5 strict-xfail limitations. Mutation testing: **28/28** killed.

## 6. Empirical Benchmarks & Performance Metrics
Environment: i7, 16 logical CPUs, Windows 11, CPython 3.13.14 (3.10 passes, same audit hash). Seeded generator, labels **by construction**, 20% unseen wording.
- SEEN wording: precision/recall 100%/100%. Unseen paraphrases: about 40%/83%, about 29% UNKNOWN.
- 0 of 132 degraded calls PASSed. Miss-rate among PASS: 0/300 sampled, ≤0.99% (95% one-sided).
- Injected regression: only R12 flagged (Fisher p = 1.1e-8); CUSUM alarm at 70.9% (onset 60%).
- ML: flags 44/106 unseen-wording calls with a violation the rules missed (95% CI 32–52%), and 1/2,445 clean calls.
- Throughput, 100k calls: 2,700 calls/s (1 process), 13,113 (16). Latency p50 212 µs, p99 433 µs.

## 7. Trade-Off Analysis & Scalability Limits
At **10× load** (11.6 calls/s) throughput is fine. Limits: the single-threaded cross-call step (about 2 s per 100k calls) and results held in one process. Remedy: shard R13 by customer hash, stream verdicts to disk, partition ingestion by call_id on a log-based queue. Accuracy bottleneck: unseen paraphrase; remedy: retrain the ML on reviewed UNKNOWNs and grow the lexicon from them.

## 8. AI Assistance Audit Log
Tool: **Claude Code (Anthropic Claude Opus)**. Full log: `docs/AI_MISTAKES.md` (13 entries, each caught by a test or check).
- **YAML boolean:** the AI wrote negators as `[not, no, ...]`; YAML parsed `no` as `False`, so "No one will be arrested" became a threat. A golden test caught it; fix: quote it, reject non-strings.
- **ML data leakage:** the first ML metric (72%) counted calls built from training sentences. A 100% score on that slice exposed it; the headline now uses TEST-slice calls only (42%).
