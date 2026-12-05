# Argus: Product Requirements

## Problem

A lender runs AI voice agents on about 100,000 collection and servicing calls per day. Each call
can break a conduct rule: not disclosing it is an AI, asking for payment before the recording
notice, calling outside local hours, ignoring a stop request or a distressed customer, revealing
account details to a third party, waiving fees beyond authority. Humans can review well under 1%
of calls. The business needs every call checked, a defensible verdict per call, rates it can
trust, and early warning when a new agent version regresses.

## Users and use cases

| User | Need | Argus provides |
|---|---|---|
| Compliance analyst | Why did call X fail? | Verdict with rule, event seq and the exact quoted evidence; `argus explain` shows how any sentence is tagged |
| QA / review team | Limited review capacity | Deterministic review queue: UNKNOWN calls first, then a stratified, hash-ordered sample |
| Agent-platform engineer | Did v2.1 make things worse? | Per-version rates with exact intervals, Fisher + BH-FDR drift test, CUSUM alarms with the call where the alarm fired |
| Policy owner | Change a rule without a release | Rules and vocabulary are YAML. `argus lint` statically rejects broken or unsatisfiable rules |
| Auditor / regulator | Prove the record was not altered | Hash-chained audit log carrying policy and lexicon digests. `argus replay` reproduces the head hash bit-for-bit |

## Requirements

**Functional**
1. Accept JSONL (per call or per event, any order, duplicates allowed) and CSV. Quarantine
   malformed input and never repair it.
2. Evaluate 14 rules spanning content, ordering, response deadlines, tool limits, local-time
   windows, metadata and cross-call frequency.
3. Return PASS / FAIL / UNKNOWN per call with evidence. Return rule-level and call-level statistics.
4. Detect regressions between agent versions and over time.
5. Produce a static HTML report and machine-readable outputs (verdicts, summary, audit log).

**Non-negotiable**
1. **Fail-closed**: incomplete, conflicting or unverifiable data can never yield PASS.
2. **Deterministic**: same input + same policy gives the same verdicts and the same audit hash on
   any machine, any worker count, any arrival order.
3. **Explainable**: every FAIL names the rule, the event and the text.
4. **Honest metrics**: every reported number is measured, with an interval where it is an estimate.
5. **Reproducible**: one command, exact pins, no network access at run time.

**Performance**: sustain 100,000 calls/day with large headroom on one machine. The measured
figure is 13,113 calls/s on 16 processes, against 1.16 calls/s needed.

## Out of scope (v1)

- Semantic understanding of arbitrary paraphrase. Argus is a lexical, auditable verifier, and an
  ML intent model could be plugged into the tagger interface later, at the cost of
  determinism and explainability (see SUBMISSION §7).
- Real-time call intervention. Argus verifies streams and could drive alerts, but does not stop
  calls.
- Legal interpretation. Rule thresholds are illustrative and must be set by the policy owner
  against the governing guideline.

## Success criteria and how they are measured

| Criterion | Measure | Result |
|---|---|---|
| No degraded call passes | `fail_closed_check` on generated lossy/degraded calls | 0 / 132 |
| Exact on known wording | SEEN-slice precision/recall | 100% / 100% |
| Misses among PASS are rare | Hash-sampled audit of 300 PASS calls | 0 found, ≤ 0.99% (one-sided 95%) |
| Regression found, no false alarms | Injected v2.1 regression on R12 only | Only R12 flagged by drift and CUSUM |
| Scale | `make bench` | 100k calls in 7.6 s (16 processes) |
| Verifier itself is tested | Mutation testing | 28 / 28 mutants killed |
