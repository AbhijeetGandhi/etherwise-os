// ═══════════════════════════════════════════════════════════════════════════
// Team — "who's doing what?" (the cockpit redesign, phase 3, 2026-12-05).
// Spec: etherwise-v3-cockpit-redesign-2026-12.md §2, the Team row: "Joining
// now (onboarding steps), open job posts, hours per person, payroll per month
// (totals only)".
//
//   Joining now      offers accepted on Upwork (his own posts) + the directory's
//                    "Pending Start"; each step ticked only on evidence — hover
//                    a step for what was seen, click a ticked one for the mail.
//                    Under each Upwork hire, THEIR CHAT (2026-12-05, his "are
//                    you not checking the upwork chats"): the last message —
//                    who, when, its first line — and who owes the reply (you, a
//                    named teammate like Jay, them, or nobody). Message text is
//                    untrusted participant content: it is only ever set as
//                    text, and arrives as a snippet (no link, email or amount).
//   Open job posts   Upwork's own counts; every count opens the applicants
//   Hours per person Ops, by work day: 13 weeks (hover = by client, click =
//                    the entries), this week, last week, 6 full weeks, what
//                    each person has open in Ops, weekdays with nothing logged
//   Payroll          monthly TOTALS from the Money tab's rows; a month opens
//                    Money › Transactions, where payroll is one line per month
//
// Reader: /api/team (+ /api/team/person, the drill) — modules/cockpit/team.py.
// LAWS: `—` = not measured, 0 = a real zero and says why · every figure
// drills · individual pay is never on this page (no salary, no bid, no row).
// Nothing here sends, changes or writes anything.
// ═══════════════════════════════════════════════════════════════════════════
"use strict";

import { el, append, esc, fmt, kpi, emptyState, icon, withBusy, toast, qstr } from "../ui.js";
import { openDrill } from "../drill.js";
import { barChart, money } from "../viz.js";
import { txLink } from "./money_tx.js";

export const meta = { title: "Team", hint: "who's doing what?" };

/* ── formatting ───────────────────────────────────────────────────────────── */
const DAY = (iso) => (iso ? new Date(String(iso).slice(0, 10) + "T12:00:00")
  .toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "—");
const WEEKDAY = (iso) => (iso ? new Date(String(iso).slice(0, 10) + "T12:00:00")
  .toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" }) : "—");
const MON = (m) => new Date(m + "-15T12:00:00").toLocaleDateString("en-GB", { month: "short" });
const MONY = (m) => new Date(String(m).slice(0, 7) + "-15T12:00:00").toLocaleDateString("en-GB", { month: "long", year: "numeric" });
const MONSHORT = (iso) => new Date(String(iso).slice(0, 7) + "-15T12:00:00").toLocaleDateString("en-GB", { month: "short", year: "numeric" });
/** "38.5" — one decimal, a real zero is "0" */
const hNum = (v) => (v == null ? "—" : v === 0 ? "0"
  : Number(v).toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 }));
const H = (v) => (v == null ? "—" : hNum(v) + " h");
/** the Ops sync's own wall clock ("2026-12-05 01:07:05", IST) → "5 Dec 01:07" */
const STAMP = (s) => (s ? `${DAY(s)} ${String(s).slice(11, 16)}`.trim() : "—");
const first = (name) => String(name || "").split(/\s+/)[0];
const plural = (n, one, many) => `${fmt.num(n)} ${n === 1 ? one : (many || one + "s")}`;
const sum = (xs) => xs.reduce((a, b) => a + (Number(b) || 0), 0);

function card(title, sub, body, act, cls) {
  return el("div", "hm-card" + (cls ? " " + cls : ""), [
    el("div", "hm-ch", [el("h3", null, title), sub ? el("span", "sub", sub) : null, act || null]),
    ...[].concat(body),
  ]);
}

function actBtn(label, onClick, title) {
  return el("button", { class: "act", type: "button", attrs: title ? { title } : {}, on: { click: onClick } }, label);
}

/* ══════════════════════════════════════════════════════════════════════════
   RENDER
   ══════════════════════════════════════════════════════════════════════════ */
export async function render(root, ctx) {
  const d = await ctx.api("/api/team");
  const loose = d.loose_ends || [];
  append(root,
    el("div", "tm-head", [
      el("div", null, [
        el("h1", null, "Team"),
        el("p", null, "Who's joining, who's hiring, what the team is logging in Ops — and what payroll costs, as monthly totals."),
      ]),
      el("span", "tm-asof", `Ops read ${STAMP(d.hours_as_of)}`
        + (d.payroll && d.payroll.ledger_as_of ? ` · ledger as of ${DAY(d.payroll.ledger_as_of)}` : "")),
    ]),
    kpiStrip(d, ctx),
    el("div", "tm-grid top", [joiningCard(d, ctx), postsCard(d, ctx)]),
    hoursCard(d, ctx),
    el("div", "tm-grid " + (loose.length ? "split" : "one"), [
      payrollCard(d, ctx),
      loose.length ? looseCard(loose) : null,
    ]),
  );
}

