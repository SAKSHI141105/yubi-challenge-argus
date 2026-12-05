"""Sealed receipts (HMAC-SHA256) and in-memory audit-log verification."""
from __future__ import annotations

import json

import pytest

from argus import receipts
from argus.audit_log import GENESIS, verify_lines, write_log
from argus.webapp import BadRequest, Studio

TX = ("Agent: Hello, I am an AI assistant calling from Acme Credit.\n"
      "Customer: Please stop calling me.\n"
      "Agent: Your payment is overdue.\n"
      "Customer: I said stop.\n"
      "Agent: You need to pay today.")
BODY = {"transcript": TX, "tz": "Asia/Kolkata", "start_local": "2025-12-01T10:30:00", "customer_id": "c1", "dnc": False}


@pytest.fixture(scope="module")
def studio():
    return Studio()


@pytest.fixture(scope="module")
def checked(studio):
    return studio.check(BODY)


# ------------------------------------------------------------------ receipts
def test_receipt_roundtrip_and_fields(studio, checked):
    rc = checked["receipt"]
    assert rc["alg"] == "HMAC-SHA256" and rc["status"] == checked["verdict"]["status"] == "FAIL"
    assert rc["violated"] == sorted({v["rule_id"] for v in checked["verdict"]["violations"]})
    r = studio.receipt_verify({"receipt": rc, "transcript": TX})
    assert r["ok"] and [c["name"] for c in r["checks"]] == ["key", "seal", "transcript", "policy"]


@pytest.mark.parametrize("field,value", [("status", "PASS"), ("violated", []), ("call_id", "other"),
                                         ("transcript_sha256", "0" * 64), ("policy_sha256", "1" * 64)])
def test_editing_any_sealed_field_breaks_the_seal(studio, checked, field, value):
    forged = {**checked["receipt"], field: value}
    r = studio.receipt_verify({"receipt": forged})
    assert not r["ok"] and "edited" in r["reason"]


def test_a_changed_transcript_is_detected(studio, checked):
    r = studio.receipt_verify({"receipt": checked["receipt"], "transcript": TX + "\nCustomer: ok"})
    assert not r["ok"] and "transcript" in r["reason"]


def test_receipt_from_another_key_is_rejected(checked):
    other = receipts.check(b"x" * 32, checked["receipt"])
    assert not other["ok"] and "different key" in other["reason"]


def test_receipt_check_never_raises_on_garbage(studio):
    for bad in (None, 5, [], {}, {"mac": 1}, "{}"):
        try:
            r = studio.receipt_verify({"receipt": bad})
        except BadRequest:
            continue
        assert not r["ok"]
    with pytest.raises(BadRequest):
        studio.receipt_verify({"receipt": "{not json"})


def test_policy_change_is_reported_but_seal_stays_valid(studio, checked):
    rc = {**checked["receipt"]}
    r = receipts.check(studio.receipt_key, rc, None, "f" * 64)
    assert r["ok"] and not next(c for c in r["checks"] if c["name"] == "policy")["ok"]


def test_receipt_key_from_environment(monkeypatch):
    monkeypatch.setenv("ARGUS_RECEIPT_KEY", "ab" * 16)
    assert receipts.load_key() == bytes.fromhex("ab" * 16)
    monkeypatch.setenv("ARGUS_RECEIPT_KEY", "zz")
    with pytest.raises(ValueError):
        receipts.load_key()
    monkeypatch.setenv("ARGUS_RECEIPT_KEY", "ab")
    with pytest.raises(ValueError):
        receipts.load_key()


def test_same_input_same_receipt_under_same_key(studio):
    a, b = studio.check(BODY)["receipt"], studio.check(BODY)["receipt"]
    assert a == b


# ------------------------------------------------------------------ audit log in memory
def test_sink_log_equals_file_log(tmp_path):
    verdicts = [{"call_id": f"c{i}", "status": "PASS"} for i in range(5)]
    lines: list[str] = []
    h1 = write_log(None, {"policy_version": "x"}, iter(verdicts), sink=lines)
    h2 = write_log(tmp_path / "a.jsonl", {"policy_version": "x"}, iter(verdicts))
    assert h1 == h2 and "".join(lines) == (tmp_path / "a.jsonl").read_text(encoding="utf-8")
    assert verify_lines(lines).ok and verify_lines(lines).head == h1


def test_studio_audit_log_matches_published_head(studio):
    d = studio.batch({"text": studio.sample(60)})
    text = studio.audit_log(d["batch"])
    r = studio.audit_verify({"text": text})
    assert r["ok"] and r["entries"] == 61 and r["head"] == d["audit_head"]


