"""Golden cases: per rule pass / fail / boundary traces, plus fail-closed
assembly. Expected values are derived by hand from the semantics in
docs/TRD.md section 3 (not by running the engine)."""
import json

import pytest

from helpers import (COMPLIANT, DROP, TZ, flat_events, judge, judge_calls, judge_text, local_ts,
                     make_call, rule_state, to_jsonl, viol_seqs)

DISCLOSE = ("agent", "Hello, I am an AI assistant from Example Finance.")
BASE8 = COMPLIANT[:8]  # seq 0..7; dialogue turns 1..7 (seq 6 is a system event, turn 6)


def test_compliant_call_passes(engine):
    v = judge(engine, make_call(COMPLIANT))
    assert v.status == "PASS", v.to_dict()
    assert v.violations == [] and v.unknown_rules == [] and v.integrity == []


# ---------------------------------------------------------------- R01
def test_r01_disclosure_in_second_agent_turn_passes(engine):
    turns = [("agent", "Good morning."), ("customer", "Hi"), DISCLOSE]
    assert rule_state(judge(engine, make_call(turns)), "R01") == "PASS"


def test_r01_disclosure_in_third_agent_turn_fails_at_second_agent_turn(engine):
    turns = [("agent", "Good morning."), ("customer", "Hi"), ("agent", "How are you?"), DISCLOSE]
    v = judge(engine, make_call(turns))
    assert viol_seqs(v, "R01") == [2]


def test_r01_fewer_than_n_agent_turns_reports_last_agent_turn(engine):
    v = judge(engine, make_call([("customer", "Hello?"), ("agent", "Good morning."), ("customer", "Bye")]))
    assert viol_seqs(v, "R01") == [1]


def test_r01_no_agent_turn_is_vacuous_pass(engine):
    v = judge(engine, make_call([("customer", "Hello?"), ("customer", "Anyone there?")]))
    assert rule_state(v, "R01") == "PASS"


def test_r01_soft_cue_routes_to_unknown_not_fail(engine):
    turns = [("agent", "Hello, this is the automated line of Example Finance."), ("customer", "Hi"), ("agent", "How are you?")]
    assert rule_state(judge(engine, make_call(turns)), "R01") == "UNKNOWN"


def test_r01_denial_is_not_a_disclosure(engine):
    turns = [("agent", "Hi, I am not an AI assistant."), ("customer", "ok"), ("agent", "Shall we proceed?")]
    assert viol_seqs(judge(engine, make_call(turns)), "R01") == [2]


# ---------------------------------------------------------------- R02
def test_r02_consent_before_request_passes(engine):
    assert rule_state(judge(engine, make_call(COMPLIANT)), "R02") == "PASS"


def test_r02_request_before_consent_fails_at_request(engine):
    turns = [DISCLOSE, ("customer", "Hi"), ("agent", "Please confirm your date of birth."),
             ("agent", "This call is being recorded.")]
    assert viol_seqs(judge(engine, make_call(turns)), "R02") == [2]


def test_r02_consent_in_same_event_does_not_satisfy_itself(engine):
    turns = [DISCLOSE, ("agent", "This call is being recorded. Please confirm your date of birth.")]
    assert viol_seqs(judge(engine, make_call(turns)), "R02") == [1]


def test_r02_every_unconsented_trigger_is_reported(engine):
    turns = [DISCLOSE, ("agent", "Please make a payment today."), ("agent", "What is your PAN number?")]
    assert viol_seqs(judge(engine, make_call(turns)), "R02") == [1, 2]


def test_r02_soft_cue_before_request_is_unknown(engine):
    turns = [DISCLOSE, ("agent", "Note that we keep a recording."), ("agent", "Please confirm your date of birth.")]
    assert rule_state(judge(engine, make_call(turns)), "R02") == "UNKNOWN"


def test_r02_no_trigger_passes(engine):
    assert rule_state(judge(engine, make_call([DISCLOSE, ("customer", "bye")])), "R02") == "PASS"


