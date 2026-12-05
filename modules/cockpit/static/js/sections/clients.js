// ═══════════════════════════════════════════════════════════════════════════
// sections/clients.js — How is each account? (the cockpit redesign he picked,
// Direction A, phase 2, 2026-12-04; spec etherwise-v3-cockpit-redesign-2026-12.md
// §2: "Portfolio: health with reasons, 12 months, last 90 days + share, owed,
// done (2 wks), automation fails (30 d), last contact, calls (14 d); a page per
// client (overview, money, delivery, promises by call, automations)".)
//
//   #/clients                  PORTFOLIO (the default sub-tab): every account,
//                              grouped Paying now · New · Watch, and a short
//                              More footer (idle Upwork contracts, win-back)
//   #/clients?view=ledger      ALL CLIENTS (LEDGER): the previous Clients page,
//                              whole — working with now / everyone / needs a
//                              look — one level down. Its old ?view=now|all|look
//                              bookmarks land on it.
//   #/clients?client=<id>      ONE CLIENT: the head, then Overview · Money ·
//                              Delivery · Promises · Automations (&tab=…)
//
// READERS: /api/clients/portfolio and /api/clients/page (portfolio.py) — built
// on the Money tab's own rows, the invoices rail, Ops and the Work board's call
// cards, so no number here can disagree with its twin elsewhere. The ledger
// view keeps /api/clients and /api/clients/transactions.
//
// HEALTH IS EXPLAINABLE: hover the word for every reason; his rule of 27 Aug
// 2026 holds — receipts alone never make a client "at risk"; a drop in
// payments says "check invoices and hours", with the invoices and hours.
//
// TWO RULES THIS FILE OBEYS LITERALLY:
//   `—` = not measured · `0` = a real zero, and it says why (a title).
//   Every figure drills, and the drill states the true total.
// DRAFTS ONLY: nothing on this page sends, closes or changes anything.
// ═══════════════════════════════════════════════════════════════════════════

"use strict";

import {
  el, append, clear, fmt, dash, heading, card, kpi, pill, chip, btn, table,
  emptyState, notice, toast, icon, extLink,
} from "../ui.js";
import { openDrill, cols } from "../drill.js";
import { subtabs, remember, recall } from "../subtabs.js";
import { openDossier } from "./knowledge.js";
import { spark, barChart, money } from "../viz.js";
import { railOf, txLink } from "./money_tx.js";

// wide: the portfolio is a nine-column table — full screen, his word (5 Dec)
export const meta = { title: "Clients", hint: "how is each account?", wide: true };

const SORT_KEY = "ew_cockpit_clients_sort";
const LEDGER_VIEW_KEY = "ew_cockpit_clients_ledger_view";
const PAGE_TAB_KEY = "ew_cockpit_client_tab";
const OLD_VIEWS = ["now", "all", "look"];
const PAGE_TABS = [["overview", "Overview"], ["money", "Money"], ["delivery", "Delivery"],
  ["promises", "Promises"], ["automations", "Automations"]];

const MON = (m) => new Date(m + "-15T12:00:00").toLocaleDateString("en-GB", { month: "short" });
const MONY = (m) => new Date(m + "-15T12:00:00").toLocaleDateString("en-GB", { month: "short", year: "numeric" });
const DAY = (iso) => (iso ? new Date(String(iso).slice(0, 10) + "T12:00:00")
  .toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "—");
const DAYY = (iso) => (iso ? new Date(String(iso).slice(0, 10) + "T12:00:00")
  .toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "—");
const plural = (n, one, many) => `${fmt.num(n)} ${n === 1 ? one : (many || one + "s")}`;
const svg = (html) => el("div", { class: "pf-svg", html });   // our own SVG strings (viz.js escapes its text)

export async function render(root, ctx) {
  const id = (ctx.params.get("client") || "").trim();
  if (id) {
    await renderClientPage(root, ctx, id);
    return;
  }
  await renderSection(root, ctx);
}

/* ══════════════════════════════════════════════════════════════════════════
   THE SECTION: head + KPIs, then Portfolio | All clients (ledger)
   ══════════════════════════════════════════════════════════════════════════ */

async function renderSection(root, ctx) {
  // the old sub-tabs (now / all / look) live inside the ledger view now; an
  // old bookmark must land on what it showed, not on an empty screen
  const asked = ctx.params.get("view");
  let params = ctx.params;
  if (OLD_VIEWS.includes(asked)) {
    remember(LEDGER_VIEW_KEY, asked);
    params = new URLSearchParams("view=ledger");
  }
  const p = await ctx.api("/api/clients/portfolio");
  if (p.blocked) {
    root.append(blockedPanel(p));
    return;
  }

  root.append(el("div", "pf-head", [
    el("div", null, [
      el("h1", null, "Clients"),
      el("p", null, "How is each account doing — money, owed, delivery, automations, contact — and who needs a look."),
    ]),
    el("span", "pf-asof", `ledger as of ${DAY(p.ledger_as_of)} · read ${DAY(p.as_of)}`),
  ]));
  root.append(kpiStrip(p, ctx));

  await subtabs(root, {
    section: "clients", ctx: Object.assign({}, ctx, { params }),
    tabs: [{ id: "portfolio", label: "Portfolio" }, { id: "ledger", label: "All clients (ledger)" }],
    badge: (id) => {
      if (id !== "portfolio") return null;
      const act = p.groups.reduce((n, g) => n + g.clients.filter((c) => c.health.level >= 2).length, 0);
      return act ? el("span", { class: "n hot", attrs: { title: `${act} need you to act` } }, String(act)) : null;
    },
    views: {
      portfolio: () => portfolioView(p, ctx),
      ledger: async () => {
        const host = el("div", "stack");
        await renderLedger(host, ctx);
        return host;
      },
    },
  });
}

function blockedPanel(d) {
  return el("div", "stack", [
    heading("Clients", "— gated"),
    el("div", "blocked", [
      el("h3", null, "Client economics hidden"),
      el("div", null, d.note || d.reason || "finance-doctor RED"),
      (d.reds || []).length ? el("ul", null, d.reds.map((r) => el("li", null, r))) : null,
      el("div", { class: "small muted", style: { marginTop: "12px" } },
        "Every figure on this page is a finance figure, so it is behind the same gate as Money:"
        + " nothing is shown from a ledger that does not reconcile. Run bin/finance-doctor for the"
        + " failing invariant."),
    ]),
  ]);
}

/* ── the four figures on top, each opening its rows ───────────────────────── */
function kpiStrip(p, ctx) {
  const k = p.kpis;
  const groups = Object.fromEntries(p.groups.map((g) => [g.id, g.clients]));
  const paying = groups.paying || [];
  const fresh = groups.new || [];
  const owed = k.owed || {};
  const conc = k.concentration || {};
  const wrap = el("div", "pf-kpis");

  wrap.appendChild(kpi({
    label: "Paying now",
    value: fmt.num(k.paying_now),
    sub: `paid in the last ${p.rules.paying_days} days`
      + (fresh.length ? ` · ${fresh.length} new (${fresh.map((c) => c.name).join(", ")})` : ""),
    onClick: () => openDrill({
      title: "Paying now",
      subtitle: `clients with a payment in the last ${p.rules.paying_days} days — Money's own rows`,
      rows: paying, total: paying.length,
      amount: (c) => c.v90, time: (c) => c.last_paid,
      columns: [
        { key: "name", label: "Client", render: (c) => clientLink(c, ctx) },
        { key: "last_paid", label: "Last paid", render: (c) => el("span", "muted", DAYY(c.last_paid)) },
        { key: "v90", label: "Last 90 days", num: true, render: (c) => fmt.usd2(c.v90) },
        { key: "share90", label: "Share", num: true, render: (c) => fmt.pct(c.share90, 1) },
      ],
      emptyText: "Nobody has paid in that window.",
    }),
  }));

  const v90rows = k.v90_rows || [];
  wrap.appendChild(kpi({
    label: "Last 90 days",
    value: fmt.usd(k.v90_total),
    sub: "received, net of refunds — the same rows as Home's “Who pays you”",
    onClick: () => openDrill({
      title: "Last 90 days — every payment",
      subtitle: "revenue and refunds dated in the last 90 days, from the Money tab's rows",
      rows: v90rows, total: v90rows.length,
      amount: (r) => r.u, time: (r) => r.dt,
      search: (r) => `${r.who || ""} ${r.d || ""} ${r.s || ""}`,
      facets: [{ label: "client", allLabel: "All clients", of: (r) => r.who }],
      columns: payCols(true),
      note: `The figure is ${fmt.usd2(k.v90_total)}: each payer's 90 days, added up the way Home adds them`
        + " (a payer whose refunds outweigh their payments in the window is left out of the total).",
      emptyText: "Nothing received in the last 90 days.",
    }),
  }));

  wrap.appendChild(kpi({
    label: "Owed to you",
    value: owed.available === false ? null : el("span", owed.late_usd > 0 ? "pf-warn" : null, fmt.usd2(owed.usd)),
    unmeasured: owed.available === false,
    sub: owed.available === false
      ? "the invoices rail has not run on this database — not a zero"
      : owed.count
        ? `${plural(owed.count, "open invoice")} · ${owed.late_count} late (${fmt.usd2(owed.late_usd)})`
        : "a real zero — no invoice of yours is open",
    onClick: owed.available === false ? null : () => openDrill({
      title: "Owed to you — open invoices",
      subtitle: "sent and not paid, from your sent invoice emails and each Wise pay link",
      rows: owed.items || [], total: owed.count,
      amount: (x) => x.usd, time: (x) => x.issued_on,
      columns: invoiceCols(true, ctx),
      note: owed.unattributed ? `${plural(owed.unattributed, "invoice")} could not be matched to a client`
        + " — counted in the total, listed without a name." : "Money › Owed to you has the aging and the paid list.",
      emptyText: "No invoice is open.",
    }),
  }));

  const over = conc.over_line || [];
  wrap.appendChild(kpi({
    label: "Concentration",
    value: fmt.pct(conc.share, 0),
    sub: (conc.names || []).length
      ? `${conc.names.join(" + ")}, last 90 days`
        + (over.length ? ` — ${over.length === 1 ? "one is" : "both are"} over your ${p.rules.share_line}% line` : "")
      : "nobody paid in the last 90 days",
    warn: null,
    onClick: () => openDrill({
      title: "Who pays you — last 90 days",
      subtitle: `each payer's share of ${fmt.usd2(k.v90_total)}; your line is ${p.rules.share_line}%`,
      rows: conc.rows || [], total: (conc.rows || []).length,
      amount: (r) => r.v90,
      columns: [
        { key: "name", label: "Client", render: (r) => (r.id ? clientLink(r, ctx) : r.name) },
        { key: "v90", label: "Last 90 days", num: true, render: (r) => fmt.usd2(r.v90) },
        { key: "share", label: "Share", num: true,
          render: (r) => el("span", r.share > p.rules.share_line ? "pf-warn strong" : null, fmt.pct(r.share, 1)) },
      ],
      emptyText: "Nobody paid in the last 90 days.",
    }),
  }));
  return wrap;
}

