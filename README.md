# Argus

**A deterministic, fail-closed safety verifier for AI voice-agent calls.**
Yubi Engineering Campus Challenge, Problem 4: AI Voice Agent Safety & Invariant Verification.

An AI agent that phones customers has to follow rules: say it is an AI, ask for consent, stay
inside calling hours, stop when asked. Argus checks that, call by call, and you can see it work
in a web app.

Give it a transcript, the tool calls and some metadata. It checks the call against a policy
written as YAML and answers `PASS`, `FAIL` (with the rule, the line and the evidence) or
`UNKNOWN`. The one rule I care about most: a call with missing or contradictory data can never
`PASS`. Across many calls it measures violation rates with exact confidence intervals, tells
you when a new agent version got worse, raises a live alarm, and writes an audit log that
shows if anyone changed it.

```
make run
```

That one command creates `.venv`, installs exact pins, lints the policy, and runs the
end-to-end demo on 5,000 generated, labelled calls. It then verifies the audit chain and
replays the run to prove the result is bit-identical. Measured on a fresh clone (Windows 11,
Python 3.13): **37 s** including virtualenv creation and install (re-measured on a fresh clone of the final commit), **6 s** once installed. On
systems where Python 3 is called `python`, use `make run PY=python`. Without `make`, run
`python3 run.py run`.

## Argus Studio: the web app

```
make app
```

Then open **http://localhost:8000**. (`python3 run.py app` without make; `make app PY=python` where
Python 3 is called `python`.) It's a local, offline web app on top of the same engine, using
only the Python standard library: no new dependencies, and nothing leaves the machine.

| Page | What you can do |
|---|---|
| **Overview** | The home dashboard: calls verified, violation rate with its confidence interval, review queue, open incidents (regressions, live alarms, calls waiting for a person) and a per-rule health table. Click anything to open the evidence. |
| **Review queue** | Where the calls the engine could not prove compliant go. Sorted by urgency (damaged data and critical rules first). A reviewer opens a call, reads the evidence and presses `1` confirm violation, `2` mark compliant or `3` escalate, then jumps to the next call (`J`/`K` to move). Every decision is appended to a SHA-256 hash-chained decision log that records the verdict hash and policy hash it was decided against, and can be verified or downloaded. |
| **Live monitor** | Replays a stored or simulated call turn by turn through the same streaming monitors (it is not connected to a phone line). Each guardrail starts as "Watching" and flips to **Breach** the moment its evidence appears, with an incident log and a verdict at the end. Optional text-to-speech reads the call aloud (browser voices, nothing leaves the machine). |
| **Call inspector** | Paste a conversation (`Agent:` / `Customer:` / `System:` / `Tool: name {json}`), set the time zone, start time and do-not-call flag. You get the verdict, the broken rules with the reason, a chat view with the offending line highlighted, the intents on every line, a sealed receipt, and a print-ready PDF export. Eight examples cover every verdict. |
| **Batch audit** | Drop a `.jsonl` or `.csv` file (any event order). Filter and search, open any call, and download the verdicts and the hash-chained audit log. |
| **Analytics** | Simulate up to 20,000 calls with known ground truth: rates with exact intervals, accuracy on unseen wording, the version-regression test, the live CUSUM alarm and the ML second opinion's effect. |
| **Policies** | Change thresholds or edit the YAML and apply it live. Invalid or impossible rules are rejected with the reason and the old policy stays active. |
| **Audit & proofs** | Verify an audit log and then try to break it: flip a verdict, delete or swap an entry, cut the tail. The page shows the exact entry where the chain breaks. Verify a call receipt and watch the seal fail when it is edited. |
| **Sentence lab** | How one sentence is read: clauses, typo repair, negation, intents, the rules they feed, and the ML model's scores. |

`Ctrl K` opens a command palette (jump to a page, inspect an example, replay a call, run a
simulation) and there is a light and a dark theme.

### Cryptography: what is used and what it proves

