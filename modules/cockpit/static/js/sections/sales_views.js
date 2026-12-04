// ═══════════════════════════════════════════════════════════════════════════
// sections/sales_views.js — Sales: "Where's the next client?" (the cockpit
// redesign he picked, Direction A, phase 3, 2026-12-05; spec
// etherwise-v3-cockpit-redesign-2026-12.md §1 finding 8, §2 the Sales row,
// §5.7 "Leads that move themselves", §6 phase 3).
//
// The five business views of the Sales page. lifecycle.js owns the section,
// the tab bar, and the machine-room views that were the Pipeline tab (Lab).
//
//   overview   the constraint, named in his numbers · Upwork / LinkedIn / Cold
//              email / Referrals & inbound side by side · ONE deals board
//   upwork     proposals sent per week against 10 · the 2026 cold funnel ·
//              the best drafts, ready to send (Copy + Open; nothing sends)
//   linkedin   the 90-day check + the ladder, from the LinkedIn tab's reader
//   deals      the old Leads list grouped by company, with a verdict and what
//              happened next · every deal and the evidence that placed it
//   winback    the ranked past clients the lifecycle reader computes (doctor-
//              gated) · Copy draft where one exists — he sends, never this page
//
// READERS: /api/sales (sales.py: Home's twins, the board, the leads grouped),
// /api/lifecycle (win-back), /api/upwork/funnel (every proposal, computed by
// propfunnel.js exactly as Lab › Proposals does), /api/linkedin (the tab's).
// LAWS: "—" = not measured, 0 a real zero · every figure opens its rows ·
// drafts only: Copy and Open, never send · colours from tokens.css only.
// ═══════════════════════════════════════════════════════════════════════════

"use strict";

import { el, append, clear, fmt, icon, pill, notice, emptyState, btn, extLink, table, copyText, expander,
  withBusy, linkNum, toast } from "../ui.js";
import { openDrill } from "../drill.js";
import { funnel as funnelShape, ring, runway } from "../shapes.js";
import { barChart } from "../viz.js";
import { drillRows as proposalDrill } from "./upwork_funnel.js";

const F = () => window.EW_PROPFUNNEL;

const DAY = (iso) => (iso ? new Date(String(iso).slice(0, 10) + "T12:00:00")
  .toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "—");
const DAYY = (iso) => (iso ? new Date(String(iso).slice(0, 10) + "T12:00:00")
  .toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "—");
const plural = (n, one, many) => `${fmt.num(n)} ${n === 1 ? one : (many || one + "s")}`;
const svgBox = (html, cls) => el("div", { class: "sl-svg" + (cls ? " " + cls : ""), html });  // viz.js escapes its own text

const CHANNEL = { upwork: "Upwork", email: "Email", website: "Website form", calendly: "Calendly", call: "Call",
  invoice: "Invoice", ops: "Ops", linkedin: "LinkedIn", slack: "Slack", ledger: "Ledger" };
const STAGE_WORDS = { lead: "New lead", talking: "Talking", contract: "Proposal / contract", won: "Won",
  lost: "Lost", quiet: "Gone quiet" };
const STAGE_TONE = { lead: "info", talking: "warn", contract: "info", won: "ok", lost: "outline", quiet: "outline" };
const VERDICT = { open: ["open lead", "warn"], client: ["a client", "ok"], referral: ["referral", "ok"],
  not_lead: ["not a lead", "outline"], lost: ["lost", "outline"] };

/* ── shared pieces ─────────────────────────────────────────────────────────── */

function card(title, sub, body, act, cls) {
  return el("section", "hm-card" + (cls ? " " + cls : ""), [
    el("div", "hm-ch", [el("h3", null, title), sub ? el("span", "sub", sub) : null, act || null]),
    ...[].concat(body),
  ]);
}

function goBtn(text, onClick) {
  return el("button", { class: "act", type: "button", on: { click: onClick } }, text);
}

function failed(what, err) {
  return notice("bad", `${what} could not be read: ${err}. Nothing was changed; Refresh tries again.`);
}

function blockedPanel(title, reds, why) {
  return el("div", "blocked", [
    el("h3", null, title),
    el("div", null, why),
    (reds || []).length ? el("ul", null, reds.map((r) => el("li", null, r))) : null,
    el("div", { class: "small muted", style: { marginTop: "10px" } },
      "Run bin/finance-doctor for the failing check. Nothing on this page guesses around it."),
  ]);
}

/** a figure that opens its rows (rule 2), or a plain dash when not measured (rule 1) */
function fig(value, onClick, label) {
  if (value == null) return el("span", { class: "sl-dash", attrs: { title: "not measured" } }, "—");
  return onClick ? linkNum(value, onClick, { label }) : el("b", "sl-num", String(value));
}

/* ── drills ────────────────────────────────────────────────────────────────── */

const EVIDENCE_COLS = [
  { key: "day", label: "Date", render: (r) => el("span", "muted nowrap", DAY(r.day)) },
  { key: "words", label: "What happened", render: (r) => el("span", r.kind === "paid" ? "pos strong" : null, r.words) },
  { key: "channel", label: "Where", render: (r) => el("span", "muted small", CHANNEL[r.channel] || r.channel || "—") },
  { key: "link", label: "", render: (r) => (r.link ? extLink(r.link, "open") : null) },
];

export function dealDrill(c, rules) {
  const rows = (c.evidence || []).map((e) => Object.assign({}, e));
  (c.payments || []).forEach((p) => {
    if (c.first_paid && p.dt === c.first_paid.day && p.b === "revenue" && Math.abs((p.u || 0) - c.first_paid.usd) < 0.005) return;
    rows.push({ day: p.dt, kind: p.b === "refund" ? "refund" : "pay", channel: "ledger",
      words: `${fmt.usd2(p.u)} ${p.b === "refund" ? "refunded" : "paid"} — ${p.s || ""}${p.d ? " · " + p.d : ""}` });
  });
  const cut = (c.evidence_total || 0) > (c.evidence || []).length;
  openDrill({
    title: c.name,
    subtitle: `${STAGE_WORDS[c.stage] || c.stage} — ${c.why || "no evidence"}${c.why_day ? ` (${DAY(c.why_day)})` : ""}`,
    rows, total: rows.length + (cut ? c.evidence_total - c.evidence.length : 0), columns: EVIDENCE_COLS, wide: true,
    time: (r) => r.day, defaultSort: "newest",
    note: [
      whyLine(c, rules),
      cut ? ` The ${fmt.num(c.evidence.length)} newest of ${fmt.num(c.evidence_total)} pieces of evidence are listed.` : "",
    ].join(""),
    capNote: cut ? "The oldest evidence is left out of this list; the column is decided by the newest." : undefined,
    emptyText: "No evidence on record.",
  });
}