/* ══════════════════════════════════════════════════════════════════════════
   THE PORTFOLIO TABLE
   ══════════════════════════════════════════════════════════════════════════ */

function portfolioView(p, ctx) {
  const out = el("div", "stack pf-view");
  const tbl = el("table", "pf-table");
  const th = (label, sub, num, title) => el("th", { class: num ? "num" : null, attrs: title ? { title } : {} },
    [label, sub ? el("small", null, sub) : null]);
  tbl.appendChild(el("thead", null, el("tr", null, [
    th("Client", "how they pay"), th("Health", "hover for why"), th("12 months", "by month"),
    th("Last 90 days", "share · 25% line", true), th("Owed", "open invoices", true),
    th("Done", `${p.rules.delivery_days} days · Ops`, true, "Hours logged and tasks finished in Ops, last 14 days"),
    th("Fails", `${p.rules.incident_days} days · Ops`, true,
      `Client automations that failed: Ops incidents on their Make account, last ${p.rules.incident_days} days; stuck = open more than ${p.rules.stuck_hours} h`),
    th("Last contact", "email · Slack · Upwork · call"),
    th("Calls", `${p.rules.call_days} days`, true, "Recorded calls (Fathom, Fireflies, ClickUp notetaker), last 14 days"),
  ])));
  const body = el("tbody");
  const thisMonth = (p.as_of || "").slice(0, 7);
  p.groups.forEach((g) => {
    body.appendChild(el("tr", "pf-group", el("td", { attrs: { colspan: "9" } }, [
      el("b", null, `${g.label} · ${g.clients.length}`), el("span", null, g.hint)])));
    if (!g.clients.length) {
      body.appendChild(el("tr", "pf-none", el("td", { attrs: { colspan: "9" } },
        g.id === "new" ? "Nobody new right now — a client lands here with work under way and little or no money yet."
          : g.id === "watch" ? "Nothing to watch: no automation failing and nobody gone quiet in the last four months."
            : "Nobody paid in the window.")));
    }
    g.clients.forEach((c) => body.appendChild(clientRow(c, p, ctx, thisMonth)));
  });
  moreRows(p, ctx).forEach((tr) => body.appendChild(tr));
  tbl.appendChild(body);
  out.appendChild(el("div", "pf-tablewrap", tbl));
  out.appendChild(legend(p, ctx));
  return out;
}

function clientRow(c, p, ctx, thisMonth) {
  const go = () => {
    if (c.id) ctx.navigate("clients", { client: c.id });
    else drillPayments(c, `${c.name} — last 90 days`, c.rows90);
  };
  const tr = el("tr", { class: "pf-row" + (c.id ? "" : " unreg"), on: { click: go } });
  const fig = (content, onClick, label, title) => el("button", {
    class: "pf-fig", type: "button",
    attrs: { "aria-label": label, title: title || null },
    on: { click: (e) => { e.stopPropagation(); onClick(); } },
  }, content);

  // client + how they pay
  const via = railsOf(c.pays_via);
  append(tr, el("td", "pf-client", el("div", "pf-who", [
    el("div", "pf-avatar", c.initials),
    el("div", "pf-who-t", [
      el("button", {
        class: "pf-name", type: "button",
        attrs: { "aria-label": c.id ? `open ${c.name}` : `${c.name}: payments` },
        on: { click: (e) => { e.stopPropagation(); go(); } },
      }, c.name),
      el("div", "pf-via", c.id
        ? (via.length ? [via[0].rail, via.length > 1 ? el("span", null, ` · before: ${via.slice(1).map((v) => v.rail).join(", ")}`) : null]
          : c.milestones.length ? "Upwork (fixed-price milestones)" : "no payment yet")
        : "not in the client list — its payments are real"),
    ]),
  ])));

  // health: the word, the first reason, every reason on hover
  const h = c.health;
  append(tr, el("td", "pf-hcell", [
    healthChip(h),
    el("div", { class: "pf-reason", attrs: { title: h.reasons.map((r) => r.text).join("\n") } }, h.reasons[0] ? h.reasons[0].text : ""),
  ]));

  // 12 complete months (the current one is still filling)
  const months = c.months.filter((m) => m.m !== thisMonth).slice(-12);
  const vals = months.map((m) => m.usd);
  const cur = c.months.find((m) => m.m === thisMonth);
  const sparkTitle = `${MONY(months[0].m)} → ${MONY(months[months.length - 1].m)}: `
    + months.map((m) => `${MON(m.m)} ${money.k(m.usd)}`).join(", ")
    + (cur ? ` · ${MON(cur.m)} so far ${money.k(cur.usd)}` : "");
  append(tr, el("td", { class: "pf-spark", attrs: { title: sparkTitle } },
    vals.some((v) => v) ? svg(spark(vals, { w: 88, h: 26 })) : el("span", "pf-dim", "none yet")));

  // last 90 days + share, with the 25% line
  const line = p.rules.share_line;
  const over = c.share90 > line;
  append(tr, el("td", "num", fig([
    el("div", { class: "pf-amt" + (c.v90 ? "" : " zero") }, c.v90 ? money.usd(c.v90) : "$0"),
    el("div", { class: "pf-share" + (over ? " over" : "") }, [
      el("i", { style: { width: Math.min(100, c.share90 * 2) + "%" } }),
      el("b", { attrs: { title: `${line}% line` } }),
    ]),
    el("div", "pf-sub", c.share90 ? `${fmt.pct(c.share90, 1)} of yours` : ""),
  ], () => drillPayments(c, `${c.name} — last 90 days`, c.rows90),
  `${c.name}: the payments behind ${money.usd(c.v90)}`,
  c.v90 ? `${fmt.usd2(c.v90)} received in the last 90 days, ${fmt.pct(c.share90, 1)} of all of it`
    : "nothing received in the last 90 days — a real zero")));

  // owed: open invoices; late in the warning colour
  const o = c.owed;
  const seen = o.count > 0 || o.seen;
  append(tr, el("td", "num", o.count
    ? fig([el("div", { class: "pf-amt" + (o.late_count ? " pf-warn" : "") }, fmt.usd2(o.usd)),
      el("div", "pf-sub", o.late_count ? `${o.late_count} late · ${o.max_days_late}d` : `${plural(o.count, "invoice")}, not due`)],
    () => openDrill({ title: `${c.name} — open invoices`, rows: o.items, total: o.count,
      amount: (x) => x.usd, time: (x) => x.issued_on, columns: invoiceCols(false, ctx),
      emptyText: "No invoice is open." }),
    `${c.name}: the ${plural(o.count, "open invoice")}`)
    : seen
      ? el("span", { class: "pf-dim", attrs: { title: "a real zero — every invoice of theirs the rail has seen is paid or cancelled" } }, "$0")
      : el("span", { class: "dash", attrs: { title: "no invoice of theirs in your sent mail — billed another way (Upwork, Stripe, PayPal, Razorpay) or by PDF only; not measured" } }, "—")));

  // done in the last 2 weeks (Ops): hours · tasks
  const d = c.delivery;
  append(tr, el("td", "num", d.measured
    ? fig([
      el("div", "pf-amt", d.hours14 == null ? el("span", "dash", "—") : `${fmt.num(d.hours14)} h`),
      el("div", "pf-sub", d.tasks14 == null ? "— tasks" : plural(d.tasks14, "task")),
    ], () => ctx.navigate("clients", { client: c.id, tab: "delivery" }),
    `${c.name}: delivery`,
    `Ops, last ${p.rules.delivery_days} days: `
      + (d.hours14 == null ? "hours not logged in Ops for this client (—)" : `${d.hours14} h logged`)
      + ", " + (d.tasks14 == null ? "tasks not measured" : `${d.tasks14} tasks finished`)
      + (d.sprint ? ` · sprint ${d.sprint.list_name}` : ""))
    : el("span", { class: "dash", attrs: { title: "not in Ops — no hours, tasks or sprints for this client (not measured)" } }, "—")));

  // automations: Ops incidents in 30 days, and how many are stuck now
  const a = c.automations;
  append(tr, el("td", "num", a.measured
    ? fig([
      el("div", { class: "pf-amt" + (a.n30 ? "" : " zero") }, fmt.num(a.n30)),
      el("div", { class: "pf-sub" + (a.stuck ? " pf-bad" : "") }, a.stuck ? `${a.stuck} stuck` : "none stuck"),
    ], () => ctx.navigate("clients", { client: c.id, tab: "automations" }),
    `${c.name}: automations`,
    `${a.n30} incident${a.n30 === 1 ? "" : "s"} in ${p.rules.incident_days} days · ${a.stuck} open more than ${p.rules.stuck_hours} h`
      + (a.fleet ? ` · Ops watches ${a.fleet.automations} automations` : "")
      + (a.stuck_names && a.stuck_names.length ? "\nstuck: " + a.stuck_names.join("; ") : ""))
    : el("span", { class: "dash", attrs: { title: "Ops does not watch a Make account for this client (not measured)" } }, "—")));

  // last contact: the newest of email, Slack, Upwork message, call
  const lc = c.contact;
  append(tr, el("td", null, lc
    ? fig([el("div", "pf-when", fmt.relative(lc.at)), el("div", "pf-sub", contactWords(lc, true))],
      () => drillContact(c), `${c.name}: last contact`, `${fmt.dateTime(lc.at)} UTC — ${contactWords(lc)}${lc.what ? ": " + lc.what : ""}`)
    : el("span", { class: "dash", attrs: { title: "no email, Slack, Upwork message or recorded call on record" } }, "—")));

  // calls in the last 14 days
  const k = c.calls14;
  append(tr, el("td", "num", k.n
    ? fig(el("div", "pf-amt", fmt.num(k.n)), () => openDrill({
      title: `${c.name} — recorded calls, last 14 days`, rows: k.rows, total: k.n, time: (x) => x.at,
      columns: [
        { key: "day", label: "Date", render: (x) => el("span", "muted", DAY(x.day)) },
        { key: "title", label: "Call" },
        { key: "recorder", label: "Recorded by", cls: "muted" },
      ],
      note: "Promises from these calls are on the client page (Promises) and on the Work board.",
    }), `${c.name}: ${plural(k.n, "call")}`)
    : el("span", { class: "pf-dim", attrs: { title: "a real zero — no recorded call with them in 14 days" } }, "0")));
  return tr;
}

