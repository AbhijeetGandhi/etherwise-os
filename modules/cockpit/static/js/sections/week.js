// ═══════════════════════════════════════════════════════════════════════════
// Week — "how did the week go?" (cockpit redesign phase 3, 2026-12-05).
//
// The board memo, written from the numbers (spec §5.8 — the last hand-written
// one was 27 Aug). One week, Monday to Sunday IST: the last COMPLETE week by
// default, this week so far one click away, any earlier week by the picker, the
// ‹ › arrows, a bar in a chart or a column of the scorecard.
//
//   · the week in five lines — money, owed, Upwork, delivery, automations —
//     written by templates over the readers (no model). Every figure opens the
//     page and filter that lists its rows; "—" means not measured, never 0.
//   · decisions waiting on you — from business/STRATEGY.md's decision log and
//     the newest board memo, each with its date and the file + line it is on.
//   · the scorecard — Home's own rows and values (home.scorecard on the
//     server), for the week and the 13 before it.
//   · four small charts drawn from those same rows.
//   · the saved review (bin/week-review, Mondays 07:00) when there is one.
//
// Reader: GET /api/week?week=<Monday> (modules/cockpit/week.py). Colours only
// through classes that read css/tokens.css (week.css, home.css).
// ═══════════════════════════════════════════════════════════════════════════
"use strict";

import { el, append, esc, icon, emptyState, btn, iconBtn, copyText } from "../ui.js";
import { spark, money } from "../viz.js";

export const meta = { title: "Week", hint: "how did the week go?" };

const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const dayOf = (iso) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ""));
  return m ? `${Number(m[3])} ${MON[Number(m[2]) - 1]}` : "—";
};
const LINE_ICON = { money: "wallet", owed: "file-text", sales: "trending-up", delivery: "clock", automations: "alert-triangle" };
const LINE_TONE = { money: "money", owed: "money", sales: "sales", delivery: "clients", automations: "systems" };

function card(title, sub, body, act, cls) {
  return el("div", "hm-card" + (cls ? " " + cls : ""), [
    el("div", "hm-ch", [el("h3", null, title), sub ? el("span", "sub", sub) : null, act || null]),
    ...[].concat(body),
  ]);
}

function svg(html) { return el("div", { html }); }   // our own SVG strings, every value escaped

const goWeek = (ctx, wk) => ctx.navigate("week", "week=" + encodeURIComponent(wk));

/* ── the head and the week picker ─────────────────────────────────────── */
function head(d, ctx) {
  const nav = d.nav || {};
  const w = d.week;
  const pick = el("select", { attrs: { "aria-label": "Pick a week" } });
  const recent = nav.recent || [];
  recent.forEach((r) => {
    const word = r.kind === "this" ? "This week so far · " : r.kind === "last" ? "Last full week · " : "";
    append(pick, el("option", { value: r.week, selected: w && r.week === w.start },
      word + r.label + (r.saved ? "  · saved" : "")));
  });
  if (w && !recent.some((r) => r.week === w.start)) {
    append(pick, el("option", { value: w.start, selected: true }, w.label + " " + w.start.slice(0, 4)));
  }
  if (!w) append(pick, el("option", { value: "", selected: true, disabled: true }, "Pick a week"));
  pick.addEventListener("change", () => { if (pick.value) goWeek(ctx, pick.value); });

  const arrow = (to, name, label) => {
    const b = el("button", { class: "btn-icon", type: "button", disabled: !to,
      attrs: { "aria-label": label, title: to ? `${label}: week of ${dayOf(to)}` : label } }, icon(name, { size: 16 }));
    if (to) b.addEventListener("click", () => goWeek(ctx, to));
    return b;
  };
  const jump = w && w.current
    ? btn("Last full week", () => goWeek(ctx, nav.last_complete), { sm: true })
    : btn("This week so far", () => goWeek(ctx, nav.this_week), { sm: true });

  let title = "Week", sub = "How did the week go?";
  if (w) {
    title = `Week of ${w.label}`;
    const yr = w.start.slice(0, 4);
    sub = w.current
      ? `${yr} · so far — day ${w.day} of 7 (Mon–Sun IST). How is the week going? Written from the numbers, nothing by hand.`
      : `${yr} · Mon–Sun IST${w.last_complete ? " · your last full week" : ""}. How did the week go? Written from the numbers — the board memo, generated every Monday morning.`;
  }
  return el("div", "wk-head", [
    el("div", null, [el("h1", null, title), el("p", null, sub)]),
    el("div", "wk-pick", [arrow(nav.prev, "chevron-left", "Earlier week"), pick, arrow(nav.next, "chevron-right", "Later week"), jump]),
  ]);
}

