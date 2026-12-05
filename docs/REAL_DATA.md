# Check on real call transcripts

Everything else in this repository is measured on synthetic calls whose labels we generated. This page
reports the one check we ran on real text, what it can and cannot show, and what it found. The numbers
are not flattering, and we did not change the lexicon after seeing them, so the result stays out-of-sample.

## Data

- **CallCenterEN** (AIxBlock), Hugging Face `AIxBlock/92k-real-world-call-center-scripts-english`,
  file `insurance_outbound.zip`. Licence CC BY-NC 4.0 (non-commercial research use). Not included here.
- 4,005 real outbound calls, 467,648 sentences. Human agents selling Medicare plans, speech-to-text
  transcripts with personal data redacted (placeholders such as `[DATE_OF_BIRTH]`).
- **There are no speaker labels**: every word has `speaker: null`. We did not invent any. We also opened a second file
  from the same dataset (`medical_equipment_outbound.zip`, 738 calls): none had speakers either. So none of the
  4,743 real calls we looked at is labelled by speaker, and we could not run full call verdicts on real data.

## What this can and cannot show

- It cannot produce call verdicts (PASS/FAIL) or call-level precision and recall. Rules need to know who spoke.
  Rules that need metadata (calling window, do-not-call flag, contact cap) have no input at all.
- It can test the sentence tagger, the part most exposed to real wording. `tools/real_text_scan.py` runs it
  on every sentence as both speakers and counts a sentence if either fires. Speaker is ignored, so a
  customer sentence can match an agent-only intent. That makes the figures below **generous** (upper
  bounds), not strict.
- Judging was done by reading random samples, first by the AI assistant used to build the project, then re-judged
  **blind by a separate AI reviewer** (a different model, shown only the sentence and a plain question, no intent
  names and none of our answers). Both are AI, small samples of 25 or fewer, so treat each rate as rough. A human
  should still re-check; `tools/real_text_scan.py` produces the samples.

## Precision of matches (sample, read by hand)

| Intent | Matched sentences | Sample judged | Correct | Note |
|---|---|---|---|---|
| consent_notice (call is recorded) | 741 | 20 | 20 | Clean. |
| stop_request | 21 (all read) | 21 | 9 | Misses are questions, complaints, conditionals. |
| abuse | 20 (all read) | 20 | 7 | "stupid" used about things, or "are you stupid" quoted. |
| personal_data_request | 16,329 | 20 | 8 | Many hits are the redaction placeholder `[DATE_OF_BIRTH]` or a customer answering. |
| distress | 36 | 21 | about 5 | Every hit is "in the hospital", which is insurance talk here. |
| payment_request | 206 | 20 | 0 | "card number" is the **Medicare card**, not a payment card. |
| claims_human | 3 (all read) | 3 | 0 | "I am a person who ..." (an age, a personal statement). |

## Recall (cue-word search for what was missed, read by hand)

- **Recording notice:** 1,430 sentences mention "record". 741 were matched. In a sample of 25 of the other 689,
  19 (first reviewer) or 22 (second reviewer) were genuine notices ("speaking on a recorded line"). Estimated recall
  about 55-59% (741 of roughly 1,265-1,350).
  The lexicon knows "this call is recorded" but not "I am on a recorded line".
- **Stop request:** 27 sentences with a clear cue. 21 matched, 6 not; of those 6 at most 2 were real requests.
  Small numbers, recall roughly 90%.
- **Abuse:** 24 cue sentences, 14 matched; most of the 10 missed were negations ("I'm not stupid"), which are correct to skip.
- **Distress:** only 2 cue sentences exist in 4,005 calls, 0 matched. One was a real statement ("really struggling to make a living").

## Second reviewer (blind) on the same 150 sentences

| Group | Sentences | First reviewer: yes | Second reviewer: yes | Agree |
|---|---|---|---|---|
| consent_notice | 20 | 20 | 20 | 20 |
| personal_data_request | 20 | 8 | 9 | 19 |
| payment_request | 20 | 0 | 0 | 18 (2 unsure) |
| distress | 21 | 5 | 7 | 19 |
| stop_request | 21 | 9 | 10 | 19 (1 unsure) |
| abuse | 20 | 7 | 6 | 18 (1 unsure) |
| claims_human | 3 | 0 | 1 | 2 |
| missed "recorded" sentences | 25 | 19 | 22 | 22 |

Overall agreement is 137 of 146 decided sentences (93.8%), Cohen's kappa 0.88, 4 marked unsure. The 9
disagreements are borderline: the second reviewer counted "we were in the hospital and it left me with a bill" as
distress, "I am a person who always wants to work" as a human claim, "just to confirm on a recorded line" as a
recording notice, and "you need to stop calling people" as a stop request. Taking the more generous reviewer,
distress precision is about 33% rather than 24%, and recording-notice recall is about 55% rather than 59%. The
overall picture (clean on recording notices, poor on payment and distress in this domain) does not change.

## What this means

1. The lexicon was built for collections calls. On real insurance-sales speech its precision drops sharply for
   intents whose words are ambiguous: **payment detection (0 of 20)** and **distress (about 24%)**. A word list
   cannot tell a Medicare card from a bank card, or a hospital stay from a crisis.
2. The direction of the errors matters. False matches lead to FAIL or review, never PASS. The dangerous error is a
   missed violation. In this sample, stop requests were caught at about 90%, but the single clear distress statement
   was missed. That is too few cases to measure a rate, but it shows the risk.
3. Real transcripts need speaker separation (diarization) before the full verdicts are meaningful. Without it we
   would be guessing who spoke, and we would rather not.
4. The review queue and the ML second opinion exist for this. A real deployment would collect reviewed calls
   and retrain; this check is the first small step, not a validation.

Reproduce: `python tools/real_text_scan.py path/to/insurance_outbound` (data not included).