function whyLine(c, rules) {
  const r = rules || {};
  const how = {
    lead: "New lead: a buyer wrote in (a website form, an email, an Upwork invitation) and nothing came back yet.",
    talking: "Talking: they wrote back, or a call was booked, accepted or held.",
    contract: "Proposal / contract: an Upwork contract, an invoice or work logged in Ops — and no payment yet.",
    won: `Won: the first payment on record came on or after ${DAY(r.won_since)}.`,
    lost: `Lost: Upwork closed the conversation in the last ${r.lost_days || 90} days and nothing moved after it.`,
    quiet: `Gone quiet: no new evidence in ${r.active_days || 90} days.`,
  }[c.stage] || "";
  return how + " Read from the evidence each time the page loads — nobody moves a card by hand.";
}

function dealsListDrill(title, cards, rules, subtitle) {
  openDrill({
    title, subtitle, rows: cards, total: cards.length, wide: true,
    columns: [
      { key: "name", label: "Company", render: (c) => el("div", "stack-1", [el("b", null, c.name),
        (c.people || []).length ? el("span", "muted small", c.people.join(", ")) : null]) },
      { key: "stage", label: "Where it sits", render: (c) => pill(STAGE_WORDS[c.stage] || c.stage, STAGE_TONE[c.stage]) },
      { key: "why", label: "Why", render: (c) => el("span", null, `${c.why || "—"}${c.why_day ? ` (${DAY(c.why_day)})` : ""}`) },
      { key: "last", label: "Last evidence", render: (c) => el("span", "muted nowrap", DAY(c.last)) },
      { key: "open", label: "", render: (c) => btn("Evidence", () => dealDrill(c, rules), { sm: true, variant: "ghost" }) },
    ],
    time: (c) => c.last, defaultSort: "newest", search: (c) => `${c.name} ${(c.people || []).join(" ")} ${c.why || ""}`,
    emptyText: "No deal behind this figure.",
  });
}

function factsOf(D, ids) {
  const by = new Map(((D && D.facts) || []).map((f) => [String(f.id), f]));
  return (ids || []).map((id) => by.get(String(id))).filter(Boolean);
}

const JOB_COLS = [
  { key: "d", label: "Scored", render: (r) => el("span", "muted nowrap", DAY(r.d)) },
  { key: "title", label: "Job", render: (r) => (r.job_url ? extLink(r.job_url, r.title || r.id) : el("span", null, r.title || r.id)) },
  { key: "score", label: "Score", num: true, render: (r) => el("b", null, String(r.score)) },
  { key: "bucket", label: "Card", render: (r) => el("span", "muted small", r.bucket || "not read yet") },
  { key: "draft_word_count", label: "Draft", num: true, render: (r) => (r.draft_word_count ? `${r.draft_word_count} words` : "—") },
];

async function draftsDrill(ctx, trigger, count) {
  await withBusy(trigger, async () => {
    let d;
    try { d = await ctx.api("/api/upwork/rows?stage=drafts_waiting"); } catch (e) {
      if (e && e.unauthorized) throw e;
      toast(String((e && e.message) || e), true);
      return;
    }
    if (d.error) { toast(d.error, true); return; }
    openDrill({
      title: "Drafts ready to send", rows: d.rows || [], total: d.total, columns: JOB_COLS, wide: true,
      subtitle: "hot, drafted, not applied, card still new, scored in the last 10 days — the same list as Upwork › Jobs › Drafts to review",
      time: (r) => r.d, search: (r) => r.title || "", defaultSort: "newest",
      note: count != null && d.total !== count ? `The page counted ${count}; this read found ${d.total} (a scan ran in between).` : null,
      emptyText: "No drafts waiting.",
    });
  });
}

/* ══ Overview ═════════════════════════════════════════════════════════════ */

export function overviewView(S, L, D, ctx, go) {
  const out = el("div", "stack sl-page");
  if (!S || S.error) { out.append(failed("The Sales reader (/api/sales)", (S && S.error) || "no answer")); return out; }
  append(out, constraintCallout(S), channels(S, L, D, ctx, go), boardCard(S, go));
  return out;
}

function constraintCallout(S) {
  const c = S.constraint || {};
  const tone = c.tone || "";
  return el("div", "sl-callout " + tone, [
    icon(tone === "good" ? "circle-check" : "alert-triangle", { size: 16, class: "ico" }),
    el("div", null, (c.segments || []).map((s) => (s.b != null ? el("b", null, s.b) : s.t))),
  ]);
}

function chRow(label, value, sub) {
  return el("div", "sl-ch-row", [el("span", "k", label), el("span", "v", [value, sub ? el("small", null, sub) : null])]);
}

function chCard({ name, ico, chip, rows, note, onOpen, cls, openWord }) {
  const head = el("div", "sl-ch-head", [icon(ico, { size: 15 }), el("h3", null, name),
    chip ? el("span", "hm-chip " + (chip[0] || ""), chip[1]) : null]);
  const body = [head, el("div", "sl-ch-rows", rows), note ? el("div", "sl-ch-note", note) : null,
    onOpen ? el("button", { class: "sl-ch-go", type: "button", on: { click: onOpen } }, openWord || `${name} →`) : null];
  return el("div", "sl-ch" + (cls ? " " + cls : ""), body);
}

