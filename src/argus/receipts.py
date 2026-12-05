"""Sealed verdict receipts (HMAC-SHA256).

A receipt binds one verdict to the exact transcript and the exact policy that
produced it:

    body = {call_id, status, violated, verdict_sha256, transcript_sha256,
            policy_sha256, key_id, issuer}
    mac  = HMAC-SHA256(key, canonical_json(body))

Changing the status, a rule, the transcript or the policy after the fact makes
the seal invalid. ``check`` reports which part no longer matches.

Limits, stated plainly: HMAC is a symmetric seal, so only someone holding the
key can check it (the key never leaves the server). A deployment where outside
auditors verify receipts would use a public-key signature instead (for example
Ed25519 with the private key in a KMS); the receipt format stays the same.
The key comes from ``ARGUS_RECEIPT_KEY`` (hex) or is generated when the server
starts, in which case receipts from an earlier run cannot be checked.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from typing import Any, Optional

from .audit_log import canonical

FIELDS = ("call_id", "status", "violated", "verdict_sha256", "transcript_sha256", "policy_sha256", "key_id", "issuer")


def sha256(obj: Any) -> str:
    return hashlib.sha256(canonical(obj)).hexdigest()


def load_key(env: str = "ARGUS_RECEIPT_KEY") -> bytes:
    raw = os.environ.get(env, "").strip()
    if raw:
        try:
            key = bytes.fromhex(raw)
        except ValueError:
            raise ValueError(f"{env} must be hex") from None
        if len(key) < 16:
            raise ValueError(f"{env} must be at least 16 bytes (32 hex characters)")
        return key
    return secrets.token_bytes(32)


def key_id(key: bytes) -> str:
    return hashlib.sha256(b"argus-receipt-key:" + key).hexdigest()[:16]


def transcript_digest(events: list[dict]) -> str:
    """Only what was said and done, in order: speaker, text, tool, args."""
    norm = [{"speaker": e.get("speaker"), "text": e.get("text") or "", "tool": e.get("tool"), "args": e.get("args")}
            for e in sorted(events, key=lambda e: e.get("seq", 0))]
    return sha256(norm)


def _mac(key: bytes, body: dict) -> str:
    return hmac.new(key, canonical(body), hashlib.sha256).hexdigest()


def issue(key: bytes, verdict: dict, events: list[dict], policy_digest: str, issuer: str) -> dict:
    body = {"call_id": verdict["call_id"], "status": verdict["status"],
            "violated": sorted({v["rule_id"] for v in verdict["violations"]}),
            "verdict_sha256": sha256(verdict), "transcript_sha256": transcript_digest(events),
            "policy_sha256": policy_digest, "key_id": key_id(key), "issuer": issuer}
    return {**body, "alg": "HMAC-SHA256", "mac": _mac(key, body)}


def check(key: bytes, receipt: Any, events: Optional[list[dict]] = None, policy_digest: Optional[str] = None) -> dict:
    """Never raises on bad input; returns {"ok", "reason", "checks": [...]}."""
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail})

    if not isinstance(receipt, dict) or not all(k in receipt for k in FIELDS + ("mac",)):
        return {"ok": False, "reason": "not a receipt (fields missing)", "checks": checks}
    body = {k: receipt[k] for k in FIELDS}
    if receipt["key_id"] != key_id(key):
        add("key", False, "sealed with a different key (another server or an earlier run)")
        return {"ok": False, "reason": checks[-1]["detail"], "checks": checks}
    add("key", True, "sealed by this server's key " + receipt["key_id"])
    try:
        good = hmac.compare_digest(str(receipt["mac"]), _mac(key, body))
    except (TypeError, ValueError):
        good = False
    add("seal", good, "seal matches the receipt contents" if good else "the receipt was edited after it was sealed")
    if events is not None:
        same = transcript_digest(events) == receipt["transcript_sha256"]
        add("transcript", same, "transcript is the one that was verified" if same else "transcript differs from the one that was verified")
    if policy_digest is not None:
        same = policy_digest == receipt["policy_sha256"]
        add("policy", same, "issued under the active policy" if same else "issued under a different policy than the active one (still valid for its own policy)")
    hard = [c for c in checks if not c["ok"] and c["name"] != "policy"]
    return {"ok": not hard, "reason": hard[0]["detail"] if hard else "valid", "checks": checks}
