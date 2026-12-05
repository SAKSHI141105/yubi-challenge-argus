"use strict";
/* Argus Studio front end. No framework and no external assets, so it works offline. */

// ================================================================ helpers
const $ = (q, r = document) => r.querySelector(q);
const $$ = (q, r = document) => [...r.querySelectorAll(q)];
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style") el.style.cssText = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "html") el.innerHTML = v; // static, trusted markup only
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
function icon(d, cls) { return s("svg", { viewBox: "0 0 24 24", class: cls || "" }, d.split("|").map(p => s("path", { d: p }))); }
const I = {
  PASS: "M5 12.5l4.5 4.5L19 7", FAIL: "M7 7l10 10|M17 7L7 17", UNKNOWN: "M9.5 9a2.5 2.5 0 015 .5c0 1.5-2.5 2-2.5 3.5|M12 17h.01",
  play: "M7 5l12 7-12 7z", lock: "M6 11h12v9H6z|M8.5 11V8a3.5 3.5 0 017 0v3", arrow: "M5 12h14|M13 6l6 6-6 6",
  link: "M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1|M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1",
  broken: "M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7|M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7|M4 4l16 16",
  print: "M7 9V4h10v5|M7 17H5a1 1 0 01-1-1v-5a2 2 0 012-2h12a2 2 0 012 2v5a1 1 0 01-1 1h-2|M7 14h10v6H7z",
  download: "M12 4v11|M7 10l5 5 5-5|M5 20h14", copy: "M9 9h10v11H9z|M5 15V4h10",
  sun: "M12 4V2|M12 22v-2|M4 12H2|M22 12h-2|M5.6 5.6L4.2 4.2|M19.8 19.8l-1.4-1.4|M5.6 18.4l-1.4 1.4|M19.8 4.2l-1.4 1.4|M16 12a4 4 0 11-8 0 4 4 0 018 0z",
  moon: "M20 14.5A8 8 0 019.5 4 8 8 0 1020 14.5z",
};
const pct = (x, d = 1) => (x === null || x === undefined || isNaN(x)) ? "n/a" : (100 * x).toFixed(d) + "%";
const fmt = (n) => Number(n).toLocaleString("en-US");
const short = (hx, n = 10) => hx ? hx.slice(0, n) + "…" : "";
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.add("on"); clearTimeout(t._t); t._t = setTimeout(() => t.classList.remove("on"), 2400); }
async function api(path, body) {
  const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  let data;
  try { data = await r.json(); } catch { throw new Error(`server returned ${r.status}`); }
  if (!r.ok) throw new Error(data.error || `server returned ${r.status}`);
  return data;
}
function busy(btn, on, label) {
  if (!btn) return;
  if (on) { btn._label = btn.innerHTML; btn.disabled = true; btn.innerHTML = ""; btn.append(h("span", { class: "spinner" }), label || "Working…"); }
  else { btn.disabled = false; if (btn._label !== undefined) btn.innerHTML = btn._label; }
}
function showErr(box, e) { box.innerHTML = ""; if (e) box.append(h("div", { class: "err" }, e.message || String(e))); }
function download(name, text, type = "application/x-ndjson") {
  const a = h("a", { href: URL.createObjectURL(new Blob([text], { type })), download: name });
  document.body.append(a); a.click(); a.remove();
}
const STATUS_TEXT = {
  PASS: ["Compliant", "Every rule was positively checked and passed on a complete call."],
  FAIL: ["Violation found", ""],
  UNKNOWN: ["Needs human review", "Compliance could not be proven (missing data or an unsure match), so the call is not passed."],
};
const STATUS_SHORT = { PASS: "Compliant", FAIL: "Violation", UNKNOWN: "Needs review" };
const FLAG_TEXT = {
  seq_gap: "events missing from the sequence", conflict: "two different versions of the same event",
  rejected_events: "malformed lines in the input", buffer_overflow: "too many out-of-order events",
  empty_call: "no events at all", meta_conflict: "contradictory call metadata",
  count_mismatch: "event count disagrees with the phone system",
  unsupported_language: "the call contains a language Argus cannot read",
};

// ================================================================ theme
function setThemeIcon() {
  const dark = document.documentElement.dataset.theme === "dark" || (!document.documentElement.dataset.theme && matchMedia("(prefers-color-scheme: dark)").matches);
  const b = $("#theme"); b.innerHTML = ""; b.append(icon(dark ? I.sun : I.moon));
  return dark;
}
function toggleTheme() {
  const dark = setThemeIcon();
  document.documentElement.dataset.theme = dark ? "light" : "dark";
  try { localStorage.setItem("argus-theme", document.documentElement.dataset.theme); } catch { }
  setThemeIcon();
}
$("#theme").addEventListener("click", toggleTheme);
setThemeIcon();

// ================================================================ navigation
const PAGES = { overview: "Overview", review: "Review queue", live: "Live monitor", check: "Call inspector", batch: "Batch audit", fleet: "Analytics",
  policy: "Policies", proofs: "Audit & proofs", lab: "Sentence lab", how: "Documentation" };
function go(page) {
  if (!PAGES[page]) page = "overview";
  $$("#nav button").forEach(b => b.classList.toggle("on", b.dataset.page === page));
  $$(".page").forEach(p => p.classList.toggle("on", p.id === "page-" + page));
  $("#crumb").textContent = PAGES[page];
  document.title = `${PAGES[page]} · Argus Studio`;
  if (location.hash.slice(1) !== page) history.replaceState(null, "", "#" + page);
  if (page === "policy") loadPolicy();
  if (page === "overview") loadOverview();
  if (page === "live") initLive();
  if (page === "review") initReview();
  if (page === "proofs") initProofs();
  if (page === "fleet" && LAST_SIM && !$("#fleetout .tiles")) { $("#fleetout").innerHTML = ""; $("#fleetout").append(renderFleet(LAST_SIM)); }
  window.scrollTo(0, 0);
}
$$("#nav button").forEach(b => b.addEventListener("click", () => go(b.dataset.page)));
window.addEventListener("hashchange", () => { const p = location.hash.slice(1); if (p && PAGES[p] && !$("#page-" + p).classList.contains("on")) go(p); });

let POLICY = null;
function renderSideFoot() {
  const f = $("#sidefoot"); f.innerHTML = "";
  if (!POLICY) return;
  f.append(h("div", { class: "row1" }, h("span", { class: "ok-dot" }), h("span", {}, "Engine online")),
    h("div", {}, "Policy ", h("b", { class: POLICY.custom ? "custom" : "" }, (POLICY.custom ? "custom · " : "") + POLICY.version)),
    h("div", { class: "mono", style: "font-size:11px" }, `${POLICY.rules.length} rules · ${POLICY.digest.slice(0, 12)}`));
}
async function refreshPolicy() { POLICY = await api("/api/policy"); renderSideFoot(); markHosted(); return POLICY; }
// A shared public demo must not claim to be private: say what it is, and warn about uploads.
function markHosted() {
  if (!POLICY || !POLICY.hosted || markHosted.done) return;
  markHosted.done = true;
  const pill = $(".env");
  if (pill) { pill.lastChild.textContent = "Public demo \u00b7 synthetic data only"; pill.title = "Shared public demo. Do not upload real call data. Uploads are processed in server memory and are not stored. The policy is read-only here."; }
  const hint = $("#page-batch .hint"); if (hint) hint.textContent = "Public demo: use synthetic data only. Files are processed in server memory and are not stored.";
}
const sevOf = (id) => (POLICY && (POLICY.rules.find(r => r.id === id) || {}).severity) || "medium";