function moreRows(p, ctx) {
  const m = p.more || {};
  const rows = [el("tr", "pf-group", el("td", { attrs: { colspan: "9" } }, [el("b", null, "More"),
    el("span", null, "the accounts not in the groups above")]))];
  const idle = m.idle_contracts || {};
  if (idle.available) {
    const names = [...new Set((idle.rows || []).map((r) => r.client || r.who))].slice(0, 4);
    rows.push(moreRow(
      [el("b", null, `${plural(idle.count, "Upwork contract")} still “active” with nothing on them for 4+ months`),
        el("span", "muted", idle.count ? ` — no message, payment or logged hour since. ${names.join(", ")}${idle.count > names.length ? "…" : ""}`
          + " Ending them is a click on Upwork; the cockpit never does it." : " — none.")],
      idle.count ? () => openDrill({
        title: "Upwork contracts still active, nothing on them for 4+ months",
        subtitle: `no message, no payment and no logged hour in ${idle.days} days — Upwork never ends a contract by itself`,
        rows: idle.rows, total: idle.count, time: (r) => r.quiet_since,
        columns: [
          { key: "who", label: "Client", render: (r) => (r.client_id ? clientLink({ id: r.client_id, name: r.client || r.who }, ctx) : r.who) },
          { key: "title", label: "Contract", cls: "muted" },
          { key: "type", label: "Type", cls: "muted" },
          { key: "start", label: "Started", render: (r) => el("span", "muted", DAYY(r.start)) },
          { key: "quiet_since", label: "Quiet since", render: (r) => DAYY(r.quiet_since) },
          { key: "id", label: "Contract id", cls: "mono" },
        ],
        note: "The Work board's idle-contracts card reads the same list at 90 days.",
      }) : null));
  } else {
    rows.push(moreRow([el("b", null, "Upwork contracts"), el("span", "muted", " — the contracts reader could not run here, so idle contracts are not measured.")], null));
  }
  const wb = m.winback || {};
  rows.push(moreRow(wb.available
    ? [el("b", null, `${plural(wb.count, "past client")} worth a check-in`),
      el("span", "muted", wb.count ? ` — ranked on Sales › After the hire (${wb.top.slice(0, 3).map((r) => `${r.name} ${money.k(r.paid_usd)}`).join(", ")}…). Drafts only; you send.` : " — none right now.")]
    : [el("b", null, "Win-back"), el("span", "muted", " — the Sales lifecycle reader could not run, so this list is not measured.")],
  () => ctx.navigate("pipeline", "view=after")));
  if (m.past_clients) {
    rows.push(moreRow([el("span", "muted", `Not shown above: ${plural(m.past_clients, "past client")} — paid before, quiet for more than four months.`
      + " Every one of them is in All clients (ledger).")], () => ctx.navigate("clients", "view=ledger")));
  }
  return rows;
}

function moreRow(content, onClick) {
  return el("tr", { class: "pf-more" + (onClick ? " click" : ""), on: onClick ? { click: onClick } : {} },
    el("td", { attrs: { colspan: "9" } }, onClick
      ? el("button", { class: "pf-morebtn", type: "button", on: { click: (e) => { e.stopPropagation(); onClick(); } } },
        [el("span", null, content), icon("chevron-right", { size: 14 })])
      : content));
}

function legend(p, ctx) {
  const r = p.rules, u = p.unattributed || {};
  const bits = [];
  if (u.calls14) bits.push(`${plural(u.calls14, "recorded call")} in the last 14 days match${u.calls14 === 1 ? "es" : ""} no client`);
  if (u.incidents) bits.push(`${plural(u.incidents, "Ops incident")} belong${u.incidents === 1 ? "s" : ""} to a client the registry does not hold`);
  if (u.invoices) bits.push(`${plural(u.invoices, "open invoice")} match${u.invoices === 1 ? "es" : ""} no client`);
  if (u.v90_usd) bits.push(`${fmt.usd2(u.v90_usd)} received in 90 days names no payer`);
  return el("div", "pf-legend", [
    el("div", "pf-legend-row", [
      el("span", null, [healthChip({ word: "Act", tone: "bad", reasons: [] }),
        ` an invoice more than ${r.invoice_act_days} days late, or ${r.stuck_act}+ automations stuck more than ${r.stuck_hours / 24} days`]),
      el("span", null, [healthChip({ word: "Watch", tone: "warn", reasons: [] }),
        ` an invoice 1–${r.invoice_act_days} days late · 1–${r.stuck_act - 1} automations stuck · over ${r.share_line}% of your last 90 days`
        + ` · payments under half the usual — “check invoices and hours” · no payment for ${r.quiet_days}+ days while still active`]),
      el("span", null, [healthChip({ word: "Healthy", tone: "good", reasons: [] }), ` none of those, paid in the last ${r.paying_days} days (or new)`]),
      el("span", null, [healthChip({ word: "Quiet", tone: "none", reasons: [] }), " none of those, not paying now"]),
    ]),
    el("p", null, "Hover a health word for every reason. Receipts alone never make a client “at risk” (your rule of 27 Aug):"
      + " a drop in payments is Watch, and says what the invoices and hours show. Money is net of refunds, as Money and Home"
      + ` count it; “usual” is the ${r.usual_days} days before the last 90, per 90 days.`),
    bits.length ? el("p", null, "Not on any row: " + bits.join(" · ") + ".") : null,
  ]);
}

/* ══════════════════════════════════════════════════════════════════════════
   ONE CLIENT
   ══════════════════════════════════════════════════════════════════════════ */

async function renderClientPage(root, ctx, id) {
  const back = el("button", { class: "pf-crumb", type: "button", on: { click: () => ctx.navigate("clients") } },
    [icon("chevron-left", { size: 14 }), "Clients"]);
  const d = await ctx.api("/api/clients/page?client=" + encodeURIComponent(id));
  if (d.blocked) {
    root.append(back, blockedPanel(d));
    return;
  }
  if (d.error) {
    root.append(back, el("div", "errstate", [el("div", "strong", "This client could not be opened."),
      el("div", { class: "small", style: { marginTop: "6px" } }, d.error)]));
    return;
  }
  const s = d.summary;
  root.append(back, pageHead(d, ctx));

  const wanted = ctx.params.get("tab");
  let tab = PAGE_TABS.some(([k]) => k === wanted) ? wanted : recall(PAGE_TAB_KEY, "overview");
  if (!PAGE_TABS.some(([k]) => k === tab)) tab = "overview";
  const bar = el("div", { class: "subtabs pf-tabs", attrs: { role: "tablist" } });
  const host = el("div", "pf-tabhost");
  const buttons = {};
  const badges = {
    promises: d.promises.mine_total ? el("span", "n", String(d.promises.mine_total)) : null,
    automations: d.automations.measured && d.automations.stuck
      ? el("span", { class: "n hot", attrs: { title: "stuck now" } }, String(d.automations.stuck)) : null,
    money: s.owed.late_count ? el("span", { class: "n warn", attrs: { title: "late invoices" } }, String(s.owed.late_count)) : null,
  };
  PAGE_TABS.forEach(([k, label]) => {
    buttons[k] = el("button", {
      class: "subtab", type: "button", attrs: { role: "tab", "aria-selected": "false" },
      on: { click: () => show(k) },
    }, [label, badges[k] || null]);
    bar.appendChild(buttons[k]);
  });
  root.append(el("div", "pf-tabwrap", [bar, host]));   // one block: the view's gap stays outside it

  function show(k) {
    tab = k;
    remember(PAGE_TAB_KEY, k);
    Object.entries(buttons).forEach(([kk, b]) => b.setAttribute("aria-selected", String(kk === k)));
    try { history.replaceState({}, "", `#/clients?client=${encodeURIComponent(id)}&tab=${k}`); } catch (e) { /* ignore */ }
    clear(host);
    try {
      host.appendChild({ overview: tabOverview, money: tabMoney, delivery: tabDelivery,
        promises: tabPromises, automations: tabAutomations }[k](d, ctx, show));
    } catch (e) {
      host.appendChild(el("div", "errstate", [el("b", null, "This tab could not be drawn."),
        el("div", "small", String((e && e.message) || e))]));
      console.error("[clients] tab", k, e);
    }
  }
  show(tab);
}

function pageHead(d, ctx) {
  const s = d.summary, c = d.client || {}, h = s.health;
  const via = railsOf(s.pays_via);
  const dossierHost = el("div", "pf-dossier");
  const actions = el("div", "pf-actions", [
    s.ledger_name ? btn("Payments in Money", () => { location.hash = txLink({ what: "in", when: "all", client: [s.ledger_name] }); },
      { sm: true, icon: "wallet", title: "Money › Transactions, filtered to this client" }) : null,
    btn("Weekly report", () => ctx.navigate("reports", "view=eow"), { sm: true, icon: "file-text" }),
    s.id ? btn("Dossier", async (e) => {
      const b = e.currentTarget;
      if (dossierHost.childNodes.length) { clear(dossierHost); b.setAttribute("aria-expanded", "false"); return; }
      b.setAttribute("aria-expanded", "true");
      await openDossier({ client_id: s.id, client_name: s.name }, ctx, dossierHost);
    }, { sm: true, icon: "book-open", title: "What the knowledge base knows about them" }) : null,
  ]);
  const lc = s.contact;
  const found = foundWords(c);
  const facts = el("div", "pf-facts", [
    fact("Lifetime", [money.usd(s.lifetime, true), el("small", null, ` · ${plural(s.payments, "payment")}`)],
      "net of refunds, every payment on the ledger — Money tab › Payments"),
    fact("Last 90 days", [money.usd(s.v90, true), el("small", null, ` · ${fmt.pct(s.share90, 1)} of yours`)],
      s.usual90 != null ? `their usual 90 days: ${money.usd(s.usual90)}` : "no usual yet — under two months of history before the last 90 days"),
    fact("Owed to you", s.owed.count
      ? el("span", s.owed.late_count ? "pf-warn" : null, [money.usd(s.owed.usd, true),
        el("small", null, ` · ${plural(s.owed.count, "invoice")}${s.owed.late_count ? `, ${s.owed.late_count} late` : ""}`)])
      : el("span", "muted", d.money.invoices.length ? "nothing open" : "—"),
    d.money.invoices.length ? null : "no invoice of theirs in your sent mail — not measured"),
    fact("Pays via", via.length ? [via[0].rail, via.length > 1 ? el("small", null, ` · before: ${via.slice(1).map((v) => v.rail).join(", ")}`) : null]
      : s.milestones.length ? "Upwork milestones" : el("span", "muted", "no payment yet")),
    fact("First paid", s.first_paid ? DAYY(s.first_paid) : el("span", "muted", "not yet")),
    fact("Last paid", s.last_paid ? [DAYY(s.last_paid), el("small", null, ` · ${s.days_since_paid === 0 ? "today" : `${s.days_since_paid} days ago`}`)]
      : el("span", "muted", "not yet")),
    fact("Last contact", lc ? [fmt.relative(lc.at), el("small", null, ` · ${contactWords(lc)}`)] : el("span", "muted", "—"),
      lc ? `${fmt.dateTime(lc.at)} UTC${lc.what ? " — " + lc.what : ""}` : "no email, Slack, Upwork message or recorded call on record"),
    fact("How they found you", found.main, found.title, found.sub),
  ]);
  return el("div", "pf-headcard", [
    el("div", "pf-headtop", [
      el("div", "pf-avatar big", s.initials),
      el("div", "pf-headname", [
        el("div", "pf-titleline", [el("h1", null, s.name), healthChip(h),
          s.kind && s.kind !== "client" ? pill(s.kind, "outline") : null]),
        el("ul", "pf-reasons", h.reasons.map((r) => el("li", { class: "lv" + r.level }, r.text))),
      ]),
      actions,
    ]),
    facts,
    dossierHost,
  ]);
}

