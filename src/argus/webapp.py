"""Argus Studio: a local, offline web app on top of the verifier.

    argus serve [--port 8000] [--host 127.0.0.1]

Standard library only (http.server + json): no new dependencies. Every page
calls the same engine as the CLI, so a verdict in the browser is identical to
``argus check`` on the same call.

API (JSON in, JSON out):
  GET  /api/policy            active policy (YAML text, parsed rules, digest)
  POST /api/policy            {"yaml": str} or {"raw": obj}: compile + activate, or return errors
  POST /api/policy/reset      back to policies/rules.yaml
  GET  /api/examples          ready-made example calls (generated, deterministic)
  POST /api/check             one call -> verdict, per-rule status, per-event intents
  POST /api/batch             {"text": str, "format": "jsonl"|"csv"} -> verdicts for a file
  GET  /api/batch/<id>/call/<call_id>   drill into one call of a batch
  POST /api/simulate          {"calls", "seed", "unseen_share", "regression"} -> fleet analytics
  POST /api/explain           {"text", "speaker"} -> clauses, ASR fixes, intents, rules fed, ML scores
  GET  /api/ml                ML second-opinion evaluation on the held-out TEST pool
  GET  /api/batch/<id>/audit  the batch's hash-chained audit log (JSONL)
  POST /api/audit/verify      {"text": str} -> chain check, first broken entry, chain preview
  POST /api/receipt/verify    {"receipt": obj, "transcript"?: str} -> is the sealed verdict intact?
  GET  /api/review/queue?batch=<id>   calls held for human review, most urgent first
  POST /api/review/decide     {"batch","call_id","decision","note"?} -> appended to the decision log
  GET  /api/review/log        the hash-chained decision log (JSONL)
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

import yaml

from . import __version__
from .adapters.formats import iter_records_text, records_from_object
from . import receipts
from .audit_log import GENESIS, entry_hash, verify_lines, write_log
from .dsl import PolicyError, compile_policy
from .evaluate import analyze, audit_header, showcase
from .features import split_clauses
from .generator import GenConfig, generate
from .pipeline import DEFAULT_POLICY, Engine, load_engine, run
from .schema import Verdict
from .timeutil import fmt_hms, get_zone, local_seconds_of_day, to_local

WEB = Path(__file__).resolve().parent / "web"
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/app.css": ("app.css", "text/css; charset=utf-8")}
MAX_BODY = 64 * 1024 * 1024
HOSTED_MAX_BODY = 5 * 1024 * 1024   # public demo: smaller uploads
MAX_SIM_CALLS = 20_000
MAX_BATCHES = 4
SPEAKER_ALIASES = {"agent": "agent", "ai": "agent", "bot": "agent", "assistant": "agent",
                   "customer": "customer", "user": "customer", "caller": "customer", "borrower": "customer",
                   "system": "system", "sys": "system"}
LINE = re.compile(r"^\s*([A-Za-z]+)\s*[:>\-]\s?(.*)$")


class BadRequest(ValueError):
    pass


# --------------------------------------------------------------------------- transcript parsing
def parse_transcript(text: str) -> list[dict]:
    """``Agent: hello`` / ``Customer: ...`` / ``System: identity verified`` /
    ``Tool: waive_fee {"amount": 1500}`` (a tool call made by the agent)."""
    events: list[dict] = []
    for no, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        m = LINE.match(raw)
        if not m:
            raise BadRequest(f"line {no}: expected 'Speaker: text' (Agent, Customer, System or Tool)")
        who, rest = m.group(1).lower(), m.group(2).strip()
        if who == "tool":
            name, _, arg_text = rest.partition(" ")
            if not name:
                raise BadRequest(f"line {no}: 'Tool:' needs a tool name, e.g. Tool: waive_fee {{\"amount\": 500}}")
            args: Any = None
            if arg_text.strip():
                try:
                    args = json.loads(arg_text)
                except json.JSONDecodeError as exc:
                    raise BadRequest(f"line {no}: tool arguments must be JSON ({exc.msg})") from None
            events.append({"speaker": "agent", "text": "", "tool": name, "args": args})
        elif who in SPEAKER_ALIASES:
            events.append({"speaker": SPEAKER_ALIASES[who], "text": rest})
        else:
            raise BadRequest(f"line {no}: unknown speaker '{m.group(1)}' (use Agent, Customer, System or Tool)")
    if not events:
        raise BadRequest("the transcript is empty")
    return events


def to_transcript(events: list[dict]) -> str:
    out = []
    for e in events:
        if e.get("tool"):
            out.append(f"Tool: {e['tool']}" + (f" {json.dumps(e['args'])}" if e.get("args") is not None else ""))
        else:
            out.append(f"{e['speaker'].capitalize()}: {e.get('text', '')}")
    return "\n".join(out)


def start_epoch(local: str, tz: str) -> float:
    zone = get_zone(tz)
    if zone is None:
        raise BadRequest(f"unknown time zone '{tz}'")
    try:
        dt = datetime.fromisoformat(local)
    except ValueError:
        raise BadRequest("start time must look like 2025-12-01T10:30") from None
    return dt.replace(tzinfo=zone).timestamp()


def local_iso(ts: float, tz: Optional[str]) -> Optional[str]:
    dt = to_local(ts, tz)
    return dt.strftime("%Y-%m-%dT%H:%M:%S") if dt is not None else None


# --------------------------------------------------------------------------- state
class Studio:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        # ARGUS_HOSTED=1 marks a shared public demo: the policy is read-only and uploads are small,
        # because there is no login and every visitor shares one server.
        self.hosted = os.environ.get("ARGUS_HOSTED") == "1"
        self.max_body = HOSTED_MAX_BODY if self.hosted else MAX_BODY
        self.base = load_engine()
        self.engine = self.base
        self.policy_text = Path(DEFAULT_POLICY).read_text(encoding="utf-8")
        self.custom = False
        self.batches: dict[str, dict] = {}
        self._examples: Optional[list] = None
        self._ml = None
        self._ml_ready = threading.Event()
        self.receipt_key = receipts.load_key()
        self.review_lines: list[str] = []      # human decisions, as a hash-chained log
        self.review_head = GENESIS
        self.review_decided: dict[str, str] = {}
        self._sim_lock = threading.Lock()
        self._sim_key = None
        self._sim_result = None
        threading.Thread(target=self._train_ml, daemon=True).start()

    def _train_ml(self) -> None:
        from .ml import SecondOpinion
        try:
            self._ml = SecondOpinion(self.base.tagger.lexicon.intent_speakers())
        finally:
            self._ml_ready.set()

    @property
    def ml(self):
        self._ml_ready.wait(timeout=60)
        return self._ml

    # policy ---------------------------------------------------------------
    def rule_list(self, engine: Engine) -> list[dict]:
        return [{"id": r.id, "title": r.title, "kind": r.kind, "severity": r.severity,
                 "rationale": r.rationale, "spec": r.spec} for r in engine.policy.rules]

    def policy_info(self) -> dict:
        e = self.engine
        return {"yaml": self.policy_text, "version": e.policy.version, "digest": e.policy.digest,
                "custom": self.custom, "hosted": self.hosted, "rules": self.rule_list(e), "warnings": list(e.policy.warnings),
                "raw": yaml.safe_load(self.policy_text), "intents": sorted(e.tagger.lexicon.intents)}

    def _no_edit_when_hosted(self) -> None:
        if self.hosted:
            raise BadRequest("The public demo uses a fixed policy shared by all visitors. Run Argus locally to edit it.")

    def set_policy(self, body: dict) -> dict:
        self._no_edit_when_hosted()
        if "raw" in body:
            raw = body["raw"]
            text = yaml.safe_dump(raw, sort_keys=False, allow_unicode=True, width=100)
        else:
            text = body.get("yaml")
            if not isinstance(text, str):
                raise BadRequest("send {'yaml': text} or {'raw': object}")
            try:
                raw = yaml.safe_load(text)
            except yaml.YAMLError as exc:
                return {"ok": False, "errors": [f"invalid YAML: {exc}"]}
        try:
            policy = compile_policy(raw, self.base.tagger.lexicon.intent_speakers())
        except PolicyError as exc:
            return {"ok": False, "errors": exc.errors}
        with self.lock:
            self.engine = Engine(policy, self.base.tagger, "<studio>", self.base.lexicon_path)
            self.policy_text = text
            self.custom = policy.digest != self.base.policy.digest
        return {"ok": True, **self.policy_info()}

    def reset_policy(self) -> dict:
        self._no_edit_when_hosted()
        with self.lock:
            self.engine = self.base
            self.policy_text = Path(DEFAULT_POLICY).read_text(encoding="utf-8")
            self.custom = False
        return {"ok": True, **self.policy_info()}

    # verdict helpers ------------------------------------------------------
    def rule_status(self, v: Verdict, engine: Engine) -> list[dict]:
        by_rule: dict[str, list] = {}
        for x in v.violations:
            by_rule.setdefault(x.rule_id, []).append({"seq": x.seq, "evidence": x.evidence})
        unknown = set(v.unknown_rules)
        out = []
        for r in engine.policy.rules:
            st = "FAIL" if r.id in by_rule else ("UNKNOWN" if r.id in unknown else "PASS")
            out.append({"id": r.id, "title": r.title, "severity": r.severity, "kind": r.kind, "status": st,
                        "violations": by_rule.get(r.id, [])})
        return out

    def explain_call(self, call: dict, v: Verdict, engine: Engine) -> dict:
        tag = engine.tagger.tag
        evs = []
        for e in sorted(call["events"], key=lambda e: e.get("seq", 0)):
            s = local_seconds_of_day(e["ts"], call.get("tz")) if isinstance(e.get("ts"), (int, float)) else None
            evs.append({"seq": e.get("seq"), "speaker": e.get("speaker"), "text": e.get("text") or "",
                        "tool": e.get("tool"), "args": e.get("args"), "local": fmt_hms(s) if s is not None else None,
                        "intents": sorted(tag(e.get("text") or "", e.get("speaker"))) if e.get("speaker") in ("agent", "customer", "system") else []})
        ml_flags = []
        if self.ml is not None:
            for e in evs:
                if e["speaker"] in ("agent", "customer") and e["text"]:
                    f = self.ml.flags(e["text"], e["speaker"], e["intents"])
                    if f:
                        e["ml"] = f
                        ml_flags.extend({"seq": e["seq"], "text": e["text"], **x} for x in f)
        ml = {"flags": ml_flags, "recommend_review": bool(ml_flags) and v.status == "PASS"}
        vd = v.to_dict()
        receipt = receipts.issue(self.receipt_key, vd, call["events"], engine.policy.digest, f"argus-studio/{__version__}")
        return {"call_id": v.call_id, "verdict": vd, "rules": self.rule_status(v, engine), "events": evs, "ml": ml, "receipt": receipt,
                "meta": {k: call.get(k) for k in ("tz", "dnc", "customer_id", "agent_version", "campaign", "expected_events")}}

    # endpoints ------------------------------------------------------------
    def examples(self) -> list[dict]:
        if self._examples is None:
            calls, labels = generate(GenConfig(n_calls=1500, seed=7))
            verdicts = run((r for c in calls for r in records_from_object(c)), self.base)
            out = []
            cmap = {c["call_id"]: c for c in calls}
            for s in showcase(calls, labels, verdicts):
                c = cmap[s["call_id"]]
                first = min(c["events"], key=lambda e: e["seq"]) if c["events"] else None
                out.append({"title": s["title"], "why": s["why"], "tz": c.get("tz") or "Asia/Kolkata",
                            "start_local": local_iso(first["ts"], c.get("tz") or "Asia/Kolkata") if first else None,
                            "dnc": c.get("dnc"), "customer_id": c.get("customer_id"),
                            "agent_version": c.get("agent_version"),
                            "expected_events": c.get("expected_events") if "count_mismatch" in s["verdict"]["integrity"] else None,
                            "transcript": to_transcript(s["events"])})
            self._examples = out
        return self._examples

    def check(self, body: dict) -> dict:
        engine = self.engine
        tz = body.get("tz") or "Asia/Kolkata"
        if body.get("transcript") is not None:
            events = parse_transcript(str(body["transcript"]))
            t0 = start_epoch(body.get("start_local") or "2025-12-01T10:30:00", tz)
            for i, e in enumerate(events):
                e["seq"], e["ts"] = i, round(t0 + 8.0 * i, 3)
            call = {"call_id": body.get("call_id") or "studio-call", "tz": tz, "events": events}
        elif isinstance(body.get("call"), dict):
            call = body["call"]
            if not isinstance(call.get("events"), list):
                raise BadRequest("call.events must be a list")
        else:
            raise BadRequest("send a 'transcript' or a 'call' object")
        if body.get("transcript") is not None:
            for k in ("customer_id", "agent_version"):
                if body.get(k):
                    call[k] = body[k]
            if body.get("dnc") is not None:
                call["dnc"] = bool(body["dnc"])
            if body.get("expected_events") not in (None, ""):
                try:
                    call["expected_events"] = int(body["expected_events"])
                except (TypeError, ValueError):
                    raise BadRequest("expected events must be a whole number") from None
        t = time.perf_counter()
        verdicts = run(records_from_object(call), engine)
        ms = (time.perf_counter() - t) * 1000
        if not verdicts:
            raise BadRequest("the call could not be parsed (check call_id and events)")
        res = self.explain_call(call, verdicts[0], engine)
        res["elapsed_ms"] = round(ms, 2)
        res["policy"] = {"version": engine.policy.version, "digest": engine.policy.digest[:12], "custom": self.custom}
        return res

    def _store_batch(self, calls: dict, verdicts: list[Verdict], engine: Engine, extra: dict) -> dict:
        bid = uuid.uuid4().hex[:10]
        rows = [{"call_id": v.call_id, "status": v.status, "rules": sorted(v.violated_rules()),
                 "unknown": len(v.unknown_rules), "integrity": v.integrity, "agent_version": v.agent_version,
                 "customer_id": v.customer_id, "n_events": v.n_events} for v in verdicts]
        header = audit_header(engine, extra.get("input_sha256", ""))
        head = write_log(None, header, (v.to_dict() for v in verdicts))
        with self.lock:
            self.batches[bid] = {"calls": calls, "verdicts": {v.call_id: v for v in verdicts}, "engine": engine,
                                 "header": header, "order": [v.call_id for v in verdicts]}
            while len(self.batches) > MAX_BATCHES:
                self.batches.pop(next(iter(self.batches)))
        counts = {s: sum(1 for v in verdicts if v.status == s) for s in ("PASS", "FAIL", "UNKNOWN")}
        per_rule = {r.id: sum(1 for v in verdicts if r.id in v.violated_rules()) for r in engine.policy.rules}
        return {"batch": bid, "rows": rows, "counts": counts, "per_rule": per_rule, "audit_head": head,
                "rules": [{"id": r.id, "title": r.title} for r in engine.policy.rules],
                "verdicts_jsonl": "\n".join(json.dumps(v.to_dict(), sort_keys=True) for v in verdicts), **extra}

    def batch(self, body: dict) -> dict:
        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            raise BadRequest("the file is empty")
        fmt = "csv" if body.get("format") == "csv" else "jsonl"
        engine = self.engine
        records = list(iter_records_text(text, fmt))
        calls: dict[str, dict] = {}
        rejected = 0
        for rec in records:
            if rec[0] == "event":
                ev = rec[1]
                c = calls.setdefault(ev.call_id, {"call_id": ev.call_id, "events": []})
                c["events"].append({"seq": ev.seq, "ts": ev.ts, "speaker": ev.speaker, "text": ev.text,
                                    "tool": ev.tool, "args": ev.args})
            elif rec[0] == "meta":
                c = calls.setdefault(rec[1], {"call_id": rec[1], "events": []})
                for k, val in rec[2].items():
                    c.setdefault(k, val)
            else:
                rejected += 1
        t = time.perf_counter()
        verdicts = run(iter(records), engine)
        secs = time.perf_counter() - t
        import hashlib
        return self._store_batch(calls, verdicts, engine, {"elapsed_s": round(secs, 3), "rejected_lines": rejected,
                                                           "input_sha256": hashlib.sha256(text.encode()).hexdigest()})

    def batch_call(self, bid: str, call_id: str) -> dict:
        b = self.batches.get(bid)
        if b is None:
            raise BadRequest("that batch has expired; run it again")
        v = b["verdicts"].get(call_id)
        if v is None:
            raise BadRequest(f"no call '{call_id}' in this batch")
        call = b["calls"].get(call_id, {"call_id": call_id, "events": []})
        return self.explain_call(call, v, b["engine"])

    def simulate(self, body: dict) -> dict:
        """The default demo run is computed once per policy and then reused, so the
        first page load does not pay for it again (serve() warms it at startup)."""
        key = (body.get("calls", 5000), body.get("seed", 7), body.get("unseen_share", 0.2),
               body.get("regression", True), id(self.engine))
        if key[:4] != (5000, 7, 0.2, True):
            return self._simulate(body)
        with self._sim_lock:
            if self._sim_key != key or self._sim_result["batch"]["batch"] not in self.batches:
                self._sim_result = self._simulate(body)
                self._sim_key = key
            return self._sim_result

    def _simulate(self, body: dict) -> dict:
        try:
            n = max(100, min(MAX_SIM_CALLS, int(body.get("calls", 5000))))
            seed = int(body.get("seed", 7))
            share = max(0.0, min(1.0, float(body.get("unseen_share", 0.2))))
        except (TypeError, ValueError):
            raise BadRequest("calls, seed and unseen share must be numbers") from None
        cfg = GenConfig(n_calls=n, seed=seed, unseen_share=share)
        if not body.get("regression", True):
            cfg.regression_version = "none"
        engine = self.engine
        t0 = time.perf_counter()
        calls, labels = generate(cfg)
        t1 = time.perf_counter()
        verdicts = run((r for c in calls for r in records_from_object(c)), engine)
        t2 = time.perf_counter()
        summary = analyze(verdicts, engine, {l.call_id: l for l in labels}, seed=str(seed))
        t3 = time.perf_counter()
        summary["run"] = {"calls": n, "seed": seed, "unseen_share": share, "regression": cfg.regression_version != "none",
                          "regression_at": cfg.regression_at, "generate_s": round(t1 - t0, 3),
                          "evaluate_s": round(t2 - t1, 3), "analyze_s": round(t3 - t2, 3)}
        summary["policy"].pop("rules", None)
        cmap = {c["call_id"]: c for c in calls}
        batch = self._store_batch(cmap, verdicts, engine, {"elapsed_s": round(t2 - t1, 3), "rejected_lines": 0})
        truth = {l.call_id: l.labels for l in labels}
        for row in batch["rows"]:
            row["truth"] = truth.get(row["call_id"], [])
        batch.pop("verdicts_jsonl")
        ml = None
        if self.ml is not None:
            from .ml import review_impact
            t4 = time.perf_counter()
            ml = review_impact({v.call_id: v for v in verdicts}, {l.call_id: l for l in labels}, cmap, engine.tagger.tag, self.ml)
            ml["evaluation"] = self.ml.evaluate()
            ml["seconds"] = round(time.perf_counter() - t4, 3)
        return {"summary": summary, "batch": batch, "ml": ml}

    def sample(self, n: int) -> str:
        """A generated file in the per-event format, shuffled across calls, to
        show that arrival order does not matter."""
        import random
        calls, _ = generate(GenConfig(n_calls=max(10, min(5000, n)), seed=11))
        lines = []
        for c in calls:
            meta = {k: v for k, v in c.items() if k != "events"}
            for i, e in enumerate(c["events"]):
                row = {"call_id": c["call_id"], **e}
                if i == 0:
                    row.update(meta)
                lines.append(json.dumps(row, ensure_ascii=False))
        random.Random(11).shuffle(lines)
        return "".join(line + "\n" for line in lines)

    # audit trail and receipts ---------------------------------------------
    def audit_log(self, bid: str) -> str:
        b = self.batches.get(bid)
        if b is None:
            raise BadRequest("this batch has expired; run it again")
        lines: list[str] = []
        write_log(None, b["header"], (b["verdicts"][c].to_dict() for c in b["order"]), sink=lines)
        return "".join(lines)

    def audit_verify(self, body: dict) -> dict:
        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            raise BadRequest("paste or upload an audit log")
        lines = text.splitlines(keepends=True)
        r = verify_lines(lines)
        bad = (r.bad_line or 0) - 1
        show = sorted(set(range(min(4, len(lines)))) | ({bad - 1, bad, bad + 1} if r.bad_line else set()))
        chain = []
        for i in show:
            if not 0 <= i < len(lines):
                continue
            try:
                o = json.loads(lines[i])
                p = o.get("payload") if isinstance(o, dict) else None
                what = (f"{p.get('call_id')} · {p.get('status')}" if isinstance(p, dict) and "status" in p
                        else "header · policy " + str(p.get("policy_version", "")) if isinstance(p, dict) else "")
                chain.append({"line": i + 1, "i": o.get("i"), "kind": o.get("kind"), "prev": o.get("prev"),
                              "hash": o.get("hash"), "what": what, "state": "bad" if i == bad else ("ok" if not r.bad_line or i < bad else "after")})
            except (json.JSONDecodeError, AttributeError):
                chain.append({"line": i + 1, "i": None, "kind": "?", "prev": "", "hash": "", "what": "unreadable line",
                              "state": "bad" if i == bad else "after"})
        return {"ok": r.ok, "entries": r.entries, "lines": len(lines), "head": r.head, "bad_line": r.bad_line,
                "reason": r.reason, "genesis": GENESIS, "chain": chain}

    def receipt_verify(self, body: dict) -> dict:
        rec = body.get("receipt")
        if isinstance(rec, str):
            try:
                rec = json.loads(rec)
            except json.JSONDecodeError:
                raise BadRequest("the receipt is not valid JSON") from None
        events = parse_transcript(body["transcript"]) if isinstance(body.get("transcript"), str) and body["transcript"].strip() else None
        if events is not None:
            for i, e in enumerate(events):
                e["seq"] = i
        return receipts.check(self.receipt_key, rec, events, self.engine.policy.digest)

    # human review queue -----------------------------------------------------
    SEVERITY_WEIGHT = {"critical": 4, "high": 3, "medium": 2, "low": 1}
    DECISIONS = ("confirm_violation", "compliant", "escalate")

    def review_queue(self, bid: str) -> dict:
        b = self.batches.get(bid)
        if b is None:
            raise BadRequest("this batch has expired; run it again")
        weight = {r.id: self.SEVERITY_WEIGHT.get(r.severity, 1) for r in b["engine"].policy.rules}
        items = []
        for cid in b["order"]:
            v = b["verdicts"][cid]
            if v.status != "UNKNOWN":
                continue
            unknown = sorted(v.unknown_rules)
            priority = sum(weight.get(r, 1) for r in unknown) + (3 if v.integrity else 0)
            items.append({"call_id": cid, "unknown_rules": unknown, "integrity": list(v.integrity), "priority": priority,
                          "agent_version": v.agent_version, "n_events": v.n_events})
        items.sort(key=lambda x: (-x["priority"], x["call_id"]))
        with self.lock:
            decided = {k: v for k, v in self.review_decided.items() if any(i["call_id"] == k for i in items)}
        return {"batch": bid, "items": items, "decided": decided, "head": self.review_head, "entries": len(self.review_lines)}

    def review_decide(self, body: dict) -> dict:
        b = self.batches.get(body.get("batch"))
        if b is None:
            raise BadRequest("this batch has expired; run it again")
        cid, decision = body.get("call_id"), body.get("decision")
        if cid not in b["verdicts"]:
            raise BadRequest("unknown call in this batch")
        if decision not in self.DECISIONS:
            raise BadRequest("decision must be one of: " + ", ".join(self.DECISIONS))
        note = str(body.get("note") or "").strip()[:500]
        v = b["verdicts"][cid]
        payload = {"call_id": cid, "decision": decision, "note": note, "reviewer": str(body.get("reviewer") or "reviewer")[:60],
                   "verdict_status": v.status, "verdict_sha256": receipts.sha256(v.to_dict()),
                   "policy_sha256": b["engine"].policy.digest, "at": datetime.now().isoformat(timespec="seconds")}
        with self.lock:
            n = len(self.review_lines)
            h = entry_hash(self.review_head, n, "review", payload)
            line = {"i": n, "kind": "review", "payload": payload, "prev": self.review_head, "hash": h}
            self.review_lines.append(json.dumps(line, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n")
            self.review_head = h
            self.review_decided[cid] = decision
            return {"ok": True, "entry": line, "head": h, "entries": n + 1, "decided": len(self.review_decided)}

    def review_log(self) -> str:
        with self.lock:
            return "".join(self.review_lines)

    def explain(self, body: dict) -> dict:
        text = str(body.get("text", ""))
        speaker = body.get("speaker", "agent")
        if speaker not in ("agent", "customer", "system"):
            raise BadRequest("speaker must be agent, customer or system")
        engine = self.engine
        t = engine.tagger
        clauses = []
        for clause in split_clauses(text):
            fixed = [t.correct(tok) for tok in clause]
            clauses.append({"tokens": clause, "corrected": fixed,
                            "fixes": [[a, b] for a, b in zip(clause, fixed) if a != b]})
        matches = t.matches(text, speaker)
        intents = sorted({i for i, _ in matches})
        feeds = {}
        for r in engine.policy.rules:
            blob = json.dumps(r.spec)
            for i in intents:
                if f'"intent": "{i}"' in blob:
                    feeds.setdefault(i, []).append(f"{r.id} {r.title}")
        speakers = {n: sorted(it.speakers) for n, it in t.lexicon.intents.items()}
        other = sorted({i for sp in ("agent", "customer", "system") if sp != speaker
                        for i, _ in t.matches(text, sp)} - set(intents))
        ml = self.ml.top(text, speaker, 4) if self.ml is not None else []
        return {"clauses": clauses, "ml": ml, "ml_threshold": self.ml.threshold if self.ml is not None else None,
                "matches": [{"intent": i, "phrase": p} for i, p in matches], "intents": intents,
                "feeds": feeds, "other_speaker_intents": [{"intent": i, "speakers": speakers[i]} for i in other],
                "negators": sorted(t.lexicon.negators), "negation_window": t.lexicon.negation_window}


# --------------------------------------------------------------------------- HTTP
def make_handler(studio: Studio):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"ArgusStudio/{__version__}"

        def log_message(self, fmt, *args):  # quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj: Any) -> None:
            self._send(code, json.dumps(obj, default=str).encode("utf-8"), "application/json; charset=utf-8")

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > studio.max_body:
                raise BadRequest(f"request too large (limit {studio.max_body // (1024 * 1024)} MB)")
            raw = self.rfile.read(n) if n else b"{}"
            try:
                obj = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise BadRequest("request body must be JSON") from None
            if not isinstance(obj, dict):
                raise BadRequest("request body must be a JSON object")
            return obj

        def _drain(self) -> None:
            """Read and discard the request body. Replying without reading it can make
            the OS reset the connection (seen on Windows) before the client reads the reply."""
            n = int(self.headers.get("Content-Length") or 0)
            if 0 < n <= studio.max_body:
                self.rfile.read(n)

        def _route(self, method: str) -> None:
            path = self.path.split("?", 1)[0]
            try:
                if method == "GET" and path in STATIC:
                    name, ctype = STATIC[path]
                    return self._send(200, (WEB / name).read_bytes(), ctype)
                if method == "GET" and path == "/api/policy":
                    return self._json(200, studio.policy_info())
                if method == "GET" and path == "/api/sample":
                    qs = self.path.partition("?")[2]
                    n = int(qs.split("calls=")[1].split("&")[0]) if "calls=" in qs and qs.split("calls=")[1].split("&")[0].isdigit() else 1000
                    return self._send(200, studio.sample(n).encode("utf-8"), "application/x-ndjson; charset=utf-8")
                if method == "GET" and path == "/api/ml":
                    m = studio.ml
                    return self._json(200, m.evaluate() if m is not None else {"error": "model unavailable"})
                if method == "GET" and path == "/api/review/queue":
                    from urllib.parse import parse_qs
                    qs = parse_qs(self.path.partition("?")[2])
                    return self._json(200, studio.review_queue((qs.get("batch") or [""])[0]))
                if method == "GET" and path == "/api/review/log":
                    return self._send(200, studio.review_log().encode("utf-8"), "application/x-ndjson; charset=utf-8")
                if method == "GET" and path == "/api/examples":
                    return self._json(200, studio.examples())
                if method == "GET" and path.startswith("/api/batch/"):
                    parts = path.split("/")
                    if len(parts) == 6 and parts[4] == "call":
                        return self._json(200, studio.batch_call(parts[3], parts[5]))
                    if len(parts) == 5 and parts[4] == "audit":
                        return self._send(200, studio.audit_log(parts[3]).encode("utf-8"), "application/x-ndjson; charset=utf-8")
                if method == "POST":
                    routes = {"/api/policy": studio.set_policy, "/api/check": studio.check, "/api/batch": studio.batch,
                              "/api/simulate": studio.simulate, "/api/explain": studio.explain,
                              "/api/audit/verify": studio.audit_verify, "/api/receipt/verify": studio.receipt_verify,
                              "/api/review/decide": studio.review_decide}
                    if path == "/api/policy/reset":
                        self._drain()
                        return self._json(200, studio.reset_policy())
                    if path in routes:
                        return self._json(200, routes[path](self._body()))
                if method == "POST":
                    self._drain()
                self._json(404, {"error": "not found"})
            except BadRequest as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:  # never crash the server; report the problem
                self._json(500, {"error": f"{type(exc).__name__}: {exc}"})

        def do_GET(self):
            self._route("GET")

        def do_POST(self):
            self._route("POST")

    return Handler


def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    studio = Studio()
    threading.Thread(target=studio.simulate, args=({},), daemon=True).start()  # warm the demo workspace
    httpd = ThreadingHTTPServer((host, port), make_handler(studio))
    shown = "localhost" if host in ("127.0.0.1", "0.0.0.0") else host
    print(f"Argus Studio running at http://{shown}:{port}  (Ctrl+C to stop)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