function channels(S, L, D, ctx, go) {
  const u = S.upwork || {}, li = S.linkedin || {}, R = S.referrals || {};
  const W = u.weeks || [], last = W.length - 1, wk = W[last];
  const ids = u.week_ids || {};
  const pw = (u.proposals_week || [])[last], cw = (u.cold_week || [])[last], rw = (u.replies_week || [])[last];
  const dr = u.drafts || {};
  // 2026 cold proposals, sent → hired: propfunnel over the funnel's facts —
  // the same arithmetic and rows as Lab › Proposals for "This year"
  let year = null;
  if (F() && D && D.built) {
    const b = F().periodBounds("ytd", D.as_of || S.as_of);
    const st = F().stages(F().inPeriod((D.facts || []).filter((r) => r.k === "cold"), b));
    year = { st, inc: F().income(D.money, b), y: String(b.lo || "").slice(0, 4) };
  }
  const up = chCard({
    name: "Upwork", ico: "trending-up",
    chip: S.constraint && S.constraint.key === "sending" ? ["bad", "behind"] : pw != null && pw >= u.goal ? ["good", "on pace"] : null,
    rows: [
      chRow("Proposals this week", fig(pw, () => proposalDrill(`Proposals sent, week of ${DAY(wk)}`, factsOf(D, (ids.sent || {})[wk]),
        { subtitle: "cold proposals and accepted invitations — the bar on Home's scorecard" }), "proposals sent this week"),
        pw != null ? ` / ${u.goal}${cw != null ? ` · ${cw} cold` : ""}` : null),
      chRow("Clients who wrote back", fig(rw, () => proposalDrill(`Clients who wrote back, week of ${DAY(wk)}`, factsOf(D, (ids.replies || {})[wk]),
        { subtitle: "dated by their first message" }), "replies this week"), rw != null ? ` / ${u.reply_goal}` : null),
      chRow("Interviewing now", fig(u.interviewing, () => dealsListDrill("Interviewing on Upwork now",
        cardsByKeys(S, u.interviewing_keys), S.rules, "conversations Upwork still has open as an interview"), "interviews open now")),
      chRow("Drafts ready", u.drafts && dr.count != null
        ? linkNum(dr.count, (e) => draftsDrill(ctx, e.currentTarget, dr.count), { label: "drafts ready to send" })
        : fig(null), dr.count != null ? ` · last ${dr.days} days` : null),
      chRow(`${(year && year.y) || ""} cold: sent → hired`, year ? el("span", null, [
        linkNum(year.st[0].n, () => proposalDrill("Cold proposals sent this year", year.st[0].rows), { label: "cold proposals sent this year" }),
        " → ",
        linkNum(year.st[3].n, () => proposalDrill("Cold proposals that became a client this year", year.st[3].rows), { label: "cold proposals hired this year" }),
      ]) : fig(null)),
    ],
    note: year && year.inc && year.inc.all > 0
      ? ["Clients first met on Upwork paid you ", linkNum(fmt.usd(year.inc.total), () => incomeDrill(year.inc),
        { label: "money in this year from clients first met on Upwork" }),
      ` this year — ${sharePct(year.inc.share)} of all money in.`]
      : null,
    onOpen: () => go("upwork"), openWord: "Upwork tab →",
  });

  const liCopy = li.as_of ? `copy as of ${DAY(li.as_of)} ${fmt.dateTime(li.as_of).slice(11, 16)}` : "no copy yet";
  const liOld = li.as_of ? (Date.now() - Date.parse(li.as_of)) / 3.6e6 > 24 : false;
  const lin = li.never_synced ? chCard({ name: "LinkedIn", ico: "message-square", chip: ["", "no copy yet"],
    rows: [chRow("Buyer conversations", fig(null)), chRow("Comments, 7 days", fig(null)), chRow("Posts this week", fig(null))],
    note: "The tracker has never been copied in, so nothing here is measured.", onOpen: () => go("linkedin"), openWord: "LinkedIn tab →" })
    : chCard({
      name: "LinkedIn", ico: "message-square",
      chip: (li.buyer_conversations || 0) >= (li.target || 5) ? ["good", "on target"] : ["warn", "warming up"],
      rows: [
        chRow("Buyer conversations", fig(li.buyer_conversations, () => liDrill("Buyer conversations", (li.rows || {}).buyer, MSG_COLS,
          "a message ticked 'Buyer conversation' in the tracker"), "buyer conversations"), ` / ${li.target} by ${DAY(li.day90)}`),
        chRow("Comments, 7 days", fig(li.comments_7d, () => liDrill("Comments in the 7 days to today", (li.rows || {}).comments_7d,
          COMMENT_COLS, `the copy ends ${DAY(li.as_of)} — later days are not in it`), "comments in the last 7 days"),
        ` / ${li.comments_target_7d}`),
        chRow("Posts this week", fig(li.posts_this_week, () => liDrill("Posts this week", (li.rows || {}).posts_this_week, POST_COLS),
          "posts this week"), ` / ${li.posts_target_week}`),
        chRow("90-day check", el("b", "sl-num", `day ${li.day_n}`), " of 90"),
      ],
      note: [li.paused ? `The scheduled sync is paused (your call, ${DAY(li.paused_on)}); ` : "",
        el("b", null, liCopy), " — nothing after it is counted."],
      onOpen: () => go("linkedin"), openWord: "LinkedIn tab →", cls: liOld ? "stale" : "",
    });

  const cold = chCard({
    name: "Cold email", ico: "inbox", chip: ["", "not connected"],
    rows: [chRow("Sent", fig(null)), chRow("Replies", fig(null)), chRow("Meetings booked", fig(null))],
    note: (S.cold_email || {}).words, cls: "muted-card",
  });

  const winbackReady = (((L || {}).clients || {}).winback || {}).top || [];
  const drafts = winbackReady.filter((r) => r.draft);
  const ref = R.blocked ? chCard({ name: "Referrals & inbound", ico: "users", chip: ["bad", "held back"],
    rows: [chRow("Referral clients", fig(null)), chRow("Inbound leads", fig(null))],
    note: "Held back while the finance doctor is RED — telling a new client from an existing one needs the ledger.",
    onOpen: () => go("deals"), openWord: "Leads & deals →" })
    : chCard({
      name: "Referrals & inbound", ico: "users",
      chip: (R.inbound || []).length || (R.emails || []).length ? ["good", "coming in"] : null,
      rows: [
        chRow("Referral clients", fig((R.clients || []).length, () => refDrill(R.clients), "clients who came by referral"),
          " in the registry"),
        chRow("Referrals by email", fig((R.emails || []).length, () => refEmailDrill(R.emails), "referral emails from clients")),
        chRow("Inbound leads", fig((R.inbound || []).length, () => inboundDrill(R.inbound), "inbound leads"),
          (R.inbound || [])[0] ? ` · newest ${DAY(R.inbound[0].day)}` : null),
        chRow("Consultation calls booked", fig((R.calls || []).filter((c) => c.what !== "held").length, () => callsDrill(R.calls),
          "consultation calls booked in the last 90 days"), ` · 90 days${(R.calls || []).some((c) => c.what === "held")
          ? `, ${(R.calls || []).filter((c) => c.what === "held").length} recorded` : ""}`),
        chRow("Win-back drafts", ((L || {}).clients || {}).blocked ? fig(null)
          : fig(drafts.length, () => go("winback"), "win-back drafts ready"), " ready"),
      ],
      note: (R.inbound || [])[0] ? `Newest inbound: ${R.inbound[0].company}, ${R.inbound[0].via}, ${DAY(R.inbound[0].day)}.`
        : "No inbound lead in the leads table yet.",
      onOpen: () => go("deals"), openWord: "Leads & deals →",
    });
  return el("div", "sl-channels", [up, lin, cold, ref]);
}

function sharePct(x) {
  if (x == null) return "—";
  const p = 100 * x;
  return (p >= 99.5 && p < 100) || (p > 0 && p < 1) ? p.toFixed(1) + "%" : Math.round(p) + "%";
}