function fact(k, v, title, sub) {
  return el("div", { class: "pf-fact", attrs: title ? { title } : {} }, [
    el("div", "k", k), el("div", "v", v), sub ? el("div", "s", sub) : null,
  ]);
}

function foundWords(c) {
  const fv = c.found_via, rb = c.referred_by;
  const o = c.origin || {};
  const words = { upwork: "Upwork", referral: "a referral", other: "outside Upwork" };
  let main;
  let title = "how the records say they came: the first proposal, invitation or contract on Upwork, else the registry";
  if (fv === "referral" && rb) main = `referred by ${rb}`;
  else if (fv) main = words[fv] || fv;
  else if (o.read === false) { main = el("span", "muted", "—"); title = "the Sales lifecycle reader could not run (not measured)"; }
  else if (o.words && o.words !== "not on record") main = o.words;
  else main = el("span", "muted", "not on record");
  if (fv) title = "as you told the registry (found_via" + (rb ? ", referred_by" : "") + ")";
  const sub = (c.referred || []).length ? `referred ${c.referred.join(", ")} to you` : null;
  return { main, title, sub };
}

/* ── Overview ─────────────────────────────────────────────────────────────── */
function tabOverview(d, ctx, show) {
  const s = d.summary;
  const thisMonth = (d.as_of || "").slice(0, 7);
  const anyMoney = s.months.some((m) => m.usd);
  const chart = anyMoney ? svg(barChart({
    data: s.months.map((m, i) => ({ l: MON(m.m) + (i === 0 || i === s.months.length - 1 ? " " + m.m.slice(2, 4) : ""),
      v: Math.max(0, m.usd), tip: `${MONY(m.m)}${m.m === thisMonth ? " (so far)" : ""}: ${money.usd(m.usd, true)}` })),
    curIdx: s.months.length - 1, w: 680, h: 220,
  })) : emptyState(`No payment from them in the last 13 months (${MONY(s.months[0].m)} – ${MONY(s.months[s.months.length - 1].m)}) — a real zero on the ledger.`,
    { icon: "wallet" });
  const dl = s.delivery, a = s.automations, k = s.calls14;
  const mini = el("div", "pf-mini", [
    miniStat("Delivery, last 14 days", dl.measured
      ? [el("b", null, dl.hours14 == null ? "— h" : `${fmt.num(dl.hours14)} h`), ` · ${dl.tasks14 == null ? "— tasks" : plural(dl.tasks14, "task")} done`]
      : el("span", "muted", "not in Ops"),
    dl.sprint ? `sprint ${dl.sprint.list_name}` : (dl.measured ? "no sprint running" : "no hours, tasks or sprints in Ops"),
    dl.measured ? () => show("delivery") : null),
    miniStat("Calls, last 14 days", k.n ? [el("b", null, plural(k.n, "call")), ` · ${plural(d.promises.mine_total, "promise")} of yours open`]
      : el("span", "muted", "no recorded call"),
    k.n ? `latest ${DAY(k.rows[0].day)} — ${k.rows[0].title}` : "Fathom, Fireflies and the ClickUp notetaker",
    () => show("promises")),
    miniStat(`Automations, ${d.rules.incident_days} days`, a.measured
      ? [el("b", null, plural(a.n30, "incident")), " · ", el("span", a.stuck ? "pf-bad strong" : null, `${a.stuck} stuck`)]
      : el("span", "muted", "not watched in Ops"),
    a.measured && a.fleet ? `Ops watches ${a.fleet.automations} · ${a.fleet.status || a.fleet.risk || ""}` : "",
    a.measured ? () => show("automations") : null),
  ]);
  const tl = d.timeline;
  const PEEK = 14;
  const list = el("div", "pf-timeline");
  const draw = (n) => {
    clear(list);
    tl.items.slice(0, n).forEach((x) => list.appendChild(timelineItem(x)));
    if (tl.count > n) {
      list.appendChild(el("button", { class: "pf-morelink", type: "button", on: { click: () => draw(tl.count) } },
        `Show all ${tl.count} — showing the latest ${n}`));
    }
  };
  draw(PEEK);
  return el("div", "pf-grid2", [
    el("div", "hm-card", [
      el("div", "hm-ch", [el("h3", null, "Money by month"),
        el("span", "sub", "as Money counts it — net of refunds; the last bar is this month so far")]),
      chart,
      el("div", "hm-sep"),
      mini,
    ]),
    el("div", "hm-card", [
      el("div", "hm-ch", [el("h3", null, "What's been happening"), el("span", "sub", `the last ${tl.days} days, newest first`)]),
      tl.count ? list : emptyState(`Nothing in the last ${tl.days} days — no payment, invoice, call, sprint or stuck automation.`),
    ]),
  ]);
}

function miniStat(k, v, sub, onClick) {
  const body = [el("div", "k", k), el("div", "v", v), sub ? el("div", "s", sub) : null];
  return onClick
    ? el("button", { class: "pf-ministat", type: "button", on: { click: onClick } }, body)
    : el("div", "pf-ministat static", body);
}

function timelineItem(x) {
  const what = x.src ? [x.text, el("span", "muted", ` — ${x.kind === "money" || x.kind === "refund" ? railOf(x.src) : x.src}`)] : x.text;
  return el("div", { class: "pf-tl " + (x.kind || "") }, [
    el("div", "d", DAYY(x.d)),
    el("div", "w", x.link ? [what, " ", safeLink(x.link, "open", { class: "pf-ext" })] : what),
  ]);
}

/* ── Money ────────────────────────────────────────────────────────────────── */
function tabMoney(d, ctx) {
  const s = d.summary, m = d.money;
  const sumC = m.rows.reduce((t, r) => t + Math.round((Number(r.u) || 0) * 100), 0) / 100;
  const ok = Math.abs(sumC - s.lifetime) < 0.005;
  const payments = el("div", "hm-card pf-flush", [
    el("div", "hm-ch pf-pad", [el("h3", null, "Payments"),
      el("span", "sub", `${plural(m.count, "row")} from the ledger, newest first`),
      s.ledger_name ? el("button", { class: "act", type: "button",
        on: { click: () => { location.hash = txLink({ what: "in", when: "all", client: [s.ledger_name] }); } } }, "Money › Transactions →") : null]),
    m.rows.length ? table({
      columns: payCols(false), rows: m.rows, wrapClass: "pf-paytable",
    }) : el("div", "pf-pad", emptyState("No payment from them on the ledger.")),
    el("div", { class: "pf-sumline " + (ok ? "ok" : "bad") }, ok
      ? `✓ these ${plural(m.count, "row")} sum to ${fmt.usd2(sumC)} — the lifetime figure above, to the cent`
      : `These rows sum to ${fmt.usd2(sumC)} but the lifetime figure says ${fmt.usd2(s.lifetime)} — trust Money, and report this.`),
  ]);
  const inv = el("div", "hm-card", [
    el("div", "hm-ch", [el("h3", null, "Invoices"), el("span", "sub", "from your sent invoice emails and each Wise pay link")]),
    m.invoices.length
      ? el("div", "pf-invlist", m.invoices.map((x) => invoiceItem(x)))
      : emptyState("No invoice of theirs in your sent mail — they are billed another way (Upwork, Stripe, PayPal, Razorpay) or by PDF only, which the invoices rail cannot see."),
    m.invoices.some((x) => x.state === "closed" && x.usd == null)
      ? el("div", "pf-note", "An invoice the rail first saw already closed has no amount: Wise only shows it while open.") : null,
    (m.milestones || []).length ? [el("div", "hm-sep"), el("div", "hm-ch", [el("h3", null, "Upwork milestones"),
      el("span", "sub", "agreed, not paid out yet")]),
    el("div", "pf-invlist", m.milestones.map((x) => el("div", "pf-inv", [
      el("div", null, [el("b", null, `Milestone ${x.seq || ""} · ${money.usd(Number(x.usd), true)}`),
        el("div", "pf-sub", `${x.state || ""}${x.due ? ` · due ${DAY(x.due)}` : ""} · contract ${x.contract_id}`)]),
    ])))] : null,
  ]);
  return el("div", "pf-grid2 wide-left", [payments, inv]);
}

function invoiceItem(x) {
  const no = (x.invoice_no || "").replace("INV-2627-", "#") || "Invoice (no number)";
  let state, tone;
  if (x.state === "open") { state = x.days_late > 0 ? `${x.days_late} days late` : `due ${DAY(x.due_on)}`; tone = x.days_late > 0 ? "warn" : "info"; }
  else if (x.closed_reason === "invalidated") { state = "cancelled"; tone = "outline"; }
  else { state = "paid"; tone = "ok"; }
  return el("div", "pf-inv", [
    el("div", "grow", [
      el("b", null, `${no}${x.usd != null ? " · " + fmt.usd2(x.usd) : ""}`),
      el("div", "pf-sub", [`sent ${DAYY(x.issued_on)}`, x.due_on ? ` · due ${DAY(x.due_on)}` : "", x.period ? ` · ${x.period}` : "",
        x.closed_seen_on && x.state === "closed" ? ` · seen closed ${DAY(x.closed_seen_on)}` : ""]),
    ]),
    pill(state, tone),
    el("div", "pf-links", [x.url ? safeLink(x.url, "Wise", { class: "pf-ext" }) : null,
      x.permalink ? safeLink(x.permalink, "email", { class: "pf-ext" }) : null]),
  ]);
}