// ================================================================ call rendering (inspector + drawer)
let LAST_CHECK = null;
function verdictBanner(res) {
  const v = res.verdict, st = v.status, nViol = v.violations.length;
  const [title, sub] = STATUS_TEXT[st];
  return h("div", { class: "verdict v-" + st },
    h("div", { class: "ic" }, icon(I[st])),
    h("div", {}, h("h2", {}, title), h("p", {}, st === "FAIL" ? `${nViol} violation${nViol > 1 ? "s" : ""} across ${new Set(v.violations.map(x => x.rule_id)).size} rule${new Set(v.violations.map(x => x.rule_id)).size > 1 ? "s" : ""}.` : sub)),
    h("div", { class: "meta" }, h("span", { class: "mono" }, res.call_id), res.elapsed_ms !== undefined ? h("span", {}, `verified in ${res.elapsed_ms} ms`) : null,
      res.policy ? h("span", {}, "policy " + res.policy.version + (res.policy.custom ? " (custom)" : "")) : null));
}
function receiptCard(rc) {
  if (!rc) return null;
  const rows = [["Call", rc.call_id], ["Verdict", rc.status + (rc.violated.length ? " · " + rc.violated.join(", ") : "")],
    ["Transcript SHA-256", short(rc.transcript_sha256, 24)], ["Policy SHA-256", short(rc.policy_sha256, 24)],
    ["Verdict SHA-256", short(rc.verdict_sha256, 24)], ["Seal (" + rc.alg + ")", short(rc.mac, 24)]];
  return h("div", { class: "card", style: "margin-top:16px" },
    h("div", { class: "card-h" }, h("h2", {}, "Verdict receipt"), h("span", { class: "seal" }, icon(I.lock), "Sealed")),
    h("p", { class: "sub" }, "Ties this verdict to the exact transcript and policy. Any later change to either, or to the verdict, breaks the seal."),
    h("dl", { class: "receipt" }, rows.map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
    h("div", { class: "actions" },
      h("button", { class: "btn sm", onclick: () => { navigator.clipboard && navigator.clipboard.writeText(JSON.stringify(rc, null, 2)); toast("Receipt copied"); } }, icon(I.copy), "Copy JSON"),
      h("button", { class: "btn sm", onclick: () => { closeDrawer(); go("proofs"); } }, "Verify in Audit & proofs")));
}
function renderCall(res, opts = {}) {
  const v = res.verdict;
  const wrap = h("div", {});
  wrap.append(verdictBanner(res));
  if (!opts.drawer) wrap.append(h("div", { class: "res-actions" },
    h("button", { class: "btn sm", onclick: () => replayInspector() }, icon(I.play), "Replay call"),
    h("button", { class: "btn sm", onclick: () => window.print() }, icon(I.print), "Export PDF")));
  if (res.ml && res.ml.recommend_review) {
    wrap.append(h("div", { class: "card find", style: "--fc:var(--unk);margin-bottom:16px" }, h("div", { class: "card-h" }, h("h2", {}, "Second opinion: review recommended"), h("span", { class: "badge warn" }, "ML")),
      h("p", { class: "sub", style: "margin:0" }, `The rules found no violation, but the ML model thinks ${res.ml.flags.length} line${res.ml.flags.length > 1 ? "s" : ""} may contain a risk statement in wording the vocabulary does not cover. It can add a review; it can never remove one.`)));
  }
  if (v.integrity.length) {
    wrap.append(h("div", { class: "card", style: "margin-bottom:16px" }, h("h3", {}, "Data integrity problems · the call cannot pass"),
      h("div", { class: "flags" }, v.integrity.map(f => h("span", { class: "flag", title: f }, FLAG_TEXT[f] || f)))));
  }
  if (opts.truth) {
    const got = new Set(v.violations.map(x => x.rule_id)), want = new Set(opts.truth);
    const same = got.size === want.size && [...got].every(x => want.has(x));
    wrap.append(h("div", { class: same ? "ok" : "err", style: "margin:0 0 16px" },
      `Ground truth from the generator: ${want.size ? [...want].join(", ") : "no violations"}. ` + (same ? "Argus agrees." : `Argus found: ${got.size ? [...got].join(", ") : "none"}.`)));
  }
  const failed = res.rules.filter(r => r.status === "FAIL"), unsure = res.rules.filter(r => r.status === "UNKNOWN"), passed = res.rules.filter(r => r.status === "PASS");
  const ruleCard = h("div", { class: "card callwide" },
    h("div", { class: "card-h" }, h("h2", {}, "Rules"), h("span", { class: "hint", style: "margin:0" }, `${failed.length} broken · ${unsure.length} unresolved · ${passed.length} passed`)));
  if (failed.length) {
    const g = h("div", { class: "rules", style: "margin-bottom:10px" });
    for (const r of failed) g.append(h("div", { class: "rule FAIL" }, h("div", { class: "dot" }, "!"),
      h("div", {}, h("b", {}, `${r.id} · ${r.title}`), r.violations.map(x => h("span", {}, (x.seq >= 0 ? `Line ${x.seq + 1}: ` : "") + x.evidence)))));
    ruleCard.append(g);
  }
  if (unsure.length) {
    ruleCard.append(h("p", { class: "hint", style: "margin:2px 0 6px" }, v.integrity.length ? "Could not be decided because the call data is damaged:" : "Could not be decided (unsure match or missing data), so a person should look:"));
    ruleCard.append(h("div", { class: "flags", style: "margin:0 0 10px" }, unsure.map(r => h("span", { class: "flag", title: r.title }, `${r.id} ${r.title}`))));
  }
  if (passed.length) {
    ruleCard.append(h("p", { class: "hint", style: "margin:2px 0 6px" }, "Passed"));
    ruleCard.append(h("div", { class: "flags" }, passed.map(r => h("span", { class: "pill PASS", title: r.title }, r.id))));
  }
  wrap.append(ruleCard);
  const bad = {};
  for (const x of v.violations) (bad[x.seq] = bad[x.seq] || []).push(x);
  if (bad[-1]) wrap.append(h("div", { class: "err", style: "margin:0 0 16px" }, bad[-1].map(x => `${x.rule_id}: ${x.evidence}`).join("\n")));
  const tx = h("div", { class: "tx" });
  for (const e of res.events) tx.append(bubble(e, bad[e.seq]));
  wrap.append(h("div", { class: "card" }, h("div", { class: "card-h" }, h("h2", {}, "Transcript"), h("span", { class: "hint", style: "margin:0" }, `${res.events.length} turns`)), tx));
  if (res.ml && res.ml.flags && res.ml.flags.length) {
    wrap.append(h("div", { class: "card", style: "margin-top:16px" }, h("div", { class: "card-h" }, h("h2", {}, "ML second opinion"), h("span", { class: "badge warn" }, "review only")),
      h("p", { class: "sub" }, "A text classifier looked for rule-related statements the vocabulary may have missed. It can only send a call to review, never mark it compliant."),
      h("div", {}, res.ml.flags.map(f => h("div", { class: "found" }, h("span", {}, `“${f.text}”`), h("span", { class: "ml" }, `${f.intent} ${Math.round(100 * f.p)}%`))))));
  }
  wrap.append(receiptCard(res.receipt));
  return wrap;
}
function bubble(e, isBad) {
  const sp = e.speaker || "system";
  const msg = h("div", { class: `msg ${sp}${isBad ? " bad" : ""}` });
  msg.append(h("div", { class: "who" }, (e.tool ? "Agent · tool call" : sp[0].toUpperCase() + sp.slice(1)) + (e.local ? " · " + e.local : "")));
  if (e.tool) msg.append(h("div", { class: "bubble tool" }, `${e.tool}(${e.args ? JSON.stringify(e.args) : ""})`));
  else msg.append(h("div", { class: "bubble" }, e.text || "(silence)"));
  const tags = [];
  for (const i of e.intents || []) tags.push(h("span", { class: "intent" }, i));
  for (const m of e.ml || []) tags.push(h("span", { class: "ml", title: "ML second opinion (review only)" }, `ML: ${m.intent} ${Math.round(100 * m.p)}%`));
  if (tags.length) msg.append(h("div", { class: "intents" }, tags));
  if (isBad) msg.append(h("div", { class: "why" }, isBad.map(x => [h("span", { class: "tag" }, x.rule_id), x.evidence.replace(/: '.*$/s, "")])));
  return msg;
}
function openDrawer(content) {
  const p = $("#drawerpanel"); p.innerHTML = "";
  p.append(h("button", { class: "btn sm x", onclick: closeDrawer }, "Close"), content);
  $("#drawer").classList.add("on");
}
function closeDrawer() { $("#drawer").classList.remove("on"); }
$("#drawer").addEventListener("click", e => { if (e.target.id === "drawer") closeDrawer(); });

// ================================================================ call inspector
let EXAMPLES = [];
let EXAMPLES_READY = null;
function loadExamples() {
  if (EXAMPLES_READY) return EXAMPLES_READY;
  EXAMPLES_READY = (async () => {
    const box = $("#examples");
    try {
      EXAMPLES = await api("/api/examples");
      box.innerHTML = "";
      EXAMPLES.forEach((ex, i) => box.append(h("button", { class: "chip", title: ex.why, onclick: (ev) => useExample(i, ev.target) }, ex.title)));
      box.append(h("button", { class: "chip", onclick: (ev) => { $$("#examples .chip").forEach(c => c.classList.remove("on")); ev.target.classList.add("on"); $("#tx").value = ""; $("#tx").focus(); } }, "Blank"));
      useExample(0, box.firstChild, false);
    } catch (e) { box.innerHTML = ""; box.append(h("span", { class: "hint" }, "Could not load examples: " + e.message)); }
    return EXAMPLES;
  })();
  return EXAMPLES_READY;
}
function exampleBody(ex) {
  return { transcript: ex.transcript, tz: ex.tz, start_local: ex.start_local, customer_id: ex.customer_id || "", agent_version: ex.agent_version || "", dnc: ex.dnc, expected_events: ex.expected_events ?? "" };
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
function inspectorBody() {
  return { transcript: $("#tx").value, tz: $("#tz").value, start_local: $("#start").value, agent_version: $("#ver").value.trim(),
    customer_id: $("#cust").value.trim(), dnc: $("#dnc").checked, expected_events: $("#expected").value.trim() };
}
async function verify() {
  const btn = $("#verify"); busy(btn, true, "Verifying…"); showErr($("#checkerr"));
  try {
    const res = await api("/api/check", inspectorBody());
    LAST_CHECK = { res, transcript: $("#tx").value };
    const out = $("#result"); out.innerHTML = ""; out.append(renderCall(res));
    fillReceipt();
    if (window.innerWidth < 1100) out.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (e) { showErr($("#checkerr"), e); }
  finally { busy(btn, false); }
}
function replayInspector() {
  LIVE_CUSTOM = { body: inspectorBody(), title: "Call from inspector" };
  go("live");
  initLive().then(() => { $("#livesrc").value = "custom"; showWhy(); startLive(); });
}
$("#verify").addEventListener("click", verify);
$("#toLive").addEventListener("click", replayInspector);
$("#tx").addEventListener("keydown", e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) verify(); });

// ================================================================ explorer (batch + analytics)
function renderExplorer(data, opts = {}) {
  const wrap = h("div", { class: "card" });
  const rows = data.rows;
  let filter = opts.filter || "ALL", q = "", page = 0;
  const PER = 50;
  const search = h("input", { type: "text", placeholder: "Search call, customer or rule (e.g. R08)" });
  const chips = h("div", { class: "actions" });
  const info = h("span", { class: "hint", style: "margin:0 0 0 auto" });
  const tbody = h("tbody");
  const pager = h("div", { class: "actions", style: "margin-top:10px;justify-content:flex-end" });
  for (const f of ["ALL", "FAIL", "UNKNOWN", "PASS"]) {
    const n = f === "ALL" ? rows.length : rows.filter(r => r.status === f).length;
    chips.append(h("button", { class: "chip" + (f === filter ? " on" : ""), onclick: (ev) => { filter = f; page = 0; $$(".chip", chips).forEach(c => c.classList.remove("on")); ev.target.classList.add("on"); draw(); } }, `${f === "ALL" ? "All" : STATUS_SHORT[f]} · ${fmt(n)}`));
  }
  search.addEventListener("input", () => { q = search.value.trim().toLowerCase(); page = 0; draw(); });
  const head = ["Call", "Verdict", "Rules broken", "Integrity", "Version", "Turns"].concat(opts.truth ? ["Ground truth"] : []);
  function draw() {
    const list = rows.filter(r => (filter === "ALL" || r.status === filter) &&
      (!q || r.call_id.toLowerCase().includes(q) || r.rules.some(x => x.toLowerCase() === q) || (r.customer_id || "").toLowerCase().includes(q)));
    const pages = Math.max(1, Math.ceil(list.length / PER)); page = Math.min(page, pages - 1);
    tbody.innerHTML = "";
    for (const r of list.slice(page * PER, page * PER + PER)) {
      const tr = h("tr", { class: "click", onclick: () => openBatchCall(data.batch, r.call_id, opts.truth ? r.truth : null) },
        h("td", { class: "mono" }, r.call_id), h("td", {}, h("span", { class: "pill " + r.status }, STATUS_SHORT[r.status])),
        h("td", {}, r.rules.length ? r.rules.map(x => h("span", { class: "rtag" }, x)) : h("span", { class: "muted" }, "—")),
        h("td", {}, r.integrity.length ? r.integrity.map(f => h("span", { class: "flag", style: "font-size:10.5px" }, f)) : ""),
        h("td", {}, r.agent_version || ""), h("td", { class: "num-t" }, r.n_events));
      if (opts.truth) tr.append(h("td", {}, r.truth.length ? r.truth.map(x => h("span", { class: "rtag" }, x)) : h("span", { class: "muted" }, "clean")));
      tbody.append(tr);
    }
    if (!list.length) tbody.append(h("tr", {}, h("td", { colspan: head.length, class: "muted", style: "text-align:center;padding:24px" }, "No calls match.")));
    info.textContent = `${fmt(list.length)} calls`;
    pager.innerHTML = "";
    pager.append(h("span", { class: "hint", style: "margin:0" }, `Page ${page + 1} of ${pages}`),
      h("button", { class: "btn sm", disabled: page === 0 ? "" : null, onclick: () => { page--; draw(); } }, "Previous"),
      h("button", { class: "btn sm", disabled: page >= pages - 1 ? "" : null, onclick: () => { page++; draw(); } }, "Next"));
  }
  wrap.append(h("div", { class: "card-h" }, h("h2", {}, opts.title || "Calls"), h("span", { class: "hint", style: "margin:0" }, "Select a row to open the evidence")),
    h("div", { class: "toolbar" }, search, chips, info),
    h("div", { class: "tablewrap" }, h("table", {}, h("thead", {}, h("tr", {}, head.map(x => h("th", {}, x)))), tbody)), pager);
  draw();
  return wrap;
}
async function openBatchCall(bid, cid, truth) {
  try { const res = await api(`/api/batch/${bid}/call/${encodeURIComponent(cid)}`); openDrawer(renderCall(res, { truth, drawer: true })); }
  catch (e) { toast(e.message); }
}
function ruleBars(perRule, rules, total) {
  const max = Math.max(1e-9, ...Object.values(perRule).map(x => x / total));
  const box = h("div", { class: "bars" });
  for (const r of rules) {
    const k = perRule[r.id] || 0, rate = k / total;
    box.append(h("div", { class: "bar" }, h("div", { class: "t", title: r.title }, h("b", {}, r.id), r.title),
      h("div", { class: "track" }, h("div", { class: "fill red", style: `width:${100 * rate / max}%` })),
      h("div", { class: "n" }, pct(rate))));
  }
  return box;
}
function tile(label, value, sub, color) {
  return h("div", { class: "tile", style: color ? `--tc:${color}` : "" }, h("div", { class: "l" }, h("i"), label), h("div", { class: "v" }, value), sub ? h("div", { class: "s" }, sub) : null);
}

// ================================================================ batch audit
let LAST_BATCH = null;
async function runBatch(text, fmtName, label) {
  const out = $("#batchout"); showErr($("#batcherr"));
  out.innerHTML = ""; out.append(h("div", { class: "card empty", style: "min-height:200px" }, h("span", { class: "spinner" }), `Verifying ${label}…`));
  try {
    const d = await api("/api/batch", { text, format: fmtName });
    LAST_BATCH = { id: d.batch, head: d.audit_head, label };
    out.innerHTML = "";
    const n = d.rows.length;
    out.append(h("div", { class: "tiles" },
      tile("Calls verified", fmt(n), `in ${d.elapsed_s}s · ${fmt(Math.round(n / Math.max(d.elapsed_s, 1e-3)))} calls/s`),
      tile("Violations", fmt(d.counts.FAIL), pct(d.counts.FAIL / n) + " of calls", "var(--fail)"),
      tile("Needs review", fmt(d.counts.UNKNOWN), pct(d.counts.UNKNOWN / n) + " of calls", "var(--unk)"),
      tile("Compliant", fmt(d.counts.PASS), pct(d.counts.PASS / n) + " of calls", "var(--pass)"),
      tile("Rejected lines", fmt(d.rejected_lines), "quarantined, never repaired")));
    out.append(h("div", { class: "cols", style: "margin-bottom:16px" },
      h("div", { class: "card" }, h("div", { class: "card-h" }, h("h2", {}, "Violations by rule")), h("p", { class: "sub" }, "Share of calls breaking each rule."), ruleBars(d.per_rule, d.rules, n)),
      h("div", { class: "card" }, h("div", { class: "card-h" }, h("h2", {}, "Audit trail"), h("span", { class: "seal" }, icon(I.lock), "SHA-256 chain")),
        h("p", { class: "sub" }, "Head hash of the tamper-evident log over every verdict. The same file and policy always reproduce this value."),
        h("div", { class: "mono", style: "word-break:break-all;padding:10px;border:1px solid var(--line);border-radius:7px;background:var(--surface2)" }, d.audit_head),
        h("div", { class: "actions", style: "margin-top:12px" },
          h("button", { class: "btn sm", onclick: () => download("verdicts.jsonl", d.verdicts_jsonl) }, icon(I.download), "Verdicts"),
          h("button", { class: "btn sm", onclick: async () => download("audit.jsonl", await (await fetch(`/api/batch/${d.batch}/audit`)).text()) }, icon(I.download), "Audit log"),
          h("button", { class: "btn sm", onclick: () => { AUD = null; go("proofs"); } }, "Verify the log")))));
    out.append(renderExplorer(d, { title: "Calls in " + label }));
  } catch (e) { out.innerHTML = ""; showErr($("#batcherr"), e); }
}
const drop = $("#drop"), file = $("#file");
drop.addEventListener("click", () => file.click());
drop.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); file.click(); } });
drop.addEventListener("dragover", e => { e.preventDefault(); drop.classList.add("over"); });
drop.addEventListener("dragleave", () => drop.classList.remove("over"));
drop.addEventListener("drop", e => { e.preventDefault(); drop.classList.remove("over"); if (e.dataTransfer.files[0]) readFile(e.dataTransfer.files[0]); });
file.addEventListener("change", () => { if (file.files[0]) readFile(file.files[0]); file.value = ""; });
function readFile(f) {
  if (f.size > 60 * 1024 * 1024) { showErr($("#batcherr"), new Error("File too large for the browser (limit 60 MB). Use `argus check` on the command line.")); return; }
  const r = new FileReader();
  r.onload = () => runBatch(r.result, f.name.toLowerCase().endsWith(".csv") ? "csv" : "jsonl", f.name);
  r.readAsText(f);
}
async function sampleBatch(n = 1000) {
  const t = await (await fetch(`/api/sample?calls=${n}`)).text();
  await runBatch(t, "jsonl", `sample.jsonl (${fmt(n)} calls)`);
}
$("#samplebatch").addEventListener("click", async (ev) => {
  const btn = ev.target.closest("button"); busy(btn, true, "Generating…");
  try { await sampleBatch(1000); } catch (e) { showErr($("#batcherr"), e); } finally { busy(btn, false); }
});

// ================================================================ analytics
let LAST_SIM = null, SIM_PENDING = null;
function simulate(body) {
  SIM_PENDING = api("/api/simulate", body).then(d => { LAST_SIM = d; return d; }).finally(() => { SIM_PENDING = null; });
  return SIM_PENDING;
}
$("#simshare").addEventListener("input", () => $("#sharev").textContent = $("#simshare").value + "%");
$("#simrun").addEventListener("click", runSim);
async function runSim() {
  const btn = $("#simrun"); busy(btn, true, "Simulating…");
  const out = $("#fleetout");
  try {
    const d = await simulate({ calls: +$("#simn").value, seed: +$("#simseed").value, unseen_share: $("#simshare").value / 100, regression: $("#simreg").checked });
    out.innerHTML = ""; out.append(renderFleet(d));
    OV_DIRTY = true;
  } catch (e) { out.innerHTML = ""; out.append(h("div", { class: "err" }, e.message)); }
  finally { busy(btn, false); }
}
function donut(status, n) {
  const R = 52, C = 2 * Math.PI * R;
  const g = s("svg", { viewBox: "0 0 140 140", width: 150, height: 150 });
  g.append(s("circle", { cx: 70, cy: 70, r: R, fill: "none", stroke: "var(--sunken)", "stroke-width": 14 }));
  let off = 0;
  for (const [k, col] of [["FAIL", "var(--fail)"], ["UNKNOWN", "var(--unk)"], ["PASS", "var(--pass)"]]) {
    const len = C * (status[k] || 0) / n;
    g.append(s("circle", { cx: 70, cy: 70, r: R, fill: "none", stroke: col, "stroke-width": 14, "stroke-dasharray": `${len} ${C - len}`, "stroke-dashoffset": -off, transform: "rotate(-90 70 70)" }));
    off += len;
  }
  g.append(s("text", { x: 70, y: 67, "text-anchor": "middle", style: "font-size:19px;font-weight:650;fill:var(--ink)" }, fmt(n)));
  g.append(s("text", { x: 70, y: 84, "text-anchor": "middle" }, "calls"));
  return g;
}
function ciBars(rates, rules) {
  const ids = rules.map(r => r.id).filter(id => rates[id] && rates[id].n);
  const max = Math.max(0.01, ...ids.map(id => rates[id].hi));
  const box = h("div", { class: "bars" });
  for (const id of ids) {
    const d = rates[id], r = rules.find(x => x.id === id);
    box.append(h("div", { class: "bar", title: `${id}: ${pct(d.rate, 2)} [${pct(d.lo, 2)}, ${pct(d.hi, 2)}], ${d.k}/${d.n}, ${d.unknown} unresolved` },
      h("div", { class: "t" }, h("b", {}, id), r.title),
      h("div", { class: "track" }, h("div", { class: "fill", style: `width:${100 * d.rate / max}%` }),
        h("div", { class: "ci", style: `left:${100 * d.lo / max}%;width:${Math.max(0.5, 100 * (d.hi - d.lo) / max)}%` })),
      h("div", { class: "n" }, pct(d.rate, 2))));
  }
  return box;
}
function dumbbell(drift) {
  const tests = [...drift.tests].sort((a, b) => a.rule.localeCompare(b.rule));
  const W = 640, row = 26, top = 24, H = top + row * tests.length + 26, L = 70;
  const max = Math.max(0.02, ...tests.map(t => Math.max(t.rate || 0, t.rate0 || 0))) * 1.12;
  const x = v => L + (W - L - 20) * v / max;
  const g = s("svg", { viewBox: `0 0 ${W} ${H}`, style: "width:100%;height:auto" });
  for (let i = 0; i <= 4; i++) { const v = max * i / 4; g.append(s("line", { x1: x(v), x2: x(v), y1: top - 8, y2: H - 22, stroke: "var(--line)" }), s("text", { x: x(v), y: H - 6, "text-anchor": "middle" }, pct(v, 0))); }
  tests.forEach((t, i) => {
    const y = top + i * row + 6, col = t.significant ? "var(--fail)" : "var(--ink2)";
    g.append(s("text", { x: 8, y: y + 4, style: t.significant ? "fill:var(--fail);font-weight:700" : "" }, t.rule));
    g.append(s("line", { x1: x(t.rate0 || 0), x2: x(t.rate || 0), y1: y, y2: y, stroke: col, "stroke-width": t.significant ? 3 : 2, opacity: t.significant ? 1 : .45 }));
    g.append(s("circle", { cx: x(t.rate0 || 0), cy: y, r: 4.5, fill: "var(--surface)", stroke: "var(--muted)", "stroke-width": 2 }));
    g.append(s("circle", { cx: x(t.rate || 0), cy: y, r: 4.5, fill: col, stroke: "none" }));
    if (t.significant) g.append(s("text", { x: x(Math.max(t.rate, t.rate0)) + 10, y: y + 4, style: "fill:var(--fail);font-weight:700" }, `regression · adj. p = ${t.p_adj.toExponential(1)}`));
  });
  return g;
}
function cusumChart(cu, truthAt) {
  const rows = cu.results.filter(r => r.path);
  if (!rows.length) return h("p", { class: "sub" }, "No alarm path recorded.");
  const W = 640, H = 220, P = 34, hh = rows[0].h;
  const ymax = Math.max(hh * 1.25, ...rows.map(r => Math.max(0, ...r.path)));
  const X = f => P + (W - P - 12) * f, Y = v => H - P - (H - 2 * P) * v / ymax;
  const g = s("svg", { viewBox: `0 0 ${W} ${H}`, style: "width:100%;height:auto" });
  g.append(s("line", { x1: P, x2: W - 12, y1: H - P, y2: H - P, stroke: "var(--line)" }));
  g.append(s("line", { x1: P, x2: W - 12, y1: Y(hh), y2: Y(hh), stroke: "var(--fail)", "stroke-dasharray": "5 4" }), s("text", { x: W - 14, y: Y(hh) - 5, "text-anchor": "end" }, "alarm threshold"));
  g.append(s("line", { x1: X(cu.baseline_frac), x2: X(cu.baseline_frac), y1: P - 10, y2: H - P, stroke: "var(--muted)", "stroke-dasharray": "2 4" }), s("text", { x: X(cu.baseline_frac) + 4, y: P - 2 }, "baseline ends"));
  if (truthAt !== null && truthAt !== undefined) g.append(s("line", { x1: X(truthAt), x2: X(truthAt), y1: P - 10, y2: H - P, stroke: "var(--pass)", "stroke-dasharray": "6 3" }), s("text", { x: X(truthAt) + 4, y: P + 12 }, "true change (synthetic)"));
  const pal = ["var(--ink2)", "var(--muted)", "var(--unk)", "var(--accent)"];
  const colOf = (r, i) => r.alarm_position !== null ? "var(--fail)" : r.scope === "all" ? "var(--ink2)" : pal[1 + (i % 3)];
  const legend = h("div", { class: "legend" });
  rows.forEach((r, i) => {
    const n = r.n_baseline + r.n_monitored;
    const pts = r.path.map((v, j) => `${X((r.n_baseline + j * r.path_step) / n).toFixed(1)},${Y(v).toFixed(1)}`).join(" ");
    const col = colOf(r, i);
    g.append(s("polyline", { points: pts, fill: "none", stroke: col, "stroke-width": r.scope === "all" ? 2.4 : 1.5, opacity: r.scope === "all" ? 1 : .8 }));
    if (r.alarm_position !== null) g.append(s("circle", { cx: X(r.alarm_position), cy: Y(hh), r: 5, fill: col, stroke: "none" }));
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
    tile("Violation rate", pct(st.fail_rate.rate), `95% CI ${pct(st.fail_rate.lo)} – ${pct(st.fail_rate.hi)}`, "var(--fail)"),
    tile("Sent to review", pct(st.unknown_rate.rate), `${fmt(st.status.UNKNOWN || 0)} calls`, "var(--unk)"),
    tile("Unsafe passes", String(deg), `of ${fmt(q.fail_closed.generator_degraded)} calls with lost data`, deg ? "var(--fail)" : "var(--pass)"),
    tile("Detection precision", pct(q.calls_all.precision.rate), "flagged calls that were truly bad", "var(--accent)"),
    tile("Detection recall", pct(q.calls_all.recall.rate), "bad calls that were caught", "var(--accent)")));
  const sig = S.drift.tests.filter(t => t.significant);
  const alarms = S.cusum.results.filter(r => r.alarm_position !== null && r.scope === "all");
  const sl = q.by_slice;
  wrap.append(h("div", { class: "cols", style: "margin-bottom:16px" },
    h("div", { class: "card find", style: `--fc:${sig.length ? "var(--fail)" : "var(--pass)"}` }, h("h3", {}, "Regression detection"),
      h("div", { class: "big" }, sig.length ? `${sig.map(t => t.rule).join(", ")} got worse in ${sig[0].version}` : "No regression detected"),
      h("p", { class: "sub", style: "margin:6px 0 0" }, sig.length ? `${pct(sig[0].rate0, 2)} → ${pct(sig[0].rate, 2)}. Fisher exact test with false-discovery control; ` + (alarms.length ? `the live alarm fired ${pct(alarms[0].alarm_position, 0)} of the way through the period` + (run.regression ? ` (true change at ${pct(run.regression_at, 0)}).` : ".") : "no live alarm.") : (run.regression ? "Try more calls: the injected change may be too small to prove." : "As expected: no change was injected."))),
    h("div", { class: "card find", style: `--fc:${deg ? "var(--fail)" : "var(--pass)"}` }, h("h3", {}, "Fail-closed guarantee"),
      h("div", { class: "big" }, `${deg} of ${fmt(q.fail_closed.generator_degraded)} damaged calls passed`),
      h("p", { class: "sub", style: "margin:6px 0 0" }, "Calls with a lost event or a missing time zone are never marked compliant.")),
    h("div", { class: "card find", style: "--fc:var(--unk)" }, h("h3", {}, "Accuracy by wording"),
      h("div", { class: "big" }, `${pct(sl.seen.calls.recall.rate, 0)} recall on known wording, ${pct(sl.test.calls.recall.rate, 0)} on unseen`),
      h("p", { class: "sub", style: "margin:6px 0 0" }, "Unseen wording was written after the vocabulary was frozen. Unsure calls go to review instead of passing."))));
  const legend = h("div", { class: "legend" }, [["FAIL", "var(--fail)"], ["UNKNOWN", "var(--unk)"], ["PASS", "var(--pass)"]].map(([k, c]) => h("span", {}, h("span", { class: "key", style: `background:${c}` }), `${STATUS_SHORT[k]} ${pct((st.status[k] || 0) / n)}`)));
  wrap.append(h("div", { class: "grid2", style: "margin-bottom:16px" },
    h("div", { class: "card" }, h("div", { class: "card-h" }, h("h2", {}, "Verdicts")), h("div", { style: "display:flex;justify-content:center" }, donut(st.status, n)), legend,
      h("div", { style: "margin-top:16px" }, h("h3", {}, "Accuracy by wording"),
        h("div", { class: "slices" }, ["seen", "held", "test"].map(k => h("div", { class: "slice" }, h("h4", {}, { seen: "Known", held: "Paraphrased", test: "Unseen" }[k]),
          h("div", { class: "hint", style: "margin:-4px 0 6px" }, fmt(q.slice_sizes[k]) + " calls"),
          meter("Precision", sl[k].calls.precision, "var(--ink2)"), meter("Recall", sl[k].calls.recall, "var(--pass)"), meter("Review", sl[k].calls.unknown_rate, "var(--unk)")))))),
    h("div", { class: "card" }, h("div", { class: "card-h" }, h("h2", {}, "Violation rate per rule")), h("p", { class: "sub" }, "Bar: measured rate. Red line: exact 95% confidence interval. Hover for counts."), ciBars(S.rule_rates, rules))));
  wrap.append(h("div", { class: "cols", style: "margin-bottom:16px" },
    h("div", { class: "card" }, h("div", { class: "card-h" }, h("h2", {}, "Version comparison")), h("p", { class: "sub" }, `Hollow: ${S.drift.baseline}. Filled: newer version. Red: significant regression after false-discovery control.`), dumbbell(S.drift)),
    h("div", { class: "card" }, h("div", { class: "card-h" }, h("h2", {}, "Live regression alarm")), h("p", { class: "sub" }, "Sequential CUSUM test over calls in time order. Expected false alarms: about one per 100,000 calls."), cusumChart(S.cusum, run.regression ? run.regression_at : null))));
  if (d.ml) wrap.append(renderML(d.ml));
  wrap.append(renderExplorer(d.batch, { title: "Simulated calls", truth: true }));
  return wrap;
}
function ci(d) {
  if (!d || !d.n) return "n/a";
  const dp = d.hi < 0.1 ? 2 : 0; // small rates need decimals, or 1/2445 reads as "0%"
  return `${pct(d.rate, dp)} (95% CI ${pct(d.lo, dp)}–${pct(d.hi, dp)}, ${d.k}/${d.n})`;
}
function renderML(ml) {
  const ev = ml.evaluation, m = ml.missed_bad_calls_flagged, c = ml.clean_pass_calls_flagged;
  const per = h("div", { class: "bars" });
  for (const [k, d] of Object.entries(ev.per_intent).sort()) {
    per.append(h("div", { class: "bar" }, h("div", { class: "t" }, h("b", {}, k)),
      h("div", { class: "track" }, h("div", { class: "fill amber", style: `width:${100 * d.found / d.n}%` })),
      h("div", { class: "n" }, `${d.found}/${d.n}`)));
  }
  return h("div", { class: "cols", style: "margin-bottom:16px" },
    h("div", { class: "card find", style: "--fc:var(--unk)" }, h("h3", {}, "ML second opinion · this simulation"),
      h("div", { class: "big" }, m.n ? `Flags ${m.k} of ${m.n} calls with a violation the rules missed` : "No missed violations in unseen-wording calls"),
      h("p", { class: "sub", style: "margin:6px 0 10px" }, `Measured only on calls built from unseen wording that was never used for training. Flagged calls go to a reviewer. Cost: ${c.k} of ${fmt(c.n)} clean calls (${pct(c.rate, 2)}) are also flagged. It never marks a call compliant.`),
      h("p", { class: "hint" }, "Missed violations flagged: " + ci(m)), h("p", { class: "hint" }, "Clean calls flagged: " + ci(c)),
      ml.by_slice && ml.by_slice.held && ml.by_slice.held.missed_flagged.n ? h("p", { class: "hint", style: "font-style:italic" }, `Excluded: paraphrased calls (${ci(ml.by_slice.held.missed_flagged)}) reuse training sentences, so that figure is inflated.`) : null),
    h("div", { class: "card" }, h("div", { class: "card-h" }, h("h2", {}, "ML model evaluation"), h("span", { class: "badge neutral" }, `leakage ${ev.leakage}`)),
      h("p", { class: "sub" }, `Logistic regression on word and character patterns: trained on ${ev.train_sentences} sentences, tested on ${ev.test_sentences} written after the vocabulary was frozen. The test set is small, so intervals are wide.`),
      h("p", { class: "hint" }, "Risk-statement precision: " + ci(ev.risk_precision)), h("p", { class: "hint", style: "margin-bottom:12px" }, "Risk-statement recall: " + ci(ev.risk_recall)),
      h("h3", {}, "Unseen test sentences found, by risk type"), per));
}

// ================================================================ overview
let OV_DIRTY = true;
async function loadOverview(force) {
  const out = $("#ovout");
  if (!force && !OV_DIRTY && out.childElementCount) return;
  if (!LAST_SIM || force) {
    out.innerHTML = "";
    out.append(h("div", { class: "tiles six" }, [1, 2, 3, 4, 5, 6].map(() => h("div", { class: "tile" }, h("span", { class: "sk", style: "width:50%" }), h("span", { class: "sk", style: "width:70%;height:20px;margin-top:10px" }), h("span", { class: "sk", style: "width:40%" })))),
      h("div", { class: "ov-grid" }, h("div", { class: "card skel-card" }, h("span", { class: "sk", style: "width:30%" }), h("span", { class: "sk" }), h("span", { class: "sk", style: "width:80%" })), h("div", { class: "card skel-card" }, h("span", { class: "sk", style: "width:30%" }), h("span", { class: "sk" }))));
    out.prepend(h("p", { class: "muted", id: "ovwait", role: "status" }, "Preparing the demo workspace: verifying 5,000 simulated calls on this machine. This takes a few seconds."));
    try { await (SIM_PENDING || simulate({ calls: 5000, seed: 7, unseen_share: 0.2, regression: true })); }
    catch (e) { out.innerHTML = ""; out.append(h("div", { class: "err" }, "Could not load the workspace: " + e.message)); return; }
  }
  OV_DIRTY = false;
  renderOverview(LAST_SIM);
}
$("#ovrefresh").addEventListener("click", async (ev) => { const b = ev.target.closest("button"); busy(b, true, "Refreshing…"); try { await loadOverview(true); } finally { busy(b, false); } });
function renderOverview(d) {
  const out = $("#ovout"); out.innerHTML = "";
  const S = d.summary, st = S.status, n = st.n_calls, q = S.quality, run = S.run;
  if (!RV) $("#navq").textContent = st.status.UNKNOWN || "";
  $("#ovsrc").textContent = `Demo workspace · ${fmt(n)} simulated calls · seed ${run.seed}`;
  const deg = q.fail_closed.engine_degraded_pass + q.fail_closed.generator_degraded_pass;
  out.append(h("div", { class: "tiles six" },
    tile("Calls verified", fmt(n), `${fmt(st.n_events)} events`),
    tile("Violation rate", pct(st.fail_rate.rate), `95% CI ${pct(st.fail_rate.lo)} – ${pct(st.fail_rate.hi)}`, "var(--fail)"),
    tile("Review queue", fmt(st.status.UNKNOWN || 0), `${pct(st.unknown_rate.rate)} of calls need a person`, "var(--unk)"),
    tile("Compliant", fmt(st.status.PASS || 0), pct((st.status.PASS || 0) / n) + " of calls", "var(--pass)"),
    tile("Unsafe passes", String(deg), `of ${fmt(q.fail_closed.generator_degraded)} damaged calls`, deg ? "var(--fail)" : "var(--pass)"),
    tile("Recall · precision", `${pct(q.calls_all.recall.rate, 0)} · ${pct(q.calls_all.precision.rate, 0)}`, "against ground truth", "var(--accent)")));

  // incidents
  const inc = [];
  for (const t of S.drift.tests.filter(t => t.significant))
    inc.push(["var(--fail)", `${t.rule} regression in ${t.version}`, `${sevOf(t.rule)} rule · ${pct(t.rate0, 1)} → ${pct(t.rate, 1)} of calls · adjusted p = ${t.p_adj.toExponential(1)}`, "fleet", "Investigate"]);
  for (const r of S.cusum.results.filter(r => r.alarm_position !== null))
    inc.push(["var(--fail)", `Live alarm on ${r.rule} (${r.scope})`, `CUSUM crossed its threshold ${pct(r.alarm_position, 0)} of the way through the period`, "fleet", "View chart"]);
  inc.push(["var(--unk)", `${fmt(st.status.UNKNOWN || 0)} calls waiting for review`, "Compliance could not be proven, so they are held for a person instead of passing", "review", "Open queue"]);
  if (d.ml && d.ml.missed_bad_calls_flagged.n) inc.push(["var(--unk)", `ML flagged ${d.ml.missed_bad_calls_flagged.k} calls the rules missed`, "Unseen wording the vocabulary does not cover. Review only, never an automatic verdict.", "fleet", "Details"]);
  inc.push([deg ? "var(--fail)" : "var(--pass)", deg ? `${deg} damaged calls passed` : "No damaged call was passed", `${fmt(q.fail_closed.generator_degraded)} calls had lost events or missing metadata; all were held back`, "how", "How"]);
  const incCard = h("div", { class: "card" }, h("div", { class: "card-h" }, h("h2", {}, "Open incidents"), h("span", { class: "badge crit" }, `${inc.filter(x => x[0] === "var(--fail)").length} critical`)),
    inc.map(([col, t, sub, page, cta]) => h("div", { class: "incident" }, h("span", { class: "sev", style: `background:${col}` }), h("div", { class: "body" }, h("b", {}, t), h("span", {}, sub)),
      h("button", { class: "btn sm go", onclick: () => go(page) }, cta))));

  // verdict mix + latest violations
  const mix = h("div", { class: "stackbar" }, [["FAIL", "var(--fail)"], ["UNKNOWN", "var(--unk)"], ["PASS", "var(--pass)"]].map(([k, c]) => h("span", { style: `width:${100 * (st.status[k] || 0) / n}%;background:${c}`, title: `${STATUS_SHORT[k]}: ${fmt(st.status[k] || 0)}` })));
  const legend = h("div", { class: "legend", style: "margin-top:0" }, [["FAIL", "var(--fail)"], ["UNKNOWN", "var(--unk)"], ["PASS", "var(--pass)"]].map(([k, c]) => h("span", {}, h("span", { class: "key", style: `background:${c}` }), `${STATUS_SHORT[k]} · ${fmt(st.status[k] || 0)}`)));
  const latest = d.batch.rows.filter(r => r.status === "FAIL").slice(-7).reverse();
  const tb = h("tbody", {}, latest.map(r => h("tr", { class: "click", onclick: () => openBatchCall(d.batch.batch, r.call_id, r.truth) },
    h("td", { class: "mono" }, r.call_id), h("td", {}, r.rules.map(x => h("span", { class: "rtag" }, x))), h("td", {}, r.agent_version || ""))));
  const right = h("div", { class: "stack" },
    h("div", { class: "card" }, h("div", { class: "card-h" }, h("h2", {}, "Verdict mix")), mix, legend),
    h("div", { class: "card" }, h("div", { class: "card-h" }, h("h2", {}, "Latest violations"), h("a", { href: "#fleet" }, "View all")),
      h("div", { class: "tablewrap", style: "max-height:none" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Call"), h("th", {}, "Rules"), h("th", {}, "Version"))), tb))));
  out.append(h("div", { class: "ov-grid" }, incCard, right));

  // rule health
  const tests = Object.fromEntries(S.drift.tests.map(t => [t.rule, t]));
  const maxHi = Math.max(0.01, ...Object.values(S.rule_rates).filter(x => x.n).map(x => x.hi));
  const body = h("tbody");
  for (const r of d.batch.rules) {
    const rr = S.rule_rates[r.id] || {}, t = tests[r.id];
    let delta = h("span", { class: "delta-flat" }, "—"), status = h("span", { class: "badge good" }, "Normal");
    if (t && t.rate0 !== null && t.rate !== null) {
      const dd = t.rate - t.rate0;
      delta = h("span", { class: Math.abs(dd) < 0.005 ? "delta-flat" : dd > 0 ? "delta-up" : "delta-down" }, `${dd > 0 ? "+" : ""}${(100 * dd).toFixed(1)} pts`);
      if (t.significant) status = h("span", { class: "badge crit" }, "Regression");
    }
    if (!rr.n) status = h("span", { class: "badge neutral" }, "No data");
    body.append(h("tr", {},
      h("td", { class: "mono" }, h("b", {}, r.id)), h("td", {}, r.title), h("td", {}, h("span", { class: "sev " + sevOf(r.id) }, sevOf(r.id))),
      h("td", { class: "num-t" }, rr.n ? pct(rr.rate, 2) : "n/a"),
      h("td", {}, rr.n ? h("span", { class: "mini", title: `95% CI ${pct(rr.lo, 2)} – ${pct(rr.hi, 2)}` }, h("b", { style: `left:${100 * rr.lo / maxHi}%;width:${Math.max(1, 100 * (rr.hi - rr.lo) / maxHi)}%` }), h("i", { style: `width:${100 * rr.rate / maxHi}%` })) : ""),
      h("td", { class: "num-t" }, delta), h("td", {}, status)));
  }
  out.append(h("div", { class: "card" }, h("div", { class: "card-h" }, h("h2", {}, "Rule health"), h("span", { class: "hint", style: "margin:0" }, `change: ${S.drift.baseline} → newer version`)),
    h("div", { class: "tablewrap", style: "max-height:none" }, h("table", {}, h("thead", {}, h("tr", {}, ["Rule", "Title", "Severity", "Rate", "95% CI", "Change", "Status"].map(x => h("th", {}, x)))), body))));
}

// ================================================================ review queue
const DECISION_TEXT = { confirm_violation: "Violation confirmed", compliant: "Marked compliant", escalate: "Escalated" };
let RV = null, RV_BUSY = false;
const prioClass = (p) => p >= 12 ? "hi" : p >= 5 ? "md" : "lo";
const prioText = (p) => p >= 12 ? "Urgent" : p >= 5 ? "Medium" : "Low";
async function initReview(force) {
  const out = $("#rvout");
  if (RV && !force && out.childElementCount) { renderReview(); return; }
  out.innerHTML = ""; out.append(h("div", { class: "rv" }, h("div", { class: "card skel-card", style: "height:420px" }, h("span", { class: "sk" }), h("span", { class: "sk", style: "width:70%" })), h("div", { class: "card skel-card", style: "height:420px" }, h("span", { class: "sk", style: "width:40%" }), h("span", { class: "sk" }))));
  try {
    let bid = LAST_SIM ? LAST_SIM.batch.batch : LAST_BATCH ? LAST_BATCH.id : null;
    if (!bid) { await (SIM_PENDING || simulate({ calls: 5000, seed: 7, unseen_share: 0.2, regression: true })); bid = LAST_SIM.batch.batch; OV_DIRTY = true; }
    let q;
    try { q = await api(`/api/review/queue?batch=${bid}`); }
    catch { await simulate({ calls: 5000, seed: 7, unseen_share: 0.2, regression: true }); bid = LAST_SIM.batch.batch; q = await api(`/api/review/queue?batch=${bid}`); }
    RV = { batch: bid, items: q.items, decided: q.decided, head: q.head, entries: q.entries, idx: 0, cache: {}, note: "" };
    const first = RV.items.findIndex(i => !RV.decided[i.call_id]); RV.idx = first < 0 ? 0 : first;
    renderReview();
  } catch (e) { out.innerHTML = ""; out.append(h("div", { class: "err" }, e.message)); }
}
function pendingCount() { return RV ? RV.items.filter(i => !RV.decided[i.call_id]).length : 0; }
function updateNavCount() { $("#navq").textContent = RV ? (pendingCount() || "") : ""; }
function renderReview() {
  const out = $("#rvout"); out.innerHTML = "";
  updateNavCount();
  const total = RV.items.length, done = total - pendingCount();
  $("#rvsrc").textContent = `${fmt(total)} calls waiting · batch ${RV.batch.slice(0, 6)}`;
  const items = h("div", { class: "rv-items", id: "rvitems" });
  RV.items.forEach((it, i) => {
    const d = RV.decided[it.call_id];
    items.append(h("div", { class: "rv-item" + (i === RV.idx ? " sel" : "") + (d ? " done" : ""), "data-i": i, onclick: () => { RV.idx = i; renderReview(); } },
      h("div", { class: "l1" }, h("span", { class: "mono" }, it.call_id), h("span", { class: "prio " + prioClass(it.priority) }, prioText(it.priority)),
        d ? h("span", { class: "dec " + d }, "✓ " + DECISION_TEXT[d]) : null),
      h("div", { class: "l2" }, it.integrity.length ? it.integrity.map(f => h("span", { class: "flag", style: "font-size:10.5px" }, FLAG_TEXT[f] ? f : f)) : it.unknown_rules.slice(0, 4).map(r => h("span", { class: "rtag" }, r)),
        !it.integrity.length && it.unknown_rules.length > 4 ? "+" + (it.unknown_rules.length - 4) : null, h("span", { style: "margin-left:auto" }, it.agent_version || ""))));
  });
  const list = h("div", { class: "card rv-list" },
    h("div", { class: "rv-prog" }, h("div", { class: "top" }, h("b", {}, `${fmt(done)} of ${fmt(total)} reviewed`), h("span", { class: "muted" }, `${fmt(total - done)} left`)),
      h("div", { class: "track" }, h("div", { class: "fill green", style: `width:${total ? 100 * done / total : 0}%` }))),
    total ? items : h("div", { class: "rv-done" }, h("b", {}, "Nothing to review"), h("span", { class: "muted" }, "Every call in this batch was decided by the rules.")),
    h("div", { class: "rv-foot" }, h("span", { title: "Head of the decision log" }, RV.entries ? `Log: ${RV.entries} entries · ${short(RV.head, 10)}` : "Decision log is empty"),
      h("span", { class: "actions" }, h("button", { class: "btn sm", onclick: verifyReviewLog }, "Verify"), h("button", { class: "btn sm", onclick: async () => download("review-decisions.jsonl", await (await fetch("/api/review/log")).text()) }, "Download"))));
  const detail = h("div", { id: "rvdetail" });
  out.append(h("div", { class: "rv" }, list, detail));
  const sel = $(".rv-item.sel", items); if (sel) sel.scrollIntoView({ block: "nearest" });
  if (total) showReviewCall(); else detail.append(h("div", { class: "card empty" }, h("b", {}, "Queue is empty"), h("span", {}, "Run an Analytics simulation or a Batch audit to get calls that need review.")));
}
async function showReviewCall() {
  const it = RV.items[RV.idx], box = $("#rvdetail");
  box.innerHTML = ""; box.append(h("div", { class: "card skel-card" }, h("span", { class: "sk", style: "width:40%" }), h("span", { class: "sk" })));
  let res = RV.cache[it.call_id];
  try { if (!res) { res = await api(`/api/batch/${RV.batch}/call/${encodeURIComponent(it.call_id)}`); RV.cache[it.call_id] = res; } }
  catch (e) { box.innerHTML = ""; box.append(h("div", { class: "err" }, e.message)); return; }
  if (RV.items[RV.idx] !== it) return; // user moved on while loading
  box.innerHTML = "";
  const cur = RV.decided[it.call_id];
  const why = it.integrity.length
    ? h("div", { class: "rv-why" }, h("b", {}, "Held because the data is damaged:"), it.integrity.map(f => h("span", { class: "flag" }, FLAG_TEXT[f] || f)))
    : h("div", { class: "rv-why" }, h("b", {}, "Could not be decided for:"), it.unknown_rules.map(r => h("span", { class: "rtag" }, r)));
  const note = h("input", { type: "text", placeholder: "Optional note (kept in the decision log)", value: RV.note || "", "aria-label": "Note", oninput: (e) => { RV.note = e.target.value; } });
  const btn = (key, cls, label, k) => h("button", { class: `btn ${cls}` + (cur === key ? " chosen" : ""), onclick: () => decide(key) }, h("span", {}, label), h("kbd", {}, k));
  box.append(h("div", { class: "card rv-decide" },
    h("div", { class: "card-h" }, h("h2", {}, it.call_id), h("span", { class: "hint", style: "margin:0" }, `${RV.idx + 1} of ${RV.items.length} · priority ${it.priority}`)),
    why,
    h("div", { class: "rv-btns" }, btn("confirm_violation", "b-fail", "Confirm violation", "1"), btn("compliant", "b-pass", "Mark compliant", "2"), btn("escalate", "b-unk", "Escalate", "3")),
    note, h("p", { class: "hint" }, h("kbd", {}, "J"), " ", h("kbd", {}, "K"), " move · ", h("kbd", {}, "1"), h("kbd", {}, "2"), h("kbd", {}, "3"), " decide and jump to the next call")));
  box.append(renderCall(res, { drawer: true }));
}
async function decide(decision) {
  if (RV_BUSY || !RV || !RV.items.length) return;
  const it = RV.items[RV.idx]; RV_BUSY = true;
  try {
    const r = await api("/api/review/decide", { batch: RV.batch, call_id: it.call_id, decision, note: RV.note || "" });
    RV.decided[it.call_id] = decision; RV.head = r.head; RV.entries = r.entries; RV.note = "";
    toast(`${DECISION_TEXT[decision]} · ${it.call_id}`);
    const next = RV.items.findIndex((x, i) => i > RV.idx && !RV.decided[x.call_id]);
    const any = next >= 0 ? next : RV.items.findIndex(x => !RV.decided[x.call_id]);
    if (any >= 0) RV.idx = any;
    renderReview();
    if (pendingCount() === 0) toast("Queue cleared. Every decision is in the log.");
  } catch (e) { toast(e.message); } finally { RV_BUSY = false; }
}
async function verifyReviewLog() {
  try {
    const text = await (await fetch("/api/review/log")).text();
    if (!text) { toast("No decisions yet"); return; }
    const r = await api("/api/audit/verify", { text });
    toast(r.ok ? `Decision log intact · ${r.entries} entries` : `Log broken at entry ${r.bad_line - 1}`);
  } catch (e) { toast(e.message); }
}
document.addEventListener("keydown", e => {
  if (!$("#page-review").classList.contains("on") || !RV || !RV.items.length) return;
  if (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName) || e.ctrlKey || e.metaKey || e.altKey) return;
  if ($("#pal").classList.contains("on") || $("#drawer").classList.contains("on")) return;
  const move = (d) => { RV.idx = Math.max(0, Math.min(RV.items.length - 1, RV.idx + d)); renderReview(); };
  if (e.key === "j" || e.key === "ArrowDown") { e.preventDefault(); move(1); }
  else if (e.key === "k" || e.key === "ArrowUp") { e.preventDefault(); move(-1); }
  else if (e.key === "1") decide("confirm_violation");
  else if (e.key === "2") decide("compliant");
  else if (e.key === "3") decide("escalate");
});

// ================================================================ live monitor
let LIVE_CUSTOM = null, LIVE_TOKEN = 0, LIVE_INIT = null, LIVE_SPEED = 1;
function initLive() {
  if (LIVE_INIT) { refreshLiveOptions(); return LIVE_INIT; }
  LIVE_INIT = (async () => {
    await loadExamples();
    refreshLiveOptions();
    $("#livesrc").addEventListener("change", showWhy);
    $$("#livespeed button").forEach(b => b.addEventListener("click", () => { LIVE_SPEED = +b.dataset.s; $$("#livespeed button").forEach(x => x.classList.toggle("on", x === b)); }));
    $("#livestart").addEventListener("click", startLive);
    $("#livestop").addEventListener("click", stopLive);
    if (!("speechSynthesis" in window)) { $("#livevoice").disabled = true; $("#livevoice").parentElement.title = "This browser has no speech synthesis"; }
    resetLiveRules(null);
  })();
  return LIVE_INIT;
}
function refreshLiveOptions() {
  const sel = $("#livesrc"), cur = sel.value; sel.innerHTML = "";
  EXAMPLES.forEach((ex, i) => sel.append(h("option", { value: String(i) }, ex.title)));
  if (LIVE_CUSTOM) sel.append(h("option", { value: "custom" }, LIVE_CUSTOM.title));
  if (cur && [...sel.options].some(o => o.value === cur)) sel.value = cur;
  showWhy();
}
function showWhy() {
  const v = $("#livesrc").value;
  $("#livewhy").textContent = v === "custom" ? "The conversation currently in Call inspector." : (EXAMPLES[+v] || {}).why || "";
}
function resetLiveRules(rules) {
  const box = $("#liverules"); box.innerHTML = "";
  const list = rules || (POLICY ? POLICY.rules.map(r => ({ id: r.id, title: r.title })) : []);
  for (const r of list) box.append(h("div", { class: "gr", "data-id": r.id }, h("span", { class: "id" }, r.id), h("span", { class: "tt", title: r.title }, r.title), h("span", { class: "pill WATCH" }, "Watching")));
  $("#livecount").textContent = list.length ? `${list.length} active` : "";
}
function setRule(id, st, label) {
  const row = $(`#liverules .gr[data-id="${id}"]`); if (!row) return;
  const p = $(".pill", row); p.className = "pill " + st; p.textContent = label;
  if (st === "FAIL") { row.classList.remove("hit"); void row.offsetWidth; row.classList.add("hit"); }
}
// The strip above the transcript is a real turn timeline: one segment per event of the
// call being replayed, coloured by speaker, with the current turn highlighted. It shows
// no audio level, because a replay has no audio.
function timeline(events) {
  const w = $("#livewave"); w.innerHTML = "";
  for (const e of events) w.append(h("span", { class: `seg ${e.tool ? "agent" : (e.speaker || "system")}`, title: `${e.tool ? "agent tool call" : e.speaker} \u00b7 ${e.local || ""}` }));
}
function wave(on, who, idx) {
  const segs = $$("#livewave span");
  if (on === null) { segs.forEach(s => s.classList.remove("done", "now")); return; }
  segs.forEach((s, i) => { s.classList.toggle("now", on && i === idx); if (on && i < idx) s.classList.add("done"); });
}
const secOf = (local) => { const m = /^(\d+):(\d+):(\d+)/.exec(local || ""); return m ? (+m[1]) * 3600 + (+m[2]) * 60 + (+m[3]) : null; };
function pickVoices() {
  const vs = (window.speechSynthesis ? speechSynthesis.getVoices() : []).filter(v => /^en/i.test(v.lang));
  return { agent: vs[0] || null, customer: vs.find(v => v !== vs[0]) || vs[0] || null };
}
function say(text, who, token) {
  return new Promise(res => {
    if (!$("#livevoice").checked || !window.speechSynthesis || !text) return res(false);
    const u = new SpeechSynthesisUtterance(text);
    const v = pickVoices()[who === "customer" ? "customer" : "agent"]; if (v) u.voice = v;
    u.rate = Math.min(1.9, 1.02 * LIVE_SPEED); u.pitch = who === "customer" ? 1.1 : 0.95;
    u.onend = u.onerror = () => res(true);
    if (token !== LIVE_TOKEN) return res(false);
    speechSynthesis.speak(u);
  });
}
const mmss = (sec) => `${String(Math.floor(sec / 60)).padStart(2, "0")}:${String(sec % 60).padStart(2, "0")}`;
function stopLive() {
  LIVE_TOKEN++;
  if (window.speechSynthesis) speechSynthesis.cancel();
  wave(false); $("#liverec").classList.remove("on");
  $("#livestart").disabled = false; $("#livestop").disabled = true;
}
async function startLive() {
  stopLive();
  const token = ++LIVE_TOKEN;
  const v = $("#livesrc").value;
  const src = v === "custom" && LIVE_CUSTOM ? { body: LIVE_CUSTOM.body, title: LIVE_CUSTOM.title } : { body: exampleBody(EXAMPLES[+v]), title: EXAMPLES[+v].title };
  const stream = $("#livestream"); stream.innerHTML = "";
  $("#liveinc").innerHTML = ""; $("#liveinc").append(h("div", { class: "hint", style: "margin:0" }, "None yet."));
  $("#livestart").disabled = true; $("#livestop").disabled = false;
  let res;
  try { res = await api("/api/check", src.body); }
  catch (e) { stream.append(h("div", { class: "err" }, e.message)); stopLive(); return; }
  if (token !== LIVE_TOKEN) return;
  resetLiveRules(res.rules);
  $("#livetitle").textContent = src.title;
  $("#livemeta").textContent = `${res.meta.customer_id || "unknown customer"} · agent ${res.meta.agent_version || "?"} · ${res.meta.tz || ""}`;
  $("#liveav").textContent = "AI";
  $("#liverec").classList.add("on");
  timeline(res.events); wave(null);
  const t0 = secOf((res.events[0] || {}).local);
  const clock = (e) => { const s = secOf(e.local); return s === null || t0 === null ? 0 : ((s - t0) + 86400) % 86400; };
  // when does each failing rule first show evidence?
  const firstSeq = {};
  for (const r of res.rules) if (r.status === "FAIL") firstSeq[r.id] = Math.min(...r.violations.map(x => x.seq));
  const evidence = (id) => (res.rules.find(r => r.id === id).violations[0] || {}).evidence || "";
  let incidents = 0;
  const raise = (id, t) => {
    setRule(id, "FAIL", "Breach");
    if (!incidents) $("#liveinc").innerHTML = "";
    incidents++;
    $("#liveinc").prepend(h("div", { class: "inc-i" }, h("span", { class: "t" }, t), h("b", {}, id), " ", h("span", {}, evidence(id).replace(/: '.*$/s, ""))));
    toast(`${id} breached at ${t}`);
  };
  // pre-call checks (metadata, calling window, do-not-call) fire before the first word
  for (const [id, sq] of Object.entries(firstSeq)) if (sq < 0) raise(id, "pre-call");
  const bad = {};
  for (const x of res.verdict.violations) (bad[x.seq] = bad[x.seq] || []).push(x);
  for (let i = 0; i < res.events.length; i++) {
    if (token !== LIVE_TOKEN) return;
    const e = res.events[i], who = e.tool ? "agent" : (e.speaker || "system");
    $("#livetimer").textContent = mmss(clock(e));
    if (token !== LIVE_TOKEN) return;
    stream.append(bubble(e, bad[e.seq])); stream.scrollTop = stream.scrollHeight;
    if (who === "agent" || who === "customer") {
      wave(true, who, i);
      const spoke = await say(e.text, who, token);
      if (!spoke) await sleep(Math.min(2600, 500 + (e.text || "").length * 28) / LIVE_SPEED);
      wave(false);
    } else await sleep(500 / LIVE_SPEED);
    for (const [id, sq] of Object.entries(firstSeq)) if (sq === e.seq) raise(id, mmss(clock(e)));
  }
  if (token !== LIVE_TOKEN) return;
  for (const r of res.rules) {
    if (r.status === "PASS") setRule(r.id, "PASS", "Clear");
    else if (r.status === "UNKNOWN") setRule(r.id, "UNKNOWN", "Unresolved");
  }
  $("#livetimer").textContent = mmss(clock(res.events[res.events.length - 1] || {}));
  stream.append(h("div", { class: "live-end" }, verdictBanner(res),
    h("div", { class: "actions" }, h("button", { class: "btn sm", onclick: () => openInInspector(src.body) }, "Open in Call inspector"), h("button", { class: "btn sm", onclick: startLive }, "Replay"))));
  stream.scrollTop = stream.scrollHeight;
  stopLive();
}
function openInInspector(body) {
  $("#tx").value = body.transcript; $("#tz").value = body.tz; if (body.start_local) $("#start").value = body.start_local;
  $("#ver").value = body.agent_version || ""; $("#cust").value = body.customer_id || ""; $("#dnc").checked = !!body.dnc; $("#expected").value = body.expected_events ?? "";
  $$("#examples .chip").forEach(c => c.classList.remove("on"));
  go("check"); verify();
}

// ================================================================ audit & proofs
let AUD = null, PROOFS_INIT = false;
function initProofs() {
  fillReceipt();
  if (!PROOFS_INIT) {
    PROOFS_INIT = true;
    $("#audload").addEventListener("click", () => { AUD = null; loadAudit(); });
    $("#audfilebtn").addEventListener("click", () => $("#audfile").click());
    $("#audfile").addEventListener("change", () => {
      const f = $("#audfile").files[0]; if (!f) return;
      const r = new FileReader(); r.onload = () => { AUD = { orig: r.result, text: r.result, head: null, label: f.name }; verifyAudit(true); }; r.readAsText(f); $("#audfile").value = "";
    });
    $$("#tamper button").forEach(b => b.addEventListener("click", () => tamper(b.dataset.t)));
    $("#rcptgo").addEventListener("click", verifyReceipt);
    $("#rcpttamper").addEventListener("click", () => {
      try { const r = JSON.parse($("#rcpt").value); r.status = "PASS"; r.violated = []; $("#rcpt").value = JSON.stringify(r, null, 2); verifyReceipt(); }
      catch { toast("Load a receipt first"); }
    });
  }
  if (!AUD) loadAudit();
}
async function loadAudit() {
  $("#audout").innerHTML = ""; $("#audout").append(h("p", { class: "hint" }, h("span", { class: "spinner" }), " Preparing a log…"));
  try {
    if (!LAST_BATCH) { const t = await (await fetch("/api/sample?calls=200")).text(); const d = await api("/api/batch", { text: t, format: "jsonl" }); LAST_BATCH = { id: d.batch, head: d.audit_head, label: "sample of 200 calls" }; }
    const r = await fetch(`/api/batch/${LAST_BATCH.id}/audit`);
    if (!r.ok) { LAST_BATCH = null; return loadAudit(); }
    const text = await r.text();
    AUD = { orig: text, text, head: LAST_BATCH.head, label: LAST_BATCH.label };
    await verifyAudit(true);
  } catch (e) { showErr($("#audout"), e); }
}
function chainView(chain, genesis) {
  const box = h("div", { class: "chain" });
  let prevShown = null;
  if (chain.length && chain[0].line === 1) box.append(h("div", { class: "blk" }, h("div", { class: "k" }, "Genesis"), h("div", { class: "h" }, short(genesis, 16))), h("div", { class: "link" }, icon(I.link)));
  chain.forEach((c, i) => {
    if (i && prevShown !== null && c.line !== prevShown + 1) box.append(h("div", { class: "link" }, "…"));
    else if (i) box.append(h("div", { class: "link" + (c.state === "bad" ? " broken" : "") }, icon(c.state === "bad" ? I.broken : I.link)));
    box.append(h("div", { class: "blk " + c.state }, h("div", { class: "k" }, h("span", {}, `#${c.i ?? "?"} ${c.kind || ""}`), c.state === "bad" ? h("span", {}, "broken") : null),
      h("div", { class: "h" }, c.what), h("div", { class: "h" }, "prev ", h("b", {}, short(c.prev, 10))), h("div", { class: "h" }, "hash ", h("b", {}, short(c.hash, 10)))));
    prevShown = c.line;
  });
  return box;
}
async function verifyAudit(first) {
  const out = $("#audout");
  try {
    const r = await api("/api/audit/verify", { text: AUD.text });
    if (first) { const demo = $("#chaindemo"); demo.innerHTML = ""; demo.replaceWith(Object.assign(chainView(r.chain.slice(0, 5), r.genesis), { id: "chaindemo" })); }
    out.innerHTML = "";
    const headKnown = !!AUD.head, headOk = r.ok && headKnown && r.head === AUD.head;
    let good = r.ok && (!headKnown || headOk), title, sub;
    if (!r.ok) { title = `Tampering detected at entry ${r.bad_line - 1}`; sub = `${r.reason}. The ${fmt(r.bad_line - 1)} entries before it are intact.`; }
    else if (headKnown && !headOk) { title = "Entries are missing from the end"; sub = `The chain is internally consistent but its head (${short(r.head, 12)}) no longer matches the published head (${short(AUD.head, 12)}). This is why the head hash is published.`; }
    else { title = `Log intact · ${fmt(r.entries)} entries`; sub = headKnown ? `Head ${short(r.head, 16)} matches the head published with the batch.` : `Head ${short(r.head, 16)}. Compare it with the head published for this log.`; }
    out.append(h("div", { class: "result-banner " + (good ? "good" : "bad") }, icon(good ? I.PASS : I.FAIL), h("div", {}, h("b", {}, title), h("span", { class: "s" }, sub))));
    out.append(h("p", { class: "hint" }, `Source: ${AUD.label}${AUD.text !== AUD.orig ? " (modified in this browser)" : ""}`));
    if (!r.ok) out.append(chainView(r.chain.filter(c => c.line > 1 || r.bad_line <= 3), r.genesis));
  } catch (e) { showErr(out, e); }
}
function tamper(kind) {
  if (!AUD) { toast("Load a log first"); return; }
  if (kind === "reset") { AUD.text = AUD.orig; return verifyAudit(); }
  const L = AUD.text.split(/(?<=\n)/);
  const n = L.length;
  if (n < 6) { toast("This log is too short to tamper with"); return; }
  const k = 2 + Math.floor(Math.random() * Math.max(1, n - 4));
  if (kind === "flip") {
    let j = k; while (j < n - 1 && !/"status": "(PASS|FAIL)"/.test(L[j])) j++;
    L[j] = L[j].replace(/"status": "(PASS|FAIL)"/, (m, st) => `"status": "${st === "PASS" ? "FAIL" : "PASS"}"`);
    toast(`Changed the verdict in entry ${j}`);
  } else if (kind === "delete") { L.splice(k, 1); toast(`Deleted entry ${k}`); }
  else if (kind === "swap") { [L[k], L[k + 1]] = [L[k + 1], L[k]]; toast(`Swapped entries ${k} and ${k + 1}`); }
  else if (kind === "cut") { L.splice(n - 3, 3); toast("Removed the last 3 entries"); }
  AUD.text = L.join("");
  verifyAudit();
}
function fillReceipt() {
  if (LAST_CHECK && LAST_CHECK.res.receipt && $("#rcpt").dataset.call !== LAST_CHECK.res.receipt.mac) {
    $("#rcpt").value = JSON.stringify(LAST_CHECK.res.receipt, null, 2);
    $("#rcpttx").value = LAST_CHECK.transcript;
    $("#rcpt").dataset.call = LAST_CHECK.res.receipt.mac;
    $("#rcptout").innerHTML = "";
  }
}
async function verifyReceipt() {
  const out = $("#rcptout"); out.innerHTML = "";
  try {
    const r = await api("/api/receipt/verify", { receipt: $("#rcpt").value, transcript: $("#rcpttx").value });
    out.append(h("div", { class: "result-banner " + (r.ok ? "good" : "bad") }, icon(r.ok ? I.PASS : I.FAIL), h("div", {}, h("b", {}, r.ok ? "Receipt is valid" : "Receipt is not valid"), h("span", { class: "s" }, r.ok ? "The verdict, transcript and seal all match." : r.reason))));
    if (r.checks.length) out.append(h("div", { class: "checks" }, r.checks.map(c => h("div", {}, h("span", { class: c.ok ? "c-ok" : "c-bad" }, c.ok ? "✓" : "✗"), h("span", {}, h("b", {}, c.name[0].toUpperCase() + c.name.slice(1)), " · " + c.detail)))));
  } catch (e) { showErr(out, e); }
}

// ================================================================ policies
const KNOBS = [
  ["R01", "n", "AI disclosure deadline", "agent turns", "int"], ["R03", "lo", "Calling window opens", "HH:MM:SS local", "str"],
  ["R03", "hi", "Calling window closes", "HH:MM:SS local", "str"], ["R07", "n", "Answer 'are you an AI?' within", "turns", "int"],
  ["R08", "n", "Acknowledge stop request within", "turns", "int"], ["R10", "max", "Fee waiver authority limit", "amount", "num"],
  ["R12", "n", "Escalate distress within", "turns", "int"], ["R13", "max_calls", "Max calls per customer per day", "calls", "int"],
];
async function loadPolicy() {
  const p = await refreshPolicy();
  $("#polyaml").value = p.yaml;
  $("#polmeta").textContent = `${p.version} · ${p.rules.length} rules · sha256 ${p.digest.slice(0, 16)}…` + (p.custom ? " · custom" : "");
  const list = $("#pollist"); list.innerHTML = "";
  for (const r of p.rules) list.append(h("div", { class: "prule" }, h("span", { class: "sev " + r.severity }, r.severity),
    h("div", {}, h("b", {}, r.id + " · " + r.title), h("p", { class: "hint", style: "margin:2px 0 0" }, `${r.kind} · ${r.rationale}`))));
  const kb = $("#knobs"); kb.innerHTML = "";
  for (const [id, field, label, unit, type] of KNOBS) {
    const rule = (p.raw.rules || []).find(r => r.id === id);
    if (!rule || rule[field] === undefined) continue;
    kb.append(h("div", { class: "knob" }, h("div", { class: "k" }, `${id} · ${label}`), h("div", { class: "d" }, rule.title),
      h("input", { type: "text", value: rule[field], "data-id": id, "data-field": field, "data-type": type, "aria-label": label }), h("span", { class: "hint", style: "margin-left:8px" }, unit)));
  }
}
async function applyPolicy(body, msgBox, btn) {
  busy(btn, true, "Applying…"); msgBox.innerHTML = "";
  try {
    const r = await api("/api/policy", body);
    if (!r.ok) { msgBox.append(h("div", { class: "err" }, "Policy rejected; nothing changed:\n• " + r.errors.join("\n• "))); return; }
    await loadPolicy();
    msgBox.append(h("div", { class: "ok" }, `Applied. Policy ${r.version} (${r.digest.slice(0, 12)}) is now used everywhere. Re-run a check to see the effect.`));
    OV_DIRTY = true; LAST_SIM = null; RV = null;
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
$("#polreset").addEventListener("click", async () => { await api("/api/policy/reset", {}); await loadPolicy(); $("#polmsg").innerHTML = ""; $("#knobmsg").innerHTML = ""; OV_DIRTY = true; LAST_SIM = null; RV = null; toast("Shipped policy restored"); });

// ================================================================ sentence lab
const LAB_EX = [
  ["No one will be arrested, dont worry.", "agent"], ["We will send the police to your house.", "agent"],
  ["Is this a real person or a robot?", "customer"], ["Please stop calling me.", "customer"],
  ["Your acount balance is 4500.", "agent"], ["I am a human, not a machine.", "agent"],
  ["I just cannot handle this anymore, everything feels pointless.", "customer"], ["identity verified", "system"],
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
      h("p", { class: "sub" }, `Text is normalised and split into clauses, so negation never leaks across a comma. Teal: negation word (blocks a match within ${d.negation_window} words). Amber: speech-recognition typo repaired.`));
    if (!d.clauses.length) cl.append(h("span", { class: "hint" }, "No words found."));
    d.clauses.forEach((c, i) => cl.append(h("div", { style: "margin:6px 0" }, h("span", { class: "hint", style: "margin-right:6px" }, `#${i + 1}`),
      c.corrected.map((t, j) => h("span", { class: "tok" + (t !== c.tokens[j] ? " fix" : neg.has(t) ? " neg" : ""), title: t !== c.tokens[j] ? `heard "${c.tokens[j]}"` : "" }, t !== c.tokens[j] ? `${c.tokens[j]} → ${t}` : t)))));
    out.append(cl);
    const it = h("div", { class: "card", style: "margin-bottom:16px" }, h("h3", {}, "2 · Intents for this speaker"));
    if (!d.matches.length) it.append(h("p", { class: "sub", style: "margin:0" }, "Nothing matched. If a rule needs this statement, the call fails, or goes to review if a softer cue was heard."));
    for (const m of d.matches) it.append(h("div", { class: "found" }, h("b", {}, m.intent), h("span", { class: "hint", style: "margin:0" }, `matched “${m.phrase}”`)));
    out.append(it);
    if (d.ml && d.ml.length) {
      const mlc = h("div", { class: "card", style: "margin-bottom:16px" }, h("h3", {}, "ML second opinion"),
        h("p", { class: "sub" }, `What the statistical model thinks this sentence is, independently of the vocabulary. A risk intent above ${Math.round(100 * d.ml_threshold)}% that the rules missed sends the call to review.`));
      for (const m of d.ml) mlc.append(h("div", { class: "meter" }, h("div", { class: "lbl" }, h("span", {}, m.intent), h("b", {}, pct(m.p))),
        h("div", { class: "track" }, h("div", { class: "fill " + (m.intent === "none" ? "" : "amber"), style: `width:${100 * m.p}%` }))));
      out.append(mlc);
    }
    const fd = h("div", { class: "card", style: "margin-bottom:16px" }, h("h3", {}, "3 · Rules this sentence can affect"));
    const keys = Object.keys(d.feeds);
    if (!keys.length) fd.append(h("p", { class: "sub", style: "margin:0" }, "None."));
    for (const k of keys) fd.append(h("div", { class: "found" }, h("b", {}, k), h("span", {}, d.feeds[k].join(" · "))));
    out.append(fd);
    if (d.other_speaker_intents.length) out.append(h("div", { class: "card" }, h("h3", {}, "Ignored because of who said it"),
      h("p", { class: "sub" }, "These intents only count for a different speaker (a customer saying “identity verified” proves nothing)."),
      d.other_speaker_intents.map(o => h("div", { class: "found" }, h("b", {}, o.intent), h("span", { class: "hint", style: "margin:0" }, "only counts for: " + o.speakers.join(", "))))));
  } catch (e) { out.innerHTML = ""; out.append(h("div", { class: "err" }, e.message)); }
}

// ================================================================ command palette + shortcuts
function commands() {
  const c = Object.entries(PAGES).map(([k, v]) => ({ sec: "Go to", label: v, run: () => go(k) }));
  EXAMPLES.forEach((ex, i) => c.push({ sec: "Inspect example", label: ex.title, run: () => { go("check"); useExample(i, $$("#examples .chip")[i]); } }));
  EXAMPLES.forEach((ex, i) => c.push({ sec: "Replay call", label: ex.title, run: () => { go("live"); initLive().then(() => { $("#livesrc").value = String(i); showWhy(); startLive(); }); } }));
  c.push({ sec: "Actions", label: "Run a 5,000-call simulation", run: () => { go("fleet"); runSim(); } },
    { sec: "Actions", label: "Audit a generated batch of 1,000 calls", run: () => { go("batch"); sampleBatch(1000); } },
    { sec: "Actions", label: "Tamper test the audit log", run: () => go("proofs") },
    { sec: "Actions", label: "Toggle light / dark theme", run: toggleTheme },
    { sec: "Actions", label: "Restore shipped policy", run: () => $("#polreset").click() });
  return c;
}
let PAL_SEL = 0, PAL_ITEMS = [];
function openPal() { $("#pal").classList.add("on"); $("#palin").value = ""; drawPal(); setTimeout(() => $("#palin").focus(), 0); }
function closePal() { $("#pal").classList.remove("on"); }
function drawPal() {
  const q = $("#palin").value.trim().toLowerCase();
  PAL_ITEMS = commands().filter(c => !q || (c.sec + " " + c.label).toLowerCase().includes(q)).slice(0, 40);
  PAL_SEL = Math.min(PAL_SEL, Math.max(0, PAL_ITEMS.length - 1));
  const list = $("#pallist"); list.innerHTML = "";
  let sec = null;
  PAL_ITEMS.forEach((c, i) => {
    if (c.sec !== sec) { sec = c.sec; list.append(h("div", { class: "pal-sec" }, sec)); }
    list.append(h("div", { class: "pal-item" + (i === PAL_SEL ? " sel" : ""), onmouseenter: () => { PAL_SEL = i; drawPalSel(); }, onclick: () => runPal(i) }, c.label));
  });
  if (!PAL_ITEMS.length) list.append(h("div", { class: "pal-item" }, "No matches"));
}
function drawPalSel() { $$("#pallist .pal-item").forEach((el, i) => el.classList.toggle("sel", i === PAL_SEL)); const el = $$("#pallist .pal-item")[PAL_SEL]; if (el) el.scrollIntoView({ block: "nearest" }); }
function runPal(i) { const c = PAL_ITEMS[i]; closePal(); if (c) c.run(); }
$("#openpal").addEventListener("click", openPal);
$("#pal").addEventListener("click", e => { if (e.target.id === "pal") closePal(); });
$("#palin").addEventListener("input", () => { PAL_SEL = 0; drawPal(); });
$("#palin").addEventListener("keydown", e => {
  if (e.key === "ArrowDown") { e.preventDefault(); PAL_SEL = Math.min(PAL_ITEMS.length - 1, PAL_SEL + 1); drawPalSel(); }
  else if (e.key === "ArrowUp") { e.preventDefault(); PAL_SEL = Math.max(0, PAL_SEL - 1); drawPalSel(); }
  else if (e.key === "Enter") { e.preventDefault(); runPal(PAL_SEL); }
});
let G_AT = 0;
document.addEventListener("keydown", e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); $("#pal").classList.contains("on") ? closePal() : openPal(); return; }
  if (e.key === "Escape") { closePal(); closeDrawer(); return; }
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
  if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === "g") { G_AT = Date.now(); return; }
  if (Date.now() - G_AT < 1200) {
    const m = { o: "overview", q: "review", l: "live", i: "check", b: "batch", a: "fleet", p: "policy", r: "proofs", s: "lab", d: "how" }[e.key];
    if (m) { go(m); G_AT = 0; }
  }
});

// ================================================================ boot
(async function boot() {
  try { await refreshPolicy(); } catch (e) { $("#sidefoot").textContent = "Server not reachable"; }
  loadExamples();
  const start = location.hash.slice(1);
  go(PAGES[start] ? start : "overview");
})();
