// ═══════════════════════════════════════════════════════════════════════════
// Home — Direction A, the scoreboard (his pick, 2026-12-04).
//
// One question first: are we winning? The month against the target, judged
// against how his own last six months filled up (clients pay fortnightly, so a
// flat weekly number lies); a projection for the month; thirteen months; the
// few things that need him (from the Work board); what got done this week;
// and the same eight numbers every week. Reader: /api/home (home.py), built on
// the Money tab's own readers, so every money figure equals its Money twin.
// ═══════════════════════════════════════════════════════════════════════════
"use strict";

import { el, append, esc, icon, emptyState } from "../ui.js";
import { barChart, spark, money } from "../viz.js";

export const meta = { title: "Home", hint: "are we winning?" };

const MON = (m) => new Date(m + "-15T12:00:00").toLocaleDateString("en-GB", { month: "short" });
const DAY = (iso) => (iso ? new Date(iso.slice(0, 10) + "T12:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "—");
const AREA_ICON = { money: "wallet", systems: "alert-triangle", clients: "users", sales: "trending-up", team: "user" };

function card(title, sub, body, act) {
  return el("div", "hm-card", [
    el("div", "hm-ch", [el("h3", null, title), sub ? el("span", "sub", sub) : null, act || null]),
    ...[].concat(body),
  ]);
}

function svg(html) { return el("div", { html }); }   // our own SVG strings (viz.js), no user text unescaped

/* ── the month ─────────────────────────────────────────────────────────── */
function hero(h, ctx) {
  const m = h.money;
  if (m.blocked) {
    return card("This month", null, el("div", "hm-callout bad",
      `Money is hidden while the finance doctor is ${m.doctor || "RED"}: ${(m.reds || []).join(", ") || "see Money"}. Nothing here guesses.`));
  }
  const mo = m.month, tgt = m.target || 0, p = m.projection, pace = m.pace;
  const pct = (v) => Math.max(0, Math.min(100, (100 * (v || 0)) / (tgt || 1)));
  const lo = pace.expected_by_today.lo, hi = pace.expected_by_today.hi, mid = pace.expected_by_today.mid;
  const bullet = el("div", "hm-bullet", [
    el("div", { class: "band", style: { left: pct(lo) + "%", width: Math.max(0.6, pct(hi) - pct(lo)) + "%" },
      attrs: { title: `By day ${mo.day}, your last six months had banked ${money.k(lo)}–${money.k(hi)} of a ${money.k(tgt)} month (middle ${money.k(mid)})` } }),
    el("div", { class: "fill", style: { width: pct(mo.received) + "%" } }),
    mo.same_day_last_month != null ? el("div", { class: "mark", style: { left: pct(mo.same_day_last_month) + "%" } },
      el("span", null, `${MON(mo.last_month)} by this day: ${money.k(mo.same_day_last_month)}`)) : null,
    el("div", { class: "proj", style: { left: pct(p.likely) + "%" } }, el("span", null, `likely ${money.k(p.likely)}`)),
  ]);
  const behind = mo.received < lo ? "below" : mo.received > hi ? "ahead of" : "inside";
  const story = el("div", "hm-story", [
    `Day ${mo.day} of ${mo.days_in_month}. ${money.usd(mo.received)} received. Your last six months had banked `,
    el("b", null, `${money.k(lo)}–${money.k(hi)}`), ` by this day at a ${money.k(tgt)} pace — you are ${behind} that range. `,
    `Likely month: `, el("b", null, money.usd(p.likely)),
    ` (${money.k(p.received)} in + ${money.k(p.owed)} invoiced and open + ${money.k(p.expected)} your regular clients usually still pay)`,
    p.gap > 0 ? [" — ", el("b", "hm-warn", `${money.k(p.gap)} short`), ` of ${money.k(tgt)}.`] : el("b", "hm-good", " — on track."),
    ` ${MON(mo.last_month)} closed at ${money.usd(mo.last_month_usd)}.`,
  ]);
  const trio = el("div", "hm-trio", [
    // Owed and On its way both open Money › Owed to you (phase 2): it lists the
    // open invoices AND the payments still in transit, row by row.
    el("button", { type: "button", on: { click: () => ctx.navigate("money", "view=owed") }, attrs: { title: "Invoices sent and not paid — from your sent invoice emails and their Wise links" } },
      [el("div", "k", "Owed to you"), el("div", { class: "v hm-num " + (m.owed.late_usd > 0 ? "hm-warn" : "") }, money.usd(m.owed.usd, true))]),
    el("button", { type: "button", on: { click: () => ctx.navigate("money", "view=owed") }, attrs: { title: "Paid by the client, not in the bank yet (PayPal, Razorpay)" } },
      [el("div", "k", "On its way"), el("div", "v hm-num", money.usd(m.in_transit.usd, true))]),
    el("button", { type: "button", on: { click: () => ctx.navigate("money", "view=cash") } },
      [el("div", "k", "Cash"), el("div", "v hm-num", money.k(m.cash))]),
  ]);
  const s = m.months;
  const chart = barChart({
    data: s.map((x, i) => ({ l: MON(x.m) + (i === 0 || i === s.length - 1 ? " " + x.m.slice(2, 4) : ""), v: x.in,
      tip: `${MON(x.m)} ${x.m.slice(0, 4)}: ${money.usd(x.in)} in, ${money.usd(x.left)} left after payroll, fees, tools and tax` })),
    line: s.map((x) => x.left), target: tgt, curIdx: s.length - 1, w: 760, h: 230,
  });
  const first = s[0].in, best = s.slice(0, -1).reduce((a, b) => (b.in > a.in ? b : a), s[0]);
  const growth = first > 0 ? Math.round(100 * (s[s.length - 2].in - first) / first) : null;
  return card(`${new Date(mo.m + "-15").toLocaleDateString("en-GB", { month: "long" })} so far`, `ledger as of ${DAY(m.as_of)}`, [
    el("div", "hm-hero-top", [
      el("div", null, [el("div", "hm-kicker", "money received"),
        el("div", "hm-big hm-num", [money.usd(mo.received), el("small", null, `of ${money.usd(tgt)}`)])]),
      trio,
    ]),
    bullet,
    el("div", "hm-scale", [el("span", null, "$0"), el("span", null, money.usd(tgt))]),
    story,
    el("div", "hm-sep"),
    el("div", "hm-ch", [el("h3", null, "Thirteen months"),
      growth != null ? el("span", { class: "hm-chip good" }, `${growth >= 0 ? "+" : ""}${growth}% in a year · best: ${MON(best.m)} ${money.k(best.in)}`) : null,
      el("button", { class: "act", type: "button", on: { click: () => ctx.navigate("money") } }, "Money →")]),
    svg(chart),
    el("div", "hm-legend", [el("span", null, [el("i", "sw-bar"), "money in"]), el("span", null, [el("i", "sw-line"), "left after costs"]),
      el("span", null, [el("i", "sw-target"), `${money.k(tgt)} target`])]),
    el("div", "hm-sep"),
    doneStrip(h, ctx),
  ]);
}

function doneStrip(h, ctx) {
  const d = h.done_this_week || [];
  return el("div", null, [
    el("div", "hm-ch", [el("h3", null, "Done this week"), el("span", "sub", "what you closed, and what closed itself"),
      el("button", { class: "act", type: "button", on: { click: () => ctx.navigate("work") } }, "Work board →")]),
    d.length ? el("div", "hm-chips", d.slice(0, 10).map((x) => el("span", { class: "hm-chip good", attrs: { title: `${x.how} · ${x.day}` } },
      [icon("check", { size: 12 }), x.title])))
      : el("div", "hm-muted hm-small", "Nothing yet this week. Cards you finish on the Work board land here, with invoices that get paid."),
  ]);
}

/* ── needs you ─────────────────────────────────────────────────────────── */
function needsYou(h, ctx) {
  const items = h.needs_you || [];
  const c = h.board_counts || {};
  return card("Needs you", `${c.week || 0} this week · ${c.triage || 0} to triage`, items.length
    ? items.map((n) => el("div", "hm-item", [
      el("div", "hm-ico " + (n.area || ""), icon(AREA_ICON[n.area] || "list-checks", { size: 15 })),
      el("div", null, [el("div", "tt", n.title), n.why ? el("div", "why", n.why) : null,
        el("div", { class: "hm-chips", style: { marginTop: "6px" } }, [
          n.client ? el("span", "hm-chip", n.client) : null, n.source ? el("span", "hm-chip", n.source) : null,
          n.lane === "week" ? el("span", "hm-chip info", "this week") : null])]),
    ]))
    : emptyState("Nothing needs you right now."),
  el("button", { class: "act", type: "button", on: { click: () => ctx.navigate("work") } }, "Board →"));
}

/* ── the scorecard ─────────────────────────────────────────────────────── */
function fmtCell(row, v) {
  if (v == null) return "—";
  return row.unit === "usd" ? money.k(v) : String(Math.round(v * 10) / 10);
}

function cellClass(row, v, isNow) {
  if (v == null) return "sc-cell none" + (isNow ? " now" : "");
  if (row.goal == null) return "sc-cell" + (isNow ? " now" : "");
  const hit = row.higher_is_better ? v >= row.goal : v <= row.goal;
  const near = row.higher_is_better ? v >= row.goal * 0.85 : false;
  if (isNow && !hit) return "sc-cell now";           // a week in progress is never judged
  return "sc-cell " + (hit ? "hit" : near ? "near" : "miss") + (isNow ? " now" : "");
}

function scorecard(h) {
  const sc = h.scorecard, W = sc.weeks;
  const grid = el("div", { class: "sc", style: { gridTemplateColumns: `minmax(190px, 1.4fr) repeat(${W.length}, minmax(52px, 1fr)) 110px` } });
  append(grid, el("div"), ...W.map((w, i) => el("div", "wk", i === W.length - 1 ? "this wk" : DAY(w))), el("div", "wk", "trend"));
  sc.rows.forEach((r) => {
    const goal = r.goal == null ? "no goal set" : r.unit === "usd" ? `goal ${money.k(r.goal)}` : `goal ${r.higher_is_better ? "" : "≤ "}${r.goal}`;
    append(grid, el("div", { class: "lab", attrs: { title: r.note || "" } }, [r.label, el("small", null, goal)]));
    r.values.forEach((v, i) => {
      const extra = r.detail && r.detail[i] != null ? (r.key === "money_4w" ? ` · that week alone ${money.k(r.detail[i])}` : ` · cold ${r.detail[i]}`) : "";
      append(grid, el("div", { class: cellClass(r, v, i === W.length - 1), attrs: { title: `${r.label}, week of ${DAY(W[i])}: ${fmtCell(r, v)}${extra}` } }, fmtCell(r, v)));
    });
    const tone = r.goal == null ? "" : r.higher_is_better ? "" : "warn";
    append(grid, svg(spark(r.values, { tone })));
  });
  return card("The weekly scorecard", "13 weeks · the same eight numbers every week · hover a cell for what it counts", [
    el("div", "sc-wrap", grid),
    el("div", "sc-legend", [el("span", "l-hit", "hit the goal"), el("span", "l-near", "within 15%"), el("span", "l-miss", "missed"),
      el("span", "l-none", "— not measured yet"), el("span", null, "Money is a rolling 4 weeks, so a fortnightly payer never turns one week red.")]),
  ]);
}

/* ── the three small cards ─────────────────────────────────────────────── */
function whoPays(h, ctx) {
  const c = h.money.concentration || [];
  if (!c.length) return card("Who pays you", null, emptyState("No receipts in the last 90 days."));
  const top = c.slice(0, 7);
  const over = top.filter((x) => x.share > 25);
  return card("Who pays you", `last 90 days · ${money.k(h.money.concentration_total)}`, [
    ...top.map((x) => el("div", "hm-share", [
      el("div", "row", [
        // a registered client opens its own page; a payer the registry lacks stays text
        x.client_id ? el("button", { class: "hm-link", type: "button", attrs: { title: `Open ${x.client}` },
          on: { click: () => ctx.navigate("clients", "client=" + encodeURIComponent(x.client_id)) } }, x.client)
          : el("span", null, x.client),
        el("span", "hm-num", [el("b", null, money.k(x.usd)), " ", el("span", "hm-muted", x.share + "%")])]),
      el("div", "bar", [el("i", { class: x.share > 25 ? "over" : "", style: { width: Math.min(100, x.share * 2) + "%" } }), el("b", { style: { left: "50%" }, attrs: { title: "25% line" } })]),
    ])),
    over.length ? el("div", "hm-callout warn", `${over.map((x) => x.client).join(" and ")} ${over.length > 1 ? "are each" : "is"} above your 25% line — together ${Math.round(over.reduce((a, b) => a + b.share, 0))}% of the last 90 days.`) : null,
  ], el("button", { class: "act", type: "button", on: { click: () => ctx.navigate("clients") } }, "Clients →"));
}

function newBusiness(h, ctx) {
  const sc = h.scorecard.rows, prop = sc.find((r) => r.key === "proposals"), rep = sc.find((r) => r.key === "replies");
  const now = prop.values[prop.values.length - 1], cold = (prop.detail || [])[prop.detail.length - 1];
  const last4 = prop.values.slice(-5, -1);
  const li = (h.sales || {}).linkedin;
  return card("New business", "where the next client comes from", [
    el("div", "hm-kicker", "Upwork · this week"),
    el("div", { class: "hm-big hm-num", style: { fontSize: "28px" } }, [String(now ?? "—"), el("small", null, `of 10 proposals${cold != null ? ` · ${cold} cold` : ""}`)]),
    el("div", "hm-small hm-muted", `Last four weeks: ${last4.join(", ")}. Replies this week: ${rep.values[rep.values.length - 1] ?? "—"}.`),
    last4.every((v) => v != null && v < 10) ? el("div", { class: "hm-callout bad", style: { marginTop: "10px" } },
      "The constraint is sending: four weeks under the quota of ten.") : null,
    li ? [el("div", "hm-sep"), el("div", "hm-kicker", `LinkedIn · day ${li.day_n} of 90`),
      el("div", { style: { marginTop: "6px" } }, [el("b", "hm-num", `${li.buyer_conversations ?? 0} / ${li.target ?? 5}`), el("span", "hm-muted hm-small", ` buyer conversations by ${DAY(li.day90)}`)]),
      el("div", "hm-small hm-muted", `Comments, last 7 days: ${li.comments_7d ?? "—"} of ${li.comments_target_7d ?? 70}.`)] : null,
  ], el("button", { class: "act", type: "button", on: { click: () => ctx.navigate("pipeline") } }, "Sales →"));
}

function delivery(h, ctx) {
  const d = h.delivery, a = h.automations;
  const W = h.scorecard.weeks;
  const blocks = [];
  if (d.available) {
    const hw = d.hours_week, tw = d.tasks_week;
    blocks.push(el("div", { class: "hm-share" }, [el("div", "row", [el("span", null, "Hours logged per week"), svg(spark(hw.slice(-8), { w: 120, tone: "good" }))]),
      el("div", "hm-small hm-muted", `Last full week ${hw[hw.length - 2] ?? "—"} h · this week so far ${hw[hw.length - 1] ?? "—"} h`)]));
    blocks.push(el("div", { class: "hm-share" }, [el("div", "row", [el("span", null, "Tasks finished per week"), svg(spark(tw.slice(-8), { w: 120 }))]),
      el("div", "hm-small hm-muted", `This week so far: ${tw[tw.length - 1] ?? 0}`)]));
    if (d.by_client_7d && d.by_client_7d.length) {
      blocks.push(el("div", "hm-small hm-muted", "Last 7 days: " + d.by_client_7d.slice(0, 5).map((c) => `${c.name || c.client_id} ${c.hours} h`).join(" · ")));
    }
  } else {
    blocks.push(el("div", "hm-callout warn", "Hours and tasks now come from Ops, and Ops is not syncing yet — it needs the API key saved as etherwise-os/.credentials/ops-api-key.txt. Nothing here is a zero."));
  }
  blocks.push(el("div", "hm-sep"));
  if (a.available) {
    blocks.push(el("div", "hm-kicker", "Client automations (Ops)"));
    blocks.push(el("div", { style: { margin: "6px 0 4px" } }, [
      // the count opens Systems, whose Client automations card lists each one
      el("button", { class: "hm-link", type: "button",
        attrs: { title: "Every client automation, stuck and new — Systems" },
        on: { click: () => ctx.navigate("activity") } }, el("b", { class: "hm-num " + (a.stuck ? "hm-bad" : "hm-good") }, `${a.stuck} stuck`)),
      el("span", "hm-muted hm-small", ` more than ${a.stuck_hours} h · `),
      el("b", "hm-num", `${a.new} new`), el("span", "hm-muted hm-small", ` · ${a.resolved_7d} fixed themselves this week${a.median_minutes_to_fix ? ` (median ${Math.round(a.median_minutes_to_fix / 60 * 10) / 10} h)` : ""}`)]));
    if (a.by_client && a.by_client.length) {
      // a chip opens that client's Automations tab (an Ops client the registry
      // does not hold yet — registry_id null — stays a plain chip)
      blocks.push(el("div", "hm-chips", a.by_client.slice(0, 6).map((c) => {
        const txt = `${c.name}: ${c.stuck ? c.stuck + " stuck" : ""}${c.stuck && c.new ? ", " : ""}${c.new ? c.new + " new" : ""}`;
        const cls = "hm-chip " + (c.stuck ? "bad" : "warn");
        return c.registry_id
          ? el("button", { class: cls + " hm-chip-btn", type: "button", attrs: { title: `Open ${c.name} › Automations` },
            on: { click: () => ctx.navigate("clients", `client=${encodeURIComponent(c.registry_id)}&tab=automations`) } }, txt)
          : el("span", { class: cls }, txt);
      })));
    }
  } else {
    blocks.push(el("div", "hm-small hm-muted", "Client automations: Ops groups every Make failure into one incident per automation. They show here once the Ops sync runs."));
  }
  return card("Delivery", "what the team shipped, and what broke", blocks,
    el("button", { class: "act", type: "button", on: { click: () => ctx.navigate("reports") } }, "Reports →"));
}

/* ── render ─────────────────────────────────────────────────────────────── */
export async function render(root, ctx) {
  const h = await ctx.api("/api/home");
  const today = new Date(h.as_of + "T12:00:00");
  append(root,
    el("div", "hm-head", [el("div", null, [
      el("h1", null, today.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" })),
      el("p", null, "Are we winning? The month against the target, the trend behind it, and the few things that need you.")])]),
    el("div", "hm-grid top", [hero(h, ctx), needsYou(h, ctx)]),
    el("div", { style: { height: "16px" } }),
    scorecard(h),
    el("div", { style: { height: "16px" } }),
    el("div", "hm-grid three", [whoPays(h, ctx), newBusiness(h, ctx), delivery(h, ctx)]),
  );
}