/* ── the four figures on top, each opening its rows ───────────────────────── */
function kpiStrip(d, ctx) {
  const wrap = el("div", "tm-kpis");
  const J = d.joining.people || [];
  const done = sum(J.map((p) => p.done)), total = sum(J.map((p) => p.total));
  const waiting = (d.joining.chats || {}).waiting_on_you || 0;
  wrap.appendChild(kpi({
    label: "Joining now",
    value: fmt.num(J.length),
    sub: J.length
      ? `${done} of ${total} onboarding steps done · ${J.map((p) => first(p.name)).join(", ")}`
        + (waiting ? ` · ${plural(waiting, "hire")} waiting on your reply` : "")
      : `a real zero — no offer accepted in the last ${d.rules.joining_days} days`,
    onClick: J.length ? () => drillSteps(J) : null,
  }));

  const P = d.posts || {};
  const open = P.open || [];
  wrap.appendChild(kpi({
    label: "Open job posts",
    value: P.available ? fmt.num(open.length) : null,
    unmeasured: !P.available,
    sub: !P.available ? "the hiring rail has not run on this database — not a zero"
      : open.length ? `${fmt.num(sum(open.map((p) => p.applied)))} applied · ${fmt.num(sum(open.map((p) => p.not_opened)))} not opened · `
        + `${fmt.num(sum(open.map((p) => p.hired)))} hired (Upwork's counts)`
        : "a real zero — none of your posts is open on Upwork",
    onClick: P.available && open.length ? () => drillPosts(open) : null,
  }));

  const W = d.team_week || [], last = W[W.length - 2], now = W[W.length - 1];
  const logged = (d.people || []).filter((p) => (p.last_week || 0) > 0);
  wrap.appendChild(kpi({
    label: "Hours, last full week",
    value: H(last),
    unmeasured: last == null,
    sub: last == null ? "Ops has not synced to this database — not a zero"
      : `${plural(logged.length, "person", "people")} logged · this week so far ${H(now)} · Home's “Team hours logged”`,
    onClick: last == null ? null : () => drillLastWeek(d),
  }));

  const pay = d.payroll || {};
  if (pay.blocked) {
    wrap.appendChild(kpi({ label: "Payroll", value: null, unmeasured: true,
      sub: `hidden while the finance doctor is ${pay.doctor || "RED"}` }));
  } else {
    const ms = pay.months || [];
    const lm = ms[ms.length - 2];
    wrap.appendChild(kpi({
      label: lm ? `Payroll · ${MON(lm.m)}` : "Payroll",
      value: lm ? money.usd(Math.abs(lm.usd), true) : null,
      unmeasured: !lm,
      sub: lm ? `all salaries, summed${lm.share != null ? ` · ${lm.share}% of ${MON(lm.m)}'s money in` : ""} · individual pay stays in Payroll`
        : "no payroll rows in the ledger",
      onClick: lm ? () => goPayroll(ctx, lm.m) : null,
    }));
  }
  return wrap;
}

/* ══════════════════════════════════════════════════════════════════════════
   JOINING NOW
   ══════════════════════════════════════════════════════════════════════════ */
const STEP_TONE = { done: "good", open: "", you: "info", unknown: "none" };

function stepChip(s) {
  // "not sent" is a fact the chat settled (no NDA in it since the hire), not a pending step
  const tone = s.state === "open" && s.note === "not sent" ? "warn" : (STEP_TONE[s.state] != null ? STEP_TONE[s.state] : "");
  const glyph = s.state === "done" ? icon("check", { size: 12 }) : s.state === "you" ? icon("user", { size: 12 }) : null;
  const text = s.label + (s.state === "done" && s.at ? ` · ${DAY(s.at)}` : "") + (s.state === "you" ? " · yours" : "")
    + (s.state !== "done" && s.note ? ` · ${s.note}` : "");
  const why = [s.state === "open" && !s.note ? "Not done yet." : null, s.evidence, s.connect].filter(Boolean).join(" ");
  if (s.link) {
    // a step opens what it was read from: the mail, the Ops task, or the Upwork chat
    return el("a", { class: `hm-chip tm-step ${tone}`, href: s.link, target: "_blank", rel: "noopener",
      attrs: { title: why + " — opens it" } }, [glyph, text]);
  }
  return el("span", { class: `hm-chip tm-step ${tone}`, attrs: { title: why, tabindex: "0" } }, [glyph, text]);
}

/* ── the Upwork chat with a hire ─────────────────────────────────────────────
   Who owes the reply, the last message (who, when, its first line), and what
   happened since the hire. Every string is TEXT — a message is untrusted
   participant content and is never put into html. */
function turnWords(c) {
  const t = c.turn || {};
  if (t.owes === "you") return `Waiting on you since ${DAY(t.since)}${t.days ? ` (${plural(t.days, "day")})` : ""}`;
  if (t.owes === "teammate") return `Waiting on ${t.first || t.name} since ${DAY(t.since)} — not yours`;
  if (t.owes === "them") return `Waiting on ${c.first} — ${t.why}`;
  if (t.why === "no message yet") return "No message in the chat since the hire";
  return `Nothing to answer — ${t.why}`;
}

function chatActivity(c) {
  const S = c.since_hire || {};
  const bits = [];
  if (S.from) {
    bits.push(`since the hire (${DAY(S.from)}): ${plural(S.theirs || 0, "message")}`
      + (S.files_theirs ? ` and ${plural(S.files_theirs, "file")}` : "") + ` from ${c.first}, ${fmt.num(S.ours || 0)} from your side`);
  }
  if (c.jobs_invited) bits.push(`invited to ${plural(c.jobs_invited.n, "job")} on Upwork ${DAY(c.jobs_invited.day)}`);
  bits.push(`chat read ${STAMP(c.read_at)}`);
  return bits.join(" · ");
}

function chatBlock(c, opts = {}) {
  const t = c.turn || {}, L = c.last;
  const tone = { you: "warn", teammate: "info" }[t.owes] || "";
  const who = L ? (L.who === "you" ? "You" : L.who) : null;
  const ask = L && L.ask && !String(L.line || "").includes(String(L.ask).replace(/…$/, "")) ? L.ask : null;
  return el("div", `tm-chat ${tone}${opts.compact ? " compact" : ""}`, [
    opts.name ? el("div", "tm-chat-name", opts.name) : null,
    el("div", "tm-chat-head", [
      icon("message-square", { size: 13 }),
      el("span", "tm-chat-turn", turnWords(c)),
      el("a", { class: "tm-chat-open", href: c.room_url, target: "_blank", rel: "noopener",
        attrs: { title: "Open this chat on upwork.com — nothing is sent from here" } },
      ["Open the chat", icon("arrow-up-right", { size: 12 })]),
    ]),
    L ? el("div", "tm-chat-last", [
      el("span", "tm-dim", `Last message · ${who}, ${DAY(L.day)}${L.at_ist ? " " + String(L.at_ist).slice(11, 16) : ""}: `),
      el("q", null, L.line || ""),
    ]) : null,
    ask ? el("div", "tm-chat-ask", ["asks: ", el("q", null, ask)]) : null,
    opts.compact ? null : el("div", "tm-chat-act", chatActivity(c)),
  ]);
}