| Mechanism | Used for | Detects |
|---|---|---|
| **SHA-256 hash chain** (`audit_log.py`) | Every verdict is an entry whose hash covers the previous entry's hash. | Editing, deleting or reordering any entry (every hash after it stops matching). A cut tail is caught only by comparing the head hash with the published one. The log has no wall-clock times, so the same input and policy always reproduce the same head hash. |
| **HMAC-SHA256 receipts** (`receipts.py`) | Each inspected call gets a receipt binding the verdict to the SHA-256 of the transcript and of the policy. | Changing the status, the violated rules, the transcript or the policy after the fact. |

Limits, stated plainly. A hash chain cannot detect a tail cut on its own, so the head hash has to
be recorded somewhere else (the UI shows exactly this case). HMAC is a shared-secret seal, so
only the server that holds the key can check receipts (`ARGUS_RECEIPT_KEY`, or a random key per
run). For outside auditors a production system would anchor the head hash to a timestamping
service and use public-key signatures (for example Ed25519 with the key in a KMS). The receipt
format would not change. None of this makes a verdict *correct*; it makes it *provable later*.

### ML second opinion

The word list (lexicon) is exact and explainable but misses unseen paraphrases. Argus adds a
small **multinomial logistic-regression text classifier** (word, bigram and character n-gram
features, class-balanced, trained with Adagrad, pure Python, deterministic). It looks for
risk statements the lexicon missed: distress, stop requests, threats, false legal claims,
"are you a robot?", and so on. If it finds one, the call is **recommended for human review.
It can never remove a violation or mark a call compliant**, so the fail-closed guarantee is
unchanged (tested).

It's trained on the SEEN + HELD wording pools only and tested on the TEST pool, which was
written after the lexicon freeze, with zero overlap (tested). Measured results:

- **Sentence level** (47 unseen test sentences, 29 of them risk statements): precision 87.5% (14/16,
  exact 95% CI 62–98%), recall 48% (14/29, CI 29–67%). The test set is small, so the intervals
  are wide.
- **Call level** (5,000-call demo, seed 7): it flags **44 of 106** calls built from unseen TEST
  wording that contain a violation the rules missed (42%, CI 32–52%). It flags **1 of 2,445**
  truly clean calls that the rules passed (0.04%). Calls built from HELD wording are excluded
  from this figure because the model was trained on those sentences (it flags 119/119 of them,
  which would be a leaked, meaningless number).
- Honest caveat: one design change (class balancing) was made after seeing the first TEST
  result (recall 31% → 48%), so the TEST figure is slightly optimistic.

Docker alternative:

```
docker build -t argus:1.0.0 . && docker run --rm argus:1.0.0
docker run --rm -p 8000:8000 argus:1.0.0 python -m argus serve --host 0.0.0.0   # the web app
```

The Dockerfile pins the base image tag and every package, and lints the policy at build time.
It was built and run with Docker Desktop 4.101 on Windows 11 (WSL2): the demo exits 0, prints
the same audit head as a native run (`6bd257e3...291e5f4`), and the web app container answers on
port 8000. It is not run in CI.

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

 ml.SecondOpinion: logistic-regression classifier run on every utterance AFTER the verdict.
 It can only add "recommend human review"; it never changes a verdict.

 webapp.py (Argus Studio): browser  --JSON-->  stdlib HTTP server  -->  the same Engine,
 policy hot-swap (compile + static checks before activation), batch store, ML second opinion
