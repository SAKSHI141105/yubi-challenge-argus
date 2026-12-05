"""Static, offline HTML report (no external assets, no JavaScript required)."""
from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from typing import Any, Optional

E = html.escape
REGRESSION = '<span class="pill bad">regression</span>'
NONE = '<span class="muted">none</span>'


def _pct(x: Optional[float], digits: int = 1) -> str:
    return "n/a" if x is None else f"{100 * x:.{digits}f}%"


def _ci(d: dict, digits: int = 1) -> str:
    if not d or d.get("n", 0) == 0:
        return '<span class="muted">n/a (n=0)</span>'
    return (f'{_pct(d["rate"], digits)} <span class="ci">[{_pct(d["lo"], digits)}, {_pct(d["hi"], digits)}]</span>'
            f' <span class="muted">{d["k"]}/{d["n"]}</span>')


def _ci_bar(d: dict, scale: float) -> str:
    """Inline SVG: point estimate with its exact 95% interval, on [0, scale]."""
    if not d or not d.get("n"):
        return ""
    w = 160

    def x(v):
        return 4 + (w - 8) * min(1.0, v / scale if scale else 0)

    return (f'<svg class="cibar" viewBox="0 0 {w} 14" width="{w}" height="14" role="img" '
            f'aria-label="95% interval {_pct(d["lo"])} to {_pct(d["hi"])}">'
            f'<line x1="4" y1="7" x2="{w - 4}" y2="7" class="axis"/>'
            f'<line x1="{x(d["lo"]):.1f}" y1="7" x2="{x(d["hi"]):.1f}" y2="7" class="range"/>'
            f'<circle cx="{x(d["rate"]):.1f}" cy="7" r="3.2" class="pt"/></svg>')


def _status_bar(status: dict, n: int) -> str:
    parts = []
    for key, cls in (("FAIL", "fail"), ("UNKNOWN", "unk"), ("PASS", "pass")):
        c = status.get(key, 0)
        if c:
            parts.append(f'<div class="seg {cls}" style="flex:{c}" title="{key}: {c}">{key} {100 * c / n:.1f}%</div>')
    return f'<div class="statusbar">{"".join(parts)}</div>'


def _cusum_svg(results: list[dict], rule: str, change_at: Optional[float]) -> str:
    rows = [r for r in results if r["rule"] == rule and "path" in r]
    if not rows:
        return '<p class="muted">No CUSUM path recorded.</p>'
    W, H, PAD = 720, 220, 34
    h = rows[0]["h"]
    ymax = max([h * 1.25] + [max(r["path"] or [0]) for r in rows])
    colors = {"all": "var(--c1)"}
    palette = ["var(--c2)", "var(--c3)", "var(--c4)"]
    for r in rows:
        if r["scope"] not in colors:
            colors[r["scope"]] = palette[(len(colors) - 1) % len(palette)]
    out = [f'<svg viewBox="0 0 {W} {H}" class="chart" role="img" aria-label="CUSUM statistic for {E(rule)}">']
    yh = H - PAD - (H - 2 * PAD) * h / ymax
    out.append(f'<line x1="{PAD}" y1="{yh:.1f}" x2="{W - 10}" y2="{yh:.1f}" class="thresh"/>')
    out.append(f'<text x="{W - 12}" y="{yh - 5:.1f}" class="lbl" text-anchor="end">h = ln(ARL0) = {h:.2f}</text>')
    out.append(f'<line x1="{PAD}" y1="{H - PAD}" x2="{W - 10}" y2="{H - PAD}" class="axis"/>')
    legend = []
    for r in rows:
        n_total = r["n_baseline"] + r["n_monitored"]
        pts = []
        for i, v in enumerate(r["path"]):
            pos = (r["n_baseline"] + i * r["path_step"]) / n_total
            pts.append(f'{PAD + (W - PAD - 10) * pos:.1f},{H - PAD - (H - 2 * PAD) * v / ymax:.1f}')
        col = colors[r["scope"]]
        out.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{col}" stroke-width="1.8"/>')
        if r["alarm_position"] is not None:
            ax = PAD + (W - PAD - 10) * r["alarm_position"]
            out.append(f'<circle cx="{ax:.1f}" cy="{yh:.1f}" r="4.5" fill="{col}"/>')
        legend.append(f'<span class="key" style="--k:{col}"></span>{E(r["scope"])}'
                      + (f' alarm at {_pct(r["alarm_position"], 0)} of stream' if r["alarm_position"] is not None else " no alarm"))
    bx = PAD + (W - PAD - 10) * 0.3
    out.append(f'<line x1="{bx:.1f}" y1="{PAD - 10}" x2="{bx:.1f}" y2="{H - PAD}" class="mark"/>')
    out.append(f'<text x="{bx + 4:.1f}" y="{PAD - 2}" class="lbl">baseline ends</text>')
    if change_at is not None:
        cx = PAD + (W - PAD - 10) * change_at
        out.append(f'<line x1="{cx:.1f}" y1="{PAD - 10}" x2="{cx:.1f}" y2="{H - PAD}" class="truth"/>')
        out.append(f'<text x="{cx + 4:.1f}" y="{PAD + 10}" class="lbl">true change-point (synthetic)</text>')
    out.append(f'<text x="{PAD}" y="{H - 10}" class="lbl">0%</text><text x="{W - 10}" y="{H - 10}" class="lbl" text-anchor="end">100% of time-ordered stream</text>')
    out.append("</svg>")
    return "".join(out) + f'<div class="legend">{" &nbsp; ".join(legend)}</div>'