/* ── the week in five lines ───────────────────────────────────────────── */
function part(p, ctx) {
  if (p.dash) return el("span", { class: "wk-dash", attrs: { title: "not measured — never a zero" } }, p.t);
  if (p.href) {
    return el("button", {
      class: "wk-fig", type: "button",
      attrs: { title: p.title || "show the rows behind this", "aria-label": `${p.t} — ${p.title || "show the rows"}` },
      on: { click: () => ctx.navigate(p.href.page, p.href.q || undefined) },
    }, p.t);
  }
  return p.t;
}

function snapshotRow(d) {
  const s = d.snapshot || {}, w = d.week;
  if (s.exists) {
    const pre = el("pre", { class: "wk-md", attrs: { hidden: "" } }, s.markdown || "");
    const show = btn("Show it", () => {
      const open = pre.hasAttribute("hidden");
      if (open) pre.removeAttribute("hidden"); else pre.setAttribute("hidden", "");
      show.textContent = open ? "Hide it" : "Show it";
    }, { sm: true, variant: "ghost" });
    const copy = iconBtn("copy", "Copy the saved review's path", (e) => copyText(s.path, e.currentTarget), { ghost: true, size: 14 });
    const at = s.saved_at ? new Date(s.saved_at) : null;
    const when = at && !Number.isNaN(+at)
      ? at.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" }) + " " + s.saved_at.slice(11, 16)
      : "";
    return el("div", "wk-snap", [
      el("div", "wk-snap-row", [icon("file-text", { size: 14 }), el("span", null, "Saved review"), el("code", null, s.path),
        when ? el("span", null, `· written ${when}`) : null, el("span", "grow"), show, copy]),
      pre,
    ]);
  }
  const due = s.due ? dayOf(s.due) + " at " + s.due.slice(11, 16) : "Monday 07:00";
  const past = s.due && new Date(s.due) < new Date();
  const words = w && w.current
    ? `This week's review is written on Monday ${due} — bin/week-review, for the week that ended the night before.`
    : past ? "No review was saved for this week — bin/week-review writes one each Monday at 07:00 once its job is loaded."
      : `Not saved yet — bin/week-review writes it on Monday ${due}.`;
  return el("div", "wk-snap", el("div", "wk-snap-row", [icon("file-text", { size: 14 }), el("span", "wk-snap-words", words)]));
}

function fiveLines(d, ctx) {
  const rows = (d.lines || []).map((ln) => el("div", "wk-line" + (ln.measured ? "" : " none"), [
    el("div", "hm-ico " + (LINE_TONE[ln.key] || ""), icon(LINE_ICON[ln.key] || "list-checks", { size: 15 })),
    el("div", "wk-text", [el("span", "wk-h", ln.head), " ", ...ln.parts.map((p) => part(p, ctx))]),
  ]));
  const sub = d.week.current ? "so far · written from the numbers below · every figure opens its rows"
    : "written from the numbers below · every figure opens its rows";
  return card("The week in five lines", sub, [el("div", "wk-lines", rows), snapshotRow(d)]);
}

/* ── decisions waiting on you ─────────────────────────────────────────── */
function decisions(d) {
  const dec = d.decisions || {};
  const items = dec.items || [];
  let body;
  if (dec.error) {
    body = el("div", "hm-callout warn", `Could not read the decision log: ${dec.error}. Nothing here is a guess — fix the file and refresh.`);
  } else if (!items.length) {
    body = emptyState("Nothing in the decision log or the newest board memo is waiting on you.");
  } else {
    body = items.map((it) => {
      const src = `${it.file}:${it.line}`;
      const copySrc = el("button", { class: "wk-src", type: "button", attrs: { title: `Copy ${src}` } }, src);
      copySrc.addEventListener("click", () => copyText(src, copySrc));
      const age = it.age_days == null ? "" : it.age_days === 0 ? "today" : it.age_days === 1 ? "1 day" : `${it.age_days} days`;
      return el("div", "wk-dec", [
        el("div", "wk-dec-top", [
          el("span", { class: "hm-chip" + (it.age_days > 30 ? " warn" : ""), attrs: { title: `logged ${it.date}` } },
            [icon("calendar", { size: 12 }), dayOf(it.date) + (age ? ` · ${age}` : "")]),
          ...(it.tags || []).slice(0, 2).map((t) => el("span", "hm-chip", /^b\d$/.test(t) ? t.toUpperCase() : t[0].toUpperCase() + t.slice(1))),
        ]),
        el("div", { class: "tt", attrs: { title: it.text } }, it.text),
        it.context ? el("div", { class: "ctx", attrs: { title: it.context } }, `from: ${it.context}`) : null,
        el("div", "wk-dec-src", [copySrc, ...(it.also || []).map((a) => el("span", "wk-also", `· also ${a.file}:${a.line}`))]),
      ]);
    });
  }
  const n = items.length;
  return card("Decisions waiting on you", dec.error ? "from business/STRATEGY.md" : `${n} waiting · from STRATEGY.md and the newest board memo`, [
    el("div", "wk-decs", body),
    dec.rule ? el("div", "wk-rule", [icon("info", { size: 13 }),
      el("span", null, `${dec.rule}${dec.found != null ? ` ${dec.found} found in the log, ${dec.settled} since settled.` : ""}`)]) : null,
  ]);
}