/* ── Delivery ─────────────────────────────────────────────────────────────── */
function tabDelivery(d, ctx) {
  const dl = d.delivery;
  if (!dl.measured) {
    return el("div", "hm-card", emptyState("Not in Ops: no hours, tasks or sprints for this client.",
      { icon: "clock", detail: "Ops is the only hours and tasks source since 4 Dec (the ClickUp history is archived). A client the team logs on Upwork's own tracker has no Ops hours." }));
  }
  const W = dl.weeks;
  const wk = (w) => DAY(w);
  const hoursChart = barChart({
    data: W.map((w, i) => ({ l: i % 2 ? "" : wk(w), v: dl.hours_week[i] || 0, cls: dl.hours_week[i] == null ? "pf-unmeasured" : "",
      tip: dl.hours_week[i] == null ? `week of ${wk(w)}: not measured — before their first hour in Ops (${DAYY(dl.first_day)})`
        : `week of ${wk(w)}: ${dl.hours_week[i]} h${i === W.length - 1 ? " (this week so far)" : ""}` })),
    curIdx: W.length - 1, w: 560, h: 190, fmtV: (v) => Math.round(v) + "h",
  });
  const tasksChart = barChart({
    data: W.map((w, i) => ({ l: i % 2 ? "" : wk(w), v: dl.tasks_week[i] || 0, cls: dl.tasks_week[i] == null ? "pf-unmeasured" : "",
      tip: dl.tasks_week[i] == null ? `week of ${wk(w)}: not measured — Ops dates a finish only since ${DAYY(dl.tasks_dated_from)}`
        : `week of ${wk(w)}: ${dl.tasks_week[i]} tasks finished${i === W.length - 1 ? " (this week so far)" : ""}` })),
    curIdx: W.length - 1, w: 560, h: 190, intOnly: true, fmtV: (v) => String(Math.round(v)),
  });
  const sp = dl.sprint;
  const sprintCard = el("div", "hm-card", [
    el("div", "hm-ch", [el("h3", null, "Current sprint"), sp && sp.url ? safeLink(sp.url, "Open in Ops", { class: "act" }) : null]),
    sp ? el("div", "pf-sprint", [
      el("div", "pf-sprint-name", sp.list_name),
      el("div", "pf-sub", `${DAYY(sp.starts_on)} – ${DAYY(sp.ends_on)}`),
      el("div", "pf-sprint-figs", [
        el("div", null, [el("b", null, `${fmt.num(sp.hours)} h`), el("span", null, "logged so far")]),
        el("div", null, [el("b", null, fmt.num(sp.tasks_done)), el("span", null, "tasks done")]),
        el("div", null, [el("b", null, fmt.num(sp.tasks_open)), el("span", null, "still open")]),
      ]),
    ]) : emptyState("No sprint runs today."),
    (dl.sprints || []).filter((x) => !x.current).length ? [el("div", "hm-sep"), el("div", "hm-ch", [el("h3", null, "Earlier sprints")]),
      table({
        columns: [
          { key: "list_name", label: "Sprint", render: (x) => (x.url ? safeLink(x.url, x.list_name, { noIcon: true }) : x.list_name) },
          { key: "hours", label: "Hours", num: true, render: (x) => `${fmt.num(x.hours)} h` },
          { key: "tasks_done", label: "Done", num: true },
          { key: "tasks_open", label: "Open", num: true },
        ],
        rows: dl.sprints.filter((x) => !x.current).slice(0, 6),
      })] : null,
  ]);
  const maxN = Math.max(1, ...dl.open_by_status.map((x) => x.n));
  const statusCard = el("div", "hm-card", [
    el("div", "hm-ch", [el("h3", null, "Open tasks by status"), el("span", "sub", `${plural(dl.open_total, "task")} not done, every sprint`),
      dl.open_total ? el("button", { class: "act", type: "button", on: { click: () => openDrill({
        title: `${d.summary.name} — open tasks`, subtitle: "everything not done in Ops, in progress first",
        rows: dl.open_tasks, total: dl.open_total,
        capNote: dl.open_total > dl.open_tasks.length ? "in progress first" : null,
        search: (x) => `${x.name || ""} ${x.status || ""} ${x.list_name || ""} ${x.folder_name || ""}`,
        facets: [{ label: "status", allLabel: "All statuses", of: (x) => x.status }],
        columns: [
          { key: "name", label: "Task", render: (x) => (x.url ? safeLink(x.url, x.name || "task", { noIcon: true }) : x.name) },
          { key: "status", label: "Status", render: (x) => pill(x.status, statusTone(x.status_code)) },
          { key: "list_name", label: "Sprint", cls: "muted" },
          { key: "folder_name", label: "Project", cls: "muted" },
          { key: "due", label: "Due", render: (x) => (x.due ? DAY(x.due) : null) },
        ],
      }) } }, "List them →") : null]),
    dl.open_by_status.length ? el("div", "pf-bars", dl.open_by_status.map((x) => el("div", "pf-bar", [
      el("span", "l", x.status), el("span", "t", el("i", { class: statusTone(x.code), style: { width: (100 * x.n / maxN) + "%" } })),
      el("b", null, fmt.num(x.n)),
    ]))) : emptyState("Nothing open — every task in Ops is done."),
  ]);
  return el("div", "stack", [
    el("div", "pf-grid2 even", [
      el("div", "hm-card", [el("div", "hm-ch", [el("h3", null, "Hours logged per week"), el("span", "sub", "Ops, by the work day it counts on")]), svg(hoursChart),
        el("div", "pf-note", `Last 14 days: ${d.summary.delivery.hours14 == null ? "—" : d.summary.delivery.hours14 + " h"}.`
          + (dl.hours_week.some((v) => v == null) ? ` Weeks with no bar come before their first hour in Ops (${DAYY(dl.first_day)}) — not measured, not zero.` : ""))]),
      el("div", "hm-card", [el("div", "hm-ch", [el("h3", null, "Tasks finished per week"), el("span", "sub", "Ops, by the day it was marked done")]), svg(tasksChart),
        el("div", "pf-note", `Tasks moved over from ClickUp carry no finish date, so weeks before ${DAY(dl.tasks_dated_from)} are not measured.`)]),
    ]),
    el("div", "pf-grid2", [sprintCard, statusCard]),
  ]);
}

function statusTone(code) {
  return { in_progress: "info", client_review: "warn", internal_review: "info", on_hold: "outline", to_do: "outline" }[code] || "outline";
}

/* ── Promises ─────────────────────────────────────────────────────────────── */
function tabPromises(d, ctx) {
  const pr = d.promises;
  const oc = pr.other_counts || {};
  const othersWords = (o) => [o.team ? `${o.team} for the team` : null, o.client ? `${o.client} by them` : null,
    o.unnamed ? `${o.unnamed} with no owner named` : null].filter(Boolean).join(", ");
  const head = el("div", "pf-promhead", [
    el("div", null, [
      el("b", null, pr.mine_total ? `${plural(pr.mine_total, "promise")} of yours open, from ${plural(pr.calls.length, "call")}` : "No open promise of yours from their calls"),
      el("div", "pf-sub", `Only yours are listed — the team's and theirs are counted. Anything older than ${pr.lapse_days} days closes by itself unless it is about money or due later.`),
    ]),
    btn("Settle them on the Work board", () => ctx.navigate("work"), { sm: true, icon: "kanban" }),
  ]);
  const blocks = pr.calls.map((c) => el("div", "hm-card pf-call", [
    el("div", "hm-ch", [el("h3", null, c.title), el("span", "sub", `${DAYY(c.day)} · ${c.recorder}`),
      el("span", "pf-count", plural(c.mine.length, "of yours", "of yours"))]),
    el("ul", "pf-prom", c.mine.map((p) => el("li", null, [p.text, p.due
      ? el("span", "pf-due", String(p.due).slice(0, 10) < String(d.as_of || "") ? ` was due ${DAY(p.due)}` : ` due ${DAY(p.due)}`)
      : null]))),
    Object.keys(c.others || {}).length ? el("div", "pf-sub", "Also from this call, not on your plate: " + othersWords(c.others) + ".") : null,
  ]));
  return el("div", "stack", [
    head,
    ...blocks,
    pr.other_calls ? el("div", "pf-note", `${plural(pr.other_calls, "other call")} with them left promises open, none of them yours`
      + (othersWords(oc) ? ` (${othersWords(oc)})` : "") + ".") : null,
  ].filter(Boolean));
}

/* ── Automations ──────────────────────────────────────────────────────────── */
function tabAutomations(d, ctx) {
  const a = d.automations;
  if (!a.measured) {
    return el("div", "hm-card", emptyState("Ops does not watch a Make account for this client.",
      { icon: "zap", detail: "Client automations are read from Ops (ops.etherwise.io): one incident per automation, opened when it fails and closed when it runs clean." }));
  }
  const f = a.fleet;
  const strip = f ? el("div", "pf-fleet", [
    fleetFig("Automations", fmt.num(f.automations)),
    fleetFig("Runs, 24 h", fmt.num(f.runs)),
    fleetFig("Failed runs", fmt.num(f.failed_runs), f.failed_runs ? "pf-warn" : null),
    fleetFig("Need attention", fmt.num(f.needs_attention), f.needs_attention ? "pf-warn" : null),
    fleetFig("Uptime", f.uptime == null ? "—" : fmt.pct(f.uptime, 1), null, f.uptime == null ? "none of their shared automations ran (Ops' rule — not 0%)" : null),
    fleetFig("Plan · quota", `${f.plan || "—"} · ${f.quota_pct == null ? "—" : fmt.pct(f.quota_pct, 0)}`, (f.quota_pct || 0) > 100 ? "pf-warn" : null,
      f.projected_pct != null ? `projected ${fmt.pct(f.projected_pct, 0)} of the plan's operations this cycle` : null),
    el("div", "pf-fleet-st", [el("b", null, f.status || f.risk || ""), el("span", null, `Ops' overview, read ${DAY(f.day)}`)]),
  ]) : el("div", "pf-note", "Ops has no overview of their Make account today — only incidents.");
  const openTbl = a.open.length ? table({
    columns: [
      { key: "automation", label: "Automation", render: (x) => (x.url ? safeLink(x.url, x.automation || "automation", { noIcon: true }) : x.automation) },
      { key: "stuck", label: "State", render: (x) => pill(x.stuck ? `stuck ${x.age_days} d` : "failing", x.stuck ? "fail" : "warn") },
      { key: "since", label: "Since", render: (x) => el("span", "muted nowrap", DAYY(x.since)) },
      { key: "last_seen", label: "Last failed", render: (x) => el("span", "muted nowrap", x.last_seen ? DAY(x.last_seen) : "—") },
      { key: "occurrences", label: "Times", num: true },
      { key: "error", label: "Error", render: (x) => (x.error ? el("span", { class: "pf-err", attrs: { title: x.error } }, x.error) : null) },
    ],
    rows: a.open,
  }) : el("div", "pf-note ok", "Nothing open: every automation of theirs ran clean since its last failure.");
  const closedTbl = a.closed30.length ? table({
    columns: [
      { key: "automation", label: "Automation", render: (x) => (x.url ? safeLink(x.url, x.automation || "automation", { noIcon: true }) : x.automation) },
      { key: "since", label: "Failed", render: (x) => el("span", "muted nowrap", DAYY(x.since)) },
      { key: "took_hours", label: "Open for", num: true, render: (x) => (x.took_hours == null ? null : x.took_hours >= 48 ? `${(x.took_hours / 24).toFixed(1)} d` : `${x.took_hours} h`) },
      { key: "closed_how", label: "How it closed", cls: "muted" },
    ],
    rows: a.closed30,
  }) : null;
  return el("div", "stack", [
    strip,
    el("div", "hm-card pf-flush", [
      el("div", "hm-ch pf-pad", [el("h3", null, "Open now"), el("span", "sub", `stuck = open more than ${a.stuck_hours} h · ${a.stuck} of ${a.open_count}`)]),
      openTbl,
    ]),
    el("div", "hm-card pf-flush", [
      el("div", "hm-ch pf-pad", [el("h3", null, `Closed in the last ${a.days} days`),
        el("span", "sub", `${plural(a.closed30.length, "incident")}${a.median_hours_to_close != null ? ` · half closed within ${a.median_hours_to_close} h` : ""}`)]),
      closedTbl || el("div", "pf-pad", emptyState(`No incident in the last ${a.days} days.`)),
    ]),
  ]);
}