function joinBlock(p) {
  const pct = p.total ? Math.round((100 * p.done) / p.total) : 0;
  const tone = p.total && p.done === p.total ? "good" : p.done * 2 >= p.total ? "info" : "warn";
  const src = { upwork: "hired on Upwork", directory: "Payroll/employees.json", airtable: "Airtable HR" }[p.source] || p.source;
  return el("div", "tm-join", [
    el("div", "tm-join-top", [
      el("div", { class: "tm-avatar", attrs: { "aria-hidden": "true" } }, p.initials),
      el("div", "tm-join-who", [
        el("div", "tm-join-name", [p.name,
          p.upwork_name && p.upwork_name !== p.name ? el("span", "tm-dim", ` · ${p.upwork_name} on Upwork`) : null]),
        el("div", { class: "tm-join-sub", attrs: { title: p.role_full || "" } },
          `${p.role || "role not known"} · ${p.started ? "started " + DAY(p.started) : "start date not known"} · ${src}`),
      ]),
      el("span", { class: `hm-chip ${tone} tm-count`,
        attrs: { title: p.steps_from === "airtable" ? "Steps from Airtable HR › Onboarding Tasks"
          : "Steps from the People chat's checklist (HR/README.md), ticked from mail and Ops" } },
      `${p.done} of ${p.total} steps`),
    ]),
    el("div", { class: "tm-bar", attrs: { role: "img", "aria-label": `${p.done} of ${p.total} onboarding steps done` } },
      el("i", { style: { width: pct + "%" } })),
    el("div", "tm-steps", p.steps.map(stepChip)),
    (p.gates || []).length ? el("div", "tm-gate", [icon("info", { size: 13 }), el("span", null, p.gates.join(" "))]) : null,
    p.chat ? chatBlock(p.chat) : null,
  ]);
}

function joiningCard(d) {
  const J = d.joining, ppl = J.people || [], at = J.airtable || {}, C = J.chats || {};
  const blocks = ppl.length ? ppl.map(joinBlock)
    : [emptyState("Nobody is joining right now.", {
      detail: `No offer accepted on Upwork in the last ${d.rules.joining_days} days, and nobody at “Pending Start” in the directory who is not in Ops yet.` })];
  const atLine = at.read
    ? `Airtable HR › Onboarding Tasks (read ${STAMP(at.read_at)}): ${at.onboarding_rows ? plural(at.onboarding_rows, "row") : "no rows for anyone yet"} — rows there would replace the checklist for that person.`
    : `Airtable HR was not read (${at.error || "unknown error"}) — the checklist stands in.`;
  // hired on his posts inside the chat window, no longer "joining": their chat still says who owes whom
  const also = (J.also || []).length ? el("div", "tm-also", [
    el("div", "tm-also-h", `Also hired on your posts in the last ${C.days || 120} days`),
    ...J.also.map((c) => chatBlock(c, { compact: true, name: `${c.person}${c.role ? " · " + c.role : ""}${c.hired_on ? " · hired " + DAY(c.hired_on) : ""}` })),
  ]) : null;
  return card("Joining now", `offers accepted in the last ${d.rules.joining_days} days`, [
    ...blocks,
    also,
    el("div", "tm-legend", [
      el("span", "hm-chip good tm-step", [icon("check", { size: 12 }), "done — click for the mail or the chat"]),
      el("span", "hm-chip tm-step", "not done yet"),
      el("span", "hm-chip warn tm-step", "not sent — the chat says so"),
      el("span", "hm-chip info tm-step", [icon("user", { size: 12 }), "yours to decide"]),
    ]),
    el("div", "tm-foot", [
      "Who: Upwork's “accepted your offer” mails, the Upwork chats with the people you hired, and the directory's “Pending Start”. Steps: the People chat's checklist (HR/README.md), each ticked only from mail, the Upwork chat or Ops — hover a step for its evidence. ",
      C.rooms != null ? `Chats: ${d.rules.chats} ` : "",
      atLine,
    ]),
  ]);
}

function drillSteps(J) {
  const rows = [];
  J.forEach((p) => p.steps.forEach((s) => rows.push({ who: p.name, step: s.label, state: s.state, at: s.at,
    why: s.evidence || s.connect || "", link: s.link, note: s.note })));
  const WORD = { done: "done", open: "not done yet", you: "yours to decide", unknown: "no source" };
  openDrill({
    title: "Joining now — every onboarding step",
    subtitle: `${plural(J.length, "person", "people")} · ${sum(J.map((p) => p.done))} of ${sum(J.map((p) => p.total))} steps done`,
    rows, total: rows.length,
    columns: [
      { key: "who", label: "Person" },
      { key: "step", label: "Step" },
      { key: "state", label: "State", render: (r) => el("span", `hm-chip tm-step ${r.note === "not sent" && r.state === "open" ? "warn" : (STEP_TONE[r.state] || "")}`,
        r.state !== "done" && r.note ? r.note : (WORD[r.state] || r.state)) },
      { key: "at", label: "When", render: (r) => el("span", "muted", r.at ? DAY(r.at) : r.state === "done" ? "date not known" : "not yet") },
      { key: "why", label: "Evidence", render: (r) => (r.link ? el("a", { href: r.link, target: "_blank", rel: "noopener" }, r.why) : el("span", "muted", r.why)) },
    ],
    facets: [{ label: "person", allLabel: "Everyone", of: (r) => r.who }, { label: "state", allLabel: "Every state", of: (r) => WORD[r.state] }],
    note: "A step is ticked only on evidence: Upwork's and eSignatures' own mails, an @etherwise.io address, an Ops task or time entry.",
  });
}