/* ── the scorecard: Home's rows and values, this week + the 13 before ─── */
function fmtCell(row, v) {
  if (v == null) return "—";
  return row.unit === "usd" ? money.k(v) : String(Math.round(v * 10) / 10);
}

function cellClass(row, v, isNow, isSel) {
  const sel = isSel ? " wk-selcell" : "";
  if (v == null) return "sc-cell none" + (isNow ? " now" : "") + sel;
  if (row.goal == null) return "sc-cell" + (isNow ? " now" : "") + sel;
  const hit = row.higher_is_better ? v >= row.goal : v <= row.goal;
  const near = row.higher_is_better ? v >= row.goal * 0.85 : false;
  if (isNow && !hit) return "sc-cell now" + sel;            // a week in progress is never judged
  return "sc-cell " + (hit ? "hit" : near ? "near" : "miss") + (isNow ? " now" : "") + sel;
}

function scorecard(d, ctx) {
  const sc = d.scorecard, W = sc.weeks, last = W.length - 1;
  const grid = el("div", { class: "sc wk-sc", style: { gridTemplateColumns: `minmax(190px, 1.4fr) repeat(${W.length}, minmax(46px, 1fr)) 100px` } });
  append(grid, el("div"), ...W.map((w, i) => {
    const b = el("button", {
      class: "wk wk-colhead" + (i === last ? " sel" : ""), type: "button",
      attrs: { title: i === last ? "the week on this page" : `Open the week of ${dayOf(w)}`, "aria-label": `Week of ${dayOf(w)}` },
    }, i === last && sc.partial ? "so far" : dayOf(w));
    if (i !== last) b.addEventListener("click", () => goWeek(ctx, w));
    return b;
  }), el("div", "wk", "trend"));
  sc.rows.forEach((r) => {
    const goal = r.goal == null ? "no goal set" : r.unit === "usd" ? `goal ${money.k(r.goal)}` : `goal ${r.higher_is_better ? "" : "≤ "}${r.goal}`;
    append(grid, el("div", { class: "lab", attrs: { title: r.note || "" } }, [r.label, el("small", null, goal)]));
    r.values.forEach((v, i) => {
      const extra = r.detail && r.detail[i] != null ? (r.key === "money_4w" ? ` · that week alone ${money.k(r.detail[i])}` : ` · cold ${r.detail[i]}`) : "";
      append(grid, el("div", { class: cellClass(r, v, sc.partial && i === last, i === last),
        attrs: { title: `${r.label}, week of ${dayOf(W[i])}: ${fmtCell(r, v)}${extra}` } }, fmtCell(r, v)));
    });
    append(grid, svg(spark(r.values, { tone: r.goal != null && !r.higher_is_better ? "warn" : "" })));
  });
  return card("The scorecard", `the week of ${d.week.label} and the 13 before it · the same rows and values as Home · click a week to open it`, [
    el("div", "sc-wrap", grid),
    el("div", "sc-legend", [el("span", "l-hit", "hit the goal"), el("span", "l-near", "within 15%"), el("span", "l-miss", "missed"),
      el("span", "l-none", "— not measured"), el("span", null, "Money is a rolling 4 weeks, so a fortnightly payer never turns one week red.")]),
  ]);
}

/* ── four small charts, drawn from the scorecard's own rows ───────────── */
function niceMax(raw, intOnly) {          // viz.js's own rule (not exported there)
  if (!(raw > 0)) return 4;
  const step0 = (raw * 1.05) / 4, p = Math.pow(10, Math.floor(Math.log10(step0))), f = step0 / p;
  const cands = intOnly ? [1, 2, 3, 4, 5, 6, 8, 10] : [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10];
  let step = cands.find((c) => f <= c + 1e-9) * p;
  if (intOnly) step = Math.max(1, Math.round(step));
  return step * 4;
}

