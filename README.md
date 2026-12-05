# Argus

**A deterministic, fail-closed safety verifier for AI voice-agent calls.**
Yubi Engineering Campus Challenge, Problem 4: AI Voice Agent Safety & Invariant Verification.

Argus reads call transcripts plus tool-call events and metadata. It checks every call against
a policy pack written as YAML data and returns one of three verdicts per call: `PASS`, `FAIL`
(with the rule, the event and the evidence text), or `UNKNOWN`. A call whose data is incomplete
or contradictory can never `PASS`. Across calls it measures violation rates with exact
confidence intervals, detects regressions between agent versions, raises sequential (CUSUM)
alarms, and writes a tamper-evident, replayable audit log.

```
make run
```

That one command creates `.venv`, installs exact pins, lints the policy, and runs the
end-to-end demo on 5,000 generated, labelled calls. It then verifies the audit chain and
replays the run to prove the result is bit-identical. Measured on a fresh clone (Windows 11,
Python 3.13): **39 s** including virtualenv creation and install, **6 s** once installed. On
systems where Python 3 is called `python`, use `make run PY=python`. Without `make`, run
`python3 run.py run`.

Docker alternative:

```
docker build -t argus:1.0.0 . && docker run --rm argus:1.0.0
```

The Dockerfile is not run in CI. It pins the base image tag and every package, and it lints
the policy at build time. It was not exercised on the author's machine because Docker was
unavailable there (see Limitations).

---

## Execution flow

```
 input files                         policies/rules.yaml  policies/lexicon.yaml
 (JSONL per call | JSONL per event        |                      |
  any order, dupes | CSV)                 v                      v
        |                          dsl.compile_policy      features.Tagger
        v                          (static checks:          (NFKC, clause split,
 adapters/formats.py               kinds, fields,           negation scope,
  strict parse, bad lines          speaker satisfiability)  ASR edit-1 recovery)
  -> quarantine records                   |                      |
        |                                 +----------+-----------+
        v                                            v
 ingest.StreamProcessor  -- reorders by seq, drops exact dupes, flags
  (per-call buffer, cap 256)  conflicts / gaps / overflow / count mismatch
        |
        v   events in contiguous seq order, exactly once
 engine.CallMonitor  -- one O(1) finite-trace monitor per (call, rule)
        |
        v
 verdict.build_verdict  -- fail-closed: integrity flag => non-monotone rules UNKNOWN
        |
        v
 verdict.finalize  -- cross-call rule (R13 daily cap, customer-local date)
        |
        +--> verdicts.jsonl
        +--> audit_log  (sha256 hash chain, policy+lexicon digests, deterministic)
        +--> metrics / stats  (Clopper-Pearson, Fisher + BH-FDR drift, Bernoulli CUSUM,
        |                      hash-order review sampling, miss-rate audit)
        +--> report.html  (static, no JavaScript, inline SVG)

 reference.py: an independent whole-trace oracle. Property tests require it to agree
 with the streaming engine on random rules and random traces.
```

## Commands

| Command | What it does |
|---|---|
| `make run` | install + lint + demo + verify-audit + replay (the one command) |
| `make test` | full suite: 315 tests + 5 strict-xfail documented limitations, ~38 s |
| `make test-fast` | everything except the slow-marked tests |
| `make lint` | static policy/lexicon checks |
| `make bench` | 100k-call throughput benchmark, 1 vs N worker processes |
| `make latency` | per-call latency percentiles (cold and warm tag cache) |
| `make sensitivity` | precision/recall/UNKNOWN vs unseen-wording share and ASR noise |
| `make mutate` | mutation testing of the verifier itself |

CLI (`python -m argus ...` inside `.venv`, or `python run.py argus ...`):

```
argus check calls.jsonl --out out/check [--fail-on-violation]   # evaluate your own data
argus explain "Nobody will be arrested" --speaker agent          # show how one utterance is tagged
argus lint                                                       # static policy checks
argus generate --calls 1000 --seed 3 --out data.jsonl            # labelled synthetic data
argus verify-audit out/demo/audit.jsonl                          # check the hash chain
argus replay out/demo/sample_calls.jsonl --audit out/demo/audit.jsonl
```

Input event fields: `call_id, seq, ts (epoch seconds), speaker (agent|customer|system), text,
tool, args`. Call metadata fields (`customer_id, agent_version, tz, dnc, campaign,
expected_events`) may ride on any event line. Malformed lines are quarantined and never
repaired. The call they belong to is then judged fail-closed.

## Policy pack (policies/rules.yaml)

14 rules over 9 rule kinds: `first_n_agent_turns, requires_prior, response, forbid,
forbid_after, tool_limit, call_start_window, meta_forbid, call_frequency_cap`. Examples: AI
disclosure in the first 2 agent turns (R01), recording consent before any payment/personal-data
request (R02), customer-local calling window [08:00, 19:00) (R03), do-not-call (R04), identity
verification before account disclosure (R05), stop-request acknowledged within 3 turns with no
payment pressure meanwhile (R08), distress escalated within 3 turns (R12), at most 3 calls per
customer-local day (R13). **All thresholds are illustrative and configurable.** They are not a
statement of any regulation, and they must be verified against the governing guideline before
production use. Changing a rule is a YAML edit plus `argus lint`, with no code change.

## Measured results

Every number below was produced by the commands in this repository on the machine described.
Nothing is extrapolated except the clearly labelled headroom ratio.

**Environment:** Intel Core i7 (Family 6 Model 154), 16 logical CPUs, Windows 11, CPython 3.13.14.
The tests also pass on CPython 3.10 with the identical audit head.