CSS = """
:root{--bg:#f7f7f5;--panel:#ffffff;--ink:#1d2329;--muted:#66707a;--line:#e3e5e8;--accent:#3b4cca;
--fail:#c2410c;--unk:#b7791f;--pass:#2f855a;--c1:#3b4cca;--c2:#c2410c;--c3:#2f855a;--c4:#7c3aed;color-scheme:light}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#111418;--panel:#1a1e24;--ink:#e6e8eb;--muted:#9aa4ae;
--line:#2a3038;--accent:#8b9bff;--fail:#f97316;--unk:#eab308;--pass:#34d399;--c1:#8b9bff;--c2:#f97316;--c3:#34d399;--c4:#c4b5fd;color-scheme:dark}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:1180px;margin:0 auto;padding:28px 16px 60px}
header{display:flex;flex-wrap:wrap;justify-content:space-between;gap:12px;align-items:flex-end;margin-bottom:20px}
h1{font-size:28px;margin:0;letter-spacing:.5px}h1 span{color:var(--accent)}h2{font-size:18px;margin:0 0 10px}
.sub{color:var(--muted);font-size:13px}.muted{color:var(--muted)}.ci{color:var(--muted);font-size:12px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:14px 0 22px}
.tile{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px}
.tile .v{font-size:24px;font-weight:650}.tile .l{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.6px}
section{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:18px;margin:16px 0;overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:600;font-size:12px;text-transform:uppercase;letter-spacing:.4px}td.num{font-variant-numeric:tabular-nums;white-space:nowrap}
.statusbar{display:flex;height:30px;border-radius:8px;overflow:hidden;font-size:12px;font-weight:600;color:#fff}
.seg{display:flex;align-items:center;justify-content:center;white-space:nowrap;overflow:hidden;padding:0 6px}
.seg.fail{background:var(--fail)}.seg.unk{background:var(--unk)}.seg.pass{background:var(--pass)}
.pill{display:inline-block;padding:1px 8px;border-radius:999px;font-size:11px;font-weight:600;border:1px solid var(--line)}
.pill.critical{color:var(--fail)}.pill.high{color:var(--unk)}.pill.ok{color:var(--pass)}.pill.bad{color:var(--fail)}
.cibar .axis{stroke:var(--line);stroke-width:2}.cibar .range{stroke:var(--accent);stroke-width:4;stroke-linecap:round}.cibar .pt{fill:var(--ink)}
.chart{width:100%;height:auto;background:transparent}.chart .axis{stroke:var(--line)}.chart .thresh{stroke:var(--fail);stroke-dasharray:5 4}
.chart .mark{stroke:var(--muted);stroke-dasharray:2 4}.chart .truth{stroke:var(--pass);stroke-dasharray:6 3}.chart .lbl{fill:var(--muted);font-size:11px}
.legend{font-size:12px;color:var(--muted);margin-top:6px}.key{display:inline-block;width:10px;height:10px;border-radius:2px;background:var(--k);margin-right:5px;vertical-align:middle}
code,.mono{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12px;word-break:break-all}.mono.kind{word-break:normal;white-space:nowrap}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px}
.note{border-left:3px solid var(--accent);padding:8px 12px;background:color-mix(in srgb,var(--accent) 7%,transparent);border-radius:4px;margin:10px 0}
@media (max-width:600px){h1{font-size:22px}.tile .v{font-size:20px}}
"""