let hatchSeq = 0;

/** bars per week (+ an optional line), the chosen week full strength, a week
 *  in progress hatched, a week not measured drawn as "—" — never a zero bar */
function weekBars({ weeks, bars, line, goal, goalLabel, usd, partial, tone, tip }) {
  const w = 320, h = 150, pad = { l: 40, r: 16, t: 16, b: 22 };
  const nums = bars.filter((v) => v != null).concat((line || []).filter((v) => v != null));
  if (!nums.length) return "";                     // nothing measured: the card says so instead
  const max = niceMax(Math.max(goal || 0, ...nums, 0), !usd);
  const n = weeks.length, iw = w - pad.l - pad.r, ih = h - pad.t - pad.b, bw = iw / n;
  const y = (v) => pad.t + ih - (Math.max(0, v) / max) * ih;
  const fmtV = usd ? money.k : (v) => String(Math.round(v));
  const id = "wkh" + (++hatchSeq);
  let g = `<defs><pattern id="${id}" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">`
    + `<rect width="5" height="5" class="wk-hatch-bg ${tone || ""}"/><line x1="0" y1="0" x2="0" y2="5" class="wk-hatch ${tone || ""}"/></pattern></defs>`;
  [0, 0.5, 1].forEach((f) => {
    const v = max * f;
    g += `<line class="vz-grid" x1="${pad.l}" x2="${w - pad.r}" y1="${y(v)}" y2="${y(v)}"/>`
      + `<text class="vz-axis" x="${pad.l - 6}" y="${y(v) + 4}" text-anchor="end">${esc(fmtV(v))}</text>`;
  });
  bars.forEach((v, i) => {
    const x = pad.l + i * bw + bw * 0.18, bwid = bw * 0.64, cx = x + bwid / 2;
    if (v == null) {
      g += `<text class="wk-nodata" x="${cx}" y="${pad.t + ih - 3}" text-anchor="middle">—</text>`;
    } else {
      const bh = Math.max(v > 0 ? 1.5 : 0, (Math.max(0, v) / max) * ih);
      const cls = `vz-bar wk-bar ${tone || ""}${i === n - 1 ? " sel" : ""}`;
      const st = partial && i === n - 1 ? ` style="fill:url(#${id})"` : "";
      g += `<rect class="${cls}" x="${x}" y="${pad.t + ih - bh}" width="${bwid}" height="${bh}" rx="2.5"${st}/>`;
      if (v === 0) g += `<line class="wk-zero ${tone || ""}" x1="${x}" x2="${x + bwid}" y1="${pad.t + ih - 0.5}" y2="${pad.t + ih - 0.5}"/>`;
    }
    // every third week, counted back from the week on this page (always labelled)
    if ((n - 1 - i) % 3 === 0) {
      g += `<text class="vz-axis${i === n - 1 ? " wk-axis-sel" : ""}" x="${i === n - 1 ? x + bwid : cx}" y="${h - 6}"`
        + ` text-anchor="${i === n - 1 ? "end" : "middle"}">${esc(dayOf(weeks[i]))}</text>`;
    }
  });
  if (goal) {
    g += `<line class="vz-target" x1="${pad.l}" x2="${w - pad.r}" y1="${y(goal)}" y2="${y(goal)}"/>`
      + `<text class="vz-target-l" x="${w - pad.r}" y="${y(goal) - 5}" text-anchor="end">${esc(goalLabel || "goal " + fmtV(goal))}</text>`;
  }
  if (line) {
    let seg = [];
    const segs = [];
    line.forEach((v, i) => {
      if (v == null) { if (seg.length) segs.push(seg); seg = []; return; }
      seg.push([pad.l + i * bw + bw * 0.5, y(v)]);
    });
    if (seg.length) segs.push(seg);
    segs.forEach((s) => {
      g += `<polyline class="vz-line" points="${s.map((p) => p.join(",")).join(" ")}"/>`;
      s.forEach((p) => { g += `<circle class="vz-dot" cx="${p[0]}" cy="${p[1]}" r="2.5"/>`; });
    });
  }
  // one hit area per week: hover says what it counts, a click opens that week
  weeks.forEach((wk, i) => {
    g += `<rect class="wk-hit" x="${pad.l + i * bw}" y="${pad.t}" width="${bw}" height="${ih + 6}" data-week="${esc(wk)}">`
      + `<title>${esc(tip(i))}</title></rect>`;
  });
  return `<svg class="vz wk-svg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="xMidYMid meet" role="img">${g}</svg>`;
}

