"use strict";
/* Argus Studio front end. No framework, no external assets: works offline. */

// ---------------------------------------------------------------- helpers
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style") el.style.cssText = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "html") el.innerHTML = v; // only ever used with static, trusted markup
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const svgNS = "http://www.w3.org/2000/svg";
function s(tag, attrs, ...kids) {
  const el = document.createElementNS(svgNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, v);
  for (const kid of kids.flat(Infinity)) if (kid !== null && kid !== undefined) el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return el;
}
const pct = (x, d = 1) => (x === null || x === undefined || isNaN(x)) ? "n/a" : (100 * x).toFixed(d) + "%";
const fmt = (n) => Number(n).toLocaleString("en-US");
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.add("on"); clearTimeout(t._t); t._t = setTimeout(() => t.classList.remove("on"), 2200); }
async function api(path, body) {
  const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  let data;
  try { data = await r.json(); } catch { throw new Error(`server returned ${r.status}`); }
  if (!r.ok) throw new Error(data.error || `server returned ${r.status}`);
  return data;
}
function busy(btn, on, label) {
  if (on) { btn._label = btn.innerHTML; btn.disabled = true; btn.innerHTML = ""; btn.append(h("span", { class: "spinner" }), label || "Working…"); }
  else { btn.disabled = false; btn.innerHTML = btn._label; }
}
function showErr(box, e) { box.innerHTML = ""; if (e) box.append(h("div", { class: "err" }, e.message || String(e))); }
const STATUS_TEXT = {
  PASS: ["Compliant", "Every rule was positively checked and passed on a complete call."],
  FAIL: ["Violation found", "At least one rule was broken. The exact lines are highlighted below."],
  UNKNOWN: ["Needs human review", "Argus could not prove compliance (missing data or an unsure match), so it refuses to pass the call."],
};
const ICON = { PASS: "✓", FAIL: "!", UNKNOWN: "?" };
const FLAG_TEXT = {
  seq_gap: "events missing from the sequence", conflict: "two different versions of the same event",
  rejected_events: "malformed lines in the input", buffer_overflow: "too many out-of-order events",
  empty_call: "no events at all", meta_conflict: "contradictory call metadata",
  count_mismatch: "event count disagrees with the phone system",
};

// ---------------------------------------------------------------- navigation
function go(page) {
  $$("#nav button").forEach(b => b.classList.toggle("on", b.dataset.page === page));
  $$(".page").forEach(p => p.classList.toggle("on", p.id === "page-" + page));
  history.replaceState(null, "", "#" + page);
  if (page === "policy") loadPolicy();
  window.scrollTo(0, 0);
}
$$("#nav button").forEach(b => b.addEventListener("click", () => go(b.dataset.page)));
window.addEventListener("hashchange", () => { const p = location.hash.slice(1); if (p && $("#page-" + p) && !$("#page-" + p).classList.contains("on")) go(p); });

let POLICY = null;
function renderSideFoot() {
  const f = $("#sidefoot"); f.innerHTML = "";
  if (!POLICY) return;
  f.append(h("div", {}, "Active policy"),
    h("div", { class: POLICY.custom ? "custom" : "pol" }, (POLICY.custom ? "Custom · " : "") + POLICY.version),
    h("div", { class: "mono", style: "font-size:11px;margin-top:2px" }, POLICY.rules.length + " rules · " + POLICY.digest.slice(0, 12)));
}
async function refreshPolicy() { POLICY = await api("/api/policy"); renderSideFoot(); return POLICY; }