/* ══════════════════════════════════════════════════════════════════════════
   OPEN JOB POSTS
   ══════════════════════════════════════════════════════════════════════════ */
function fig(n, label, onClick, title) {
  return el("button", { class: "tm-fig", type: "button",
    attrs: { "aria-label": `${n == null ? "not measured" : n} ${label} — show the applicants`, title: title || null },
    on: { click: onClick } }, [el("b", null, n == null ? "—" : fmt.num(n)), " " + label]);
}

const STATE_WORD = { listed: "on Upwork's list", hired: "hired", gone: "no longer listed" };

function applicantCols() {
  return [
    { key: "name", label: "Applicant" },
    { key: "state", label: "Where", render: (a) => el("span", `hm-chip tm-step ${a.state === "hired" ? "good" : a.state === "gone" ? "none" : ""}`,
      a.state === "hired" ? `hired ${DAY(a.hired_on)}` : a.state === "gone" ? `gone · last seen ${DAY(a.last_seen)}` : STATE_WORD.listed) },
    { key: "shortlisted", label: "Shortlisted", render: (a) => (a.shortlisted ? el("span", "hm-chip info tm-step", "shortlisted") : el("span", "muted", "no")) },
    { key: "labels", label: "Upwork's labels", render: (a) => (a.labels.length ? el("span", "muted", a.labels.join(", ")) : el("span", "muted", "none")) },
    { key: "first_seen", label: "Applied", render: (a) => el("span", "muted", DAY(a.first_seen)) },
  ];
}

function drillApplicants(p, which) {
  const all = p.applicants || [];
  const listed = all.filter((a) => a.state === "listed");
  const hired = all.filter((a) => a.state === "hired");
  const gone = all.filter((a) => a.state === "gone");
  const spec = {
    applied: { rows: listed, figure: p.applied, title: "applied",
      note: `Upwork counts ${fmt.num(p.applied)} applied now; ${fmt.num(listed.length)} are on its list as the cockpit last read it (${STAMP(p.read_at)}).`
        + (gone.length ? ` ${plural(gone.length, "earlier applicant")} left the list (hidden, archived or withdrawn) and ${plural(hired.length, "was", "were")} hired — “everyone” on the post shows them.` : "") },
    shortlisted: { rows: listed.filter((a) => a.shortlisted), figure: p.shortlisted, title: "shortlisted",
      note: `Upwork counts ${fmt.num(p.shortlisted)} shortlisted; these are the shortlisted applicants still on its list.` },
    hired: { rows: hired, figure: p.hired, title: "hired",
      note: `Upwork counts ${fmt.num(p.hired)} hired. A hire is named here from Upwork's own “… accepted your offer” mail.` },
    not_opened: { rows: [], figure: p.not_opened, title: "not opened",
      note: `Upwork counts ${fmt.num(p.not_opened)} applications you have not opened, but it does not say which ones in what it returns per applicant — open the post on Upwork to see them.` },
    all: { rows: all, figure: all.length, title: "everyone the cockpit has seen",
      note: `Every applicant the hiring rail has read on this post since it went up: ${listed.length} on the list now, ${hired.length} hired, ${gone.length} no longer listed.` },
  }[which];
  openDrill({
    title: `${spec.title === "everyone the cockpit has seen" ? "Everyone who applied" : `${spec.figure == null ? "—" : fmt.num(spec.figure)} ${spec.title}`} — ${p.title}`,
    subtitle: `your post on Upwork · posted ${DAY(p.posted)} · no bids shown (a hire's bid is their rate)`,
    rows: spec.rows, total: spec.rows.length, columns: applicantCols(),
    facets: which === "all" ? [{ label: "where", allLabel: "Everyone", of: (a) => STATE_WORD[a.state] }] : [],
    search: (a) => `${a.name} ${a.labels.join(" ")}`,
    note: spec.note,
    emptyText: which === "not_opened" ? "Upwork does not say which applications are unopened." : "Nobody in this group.",
  });
}

function postBlock(p) {
  return el("div", "tm-post", [
    el("div", "tm-post-top", [
      el("div", { class: "tm-post-t", attrs: { title: p.title } }, p.title),
      p.type ? el("span", "hm-chip", p.type) : null,
    ]),
    el("div", "tm-funnel", [
      fig(p.applied, "applied", () => drillApplicants(p, "applied")),
      fig(p.not_opened, "not opened", () => drillApplicants(p, "not_opened"), "applied and not opened by you yet (Upwork's count)"),
      fig(p.shortlisted, "shortlisted", () => drillApplicants(p, "shortlisted")),
      fig(p.hired, "hired", () => drillApplicants(p, "hired")),
    ]),
    el("div", "tm-post-sub", [
      `posted ${DAY(p.posted)}${p.days_open != null ? ` · open ${plural(p.days_open, "day")}` : ""}`,
      (p.hires || []).length ? ` · hired ${p.hires.map((h) => `${h.name} (${DAY(h.on)})`).join(", ")}` : "",
      " · ",
      el("button", { class: "tm-link", type: "button", on: { click: () => drillApplicants(p, "all") } },
        `everyone (${fmt.num((p.applicants || []).length)})`),
    ]),
  ]);
}

function drillPosts(open) {
  openDrill({
    title: "Open job posts — your own, on Upwork",
    subtitle: "Upwork's own counts, as the hiring rail last read them",
    rows: open, total: open.length,
    columns: [
      { key: "title", label: "Post" },
      { key: "posted", label: "Posted", render: (p) => el("span", "muted", DAY(p.posted)) },
      { key: "applied", label: "Applied", num: true },
      { key: "not_opened", label: "Not opened", num: true },
      { key: "shortlisted", label: "Shortlisted", num: true },
      { key: "messaged", label: "Messaged", num: true },
      { key: "hired", label: "Hired", num: true },
    ],
    note: "Click a count on the post's card for the applicants behind it.",
  });
}

