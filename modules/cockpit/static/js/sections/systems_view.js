// ═══════════════════════════════════════════════════════════════════════════
// sections/systems_view.js — Systems › Systems, the tab's first screen
// (cockpit redesign §5.5, phase 2b, 2026-12-04).
//
// His words: "the systems that we have I need to arrange in a nicer way like
// these are system groups by gmail watcher like wise emails and everything".
//
//   · one line on top: what needs a look, each name opens its system
//   · one card per family — by the door the data comes in through (an inbox,
//     an API, a file you upload) — problems first, then rows by severity:
//     status dot · plain name + what is wrong · reads · runs · feeds (each a
//     link to the page) · newest data / last run · Run
//   · Client automations from Ops incidents: stuck vs new per client, and
//     what fixed itself in 7 days — every number opens its incidents
//
// Reader: /api/systems (modules/cockpit/systems.py) — the catalogue, with each
// row's state computed by the same engine as the old Health list. Run is the
// allowlisted /api/rerun kick, through upwork.js's runButton (it starts the
// job, waits for its run row, toasts what happened, re-reads the tab).
// `—` = not measured; a 0 here is a counted zero. Nothing on this page sends
// anything to anyone.
// ═══════════════════════════════════════════════════════════════════════════

"use strict";

import { el, append, fmt, icon, emptyState, table, linkNum, extLink, btn, pill } from "../ui.js";
import { openDrill } from "../drill.js";
import { runButton } from "./upwork.js";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "4 Dec" from any ISO-ish date */
function dayWords(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ""));
  return m ? `${Number(m[3])} ${MONTHS[Number(m[2]) - 1]}` : "—";
}

/** hours → "40 min" / "7 h" / "3 days" — the server's age_words, same rule */
export function ago(h) {
  if (h == null) return "—";
  if (h < 1) return `${Math.max(1, Math.round(h * 60))} min`;
  if (h < 48) return `${Math.round(h)} h`;
  return `${Math.round(h / 24)} days`;
}

/** a time worth reading as a date once it is old: "2 h ago" / "27 Nov" */
function when(h, day) {
  if (h != null && h < 48) return `${ago(h)} ago`;
  return day ? dayWords(day) : h != null ? `${ago(h)} ago` : "—";
}

/** "2026-12-02 — subject" → "2 Dec — subject" */
const sampleWords = (s) => String(s || "").replace(/^(\d{4}-\d{2}-\d{2})/, (d) => dayWords(d));

const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;

export function groupedBadge(cat) {
  const n = ((cat && cat.attention) || []).length;
  return n ? el("span", "n warn", String(n)) : null;
}

const ATTENTION = ["down", "never", "late", "silent", "check", "teach"];

/** the header's counts, each one opening the systems behind it (every figure drills) */
export function ledeParts(cat, ctx) {
  if (cat.__error) return ["The systems could not be read — the other views below still work."];
  const c = cat.counts || {};
  const all = (cat.families || []).flatMap((f) => f.rows);
  const att = all.filter((r) => ATTENTION.includes(r.state));
  const loud = att.some((r) => r.state !== "teach");
  const n = (text, title, rows, tone) => el("button", {
    class: "linknum sy-ln" + (tone ? " " + tone : ""), type: "button",
    attrs: { "aria-label": `${title}: the systems behind it` },
    on: { click: () => listDrill(title, rows, ctx) },
  }, text);
  return [
    n(`${fmt.num(cat.total || 0)} systems`, "Every system", all), ", grouped by where their data comes from · ",
    n(`${fmt.num(c.up || 0)} up`, "Up", all.filter((r) => r.state === "up"), "ok"),
    att.length ? [" · ", n(`${att.length} need${att.length === 1 ? "s" : ""} a look`, "Need a look", att, loud ? "bad" : null)] : "",
    c.paused ? [" · ", n(`${c.paused} paused`, "Paused", all.filter((r) => r.state === "paused"))] : "",
  ];
}

function listDrill(title, rows, ctx) {
  openDrill({
    title,
    subtitle: "click a system to open it",
    rows,
    columns: [
      { key: "name", label: "System", render: (r) => el("button", { class: "linkname", type: "button",
        on: { click: () => rowDrill(r, ctx) } }, r.name) },
      { key: "family_name", label: "Where its data comes from" },
      { key: "state_word", label: "State", render: (r) => el("span", "sy-state " + r.tone, r.state_word) },
      { key: "runs", label: "Runs" },
      { key: "last_success_age_hours", label: "Last good run", num: true,
        render: (r) => (r.always_on ? "always on" : r.last_success_age_hours == null ? null : `${ago(r.last_success_age_hours)} ago`) },
    ],
    search: (r) => `${r.name} ${r.family_name} ${r.state_word}`,
    facets: [{ label: "family", allLabel: "All families", of: (r) => r.family_name }],
    emptyText: "None.",
  });
}