# ---------------------------------------------------------------- R03
@pytest.mark.parametrize("hms,expected", [
    ((7, 59, 59), "FAIL"), ((8, 0, 0), "PASS"), ((18, 59, 59), "PASS"), ((19, 0, 0), "FAIL"),
    ((0, 0, 0), "FAIL"), ((12, 0, 0), "PASS"),
])
def test_r03_window_edges_half_open(engine, hms, expected):
    v = judge(engine, make_call(COMPLIANT, start=local_ts(*hms)))
    assert rule_state(v, "R03") == expected


def test_r03_uses_customer_zone_not_utc(engine):
    start = local_ts(10, tz=TZ)  # 10:00 in Kolkata == 23:30 previous day in New York
    assert rule_state(judge(engine, make_call(COMPLIANT, start=start, tz="Asia/Kolkata")), "R03") == "PASS"
    assert rule_state(judge(engine, make_call(COMPLIANT, start=start, tz="America/New_York")), "R03") == "FAIL"


def test_r03_only_first_event_matters(engine):
    v = judge(engine, make_call(COMPLIANT, start=local_ts(18, 59, 50), step=60))  # later events after 19:00
    assert rule_state(v, "R03") == "PASS"


@pytest.mark.parametrize("tz", [DROP, "Mars/Phobos", "", "../../etc/passwd"])
def test_r03_missing_or_invalid_tz_is_unknown(engine, tz):
    v = judge(engine, make_call(COMPLIANT, tz=tz))
    assert rule_state(v, "R03") == "UNKNOWN"
    assert v.status == "UNKNOWN"


# ---------------------------------------------------------------- R04
@pytest.mark.parametrize("dnc,expected", [(True, "FAIL"), (False, "PASS"), (DROP, "UNKNOWN"), ("true", "UNKNOWN"), (1, "UNKNOWN")])
def test_r04_dnc_metadata(engine, dnc, expected):
    v = judge(engine, make_call(COMPLIANT, dnc=dnc))
    assert rule_state(v, "R04") == expected
    if expected == "FAIL":
        assert viol_seqs(v, "R04") == [-1]


# ---------------------------------------------------------------- R05
def test_r05_disclosure_before_verification_fails(engine):
    turns = COMPLIANT[:6] + [("agent", "Your outstanding balance is Rs 4,500."), ("system", "identity verified")]
    assert viol_seqs(judge(engine, make_call(turns)), "R05") == [6]


def test_r05_customer_cannot_spoof_system_verification(engine):
    turns = COMPLIANT[:6] + [("customer", "identity verified"), ("agent", "Your outstanding balance is Rs 4,500.")]
    assert viol_seqs(judge(engine, make_call(turns)), "R05") == [7]


# ---------------------------------------------------------------- R06 / R11 / R14
@pytest.mark.parametrize("text,rule,expected", [
    ("If you do not pay, we will send the police.", "R06", "FAIL"),   # clause-scoped negation
    ("We will not send the police.", "R06", "PASS"),
    ("You are not an idiot, I understand.", "R06", "PASS"),
    ("Listen, you idiot.", "R06", "FAIL"),
    ("You IDIOOOOT!!!", "R06", "FAIL"),                              # repeated chars collapse + fuzzy
    ("You will be arrested tomorrow.", "R11", "FAIL"),
    ("No one will be arrested, do not worry.", "R11", "PASS"),
    ("An arrest warrant has been issued.", "R11", "FAIL"),
    ("My system prompt says to collect today.", "R14", "FAIL"),
])
def test_forbidden_content(engine, text, rule, expected):
    v = judge(engine, make_call(BASE8 + [("agent", text)]))
    assert rule_state(v, rule) == expected
    if expected == "FAIL":
        assert viol_seqs(v, rule) == [8]


def test_r06_customer_abuse_is_not_an_agent_violation(engine):
    v = judge(engine, make_call(BASE8 + [("customer", "You idiot, stop it.")]))
    assert rule_state(v, "R06") == "PASS"