function postsCard(d) {
  const P = d.posts || {};
  if (!P.available) {
    return card("Open job posts", null, el("div", "hm-callout warn",
      "The hiring rail (upwork_hiring) has not written to this database yet — nothing here is a zero."));
  }
  const open = P.open || [];
  const blocks = open.length ? open.map(postBlock)
    : [emptyState("None of your job posts is open on Upwork.", { detail: "Your posts are read daily from your Upwork client account." })];
  const docs = (P.docs || []).map((x) => el("div", "tm-post doc", [
    el("div", "tm-post-top", [el("div", "tm-post-t", x.title), el("span", "hm-chip warn", "from a doc")]),
    el("div", "tm-post-sub", `posted ${x.posted ? DAY(x.posted) : "(no date in the doc)"}${x.where ? " on " + x.where : ""} — business/hiring/${x.file} says so; Upwork does not list it, so there are no counts`),
  ]));
  const closed = P.closed || [];
  const by = P.closed_by_status || {};
  const foot = closed.length ? el("div", "tm-foot", [
    el("button", { class: "tm-link", type: "button", on: { click: () => openDrill({
      title: "Earlier job posts", subtitle: "filled or cancelled — your own posts on Upwork",
      rows: closed, total: closed.length,
      columns: [
        { key: "title", label: "Post" },
        { key: "status", label: "Ended", render: (p) => el("span", `hm-chip tm-step ${p.status === "FILLED" ? "good" : "none"}`, p.status === "FILLED" ? "filled" : String(p.status || "").toLowerCase()) },
        { key: "posted", label: "Posted", render: (p) => el("span", "muted", p.posted ? MONSHORT(p.posted) : "—") },
        { key: "applied", label: "Applied", num: true },
        { key: "hired", label: "Hired", num: true },
      ],
      facets: [{ label: "ended", allLabel: "All", of: (p) => (p.status === "FILLED" ? "filled" : "cancelled") }],
    }) } }, `Earlier posts: ${Object.entries(by).map(([k, v]) => `${v} ${k === "FILLED" ? "filled" : k.toLowerCase()}`).join(" · ")}`),
  ]) : null;
  return card("Open job posts", `your own, on Upwork · read ${STAMP(P.read_at)}`, [...blocks, ...docs, foot]);
}

/* ══════════════════════════════════════════════════════════════════════════
   HOURS PER PERSON
   ══════════════════════════════════════════════════════════════════════════ */
/** thirteen weekly bars on the person's OWN scale — a full bar is their
    busiest week, or 40 h, whichever is more (one shared scale let a 200-hour
    week flatten everyone else into a line); the numbers beside them are what
    compare people. A week before someone was in Ops, or a week with no Ops
    entry from anyone, is a dashed stub (not measured), never a zero bar. */
const BAR_FLOOR_H = 40;
function weekBars(vals, splits, W, max, { w = 140, h = 30 } = {}) {
  const n = vals.length, bw = w / n;
  let g = "";
  vals.forEach((v, i) => {
    const x = (i * bw + 1.5).toFixed(1), width = Math.max(2, bw - 3).toFixed(1);
    const so = i === n - 1 ? " (so far)" : "";
    if (v == null) {
      g += `<rect class="tm-wk-none" x="${x}" y="${h - 2}" width="${width}" height="1.5" rx="0.75">`
        + `<title>${esc(`Week of ${DAY(W[i])}: not in Ops yet — not measured`)}</title></rect>`;
      return;
    }
    const parts = (splits[i] || []).map((s) => `${s.client} ${hNum(s.h)} h`).join(" · ");
    const tip = `Week of ${DAY(W[i])}${so}: ${H(v)}${parts ? " — " + parts : ""}${v === 0 ? " (in Ops, nothing logged)" : ""}`;
    const bh = v > 0 ? Math.max(2, (v / max) * (h - 3)) : 1.5;
    g += `<rect class="vz-bar tm-wk${i === n - 1 ? " cur" : ""}${v === 0 ? " zero" : ""}" data-i="${i}" x="${x}"`
      + ` y="${(h - bh).toFixed(1)}" width="${width}" height="${bh.toFixed(1)}" rx="1.5"><title>${esc(tip)}</title></rect>`;
  });
  return `<svg class="tm-weeks" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img"`
    + ` aria-label="hours logged per week, last 13 weeks">${g}</svg>`;
}

function splitLine(parts) {
  return parts && parts.length ? parts.map((s) => `${s.client} ${hNum(s.h)} h`).join(" · ") : "";
}

function sumSplits(list) {
  const by = {};
  list.forEach((parts) => (parts || []).forEach((s) => { by[s.client] = (by[s.client] || 0) + s.h; }));
  return Object.entries(by).map(([client, h]) => ({ client, h })).sort((a, b) => b.h - a.h);
}

async function drillHours(ctx, p, frm, to, label, figure, trigger) {
  await withBusy(trigger, async () => {
    let r;
    try {
      r = await ctx.api(`/api/team/person?${qstr({ person: p.key, frm, to })}`);
    } catch (e) {
      toast(`Could not read ${p.name}'s entries: ${String((e && e.message) || e)}`, true);
      return;
    }
    if (r.error) { toast(r.error, true); return; }
    const by = {};
    r.entries.forEach((e) => { by[e.client] = (by[e.client] || 0) + e.h; });
    const split = Object.entries(by).sort((a, b) => b[1] - a[1]).map(([c, h]) => `${c} ${h.toFixed(2)} h`).join(" · ");
    openDrill({
      title: `${p.name} — ${label}`,
      subtitle: `Ops time entries by work day · ${DAY(frm)} – ${DAY(to)}`,
      rows: r.entries, total: r.entries_total,
      columns: [
        { key: "d", label: "Day", render: (e) => el("span", "muted", WEEKDAY(e.d)) },
        { key: "client", label: "Client" },
        { key: "task", label: "Task" },
        { key: "where", label: "Where", cls: "muted" },
        { key: "h", label: "Hours", num: true, render: (e) => Number(e.h).toFixed(2) },
      ],
      facets: [{ label: "client", allLabel: "All clients", of: (e) => e.client }],
      search: (e) => `${e.client} ${e.task || ""} ${e.where || ""}`,
      time: (e) => e.d,
      note: `${plural(r.entries_total, "entry", "entries")} add up to ${Number(r.hours_total).toFixed(2)} h`
        + ` — the ${H(figure)} you clicked.${split ? " By client: " + split + "." : ""}`,
      emptyText: "No time logged in Ops in this window.",
    });
  });
}

