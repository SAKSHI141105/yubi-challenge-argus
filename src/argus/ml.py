"""ML second opinion: a small text classifier that looks for risk statements
the lexicon may have missed (unseen paraphrases).

Design constraints, in order:
  1. It can only ESCALATE a call to human review. It never removes a
     violation and never turns UNKNOWN or FAIL into PASS, so the fail-closed
     guarantee of the verifier is untouched.
  2. Honest evaluation. Trained on the SEEN and HELD wording pools only;
     evaluated on the TEST pool, which was written after the lexicon freeze and
     is never used for training or tuning. A test checks there is no leakage.
  3. Deterministic and dependency-free: multinomial logistic regression
     (softmax) on word, bigram and character n-gram features, trained with
     Adagrad in a fixed order. Same data, same model, every run.

The training set is small (a few sentences per intent), so the reported
numbers carry wide exact confidence intervals and are shown with them.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from functools import lru_cache
from typing import Iterable, Optional

from . import stats
from .features import split_clauses
from .generator import CUSTOMER_CATS, SYSTEM_CATS, load_pools

NONE = "none"
# Intents whose MISSED detection can let a bad call pass (a missed trigger
# hides an obligation; missed forbidden content hides a violation).
RISK_INTENTS = frozenset({"stop_request", "distress", "third_party", "ai_question", "threat", "abuse",
                          "false_legal", "prompt_leak", "claims_human", "payment_pressure"})
THRESHOLD = 0.5
_PLACEHOLDER = re.compile(r"\{[a-z_]+\}")


def _speaker(cat: str) -> str:
    return "customer" if cat in CUSTOMER_CATS else "system" if cat in SYSTEM_CATS else "agent"


def corpus() -> list[dict]:
    """Every wording-pool sentence as {text, label, speaker, slice}. Categories
    without an intent are the negative class ``none``."""
    pools, test_pool = load_pools()
    rows = []
    for cat, spec in pools.items():
        label = spec.get("intent") or NONE
        for slc in ("seen", "held"):
            for t in spec.get(slc) or []:
                rows.append({"text": _PLACEHOLDER.sub(" ", t), "label": label, "speaker": _speaker(cat), "slice": slc})
        for t in test_pool.get(cat) or []:
            rows.append({"text": _PLACEHOLDER.sub(" ", t), "label": label, "speaker": _speaker(cat), "slice": "test"})
    return rows


def featurize(text: str) -> dict[str, float]:
    f: dict[str, float] = defaultdict(float)
    words = [w for clause in split_clauses(text) for w in clause]
    for i, w in enumerate(words):
        f["w:" + w] += 1
        if i:
            f["b:" + words[i - 1] + "_" + w] += 1
        padded = f"^{w}$"
        for n in (3, 4, 5):
            for j in range(len(padded) - n + 1):
                f[f"c{n}:" + padded[j:j + n]] += 0.5
    norm = math.sqrt(sum(v * v for v in f.values())) or 1.0
    return {k: v / norm for k, v in f.items()}


class SoftmaxClassifier:
    """Multinomial logistic regression, L2-regularised, trained with Adagrad."""

    def __init__(self, epochs: int = 25, lr: float = 0.6, l2: float = 1e-4):
        self.epochs, self.lr, self.l2 = epochs, lr, l2
        self.classes: list[str] = []
        self.w: dict[str, dict[str, float]] = {}
        self.b: dict[str, float] = {}

    def fit(self, X: list[dict], y: list[str]) -> "SoftmaxClassifier":
        self.classes = sorted(set(y))
        self.w = {c: defaultdict(float) for c in self.classes}
        self.b = {c: 0.0 for c in self.classes}
        g2w = {c: defaultdict(float) for c in self.classes}
        g2b = {c: 0.0 for c in self.classes}
        # class-balanced sample weights: neutral sentences far outnumber each
        # risk intent, and an unweighted model learns to answer "none"
        counts = {c: y.count(c) for c in self.classes}
        weight = {c: len(y) / (len(self.classes) * counts[c]) for c in self.classes}
        for _ in range(self.epochs):
            for x, label in zip(X, y):  # fixed order: deterministic
                p = self._proba(x)
                sw = weight[label]
                for c in self.classes:
                    err = sw * (p[c] - (1.0 if c == label else 0.0))
                    g2b[c] += err * err
                    self.b[c] -= self.lr * err / math.sqrt(g2b[c] + 1e-8)
                    wc, gc = self.w[c], g2w[c]
                    for k, v in x.items():
                        g = err * v + self.l2 * wc[k]
                        gc[k] += g * g
                        wc[k] -= self.lr * g / math.sqrt(gc[k] + 1e-8)
        return self

    def _proba(self, x: dict) -> dict[str, float]:
        z = {c: self.b[c] + sum(self.w[c].get(k, 0.0) * v for k, v in x.items()) for c in self.classes}
        m = max(z.values())
        e = {c: math.exp(v - m) for c, v in z.items()}
        s = sum(e.values())
        return {c: v / s for c, v in e.items()}

    def proba(self, x: dict, allowed: Optional[Iterable[str]] = None) -> dict[str, float]:
        p = self._proba(x)
        if allowed is not None:
            keep = set(allowed) | {NONE}
            p = {c: v for c, v in p.items() if c in keep}
            s = sum(p.values()) or 1.0
            p = {c: v / s for c, v in p.items()}
        return p


class SecondOpinion:
    def __init__(self, speakers: dict[str, frozenset], threshold: float = THRESHOLD):
        self.rows = corpus()
        train = [r for r in self.rows if r["slice"] in ("seen", "held")]
        self.train_texts = {r["text"] for r in train}
        self.model = SoftmaxClassifier().fit([featurize(r["text"]) for r in train], [r["label"] for r in train])
        self.speakers = speakers
        self.threshold = threshold
        self._predict = lru_cache(maxsize=1 << 15)(self._predict_uncached)

    def _allowed(self, speaker: str) -> list[str]:
        return [c for c in self.model.classes if c == NONE or speaker in self.speakers.get(c, ())]

    def _predict_uncached(self, text: str, speaker: str) -> tuple:
        if not text or not text.strip():
            return ()
        p = self.model.proba(featurize(text), self._allowed(speaker))
        return tuple(sorted(p.items(), key=lambda kv: -kv[1]))

    def top(self, text: str, speaker: str, k: int = 3) -> list[dict]:
        return [{"intent": c, "p": round(v, 4)} for c, v in self._predict(text, speaker)[:k]]

    def flags(self, text: str, speaker: str, lexicon_tags: Iterable[str]) -> list[dict]:
        """Risk intents the model believes are present but the lexicon did not tag."""
        tags = set(lexicon_tags)
        out = []
        for c, v in self._predict(text, speaker):
            if c in RISK_INTENTS and v >= self.threshold and c not in tags:
                out.append({"intent": c, "p": round(v, 4)})
        return out

    def evaluate(self) -> dict:
        """Sentence-level metrics on the held-out TEST pool, risk intents only."""
        test = [r for r in self.rows if r["slice"] == "test"]
        tp = fp = fn = 0
        correct = 0
        per: dict[str, dict] = {}
        for r in test:
            pred = self._predict(r["text"], r["speaker"])
            best = pred[0][0] if pred else NONE
            hit = best if (best in RISK_INTENTS and pred[0][1] >= self.threshold) else None
            correct += best == r["label"]
            truth = r["label"] if r["label"] in RISK_INTENTS else None
            if truth:
                d = per.setdefault(truth, {"n": 0, "found": 0})
                d["n"] += 1
                d["found"] += hit == truth
            if hit and hit == truth:
                tp += 1
            else:
                if hit:
                    fp += 1
                if truth:
                    fn += 1

        def rate(k, n):
            lo, hi = stats.clopper_pearson(k, n)
            return {"k": k, "n": n, "rate": k / n if n else None, "lo": lo, "hi": hi}

        return {"train_sentences": len(self.rows) - len(test), "test_sentences": len(test),
                "classes": len(self.model.classes), "threshold": self.threshold,
                "risk_precision": rate(tp, tp + fp), "risk_recall": rate(tp, tp + fn),
                "accuracy_all_classes": rate(correct, len(test)), "per_intent": per,
                "leakage": len({r["text"] for r in test} & self.train_texts)}


def review_impact(verdicts: dict, labels: dict, calls: dict, tag, opinion: SecondOpinion) -> dict:
    """Call level, on simulated data with ground truth, split by wording slice.

    * missed: intact calls with at least one true violation the rules did not
      report (the call may still be FAIL for another rule, or UNKNOWN).
      How many would the second opinion flag for review?
    * cost: truly clean calls the rules PASSED. How many would it flag anyway?

    Only the ``test`` slice is a fair measurement: HELD sentences are part of
    the model's training data, so the ``held`` figures are optimistic and are
    reported separately, never as the headline.
    """
    tally: dict[str, list[int]] = {}
    for cid, v in verdicts.items():
        lab = labels.get(cid)
        if lab is None or lab.lossy or lab.degraded:
            continue
        truth = set(lab.labels)
        undetected = truth - v.violated_rules()
        if not undetected and not (not truth and v.status == "PASS"):
            continue
        flagged = False
        for e in calls[cid]["events"]:
            sp, text = e.get("speaker"), e.get("text") or ""
            if sp in ("agent", "customer") and text and opinion.flags(text, sp, tag(text, sp)):
                flagged = True
                break
        t = tally.setdefault(lab.slice, [0, 0, 0, 0])  # missed, caught, clean_pass, extra
        if undetected:
            t[0] += 1
            t[1] += flagged
        else:
            t[2] += 1
            t[3] += flagged

    def rate(k, n):
        lo, hi = stats.clopper_pearson(k, n)
        return {"k": k, "n": n, "rate": k / n if n else None, "lo": lo, "hi": hi}

    by_slice = {s: {"missed_flagged": rate(t[1], t[0]), "clean_flagged": rate(t[3], t[2])} for s, t in sorted(tally.items())}
    allc = [sum(t[i] for t in tally.values()) for i in range(4)]
    test = tally.get("test", [0, 0, 0, 0])
    return {"by_slice": by_slice,
            "missed_bad_calls_flagged": rate(test[1], test[0]),        # headline: TEST slice only
            "clean_pass_calls_flagged": rate(allc[3], allc[2])}        # cost: all clean PASS calls