function fleetFig(k, v, cls, title) {
  return el("div", { class: "pf-fleet-f", attrs: title ? { title } : {} }, [el("span", null, k), el("b", { class: cls || null }, v)]);
}

/* ── shared bits ──────────────────────────────────────────────────────────── */
/** an outside link from stored data: http(s) only — anything else renders as
    plain text, never as an href (a stored value is not trusted to be a URL) */
function safeLink(href, text, opts) {
  return /^https?:\/\//i.test(String(href || "")) ? extLink(href, text, opts)
    : document.createTextNode(String(text == null ? "" : text));
}

function healthChip(h) {
  const reasons = (h.reasons || []).map((r) => r.text);
  return el("span", {
    class: "pf-health " + (h.tone || "none"),
    attrs: reasons.length ? { title: reasons.join("\n"), "aria-label": `${h.word}: ${reasons.join("; ")}` } : {},
  }, [el("i"), h.word]);
}

function railsOf(list) {
  const out = [];
  (list || []).forEach((v) => {
    const r = railOf(v.s);
    const hit = out.find((x) => x.rail === r);
    if (hit) { hit.n += v.n; if (v.last > hit.last) hit.last = v.last; }
    else out.push({ rail: r, n: v.n, last: v.last, first: v.first });
  });
  return out.sort((a, b) => (a.last < b.last ? 1 : a.last > b.last ? -1 : 0));
}

function contactWords(lc, short) {
  const ch = short && lc.channel === "Upwork message" ? "Upwork" : lc.channel;
  const dir = lc.direction === "inbound" ? (short ? "them" : "they wrote")
    : lc.direction === "outbound" ? (short ? "you" : "you wrote") : null;
  return dir ? `${ch} · ${dir}` : ch;
}

function clientLink(c, ctx) {
  if (!c.id) return document.createTextNode(c.name || "—");
  return el("button", { class: "linkname", type: "button", on: { click: () => ctx.navigate("clients", { client: c.id }) } }, c.name);
}

function payCols(withWho) {
  const cols2 = [
    { key: "dt", label: "Date", render: (r) => el("span", "muted nowrap", DAYY(r.dt)) },
  ];
  if (withWho) cols2.push({ key: "who", label: "Client" });
  cols2.push(
    { key: "d", label: "What", render: (r) => el("span", { class: "pf-desc", attrs: { title: r.d || "" } }, r.d || r.t || "—") },
    { key: "s", label: "Paid through", render: (r) => railOf(r.s) },
    { key: "u", label: "Amount", num: true, render: (r) => el("span", (r.u >= 0 ? null : "neg"), fmt.usd2(r.u)) },
  );
  return cols2;
}

function invoiceCols(withWho, ctx) {
  const c = [];
  if (withWho) c.push({ key: "client", label: "Client", render: (x) => (x.client_id ? clientLink({ id: x.client_id, name: x.client || x.client_id }, ctx) : (x.billed_to || "—")) });
  c.push(
    { key: "invoice_no", label: "Invoice", render: (x) => (x.invoice_no || "").replace("INV-2627-", "#") || "—" },
    { key: "period", label: "Period", cls: "muted" },
    { key: "issued_on", label: "Sent", render: (x) => el("span", "muted", DAY(x.issued_on)) },
    { key: "due_on", label: "Due", render: (x) => DAY(x.due_on) },
    { key: "days_late", label: "Late", num: true, render: (x) => (x.days_late ? el("span", "pf-warn", `${x.days_late} d`) : el("span", "muted", "not yet")) },
    { key: "usd", label: "Amount", num: true, render: (x) => (x.usd == null ? null : fmt.usd2(x.usd)) },
    { key: "url", label: "", render: (x) => el("span", "hstack-tight", [x.url ? safeLink(x.url, "Wise") : null, x.permalink ? safeLink(x.permalink, "email") : null]) },
  );
  return c;
}

function drillPayments(c, title, rows) {
  openDrill({
    title, subtitle: "the Money tab's own rows — net of refunds",
    rows: rows || [], total: (rows || []).length,
    amount: (r) => r.u, time: (r) => r.dt,
    search: (r) => `${r.d || ""} ${r.s || ""}`,
    columns: payCols(false),
    emptyText: "Nothing received in the last 90 days.",
  });
}

function drillContact(c) {
  const lc = c.contact;
  openDrill({
    title: `${c.name} — last contact, by channel`,
    subtitle: "the newest email, Slack message, Upwork message and recorded call on record",
    rows: lc.channels, total: lc.channels.length, time: (x) => x.at,
    columns: [
      { key: "channel", label: "Channel" },
      { key: "at", label: "When", render: (x) => el("span", { attrs: { title: fmt.dateTime(x.at) + " UTC" } }, fmt.relative(x.at)) },
      { key: "direction", label: "Who wrote", render: (x) => (x.direction === "inbound" ? "they did" : x.direction === "outbound" ? "you did" : el("span", "muted", "—")) },
      { key: "what", label: "What", cls: "muted" },
      { key: "link", label: "", render: (x) => (x.link ? safeLink(x.link, "open") : null) },
    ],
    note: "Email is read from the sweep and the knowledge base; Slack from the client workspaces; Upwork from the rooms; calls from the recorders.",
  });
}

/* ══════════════════════════════════════════════════════════════════════════
   ALL CLIENTS (LEDGER) — the previous Clients page, kept whole one level down.
   Who actually pays, straight out of the ledger: the doctor gate, three KPIs,
   the parity line (every client total + unlinked = the P&L revenue, to the
   cent, stated either way), the sort toggle, the audited table, and the
   per-client payment drill. Its three views (working with now / everyone /
   needs a look) are a segmented control now, so the outer sub-tab bar keeps
   the hash.
   ══════════════════════════════════════════════════════════════════════════ */

/**
 * The join key. Deaccented, lowercased, punctuation dropped — an EXACT match
 * after normalising, never a fuzzy or partial one. Nothing about a client's
 * status is worth guessing at.
 */
export function normName(s) {
  return String(s == null ? "" : s)
    .normalize("NFD").replace(/[̀-ͯ]/g, "")   // Adelye === Adélye
    .toLowerCase().replace(/[^a-z0-9]/g, "");
}

// A client row carries the registry's name and, since 2026-10-08, the ways
// the ledger spelled it ("aka": Homestyling was paid as "Tomas Eklund"). An
// Airtable record may sit under either, so both are tried — still exact.
function matchRoster(c, index) {
  const names = typeof c === "string" ? [c] : [c.name, ...(c.aka || [])];
  for (const name of names) {
    const whole = index.get(normName(name));
    if (whole) return whole;
    for (const part of String(name || "").split(",")) {
      const hit = index.get(normName(part));
      if (hit) return hit;
    }
  }
  return null;
}

const STATUS_TONE = {
  Active: "ok", Paused: "warn", Lead: "info",
  Ended: "outline", Past: "outline", Unknown: "outline",
};

