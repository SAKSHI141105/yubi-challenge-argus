# Check on real call transcripts

Everything else in this repository is measured on synthetic calls whose labels we generated. This page
reports the one check we ran on real text, what it can and cannot show, and what it found. The numbers
are not flattering, and we did not change the lexicon after seeing them, so the result stays out-of-sample.

## Data

- **CallCenterEN** (AIxBlock), Hugging Face `AIxBlock/92k-real-world-call-center-scripts-english`,
  file `insurance_outbound.zip`. Licence CC BY-NC 4.0 (non-commercial research use). Not included here.
- 4,005 real outbound calls, 467,648 sentences. Human agents selling Medicare plans, speech-to-text
  transcripts with personal data redacted (placeholders such as `[DATE_OF_BIRTH]`).
- **There are no speaker labels**: every word has `speaker: null`. We did not invent any.

## What this can and cannot show

- It cannot produce call verdicts (PASS/FAIL) or call-level precision and recall. Rules need to know who spoke.
  Rules that need metadata (calling window, do-not-call flag, contact cap) have no input at all.
- It can test the sentence tagger, the part most exposed to real wording. `tools/real_text_scan.py` runs it
  on every sentence as both speakers and counts a sentence if either fires. Speaker is ignored, so a
  customer sentence can match an agent-only intent. That makes the figures below **generous** (upper
  bounds), not strict.
- Judging was done by reading random samples. **One reviewer (the AI assistant used to build the
  project), not independent**, small samples of 20 or fewer, so treat each rate as rough. A human should re-check.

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
  about 19 were genuine notices ("speaking on a recorded line"). Estimated recall about 60% (741 of roughly 1,265).
  The lexicon knows "this call is recorded" but not "I am on a recorded line".
- **Stop request:** 27 sentences with a clear cue. 21 matched, 6 not; of those 6 at most 2 were real requests.
  Small numbers, recall roughly 90%.
- **Abuse:** 24 cue sentences, 14 matched; most of the 10 missed were negations ("I'm not stupid"), which are correct to skip.
- **Distress:** only 2 cue sentences exist in 4,005 calls, 0 matched. One was a real statement ("really struggling to make a living").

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