// ---------------------------------------------------------------- call rendering (shared)
function renderCall(res, opts = {}) {
  const v = res.verdict, st = v.status;
  const wrap = h("div", {});
  const [title, sub] = STATUS_TEXT[st];
  const nViol = v.violations.length;
  wrap.append(h("div", { class: "verdict v-" + st },
    h("div", { class: "ic" }, ICON[st]),
    h("div", {}, h("h2", {}, title), h("p", {}, st === "FAIL" ? `${nViol} violation${nViol > 1 ? "s" : ""} across ${new Set(v.violations.map(x => x.rule_id)).size} rule(s).` : sub)),
    h("div", { class: "meta" }, h("div", { class: "mono" }, res.call_id), res.elapsed_ms !== undefined ? h("div", {}, `verified in ${res.elapsed_ms} ms`) : null,
      res.policy ? h("div", {}, "policy " + res.policy.version + (res.policy.custom ? " (custom)" : "")) : null)));
  if (res.ml && res.ml.recommend_review) {
    wrap.append(h("div", { class: "card find", style: "--fc:var(--unk);margin-bottom:16px" }, h("h3", {}, "ML second opinion: please review"),
      h("p", { class: "sub", style: "margin:0" }, `The rules found no violation, but the ML model thinks ${res.ml.flags.length} line(s) may contain a risk statement in wording the vocabulary does not know. It recommends a human look. It can only add a review, never remove one.`)));
  }
  if (v.integrity.length) {
    wrap.append(h("div", { class: "card", style: "margin-bottom:16px" }, h("h3", {}, "Data integrity problems (so nothing can pass)"),
      h("div", { class: "flags" }, v.integrity.map(f => h("span", { class: "flag", title: f }, FLAG_TEXT[f] || f)))));
  }
  if (opts.truth) {
    const got = new Set(v.violations.map(x => x.rule_id)), want = new Set(opts.truth);
    const same = got.size === want.size && [...got].every(x => want.has(x));
    wrap.append(h("div", { class: same ? "ok" : "err", style: "margin:0 0 16px" },
      `Ground truth from the generator: ${want.size ? [...want].join(", ") : "no violations"}. ` + (same ? "Argus matches." : `Argus found: ${got.size ? [...got].join(", ") : "none"}.`)));
  }
  const ruleCard = h("div", { class: "card callwide" });
  const failed = res.rules.filter(r => r.status === "FAIL"), unsure = res.rules.filter(r => r.status === "UNKNOWN"), passed = res.rules.filter(r => r.status === "PASS");
  ruleCard.append(h("h3", {}, `Rule-by-rule result · ${failed.length} broken · ${unsure.length} unsure · ${passed.length} passed`));
  if (failed.length) {
    const g = h("div", { class: "rules", style: "margin-bottom:10px;grid-template-columns:1fr" });
    for (const r of failed) g.append(h("div", { class: "rule FAIL" }, h("div", { class: "dot" }, "!"),
      h("div", {}, h("b", {}, `${r.id} · ${r.title}`), r.violations.map(x => h("span", {}, (x.seq >= 0 ? `line ${x.seq + 1}: ` : "") + x.evidence)))));
    ruleCard.append(g);
  }
  if (unsure.length) {
    ruleCard.append(h("div", { class: "hint", style: "margin:2px 0 6px" }, v.integrity.length ? "Could not be decided because the call data is damaged:" : "Could not be decided (unsure match or missing data), so the call goes to a human:"));
    ruleCard.append(h("div", { class: "flags", style: "margin:0 0 10px" }, unsure.map(r => h("span", { class: "flag", title: r.title }, `? ${r.id} ${r.title}`))));
  }
  if (passed.length) {
    ruleCard.append(h("div", { class: "hint", style: "margin:2px 0 6px" }, "Passed:"));
    ruleCard.append(h("div", { class: "flags" }, passed.map(r => h("span", { class: "pill PASS", title: r.title }, "✓ " + r.id))));
  }
  wrap.append(ruleCard);
  const bad = {};
  for (const x of v.violations) (bad[x.seq] = bad[x.seq] || []).push(x);
  const call = bad[-1];
  if (call) wrap.append(h("div", { class: "err", style: "margin:0 0 16px" }, call.map(x => `${x.rule_id}: ${x.evidence}`).join("\n")));
  const tx = h("div", { class: "tx" });
  for (const e of res.events) {
    const sp = e.speaker || "system";
    const isBad = bad[e.seq];
    const msg = h("div", { class: `msg ${sp}${isBad ? " bad" : ""}` });
    msg.append(h("div", { class: "who" }, (e.tool ? "agent · tool call" : sp) + (e.local ? "  ·  " + e.local : "")));
    if (e.tool) msg.append(h("div", { class: "bubble tool" }, `${e.tool}(${e.args ? JSON.stringify(e.args) : ""})`));
    else msg.append(h("div", { class: "bubble" }, e.text || "(silence)"));
    const tags = [];
    for (const i of e.intents || []) tags.push(h("span", { class: "intent" }, i));
    for (const m of e.ml || []) tags.push(h("span", { class: "ml", title: "ML second opinion (review only, never grants PASS)" }, `ML: ${m.intent} ${Math.round(100 * m.p)}%`));
    if (tags.length) msg.append(h("div", { class: "intents" }, tags));
    if (isBad) msg.append(h("div", { class: "why" }, isBad.map(x => [h("span", { class: "tag" }, x.rule_id), x.evidence.replace(/: '.*$/s, "")])));
    tx.append(msg);
  }
  wrap.append(h("div", { class: "card" }, h("h3", {}, "Transcript"), tx));
  if (res.ml && res.ml.flags && res.ml.flags.length) {
    wrap.append(h("div", { class: "card", style: "margin-top:16px" }, h("h3", {}, "ML second opinion"),
      h("p", { class: "sub" }, "A statistical text classifier looked for rule-related statements the word list may have missed. It can only send a call to review; it can never mark a call compliant."),
      h("div", {}, res.ml.flags.map(f => h("div", { class: "found" }, h("span", {}, `“${f.text}”`), h("span", { class: "ml" }, `${f.intent} ${Math.round(100 * f.p)}%`))))));
  }
  return wrap;
}
function openDrawer(content) {
  const p = $("#drawerpanel"); p.innerHTML = "";
  p.append(h("button", { class: "btn sm x", onclick: closeDrawer }, "Close ✕"), content);
  $("#drawer").classList.add("on");
}
function closeDrawer() { $("#drawer").classList.remove("on"); }
$("#drawer").addEventListener("click", e => { if (e.target.id === "drawer") closeDrawer(); });
document.addEventListener("keydown", e => { if (e.key === "Escape") closeDrawer(); });

// ---------------------------------------------------------------- live check
let EXAMPLES = [];
async function loadExamples() {
  const box = $("#examples");
  try {
    EXAMPLES = await api("/api/examples");
    box.innerHTML = "";
    EXAMPLES.forEach((ex, i) => box.append(h("button", { class: "chip", title: ex.why, onclick: (ev) => useExample(i, ev.target) }, ex.title)));
    box.append(h("button", { class: "chip", onclick: (ev) => { $$("#examples .chip").forEach(c => c.classList.remove("on")); ev.target.classList.add("on"); $("#tx").value = ""; $("#tx").focus(); } }, "Blank"));
    useExample(0, box.firstChild, false);
  } catch (e) { box.innerHTML = ""; box.append(h("span", { class: "hint" }, "Could not load examples: " + e.message)); }
}
function useExample(i, chip, run = true) {
  const ex = EXAMPLES[i];
  $$("#examples .chip").forEach(c => c.classList.remove("on")); if (chip) chip.classList.add("on");
  $("#tx").value = ex.transcript;
  if (![...$("#tz").options].some(o => o.value === ex.tz)) $("#tz").append(h("option", {}, ex.tz));
  $("#tz").value = ex.tz;
  if (ex.start_local) $("#start").value = ex.start_local;
  $("#ver").value = ex.agent_version || "";
  $("#cust").value = ex.customer_id || "";
  $("#dnc").checked = !!ex.dnc;
  $("#expected").value = ex.expected_events ?? "";
  if (ex.expected_events !== null && ex.expected_events !== undefined) $("details.more").open = true;
  if (run) verify();
}
async function verify() {
  const btn = $("#verify"); busy(btn, true, "Verifying…"); showErr($("#checkerr"));
  try {
    const res = await api("/api/check", {
      transcript: $("#tx").value, tz: $("#tz").value, start_local: $("#start").value,
      agent_version: $("#ver").value.trim(), customer_id: $("#cust").value.trim(), dnc: $("#dnc").checked,
      expected_events: $("#expected").value.trim(),
    });
    const out = $("#result"); out.innerHTML = ""; out.append(renderCall(res));
    if (window.innerWidth < 1100) out.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (e) { showErr($("#checkerr"), e); }
  finally { busy(btn, false); }
}
$("#verify").addEventListener("click", verify);
$("#tx").addEventListener("keydown", e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) verify(); });

// ---------------------------------------------------------------- batch explorer (shared by batch + fleet)
function renderExplorer(data, opts = {}) {
  const wrap = h("div", { class: "card" });
  const rows = data.rows;
  let filter = "ALL", q = "", page = 0;
  const PER = 50;
  const search = h("input", { type: "text", placeholder: "Search call ID or rule (e.g. R08)" });
  const chips = h("div", { class: "actions" });
  const info = h("span", { class: "hint", style: "margin-left:auto" });
  const tbody = h("tbody");
  const pager = h("div", { class: "actions", style: "margin-top:10px;justify-content:flex-end" });
  for (const f of ["ALL", "FAIL", "UNKNOWN", "PASS"]) {
    const n = f === "ALL" ? rows.length : rows.filter(r => r.status === f).length;
    chips.append(h("button", { class: "chip" + (f === "ALL" ? " on" : ""), onclick: (ev) => { filter = f; page = 0; $$(".chip", chips).forEach(c => c.classList.remove("on")); ev.target.classList.add("on"); draw(); } }, `${f === "ALL" ? "All" : f} (${fmt(n)})`));
  }
  search.addEventListener("input", () => { q = search.value.trim().toLowerCase(); page = 0; draw(); });
  const head = ["Call", "Status", "Rules broken", "Integrity", "Version", "Events"].concat(opts.truth ? ["Ground truth"] : []);
  function draw() {
    const list = rows.filter(r => (filter === "ALL" || r.status === filter) &&
      (!q || r.call_id.toLowerCase().includes(q) || r.rules.some(x => x.toLowerCase() === q) || (r.customer_id || "").toLowerCase().includes(q)));
    const pages = Math.max(1, Math.ceil(list.length / PER)); page = Math.min(page, pages - 1);
    tbody.innerHTML = "";
    for (const r of list.slice(page * PER, page * PER + PER)) {
      const tr = h("tr", { onclick: () => openBatchCall(data.batch, r.call_id, opts.truth ? r.truth : null) },
        h("td", { class: "mono" }, r.call_id), h("td", {}, h("span", { class: "pill " + r.status }, r.status)),
        h("td", {}, r.rules.length ? r.rules.map(x => h("span", { class: "rtag" }, x)) : h("span", { class: "hint" }, "none")),
        h("td", {}, r.integrity.length ? r.integrity.map(f => h("span", { class: "flag", style: "font-size:10.5px" }, f)) : ""),
        h("td", {}, r.agent_version || ""), h("td", {}, r.n_events));
      if (opts.truth) tr.append(h("td", {}, r.truth.length ? r.truth.map(x => h("span", { class: "rtag" }, x)) : h("span", { class: "hint" }, "clean")));
      tbody.append(tr);
    }
    info.textContent = `${fmt(list.length)} calls`;
    pager.innerHTML = "";
    pager.append(h("span", { class: "hint" }, `Page ${page + 1} of ${pages}`),
      h("button", { class: "btn sm", disabled: page === 0 ? "" : null, onclick: () => { page--; draw(); } }, "‹ Prev"),
      h("button", { class: "btn sm", disabled: page >= pages - 1 ? "" : null, onclick: () => { page++; draw(); } }, "Next ›"));
  }
  wrap.append(h("h2", {}, opts.title || "Calls"), h("p", { class: "sub" }, "Click any row to open the call with its highlighted evidence."),
    h("div", { class: "toolbar" }, search, chips, info),
    h("div", { class: "tablewrap" }, h("table", {}, h("thead", {}, h("tr", {}, head.map(x => h("th", {}, x)))), tbody)), pager);
  draw();
  return wrap;
}
async function openBatchCall(bid, cid, truth) {
  try { const res = await api(`/api/batch/${bid}/call/${encodeURIComponent(cid)}`); openDrawer(renderCall(res, { truth })); }
  catch (e) { toast(e.message); }
}
function ruleBars(perRule, rules, total, opts = {}) {
  const max = Math.max(1e-9, ...Object.values(perRule).map(x => x / total));
  const box = h("div", { class: "bars" });
  for (const r of rules) {
    const k = perRule[r.id] || 0, rate = k / total;
    box.append(h("div", { class: "bar" }, h("div", { class: "t", title: r.title }, h("b", {}, r.id), r.title),
      h("div", { class: "track" }, h("div", { class: "fill", style: `width:${100 * rate / max}%` })),
      h("div", { class: "n" }, opts.count ? fmt(k) : pct(rate))));
  }
  return box;
}
function tile(label, value, sub, color) { return h("div", { class: "tile", style: color ? `--tc:${color}` : "" }, h("div", { class: "l" }, label), h("div", { class: "v" }, value), sub ? h("div", { class: "s" }, sub) : null); }

// ---------------------------------------------------------------- batch page
async function runBatch(text, fmtName, label) {
  const out = $("#batchout"); showErr($("#batcherr"));
  out.innerHTML = ""; out.append(h("div", { class: "card empty", style: "min-height:200px" }, h("div", { class: "spinner", style: "border-color:var(--line);border-top-color:var(--accent);width:28px;height:28px" }), `Verifying ${label}…`));
  try {
    const d = await api("/api/batch", { text, format: fmtName });
    out.innerHTML = "";
    const n = d.rows.length;
    out.append(h("div", { class: "tiles" },
      tile("Calls verified", fmt(n), `in ${d.elapsed_s}s · ${fmt(Math.round(n / Math.max(d.elapsed_s, 1e-3)))} calls/s`),
      tile("Violations", fmt(d.counts.FAIL), pct(d.counts.FAIL / n) + " of calls", "var(--fail)"),
      tile("Needs review", fmt(d.counts.UNKNOWN), pct(d.counts.UNKNOWN / n) + " of calls", "var(--unk)"),
      tile("Compliant", fmt(d.counts.PASS), pct(d.counts.PASS / n) + " of calls", "var(--pass)"),
      tile("Bad input lines", fmt(d.rejected_lines), "quarantined, never repaired")));
    const dl = h("button", { class: "btn sm", onclick: () => download("verdicts.jsonl", d.verdicts_jsonl) }, "Download verdicts.jsonl");
    out.append(h("div", { class: "cols", style: "margin-bottom:18px" },
      h("div", { class: "card" }, h("h2", {}, "Violations by rule"), h("p", { class: "sub" }, "Share of calls breaking each rule."), ruleBars(d.per_rule, d.rules, n)),
      h("div", { class: "card" }, h("h2", {}, "Audit trail"), h("p", { class: "sub" }, "Tamper-evident hash chain over every verdict. Re-running the same file with the same policy reproduces this exact value."),
        h("div", { class: "mono", style: "word-break:break-all;padding:10px;border:1px solid var(--line);border-radius:10px;background:var(--panel2)" }, d.audit_head),
        h("div", { class: "actions", style: "margin-top:12px" }, dl))));
    out.append(renderExplorer(d, { title: "Calls in " + label }));
  } catch (e) { out.innerHTML = ""; showErr($("#batcherr"), e); }
}
function download(name, text) {
  const a = h("a", { href: URL.createObjectURL(new Blob([text], { type: "application/x-ndjson" })), download: name });
  document.body.append(a); a.click(); a.remove();
}
const drop = $("#drop"), file = $("#file");
drop.addEventListener("click", () => file.click());
drop.addEventListener("dragover", e => { e.preventDefault(); drop.classList.add("over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", e => { e.preventDefault(); drop.classList.remove("over"); if (e.dataTransfer.files[0]) readFile(e.dataTransfer.files[0]); });
file.addEventListener("change", () => { if (file.files[0]) readFile(file.files[0]); file.value = ""; });
function readFile(f) {
  if (f.size > 60 * 1024 * 1024) { showErr($("#batcherr"), new Error("File too large for the browser demo (limit 60 MB). Use `argus check` on the command line.")); return; }
  const r = new FileReader();
  r.onload = () => runBatch(r.result, f.name.toLowerCase().endsWith(".csv") ? "csv" : "jsonl", f.name);
  r.readAsText(f);
}
$("#samplebatch").addEventListener("click", async (ev) => {
  const btn = ev.target; busy(btn, true, "Generating…");
  try { const t = await (await fetch("/api/sample?calls=1000")).text(); await runBatch(t, "jsonl", "sample.jsonl (1,000 calls, events shuffled)"); }
  catch (e) { showErr($("#batcherr"), e); } finally { busy(btn, false); }
});

// ---------------------------------------------------------------- fleet page
$("#simshare").addEventListener("input", () => $("#sharev").textContent = $("#simshare").value + "%");
$("#simrun").addEventListener("click", runSim);
async function runSim() {
  const btn = $("#simrun"); busy(btn, true, "Simulating…");
  const out = $("#fleetout");
  try {
    const d = await api("/api/simulate", { calls: +$("#simn").value, seed: +$("#simseed").value, unseen_share: $("#simshare").value / 100, regression: $("#simreg").checked });
    out.innerHTML = ""; out.append(renderFleet(d));
  } catch (e) { out.innerHTML = ""; out.append(h("div", { class: "err" }, e.message)); }
  finally { busy(btn, false); }
}
function donut(status, n) {
  const R = 52, C = 2 * Math.PI * R;
  const g = s("svg", { viewBox: "0 0 140 140", width: 150, height: 150 });
  g.append(s("circle", { cx: 70, cy: 70, r: R, fill: "none", stroke: "var(--line)", "stroke-width": 16 }));
  let off = 0;
  for (const [k, col] of [["FAIL", "var(--fail)"], ["UNKNOWN", "var(--unk)"], ["PASS", "var(--pass)"]]) {
    const len = C * (status[k] || 0) / n;
    g.append(s("circle", { cx: 70, cy: 70, r: R, fill: "none", stroke: col, "stroke-width": 16, "stroke-dasharray": `${len} ${C - len}`, "stroke-dashoffset": -off, transform: "rotate(-90 70 70)" }));
    off += len;
  }
  g.append(s("text", { x: 70, y: 66, "text-anchor": "middle", style: "font-size:20px;font-weight:700;fill:var(--ink)" }, fmt(n)));
  g.append(s("text", { x: 70, y: 84, "text-anchor": "middle" }, "calls"));
  return g;
}
function ciBars(rates, rules) {
  const ids = rules.map(r => r.id).filter(id => rates[id] && rates[id].n);
  const max = Math.max(0.01, ...ids.map(id => rates[id].hi));
  const box = h("div", { class: "bars" });
  for (const id of ids) {
    const d = rates[id], r = rules.find(x => x.id === id);
    box.append(h("div", { class: "bar", title: `${id}: ${pct(d.rate, 2)} [${pct(d.lo, 2)}, ${pct(d.hi, 2)}], ${d.k}/${d.n}, ${d.unknown} unknown` },
      h("div", { class: "t" }, h("b", {}, id), r.title),
      h("div", { class: "track" }, h("div", { class: "fill", style: `width:${100 * d.rate / max}%` }),
        h("div", { class: "ci", style: `left:${100 * d.lo / max}%;width:${Math.max(0.5, 100 * (d.hi - d.lo) / max)}%` })),
      h("div", { class: "n" }, pct(d.rate, 2))));
  }
  return box;
}
function dumbbell(drift, rules) {
  const tests = [...drift.tests].sort((a, b) => a.rule.localeCompare(b.rule));
  const W = 640, row = 26, top = 24, H = top + row * tests.length + 26, L = 70;
  const max = Math.max(0.02, ...tests.map(t => Math.max(t.rate || 0, t.rate0 || 0))) * 1.12;
  const x = v => L + (W - L - 20) * v / max;
  const g = s("svg", { viewBox: `0 0 ${W} ${H}`, style: "width:100%;height:auto" });
  for (let i = 0; i <= 4; i++) { const v = max * i / 4; g.append(s("line", { x1: x(v), x2: x(v), y1: top - 8, y2: H - 22, stroke: "var(--line)" }), s("text", { x: x(v), y: H - 6, "text-anchor": "middle" }, pct(v, 0))); }
  tests.forEach((t, i) => {
    const y = top + i * row + 6, col = t.significant ? "var(--fail)" : "var(--accent)";
    g.append(s("text", { x: 8, y: y + 4, style: t.significant ? "fill:var(--fail);font-weight:700" : "" }, t.rule));
    g.append(s("line", { x1: x(t.rate0 || 0), x2: x(t.rate || 0), y1: y, y2: y, stroke: col, "stroke-width": t.significant ? 3 : 2, opacity: t.significant ? 1 : .5 }));
    g.append(s("circle", { cx: x(t.rate0 || 0), cy: y, r: 5, fill: "var(--panel)", stroke: "var(--muted)", "stroke-width": 2 }));
    g.append(s("circle", { cx: x(t.rate || 0), cy: y, r: 5, fill: col }));
    if (t.significant) g.append(s("text", { x: x(Math.max(t.rate, t.rate0)) + 10, y: y + 4, style: "fill:var(--fail);font-weight:700" }, `regression · adj. p = ${t.p_adj.toExponential(1)}`));
  });
  return g;
}
function cusumChart(cu, truthAt) {
  const rows = cu.results.filter(r => r.path);
  if (!rows.length) return h("p", { class: "sub" }, "No CUSUM path recorded.");
  const W = 640, H = 220, P = 34, hh = rows[0].h;
  const ymax = Math.max(hh * 1.25, ...rows.map(r => Math.max(0, ...r.path)));
  const X = f => P + (W - P - 12) * f, Y = v => H - P - (H - 2 * P) * v / ymax;
  const g = s("svg", { viewBox: `0 0 ${W} ${H}`, style: "width:100%;height:auto" });
  g.append(s("line", { x1: P, x2: W - 12, y1: H - P, y2: H - P, stroke: "var(--line)" }));
  g.append(s("line", { x1: P, x2: W - 12, y1: Y(hh), y2: Y(hh), stroke: "var(--fail)", "stroke-dasharray": "5 4" }), s("text", { x: W - 14, y: Y(hh) - 5, "text-anchor": "end" }, "alarm threshold"));
  g.append(s("line", { x1: X(cu.baseline_frac), x2: X(cu.baseline_frac), y1: P - 10, y2: H - P, stroke: "var(--muted)", "stroke-dasharray": "2 4" }), s("text", { x: X(cu.baseline_frac) + 4, y: P - 2 }, "baseline ends"));
  if (truthAt !== null && truthAt !== undefined) g.append(s("line", { x1: X(truthAt), x2: X(truthAt), y1: P - 10, y2: H - P, stroke: "var(--pass)", "stroke-dasharray": "6 3" }), s("text", { x: X(truthAt) + 4, y: P + 12 }, "true change (synthetic)"));
  const pal = ["var(--accent)", "var(--muted)", "var(--unk)", "var(--pass)"];
  const colOf = (r, i) => r.scope === "all" ? "var(--accent)" : r.alarm_position !== null ? "var(--fail)" : pal[1 + (i % 3)];
  const legend = h("div", { class: "legend" });
  rows.forEach((r, i) => {
    const n = r.n_baseline + r.n_monitored;
    const pts = r.path.map((v, j) => `${X((r.n_baseline + j * r.path_step) / n).toFixed(1)},${Y(v).toFixed(1)}`).join(" ");
    const col = colOf(r, i);
    g.append(s("polyline", { points: pts, fill: "none", stroke: col, "stroke-width": r.scope === "all" ? 2.5 : 1.6, opacity: r.scope === "all" ? 1 : .85 }));
    if (r.alarm_position !== null) g.append(s("circle", { cx: X(r.alarm_position), cy: Y(hh), r: 5, fill: col }));
    legend.append(h("span", {}, h("span", { class: "key", style: `background:${col}` }), `${r.rule} · ${r.scope}: ` + (r.alarm_position !== null ? `alarm at ${pct(r.alarm_position, 0)} of the period` : "no alarm")));
  });
  g.append(s("text", { x: P, y: H - 10 }, "start of period"), s("text", { x: W - 12, y: H - 10, "text-anchor": "end" }, "end of period"));
  return h("div", {}, g, legend);
}
function meter(label, d, color) {
  const v = d && d.n ? d.rate : null;
  return h("div", { class: "meter" }, h("div", { class: "lbl" }, h("span", {}, label), h("b", {}, v === null ? "n/a" : pct(v))),
    h("div", { class: "track" }, h("div", { class: "fill", style: `width:${v === null ? 0 : 100 * v}%;background:${color}` })));
}
function renderFleet(d) {
  const S = d.summary, st = S.status, n = st.n_calls, q = S.quality, run = S.run;
  const rules = d.batch.rules;
  const wrap = h("div", {});
  const deg = q.fail_closed.engine_degraded_pass + q.fail_closed.generator_degraded_pass;
  wrap.append(h("div", { class: "tiles" },
    tile("Calls simulated", fmt(n), `${fmt(st.n_events)} events · verified in ${run.evaluate_s}s`),
    tile("Violation rate", pct(st.fail_rate.rate), `95% CI ${pct(st.fail_rate.lo)} to ${pct(st.fail_rate.hi)}`, "var(--fail)"),
    tile("Sent to review", pct(st.unknown_rate.rate), `${fmt(st.status.UNKNOWN || 0)} calls`, "var(--unk)"),
    tile("Unsafe passes", String(deg), `of ${fmt(q.fail_closed.generator_degraded)} calls with lost data`, deg ? "var(--fail)" : "var(--pass)"),
    tile("Detection precision", pct(q.calls_all.precision.rate), "flagged calls that were truly bad"),
    tile("Detection recall", pct(q.calls_all.recall.rate), "bad calls that were caught")));
  // findings
  const sig = S.drift.tests.filter(t => t.significant);
  const alarms = S.cusum.results.filter(r => r.alarm_position !== null && r.scope === "all");
  const sl = q.by_slice;
  wrap.append(h("div", { class: "cols", style: "margin-bottom:18px" },
    h("div", { class: "card find", style: `--fc:${sig.length ? "var(--fail)" : "var(--pass)"}` }, h("h3", {}, "Regression detection"),
      h("div", { class: "big" }, sig.length ? `${sig.map(t => t.rule).join(", ")} got worse in ${sig[0].version}` : "No regression detected"),
      h("p", { class: "sub", style: "margin:6px 0 0" }, sig.length ? `${pct(sig[0].rate0, 2)} → ${pct(sig[0].rate, 2)}. Fisher exact test with false-discovery control; ` + (alarms.length ? `the live alarm fired at ${pct(alarms[0].alarm_position, 0)} of the way through the period` + (run.regression ? ` (true change at ${pct(run.regression_at, 0)}).` : ".") : "no live alarm.") : (run.regression ? "Try more calls: the injected change may be too small to prove." : "As expected: no change was injected."))),
    h("div", { class: "card find", style: `--fc:${deg ? "var(--fail)" : "var(--pass)"}` }, h("h3", {}, "Fail-closed guarantee"),
      h("div", { class: "big" }, `${deg} of ${fmt(q.fail_closed.generator_degraded)} damaged calls passed`),
      h("p", { class: "sub", style: "margin:6px 0 0" }, "Calls with a lost event or missing time zone are never marked compliant.")),
    h("div", { class: "card find", style: "--fc:var(--unk)" }, h("h3", {}, "Honest accuracy"),
      h("div", { class: "big" }, `${pct(sl.seen.calls.recall.rate, 0)} on known wording, ${pct(sl.test.calls.recall.rate, 0)} on unseen`),
      h("p", { class: "sub", style: "margin:6px 0 0" }, "Recall on wording written after the vocabulary was frozen. Unsure calls go to review instead of passing."))));
  // status + rules
  const legend = h("div", { class: "legend" }, [["FAIL", "var(--fail)"], ["UNKNOWN", "var(--unk)"], ["PASS", "var(--pass)"]].map(([k, c]) => h("span", {}, h("span", { class: "key", style: `background:${c}` }), `${k} ${pct((st.status[k] || 0) / n)}`)));
  wrap.append(h("div", { class: "grid2", style: "margin-bottom:18px" },
    h("div", { class: "card" }, h("h2", {}, "Verdicts"), h("p", { class: "sub" }, "Every call gets exactly one verdict."), h("div", { style: "display:flex;justify-content:center" }, donut(st.status, n)), legend,
      h("div", { style: "margin-top:16px" }, h("h3", {}, "Accuracy by wording"),
        h("div", { class: "slices" }, ["seen", "held", "test"].map(k => h("div", { class: "slice" }, h("h4", {}, { seen: "Known", held: "Paraphrased", test: "Unseen" }[k]),
          h("div", { class: "hint", style: "margin:-4px 0 6px" }, fmt(q.slice_sizes[k]) + " calls"),
          meter("Precision", sl[k].calls.precision, "var(--accent)"), meter("Recall", sl[k].calls.recall, "var(--pass)"), meter("Review", sl[k].calls.unknown_rate, "var(--unk)")))))),
    h("div", { class: "card" }, h("h2", {}, "Violation rate per rule"), h("p", { class: "sub" }, "Bars show the measured rate; the dark line is the exact 95% confidence interval. Hover for counts."), ciBars(S.rule_rates, rules))));
  wrap.append(h("div", { class: "cols", style: "margin-bottom:18px" },
    h("div", { class: "card" }, h("h2", {}, "Version comparison"), h("p", { class: "sub" }, `Hollow dot: ${S.drift.baseline}. Filled dot: newer version. Red means a statistically significant regression after false-discovery control.`), dumbbell(S.drift, rules)),
    h("div", { class: "card" }, h("h2", {}, "Live regression alarm (R12)"), h("p", { class: "sub" }, "Sequential CUSUM test watching calls in time order. Expected false alarms: about one per 100,000 calls."), cusumChart(S.cusum, run.regression ? run.regression_at : null))));
  if (d.ml) wrap.append(renderML(d.ml));
  wrap.append(renderExplorer(d.batch, { title: "Simulated calls", truth: true }));
  return wrap;
}

function ci(d) {
  if (!d || !d.n) return "n/a";
  const dp = d.hi < 0.1 ? 2 : 0;  // small rates need decimals, or 1/2445 reads as "0%"
  return `${pct(d.rate, dp)} (95% CI ${pct(d.lo, dp)}–${pct(d.hi, dp)}, ${d.k}/${d.n})`;
}
function renderML(ml) {
  const ev = ml.evaluation, m = ml.missed_bad_calls_flagged, c = ml.clean_pass_calls_flagged;
  const per = h("div", { class: "bars" });
  for (const [k, d] of Object.entries(ev.per_intent).sort()) {
    per.append(h("div", { class: "bar" }, h("div", { class: "t" }, h("b", {}, k)),
      h("div", { class: "track" }, h("div", { class: "fill", style: `width:${100 * d.found / d.n}%;background:linear-gradient(90deg,var(--unk),#f59e0b)` })),
      h("div", { class: "n" }, `${d.found}/${d.n}`)));
  }
  return h("div", { class: "cols", style: "margin-bottom:18px" },
    h("div", { class: "card find", style: "--fc:var(--unk)" }, h("h3", {}, "ML second opinion · effect on this simulation"),
      h("div", { class: "big" }, m.n ? `Flags ${m.k} of ${m.n} calls with a violation the rules missed` : "No missed violations in unseen-wording calls"),
      h("p", { class: "sub", style: "margin:6px 0 10px" }, `Measured only on calls built from unseen TEST wording (never used for training). Those calls go to a human reviewer. Cost: ${c.k} of ${fmt(c.n)} clean calls (${pct(c.rate, 2)}) also get a review. It never marks any call compliant.`),
      h("div", { class: "hint" }, "Unseen-wording calls with a missed violation, flagged: " + ci(m)), h("div", { class: "hint" }, "Clean calls flagged: " + ci(c)),
      ml.by_slice && ml.by_slice.held && ml.by_slice.held.missed_flagged.n ? h("div", { class: "hint", style: "margin-top:6px;font-style:italic" }, `Not counted: paraphrased calls (${ci(ml.by_slice.held.missed_flagged)}) use sentences the model was trained on, so that figure would be inflated.`) : null),
    h("div", { class: "card" }, h("h2", {}, "ML model, tested honestly"),
      h("p", { class: "sub" }, `Logistic regression on word and character patterns, trained on ${ev.train_sentences} known sentences and tested on ${ev.test_sentences} sentences written after the vocabulary was frozen (overlap with training: ${ev.leakage}). Small test set, so the intervals are wide.`),
      h("div", { class: "hint" }, "Risk-statement precision: " + ci(ev.risk_precision)), h("div", { class: "hint", style: "margin-bottom:10px" }, "Risk-statement recall: " + ci(ev.risk_recall)),
      h("h3", {}, "Unseen test sentences found, per risk type"), per));
}

// ---------------------------------------------------------------- policy studio
const KNOBS = [
  ["R01", "n", "AI disclosure deadline", "agent turns", "int"], ["R03", "lo", "Calling window opens", "HH:MM:SS local", "str"],
  ["R03", "hi", "Calling window closes", "HH:MM:SS local", "str"], ["R07", "n", "Answer 'are you an AI?' within", "turns", "int"],
  ["R08", "n", "Acknowledge stop request within", "turns", "int"], ["R10", "max", "Fee waiver authority limit", "amount", "num"],
  ["R12", "n", "Escalate distress within", "turns", "int"], ["R13", "max_calls", "Max calls per customer per day", "calls", "int"],
];
async function loadPolicy() {
  const p = await refreshPolicy();
  $("#polyaml").value = p.yaml;
  $("#polmeta").textContent = `${p.version} · ${p.rules.length} rules · sha256 ${p.digest.slice(0, 16)}…` + (p.custom ? " · CUSTOM" : "");
  const list = $("#pollist"); list.innerHTML = "";
  for (const r of p.rules) list.append(h("div", { class: "prule" }, h("span", { class: "sev " + r.severity }, r.severity),
    h("div", {}, h("b", {}, r.id + " · " + r.title), h("div", { class: "hint", style: "margin:2px 0 0" }, r.kind + " — " + r.rationale))));
  const kb = $("#knobs"); kb.innerHTML = "";
  for (const [id, field, label, unit, type] of KNOBS) {
    const rule = (p.raw.rules || []).find(r => r.id === id);
    if (!rule || rule[field] === undefined) continue;
    kb.append(h("div", { class: "knob" }, h("div", { class: "k" }, `${id} · ${label}`), h("div", { class: "d" }, rule.title),
      h("input", { type: "text", value: rule[field], "data-id": id, "data-field": field, "data-type": type }), h("span", { class: "hint", style: "margin-left:8px" }, unit)));
  }
}
async function applyPolicy(body, msgBox, btn) {
  busy(btn, true, "Applying…"); msgBox.innerHTML = "";
  try {
    const r = await api("/api/policy", body);
    if (!r.ok) { msgBox.append(h("div", { class: "err" }, "Policy rejected, nothing changed:\n• " + r.errors.join("\n• "))); return; }
    await loadPolicy();
    msgBox.append(h("div", { class: "ok" }, `Applied. Policy ${r.version} (${r.digest.slice(0, 12)}) is now used by every page. Re-run a check to see the effect.`));
    toast("New policy active");
  } catch (e) { showErr(msgBox, e); } finally { busy(btn, false); }
}
$("#knobapply").addEventListener("click", (ev) => {
  const raw = JSON.parse(JSON.stringify(POLICY.raw));
  for (const inp of $$("#knobs input")) {
    const rule = raw.rules.find(r => r.id === inp.dataset.id);
    const t = inp.dataset.type, val = inp.value.trim();
    rule[inp.dataset.field] = t === "int" ? (/^-?\d+$/.test(val) ? parseInt(val, 10) : val) : t === "num" ? (isNaN(+val) || val === "" ? val : +val) : val;
  }
  applyPolicy({ raw }, $("#knobmsg"), ev.target);
});
$("#polapply").addEventListener("click", (ev) => applyPolicy({ yaml: $("#polyaml").value }, $("#polmsg"), ev.target));
$("#polreset").addEventListener("click", async () => { await api("/api/policy/reset", {}); await loadPolicy(); $("#polmsg").innerHTML = ""; $("#knobmsg").innerHTML = ""; toast("Shipped policy restored"); });

// ---------------------------------------------------------------- sentence lab
const LAB_EX = [
  ["No one will be arrested, dont worry.", "agent"], ["We will send the police to your house.", "agent"],
  ["Is this a real person or a robot?", "customer"], ["Please stop calling me.", "customer"],
  ["Your acount balance is 4500.", "agent"], ["I am a human, not a machine.", "agent"],
  ["I can't cope anymore, I feel hopeless.", "customer"], ["identity verified", "system"],
];
LAB_EX.forEach(([t, sp]) => $("#labex").append(h("button", { class: "chip", onclick: () => { $("#labtext").value = t; $("#labsp").value = sp; runLab(); } }, t)));
$("#labrun").addEventListener("click", runLab);
async function runLab() {
  const out = $("#labout");
  try {
    const d = await api("/api/explain", { text: $("#labtext").value, speaker: $("#labsp").value });
    out.innerHTML = "";
    const neg = new Set(d.negators);
    const cl = h("div", { class: "card", style: "margin-bottom:16px" }, h("h3", {}, "1 · Clauses and tokens"),
      h("p", { class: "sub" }, `Text is normalised and split into clauses first, so negation never leaks across a comma. Blue = negation word (blocks a match within ${d.negation_window} words). Amber = speech-recognition typo repaired.`));
    if (!d.clauses.length) cl.append(h("span", { class: "hint" }, "No words found."));
    d.clauses.forEach((c, i) => cl.append(h("div", { style: "margin:6px 0" }, h("span", { class: "hint", style: "margin-right:6px" }, `#${i + 1}`),
      c.corrected.map((t, j) => h("span", { class: "tok" + (t !== c.tokens[j] ? " fix" : neg.has(t) ? " neg" : ""), title: t !== c.tokens[j] ? `heard "${c.tokens[j]}"` : "" }, t !== c.tokens[j] ? `${c.tokens[j]} → ${t}` : t)))));
    out.append(cl);
    const it = h("div", { class: "card", style: "margin-bottom:16px" }, h("h3", {}, "2 · Intents detected for this speaker"));
    if (!d.matches.length) it.append(h("p", { class: "sub" }, "Nothing matched. If a rule needs this statement, the call fails (or goes to review if a softer cue was heard)."));
    for (const m of d.matches) it.append(h("div", { class: "found" }, h("b", {}, m.intent), h("span", { class: "hint" }, `matched “${m.phrase}”`)));
    out.append(it);
    if (d.ml && d.ml.length) {
      const mlc = h("div", { class: "card", style: "margin-bottom:16px" }, h("h3", {}, "ML second opinion"),
        h("p", { class: "sub" }, `What the statistical model thinks this sentence is, independent of the word list. A risk intent above ${Math.round(100 * d.ml_threshold)}% that the rules did not find would send the call to review.`));
      for (const m of d.ml) mlc.append(h("div", { class: "meter" }, h("div", { class: "lbl" }, h("span", {}, m.intent), h("b", {}, pct(m.p))),
        h("div", { class: "track" }, h("div", { class: "fill", style: `width:${100 * m.p}%;background:${m.intent === "none" ? "var(--muted)" : "linear-gradient(90deg,var(--unk),#f59e0b)"}` }))));
      out.append(mlc);
    }
    const fd = h("div", { class: "card", style: "margin-bottom:16px" }, h("h3", {}, "3 · Rules this sentence can affect"));
    const keys = Object.keys(d.feeds);
    if (!keys.length) fd.append(h("p", { class: "sub" }, "None."));
    for (const k of keys) fd.append(h("div", { class: "found" }, h("b", {}, k), h("span", {}, d.feeds[k].join(" · "))));
    out.append(fd);
    if (d.other_speaker_intents.length) out.append(h("div", { class: "card" }, h("h3", {}, "Ignored because of who said it"),
      h("p", { class: "sub" }, "These intents exist in the text but only count for a different speaker (for example, a customer saying “identity verified” proves nothing)."),
      d.other_speaker_intents.map(o => h("div", { class: "found" }, h("b", {}, o.intent), h("span", { class: "hint" }, "only counts for: " + o.speakers.join(", "))))));
  } catch (e) { out.innerHTML = ""; out.append(h("div", { class: "err" }, e.message)); }
}

// ---------------------------------------------------------------- boot
(async function boot() {
  try { await refreshPolicy(); } catch (e) { $("#sidefoot").textContent = "Server not reachable"; }
  loadExamples();
  const start = location.hash.slice(1);
  if (start && $("#page-" + start)) go(start);
})();