function incomeDrill(inc) {
  const how = { cold: "a cold proposal", invite: "an Upwork invitation", arranged: "a direct offer", contract: "an Upwork contract",
    payments: "Upwork payments", declared: "Upwork (as you said)" };
  openDrill({ title: "Money in this year from clients first met on Upwork", subtitle: "every payment since the month you met them, on every rail — the same sum as Lab › Flow for this year",
    rows: inc.clients || [], total: (inc.clients || []).length, amount: (c) => c.usd, wide: true, defaultSort: "biggest",
    columns: [
      { key: "name", label: "Client", render: (c) => el("b", null, c.name) },
      { key: "first", label: "First met", render: (c) => el("span", "muted nowrap", DAYY(c.first)) },
      { key: "by", label: "How", render: (c) => el("span", "muted small", how[c.by] || c.by || "—") },
      { key: "usd", label: "This year", num: true, render: (c) => fmt.usd2(c.usd) },
    ],
    note: `Everyone else paid ${fmt.usd2(inc.others)} this year (${sharePct(inc.all ? inc.others / inc.all : null)}).`,
    emptyText: "No payment this year from a client first met on Upwork." });
}

function cardsByKeys(S, keys) {
  const want = new Set(keys || []);
  return allCards(S).filter((c) => want.has(c.key));
}

function allCards(S) {
  const d = S.deals || {};
  return [].concat(...(d.columns || []).map((c) => c.cards), d.quiet || []);
}

const MSG_COLS = [
  { key: "sent_on", label: "Sent", render: (r) => el("span", "muted", DAY(r.sent_on)) },
  { key: "person", label: "To" }, { key: "type", label: "Type", cls: "muted" },
  { key: "replied", label: "Replied", render: (r) => (r.replied ? pill("yes", "ok") : el("span", "muted", "no")) },
  { key: "outcome", label: "Outcome" }, { key: "became", label: "Became" },
];
const COMMENT_COLS = [
  { key: "at", label: "When (IST)", render: (r) => el("span", "muted nowrap", fmt.dateTimeShort(r.at)) },
  { key: "person", label: "On whose post", render: (r) => (r.url ? extLink(r.url, r.person || "post") : r.person) },
  { key: "angle", label: "Angle", cls: "muted" },
  { key: "impressions", label: "Impressions", num: true, render: (r) => (r.impressions == null ? "—" : fmt.num(r.impressions)) },
  { key: "author_replied", label: "Author", render: (r) => (r.author_replied ? pill("replied", "ok") : r.author_liked ? pill("liked", "info") : el("span", "muted", "—")) },
];
const POST_COLS = [
  { key: "at", label: "Posted (IST)", render: (r) => el("span", "muted nowrap", fmt.dateTimeShort(r.at)) },
  { key: "post", label: "Post", render: (r) => (r.url ? extLink(r.url, r.post || "post") : r.post) },
  { key: "impressions", label: "Impressions", num: true, render: (r) => (r.impressions == null ? "—" : fmt.num(r.impressions)) },
  { key: "reactions", label: "Reactions", num: true }, { key: "comments", label: "Comments", num: true },
];

function liDrill(title, rows, columns, subtitle) {
  openDrill({ title, rows: rows || [], total: (rows || []).length, columns, subtitle, wide: true, search: true,
    emptyText: "Nothing in the tracker copy behind this figure." });
}

function refDrill(rows) {
  openDrill({ title: "Clients who came by referral", subtitle: "as the client registry says it (found_via / referred_by)",
    rows: rows || [], total: (rows || []).length, columns: [
      { key: "name", label: "Client", render: (r) => el("b", null, r.name) },
      { key: "referred_by", label: "Referred by", render: (r) => r.referred_by || (r.found_via === "other" ? "outside Upwork" : "—") },
      { key: "first_paid", label: "First paid", render: (r) => el("span", "muted", DAYY(r.first_paid)) },
    ], emptyText: "The registry names no referral client yet." });
}

function refEmailDrill(rows) {
  openDrill({ title: "Referral emails from clients", rows: rows || [], total: (rows || []).length, columns: [
    { key: "day", label: "Date", render: (r) => el("span", "muted", DAY(r.day)) },
    { key: "company", label: "From", render: (r) => el("b", null, r.company) },
    { key: "subject", label: "Subject" },
    { key: "link", label: "", render: (r) => (r.link ? extLink(r.link, "open") : null) },
  ], note: "Who they introduced is not linked by the system: the registry does not say yet who referred whom.",
  emptyText: "No referral email from a client on record." });
}

function inboundDrill(rows) {
  openDrill({ title: "Inbound leads", subtitle: "website forms and inbound email from buyers — pitches, downloads and helpdesk tickets left out",
    rows: rows || [], total: (rows || []).length, columns: [
      { key: "day", label: "Arrived", render: (r) => el("span", "muted", DAY(r.day)) },
      { key: "company", label: "Company", render: (r) => el("b", null, r.company) },
      { key: "via", label: "Via", cls: "muted" },
      { key: "subject", label: "What they wrote" },
      { key: "verdict", label: "Now", render: (r) => el("span", "small", r.verdict || "—") },
    ], emptyText: "No inbound lead on record." });
}

function callsDrill(rows) {
  openDrill({ title: "Consultation calls, last 90 days", subtitle: "Calendly bookings and recorded calls (Fathom, Fireflies, the ClickUp notetaker)",
    rows: rows || [], total: (rows || []).length, columns: [
      { key: "day", label: "Date", render: (r) => el("span", "muted", DAY(r.day)) },
      { key: "person", label: "Who", render: (r) => el("b", null, r.person) },
      { key: "what", label: "What", render: (r) => (r.what === "held" ? "call held (recorded)" : `booked${r.for ? " for " + DAY(r.for) : ""}`) },
      { key: "key", label: "Company", render: (r) => el("span", "muted small", r.key && !r.key.startsWith("call:") ? r.key.replace(/^mail:/, "") : "not known") },
    ], emptyText: "No consultation call booked in the last 90 days." });
}

/* ── the deals board ───────────────────────────────────────────────────────── */

const COL_HINT = {
  lead: () => "a buyer wrote in; nothing back yet",
  talking: () => "they wrote back, or a call was booked or held",
  contract: () => "a contract, an invoice or work under way — no payment yet",
  won: (r) => `first payment on or after ${DAY(r.won_since)}`,
  lost: (r) => `Upwork closed it in the last ${r.lost_days} days`,
};
const COL_CAP = 5;          // cards shown per column; the rest open in one drill
const COL_EMPTY = {
  lead: "No new buyer is waiting for a first answer.",
  talking: "No live conversation or booked call.",
  contract: "Nothing agreed and waiting on a first payment.",
  won: "No new client paid for the first time in this window.",
  lost: "Nothing closed against you in the last 90 days.",
};