/* ── the view ────────────────────────────────────────────────────────────── */

export function groupedView(cat, ctx) {
  if (cat.__error) {
    return el("div", "errstate", `The systems could not be read: ${cat.__error}. Nothing was changed;`
      + " Run log, AI spend and the old lists still work.");
  }
  const rows = {};
  (cat.families || []).forEach((f) => f.rows.forEach((r) => { rows[r.id] = r; }));
  const open = (id) => { if (rows[id]) rowDrill(rows[id], ctx); };
  return el("div", "sy", [
    attentionLine(cat, open),
    ...(cat.families || []).map((f) => familyCard(f, ctx)),
    automationsCard(cat.automations || {}),
    el("p", "sy-foot", [
      legendDot("ok", "up"), legendDot("warn", "late, silent or needs a look"),
      legendDot("bad", "down or never ran"), legendDot("info", "to teach"),
      legendDot("off", "paused"),
      el("span", null, "Times are IST. Run starts a job now — only the ones that are safe to run"
        + " twice; nothing here sends anything to a client."),
    ]),
  ]);
}

function legendDot(tone, words) {
  return el("span", "sy-leg", [el("i", "sy-dot " + tone), words]);
}

/* ── the line on top ─────────────────────────────────────────────────────── */

function attentionLine(cat, open) {
  const att = cat.attention || [];
  const c = cat.counts || {};
  if (!att.length) {
    return el("div", "sy-top good", [icon("circle-check", { size: 16 }), el("div", null, [
      el("b", null, "Every system is up. "),
      `${plural(c.up || 0, "system")} on time and reading what they should`
        + (c.paused ? `; ${c.paused} paused on purpose.` : "."),
    ])]);
  }
  const loud = att.some((a) => a.state !== "teach");
  const parts = [];
  att.forEach((a, i) => {
    if (i) parts.push("; ");
    // "Job scanner (down): last run failed" — his words for the state, then why
    parts.push(el("button", {
      class: "sy-jump", type: "button",
      attrs: { title: `open ${a.name}` }, on: { click: () => open(a.id) },
    }, a.name), ` (${a.state_word.toLowerCase()})${a.phrase ? ": " + a.phrase : ""}`);
  });
  return el("div", "sy-top " + (loud ? "warn" : "info"), [
    icon(loud ? "alert-triangle" : "info", { size: 16 }),
    el("div", null, [el("b", null, `${att.length} need${att.length === 1 ? "s" : ""} a look: `), ...parts, "."]),
  ]);
}

/* ── one family ──────────────────────────────────────────────────────────── */

function familyCard(f, ctx) {
  const head = el("div", "sy-fh", [
    el("div", "sy-ficon", icon(f.icon || "cpu", { size: 17 })),
    el("div", "sy-fname", [el("h3", null, f.name), el("div", "sy-fread", [f.reads, f.blurb ? ` · ${f.blurb}` : ""])]),
    el("span", "sy-pill " + ((f.pill || {}).tone || ""), (f.pill || {}).text || ""),
  ]);
  const cols = el("div", { class: "sy-cols", attrs: { "aria-hidden": "true" } },
    ["", "System", "Reads", "Runs", "Feeds", "Latest", ""].map((h) => el("span", null, h)));
  return el("section", { class: "sy-fam", attrs: { "aria-label": f.name } },
    [head, cols, ...f.rows.map((r) => rowEl(r, ctx))]);
}

function rowEl(r, ctx) {
  const name = el("button", {
    class: "sy-name", type: "button",
    attrs: { "aria-label": `${r.name}: ${r.state_word} — details and last runs` },
    on: { click: () => rowDrill(r, ctx) },
  }, r.name);
  const sub = [];
  if (r.state !== "up") {
    sub.push(el("div", "sy-state " + r.tone, [el("b", null, r.state_word), r.phrase ? ` — ${r.phrase}` : ""]));
  }
  const first = (r.reasons || [])[0] || {};
  (first.samples || []).forEach((s) => sub.push(el("div", "sy-quote", `“${sampleWords(s)}”`)));
  if (r.state === "down" && first.detail) sub.push(el("div", "sy-quote", first.detail));
  if (r.note) sub.push(el("div", "sy-note", r.note));
  if ((r.warnings || []).length) {
    const n = r.warnings.reduce((s, w) => s + (w.n || 0), 0);
    sub.push(el("button", { class: "sy-warnlink", type: "button", on: { click: () => rowDrill(r, ctx) } },
      `${plural(n, "warning")} on the last run`));
  }
  return el("div", { class: "sy-row" + (["warn", "bad", "info"].includes(r.tone) ? " attn " + r.tone : ""), dataset: { sys: r.id } }, [
    el("i", { class: "sy-dot " + r.tone, attrs: { title: r.state_word, "aria-hidden": "true" } }),
    el("div", "sy-who", [name, ...sub]),
    el("div", "sy-cell sy-reads", [el("span", "sy-k", "Reads "), r.reads || "—"]),
    el("div", "sy-cell sy-runs", [el("span", "sy-k", "Runs "), r.runs || "—"]),
    el("div", "sy-cell", [el("span", "sy-k", "Feeds "), feedsEl(r, ctx)]),
    lastCell(r),
    runCell(r, ctx),
  ]);
}