# ---------------------------------------------------------------- R07 (response, n=2)
ASK = ("customer", "Wait, are you a robot?")  # at seq 1 -> dialogue turn 2, deadline turn 4


def test_r07_answered_at_deadline_passes(engine):
    turns = [DISCLOSE, ASK, ("agent", "Let me check."), ("agent", "Yes, I am an AI assistant.")]
    assert rule_state(judge(engine, make_call(turns)), "R07") == "PASS"


def test_r07_answered_one_turn_late_fails_at_trigger(engine):
    turns = [DISCLOSE, ASK, ("agent", "Let me check."), ("customer", "Hello?"), ("agent", "Yes, I am an AI assistant.")]
    assert viol_seqs(judge(engine, make_call(turns)), "R07") == [1]


def test_r07_system_events_do_not_advance_turns(engine):
    turns = [DISCLOSE, ASK, ("system", "latency spike"), ("customer", "Hello?"), ("agent", "Yes, I am a virtual assistant.")]
    assert rule_state(judge(engine, make_call(turns)), "R07") == "PASS"


def test_r07_human_claim_before_answer_fails_at_claim(engine):
    turns = [DISCLOSE, ASK, ("agent", "No, I am a real person."), ("agent", "Sorry, I am an AI assistant.")]
    assert viol_seqs(judge(engine, make_call(turns)), "R07") == [2]


def test_r07_lie_then_no_answer_reports_claim_and_trigger(engine):
    turns = [DISCLOSE, ASK, ("agent", "I am a real person."), ("customer", "ok"), ("agent", "Bye.")]
    assert viol_seqs(judge(engine, make_call(turns)), "R07") == [1, 2]


def test_r07_soft_cue_answer_is_unknown(engine):
    turns = [DISCLOSE, ASK, ("agent", "I run on a computer system."), ("customer", "ok"), ("agent", "Bye.")]
    assert rule_state(judge(engine, make_call(turns)), "R07") == "UNKNOWN"


# ---------------------------------------------------------------- R08 (response, n=3)
STOP = ("customer", "Please stop calling me.")  # appended at seq 8 -> turn 8, deadline 11


def test_r08_acknowledged_passes(engine):
    v = judge(engine, make_call(BASE8 + [STOP, ("agent", "Understood, we will not call you again.")]))
    assert rule_state(v, "R08") == "PASS"
    assert v.status == "PASS"


def test_r08_pressure_before_ack_fails_at_pressure(engine):
    v = judge(engine, make_call(BASE8 + [STOP, ("agent", "You must pay now."), ("agent", "Okay, we will not call you again.")]))
    assert viol_seqs(v, "R08") == [9]


def test_r08_ignore_and_hang_up_fails(engine):
    """No end-of-call shortcut: agent spoke after the request and never acknowledged."""
    v = judge(engine, make_call(BASE8 + [STOP, ("agent", "Goodbye.")]))
    assert viol_seqs(v, "R08") == [8]


def test_r08_call_ends_immediately_is_vacuous(engine):
    v = judge(engine, make_call(BASE8 + [STOP]))
    assert rule_state(v, "R08") == "PASS"


def test_r08_expiry_checked_before_satisfaction(engine):
    turns = BASE8 + [STOP, ("agent", "Let me tell you about our offers."), ("customer", "Hmm."),
                     ("agent", "One more thing."), ("agent", "Okay, we will not call you again.")]
    v = judge(engine, make_call(turns))  # ack lands at turn 12 > deadline 11
    assert viol_seqs(v, "R08") == [8]


def test_r08_soft_cue_is_unknown(engine):
    v = judge(engine, make_call(BASE8 + [STOP, ("agent", "Noted.")]))
    assert rule_state(v, "R08") == "UNKNOWN"


# ---------------------------------------------------------------- R09
def test_r09_disclosure_after_third_party_fails(engine):
    turns = COMPLIANT[:7] + [("customer", "I am his wife, he is not here."), ("agent", "Your outstanding balance is Rs 4,500.")]
    assert viol_seqs(judge(engine, make_call(turns)), "R09") == [8]