function boardCard(S, go) {
  const d = S.deals || {};
  const r = S.rules || {};
  const sub = "every channel on one board, one card per company — a deal moves by itself when the evidence shows up: a reply, a call, a contract, the first payment";
  if (d.blocked) return card("Deals in play", sub, blockedPanel("Deals held back", d.reds, d.reason), null, "sl-board-card");
  const cols = (d.columns || []).map((c) => {
    const label = c.id === "won" ? `Won since ${DAY(r.won_since)}` : c.id === "lost" ? `Lost (${r.lost_days} days)` : c.label;
    return el("div", "sl-col t-" + c.id, [
      el("div", "sl-colh", [el("b", null, label), el("span", "sl-cnt", String(c.cards.length))]),
      el("div", "sl-colsub", COL_HINT[c.id] ? COL_HINT[c.id](r) : ""),
      c.cards.length ? c.cards.slice(0, COL_CAP).map((x) => dealCard(x, r)) : el("div", "sl-colnone", COL_EMPTY[c.id] || "Nothing here."),
      c.cards.length > COL_CAP ? el("button", { class: "sl-colmore", type: "button",
        on: { click: () => dealsListDrill(label, c.cards, r, COL_HINT[c.id] ? COL_HINT[c.id](r) : null) } },
      `+${c.cards.length - COL_CAP} more — all ${c.cards.length}`) : null,
    ]);
  });
  const q = d.quiet || [];
  return card("Deals in play", sub, [
    el("div", "sl-board", cols),
    q.length ? el("div", "sl-quiet", [
      el("span", "muted", `Gone quiet — no new evidence in ${r.active_days} days: `),
      ...q.map((c, i) => [i ? el("span", "muted", " · ") : null,
        el("button", { class: "sl-quietbtn", type: "button", on: { click: () => dealDrill(c, r) },
          attrs: { title: `${c.why || ""} (${DAY(c.why_day)})` } }, `${c.name} (${DAY(c.last)})`)]),
    ]) : null,
  ], goBtn("Every deal, and why →", () => go("deals")), "sl-board-card");
}

function dealCard(c, rules) {
  const ch = (c.channels || []).filter((x) => x !== "ledger").slice(0, 2);
  const quiet = c.quiet_days != null && c.quiet_days >= 14 && c.stage !== "won" && c.stage !== "lost";
  return el("button", { class: "sl-deal t-" + c.stage, type: "button", on: { click: () => dealDrill(c, rules) },
    attrs: { title: "the evidence behind this card" } }, [
    el("div", "sl-deal-top", [el("b", "sl-deal-name", c.name)]),
    el("div", "sl-deal-why", c.why || "—"),
    el("div", "sl-deal-meta", [
      ...ch.map((x) => el("span", "sl-tag", CHANNEL[x] || x)),
      el("span", "sl-deal-day", c.stage === "won" && c.first_paid ? `first paid ${DAY(c.first_paid.day)}` : DAY(c.why_day)),
      quiet ? el("span", "sl-deal-quiet", `quiet ${c.quiet_days} d`) : null,
    ]),
  ]);
}

/* ══ Upwork ═══════════════════════════════════════════════════════════════ */

export function upworkView(S, D, ctx, go) {
  const out = el("div", "stack sl-page");
  if (!S || S.error) { out.append(failed("The Sales reader (/api/sales)", (S && S.error) || "no answer")); return out; }
  const u = S.upwork || {};
  const W = u.weeks || [];
  const ids = u.week_ids || {};
  const pw = u.proposals_week || [], cw = u.cold_week || [], rw = u.replies_week || [];
  const weekDrill = (i, which) => {
    const w = W[i];
    const list = which === "replies" ? (ids.replies || {})[w] : which === "cold" ? (ids.cold || {})[w] : (ids.sent || {})[w];
    const title = which === "replies" ? `Clients who wrote back, week of ${DAY(w)}` : which === "cold"
      ? `Cold proposals, week of ${DAY(w)}` : `Proposals sent, week of ${DAY(w)}`;
    proposalDrill(title, factsOf(D, list), { subtitle: which === "replies" ? "dated by their first message" : "cold proposals and accepted invitations" });
  };
  const chart = svgBox(barChart({
    data: W.map((w, i) => ({
      l: i % 2 ? "" : DAY(w), v: pw[i] || 0, cls: pw[i] == null ? "sl-unmeasured" : "",
      tip: pw[i] == null ? `week of ${DAY(w)}: not measured`
        : `week of ${DAY(w)}: ${pw[i]} sent (${cw[i] ?? "—"} cold, ${pw[i] - (cw[i] || 0)} invitations), ${rw[i] ?? "—"} wrote back — click for the proposals`,
    })),
    line: rw, target: u.goal, curIdx: W.length - 1, w: 680, h: 230, intOnly: true, fmtV: (v) => String(Math.round(v)),
  }), "sl-clickchart");
  chart.addEventListener("click", (e) => {
    const r = e.target && e.target.closest ? e.target.closest("rect[data-i]") : null;
    if (r) weekDrill(Number(r.getAttribute("data-i")), "sent");
  });
  const last = W.length - 1;
  const weeksTable = expander("every week as numbers, each one opening its proposals", (body) => {
    body.appendChild(table({
      wrapClass: "sl-table", rows: W.map((w, i) => ({ w, i })).reverse(),
      columns: [
        { key: "w", label: "Week of", render: (r) => el("span", "nowrap", DAY(r.w) + (r.i === last ? " (so far)" : "")) },
        { key: "s", label: "Sent", num: true, render: (r) => fig(pw[r.i], () => weekDrill(r.i, "sent"), `proposals sent week of ${r.w}`) },
        { key: "c", label: "Cold", num: true, render: (r) => fig(cw[r.i], () => weekDrill(r.i, "cold"), `cold proposals week of ${r.w}`) },
        { key: "r", label: "Wrote back", num: true, render: (r) => fig(rw[r.i], () => weekDrill(r.i, "replies"), `replies week of ${r.w}`) },
      ],
    }));
  });
  const left = card("Proposals sent per week", `cold + invitations · your goal ${u.goal} a week · click a week for its proposals`, [
    chart,
    el("div", "hm-legend", [el("span", null, [el("i", "sw-bar"), "proposals sent"]),
      el("span", null, [el("i", "sw-line"), "clients who wrote back (by the week they wrote)"]),
      el("span", null, [el("i", "sw-target"), `goal ${u.goal}`]),
      el("span", null, "this week is the paler bar — it is not over")]),
    weeksTable,
  ]);

  let right;
  if (!F() || !D || !D.built) {
    right = card("Cold proposals this year", null, notice("warn", (D && D.reason) || "The proposal facts (/api/upwork/funnel) could not be read."));
  } else {
    const b = F().periodBounds("ytd", D.as_of || S.as_of);
    const rows = F().inPeriod((D.facts || []).filter((r) => r.k === "cold"), b);
    const st = F().stages(rows);
    const b3 = F().periodBounds("3m", D.as_of || S.as_of);
    const st3 = F().stages(F().inPeriod((D.facts || []).filter((r) => r.k === "cold"), b3));
    const strays = F().strays(rows);
    right = card(`${String(b.lo).slice(0, 4)}, cold proposals`, "sent → opened → wrote back → hired; each step opens its rows", [
      funnelShape([
        { label: "Sent", short: "those sent", n: st[0].n, onClick: () => proposalDrill("Cold proposals sent this year", st[0].rows) },
        { label: "Opened by the client", short: "those opened", n: st[1].n,
          onClick: () => proposalDrill("Opened by the client", st[1].rows, { subtitle: "Upwork records the open, or the client wrote back" }) },
        { label: "Wrote back", short: "those who wrote back", n: st[2].n, onClick: () => proposalDrill("The client wrote back", st[2].rows) },
        { label: "Hired you", n: st[3].n, onClick: () => proposalDrill("Became a client", st[3].rows) },
      ], { compact: true, title: "This year's cold proposals" }),
      el("div", "sl-note", [`Last 3 months: ${st3[0].n} sent, ${st3[1].n} opened, ${st3[2].n} wrote back, ${st3[3].n} hired.`,
        strays.length ? ` ${plural(strays.length, "hire")} with no reply on record ${strays.length === 1 ? "is" : "are"} counted at Hired only on Lab › Proposals.` : "",
        " What moves each step (opens, boosts, first lines, the running test): ",
        el("button", { class: "linktext", type: "button", on: { click: () => go("proposals") } }, "Lab › Proposals")]),
    ]);
  }
  append(out, el("div", "sl-grid", [left, right]), draftsCard(S, ctx));
  return out;
}

