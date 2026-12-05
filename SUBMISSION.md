**Submission Header:** Problem 4 – AI Voice Agent Safety & Invariant Verification (Argus)
**Candidate Name:** Sakshi Pareek
**Institution & Roll Identifier:** Vellore Institute of Technology, Vellore | 23BCT0183
**GitHub Repository Link:** https://github.com/SAKSHI141105/yubi-challenge-argus
**Target Commit Hash:** a1919990209580a6a145bbc6ff9bad61ba8d6912 (code freeze; later commits edit only this file's hash line)

## 1. Problem Definition
An AI agent makes about 100,000 calls a day. For each we must say whether it followed the rules (disclosure, consent, calling hours, do-not-call, stops, distress, contact cap), report trustworthy violation rates, and alarm when a new version gets worse. The data is hostile: noisy, out of order, duplicated, missing, unseen phrasing. The worst failure is a call that passes when it should not.

## 2. Solution Approach with use case
Argus decides **PASS, FAIL or UNKNOWN** for every call and never passes what it cannot prove.
1. **Analyst:** pastes a call into the web app (`make app`) and sees the verdict, the broken rule, the exact line and a sealed receipt, or watches it replay live.
2. **Reviewer:** clears the UNKNOWN queue with keyboard shortcuts; decisions go into a hash-chained log.
3. **QA:** uploads a day of calls (JSONL or CSV, any order) and gets a re-checkable audit log.
4. **Policy owner and engineers:** change thresholds live; watch per-version rates and alarms.

**Trade-offs:** explainable rules decide every verdict (12.6 µs per utterance); the ML only recommends review. It fails closed: bad data means UNKNOWNs, never silent passes.

## 3. User Interface Design
Argus Studio: a local, offline web app (no framework) with light/dark themes, a Ctrl+K palette and a phone layout. Pages: Overview, Review queue, Live monitor, Call inspector, Batch audit, Analytics, Policies, Audit & proofs, Sentence lab.

## 4. System Architecture & Technical Approach
Each rule is a finite-trace temporal property compiled into a constant-memory monitor (9 kinds, including "response within n turns", local-time window, cross-call cap). Ingest reorders by sequence number, drops duplicates, flags conflicts and gaps. The tagger scopes negation to a clause and repairs ASR typos only on a unique single-edit match. A second, independent implementation must agree on 1,400 random cases. Statistics (pure Python): Clopper–Pearson, Fisher+Benjamini–Hochberg, CUSUM. The **ML second opinion** is a class-balanced softmax regression on word and character n-grams, trained on SEEN and HELD wording and tested on a TEST pool written after the vocabulary freeze.

## 5. Invariants, Concurrency & Edge Conditions
- Any integrity flag blocks PASS. ML only adds reviews.
- Verdicts do not depend on arrival order, duplicates or worker count; the web app matches the CLI.
- Same input and policy give the same audit hash. **Cryptography:** a SHA-256 hash chain detects an edit, deletion or reorder at the exact entry; HMAC-SHA256 receipts bind a verdict to its transcript and policy hash. Limits: a cut tail shows only against the published head hash; receipts need the server key.
- A language guard sends unreadable (non-English) text to UNKNOWN, never PASS; Hindi is opt-in.
- Edges tested: off-by-one turns, time-zone boundaries, waiver at the limit, NaN/bool arguments, Unicode tricks, negation, ASR typos, tail loss, tampered logs.
- 389 tests plus 5 documented limitations (strict xfail). Mutation testing: 28/28 bugs caught.

## 6. Empirical Benchmarks & Performance Metrics
i7, 16 CPUs, Windows 11, CPython 3.13.14 (3.10: same hash). Seeded synthetic data, labels **by construction**, 20% unseen wording; real accuracy will differ.
- Known wording: precision and recall 100%. Unseen paraphrases: about 40% precision, 83% recall, 29% to UNKNOWN.
- 0 of 132 damaged calls passed. Miss rate among PASS calls: 0 of 300 sampled, at most 0.99% (95% one-sided).
- Injected regression: only R12 flagged (Fisher p = 1.1e-8); live alarm at 70.9% of the period (true change at 60%).
- ML: flags 44 of 106 unseen-wording calls with a violation the rules missed (95% CI 32–52%), and 1 of 2,445 clean calls.
- 100,000 calls: 2,700 calls/s on one process, 13,113 on 16. Latency p50 212 µs, p99 433 µs.

## 7. Trade-Off Analysis & Scalability Limits
At 10× load (11.6 calls/s) throughput is fine. Limits are the single-threaded cross-call step (about 2 s per 100,000 calls) and results held in one process. Fixes: shard the contact cap by customer hash, stream verdicts to disk, partition ingestion by call. Unseen paraphrases limit accuracy; retrain on reviewed UNKNOWN calls.

## 8. AI Assistance Audit Log
Tool: **Claude Code (Anthropic Claude Opus and Sonnet)**. Full log: `docs/AI_MISTAKES.md`, 13 mistakes, each caught by a test.
- **YAML boolean:** the AI wrote negators as `[not, no, ...]`; YAML read `no` as `False`, so "No one will be arrested" became a threat. A golden test caught it; fix: quote it, reject non-strings.
- **ML leakage:** the first ML result (72%) counted calls built from training sentences. A 100% score on that slice exposed it; the headline now uses unseen wording only (42%).
