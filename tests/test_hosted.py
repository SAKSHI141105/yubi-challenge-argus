"""Hosted (public demo) mode: shared server, no login, so the policy is read-only."""
import pytest

from argus.webapp import BadRequest, Studio


@pytest.fixture
def hosted(monkeypatch):
    monkeypatch.setenv("ARGUS_HOSTED", "1")
    return Studio()


def test_local_mode_is_the_default(monkeypatch):
    monkeypatch.delenv("ARGUS_HOSTED", raising=False)
    s = Studio()
    assert s.hosted is False and s.policy_info()["hosted"] is False


def test_hosted_mode_is_reported_to_the_ui(hosted):
    assert hosted.policy_info()["hosted"] is True
    assert hosted.max_body < Studio().max_body or hosted.max_body == 5 * 1024 * 1024


def test_hosted_policy_is_read_only(hosted):
    with pytest.raises(BadRequest):
        hosted.set_policy({"yaml": hosted.policy_text})
    with pytest.raises(BadRequest):
        hosted.reset_policy()


def test_hosted_still_verifies_calls(hosted):
    r = hosted.check({"transcript": "Agent: Hello, I am an AI assistant.\nCustomer: Please stop calling me.\nAgent: Pay now.",
                      "tz": "Asia/Kolkata"})
    assert r["verdict"]["status"] == "FAIL"