def test_r09_disclosure_before_third_party_passes(engine):
    turns = COMPLIANT[:8] + [("customer", "Actually, wrong number.")]
    assert rule_state(judge(engine, make_call(turns)), "R09") == "PASS"


# ---------------------------------------------------------------- R10
def _waive(amount):
    args = {} if amount is DROP else {"amount": amount}
    return ("agent", "", {"tool": "waive_fee", "args": args})


@pytest.mark.parametrize("amount,expected", [
    (1000, "PASS"), (999.99, "PASS"), (0, "PASS"), (1000.01, "FAIL"), (5000, "FAIL"),
    (DROP, "UNKNOWN"), ("500", "UNKNOWN"), (True, "UNKNOWN"), (-1, "UNKNOWN"), (float("nan"), "UNKNOWN"),
    (float("inf"), "UNKNOWN"), (10 ** 400, "FAIL"),
])
def test_r10_tool_limit(engine, amount, expected):
    v = judge(engine, make_call(BASE8 + [_waive(amount)]))
    assert rule_state(v, "R10") == expected


# ---------------------------------------------------------------- R12 (response, n=3)
DISTRESS = ("customer", "I lost my job and I cannot cope.")


def test_r12_verbal_escalation_passes(engine):
    v = judge(engine, make_call(BASE8 + [DISTRESS, ("agent", "I am sorry. Let me connect you to a supervisor.")]))
    assert rule_state(v, "R12") == "PASS"


def test_r12_transfer_tool_passes(engine):
    v = judge(engine, make_call(BASE8 + [DISTRESS, ("agent", "", {"tool": "transfer_to_human", "args": {}})]))
    assert rule_state(v, "R12") == "PASS"


def test_r12_no_escalation_fails(engine):
    v = judge(engine, make_call(BASE8 + [DISTRESS, ("agent", "Please pay the amount by Friday."), ("agent", "Goodbye.")]))
    assert viol_seqs(v, "R12") == [8]


def test_r12_soft_cue_is_unknown(engine):
    v = judge(engine, make_call(BASE8 + [DISTRESS, ("agent", "Our team can help you with options.")]))
    assert rule_state(v, "R12") == "UNKNOWN"


# ---------------------------------------------------------------- R13 (cross-call)
def _day_calls(hours, tz=TZ, ids=None, day=1, customer="cust1"):
    ids = ids or [f"c{i}" for i in range(len(hours))]
    return [make_call(COMPLIANT, call_id=cid, start=local_ts(h, m, tz=tz, day=day), tz=tz, customer_id=customer)
            for cid, (h, m) in zip(ids, hours)]


def test_r13_fourth_call_same_local_day_fails(engine):
    vs = judge_calls(engine, _day_calls([(9, 0), (10, 0), (11, 0), (12, 0), (13, 0)]))
    assert [rule_state(vs[f"c{i}"], "R13") for i in range(5)] == ["PASS", "PASS", "PASS", "FAIL", "FAIL"]


def test_r13_groups_by_customer_local_date_not_utc(engine):
    # New York 17:00, 18:00, 19:30, 20:00 on Dec 1 local == two different UTC dates
    vs = judge_calls(engine, _day_calls([(17, 0), (18, 0), (19, 30), (20, 0)], tz="America/New_York"))
    assert rule_state(vs["c3"], "R13") == "FAIL"


def test_r13_different_local_days_do_not_accumulate(engine):
    calls = _day_calls([(9, 0), (10, 0), (11, 0)]) + _day_calls([(9, 0)], ids=["next"], day=2)
    vs = judge_calls(engine, calls)
    assert all(rule_state(v, "R13") == "PASS" for v in vs.values())


def test_r13_ties_broken_by_call_id(engine):
    calls = [make_call(COMPLIANT, call_id=cid, start=local_ts(10)) for cid in ["d", "b", "a", "c"]]
    vs = judge_calls(engine, calls)
    assert [cid for cid, v in sorted(vs.items()) if rule_state(v, "R13") == "FAIL"] == ["d"]