function feedsEl(r, ctx) {
  const chips = (r.feeds || []).map((f) => el("button", {
    class: "sy-feed", type: "button", attrs: { title: `open ${f.label}` },
    on: { click: () => ctx.navigate(f.page, f.view ? { view: f.view } : undefined) },
  }, f.label));
  return el("div", "sy-feeds", [...chips, r.feeds_also ? el("span", "sy-also", r.feeds_also) : null,
    !chips.length && !r.feeds_also ? "—" : null]);
}

/** newest data (if this system has one) over the last good run */
function lastCell(r) {
  if (r.always_on) return el("div", "sy-last", [el("div", null, "serving"), el("div", "sy-muted", "this page")]);
  const d = r.data;
  const ran = r.last_success_age_hours;
  // "ran" is the last GOOD run (the engine's last success); on a row that is
  // down or late that needs saying, or "ran 12 min ago" reads like a contradiction
  const runLine = r.running ? "running now"
    : ran == null ? (r.manual ? "nothing imported" : "never ran")
      : `${r.manual ? "imported" : r.state === "down" || r.state === "late" ? "good run" : "ran"} ${when(ran, null)}`;
  if (d && (d.at || d.day)) {
    const quiet = d.quiet_hours && d.age_hours != null && d.age_hours > d.quiet_hours;
    return el("div", { class: "sy-last", attrs: { title: `${d.what}: ${dayWords(d.day)}${d.quiet_hours ? ` · silent after ${ago(d.quiet_hours)} without one` : ""}` } }, [
      el("div", quiet ? "sy-warnv" : null, `${d.noun || "data"} ${when(d.age_hours, d.day)}`),
      el("div", "sy-muted", runLine),
    ]);
  }
  if (d && d.quiet_hours) {          // a data check with nothing to show: say so, not 0
    return el("div", "sy-last", [el("div", "sy-warnv", `no ${d.noun || "data"} yet`), el("div", "sy-muted", runLine)]);
  }
  return el("div", "sy-last", [el("div", null, runLine),
    r.freshness_words && !r.paused ? el("div", "sy-muted", `late after ${r.freshness_words}`) : null]);
}

function runCell(r, ctx) {
  if (r.run) {
    return el("div", "sy-run", runButton(ctx, {}, r.task, "Run", { quiet: true, variant: "ghost" }));
  }
  if (r.manual) {
    return el("div", "sy-run", btn("Upload", () => ctx.navigate("money", { view: "statements" }),
      { sm: true, variant: "ghost", icon: "upload", title: r.run_note || "upload a statement" }));
  }
  const short = r.paused ? (r.paused_word || "paused").toLowerCase() : r.always_on ? "—" : "on schedule";
  return el("div", "sy-run", el("span", { class: "sy-norun", attrs: { title: r.run_note || "" } }, [
    short, el("span", "sr-only", r.run_note ? ` — ${r.run_note}` : ""),
  ]));
}

/* ── one system's details: everything about it, and its last runs ───────── */

function fact(label, value) {
  if (value == null || value === "" || (Array.isArray(value) && !value.length)) return null;
  return el("div", "sy-fact", [el("div", "sy-fk", label), el("div", "sy-fv", value)]);
}