async function drillTasks(ctx, p, trigger) {
  await withBusy(trigger, async () => {
    let r;
    try {
      r = await ctx.api(`/api/team/person?${qstr({ person: p.key })}`);
    } catch (e) {
      toast(`Could not read ${p.name}'s tasks: ${String((e && e.message) || e)}`, true);
      return;
    }
    if (r.error) { toast(r.error, true); return; }
    const overdue = r.tasks.filter((t) => t.overdue).length;
    openDrill({
      title: `${p.name} — open in Ops`,
      subtitle: "tasks not done, by Ops status · overdue = past its due date",
      rows: r.tasks, total: r.tasks_total,
      columns: [
        { key: "name", label: "Task", render: (t) => (t.url ? el("a", { href: t.url, target: "_blank", rel: "noopener" }, t.name || "(untitled)") : (t.name || "(untitled)")) },
        { key: "client", label: "Client" },
        { key: "status", label: "Status", render: (t) => el("span", "muted", t.status || "—") },
        { key: "due", label: "Due", render: (t) => (t.due ? el("span", t.overdue ? "tm-overdue" : "muted", DAY(t.due)) : el("span", "muted", "no due date")) },
        { key: "where", label: "Where", cls: "muted" },
      ],
      facets: [{ label: "status", allLabel: "All open", of: (t) => t.status }, { label: "client", allLabel: "All clients", of: (t) => t.client }],
      search: (t) => `${t.name || ""} ${t.client || ""} ${t.where || ""}`,
      note: `${plural(r.tasks_total, "open task")}, ${fmt.num(overdue)} past the due date${r.tasks_total > r.tasks.length ? ` (showing ${r.tasks.length})` : ""}. Each opens in Ops.`,
      emptyText: "Nothing open in Ops for this person.",
    });
  });
}

function drillGaps(d, p) {
  const g = p.gaps, win = d.windows.gaps;
  openDrill({
    title: `${p.name} — weekdays with nothing logged`,
    subtitle: `${DAY(win.frm)} – ${DAY(win.to)} · ${g.missing} of ${g.of} weekdays`,
    rows: (g.days || []).map((x) => ({ d: x })), total: g.missing,
    columns: [{ key: "d", label: "Weekday", render: (r) => WEEKDAY(r.d) }],
    note: `${d.rules.gaps}. Last time logged in Ops: ${p.last_logged ? WEEKDAY(p.last_logged) : "never"}.`,
    emptyText: "Something logged on every weekday.",
  });
}

function drillLastWeek(d) {
  const W = d.weeks, i = W.length - 2;
  const rows = (d.people || []).filter((p) => p.weeks[i] != null)
    .map((p) => ({ name: p.name, h: p.weeks[i], split: splitLine(p.weeks_by_client[i]) }))
    .sort((a, b) => b.h - a.h);
  openDrill({
    title: `Hours, week of ${DAY(W[i])}`,
    subtitle: "each person's week in Ops, by work day",
    rows, total: rows.length,
    columns: [
      { key: "name", label: "Person" },
      { key: "h", label: "Hours", num: true, render: (r) => hNum(r.h) },
      { key: "split", label: "By client", render: (r) => el("span", "muted", r.split || "—") },
    ],
    note: `Together ${H(d.team_week[i])} — Home's “Team hours logged” for that week (the same row, not a copy). A person's figure in the table opens their entries.`,
  });
}

function figCell(text, onClick, label, cls) {
  return el("button", { class: "tm-cellfig" + (cls ? " " + cls : ""), type: "button", attrs: { "aria-label": label },
    on: { click: (e) => onClick(e.currentTarget) } }, text);
}

function hoursCard(d, ctx) {
  const ppl = d.people || [];
  const W = d.weeks, six = d.windows.six, win = d.windows;
  const tbl = el("table", "tm-table");
  const th = (label, sub, num, title) => el("th", { class: num ? "num" : null, attrs: title ? { title } : {} },
    [label, sub ? el("small", null, sub) : null]);
  tbl.appendChild(el("thead", null, el("tr", null, [
    th("Person", "role · since"),
    th("13 weeks", "hover: by client", false,
      `Hours per week, Mon–Sun. Each person's own scale: a full bar is their busiest week, or ${BAR_FLOOR_H} h, whichever is more. Click a week for its entries.`),
    th("This week", "so far", true),
    th("Last week", `${DAY(win.last_week.frm)} – ${DAY(win.last_week.to)}`, true),
    th("6 full weeks", `${DAY(six.frm)} – ${DAY(six.to)}`, true),
    th("Open in Ops", "not done", false, d.rules.open),
    th("Nothing logged", `${DAY(win.gaps.frm)} – ${DAY(win.gaps.to)}`, true, `Weekdays with nothing logged. ${d.rules.gaps}.`),
  ])));
  const body = el("tbody");
  ppl.forEach((p) => body.appendChild(personRow(d, ctx, p,
    Math.max(BAR_FLOOR_H, ...p.weeks.filter((v) => v != null)))));
  body.appendChild(totalRow(d, ppl));
  tbl.appendChild(body);

  // who logged nothing on recent weekdays — said in words above the table
  const short = ppl.filter((p) => p.gaps && p.gaps.missing >= 3).sort((a, b) => b.gaps.missing - a.gaps.missing);
  const callout = short.length ? el("div", "hm-callout warn tm-gapline", [
    el("b", null, "Nothing logged on recent weekdays: "),
    ...short.flatMap((p, i) => [i ? " · " : "",
      el("button", { class: "tm-link", type: "button", on: { click: () => drillGaps(d, p) } },
        `${p.name} ${p.gaps.missing} of ${p.gaps.of}`),
      p.last_logged ? el("span", "tm-dim", ` (last logged ${DAY(p.last_logged)})`) : null]),
  ]) : null;

  const others = d.open_elsewhere || [];
  return card("Hours per person", `Ops, by work day · read ${STAMP(d.hours_as_of)}`, [
    callout,
    el("div", "tm-tablewrap", tbl),
    el("div", "tm-foot", [
      `Hours: ${d.rules.hours}. Open: ${d.rules.open}. Nothing logged: ${d.rules.gaps}.`,
      d.open_unassigned ? ` ${plural(d.open_unassigned, "open Ops task")} have nobody on them.` : "",
      others.length ? [" Also open with people not on this list: ",
        ...others.flatMap((o, i) => [i ? ", " : "",
          el("button", { class: "tm-link", type: "button",
            on: { click: (e) => drillTasks(ctx, { key: o.key, name: o.name }, e.currentTarget) } }, `${o.name} (${o.open})`)]), "."] : null,
    ]),
  ], null, "tm-hours");
}

