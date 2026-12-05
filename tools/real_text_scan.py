"""Run Argus's sentence tagger over real call transcripts and print how often each
intent fires, with a random sample per intent to judge by reading.

The real corpus used for docs/REAL_DATA.md is CallCenterEN (AIxBlock, CC BY-NC 4.0),
folder ``insurance_outbound``: one JSON file per call with a ``text`` field. It has no
speaker labels, so this is a tagger-level check only: the tagger is run once as
"agent" and once as "customer" and a sentence counts if either fires.

    python tools/real_text_scan.py PATH/TO/insurance_outbound [--sample 25] [--json out/real_scan.json]

The data is not part of this repository.
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from argus.pipeline import load_engine  # noqa: E402

SENTENCE = re.compile(r"(?<=[.?!])\s+")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", help="folder of *_transcript.json files")
    ap.add_argument("--sample", type=int, default=25)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--json", default=str(ROOT / "out" / "real_scan.json"))
    args = ap.parse_args()

    tagger = load_engine().tagger
    files = sorted(glob.glob(str(Path(args.folder) / "*.json")))
    if not files:
        print(f"no .json files in {args.folder}")
        return 2
    counts: collections.Counter = collections.Counter()
    calls_with: dict = collections.defaultdict(set)
    samples: dict = collections.defaultdict(list)
    sentences = 0
    for f in files:
        with open(f, encoding="utf-8") as fh:
            text = json.load(fh).get("text", "")
        call = Path(f).stem
        for s in SENTENCE.split(text):
            s = s.strip()
            if not s:
                continue
            sentences += 1
            seen = set()
            for speaker in ("agent", "customer"):
                for intent, phrase in tagger.matches(s, speaker):
                    if intent not in seen:
                        seen.add(intent)
                        counts[intent] += 1
                        calls_with[intent].add(call)
                        samples[intent].append({"call": call, "phrase": phrase, "sentence": s[:300]})
    rng = random.Random(args.seed)
    print(f"{len(files):,} calls, {sentences:,} sentences")
    for intent, n in counts.most_common():
        print(f"{intent:22s} sentences {n:7,d}  calls {len(calls_with[intent]):5,d}")
    out = {"calls": len(files), "sentences": sentences,
           "counts": {k: {"sentences": counts[k], "calls": len(calls_with[k])} for k in counts},
           "samples": {k: rng.sample(v, min(args.sample, len(v))) for k, v in samples.items()}}
    Path(args.json).parent.mkdir(parents=True, exist_ok=True)
    Path(args.json).write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {args.json} (review the samples by reading them; do not trust the counts alone)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