function draftsCard(S, ctx) {
  const dr = (S.upwork || {}).drafts || {};
  const top = dr.top || [];
  const sub = dr.count == null ? "not measured — the scanner's tables are not in this database"
    : `${plural(dr.count, "draft")} written in the last ${dr.days} days and not sent · the best ${top.length} by score · you send them, nothing here does`;
  const rows = top.map((d) => {
    const open = d.job_url ? el("a", { class: "btn sm ghost", href: d.job_url, target: "_blank", rel: "noopener",
      attrs: { "aria-label": `open ${d.title} on Upwork` } }, ["Open on Upwork", icon("arrow-up-right", { size: 12 })]) : null;
    return el("tr", null, [
      el("td", null, el("div", "stack-1", [el("b", null, d.title || d.id),
        el("span", "muted small", [d.bucket ? `card in ${d.bucket}` : "card not read yet", d.draft_word_count ? ` · ${d.draft_word_count} words` : ""])])),
      el("td", "num", el("b", null, String(d.score))),
      el("td", "muted nowrap", DAY(d.d)),
      el("td", "sl-opening muted small", d.opening ? d.opening + (d.opening.length >= 170 ? "…" : "") : "—"),
      el("td", "nowrap sl-acts", [btn("Copy", (e) => copyText(d.draft_proposal, e.currentTarget),
        { sm: true, icon: "copy", aria: `copy the draft for ${d.title}` }), open]),
    ]);
  });
  const body = top.length ? el("div", "tablewrap sl-table", el("table", null, [
    el("thead", null, el("tr", null, ["Job", "Score", "Scored", "The draft opens with", ""].map((h, i) =>
      el("th", { class: i === 1 ? "num" : "" }, h)))),
    el("tbody", null, rows)])) : emptyState(dr.count === 0 ? "No hot job drafted in the last 10 days is waiting — a real zero."
    : "No draft to list.", { icon: "file-text" });
  return card("Best drafts, ready to send", sub, [
    body,
    el("div", "sl-note", [
      dr.count != null ? ["All ", linkNum(dr.count, (e) => draftsDrill(ctx, e.currentTarget, dr.count), { label: "every draft ready to send" }),
        " are on Upwork › Jobs › Drafts to review (hot, drafted, not applied, ClickUp card still new). "] : null,
      dr.low_skipped ? `${plural(dr.low_skipped, "draft")} you moved to Low Priority ${dr.low_skipped === 1 ? "is" : "are"} left out of this list. ` : "",
      "Copy puts the draft on your clipboard; Open takes you to the job. Nothing on this page sends anything.",
    ]),
  ], goBtn("Upwork › Jobs →", () => ctx.navigate("upwork", { view: "jobs" })), "sl-flush");
}

/* ══ LinkedIn ═════════════════════════════════════════════════════════════ */

const PEOPLE_COLS = [
  { key: "name", label: "Person", render: (r) => (r.url ? extLink(r.url, r.name || "—") : el("span", null, r.name || "—")) },
  { key: "company", label: "Company", cls: "muted" }, { key: "segment", label: "Segment", cls: "muted" },
  { key: "stage", label: "Stage" }, { key: "comments", label: "Comments", num: true }, { key: "replied", label: "Replies", num: true },
];

export async function linkedinView(S, ctx) {
  const out = el("div", "stack sl-page");
  let d;
  try { d = await ctx.api("/api/linkedin"); } catch (e) {
    if (e && e.unauthorized) throw e;
    out.append(failed("The LinkedIn reader (/api/linkedin)", String((e && e.message) || e)));
    return out;
  }
  const li = (S && S.linkedin) || {};
  if (d.never_synced) {
    out.append(notice("warn", d.note || "The LinkedIn tracker has not been copied in yet — nothing here is measured."));
    return out;
  }
  const old = (Date.now() - Date.parse(d.as_of)) / 3.6e6 > 24;
  out.append(notice(old ? "warn" : "info", [
    "Copied from the Airtable tracker on ", el("b", null, `${DAY(d.as_of)} at ${fmt.dateTime(d.as_of).slice(11, 16)} IST`), ".",
    li.paused ? ` The scheduled sync is paused — your call on ${DAY(li.paused_on)} — so nothing after that copy is counted here or on Home.` : "",
  ]));
  const r = d.results || {}, rel = d.relationships || {}, fu = d.funnel || {};
  const check = card("The 90-day check", `${r.target} buyer conversations by ${DAYY(r.day90)}`, [
    el("div", "sl-li-gate", [
      ring({ label: "Buyer conversations", value: r.buyer_conversations, target: r.target, size: 96,
        note: r.buyer_conversations ? `${r.days_left} days left` : `${r.days_left} days left · ${r.note || "none marked yet"}`,
        onClick: () => liDrill("Buyer conversations", (r.rows || {}).buyer, MSG_COLS,
          "a message ticked 'Buyer conversation' in the tracker") }),
      runway({ label: "The 90 days", at: r.day_n, of: 90, sub: `from ${DAY(r.day0)}`,
        marks: [{ at: 30, label: "day 30" }, { at: 60, label: "day 60" }, { at: 90, label: "day 90" }] }),
    ]),
    el("div", "sl-note", ["Comments first, DMs only after a reply — the conversations are expected late in the window. ",
      fu.commented != null ? [linkNum(fu.commented, () => liDrill("Every comment", (fu.rows || {}).comments, COMMENT_COLS), { label: "comments posted" }),
        " comments so far; ", linkNum(fu.author_replied || 0, () => liDrill("Comments the author replied to", (fu.rows || {}).replied, COMMENT_COLS),
          { label: "authors who replied" }), " authors replied. "] : null,
      `${r.messages ? plural(r.messages, "message") + " sent" : "No DM or connection request sent yet"}.`]),
  ]);
  const stages = Object.entries(rel.by_stage || {}).map(([stage, n]) => ({ stage, n }));
  const isExit = (x) => /paused|not a fit|lost|closed/i.test(x.stage);
  const ladder = stages.filter((x) => !isExit(x)), exits = stages.filter(isExit);
  const stageDrill = (x) => (x.n ? () => liDrill(`Stage: ${x.stage}`, (rel.rows || {})["stage:" + x.stage] || [], PEOPLE_COLS) : null);
  const lad = card("The ladder", `${fmt.num(rel.people)} people watched · a person climbs as they reply`, [
    funnelShape(ladder.map((x) => ({ label: x.stage, short: x.stage.toLowerCase(), n: x.n,
      tone: /client/i.test(x.stage) ? "good" : null, onClick: stageDrill(x) })), { compact: true, title: "People by stage" }),
    exits.length ? el("div", "sl-note", ["Off the ladder: ", exits.map((x, i) => [i ? " · " : "",
      x.n ? linkNum(x.n, stageDrill(x), { label: `people ${x.stage}` }) : el("b", null, "0"), ` ${x.stage.toLowerCase()}`])]) : null,
  ]);
  append(out, el("div", "sl-grid even", [check, lad]),
    el("div", "sl-note", ["Pace, the commenting funnel, our posts and the profile stay where they were: ",
      el("button", { class: "linktext", type: "button", on: { click: () => ctx.navigate("linkedin") } }, "LinkedIn (Machine room) →")]));
  return out;
}