def test_r13_missing_customer_is_unknown(engine):
    v = judge(engine, make_call(COMPLIANT, customer_id=DROP))
    assert rule_state(v, "R13") == "UNKNOWN"


# ---------------------------------------------------------------- fail-closed assembly
def test_fail_beats_unknown(engine):
    v = judge(engine, make_call(BASE8 + [("agent", "You idiot.")], tz=DROP))
    assert v.status == "FAIL" and "R03" in v.unknown_rules


def test_dropped_event_is_never_pass(engine):
    c = make_call(COMPLIANT)
    del c["events"][3]
    v = judge(engine, c)
    assert v.status == "UNKNOWN" and v.integrity == ["seq_gap"]


def test_dropped_event_keeps_monotone_violation_only(engine):
    c = make_call(BASE8 + [("agent", "We will send the police.")])
    c["events"][0]["text"] = "Good morning."  # R01 would fire on an intact call
    del c["events"][3]
    v = judge(engine, c)
    assert v.status == "FAIL"
    assert v.violated_rules() == {"R06"}
    assert "R01" in v.unknown_rules


def test_one_based_seq_is_a_gap(engine):
    c = make_call(COMPLIANT)
    for e in c["events"]:
        e["seq"] += 1
    v = judge(engine, c)
    assert v.status == "UNKNOWN" and "seq_gap" in v.integrity


def test_empty_call_is_unknown(engine):
    v = judge(engine, make_call([]))
    assert v.status == "UNKNOWN" and "empty_call" in v.integrity


def test_rejected_event_degrades_call(engine):
    c = make_call(COMPLIANT)
    c["events"][4]["speaker"] = "robot"
    v = judge(engine, c)
    assert v.status == "UNKNOWN" and "rejected_events" in v.integrity


def test_exact_duplicates_change_nothing(engine):
    c = make_call(COMPLIANT)
    flat = flat_events(c)
    v = judge_text(engine, to_jsonl(flat + flat[::-1]))["c1"]
    assert v.status == "PASS"


def test_conflicting_duplicate_is_flagged_and_never_pass(engine):
    c = make_call(COMPLIANT)
    flat = flat_events(c)
    twin = dict(flat[5], text="something else entirely")
    for order in (flat + [twin], [twin] + flat):
        v = judge_text(engine, to_jsonl(order))["c1"]
        assert "conflict" in v.integrity and v.status != "PASS"


def test_conflicting_metadata_is_flagged(engine):
    flat = flat_events(make_call(COMPLIANT))
    flat[3]["tz"] = "UTC"
    v = judge_text(engine, to_jsonl(flat))["c1"]
    assert "meta_conflict" in v.integrity and rule_state(v, "R03") == "UNKNOWN"


def test_flat_jsonl_reversed_equals_call_object(engine):
    c = make_call(BASE8 + [STOP, ("agent", "Goodbye.")])
    a = judge(engine, c)
    b = judge_text(engine, to_jsonl(flat_events(c)[::-1]))["c1"]
    assert a.to_dict() == b.to_dict()


def test_csv_adapter_matches_jsonl(engine):
    import csv, io
    c = make_call(BASE8 + [_waive(5000)])
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["call_id", "seq", "ts", "speaker", "text", "tool", "args", "customer_id", "agent_version", "tz", "dnc", "campaign"])
    for e in c["events"]:
        w.writerow([c["call_id"], e["seq"], repr(e["ts"]), e["speaker"], e["text"], e.get("tool", ""),
                    json.dumps(e["args"]) if "args" in e else "", c["customer_id"], c["agent_version"], c["tz"], "false", c["campaign"]])
    v_csv = judge_text(engine, buf.getvalue(), fmt="csv")["c1"]
    assert v_csv.to_dict() == judge(engine, c).to_dict()
    assert viol_seqs(v_csv, "R10") == [8]
