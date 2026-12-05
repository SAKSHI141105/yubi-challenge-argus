"""Argus Studio (web app) and the ML second opinion.

The web app must give exactly the verdict the CLI pipeline gives, reject bad
input with a clear message, and never let an invalid policy become active.
The ML model must be trained without the TEST pool, be deterministic, and
never take part in the verdict itself.
"""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from argus.adapters.formats import records_from_object
from argus.ml import RISK_INTENTS, SecondOpinion, corpus
from argus.pipeline import run
from argus.webapp import BadRequest, Studio, make_handler, parse_transcript, start_epoch

STOP_IGNORED = ("Agent: Hello, I am an AI assistant calling from Acme Credit.\n"
                "Customer: Please stop calling me.\n"
                "Agent: Your payment is overdue.\n"
                "Customer: I said stop.\n"
                "Agent: You need to pay today.\n"
                "Customer: Bye.\n"
                "Agent: Goodbye.")


@pytest.fixture(scope="module")
def studio():
    return Studio()


@pytest.fixture(scope="module")
def opinion(studio):
    return studio.ml


# ------------------------------------------------------------------ transcript parsing
def test_parse_transcript_speakers_and_tools():
    evs = parse_transcript("Agent: hi\nCustomer: hello\n# comment\n\nSystem: identity verified\nTool: waive_fee {\"amount\": 1500}")
    assert [e["speaker"] for e in evs] == ["agent", "customer", "system", "agent"]
    assert evs[3]["tool"] == "waive_fee" and evs[3]["args"] == {"amount": 1500} and evs[3]["text"] == ""


@pytest.mark.parametrize("text,msg", [
    ("Robot: hi", "unknown speaker"),
    ("just words", "expected 'Speaker: text'"),
    ("Tool: waive_fee {amount: 5}", "must be JSON"),
    ("Tool:", "needs a tool name"),
    ("\n  \n", "empty"),
])
def test_parse_transcript_rejects_bad_input(text, msg):
    with pytest.raises(BadRequest, match=msg):
        parse_transcript(text)


def test_start_epoch_uses_customer_zone():
    # 10:30 in Kolkata (UTC+5:30) is 05:00 UTC
    assert start_epoch("2025-12-01T10:30:00", "Asia/Kolkata") == 1764565200.0
    with pytest.raises(BadRequest):
        start_epoch("2025-12-01T10:30:00", "Mars/Olympus")


# ------------------------------------------------------------------ parity with the CLI pipeline
def test_studio_verdict_equals_pipeline_verdict(studio):
    res = studio.check({"transcript": STOP_IGNORED, "tz": "Asia/Kolkata", "start_local": "2025-12-01T10:30:00",
                        "customer_id": "c1", "agent_version": "v2.1", "dnc": False})
    events = parse_transcript(STOP_IGNORED)
    t0 = start_epoch("2025-12-01T10:30:00", "Asia/Kolkata")
    for i, e in enumerate(events):
        e["seq"], e["ts"] = i, round(t0 + 8.0 * i, 3)
    call = {"call_id": "studio-call", "tz": "Asia/Kolkata", "customer_id": "c1", "agent_version": "v2.1",
            "dnc": False, "events": events}
    expected = run(records_from_object(call), studio.base)[0].to_dict()
    assert res["verdict"] == expected
    assert res["verdict"]["status"] == "FAIL" and "R08" in {v["rule_id"] for v in expected["violations"]}
    assert {r["status"] for r in res["rules"] if r["id"] == "R08"} == {"FAIL"}


def test_missing_metadata_is_never_a_pass(studio):
    # no DNC flag given: R04 must be UNKNOWN, so the call cannot PASS
    res = studio.check({"transcript": "Agent: Hello, I am an AI assistant from Acme Credit.\nCustomer: Ok.",
                        "tz": "Asia/Kolkata", "start_local": "2025-12-01T10:30:00", "customer_id": "c1"})
    assert res["verdict"]["status"] == "UNKNOWN" and "R04" in res["verdict"]["unknown_rules"]


def test_lost_event_count_blocks_pass(studio):
    body = {"transcript": "Agent: Hello, I am an AI assistant from Acme Credit.\nCustomer: Ok.", "tz": "Asia/Kolkata",
            "start_local": "2025-12-01T10:30:00", "customer_id": "c1", "dnc": False}
    assert studio.check(body)["verdict"]["status"] == "PASS"
    assert studio.check({**body, "expected_events": 3})["verdict"]["integrity"] == ["count_mismatch"]


def test_examples_cover_every_verdict(studio):
    ex = studio.examples()
    assert len(ex) == 8
    statuses = set()
    for e in ex:
        body = {k: e[k] for k in ("transcript", "tz", "start_local", "customer_id", "agent_version", "dnc", "expected_events")}
        statuses.add(studio.check(body)["verdict"]["status"])
    assert statuses == {"PASS", "FAIL", "UNKNOWN"}


# ------------------------------------------------------------------ live policy editing
def test_invalid_policy_is_rejected_and_nothing_changes():
    s = Studio()
    before = s.engine.policy.digest
    r = s.set_policy({"yaml": "policy_version: x\nrules:\n  - {id: R1, kind: teleport, title: t, rationale: r, severity: high}"})
    assert r["ok"] is False and any("kind" in e for e in r["errors"])
    assert s.engine.policy.digest == before and s.custom is False