function rowDrill(r, ctx) {
  const d = r.data;
  const reasons = (r.reasons || []);
  const status = el("div", null, [
    pill(r.state_word, { ok: "green", warn: "amber", bad: "red", info: "info", off: "outline" }[r.tone] || "outline"),
    r.phrase ? ` ${r.phrase}` : r.state === "up" ? " ran on time and read what it should" : "",
  ]);
  const more = reasons.slice(1).map((x) => el("div", "sy-muted", `also: ${x.words}`));
  if (reasons[0] && reasons[0].config && reasons[0].config !== reasons[0].words) {
    more.push(el("div", "sy-muted", `config says: ${reasons[0].config}`));
  }
  const samples = reasons.flatMap((x) => (x.samples || []).map((s) => el("div", "sy-quote", `“${sampleWords(s)}”`)));
  const warns = (r.warnings || []).map((w) => el("div", null, [
    el("b", null, `${w.words} ×${w.n}`),
    ...(w.examples || []).map((e) => el("div", "sy-quote", e)),
  ]));
  const lastRun = r.last_run;
  const note = el("div", "sy-facts", [
    fact("Status", [status, ...more, ...samples]),
    fact("Reads", r.reads),
    fact("Runs", `${r.runs}${r.runs && /\d:\d/.test(r.runs) ? " (IST)" : ""}`),
    fact("Feeds", feedsEl(r, ctx)),
    fact("Why it matters", r.why),
    fact("Late after", r.freshness_words ? `${r.freshness_words} without a good run` : null),
    d ? fact(d.what.charAt(0).toUpperCase() + d.what.slice(1),
      (d.at ? `${dayWords(d.day)}${d.age_hours != null ? ` · ${ago(d.age_hours)} ago` : ""}` : "none yet")
        + (d.quiet_hours ? ` · silent after ${ago(d.quiet_hours)} without one` : " · shown, never judged")) : null,
    fact("Last good run", r.last_success ? `${fmt.dateTime(r.last_success)} · ${ago(r.last_success_age_hours)} ago` : (r.always_on ? null : "never")),
    fact("Run", r.run ? "allowed — the Run button starts it now" : r.run_note),
    fact("Warnings on the last run", warns.length ? warns : null),
    fact("Note", r.note),
    fact("Job", el("span", "mono small", [r.label || "no launchd job", r.task ? ` · ${r.task}` : ""])),
    lastRun ? el("div", "sy-drillact", btn("Open its last run in the run log", () => ctx.navigate("activity", {
      view: "today", day: String(lastRun.started_at || "").slice(0, 10), run: String(lastRun.id),
    }), { sm: true, icon: "arrow-up-right" })) : null,
  ]);
  openDrill({
    title: r.name,
    subtitle: r.family_name ? `${r.state_word} · ${r.family_name}` : r.state_word,
    note,
    rows: r.recent_runs || [],
    total: r.runs_total || 0,
    columns: [
      { key: "started_at", label: "Started", render: (x) => el("span", "nowrap", fmt.dateTimeShort(x.started_at)) },
      { key: "status", label: "Status", render: (x) => pill(String(x.status || "").replace(/_/g, " "),
        x.status === "completed" ? "green" : x.status === "failed" ? "red" : x.status === "running" ? "info" : "outline") },
      { key: "duration_ms", label: "Took", num: true, render: (x) => (x.duration_ms == null ? null : fmt.duration(x.duration_ms / 1000)) },
      { key: "summary", label: "What it did", render: (x) => (x.error ? el("span", "neg", x.error) : x.summary || (x.status === "skipped_empty" ? "nothing new" : null)) },
    ],
    time: (x) => x.started_at,
    capNote: (r.recent_runs || []).length < (r.runs_total || 0)
      ? `The last ${(r.recent_runs || []).length} of its ${fmt.num(r.runs_total)} runs, newest first — every one is in the Run log.`
      : null,
    emptyText: r.manual ? "Statements are imported by hand, so there is no run log — Money › Statements lists every file."
      : r.always_on ? "The cockpit is always on; it writes no runs." : "This system has never run.",
  });
}

/* ── client automations (Ops incidents) ──────────────────────────────────── */

const INC_COLS = [
  { key: "client", label: "Client" },
  { key: "automation", label: "Automation" },
  { key: "since", label: "Failing since", render: (x) => el("span", "nowrap", fmt.dateTimeShort(x.since)) },
  { key: "age_hours", label: "For", num: true, render: (x) => (x.age_hours == null ? null : ago(x.age_hours)) },
  { key: "error", label: "Error", render: (x) => (x.error ? el("span", "small", x.error) : null) },
  { key: "url", label: "", render: (x) => (x.url ? extLink(x.url, "Ops") : null) },
];
const FIX_COLS = [
  { key: "client", label: "Client" },
  { key: "automation", label: "Automation" },
  { key: "since", label: "Failed", render: (x) => el("span", "nowrap", fmt.dateTimeShort(x.since)) },
  { key: "resolved_at", label: "Fixed", render: (x) => el("span", "nowrap", fmt.dateTimeShort(x.resolved_at)) },
  { key: "hours_to_fix", label: "Took", num: true, render: (x) => (x.hours_to_fix == null ? null : ago(x.hours_to_fix)) },
  { key: "closed_how", label: "How", render: (x) => x.closed_how || null },
];