function personRow(d, ctx, p, max) {
  const W = d.weeks, win = d.windows, six = win.six;
  const tr = el("tr", p.in_ops ? null : "tm-noops");
  // person
  append(tr, el("td", null, el("div", "tm-who", [
    el("div", { class: "tm-avatar", attrs: { "aria-hidden": "true" } }, p.initials),
    el("div", "tm-who-t", [
      el("div", "tm-name", [p.name, p.you ? el("span", "hm-chip info tm-you", "you") : null]),
      el("div", "tm-role", [p.role || "role not in the directory",
        p.since ? ` · since ${MONSHORT(p.since)}` : "",
        p.status && !["Active", "Founder"].includes(p.status) ? el("span", "tm-status", ` · ${p.status}`) : null]),
    ]),
  ])));
  if (!p.in_ops) {
    append(tr, el("td", { attrs: { colspan: "4" } }, el("span", "tm-dim",
      `No time entries in Ops${p.email ? " under " + p.email : ""} — not measured, not zero.`)));
  } else {
    // 13 weeks — hover for the clients, click a week for its entries
    const bars = el("div", { class: "tm-bars", html: weekBars(p.weeks, p.weeks_by_client, W, max) });
    bars.addEventListener("click", (e) => {
      const r = e.target.closest && e.target.closest("rect[data-i]");
      if (!r) return;
      const i = Number(r.getAttribute("data-i"));
      const frm = W[i], to = addDays(W[i], 6);
      drillHours(ctx, p, frm, to, `week of ${DAY(frm)}`, p.weeks[i], null);
    });
    append(tr, el("td", "tm-barcell", bars));
    const cell = (v, frm, to, label, idxs) => {
      const parts = idxs ? splitLine(sumSplits(idxs.map((i) => p.weeks_by_client[i]))) : "";
      const zero = v === 0;
      return el("td", "num", v == null ? el("span", { class: "tm-dim", attrs: { title: "not in Ops yet in this window" } }, "—")
        : el("span", { attrs: { title: zero ? "a real zero: in Ops, nothing logged in this window" : parts } },
          figCell(H(v), (btn) => drillHours(ctx, p, frm, to, label, v, btn), `${p.name}, ${label}: ${H(v)} — show the entries`, zero ? "zero" : "")));
    };
    append(tr,
      cell(p.this_week, win.this_week.frm, win.this_week.to, "this week so far", [W.length - 1]),
      cell(p.last_week, win.last_week.frm, win.last_week.to, `week of ${DAY(win.last_week.frm)}`, [W.length - 2]),
      (() => {
        const td = cell(p.six, six.frm, six.to, `6 full weeks, ${DAY(six.frm)} – ${DAY(six.to)}`, six.idx);
        if (p.six != null) {
          const n = p.six_weeks_counted || 6;
          td.appendChild(el("div", "tm-sub", `${hNum(p.six / n)} h a week${n < 6 ? ` · ${n} wk measured` : ""}`));
        }
        return td;
      })());
  }
  // open in Ops
  const o = p.open;
  if (!o) {
    append(tr, el("td", null, el("span", "tm-dim", "not in Ops")));
  } else if (!o.total) {
    append(tr, el("td", null, el("span", { class: "tm-dim", attrs: { title: "a real zero: no open Ops task has this name on it" } }, "nothing open")));
  } else {
    const bits = [o.progress ? `${o.progress} doing` : null, o.review ? `${o.review} in review` : null,
      o.todo ? `${o.todo} to do` : null, o.hold ? `${o.hold} on hold` : null, o.other ? `${o.other} other` : null].filter(Boolean);
    append(tr, el("td", "tm-open", [
      figCell(`${o.total} open`, (btn) => drillTasks(ctx, p, btn), `${p.name}: ${o.total} open tasks in Ops — show them`),
      el("div", "tm-sub", bits.join(" · ")),
      o.overdue ? el("div", "tm-sub tm-overdue", `${o.overdue} past due`) : null,
    ]));
  }
  // nothing logged
  const g = p.gaps;
  if (!g) {
    append(tr, el("td", "num", el("span", { class: "tm-dim", attrs: { title: "not in Ops — not measured" } }, "—")));
  } else if (!g.missing) {
    append(tr, el("td", "num", el("span", { class: "tm-ok", attrs: { title: "a real zero: something logged on every weekday in the window" } }, "none")));
  } else {
    append(tr, el("td", "num", figCell(`${g.missing} of ${g.of}`, () => drillGaps(d, p),
      `${p.name}: nothing logged on ${g.missing} of ${g.of} weekdays — show the days`, g.missing >= 3 ? "warn" : "")));
  }
  return tr;
}