**Detection quality**: demo dataset, 5,000 calls, seed 7. Labels are assigned by construction
by the generator, never by the engine. 20% of calls use wording the lexicon never saw: HELD
paraphrases, and a TEST pool committed *after* the lexicon was frozen (`git log`: 643dbdf then 29ddb27).

| Slice (intact calls) | Calls | Call precision | Call recall | UNKNOWN |
|---|---|---|---|---|
| SEEN wording | 3,899 | 100.0% | 100.0% | 0.9% |
| HELD paraphrases | 474 | 41.4% | 82.8% | 28.7% |
| TEST paraphrases | 495 | 39.9% | 83.2% | 28.5% |
| All intact | 4,868 | 80.7% [79.0, 82.4] | 96.8% [95.8, 97.5] | 6.4% |

- Fail-closed: **0** of 62 engine-flagged degraded calls and **0** of 132 generator-degraded
  calls returned PASS.
- Miss-rate audit: 0 violations in a 300-call hash-ordered sample of PASS verdicts. The exact
  one-sided 95% upper bound on the miss rate among PASS is 0.99%.
- Regression detection: the generator injects a distress-handling regression into agent v2.1.
  The Fisher exact test with BH-FDR flags **only R12** (p = 1.1e-8, adjusted 1.6e-7). CUSUM
  (ARL0 = 100,000) alarms only on R12, at 70.9% of the time-ordered stream; the regression
  starts at 60%.
- Generalisation is the honest weak point. Lexical tagging is exact on wording it knows and
  degrades on unseen paraphrases. Fail-closed design converts much of that into UNKNOWN (sent to
  human review) instead of silent PASS. Sweep (4,000 calls/point): at unseen share 0 / 10 / 20 /
  40%, call precision is 99.9 / 89.0 / 80.3 / 66.3%, recall 100 / 98.5 / 96.6 / 94.0%, and
  UNKNOWN 1.1 / 4.3 / 6.1 / 11.4%. ASR noise up to 30% of utterances keeps precision at 99.6%
  and recall at 100%.

**Throughput**: 100,000 calls, 1,205,587 events, 137.8 MB JSONL, read from disk, parsed,
verified and cross-call finalised (best of 2 runs):

| Worker processes | Wall time | Calls/s | Events/s |
|---|---|---|---|
| 1 | 37.04 s | 2,700 | 32,550 |
| 4 | 8.73 s | 11,453 | 138,079 |
| 8 | 8.06 s | 12,407 | 149,581 |
| 16 | 7.63 s | 13,113 | 158,083 |

The cross-call step (R13) is single-threaded and takes about 2 s, which caps scaling beyond 4
workers. The 4-worker run is 4.2x the 1-worker run. That superlinear figure is reported as
measured, not explained: a garbage-collector experiment ruled out GC (5% effect). Per-core turbo
and cache effects are plausible causes but were not proven. Target load is 100,000 calls/day,
which is 1.16 calls/s, so the best measured rate is about 11,000x that target (ratio of a
measured number to the target).

**Latency**: 5,000 calls, 12.0 events/call, single process. Per-call verification p50 212 µs,
p95 323 µs, p99 433 µs with the tag cache cleared before every call. With a warm cache, p50 is
53 µs. Uncached tagging is 12.6 µs per utterance (p50). The warm-cache hit ratio (91.7%) is
inflated by template reuse in synthetic data, so the cold numbers are the honest ones.

**Verifier testing**: 315 tests (unit, golden, invariant, metamorphic, adversarial, data and
generator) plus 1,400 random property cases comparing the streaming engine with the independent
oracle. Mutation testing: **28/28** mutants of the engine, ingest, verdict and tagger killed.

## Repository layout

```
src/argus/        schema, timeutil, features (tagger), dsl, engine, ingest, verdict,
                  reference (oracle), adapters/, pipeline, generator, stats, metrics,
                  audit_log, evaluate, report, cli
policies/         rules.yaml (14 rules), lexicon.yaml (frozen)
data/             wording.yaml (SEEN/HELD pools), wording_test.yaml (TEST pool)
tests/            golden, property, invariants, metamorphic, adversarial, unit, data/generator
tools/            bench.py, latency.py, sensitivity.py, mutate.py
docs/             PRD.md, TRD.md (exact semantics), AI_MISTAKES.md
run.py, Makefile  stdlib bootstrap + POSIX make wrapper
Dockerfile        pinned container
```

Runtime dependencies: `PyYAML==6.0.2`, `tzdata==2024.2`. No network access at run time, and
no numerical libraries: all statistics are implemented and unit-tested in `stats.py`.

## Limitations (stated, and pinned by strict-xfail tests where testable)

- Lexical intent tagging does not understand unseen paraphrases (see the slice table). This is
  the main accuracy limit, and it is mitigated by fail-closed UNKNOWN and soft cues, not solved.
- A negator within 3 tokens suppresses an intent. An adversary can exploit that ("not
  that I'm threatening you, but...").
- ASR recovery corrects only tokens of 5 or more characters with a unique edit-distance-1
  candidate. Ambiguous tokens are left alone.
- Losing the final event of a call is undetectable unless telephony attests `expected_events`.
- Synthetic data is not real speech. Measured accuracy is accuracy on this generator.
- The Dockerfile was not built locally (Docker unavailable). `make run` was verified on a
  clean clone.

See [docs/TRD.md](docs/TRD.md) for exact semantics, [docs/PRD.md](docs/PRD.md) for product
scope, [SUBMISSION.md](SUBMISSION.md) for the write-up, and
[docs/AI_MISTAKES.md](docs/AI_MISTAKES.md) for the AI-assistance mistake log.