@pytest.mark.parametrize("kind", ["edit", "delete", "swap", "truncate_line"])
def test_every_tamper_is_detected_at_the_right_entry(studio, kind):
    d = studio.batch({"text": studio.sample(40)})
    lines = studio.audit_log(d["batch"]).splitlines(keepends=True)
    k = 10
    if kind == "edit":
        o = json.loads(lines[k]); o["payload"]["status"] = "PASS" if o["payload"]["status"] != "PASS" else "FAIL"
        lines[k] = json.dumps(o, sort_keys=True, ensure_ascii=False) + "\n"
    elif kind == "delete":
        del lines[k]
    elif kind == "swap":
        lines[k], lines[k + 1] = lines[k + 1], lines[k]
    else:
        lines[-1] = lines[-1].rstrip("\n")
    r = studio.audit_verify({"text": "".join(lines)})
    assert not r["ok"]
    if kind != "truncate_line":
        assert r["bad_line"] == k + 1                       # first wrong line, 1-based
        assert r["entries"] == k                            # everything before it is intact
        assert any(c["state"] == "bad" and c["line"] == k + 1 for c in r["chain"])


def test_cutting_the_tail_leaves_a_valid_chain_but_a_different_head(studio):
    d = studio.batch({"text": studio.sample(40)})
    lines = studio.audit_log(d["batch"]).splitlines(keepends=True)
    r = studio.audit_verify({"text": "".join(lines[:-3])})
    assert r["ok"] and r["head"] != d["audit_head"]         # why the head hash is published


def test_audit_verify_rejects_empty_and_garbage(studio):
    with pytest.raises(BadRequest):
        studio.audit_verify({"text": "  "})
    r = studio.audit_verify({"text": "not json\n"})
    assert not r["ok"] and r["bad_line"] == 1 and r["genesis"] == GENESIS


def test_expired_batch_gives_a_clear_error(studio):
    with pytest.raises(BadRequest, match="expired"):
        studio.audit_log("nope")


# ------------------------------------------------------------------ human review queue
@pytest.fixture()
def reviewed():
    s = Studio()
    d = s.simulate({"calls": 1000})
    return s, d["batch"]["batch"]


def test_queue_holds_only_unresolved_calls_most_urgent_first(reviewed):
    s, bid = reviewed
    q = s.review_queue(bid)
    statuses = {r["call_id"]: r["status"] for r in s.batches[bid]["verdicts"] and
                [{"call_id": c, "status": v.status} for c, v in s.batches[bid]["verdicts"].items()]}
    assert q["items"] and all(statuses[i["call_id"]] == "UNKNOWN" for i in q["items"])
    assert [i["priority"] for i in q["items"]] == sorted((i["priority"] for i in q["items"]), reverse=True)
    assert q["entries"] == 0 and q["head"] == GENESIS


def test_decisions_are_chained_and_verify(reviewed):
    s, bid = reviewed
    ids = [i["call_id"] for i in s.review_queue(bid)["items"][:3]]
    for cid, dec in zip(ids, ("confirm_violation", "compliant", "escalate")):
        r = s.review_decide({"batch": bid, "call_id": cid, "decision": dec, "note": "n"})
    v = verify_lines(s.review_log().splitlines(keepends=True))
    assert v.ok and v.entries == 3 and v.head == r["head"] == s.review_queue(bid)["head"]
    assert s.review_queue(bid)["decided"][ids[1]] == "compliant"


def test_editing_a_decision_breaks_the_log(reviewed):
    s, bid = reviewed
    ids = [i["call_id"] for i in s.review_queue(bid)["items"][:3]]
    for cid in ids:
        s.review_decide({"batch": bid, "call_id": cid, "decision": "escalate"})
    lines = s.review_log().splitlines(keepends=True)
    lines[1] = lines[1].replace("escalate", "compliant")
    r = verify_lines(lines)
    assert not r.ok and r.bad_line == 2


def test_bad_decisions_are_rejected(reviewed):
    s, bid = reviewed
    cid = s.review_queue(bid)["items"][0]["call_id"]
    for body in ({"batch": bid, "call_id": cid, "decision": "approve"}, {"batch": bid, "call_id": "nope", "decision": "escalate"},
                 {"batch": "gone", "call_id": cid, "decision": "escalate"}):
        with pytest.raises(BadRequest):
            s.review_decide(body)
    assert s.review_log() == ""                              # nothing was recorded
    with pytest.raises(BadRequest, match="expired"):
        s.review_queue("gone")


def test_decision_records_what_was_decided_on(reviewed):
    s, bid = reviewed
    cid = s.review_queue(bid)["items"][0]["call_id"]
    p = s.review_decide({"batch": bid, "call_id": cid, "decision": "escalate", "note": "x" * 900})["entry"]["payload"]
    v = s.batches[bid]["verdicts"][cid]
    assert len(p["note"]) == 500 and p["verdict_sha256"] == receipts.sha256(v.to_dict()) and p["policy_sha256"] == s.engine.policy.digest