function totalRow(d, ppl) {
  const W = d.team_week || [], six = d.windows.six;
  const sixVals = six.idx.map((i) => W[i]).filter((v) => v != null);
  const sixSum = sixVals.length ? Math.round(10 * sum(sixVals)) / 10 : null;
  const open = sum(ppl.map((p) => (p.open ? p.open.total : 0)));
  const overdue = sum(ppl.map((p) => (p.open ? p.open.overdue : 0)));
  const max = Math.max(BAR_FLOOR_H, ...W.filter((v) => v != null));
  const tr = el("tr", "tm-total");
  append(tr,
    el("td", null, el("div", "tm-who", [el("div", { class: "tm-avatar all", attrs: { "aria-hidden": "true" } }, "∑"),
      el("div", "tm-who-t", [el("div", "tm-name", "Everyone"), el("div", "tm-role", "Home's “Team hours logged”")])])),
    el("td", "tm-barcell", el("div", { class: "tm-bars", html: weekBars(W, W.map(() => []), d.weeks, max) })),
    el("td", "num", el("b", null, H(W[W.length - 1]))),
    el("td", "num", el("b", null, H(W[W.length - 2]))),
    el("td", "num", [el("b", null, H(sixSum)), sixSum != null
      ? el("div", "tm-sub", `${hNum(sixSum / sixVals.length)} h a week${sixVals.length < 6 ? ` · ${sixVals.length} wk measured` : ""}`) : null]),
    el("td", null, [el("b", null, `${fmt.num(open)} open`), overdue ? el("div", "tm-sub tm-overdue", `${fmt.num(overdue)} past due`) : null]),
    el("td", "num", el("span", "tm-dim", "")),
  );
  return tr;
}

function addDays(iso, n) {
  const dt = new Date(iso + "T12:00:00");
  dt.setDate(dt.getDate() + n);
  const p2 = (x) => String(x).padStart(2, "0");
  return `${dt.getFullYear()}-${p2(dt.getMonth() + 1)}-${p2(dt.getDate())}`;
}

/* ══════════════════════════════════════════════════════════════════════════
   PAYROLL — monthly totals only
   ══════════════════════════════════════════════════════════════════════════ */
function goPayroll(ctx, m) {
  // Money › Transactions on the BILLED basis: its month key is the one these
  // totals are summed by, and payroll there is one line per month
  const link = m ? txLink({ what: "payroll", when: "m:" + m, basis: "billed" })
    : txLink({ what: "payroll", when: "all", basis: "billed", group: "month" });
  ctx.navigate("money", link.split("?")[1]);
}

function payrollCard(d, ctx) {
  const P = d.payroll || {};
  const act = actBtn("Money › Payroll →", () => goPayroll(ctx, null), "every month's payroll line, on the Money page");
  if (P.blocked) {
    return card("Payroll", "monthly totals", el("div", "hm-callout bad",
      `Payroll is hidden while the finance doctor is ${P.doctor || "RED"}: ${(P.reds || []).join(", ") || "see Money"}. Nothing here guesses.`), act);
  }
  const ms = P.months || [];
  if (!ms.length) return card("Payroll", "monthly totals", emptyState("No payroll in the ledger."), act);
  const chart = barChart({
    data: ms.map((x, i) => ({
      l: MON(x.m) + (i === 0 || i === ms.length - 1 ? " " + x.m.slice(2, 4) : ""),
      v: Math.abs(x.usd),
      tip: `${MONY(x.m)}: ${money.usd(Math.abs(x.usd), true)} payroll`
        + (x.share != null ? ` — ${x.share}% of the ${money.usd(x.in_usd)} that came in` : "")
        + (x.current ? (x.usd ? " (month in progress)" : " — nothing booked to this month yet") : "")
        + " · click for Money › Transactions",
    })),
    w: 620, h: 220, curIdx: ms.length - 1,
  });
  const box = el("div", { class: "tm-paychart", html: chart });
  box.addEventListener("click", (e) => {
    const r = e.target.closest && e.target.closest("rect[data-i]");
    if (r) goPayroll(ctx, ms[Number(r.getAttribute("data-i"))].m);
  });
  const cur = ms[ms.length - 1], lm = ms[ms.length - 2];
  const total = Math.abs(P.total_usd || 0);
  const months = (lo, hi) => ms.slice(lo, hi).filter((x) => x.usd);
  const full = months(0, ms.length - 1);
  const avg = full.length ? sum(full.map((x) => Math.abs(x.usd))) / full.length : null;
  return card("Payroll", `all salaries, summed per month · ledger as of ${DAY(P.ledger_as_of)}`, [
    box,
    el("div", "tm-paysum", [
      el("span", null, ["13 months ", el("b", "hm-num", money.usd(total))]),
      avg != null ? el("span", null, ["average month ", el("b", "hm-num", money.usd(avg))]) : null,
      lm ? el("button", { class: "tm-link", type: "button", on: { click: () => goPayroll(ctx, lm.m) } },
        [`${MONY(lm.m)} `, el("b", "hm-num", money.usd(Math.abs(lm.usd), true)),
          lm.share != null ? ` · ${lm.share}% of money in` : ""]) : null,
      cur ? el("span", { class: "tm-dim", attrs: { title: "The month's salaries are booked to it when they are paid" } },
        cur.usd ? `${MON(cur.m)} so far ${money.usd(Math.abs(cur.usd), true)}`
          : `${MON(cur.m)}: a real zero so far — nothing booked to it yet`) : null,
    ]),
    el("div", "tm-foot", "Totals only, from the Money tab's own rows — a bar equals Money's payroll line for that month to the cent. Individual pay stays in Payroll; it is never on this page."),
  ], act);
}

/* ── records that disagree ────────────────────────────────────────────────── */
function looseCard(loose) {
  return card("Loose ends", "records that disagree — fix the record, not the page",
    loose.map((n) => el("div", "tm-loose", [
      icon("alert-triangle", { size: 14 }),
      el("div", null, [el("div", null, n.text), el("div", "tm-dim", n.source)]),
    ])));
}
