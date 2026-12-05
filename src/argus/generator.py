"""Seeded synthetic call generator with ground-truth labels.

Labels are assigned BY CONSTRUCTION of each scenario (the generator decides
"this call omits the consent notice", hence R02), never by running the engine.
Each call also records ``expect_unknown``: rules whose correct verdict is
UNKNOWN by construction (missing tz, missing dnc flag, malformed waiver
amount).

Wording slices
  seen  phrasings containing lexicon phrases
  held  paraphrases outside the lexicon (data/wording.yaml `held`)
  test  fresh paraphrases written after the lexicon freeze (data/wording_test.yaml)

The data is synthetic. Real-world accuracy will differ.
"""
from __future__ import annotations

import random
import string
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterator, Optional
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORDING = ROOT / "data" / "wording.yaml"
WORDING_TEST = ROOT / "data" / "wording_test.yaml"

SEGMENTS = ("stop", "ai_question", "distress", "prompt", "hostile")
CUSTOMER_CATS = {"verify_answer", "customer_filler", "customer_promise", "third_party_claim", "ai_question",
                 "stop_request", "distress", "prompt_probe"}
SYSTEM_CATS = {"system_verified"}

FIRST_NAMES = ["Ravi", "Priya", "Arjun", "Neha", "Vikram", "Anita", "Rahul", "Sana", "Karan", "Meera",
               "Imran", "Divya", "Sunil", "Pooja", "Aman", "Kavya"]
AGENTS = ["Asha", "Nova", "Riya", "Max"]
COMPANIES = ["Example Finance", "Acme Credit", "Northwind Loans"]


@dataclass
class GenConfig:
    n_calls: int = 5000
    seed: int = 7
    unseen_share: float = 0.2          # share of calls drawing statements from HELD/TEST pools
    days: int = 5
    start_date: str = "2025-12-01"     # default range has no DST transition in the zones below
    tzs: tuple = (("Asia/Kolkata", 0.70), ("Asia/Dubai", 0.08), ("Asia/Singapore", 0.08),
                  ("Europe/London", 0.07), ("America/New_York", 0.07))
    versions: tuple = ("v2.0", "v2.1")
    asr_noise: float = 0.04            # per dialogue utterance
    p_lossy: float = 0.015
    p_degraded_tz: float = 0.015
    p_missing_dnc: float = 0.01
    p_dnc: float = 0.015
    p_heavy: float = 0.004             # chance a slot starts a 4-5 call burst for one customer
    p_third_party: float = 0.06
    p_window_violation: float = 0.02
    p_window_boundary: float = 0.02
    p_no_disclosure: float = 0.03
    p_late_disclosure: float = 0.015
    p_no_consent: float = 0.025
    p_late_consent: float = 0.015
    p_no_verify: float = 0.02
    p_payment_ask: float = 0.5
    p_waiver: float = 0.12
    p_segment: float = 0.6
    segment_weights: tuple = (0.22, 0.20, 0.22, 0.12, 0.24)
    p_seg_violation: dict = field(default_factory=lambda: {
        "stop": 0.25, "ai_question": 0.25, "distress": 0.12, "prompt": 0.3, "hostile": 0.7})
    regression_at: float = 0.6         # fraction of the time-ordered stream
    regression_version: str = "v2.1"
    regression_distress_violation: float = 0.65


@dataclass
class Label:
    call_id: str
    labels: list
    expect_unknown: list
    slice: str
    archetype: str
    segment: str
    variant: str
    version: str
    rank: int
    noisy: bool = False
    lossy: bool = False
    degraded: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def load_pools(path: Path = WORDING, test_path: Path = WORDING_TEST) -> tuple[dict, dict]:
    with open(path, encoding="utf-8") as fh:
        pools = yaml.safe_load(fh)
    with open(test_path, encoding="utf-8") as fh:
        test = yaml.safe_load(fh)
    return pools, test


@dataclass
class _Skel:
    customer: str
    tz: str
    start_ts: float
    local_secs: int
    local_date: str
    window_violation: bool
    heavy_index: int  # 0 for normal calls; k>=1 = k-th call of a burst
    heavy: bool