function incidentsDrill(title, rows, kind, a) {
  const fixed = kind === "fixed_7d";
  openDrill({
    title,
    subtitle: fixed ? "closed in the last 7 days, newest first"
      : kind === "stuck" ? `open more than ${a.stuck_hours} h — the ones that need someone`
        : `open less than ${a.stuck_hours} h — most close on their own`,
    rows,
    columns: fixed ? FIX_COLS : INC_COLS,
    time: (x) => (fixed ? x.resolved_at : x.since),
    search: (x) => `${x.client} ${x.automation} ${x.error || ""}`,
    facets: [{ label: "client", allLabel: "All clients", of: (x) => x.client }],
    note: "One row is one incident: Ops groups every Make failure of an automation into one, until it runs"
      + " clean again. Read from Ops (GET only) by the Ops sync.",
    emptyText: "None.",
  });
}

function automationsCard(a) {
  const head = el("div", "sy-fh", [
    el("div", "sy-ficon", icon("zap", { size: 17 })),
    el("div", "sy-fname", [el("h3", null, "Client automations"),
      el("div", "sy-fread", "Your clients' Make scenarios, as Ops sees them · one incident per failing automation")]),
    a.available ? el("span", "sy-pill " + (a.stuck ? "bad" : a.new ? "warn" : "ok"),
      a.stuck ? `${a.stuck} stuck` : a.new ? `${a.new} new` : "none open") : null,
  ]);
  if (!a.available) {
    return el("section", "sy-fam", [head, el("div", "sy-autobody",
      emptyState(`— not measured: ${a.why || "Ops has not been read yet"}.`, { icon: "info" }))]);
  }
  const withClient = (b, list) => list.map((x) => ({ ...x, client: b.name }));
  const all = (kind) => (a.clients || []).flatMap((b) => withClient(b, b[kind] || []));
  const num = (n, title, rows, kind, label) => (n
    ? linkNum(fmt.num(n), () => incidentsDrill(title, rows, kind, a), { label })
    : el("span", "sy-zero", "0"));
  const summary = el("div", "sy-autosum", [
    el("div", null, [
      num(a.stuck, "Stuck more than 2 days", all("stuck"), "stuck", `the ${a.stuck} stuck automations`),
      el("span", null, ` stuck more than ${Math.round(a.stuck_hours / 24)} days · `),
      num(a.new, "New — less than 2 days", all("new"), "new", `the ${a.new} new incidents`),
      el("span", null, " new · "),
      num(a.fixed_7d, "Fixed in the last 7 days", all("fixed_7d"), "fixed_7d", `the ${a.fixed_7d} fixed incidents`),
      el("span", null, " fixed themselves in 7 days"
        + (a.median_hours_to_fix != null ? ` (median ${ago(a.median_hours_to_fix)} to fix)` : "")),
    ]),
    el("div", "sy-muted", a.last_read_age_hours != null ? `Ops read ${ago(a.last_read_age_hours)} ago` : "Ops: not read yet"),
  ]);
  const tbl = table({
    columns: [
      { key: "name", label: "Client", render: (b) => el("span", null, [b.name,
        b.matched ? null : el("span", "sy-unm", " not matched to a client"),
        b.ops_name && b.ops_name !== b.name ? el("span", "sy-muted", ` · “${b.ops_name}” in Ops`) : null]) },
      { key: "stuck", label: `Stuck > ${Math.round(a.stuck_hours / 24)} days`, num: true,
        render: (b) => num(b.stuck.length, `${b.name} — stuck`, withClient(b, b.stuck), "stuck", `${b.name}: ${b.stuck.length} stuck`) },
      { key: "new", label: "New", num: true,
        render: (b) => num(b.new.length, `${b.name} — new`, withClient(b, b.new), "new", `${b.name}: ${b.new.length} new`) },
      { key: "fixed_7d", label: "Fixed, 7 days", num: true,
        render: (b) => num(b.fixed_7d.length, `${b.name} — fixed in 7 days`, withClient(b, b.fixed_7d), "fixed_7d", `${b.name}: ${b.fixed_7d.length} fixed`) },
      { key: "url", label: "", render: (b) => (b.url ? extLink(b.url, "Ops") : null) },
    ],
    rows: a.clients || [],
    empty: "No client automation has failed since Ops was first read.",
  });
  return el("section", { class: "sy-fam", attrs: { "aria-label": "Client automations" } },
    [head, el("div", "sy-autobody", [summary, tbl])]);
}