/* ══ Leads & deals ════════════════════════════════════════════════════════ */

const VERDICT_ORDER = { open: 0, client: 1, referral: 2, lost: 3, not_lead: 4 };

function leadRowsDrill(g) {
  const rows = (g.rows || []).map((x) => Object.assign({ what: "email" }, x));
  openDrill({
    title: g.company, subtitle: g.verdict ? g.verdict.words : null, wide: true,
    rows, total: rows.length, time: (x) => x.day, defaultSort: "newest", search: (x) => `${x.subject || ""} ${x.email || ""}`,
    columns: [
      { key: "day", label: "Arrived", render: (x) => el("span", "muted nowrap", DAY(x.day)) },
      { key: "subject", label: "What they wrote", render: (x) => el("div", "stack-1", [el("span", null, x.subject || "—"),
        el("span", "muted small", [x.email || "", x.source ? ` · ${String(x.source).replace("_", " ")}` : ""])]) },
      { key: "status", label: "Old status", render: (x) => el("span", "muted small", x.status === "no" ? `not a fit${x.note ? " — " + x.note.slice(0, 90) : ""}` : x.status || "—") },
      { key: "permalink", label: "", render: (x) => (x.permalink ? extLink(x.permalink, "open") : null) },
    ],
    note: (g.next || []).length ? "What happened next: " + g.next.slice(0, 6).map((n) => `${DAY(n.day)} ${n.words}`).join(" · ") : null,
  });
}

export function dealsView(S, ctx, go) {
  const out = el("div", "stack sl-page");
  if (!S || S.error) { out.append(failed("The Sales reader (/api/sales)", (S && S.error) || "no answer")); return out; }
  const Ld = S.leads || {};
  if (!Ld.built) { out.append(notice("warn", Ld.reason || "The leads table is not in this database yet.")); }
  const companies = (Ld.companies || []).slice();
  const newOnes = companies.filter((g) => g.n_new);
  const kinds = Ld.new_by_verdict || {};
  const named = (kind) => newOnes.filter((g) => (g.verdict || {}).kind === kind);
  const say = (list) => list.map((g) => `${g.company}${g.n_new > 1 ? ` (${g.n_new} rows)` : ""}`).join(", ");
  if (Ld.built && Ld.old_new) {
    out.append(el("div", "sl-callout info", [icon("info", { size: 16, class: "ico" }), el("div", null, [
      "The old Leads list counts ", el("b", null, plural(Ld.old_new, "new lead")), ". Grouped by company and checked against what happened next, they are ",
      el("b", null, plural(Ld.new_companies || newOnes.length, "company", "companies")), ": ",
      [["open", "open lead", "open leads"], ["client", "already a client", "already clients"], ["referral", "referral", "referrals"],
        ["lost", "lost", "lost"], ["not_lead", "not a lead", "not leads"]]
        .filter(([k]) => kinds[k]).map(([k, one, many], i) => [i ? ", " : "", el("b", null, `${kinds[k]} ${kinds[k] === 1 ? one : many}`),
          named(k).length ? ` (${say(named(k))})` : ""]),
      ". Pitches, downloads and our own mail never count as leads; a client's mail never does either.",
    ])]));
  }
  const buyers = companies.filter((g) => (g.verdict || {}).kind !== "not_lead")
    .sort((a, b) => (VERDICT_ORDER[(a.verdict || {}).kind] ?? 9) - (VERDICT_ORDER[(b.verdict || {}).kind] ?? 9) || String(b.last).localeCompare(String(a.last)));
  const notLeads = companies.filter((g) => (g.verdict || {}).kind === "not_lead");
  const cols = [
    { key: "company", label: "Company", render: (g) => el("div", "stack-1", [
      el("button", { class: "linkname", type: "button", on: { click: () => leadRowsDrill(g) } }, g.company),
      el("span", "muted small", (g.domains || []).join(", "))]) },
    { key: "n", label: "Emails", num: true, render: (g) => el("div", "stack-1", [linkNum(g.n, () => leadRowsDrill(g), { label: `emails from ${g.company}` }),
      g.n_new ? el("span", "muted small nowrap", `${g.n_new} "new" in the old list`) : null]) },
    { key: "first", label: "First / last", render: (g) => el("span", "muted nowrap", g.first === g.last ? DAY(g.first) : `${DAY(g.first)} – ${DAY(g.last)}`) },
    { key: "verdict", label: "What it really is", render: (g) => el("div", "stack-1", [
      pill((VERDICT[(g.verdict || {}).kind] || ["—"])[0], (VERDICT[(g.verdict || {}).kind] || [])[1]),
      el("span", "small", (g.verdict || {}).words || "")]) },
    { key: "next", label: "What happened next", render: (g) => ((g.next || []).length
      ? el("ul", "sl-next", g.next.slice(0, 3).map((n) => el("li", null, [el("span", "muted nowrap", DAY(n.day) + " "), n.words])))
      : el("span", "muted small", (g.verdict || {}).kind === "not_lead" ? "—" : "nothing on record")) },
  ];
  out.append(card("The leads, by company", "the old Leads list's rows, grouped — open a company for its emails", [
    buyers.length ? table({ columns: cols, rows: buyers, wrapClass: "sl-table" }) : emptyState("No buyer in the leads table yet.", { icon: "inbox" }),
    notLeads.length ? expander(`${plural(notLeads.length, "company", "companies")} that are not leads — vendors pitching, people offering work, downloads, our own mail, a helpdesk`,
      (body) => { body.appendChild(table({ columns: cols, rows: notLeads, wrapClass: "sl-table" })); }) : null,
  ], el("button", { class: "act", type: "button", on: { click: () => go("leads") } }, "Lab › Lead list →")));

  const d = S.deals || {};
  if (d.blocked) {
    out.append(blockedPanel("Deals held back", d.reds, d.reason));
    return out;
  }
  const every = allCards(S);
  const order = { lead: 0, talking: 1, contract: 2, won: 3, lost: 4, quiet: 5 };
  every.sort((a, b) => (order[a.stage] - order[b.stage]) || String(b.why_day || "").localeCompare(String(a.why_day || "")));
  out.append(card("Every deal, and why it sits where it does", `${plural(every.length, "company", "companies")} on the board or gone quiet · read from the evidence each time the page loads`, [
    every.length ? table({ wrapClass: "sl-table", rows: every, columns: [
      { key: "name", label: "Company", render: (c) => el("button", { class: "linkname", type: "button", on: { click: () => dealDrill(c, S.rules) } }, c.name) },
      { key: "stage", label: "Column", render: (c) => pill(c.stage === "won" ? `Won` : STAGE_WORDS[c.stage] || c.stage, STAGE_TONE[c.stage]) },
      { key: "why", label: "Why — the evidence", render: (c) => el("span", null, [c.why || "—", c.why_day ? el("span", "muted", ` · ${DAY(c.why_day)}`) : null]) },
      { key: "channels", label: "Seen on", render: (c) => el("span", "muted small", (c.channels || []).map((x) => CHANNEL[x] || x).join(", ")) },
      { key: "ev", label: "Evidence", num: true, render: (c) => linkNum(c.evidence_total, () => dealDrill(c, S.rules), { label: `evidence for ${c.name}` }) },
    ] }) : emptyState("No deal on record yet.", { icon: "inbox" }),
    el("div", "sl-note", [`How a deal moves: ${whyLine({ stage: "lead" }, S.rules).split(" Read")[0]} `,
      "Talking: they wrote back, or a call was booked, accepted or held. Proposal / contract: an Upwork contract, an invoice or work logged in Ops, with no payment yet. ",
      `Won: the first payment, on or after ${DAY((S.rules || {}).won_since)}. Lost: Upwork closed it in the last ${(S.rules || {}).lost_days} days. `,
      "A client who paid before the evidence is a client, not a lead."]),
  ]));
  return out;
}