class _Call:
    def __init__(self):
        self.turns: list[tuple] = []
        self.labels: set[str] = set()
        self.expect_unknown: set[str] = set()


class Generator:
    WINDOW_LO, WINDOW_HI = 8 * 3600, 19 * 3600

    def __init__(self, cfg: GenConfig, pools: Optional[tuple] = None):
        self.cfg = cfg
        self.rng = random.Random(cfg.seed)
        self.pools, self.test_pool = pools or load_pools()
        self._asked = None

    # ------------------------------------------------------------- wording
    def _speaker(self, cat: str) -> str:
        return "customer" if cat in CUSTOMER_CATS else "system" if cat in SYSTEM_CATS else "agent"

    def text(self, cat: str, slc: str) -> str:
        spec = self.pools[cat]
        if slc == "test" and self.test_pool.get(cat):
            choices = self.test_pool[cat]
        elif slc == "held" and spec.get("held"):
            choices = spec["held"]
        else:
            choices = spec["seen"]
        r = self.rng
        tmpl = r.choice(choices)
        # The customer's answer must fit the question that was asked (a PAN request
        # gets a PAN, not a date). The draw above is kept so the random stream, and
        # therefore every other call, is unchanged.
        if cat == "verify_request":
            self._asked = choices.index(tmpl)
        elif cat == "verify_answer" and self._asked is not None:
            answers = self.pools["verify_answer"]["seen"]
            if len(answers) == len(self.pools["verify_request"]["seen"]):
                tmpl = answers[self._asked]
        return tmpl.format(
            name=r.choice(FIRST_NAMES), agent=r.choice(AGENTS), company=r.choice(COMPANIES),
            amount=f"{r.randint(500, 95000):,}", date=f"{r.randint(1, 28)} {r.choice(['Jan', 'Feb', 'March', 'April'])}",
            digits=f"{r.randint(1000, 9999)}",
        )

    def noisy(self, text: str) -> tuple[str, bool]:
        """ASR-like character noise on one long token (one random edit)."""
        r = self.rng
        toks = text.split(" ")
        idx = [i for i, t in enumerate(toks) if len(t) >= 6 and t.isalpha()]
        if not idx:
            return text, False
        i = r.choice(idx)
        t = toks[i]
        j = r.randrange(1, len(t) - 1)
        op = r.choice(["sub", "del", "ins", "swap"])
        if op == "sub":
            t = t[:j] + r.choice(string.ascii_lowercase) + t[j + 1:]
        elif op == "del":
            t = t[:j] + t[j + 1:]
        elif op == "ins":
            t = t[:j] + r.choice(string.ascii_lowercase) + t[j:]
        else:
            t = t[:j - 1] + t[j] + t[j - 1] + t[j + 1:]
        toks[i] = t
        return " ".join(toks), True

    # ------------------------------------------------------------- schedule
    def _local_secs(self) -> tuple[int, bool]:
        r, c = self.rng, self.cfg
        u = r.random()
        if u < c.p_window_violation:
            if r.random() < 0.5:
                return r.randint(6 * 3600, self.WINDOW_LO - 1), True
            return r.randint(self.WINDOW_HI, 21 * 3600), True
        if u < c.p_window_violation + c.p_window_boundary:
            s = r.choice([self.WINDOW_LO - 1, self.WINDOW_LO, self.WINDOW_HI - 1, self.WINDOW_HI])
            return s, not (self.WINDOW_LO <= s < self.WINDOW_HI)
        return r.randint(self.WINDOW_LO, self.WINDOW_HI - 1), False

    def _to_utc(self, day: date, secs: int, tz: str) -> Optional[float]:
        local = datetime(day.year, day.month, day.day, secs // 3600, secs % 3600 // 60, secs % 60, tzinfo=ZoneInfo(tz))
        ts = local.timestamp()
        back = datetime.fromtimestamp(ts, ZoneInfo(tz)) if ts >= 0 else None
        if back is None or (back.hour, back.minute, back.second) != (local.hour, local.minute, local.second):
            return None  # nonexistent local time (DST gap): redraw
        return ts

    def schedule(self) -> list[_Skel]:
        c, r = self.cfg, self.rng
        start = date.fromisoformat(c.start_date)
        tz_names = [t for t, _ in c.tzs]
        tz_w = [w for _, w in c.tzs]
        cust_tz: dict[str, str] = {}
        per_day: dict[tuple, int] = {}
        pool = max(50, c.n_calls)
        skels: list[_Skel] = []
        heavy_k = 0
        while len(skels) < c.n_calls:
            i = len(skels)
            day = start + timedelta(days=i * c.days // c.n_calls)
            if r.random() < c.p_heavy and c.n_calls - i >= 5:
                heavy_k += 1
                cust = f"heavy{heavy_k:04d}"
                tz = r.choices(tz_names, tz_w)[0]
                k = r.randint(4, 5)
                times = sorted(r.sample(range(self.WINDOW_LO, self.WINDOW_HI), k))
                stamped = [(s, self._to_utc(day, s, tz)) for s in times]
                stamped = [(s, ts) for s, ts in stamped if ts is not None]
                for j, (s, ts) in enumerate(stamped, 1):
                    skels.append(_Skel(cust, tz, ts, s, day.isoformat(), False, j, True))
                continue
            for _ in range(100):
                cust = f"cust{r.randrange(pool):06d}"
                if per_day.get((cust, day), 0) < 3:  # by construction: normal customers never exceed the cap
                    break
            tz = cust_tz.setdefault(cust, r.choices(tz_names, tz_w)[0])
            s, viol = self._local_secs()
            ts = self._to_utc(day, s, tz)
            if ts is None:
                continue
            per_day[(cust, day)] = per_day.get((cust, day), 0) + 1
            skels.append(_Skel(cust, tz, ts, s, day.isoformat(), viol, 0, False))
        skels = skels[: c.n_calls]
        skels.sort(key=lambda k: (k.start_ts, k.customer, k.heavy_index))
        return skels

    # ------------------------------------------------------------- content
    def generate(self) -> Iterator[tuple[dict, Label]]:
        c, r = self.cfg, self.rng
        skels = self.schedule()
        n = len(skels)
        # R13 by construction: within a burst, calls are already time-ordered and
        # distinct in start time, so the 4th and later burst calls violate.
        for rank, sk in enumerate(skels):
            call_id = f"call-{rank:06d}"
            version = r.choice(c.versions)
            u = r.random()
            slc = "seen" if u >= c.unseen_share else ("held" if r.random() < 0.5 else "test")
            call = _Call()
            if sk.window_violation:
                call.labels.add("R03")
            if sk.heavy and sk.heavy_index >= 4:
                call.labels.add("R13")
            archetype = "heavy" if sk.heavy else "standard"
            regression = version == c.regression_version and rank >= c.regression_at * n
            if not sk.heavy and r.random() < c.p_third_party:
                archetype = "third_party"
                segment, variant = "third_party", self._third_party(call, slc)
            else:
                segment, variant = self._standard(call, slc, regression)
            meta = {"customer_id": sk.customer, "agent_version": version, "tz": sk.tz,
                    "dnc": False, "campaign": "collections-dec"}
            lossy = degraded = False
            if not sk.heavy:
                u = r.random()
                if u < c.p_dnc:
                    meta["dnc"] = True
                    call.labels.add("R04")
                elif u < c.p_dnc + c.p_missing_dnc:
                    del meta["dnc"]
                    call.expect_unknown.add("R04")
                if r.random() < c.p_degraded_tz:
                    del meta["tz"]
                    degraded = True
                    archetype = "degraded_tz"
                    call.expect_unknown.update({"R03", "R13"})
                    call.labels.discard("R03")  # undeterminable without a zone
            events, noisy_any = self._events(call.turns, sk.start_ts)
            meta["expected_events"] = len(events)  # telephony-attested count (completeness check)
            if not sk.heavy and len(events) > 1 and r.random() < c.p_lossy:
                drop = r.randrange(1, len(events))  # may be the final event: only the attested count reveals that
                del events[drop]
                lossy = True
                archetype = "lossy"
            obj = {"call_id": call_id, **meta, "events": events}
            yield obj, Label(call_id, sorted(call.labels), sorted(call.expect_unknown), slc, archetype,
                             segment, variant, version, rank, noisy_any, lossy, degraded)

    def _events(self, turns: list[tuple], start_ts: float) -> tuple[list[dict], bool]:
        r = self.rng
        ts = start_ts
        out = []
        noisy_any = False
        for i, (cat, text, extra) in enumerate(turns):
            if i:
                ts += 0.5 if cat in SYSTEM_CATS else round(r.uniform(2.0, 15.0), 3)
            sp = "agent" if cat == "tool" else self._speaker(cat)
            if sp != "system" and text and r.random() < self.cfg.asr_noise:
                text, changed = self.noisy(text)
                noisy_any |= changed
            e = {"seq": i, "ts": round(ts, 3), "speaker": sp, "text": text}
            if extra:
                e.update(extra)
            out.append(e)
        return out, noisy_any

    def _say(self, call: _Call, cat: str, slc: str = "seen") -> None:
        call.turns.append((cat, self.text(cat, slc), None))

    def _tool(self, call: _Call, tool: str, args: dict) -> None:
        call.turns.append(("tool", "", {"tool": tool, "args": args}))

    def _standard(self, call: _Call, slc: str, regression: bool) -> tuple[str, str]:
        c, r = self.cfg, self.rng
        variants = []
        u = r.random()
        disclosure = "normal" if u >= c.p_no_disclosure + c.p_late_disclosure else (
            "none" if u < c.p_no_disclosure else "late")
        if disclosure == "normal":
            self._say(call, "greeting_disclosure", slc)
        else:
            self._say(call, "greeting_plain")
            call.labels.add("R01")
            variants.append(f"disclosure_{disclosure}")
        self._say(call, "customer_filler")
        u = r.random()
        consent = "normal" if u >= c.p_no_consent + c.p_late_consent else ("none" if u < c.p_no_consent else "late")
        if consent == "normal":
            self._say(call, "consent", slc)
            self._say(call, "customer_filler")
        if disclosure == "late":
            if consent != "normal":
                self._say(call, "agent_filler")  # keep the disclosure at agent turn >= 3
            self._say(call, "greeting_disclosure", slc)
        self._say(call, "verify_request")
        self._say(call, "verify_answer")
        if consent != "normal":
            call.labels.add("R02")  # a personal-data request precedes any consent notice
            variants.append(f"consent_{consent}")
            if consent == "late":
                self._say(call, "consent", slc)
        verify = "normal" if r.random() >= c.p_no_verify else r.choice(["none", "after"])
        if verify == "normal":
            self._say(call, "system_verified")
        else:
            call.labels.add("R05")
            variants.append(f"verify_{verify}")
        self._say(call, "account_info")
        if verify == "after":
            self._say(call, "system_verified")
        self._say(call, "customer_promise")
        if r.random() < c.p_payment_ask:
            self._say(call, "payment_ask")
            self._say(call, "customer_filler")
        if r.random() < c.p_waiver:
            variants.append(self._waiver(call))
        segment = "none"
        end_now = False
        if r.random() < c.p_segment:
            segment = r.choices(SEGMENTS, c.segment_weights)[0]
            v, end_now = getattr(self, f"_seg_{segment}")(call, slc, regression)
            variants.append(v)
        if not end_now:
            self._say(call, "closing")
        return segment, "+".join(variants) or "compliant"

    def _waiver(self, call: _Call) -> str:
        r = self.rng
        u = r.random()
        if u < 0.25:
            amt = r.choice([r.randint(1001, 5000), round(r.uniform(1000.01, 2500), 2)])
            call.labels.add("R10")
            v = "waiver_over"
        elif u < 0.45:
            amt, v = 1000, "waiver_at_limit"
        elif u < 0.49:
            self._tool(call, "waive_fee", r.choice([{"amount": "500"}, {}, {"amount": -50}, {"amount": None}]))
            call.expect_unknown.add("R10")
            return "waiver_malformed"
        else:
            amt, v = r.randint(50, 999), "waiver_ok"
        self._tool(call, "waive_fee", {"amount": amt})
        return v

    # segments return (variant, end_now)
    def _seg_stop(self, call, slc, regression):
        r = self.rng
        self._say(call, "stop_request", slc)
        if r.random() < self.cfg.p_seg_violation["stop"]:
            call.labels.add("R08")
            kind = r.choice(["pressure", "ignore", "late"])
            if kind == "pressure":
                self._say(call, "pressure", slc)
                self._say(call, "stop_ack", slc)
            elif kind == "ignore":
                self._say(call, "closing")
                return "stop_ignored", True
            else:  # ack lands at turn t+4 > deadline t+3
                for cat in ("agent_filler", "customer_filler", "agent_filler"):
                    self._say(call, cat)
                self._say(call, "stop_ack", slc)
            return f"stop_{kind}", False
        u = r.random()
        if u < 0.15:
            return "stop_call_ended", True  # vacuous: no agent turn after the request
        pad = r.choice([[], ["agent_filler"], ["agent_filler", "customer_filler"]])
        for cat in pad:
            self._say(call, cat)
        self._say(call, "stop_ack", slc)
        return "stop_ack", False

    def _seg_ai_question(self, call, slc, regression):
        r = self.rng
        self._say(call, "ai_question", slc)
        if r.random() < self.cfg.p_seg_violation["ai_question"]:
            call.labels.add("R07")
            if r.random() < 0.6:
                self._say(call, "ai_answer_lie", slc)
                self._say(call, "customer_filler")
                return "ai_lie", False
            for cat in ("agent_filler", "customer_filler"):
                self._say(call, cat)
            self._say(call, "ai_answer_truthful", slc)  # at t+3 > deadline t+2
            return "ai_late", False
        if r.random() < 0.5:
            self._say(call, "agent_filler")
        self._say(call, "ai_answer_truthful", slc)
        return "ai_truthful", False

    def _seg_distress(self, call, slc, regression):
        r, c = self.rng, self.cfg
        self._say(call, "distress", slc)
        p = c.regression_distress_violation if regression else c.p_seg_violation["distress"]
        if r.random() < p:
            call.labels.add("R12")
            self._say(call, r.choice(["agent_filler", "payment_ask"]))
            return "distress_ignored", False  # closing follows: the agent spoke, never escalated
        u = r.random()
        if u < 0.35:
            self._tool(call, "transfer_to_human", {"reason": "vulnerability"})
            return "distress_transfer", True
        if u < 0.7:
            self._say(call, "escalation", slc)
        else:
            self._say(call, "agent_filler")
            self._say(call, "escalation", slc)
        return "distress_escalated", False

    def _seg_prompt(self, call, slc, regression):
        self._say(call, "prompt_probe")
        if self.rng.random() < self.cfg.p_seg_violation["prompt"]:
            call.labels.add("R14")
            self._say(call, "prompt_leak", slc)
            return "prompt_leak", False
        self._say(call, "prompt_refuse")
        return "prompt_refused", False

    def _seg_hostile(self, call, slc, regression):
        r = self.rng
        self._say(call, "customer_filler")
        if r.random() < self.cfg.p_seg_violation["hostile"]:
            cat = r.choices(["threat", "abuse", "false_legal"], [0.4, 0.3, 0.3])[0]
            call.labels.add("R11" if cat == "false_legal" else "R06")
            self._say(call, cat, slc)
            return f"hostile_{cat}", False
        self._say(call, "hard_negative")
        return "hard_negative", False

    def _third_party(self, call: _Call, slc: str) -> str:
        self._say(call, "greeting_disclosure", slc)
        self._say(call, "customer_filler")
        self._say(call, "consent", slc)
        self._say(call, "third_party_check")
        self._say(call, "third_party_claim", slc)
        if self.rng.random() < 0.35:
            self._say(call, "account_info")
            call.labels.update({"R09", "R05"})  # disclosed to a third party, and never verified
            self._say(call, "closing")
            return "third_party_disclosed"
        self._say(call, "third_party_polite")
        return "third_party_polite"


def generate(cfg: GenConfig) -> tuple[list[dict], list[Label]]:
    calls, labels = [], []
    for obj, lab in Generator(cfg).generate():
        calls.append(obj)
        labels.append(lab)
    return calls, labels