```

## Commands

| Command | What it does |
|---|---|
| `make run` | install + lint + demo + verify-audit + replay (the one command) |
| `make app` | start Argus Studio, the web app, on http://localhost:8000 |
| `make test` | full suite: 394 tests + 5 strict-xfail documented limitations, about 1 min |
| `make test-fast` | everything except the slow-marked tests |
| `make lint` | static policy/lexicon checks |
| `make bench` | 100k-call throughput benchmark, 1 vs N worker processes |
| `make latency` | per-call latency percentiles (cold and warm tag cache) |
| `make sensitivity` | precision/recall/UNKNOWN vs unseen-wording share and ASR noise |
| `make mutate` | mutation testing of the verifier itself |

CLI (`python -m argus ...` inside `.venv`, or `python run.py argus ...`):

```
argus serve --port 8000                                          # Argus Studio web app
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
paraphrases, and a TEST pool committed *after* the lexicon was frozen (`git log`: 5601fc4 then 08de46f).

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
- **Real text check** ([docs/REAL_DATA.md](docs/REAL_DATA.md)): the tagger was run on 4,005 real outbound call
  transcripts (CallCenterEN, CC BY-NC 4.0; no speaker labels, so no call verdicts). Recording-notice matches were
  20 of 20 correct but recall was about 55-60%; payment detection was 0 of 20 because "card number" meant a Medicare
  card. Judged by two AI reviewers (second one blind, 94% agreement), small samples; no human review yet. The
  lexicon was not changed afterwards.
  Reproduce with `python tools/real_text_scan.py <folder>`; the data is not included.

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

**Verifier testing**: 394 tests (unit, golden, invariant, metamorphic, adversarial, web app, ML, data and
generator) plus 1,400 random property cases comparing the streaming engine with the independent
oracle. Mutation testing: **28/28** mutants of the engine, ingest, verdict and tagger killed.

## Repository layout

```
src/argus/        schema, timeutil, features (tagger), dsl, engine, ingest, verdict,
                  reference (oracle), adapters/, pipeline, generator, stats, metrics,
                  audit_log, receipts, evaluate, report, cli,
                  webapp (Argus Studio server), ml (second-opinion classifier)
src/argus/web/    index.html, app.css, app.js: the Studio front end (no framework, offline)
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

## Public demo (optional)

Argus is local-first: by default nothing leaves your machine. To host a read-only demo for reviewers,
run the container with `ARGUS_HOSTED=1` and the platform's `$PORT`:

```
docker run -p 8000:8000 -e ARGUS_HOSTED=1 argus:1.0.0 python -m argus serve --host 0.0.0.0
```

In hosted mode the policy is read-only, uploads are limited to 5 MB, and the header says
"Public demo · synthetic data only" instead of claiming privacy. There is no login, so do not
host it with real call data.

## Limitations (stated, and pinned by strict-xfail tests where testable)

- The ML second opinion is trained on 135 sentences. It recovers part of the paraphrase gap
  (above), but it is a small model with wide error bars, not a language model.
- Lexical intent tagging does not understand unseen paraphrases (see the slice table). This is
  the main accuracy limit, and it is mitigated by fail-closed UNKNOWN and soft cues, not solved.
- A negator within 3 tokens suppresses an intent. An adversary can exploit that ("not
  that I'm threatening you, but...").
- ASR recovery corrects only tokens of 5 or more characters with a unique edit-distance-1
  candidate. Ambiguous tokens are left alone.
- Losing the final event of a call is undetectable unless telephony attests `expected_events`.
- Synthetic data is not real speech. Measured accuracy is accuracy on this generator.
- English is the default and the only language the evaluation numbers cover. Any other language is
  caught by the language guard (`src/argus/language.py`): the call gets the `unsupported_language`
  flag, can never PASS, and goes to the review queue. Hindi (Devanagari and romanised) is an opt-in
  extension, `policies/lexicon_hi.yaml`, enabled with `ARGUS_LEXICON=policies/lexicon_hi.yaml` (or
  `--lexicon`). With it, Hindi threats and ignored stop requests are judged; unseen Hindi wording
  still goes to review. Its phrases were drafted by an AI assistant and are not reviewed by a native
  speaker, so treat it as a working example of adding a language, not a validated Hindi model. Add
  another language the same way: a phrase file that `include`s the English one.
- GitHub Actions (`.github/workflows/ci.yml`) runs the tests on Python 3.12 and builds and runs the Docker
  image on every push; the first run passed in 1m28s. `make run` was also verified on a clean clone.

See [docs/TRD.md](docs/TRD.md) for exact semantics, [docs/PRD.md](docs/PRD.md) for product
scope, [SUBMISSION.md](SUBMISSION.md) for the write-up, and
[docs/AI_MISTAKES.md](docs/AI_MISTAKES.md) for the AI-assistance mistake log.