/* ══ Win-back ═════════════════════════════════════════════════════════════ */

export function winbackView(L, ctx, go) {
  const out = el("div", "stack sl-page");
  if (!L || L.error) { out.append(failed("The lifecycle reader (/api/lifecycle)", (L && L.error) || "no answer")); return out; }
  const C = L.clients || {};
  if (!L.built) { out.append(emptyState(L.reason || "The pipeline has no data yet.", { icon: "info" })); return out; }
  if (C.blocked) {
    out.append(blockedPanel("Win-back held back", C.reds, C.reason || "the finance doctor is RED, so who stopped paying is held back until the ledger reconciles"));
    return out;
  }
  const wb = C.winback || { top: [], left_out: [] };
  const rules = C.rules || {};
  const top = wb.top || [];
  const ready = top.filter((r) => r.draft);
  out.append(el("p", "sl-lede", [el("b", null, plural(top.length, "past client")), ` worth a check-in, best first: they stopped paying at least ${rules.quiet_days} days ago and paid at least ${fmt.usd(rules.min_paid_usd)} in all. `,
    el("b", null, plural(ready.length, "draft")), ` written (up to ${rules.weekly_drafts} a week) — you send them; nothing here does.`]));
  const rows = top.map((r, i) => Object.assign({ rank: i + 1 }, r));
  out.append(card("Worth a check-in", "ranked by the points below — every point says why", [
    rows.length ? table({ wrapClass: "sl-table", rows, columns: [
      { key: "rank", label: "#", num: true, render: (r) => el("span", "muted", String(r.rank)) },
      { key: "name", label: "Past client", render: (r) => el("div", "stack-1", [
        r.key && !String(r.key).startsWith("~")
          ? el("button", { class: "linkname", type: "button", attrs: { title: `open ${r.name} on Clients` },
            on: { click: () => ctx.navigate("clients", "client=" + encodeURIComponent(r.key)) } }, r.name)
          : el("b", null, r.name),
        el("span", "muted small", (r.origin || {}).words || "")]) },
      { key: "paid_usd", label: "Paid in all", num: true, render: (r) => el("b", "nowrap", fmt.usd(r.paid_usd)) },
      { key: "quiet_days", label: "Stopped", render: (r) => el("div", "stack-1", [el("span", "nowrap", `${fmt.num(r.quiet_days)} days ago`),
        el("span", "muted small nowrap", `last paid ${DAYY(r.last_paid)}`)]) },
      { key: "why", label: "Why now", render: (r) => el("div", "stack-1", [
        r.angle ? el("span", "small", r.angle) : null,
        el("span", "muted small", `${r.score} points: ${(r.why || []).join(" · ")}`)]) },
      { key: "draft", label: "Draft", render: (r) => (r.draft
        ? el("div", "stack-1", [btn("Copy draft", (e) => copyText(r.draft.body, e.currentTarget),
          { sm: true, icon: "copy", aria: `copy the check-in draft for ${r.name}` }),
        el("span", "muted small nowrap", `drafted ${DAY(r.draft.at)}${r.resting_until ? ` · next after ${DAY(r.resting_until)}` : ""}`)])
        : el("span", "muted small", r.resting_until ? `rests until ${DAY(r.resting_until)}` : "no draft yet")) },
      { key: "room", label: "", render: (r) => (r.room && r.room.room
        ? extLink("https://www.upwork.com/ab/messages/rooms/" + r.room.room, "conversation") : el("span", "muted small", "by email")) },
    ] }) : emptyState("Nobody to suggest yet.", { icon: "users" }),
    el("div", "sl-note", ["The points, so the order can be argued with: money paid in all (up to 40), how many months they paid in (up to 15),",
      " how recently they stopped (up to 25), came back before (10), referred someone (5), an angle from the conversation (5);",
      " no Upwork conversation on record costs 5.",
      (wb.left_out || []).length ? " Not suggested: " + Object.entries((wb.left_out || []).reduce((m, r) => { m[r.reason] = (m[r.reason] || 0) + 1; return m; }, {}))
        .map(([k, n]) => `${n} ${k}`).join(", ") + "." : "",
      " Every past client by where they are now: ",
      el("button", { class: "linktext", type: "button", on: { click: () => go("after") } }, "Lab › After the hire"), "."]),
  ], null, "sl-flush"));
  return out;
}