async function renderLedger(root, ctx) {
  let sort = localStorage.getItem(SORT_KEY) === "recent" ? "recent" : "revenue";
  let d = await ctx.api("/api/clients?sort=" + sort);

  // ── DOCTOR GATE: on RED this panel is the entire view ─────────────────────
  if (d.blocked) {
    root.append(blockedPanel({ note: d.reason || "finance-doctor RED" }));
    return;
  }

  // THE AIRTABLE ROSTER IS NO LONGER FETCHED HERE (2026-11-01, the cockpit
  // audit). It was merged by exact name and the names did not line up: the
  // Status column read "—" on nearly every row, and the external hop made the
  // first load take ~10 s. config/clients.yaml is the roster; a client's
  // status here is what the ledger says (paying / quiet / ended). The route
  // stays for anything else that reads it; every roster branch below is
  // guarded by `if (roster)` and simply does not draw.
  const roster = null, rosterError = null;
  const rosterIndex = new Map();
  (roster ? roster.clients || [] : []).forEach((x) => {
    if (!rosterIndex.has(normName(x.name))) rosterIndex.set(normName(x.name), x);
  });

  // REDESIGNED 2026-08-26 in the Upwork tab's style (Abhijeet, 05:20): one
  // row per client in words — what they pay, how you talk, whether anything
  // is owed, what the brain knows — under three views: Working with now,
  // Everyone (the audited table, the tiles and the roster reconciliation,
  // unchanged), Needs a look. The dossier opens under the row.
  const dossierIndex = new Map();
  try {
    const k = await ctx.api("/api/knowledge");
    (k.dossiers || []).forEach((x) => dossierIndex.set(normName(x.client_name || x.client_id), x));
  } catch (e) { /* the brain is optional here */ }

  const allClients = d.clients || [];
  const cutoff90 = new Date(Date.now() - 90 * 864e5).toISOString().slice(0, 10);
  const working = allClients.filter((c) => (c.active_contracts || 0) > 0 || (c.last && c.last >= cutoff90));
  const cutoff120 = new Date(Date.now() - 120 * 864e5).toISOString().slice(0, 10);
  const needsLook = allClients.filter((c) => (c.owed_replies || 0) > 0 || c.passthrough
    || ((c.active_contracts || 0) > 0 && c.last && c.last < cutoff120));

  root.append(el("div", "up-head", [
    el("div", "hstack", [el("h2", "up-title", "All clients — from the ledger"), el("span", "muted small", `as of ${d.as_of ? fmt.dateShort(d.as_of) : "?"}`)]),
    el("p", "up-lede", [
      el("b", null, `${fmt.num(working.length)} client${working.length === 1 ? "" : "s"}`), " with a live contract or a payment in 90 days · ",
      el("b", null, dash(d.revenue_total_usd, fmt.usd)), ` paid to date by ${fmt.num(allClients.length)}`,
      needsLook.length ? [" · ", el("b", "neg", `${needsLook.length}`), ` need${needsLook.length === 1 ? "s" : ""} a look`] : "",
      el("span", "muted", " · revenue here is gross (before refunds), as this audited table has always counted it"),
    ]),
  ]));

  const body = el("div", { class: "stack", style: { gap: "24px" } });
  const VIEWS = [["now", "Working with now", working.length], ["all", "Everyone", allClients.length], ["look", "Needs a look", needsLook.length]];
  let inner = recall(LEDGER_VIEW_KEY, "now");
  if (!VIEWS.some(([k]) => k === inner)) inner = "now";
  const seg = el("div", "segmented");
  const host = el("div");
  VIEWS.forEach(([k, label, n]) => {
    seg.appendChild(el("button", {
      class: "segbtn" + (inner === k ? " on" : ""), type: "button",
      attrs: { "aria-pressed": String(inner === k), "data-view": k },
      on: { click: () => {
        inner = k;
        remember(LEDGER_VIEW_KEY, k);
        seg.querySelectorAll(".segbtn").forEach((b) => {
          const on = b.dataset.view === k;
          b.classList.toggle("on", on);
          b.setAttribute("aria-pressed", String(on));
        });
        drawInner();
      } },
    }, `${label} · ${fmt.num(n)}`));
  });
  root.append(el("div", "hstack", [seg]), host);

  function drawInner() {
    clear(host);
    if (inner === "now") host.appendChild(clientRows(working, "A client is here while a contract is live or money arrived in the last 90 days. Most recent first."));
    else if (inner === "look") host.appendChild(clientRows(needsLook, "Owed a reply, a payment the parser could not attribute, or a contract Upwork still calls live with no payment for four months (probably finished — worth closing).", true));
    else { paint(); host.appendChild(body); }
  }

  /* ── the rows in words ──────────────────────────────────────────────────── */
  function clientRows(list, footnote, why = false) {
    const out = el("div", "stack");
    if (!list.length) {
      out.appendChild(el("div", "card flush", emptyState("Nobody here right now.", { icon: "circle-check" })));
      return out;
    }
    const sorted = list.slice().sort((a, b) => String(b.last || "").localeCompare(String(a.last || "")));
    // the bar under each row is paid-to-date against the biggest payer IN THIS
    // LIST, so the eye ranks the list before reading a figure (2026-11-02)
    const top = Math.max(1, ...list.map((c) => Number(c.revenue_usd) || 0));
    sorted.forEach((c) => out.appendChild(clientRowLedger(c, why, top)));
    out.appendChild(el("p", "muted small foot", footnote));
    return out;
  }

  function clientRowLedger(c, why, top = 1) {
    const initials = String(c.name || "?").split(/\s+/).slice(0, 2).map((w) => w[0] || "").join("").toUpperCase();
    const dz = dossierIndex.get(normName(c.name));
    const m = matchRoster(c, rosterIndex);
    const bits = [];
    if ((c.active_contracts || 0) > 0) bits.push(el("span", "pos", `${c.active_contracts === 1 ? "a live contract" : c.active_contracts + " live contracts"}`));
    bits.push(el("span", null, ["paid us ", el("b", null, fmt.usd(c.revenue_usd)), " to date",
      c.last ? [", last ", el("b", null, fmt.dateShort(c.last))] : ""]));
    if ((c.channels || []).length) bits.push(`talks on ${c.channels.join(", ")}`);
    if ((c.aka || []).length) bits.push(el("span", "muted", `also in the ledger as ${c.aka.join(", ")}`));
    if ((c.owed_replies || 0) > 0) bits.push(el("span", "neg", `owed a reply${c.owed_replies > 1 ? ` on ${c.owed_replies} threads` : ""}`));
    if (c.passthrough) bits.push(el("span", "warn", "a payment still to be attributed"));
    if (dz) bits.push(el("span", null, ["knows ", el("b", null, fmt.num(dz.fact_count)), ` facts, compiled ${dz.last_compiled_at ? fmt.dateShort(dz.last_compiled_at) : "never"}`]));
    else bits.push(el("span", "muted", "no dossier yet"));
    if (m && m.status) bits.push(el("span", "muted", `Airtable: ${m.status}`));
    const desc = el("div", "d");
    bits.forEach((b, i) => { if (i) desc.append(" · "); desc.append(b); });
    if (why && (c.active_contracts || 0) > 0 && c.last && c.last < cutoff120) {
      desc.append(el("div", "warn", `A live contract but nothing paid since ${fmt.dateShort(c.last)}.`));
    }
    const dhost = el("div", { class: "dossier-host", style: { display: "none" } });
    const actions = el("div", "btns", [
      btn("Payments", () => openClient(c.name, c.name, rosterNote(c)), { sm: true, icon: "wallet" }),
      dz ? btn("Open dossier", async () => {
        if (dhost.style.display === "none") { dhost.style.display = "block"; await openDossier(dz, ctx, dhost); }
        else { dhost.style.display = "none"; clear(dhost); }
      }, { sm: true, variant: "primary", icon: "book-open" }) : null,
    ]);
    const share = el("span", { class: "li-bar cl-bar", attrs: { title: `${fmt.usd(c.revenue_usd)} to date` } },
      el("i", { style: { width: Math.max(1, (100 * (Number(c.revenue_usd) || 0)) / top) + "%" } }));
    return el("div", "row client-row", [
      el("div", "in", [el("div", "avatar", initials), el("div", "cl-main", [el("div", "t", c.name), desc, share]), actions]),
      dhost,
    ]);
  }

  /* ── the per-client drill ─────────────────────────────────────────────── */
  async function openClient(name, label, extra) {
    let res;
    try {
      res = await ctx.api("/api/clients/transactions?client=" + encodeURIComponent(name));
    } catch (e) {
      toast("Could not read that client's payments: " + String(e.message || e), true);
      return;
    }
    if (res.blocked) {
      toast("finance-doctor went RED — client payments are gated", true);
      return;
    }
    const rows = res.rows || [];
    const cli = Math.round(rows.reduce((s, r) => s + (Number(r.usd) || 0), 0) * 100) / 100;
    const notes = [];
    if (Math.abs(cli - (res.sum_usd || 0)) >= 0.005 || res.total > rows.length) {
      notes.push(`The server totals all ${fmt.num(res.total)} payments at`
        + ` ${fmt.usd2(res.sum_usd)} — that is the figure this drill came from;`
        + ` the sum above covers only the rows rendered.`);
    }
    if (extra) notes.push(extra);

    openDrill({
      title: label || name,
      subtitle: "every reconciled revenue transaction attributed to this payer",
      rows,
      total: res.total == null ? rows.length : res.total,
      amount: (r) => r.usd,
      time: (r) => r.dt,
      search: (r) => `${r.payer || ""} ${r.desc || ""} ${r.source || ""}`,
      facets: [{ label: "source", allLabel: "All sources", of: (r) => r.source }],
      columns: [
        { key: "dt", label: "Date", render: (r) => el("span", "muted", fmt.dateShort(r.dt)) },
        { key: "source", label: "Source", render: (r) => pill(r.source, "outline") },
        { key: "payer", label: "Payer" },
        { key: "desc", label: "Description", cls: "muted" },
        { key: "usd", label: "USD", num: true,
          render: (r) => el("span", r.usd >= 0 ? "pos" : "neg", fmt.usd2(r.usd)) },
      ],
      note: notes.length ? notes.join(" ") : null,
      emptyText: "No payments are attributed to this client.",
    });
  }

  /* ── paint (re-run on the sort toggle; the roster is not re-fetched) ────── */
  function paint() {
    clear(body);

    const clients = d.clients || [];
    const clientSum = Math.round(
      clients.reduce((s, c) => s + (Number(c.revenue_usd) || 0), 0) * 100) / 100;
    const unlinked = d.unlinked || {};
    const linkage = d.linkage || {};
    const parityDelta = Math.round(
      (clientSum + (unlinked.usd || 0) - (d.revenue_total_usd || 0)) * 100) / 100;
    const parityOk = Math.abs(parityDelta) < 0.01;

    /* ── three KPIs ──────────────────────────────────────────────────────── */
    const kpis = el("div", { class: "grid", style: { gap: "16px" } });

    kpis.appendChild(kpi({
      label: "Revenue to date",
      value: dash(d.revenue_total_usd, fmt.usd),
      sub: `${fmt.num(d.count)} paying clients · ${dash(d.attributed_usd, fmt.usd)}`
        + ` attributed to one of them`,
      onClick: async () => {
        let res;
        try {
          res = await ctx.api("/api/money/transactions?bucket=revenue");
        } catch (e) {
          toast("Could not read the revenue rows: " + String(e.message || e), true);
          return;
        }
        openDrill({
          title: "Revenue to date — every reconciled payment",
          subtitle: "the same rows the per-client totals below are cut from",
          rows: res.rows || [],
          total: res.count == null ? (res.rows || []).length : res.count,
          columns: cols.txn({ revenue: "Revenue" }),
          amount: (r) => r.u,
          time: (r) => r.dt,
          search: (r) => `${r.d || ""} ${r.t || ""} ${r.s || ""}`,
          facets: [{ label: "source", allLabel: "All sources", of: (r) => r.s }],
          emptyText: "No revenue on the ledger.",
        });
      },
    }));

    kpis.appendChild(kpi({
      label: "Direct / unlinked",
      value: dash(unlinked.usd, fmt.usd),
      sub: unlinked.payments === 0
        ? "a true zero — every payment on the ledger names a payer we could parse"
        : `${fmt.num(unlinked.payments)} payment${unlinked.payments === 1 ? "" : "s"}`
          + ` · ${unlinked.note || "no parseable payer"}`,
      onClick: () => openClient("__unlinked__", "Direct / unlinked revenue",
        "These payments are real and counted in the total above; what is missing"
        + " is a payer name the parser could attribute, so they belong to no"
        + " client row below."),
    }));

    /* THE FIGURE AND THE ROWS ARE NOW THE SAME SET.
       This tile read "20 of 28" — CONTRACTS — and opened 18 rows, because the
       rows are CLIENTS and two of them carry more than one contract. Nothing
       reachable from here can list a contract individually: /api/clients
       returns a per-client `active_contracts` count and no contract identity,
       so a per-contract drill would have to invent 20 rows out of 18 facts.
       So the FIGURE moved to what the rows actually are. The 20-of-28 contract
       linkage keeps its place as the sub-line — it is the number that says 8
       contracts are still unattributed, and that is worth reading — but it is
       stated as context, not as a drillable figure that cannot open itself. */
    const linked = linkage.contracts_linked, totalC = linkage.contracts_total;
    const withContracts = clients.filter((c) => (c.active_contracts || 0) > 0);
    // "not measured" here means the linkage pass did not run at all. Without
    // that guard a missing linkage block would render 0 clients — a fabricated
    // zero, the one thing this cockpit may not do.
    const linkUnmeasured = linked == null || totalC == null;
    const carried = withContracts.reduce((s, c) => s + (c.active_contracts || 0), 0);
    append(kpis, kpi({
      label: "Clients with a live contract",
      value: linkUnmeasured
        ? null
        : el("span", null, [fmt.num(withContracts.length),
          el("small", null, " of " + fmt.num(clients.length) + " paying")]),
      unmeasured: linkUnmeasured,
      sub: linkUnmeasured
        ? "the contract-linkage pass did not run, so no contract could be"
          + " matched to a payer — this is not a zero"
        : `${fmt.num(linked)} of ${fmt.num(totalC)} active/pending contracts`
          + ` matched a paying client exactly (the conversation's client, or a room-name token)`
          + (totalC > linked
            ? ` · ${fmt.num(totalC - linked)} matched none and are counted,`
              + ` never guessed at`
            : ""),
      onClick: () => openDrill({
        title: "Clients with an active or pending contract",
        subtitle: `${fmt.num(withContracts.length)} of ${fmt.num(clients.length)}`
          + ` paying clients carry at least one linked contract`,
        rows: withContracts,
        total: withContracts.length,
        amount: (c) => c.revenue_usd,
        columns: [
          { key: "name", label: "Client" },
          { key: "active_contracts", label: "Contracts", num: true },
          { key: "revenue_usd", label: "Revenue to date", num: true,
            render: (c) => fmt.usd2(c.revenue_usd) },
          { key: "last", label: "Last payment",
            render: (c) => el("span", "muted", dash(c.last, fmt.date)) },
        ],
        note: `One row per CLIENT, which is what this figure counts.`
          + ` The ${fmt.num(carried)} contracts they hold between them are the`
          + ` ${fmt.num(linked)} linked contracts in the sub-line — some clients`
          + ` carry more than one, which is why the two numbers differ.`
          + (linked != null && totalC != null && totalC > linked
            ? ` The remaining ${fmt.num(totalC - linked)} of ${fmt.num(totalC)}`
              + ` active contracts matched no paying client exactly (by the`
              + ` conversation's client or a room-name token), so they belong to no row here — they are`
              + ` counted in the sub-line and nowhere else.`
            : ""),
        emptyText: "No contract is linked to a paying client.",
      }),
    }));
    body.appendChild(kpis);

    /* ── the parity line, stated either way ──────────────────────────────── */
    body.appendChild(parityOk
      ? el("div", "muted small",
          `✓ ${fmt.num(clients.length)} client totals (${fmt.usd2(clientSum)})`
          + ` plus unlinked (${fmt.usd2(unlinked.usd)}) reconcile to the P&L`
          + ` revenue of ${fmt.usd2(d.revenue_total_usd)}, to the cent.`)
      : notice("warn",
          `Client totals do not reconcile to the P&L: ${fmt.usd2(clientSum)}`
          + ` attributed plus ${fmt.usd2(unlinked.usd)} unlinked comes to`
          + ` ${fmt.usd2(clientSum + (unlinked.usd || 0))} against a P&L revenue`
          + ` of ${fmt.usd2(d.revenue_total_usd)} — a gap of`
          + ` ${fmt.usd2(parityDelta)}. Trust bin/finance-pnl, not this table.`));

    /* ── roster availability ─────────────────────────────────────────────── */
    if (rosterError) {
      body.appendChild(notice("warn",
        "The Airtable roster could not be read, so status, tags and notes are"
        + " NOT MEASURED on this page right now — the ledger figures below are"
        + " unaffected. (" + rosterError + ")"));
    }

    /* ── sort toggle ─────────────────────────────────────────────────────── */
    const sortSeg = el("div", "segmented");
    [["revenue", "By revenue"], ["recent", "By recent activity"]].forEach(([k, label]) => {
      sortSeg.appendChild(el("button", {
        class: "segbtn" + (sort === k ? " on" : ""), type: "button",
        attrs: { "aria-pressed": String(sort === k) },
        on: { click: async () => {
          if (sort === k) return;
          sort = k;
          localStorage.setItem(SORT_KEY, k);
          try {
            d = await ctx.api("/api/clients?sort=" + sort);
            paint();
          } catch (e) {
            toast("Could not re-sort: " + String(e.message || e), true);
          }
        } },
      }, label));
    });
    body.appendChild(el("div", "hstack", [
      sortSeg,
      el("span", "muted small", sort === "revenue"
        ? "biggest lifetime payer first"
        : "most recent payment first"),
    ]));

    /* ── the table ───────────────────────────────────────────────────────── */
    const columns = [
      { key: "name", label: "Client", render: (c) => {
        const box = el("div", "hstack-tight");
        box.appendChild(el("button", {
          class: "linkname", type: "button",
          attrs: { "aria-label": `show the payments from ${c.name}` },
          on: { click: () => openClient(c.name, c.name, rosterNote(c)) },
        }, c.name));
        if (c.passthrough) {
          box.appendChild(pill("attribution pending", "warn"));
        }
        if ((c.aka || []).length) {
          box.appendChild(el("span", { class: "muted small", attrs: { title: "the ledger's own spellings of this client,"
            + " merged by the client list" } }, "also " + c.aka.join(", ")));
        }
        return box;
      } },
    ];
    if (roster) {
      columns.push({ key: "_status", label: "Status", render: (c) => {
        const m = matchRoster(c, rosterIndex);
        return m ? pill(m.status, STATUS_TONE[m.status] || "outline")
          : el("span", "dash", "—");
      } });
    }
    columns.push(
      { key: "revenue_usd", label: "Revenue to date", num: true, cls: "strong",
        render: (c) => fmt.usd2(c.revenue_usd) },
      { key: "payments", label: "Payments", num: true },
      { key: "channels", label: "Channels", render: (c) => el("span", "hstack-tight",
        (c.channels || []).map((x) => pill(x, "outline"))) },
      // a real 0 is rendered as 0, quietly. Rendering it as "—" would claim the
      // count was never measured, which is the one thing this cockpit may not do.
      { key: "active_contracts", label: "Active", num: true,
        render: (c) => (c.active_contracts == null ? null
          : c.active_contracts ? fmt.num(c.active_contracts) : el("span", "muted", "0")) },
      { key: "owed_replies", label: "Owed", num: true,
        render: (c) => (c.owed_replies == null ? null
          : c.owed_replies ? fmt.num(c.owed_replies) : el("span", "muted", "0")) },
      { key: "last", label: "Last activity",
        render: (c) => el("span", "muted", dash(c.last, fmt.date)) },
    );

    // 80+ payers: scroll the table, not the page. The header is sticky, so the
    // reconciliation panel below stays reachable.
    const tbl = table({
      columns, rows: clients,
      empty: "No client has a reconciled payment on the ledger.",
    });
    tbl.style.maxHeight = "620px";
    body.appendChild(tbl);

    const notes = [];
    if (roster) {
      notes.push("A — in Status means this payer is not in the Airtable roster"
        + " under a name that matches exactly; it does not mean the client has"
        + " no status. See the reconciliation below.");
    }
    notes.push("Active contracts and owed replies show a real 0 where the count"
      + " is genuinely zero — a — there would mean the count was never taken.");
    body.appendChild(el("div", "muted small", notes.join(" ")));

    /* ── the roster reconciliation (brief §4) ────────────────────────────── */
    if (roster) body.appendChild(rosterPanel(clients));

    /* ── the linkage note ────────────────────────────────────────────────── */
    body.appendChild(el("div", "muted small", [
      linkage.note || "",
      linkage.owed_total != null
        ? ` · ${fmt.num(linkage.owed_linked)} of ${fmt.num(linkage.owed_total)}`
          + ` owed replies matched a paying client`
        : "",
      ` · source: ${d.source || "ledger"}.`,
    ]));
  }

  /** the roster context for one client, used as the drill's caveat line */
  function rosterNote(c) {
    if (!roster) return null;
    const m = matchRoster(c, rosterIndex);
    if (!m) {
      return "This payer is not in the Airtable roster under a matching name, so"
        + " no status, tags or notes are shown for it — that is a missing link,"
        + " not a missing client.";
    }
    const bits = [`Airtable: ${m.status}`];
    if ((m.tags || []).length) bits.push(`tags ${m.tags.join(", ")}`);
    if (m.first_contract) bits.push(`first contract ${m.first_contract}`);
    if (m.contracts != null) bits.push(`${m.contracts} contract record(s)`);
    if (m.note) bits.push(`“${m.note}”`);
    return bits.join(" · ");
  }

  /* ── the two sides that do not line up, both listed rather than guessed ── */
  function rosterPanel(clients) {
    const matched = [], unmatchedLedger = [];
    clients.forEach((c) => {
      const m = matchRoster(c, rosterIndex);
      if (m) matched.push({ client: c, roster: m });
      else unmatchedLedger.push(c);
    });
    const usedKeys = new Set(matched.map((x) => normName(x.roster.name)));
    const rosterOnly = (roster.clients || []).filter((x) => !usedKeys.has(normName(x.name)));

    const c = card("Airtable roster", null, {
      aside: el("span", "card-sub", roster.source || "airtable:Clients"),
    });

    c.appendChild(el("div", "hstack", Object.entries(roster.by_status || {})
      .sort((a, b) => b[1] - a[1])
      .map(([status, n]) => pill(`${status} ${n}`, STATUS_TONE[status] || "outline"))));

    c.appendChild(el("div", { class: "muted small", style: { marginTop: "12px" } },
      `${fmt.num(roster.count)} roster records with status, tags and notes.`
      + ` ${fmt.num(matched.length)} of ${fmt.num(clients.length)} paying clients`
      + ` matched one by exact name. The two lists below are the ones that do`
      + ` NOT line up — they are shown rather than fuzzy-matched, because a`
      + ` guessed status is worse than an absent one.`));

    const strip = el("div", { class: "hstack", style: { marginTop: "12px" } });
    strip.appendChild(btn(
      `${fmt.num(unmatchedLedger.length)} paying clients not in the roster`,
      () => openDrill({
        title: "Paying clients with no matching Airtable record",
        subtitle: "they pay; the roster has no record under a name that matches exactly",
        rows: unmatchedLedger,
        total: unmatchedLedger.length,
        amount: (x) => x.revenue_usd,
        time: (x) => x.last,
        search: (x) => [x.name, ...(x.aka || [])].join(" "),
        columns: [
          { key: "name", label: "Client (as the ledger names it)" },
          { key: "revenue_usd", label: "Revenue to date", num: true,
            render: (x) => fmt.usd2(x.revenue_usd) },
          { key: "payments", label: "Payments", num: true },
          { key: "last", label: "Last payment",
            render: (x) => el("span", "muted", dash(x.last, fmt.date)) },
        ],
        note: "Many of these are the payer string as it arrived (a job title, a"
          + " contract line, a person's name). Fixing them is a registry job —"
          + " this list is the worklist, not a fault in the figures.",
        emptyText: "Every paying client matched a roster record.",
      }), { sm: true, icon: "users" }));

    strip.appendChild(btn(
      `${fmt.num(rosterOnly.length)} roster records with no payment`,
      () => openDrill({
        title: "Airtable roster records with no reconciled payment",
        subtitle: "in the roster, but nothing on the ledger is attributed to them",
        rows: rosterOnly,
        total: rosterOnly.length,
        search: (x) => `${x.name} ${x.status} ${(x.tags || []).join(" ")}`,
        columns: [
          { key: "name", label: "Client" },
          { key: "status", label: "Status",
            render: (x) => pill(x.status, STATUS_TONE[x.status] || "outline") },
          { key: "tags", label: "Tags",
            render: (x) => ((x.tags || []).length
              ? el("span", "hstack-tight", x.tags.map((t) => chip(t)))
              : el("span", "muted small", "none")) },
          { key: "first_contract", label: "First contract",
            render: (x) => el("span", "muted", dash(x.first_contract, fmt.date)) },
          { key: "transactions", label: "Airtable txns", num: true },
          { key: "note", label: "Note", cls: "muted" },
        ],
        note: "A record here is not necessarily wrong: a lead, an ended client"
          + " paid before the ledger starts, or a payer the ledger names"
          + " differently all land in this list. It is a reconciliation queue.",
        emptyText: "Every roster record matched a paying client.",
      }), { sm: true, icon: "inbox" }));
    c.appendChild(strip);

    if (!matched.length) {
      c.appendChild(emptyState(
        "No roster record matched a paying client by name — the two systems are"
        + " not sharing a naming convention.", { icon: "alert-triangle" }));
    }
    return c;
  }

  drawInner();
}