function charts(d, ctx) {
  const sc = d.scorecard, W = sc.weeks, last = W.length - 1;
  const row = (k) => sc.rows.find((r) => r.key === k);
  const wkw = (i) => `Week of ${dayOf(W[i])}${sc.partial && i === last ? " (so far)" : ""}`;
  const num = (v, f) => (v == null ? "not measured" : f(v));
  const m = row("money_4w"), p = row("proposals"), hr = row("hours"), au = row("automations_stuck");
  const mk = (title, sub, svgStr, legend) => {
    const body = svgStr ? [svg(svgStr), legend || null]
      : el("div", "wk-nochart", [el("span", "wk-dash", "—"),
        el("span", null, " not measured for any of these 14 weeks — nothing here is a zero.")]);
    const box = card(title, sub, body, null, "wk-chart");
    box.addEventListener("click", (e) => {
      const t = e.target.closest && e.target.closest("[data-week]");
      if (t && t.dataset.week && t.dataset.week !== W[last]) goWeek(ctx, t.dataset.week);
    });
    return box;
  };
  const measuredFrom = (vals) => {
    const i = vals.findIndex((v) => v != null);
    return i > 0 ? ` · measured from ${dayOf(W[i])}` : "";
  };
  return el("div", "wk-charts", [
    mk("Money in per week", "bars: that week alone · line: the rolling 4 weeks", weekBars({
      weeks: W, bars: m.detail || W.map(() => null), line: m.values, goal: m.goal, goalLabel: m.goal ? `4-week goal ${money.k(m.goal)}` : null,
      usd: true, partial: sc.partial,
      tip: (i) => `${wkw(i)}: ${num((m.detail || [])[i], money.usd)} that week · ${num(m.values[i], money.usd)} over 4 weeks`,
    }), el("div", "hm-legend", [el("span", null, [el("i", "sw-bar"), "that week"]), el("span", null, [el("i", "sw-line"), "4 weeks"]),
      el("span", null, [el("i", "sw-target"), "goal"])])),
    mk("Upwork proposals sent", `goal ${p.goal} a week${measuredFrom(p.values)}`, weekBars({
      weeks: W, bars: p.values, goal: p.goal, goalLabel: `goal ${p.goal}`, partial: sc.partial,
      tip: (i) => `${wkw(i)}: ${num(p.values[i], String)} sent${(p.detail || [])[i] != null ? ` (${p.detail[i]} cold)` : ""}`,
    })),
    mk("Team hours logged (Ops)", `no goal set${measuredFrom(hr.values)}`, weekBars({
      weeks: W, bars: hr.values, partial: sc.partial, tone: "good",
      tip: (i) => `${wkw(i)}: ${num(hr.values[i], (v) => v + " h")}`,
    })),
    mk("Client automations stuck > 2 days", `goal 0${measuredFrom(au.values) || (au.values.every((v) => v == null) ? " · not measured yet" : "")}`, weekBars({
      weeks: W, bars: au.values, partial: sc.partial, tone: "bad",
      tip: (i) => `${wkw(i)}: ${num(au.values[i], (v) => v + " stuck at the end of the week")}`,
    })),
  ]);
}

/* ── render ─────────────────────────────────────────────────────────────── */
export async function render(root, ctx) {
  const asked = ctx.params.get("week");
  const d = await ctx.api("/api/week" + (asked ? "?week=" + encodeURIComponent(asked) : ""));
  if (d.error) {
    const nav = d.nav || {};
    append(root, head(d, ctx), el("div", "errstate", [
      el("div", "strong", "That week cannot be shown."),
      el("div", { class: "small", style: { marginTop: "6px" } }, d.error),
      el("div", { class: "hstack", style: { marginTop: "12px", gap: "8px" } }, [
        nav.last_complete ? btn("Last full week", () => goWeek(ctx, nav.last_complete), { sm: true }) : null,
        nav.this_week ? btn("This week so far", () => goWeek(ctx, nav.this_week), { sm: true, variant: "ghost" }) : null,
      ]),
    ]));
    return;
  }
  // the week (its five lines and four small charts) beside what waits on him;
  // the scorecard, which needs the full width, under both
  append(root,
    head(d, ctx),
    el("div", "wk-grid", [el("div", "wk-main", [fiveLines(d, ctx), charts(d, ctx)]), decisions(d)]),
    el("div", { style: { height: "16px" } }),
    scorecard(d, ctx),
  );
}