def render(summary: dict) -> str:
    st = summary["status"]
    n = st["n_calls"]
    run = summary.get("run", {})
    pol = summary["policy"]
    rules = {r["id"]: r for r in pol["rules"]}
    q = summary.get("quality")
    timings = run.get("timings", {})
    ev_s = timings.get("evaluate_s") or run.get("elapsed_s")
    thr = f"{n / ev_s:,.0f}" if ev_s else "n/a"
    gen = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    p = [f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
         f'<title>Argus Audit Report</title><style>{CSS}</style></head><body><main>']
    p.append(f'<header><div><h1><span>Argus</span> audit report</h1>'
             f'<div class="sub">Deterministic safety &amp; invariant verification of AI voice-agent calls · generated {gen}</div></div>'
             f'<div class="sub mono">policy {E(pol["version"])} · sha256 {E(pol["sha256"][:16])}…<br>'
             f'audit head {E(str(run.get("audit_head", ""))[:24])}…</div></header>')
    if run.get("mode") == "demo":
        p.append('<div class="note"><b>Synthetic data.</b> This run uses seeded synthetic calls with ground-truth labels '
                 'assigned by construction. Accuracy on real transcripts will differ; see the per-slice results for how '
                 'detection degrades on wording the lexicon has never seen.</div>')

    tiles = [("Calls", f"{n:,}"), ("Events", f'{st["n_events"]:,}'), ("FAIL", _pct(st["fail_rate"]["rate"])),
             ("UNKNOWN (to review)", _pct(st["unknown_rate"]["rate"])), ("Eval throughput", f"{thr} calls/s")]
    if q:
        c = q["calls_all"]
        tiles += [("Call precision", _pct(c["precision"]["rate"])), ("Call recall", _pct(c["recall"]["rate"])),
                  ("Degraded calls that PASSED", f'{q["fail_closed"]["engine_degraded_pass"] + q["fail_closed"]["generator_degraded_pass"]}')]
    p.append('<div class="grid">' + "".join(f'<div class="tile"><div class="l">{E(l)}</div><div class="v">{v}</div></div>' for l, v in tiles) + "</div>")
    p.append(f'<section><h2>Verdict distribution</h2>{_status_bar(st["status"], n)}'
             f'<p class="sub">FAIL = at least one violation with evidence. UNKNOWN = the verifier could not prove compliance '
             f'(missing/odd data, soft cue, degraded stream) and routes the call to human review; it is never silently passed. '
             f'Integrity flags: {E(json.dumps(st["integrity"])) if st["integrity"] else "none"}.</p></section>')

    # rules
    rr = summary["rule_rates"]
    scale = max([d["hi"] for d in rr.values() if d["n"]] + [0.01])
    p.append('<section><h2>Per-rule violation rates (exact 95% Clopper-Pearson)</h2><table><tr><th>Rule</th><th>Kind</th>'
             '<th>Severity</th><th>Violation rate</th><th>Interval</th><th>One-sided 95% upper</th><th>Unknown</th>'
             + ("<th>Precision</th><th>Recall</th>" if q else "") + "</tr>")
    for rid, d in rr.items():
        r = rules[rid]
        row = (f'<tr><td><b>{E(rid)}</b> {E(r["title"])}</td><td class="mono kind">{E(r["kind"])}</td>'
               f'<td><span class="pill {E(r["severity"])}">{E(r["severity"])}</span></td><td class="num">{_ci(d, 2)}</td>'
               f'<td>{_ci_bar(d, scale)}</td><td class="num">{_pct(d["upper_one_sided"], 2)}</td><td class="num">{d["unknown"]}</td>')
        if q:
            m = q["rules_all"][rid]
            row += f'<td class="num">{_ci(m["precision"])}</td><td class="num">{_ci(m["recall"])}</td>'
        p.append(row + "</tr>")
    p.append("</table></section>")

    if q:
        p.append('<section><h2>Honest generalisation: quality by wording slice</h2>'
                 '<p class="sub"><b>seen</b> = phrasings in the lexicon; <b>held</b> = paraphrases outside it; '
                 '<b>test</b> = fresh paraphrases written after the lexicon was frozen and never used for tuning. '
                 'Call-level: positive = FAIL; UNKNOWN is not counted as a detection.</p>'
                 '<table><tr><th>Slice</th><th>Calls</th><th>Precision</th><th>Recall</th><th>UNKNOWN rate</th><th>Labelled calls PASSED</th></tr>')
        for slc in ("seen", "held", "test"):
            c = q["by_slice"][slc]["calls"]
            p.append(f'<tr><td><b>{slc}</b></td><td class="num">{q["slice_sizes"][slc]}</td><td class="num">{_ci(c["precision"])}</td>'
                     f'<td class="num">{_ci(c["recall"])}</td><td class="num">{_ci(c["unknown_rate"])}</td><td class="num">{c["fn_pass"]}</td></tr>')
        p.append("</table><h2 style='margin-top:18px'>Per-rule recall by slice</h2><table><tr><th>Rule</th>"
                 + "".join(f"<th>{s} recall</th><th>{s} precision</th>" for s in ("seen", "held", "test")) + "</tr>")
        for rid in rr:
            cells = []
            for slc in ("seen", "held", "test"):
                m = q["by_slice"][slc]["rules"][rid]
                cells.append(f'<td class="num">{_pct(m["recall"]["rate"], 0)} <span class="muted">({m["support"]})</span></td>'
                             f'<td class="num">{_pct(m["precision"]["rate"], 0)}</td>')
            p.append(f'<tr><td><b>{E(rid)}</b></td>{"".join(cells)}</tr>')
        p.append("</table></section>")
        fc, ma = q["fail_closed"], q["miss_audit"]
        p.append('<div class="cols">')
        p.append(f'<section><h2>Fail-closed invariant</h2><table>'
                 f'<tr><td>Calls with integrity flags</td><td class="num">{fc["engine_degraded"]}</td></tr>'
                 f'<tr><td>… of which PASSED</td><td class="num"><span class="pill {"ok" if fc["engine_degraded_pass"] == 0 else "bad"}">{fc["engine_degraded_pass"]}</span></td></tr>'
                 f'<tr><td>Generator-degraded calls (dropped event / missing tz)</td><td class="num">{fc["generator_degraded"]}</td></tr>'
                 f'<tr><td>… of which PASSED</td><td class="num"><span class="pill {"ok" if fc["generator_degraded_pass"] == 0 else "bad"}">{fc["generator_degraded_pass"]}</span></td></tr>'
                 f'</table></section>')
        s, pop = ma["sample"], ma["population"]
        p.append(f'<section><h2>Miss-rate audit among PASS (simulated review)</h2>'
                 f'<p>Simple random sample of {s["n"]} PASS calls (hash-ordered, seed-reproducible): {s["k"]} misses.</p>'
                 f'<table><tr><td>Estimated miss rate</td><td class="num">{_ci(s)}</td></tr>'
                 f'<tr><td>One-sided 95% upper bound</td><td class="num">{_pct(s["upper_one_sided"], 2)}</td></tr>'
                 f'<tr><td>True miss rate (knowable only on synthetic data)</td><td class="num">{_pct(pop["rate"], 2)} ({pop["k"]}/{pop["n"]})</td></tr>'
                 f'<tr><td>Interval covers truth</td><td>{"yes" if ma["covered"] else "no"}</td></tr></table></section>')
        p.append("</div>")

    dr = summary["drift"]
    if dr.get("tests"):
        p.append(f'<section><h2>Version drift vs baseline <code>{E(str(dr["baseline"]))}</code></h2>'
                 '<p class="sub">One-sided Fisher exact test per (rule, version), Benjamini-Hochberg FDR at '
                 f'{_pct(dr["q"], 0)} across all {len(dr["tests"])} tests. The fixed-baseline binomial p-value is shown for '
                 'comparison only: it ignores uncertainty in the baseline rate and over-flags.</p>'
                 '<table><tr><th>Rule</th><th>Version</th><th>Rate</th><th>Baseline</th><th>Fisher p</th><th>BH-adjusted</th>'
                 '<th>Binomial p (fixed baseline)</th><th>Flag</th></tr>')
        for t in sorted(dr["tests"], key=lambda t: t["p_value"])[:14]:
            p.append(f'<tr><td><b>{E(t["rule"])}</b></td><td>{E(t["version"])}</td><td class="num">{_pct(t["rate"], 2)} <span class="muted">{t["k"]}/{t["n"]}</span></td>'
                     f'<td class="num">{_pct(t["rate0"], 2)} <span class="muted">{t["k0"]}/{t["n0"]}</span></td><td class="num">{t["p_value"]:.2e}</td>'
                     f'<td class="num">{t["p_adj"]:.2e}</td><td class="num">{t["p_binom_fixed_baseline"]:.2e}</td>'
                     f'<td>{REGRESSION if t["significant"] else NONE}</td></tr>')
        p.append("</table></section>")

    cu = summary["cusum"]
    truth = run.get("regression_truth")
    alarms = [r for r in cu["results"] if r["alarm_index"] is not None]
    p.append(f'<section><h2>Sequential change detection (Bernoulli LLR CUSUM)</h2>'
             f'<p class="sub">Per rule on the time-ordered 0/1 violation stream; baseline from the first '
             f'{_pct(cu["baseline_frac"], 0)}; shift p0 → p1 = min(0.5, max(2p0, p0+0.04)); threshold h = ln(ARL0) with ARL0 = '
             f'{cu["arl0"]:,.0f} calls (Lorden: in-control mean time to false alarm ≥ e^h). Schedule/metadata rules are excluded: '
             f'their streams are not exchangeable over time of day.</p>'
             + _cusum_svg(cu["results"], truth["rule"] if truth else "R12", truth["at_fraction"] if truth else None))
    p.append('<table style="margin-top:10px"><tr><th>Rule</th><th>Scope</th><th>p0</th><th>p1</th><th>Alarm at</th><th>Alarm call</th></tr>')
    for r in alarms or []:
        p.append(f'<tr><td><b>{E(r["rule"])}</b></td><td>{E(r["scope"])}</td><td class="num">{r["p0"]:.4f}</td><td class="num">{r["p1"]:.4f}</td>'
                 f'<td class="num">{_pct(r["alarm_position"])}</td><td class="mono">{E(r["alarm_call"])}</td></tr>')
    if not alarms:
        p.append('<tr><td colspan="6" class="muted">No alarms.</td></tr>')
    p.append("</table></section>")

    rq = summary["review_queue"]
    p.append(f'<div class="cols"><section><h2>Human review queue</h2><p class="sub">Budget {rq["budget"]} calls, deterministic '
             f'(sha256 hash order). All UNKNOWN calls first (capped), the rest proportional across (version, status) strata.</p>'
             f'<table><tr><td>UNKNOWN calls</td><td class="num">{len(rq["unknown_taken"])} of {rq["unknown_total"]}</td></tr>')
    for k, v in rq["strata"].items():
        p.append(f'<tr><td>{E(k)}</td><td class="num">{len(v["taken"])} of {v["size"]}</td></tr>')
    p.append("</table></section>")
    p.append('<section><h2>Example evidence</h2><table><tr><th>Rule</th><th>Call</th><th>Seq</th><th>Evidence</th></tr>')
    for ex in summary["examples"][:20]:
        p.append(f'<tr><td><b>{E(ex["rule_id"])}</b></td><td class="mono">{E(ex["call_id"])}</td><td class="num">{ex["seq"]}</td><td>{E(ex["evidence"])}</td></tr>')
    p.append("</table></section></div>")

    env = run.get("environment", {})
    p.append('<section><h2>Run environment and provenance</h2><table>'
             + "".join(f'<tr><td>{E(k)}</td><td class="mono">{E(str(v))}</td></tr>' for k, v in env.items())
             + "".join(f'<tr><td>{E(k)}</td><td class="mono">{v:.3f} s</td></tr>' for k, v in timings.items())
             + f'<tr><td>Policy sha256</td><td class="mono">{E(pol["sha256"])}</td></tr>'
             + f'<tr><td>Lexicon sha256</td><td class="mono">{E(pol["lexicon_sha256"])}</td></tr>'
             + f'<tr><td>Audit-log head (verify with <code>argus verify-audit</code>)</td><td class="mono">{E(str(run.get("audit_head", "")))}</td></tr>'
             + '</table></section>')
    p.append('<section><h2>Rule rationale</h2><p class="sub">All thresholds are illustrative and configurable in '
             '<code>policies/rules.yaml</code>; verify them against the guideline that governs your programme.</p><table>')
    for r in pol["rules"]:
        p.append(f'<tr><td><b>{E(r["id"])}</b></td><td>{E(r["title"])}<div class="muted">{E(r["rationale"])}</div></td></tr>')
    p.append("</table></section></main></body></html>")
    return "".join(p)


def write(summary: dict, path) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render(summary))