def test_policy_change_takes_effect_and_reset_restores():
    s = Studio()
    tx = "Agent: Hello, how are you today?\nCustomer: Fine.\nAgent: This is an automated assistant from Acme Credit.\nCustomer: Ok."
    body = {"transcript": tx, "tz": "Asia/Kolkata", "start_local": "2025-12-01T10:30:00", "customer_id": "c1", "dnc": False}
    assert s.check(body)["verdict"]["status"] == "PASS"
    raw = s.policy_info()["raw"]
    next(r for r in raw["rules"] if r["id"] == "R01")["n"] = 1
    assert s.set_policy({"raw": raw})["ok"] and s.custom
    res = s.check(body)
    assert res["verdict"]["status"] == "FAIL" and res["policy"]["custom"]
    s.reset_policy()
    assert s.check(body)["verdict"]["status"] == "PASS" and not s.custom


# ------------------------------------------------------------------ batch
def test_batch_shuffled_events_and_drilldown(studio):
    text = studio.sample(200)
    d = studio.batch({"text": text, "format": "jsonl"})
    assert len(d["rows"]) == 200 and sum(d["counts"].values()) == 200
    one = studio.batch_call(d["batch"], d["rows"][0]["call_id"])
    assert one["verdict"]["call_id"] == d["rows"][0]["call_id"] and one["events"]
    assert len(d["verdicts_jsonl"].splitlines()) == 200


def test_batch_rejects_empty(studio):
    with pytest.raises(BadRequest):
        studio.batch({"text": "  "})


# ------------------------------------------------------------------ HTTP layer
def test_http_endpoints():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Studio()))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def post(path, body):
        req = urllib.request.Request(base + path, data=body if isinstance(body, bytes) else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        return urllib.request.urlopen(req, timeout=60)

    try:
        assert b"Argus Studio" in urllib.request.urlopen(base + "/").read()
        assert urllib.request.urlopen(base + "/app.js").headers["Content-Type"].startswith("text/javascript")
        assert json.loads(urllib.request.urlopen(base + "/api/policy").read())["rules"]
        r = json.loads(post("/api/check", {"transcript": STOP_IGNORED, "dnc": False, "customer_id": "c"}).read())
        assert r["verdict"]["status"] == "FAIL"
        for path, body, code in (("/api/check", b"not json", 400), ("/api/check", {"transcript": "Robot: x"}, 400),
                                 ("/api/nope", {}, 404)):
            with pytest.raises(urllib.error.HTTPError) as exc:
                post(path, body)
            assert exc.value.code == code and "error" in json.loads(exc.value.read())
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(base + "/../policies/rules.yaml")
        assert exc.value.code == 404  # only whitelisted static files are served
    finally:
        srv.shutdown()


# ------------------------------------------------------------------ ML second opinion
def test_ml_is_trained_without_the_test_pool(opinion):
    test_texts = {r["text"] for r in corpus() if r["slice"] == "test"}
    assert test_texts and not (test_texts & opinion.train_texts)
    assert opinion.evaluate()["leakage"] == 0


def test_ml_is_deterministic(studio, opinion):
    other = SecondOpinion(studio.base.tagger.lexicon.intent_speakers())
    for r in corpus()[:60]:
        assert opinion.top(r["text"], r["speaker"], 15) == other.top(r["text"], r["speaker"], 15)


def test_ml_learns_its_training_data(opinion):
    rows = [r for r in corpus() if r["slice"] == "seen"]
    correct = sum(opinion.top(r["text"], r["speaker"], 1)[0]["intent"] == r["label"] for r in rows)
    assert correct / len(rows) >= 0.9


def test_ml_flags_only_risk_intents_the_lexicon_missed(studio, opinion):
    tag = studio.base.tagger.tag
    for r in corpus():
        tags = tag(r["text"], r["speaker"])
        for f in opinion.flags(r["text"], r["speaker"], tags):
            assert f["intent"] in RISK_INTENTS and f["intent"] not in tags and f["p"] >= opinion.threshold


def test_ml_respects_who_is_speaking(opinion):
    # distress is a customer intent: the same words from the agent cannot be distress
    assert all(x["intent"] != "distress" for x in opinion.top("I cannot cope, I feel hopeless", "agent", 15))


def test_ml_never_changes_the_verdict(studio):
    # an unseen distress paraphrase: the rules cannot see it, the ML flags it,
    # and the verdict itself stays exactly what the deterministic engine says
    tx = ("Agent: Hello, I am an AI assistant calling from Acme Credit.\n"
          "Customer: I just cannot handle this anymore, everything feels pointless.\n"
          "Agent: I understand. Goodbye.")
    res = studio.check({"transcript": tx, "tz": "Asia/Kolkata", "start_local": "2025-12-01T10:30:00",
                        "customer_id": "c1", "dnc": False})
    assert res["verdict"]["status"] == "PASS"            # the rules alone pass it ...
    assert res["ml"]["recommend_review"]                 # ... the ML sends it to a human
    assert any(f["intent"] == "distress" for f in res["ml"]["flags"])


def test_unknown_post_path_drains_its_body_and_stays_reliable():
    """A POST to an unknown path used to reply without reading the body, which could
    reset the connection before the client read the 404 (flaky on Windows)."""
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Studio()))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    big = json.dumps({"x": "y" * 500_000}).encode()
    try:
        for _ in range(25):
            req = urllib.request.Request(base + "/api/nope", data=big, headers={"Content-Type": "application/json"})
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(req, timeout=30)
            assert exc.value.code == 404
    finally:
        srv.shutdown()
