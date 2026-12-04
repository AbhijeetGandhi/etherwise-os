// ═══════════════════════════════════════════════════════════════════════════
// sections/money_tx.js — Money › Transactions, the explorer (2026-12-04).
//
// His words: "in money tab the filter needs to be better". The Ledger view
// this replaces filtered by month, bucket and source plus a search box. It
// could not answer the plain questions — what did Hermon pay through Wise
// this year, what went out over $1,000 last quarter, what did payroll cost
// each month — its amount column was pushed off-screen by long bank lines,
// its default total (−$107k) mixed in money moving between his own accounts,
// and its sources read like the importers ("Razorpay-mail", "Upwork-CSV").
//
// WHAT IS ON IT
//   · views as one-click chips: Money in … Everything
//   · a date range (presets, a single month, custom from/to), counted by the
//     day the money moved — or, on request, by the month it was billed (the
//     basis the This month and History tabs use)
//   · facets: client / payee, paid through (plain rail names), category
//   · amount at least / at most, and a search box that also understands
//       client:hermon via:wise >1000 <5000 cat:fees "two words"
//   · group by client / month / paid through / category, with subtotals
//   · totals — count, in, out, net — that LEAVE OUT money moving between his
//     own accounts unless that is the view, and say so
//   · a chart of the selection: by month, by day inside a single month
//   · the amount column always on screen; a row opens its full detail in place
//   · Export CSV of exactly the selection, built in the browser
//   · the whole selection in the URL (#/money?view=tx&what=…), so it bookmarks
//
// WHERE THE ROWS COME FROM
//   ONE read of /api/money/transactions with no filter: the reconciled ledger,
//   the same rows and row shape every Money drill uses. The filtering happens
//   here because the server's filters cannot express a range, an amount or
//   several clients at once. Sums are taken in whole CENTS — each row's `u` is
//   the server's integer minor units over 100 — so every total equals the
//   server's to the cent, and the page checks that the unfiltered read
//   re-sums to the server's own `sum_usd` before it shows a figure.
//
// TWO LAWS IT KEEPS (redesign spec §8)
//   · individual pay is never on a business page: payroll is ONE line per
//     month here, and a fixed-deposit sweep whose bank line names a salary
//     payee is shown without the name. Individual pay lives in Payroll.
//   · "—" means not measured; 0 is a real zero and says why.
//
// The exported functions with no DOM in them are pure and are driven under
// node by tests/test_money_explorer.py (lifted by their column-0 closing
// brace, the house style) — keep them free of imports.
// ═══════════════════════════════════════════════════════════════════════════

"use strict";

import { el, append, clear, fmt, chip, btn, emptyState, notice, toast, copyText, icon, skeleton } from "../ui.js";
import { openDrill } from "../drill.js";

const TX_KEY = "ew_cockpit_money_tx";       // the last selection, for a bare #/money?view=tx
const PAGE = 300;                           // rows drawn before "Show more"
const GROUP_CAP = 25;                       // rows drawn per group before "Show all"

/* the views, in the order he listed them */
const TX_VIEWS = [
  ["in", "Money in", "what clients paid you, less refunds"],
  ["out", "Money out", "platform fees, taxes, payroll and tools — what running the business cost"],
  ["payroll", "Payroll", "one line per month — individual pay stays in Payroll"],
  ["fees", "Platform fees", "Upwork, Wise, PayPal and Globaltize's cut"],
  ["tools", "Tools & costs", "software, card spends and services"],
  ["taxes", "Taxes", "withheld at source"],
  ["draws", "Owner draws", "what you took out — equity, not a cost"],
  ["moves", "Between your accounts", "Wise → bank, savings ↔ fixed deposit, the card bill — never income or a cost"],
  ["all", "Everything", "every reconciled row"],
];

const WHEN = [["this", "This month"], ["last", "Last month"], ["l3", "Last 3 months"],
  ["ytd", "This year"], ["all", "All time"]];

const GROUPS = [["none", "No grouping"], ["client", "Group by client / payee"],
  ["month", "Group by month"], ["via", "Group by paid through"], ["cat", "Group by category"]];

/* ── pure helpers (no DOM, no imports — node drives these) ────────────────── */

/** the plain name of the rail a ledger source arrived through */
export function railOf(source) {
  const s = String(source || "").toLowerCase();
  if (s.startsWith("wise")) return "Wise";
  if (s.startsWith("upwork")) return "Upwork";
  if (s.startsWith("globaltize")) return "Globaltize platform";
  if (s.startsWith("stripe")) return "Stripe";
  if (s.startsWith("paypal")) return "PayPal";
  if (s.startsWith("razorpay")) return "Razorpay";
  if (s === "idfc" || s === "bank") return "Bank";
  if (s === "card") return "Credit card";
  if (s === "direct") return "Booked by hand";
  return source ? String(source) : "Unknown";
}

/** the plain name of a ledger bucket */
export function categoryOf(bucket) {
  const m = {
    revenue: "Income", refund: "Refund", platform_fee: "Platform fees", tax: "Taxes",
    payroll: "Payroll", opex: "Tools & costs", owner_draw: "Owner draws",
    transfer: "Between accounts", sweep: "Savings ↔ deposit",
    cc_settlement: "Card bill paid", uncategorized: "Not categorised yet",
  };
  return m[bucket || "uncategorized"] || String(bucket);
}

/** money moving between his own accounts — never income, never a cost */
export function isMove(bucket) {
  return bucket === "transfer" || bucket === "sweep" || bucket === "cc_settlement";
}

/** the ledger buckets a view shows; null = every bucket */
export function viewBuckets(what) {
  const m = {
    in: ["revenue", "refund"], out: ["platform_fee", "tax", "payroll", "opex"],
    payroll: ["payroll"], fees: ["platform_fee"], tools: ["opex"], taxes: ["tax"],
    draws: ["owner_draw"], moves: ["transfer", "sweep", "cc_settlement"],
  };
  return m[what] || null;
}

/** "1,200" / "$1.2k" / "950.5" → a number of dollars; anything else → null */
export function amountOf(s) {
  const m = /^\$?\s*(\d[\d,]*(?:\.\d+)?|\.\d+)\s*(k)?$/i.exec(String(s == null ? "" : s).trim());
  if (!m) return null;
  const n = Number(m[1].replace(/,/g, ""));
  if (!Number.isFinite(n)) return null;
  return m[2] ? n * 1000 : n;
}

/**
 * The search box. Understands, in any order:
 *   client:hermon  client:"horizons aba"  (also who:, payee:)
 *   via:wise       (also rail:, paid:)        cat:fees (also category:)
 *   >1000  >=1000  <5000  <=5000  — on the amount either way, "$1.2k" works
 *   anything else, or "a quoted phrase" — must all appear in the row
 * Returns the parsed parts plus `tokens` (one per thing understood, with the
 * raw text it came from) so the page can show what it read and drop one.
 */
export function parseTxQuery(q) {
  const out = { text: [], client: [], via: [], cat: [], gt: null, gte: null, lt: null, lte: null, tokens: [] };
  const KEYS = { client: "client", who: "client", payee: "client", via: "via", rail: "via",
    paid: "via", cat: "cat", category: "cat" };
  const NAMES = { client: "client", via: "via", cat: "category" };
  const OPS = { ">": ["gt", "over"], ">=": ["gte", "at least"], "<": ["lt", "under"], "<=": ["lte", "at most"] };
  const usd = (n) => "$" + n.toLocaleString("en-US", { maximumFractionDigits: 2 });
  const parts = [];
  const re = /(\w+):"([^"]*)"?|"([^"]*)"?|(\S+)/g;
  const src = String(q || "");
  let m;
  while ((m = re.exec(src))) {
    if (m[1] != null) parts.push({ key: m[1].toLowerCase(), v: m[2], raw: m[0] });
    else if (m[3] != null) parts.push({ phrase: m[3], raw: m[0] });
    else parts.push({ bare: m[4], raw: m[0] });
  }
  for (let i = 0; i < parts.length; i++) {
    const p = parts[i];
    if (p.phrase != null) {
      const v = p.phrase.trim().toLowerCase();
      if (v) { out.text.push(v); out.tokens.push({ kind: "text", value: v, raw: p.raw, label: "“" + v + "”" }); }
      continue;
    }
    let key = p.key, val = p.v, raw = p.raw;
    if (key == null) {
      const kv = /^(\w+):(.+)$/.exec(p.bare);
      if (kv && KEYS[kv[1].toLowerCase()]) { key = kv[1].toLowerCase(); val = kv[2]; }
    }
    if (key != null && KEYS[key]) {
      const k = KEYS[key], v = String(val || "").trim().toLowerCase();
      if (v) { out[k].push(v); out.tokens.push({ kind: k, value: v, raw, label: NAMES[k] + ": " + v }); }
      continue;
    }
    const cmp = /^(>=|<=|>|<)(.*)$/.exec(p.bare || "");
    if (cmp) {
      let num = cmp[2];
      if (!num && i + 1 < parts.length && parts[i + 1].bare != null && amountOf(parts[i + 1].bare) != null) {
        num = parts[i + 1].bare;
        raw = raw + " " + parts[i + 1].raw;
        i += 1;
      }
      const n = amountOf(num);
      if (n != null) {
        const [slot, word] = OPS[cmp[1]];
        out[slot] = n;
        out.tokens.push({ kind: slot, value: n, raw, label: word + " " + usd(n) });
        continue;
      }
    }
    const v = String(p.bare != null ? p.bare : raw).toLowerCase();
    out.text.push(v);
    out.tokens.push({ kind: "text", value: v, raw, label: "“" + v + "”" });
  }
  return out;
}

/** who a row is with: the server's client first, then a plain counterparty */
export function payeeOf(x, whoOf) {
  const b = x.b || "uncategorized";
  if (x.w) return x.w;
  if (isMove(b)) return "Your own accounts";
  if (b === "payroll") return "The team";
  const rail = railOf(x.s);
  if (b === "platform_fee" && rail !== "Bank" && rail !== "Credit card") return rail;
  if (b === "tax") return rail === "Upwork" ? "Upwork (withheld)" : "Taxes";
  const w = whoOf ? String(whoOf(x) || "") : "";
  const fallback = (x.s || "?") + (x.t ? " · " + x.t : "");
  if (!w || w === fallback || w === x.s) return rail;
  return w;
}

/**
 * The description this page shows. A fixed-deposit sweep's bank line carries
 * the salary payment it funded — the employee's name and an amount that is
 * their pay — so that line is shown without it (spec §8: individual pay never
 * on a business page). Everything else is the ledger's own text.
 */
export function shownDesc(x) {
  const d = String(x.d || "");
  if (x.b === "sweep" && /salar/i.test(d)) {
    return { d: "Auto-sweep from a fixed deposit to cover a salary payment", redacted: true };
  }
  // 5 Dec 2026: 47 sweep lines carry a NEFT/IMPS/RTGS leg that names who was
  // paid without saying "salary" — the amount then reads as that person's pay.
  // Same rule as ⌘K (search.py _SWEEP_PAYMENT): the sweep is a move between his
  // own accounts, so the payee's name adds nothing and is never shown.
  if (x.b === "sweep" && /\b(?:NEFT|IMPS|RTGS)\b/i.test(d)) {
    return { d: "Auto-sweep from a fixed deposit to cover a payment", redacted: true };
  }
  return { d, redacted: false };
}

/** the ledger rows, decorated once: cents, plain names, month keys */
export function prepRows(rows, whoOf) {
  return (rows || []).map((x, i) => {
    const b = x.b || "uncategorized";
    const dt = String(x.dt || "").slice(0, 10);
    const sd = shownDesc(x);
    return {
      i, dt, mo: dt.slice(0, 7), bm: String(x.m || dt.slice(0, 7)),
      c: Math.round((Number(x.u) || 0) * 100), b, s: x.s || "", t: x.t || "",
      d: sd.d, redacted: sd.redacted, rail: railOf(x.s), cat: categoryOf(b),
      who: payeeOf(x, whoOf), named: !!x.w, mv: isMove(b), agg: false, n: 1,
    };
  });
}

/**
 * Payroll as ONE row per month (the month the money moved, or the billed
 * month on that basis). Runs AFTER the date range, so a range that cuts a
 * month sums exactly the payments inside it — and BEFORE every other filter,
 * so an amount or a name can never pick one salary back out.
 */
export function foldPayroll(rows, basis) {
  const out = [], groups = new Map();
  rows.forEach((x) => {
    if (x.b !== "payroll") { out.push(x); return; }
    const k = basis === "billed" ? x.bm : x.mo;
    let g = groups.get(k);
    if (!g) {
      g = { i: "payroll:" + k, dt: "", mo: k, bm: k, c: 0, b: "payroll", s: "", t: "", d: "",
        redacted: false, rail: "", cat: categoryOf("payroll"), who: "The team", named: false,
        mv: false, agg: true, n: 0, rails: new Set() };
      groups.set(k, g);
      out.push(g);
    }
    g.n += 1;
    g.c += x.c;
    if (x.dt > g.dt) g.dt = x.dt;
    g.rails.add(x.rail);
  });
  const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December"];
  groups.forEach((g, k) => {
    const words = (MONTHS[Number(k.slice(5, 7)) - 1] || k) + " " + k.slice(0, 4);
    g.rail = [...g.rails].join(" + ");
    g.s = [...g.rails].join(", ");
    g.d = "Payroll for " + words + " — " + g.n + (g.n === 1 ? " payment" : " payments") + " to the team";
    delete g.rails;
  });
  return out;
}

/** "2026-12" + k months */
export function monthAdd(ym, k) {
  let y = Number(String(ym).slice(0, 4)), m = Number(String(ym).slice(5, 7));
  if (!y || !m) return ym;
  m += k;
  while (m < 1) { m += 12; y -= 1; }
  while (m > 12) { m -= 12; y += 1; }
  return y + "-" + String(m).padStart(2, "0");
}

/** the window a state asks for: {lo, hi, unit: "month"|"day", one} */
export function rangeOf(st, thisM) {
  const w = st.when;
  let lo = null, hi = null, unit = "month";
  if (w === "this") { lo = thisM; hi = thisM; }
  else if (w === "last") { lo = monthAdd(thisM, -1); hi = lo; }
  else if (w === "l3") { lo = monthAdd(thisM, -2); hi = thisM; }
  else if (w === "ytd") { lo = String(thisM).slice(0, 4) + "-01"; hi = thisM; }
  else if (/^m:\d{4}-\d{2}$/.test(w || "")) { lo = w.slice(2); hi = lo; }
  else if (w === "custom") { lo = st.from || null; hi = st.to || null; unit = "day"; }
  const one = unit === "month" ? (lo && lo === hi ? lo : null)
    : (lo && hi && lo.slice(0, 7) === hi.slice(0, 7) ? lo.slice(0, 7) : null);
  return { lo, hi, unit, one };
}

/** is a row inside the window, on the chosen basis */
export function inRangeTx(x, rng, basis) {
  if (!rng.lo && !rng.hi) return true;
  if (rng.unit === "day" && basis !== "billed") {
    return (!rng.lo || x.dt >= rng.lo) && (!rng.hi || x.dt <= rng.hi);
  }
  const k = basis === "billed" ? x.bm : x.mo;
  const lo = rng.lo ? rng.lo.slice(0, 7) : null, hi = rng.hi ? rng.hi.slice(0, 7) : null;
  return (!lo || k >= lo) && (!hi || k <= hi);
}

/** every filter but the view and the range; `skip` leaves one facet out (its own counts) */
export function passTx(x, st, q, skip) {
  if (skip !== "client" && st.client.length && !st.client.includes(x.who)) return false;
  if (skip !== "via" && st.via.length && !st.via.includes(x.rail)) return false;
  if (skip !== "cat" && st.cat.length && !st.cat.includes(x.cat)) return false;
  const a = Math.abs(x.c);
  const cents = (n) => Math.round(n * 100);
  const min = amountOf(st.min), max = amountOf(st.max);
  if (min != null && a < cents(min)) return false;
  if (max != null && a > cents(max)) return false;
  if (q.gt != null && !(a > cents(q.gt))) return false;
  if (q.gte != null && !(a >= cents(q.gte))) return false;
  if (q.lt != null && !(a < cents(q.lt))) return false;
  if (q.lte != null && !(a <= cents(q.lte))) return false;
  const low = (s) => String(s || "").toLowerCase();
  if (q.client.length && !q.client.some((v) => low(x.who).includes(v))) return false;
  if (q.via.length && !q.via.some((v) => low(x.rail).includes(v) || low(x.s).includes(v))) return false;
  if (q.cat.length && !q.cat.some((v) => low(x.cat).includes(v) || low(x.b).includes(v))) return false;
  if (q.text.length) {
    const hay = low([x.who, x.d, x.t, x.rail, x.cat, x.s].join(" "));
    if (!q.text.every((w) => hay.includes(w))) return false;
  }
  return true;
}

/** the selection: view → range → payroll folded → every other filter */
export function selectTx(prepped, st, thisM) {
  const buckets = viewBuckets(st.what);
  const rng = rangeOf(st, thisM);
  const q = parseTxQuery(st.q);
  const pre = foldPayroll(prepped.filter((x) => (!buckets || buckets.includes(x.b))
    && inRangeTx(x, rng, st.basis)), st.basis);
  return { rows: pre.filter((x) => passTx(x, st, q, null)), pre, q, rng };
}

/** is this row inside the totals (money between his accounts is not, unless that is the view) */
export function countedTx(x, what) {
  return !(x.mv && what !== "moves");
}

/** count, in, out, net — in cents — and how many rows were left out */
export function totalsTx(rows, what) {
  let n = 0, inC = 0, outC = 0, moved = 0;
  rows.forEach((x) => {
    if (!countedTx(x, what)) { moved += 1; return; }
    n += 1;
    if (x.c > 0) inC += x.c; else outC += x.c;
  });
  return { n, inC, outC, netC: inC + outC, moved };
}

/** sort a copy: date, |amount|, or a name; ties newest first */
export function sortTx(rows, key, dir) {
  const val = {
    dt: (x) => x.dt, u: (x) => Math.abs(x.c), who: (x) => String(x.who).toLowerCase(),
    rail: (x) => String(x.rail).toLowerCase(), cat: (x) => String(x.cat).toLowerCase(),
  }[key] || ((x) => x.dt);
  const d = dir === 1 ? 1 : -1;
  return rows.slice().sort((a, b) => {
    const p = val(a), q = val(b);
    const r = p < q ? -1 : p > q ? 1 : 0;
    if (r) return r * d;
    return a.dt < b.dt ? 1 : a.dt > b.dt ? -1 : 0;
  });
}

/** groups with subtotals; months newest first, the rest biggest first */
export function groupTx(rows, by, what, basis) {
  const keyOf = {
    client: (x) => x.who, via: (x) => x.rail, cat: (x) => x.cat,
    month: (x) => (basis === "billed" ? x.bm : x.mo),
  }[by];
  if (!keyOf) return [];
  const map = new Map();
  rows.forEach((x) => {
    const k = keyOf(x) || "—";
    const g = map.get(k) || { key: k, rows: [], n: 0, inC: 0, outC: 0, counted: 0 };
    g.rows.push(x);
    g.n += 1;
    if (countedTx(x, what)) {
      g.counted += 1;
      if (x.c > 0) g.inC += x.c; else g.outC += x.c;
    }
    map.set(k, g);
  });
  const out = [...map.values()].map((g) => Object.assign(g, { netC: g.inC + g.outC }));
  if (by === "month") return out.sort((a, b) => (a.key < b.key ? 1 : a.key > b.key ? -1 : 0));
  return out.sort((a, b) => (b.counted ? 1 : 0) - (a.counted ? 1 : 0)
    || Math.abs(b.netC) - Math.abs(a.netC) || b.n - a.n);
}

/**
 * The chart's buckets: by month (on the basis), or by day when the window is
 * a single month. Gaps inside the window are filled, so a month with nothing
 * in it is the real zero it is; days after `today` are not drawn at all.
 */
export function seriesTx(rows, what, basis, rng, today) {
  // by day only on the paid basis: a billed month's rows can be paid in the next
  const unit = rng.one && basis !== "billed" ? "day" : "month";
  const map = new Map();
  rows.forEach((x) => {
    if (!countedTx(x, what)) return;
    const k = unit === "day" ? x.dt : (basis === "billed" ? x.bm : x.mo);
    if (!k) return;
    const g = map.get(k) || { k, inC: 0, outC: 0, n: 0 };
    if (x.c > 0) g.inC += x.c; else g.outC += x.c;
    g.n += 1;
    map.set(k, g);
  });
  const keys = [...map.keys()].sort();
  let lo, hi;
  if (unit === "day") {
    const m = rng.one;
    const last = new Date(Date.UTC(Number(m.slice(0, 4)), Number(m.slice(5, 7)), 0)).getUTCDate();
    lo = m + "-01";
    hi = m + "-" + String(last).padStart(2, "0");
    if (rng.unit === "day") {
      if (rng.lo && rng.lo > lo) lo = rng.lo;
      if (rng.hi && rng.hi < hi) hi = rng.hi;
    }
    if (today && hi > today) hi = today;
  } else {
    lo = rng.lo ? rng.lo.slice(0, 7) : keys[0];
    hi = rng.hi ? rng.hi.slice(0, 7) : keys[keys.length - 1];
    if (keys.length && keys[0] < lo) lo = keys[0];
    if (keys.length && keys[keys.length - 1] > hi) hi = keys[keys.length - 1];
    if (today && hi > today.slice(0, 7)) hi = today.slice(0, 7) < lo ? lo : today.slice(0, 7);
  }
  const out = [];
  if (!lo || !hi || lo > hi) return { unit, points: keys.map((k) => map.get(k)) };
  let k = lo;
  for (let guard = 0; k <= hi && guard < 400; guard += 1) {
    out.push(map.get(k) || { k, inC: 0, outC: 0, n: 0 });
    if (unit === "day") {
      const d = new Date(k + "T00:00:00Z");
      d.setUTCDate(d.getUTCDate() + 1);
      k = d.toISOString().slice(0, 10);
    } else {
      k = monthAdd(k, 1);
    }
  }
  return { unit, points: out };
}

/** a CSV of exactly these rows — RFC 4180 quoting, no formula injection */
export function csvTx(rows, what) {
  const text = (v) => {
    let s = v == null ? "" : String(v);
    if (/^[=+\-@\t\r]/.test(s)) s = "'" + s;
    return /[",\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  };
  const money = (c) => {
    const a = Math.abs(c);
    return (c < 0 ? "-" : "") + Math.floor(a / 100) + "." + String(a % 100).padStart(2, "0");
  };
  const lines = [["Date", "Month counted", "Client or payee", "Description", "Paid through",
    "Read by", "Category", "Ledger bucket", "Amount USD", "In the totals"].join(",")];
  rows.forEach((x) => {
    lines.push([x.dt, x.bm, text(x.who), text(x.d), text(x.rail), text(x.agg ? "payroll, one line per month" : x.s),
      text(x.cat), x.b, money(x.c), !(x.mv && what !== "moves") ? "yes" : "no"].join(","));
  });
  return lines.join("\r\n") + "\r\n";
}

/** URL / localStorage → a complete, validated state */
export function txStateFrom(params) {
  const p = params || new URLSearchParams("");
  const one = (k, ok, dflt) => {
    const v = p.get(k);
    return v != null && ok(v) ? v : dflt;
  };
  const many = (k) => p.getAll(k).map((v) => String(v).slice(0, 120)).filter(Boolean).slice(0, 40);
  const VIEWS = ["in", "out", "payroll", "fees", "tools", "taxes", "draws", "moves", "all"];
  const isDay = (v) => /^\d{4}-\d{2}-\d{2}$/.test(v);
  const isAmt = (v) => /^\$?\s*(\d[\d,]*(?:\.\d+)?|\.\d+)\s*(k)?$/i.test(String(v).trim());
  return {
    what: one("what", (v) => VIEWS.includes(v), "in"),
    when: one("when", (v) => ["this", "last", "l3", "ytd", "all", "custom"].includes(v)
      || /^m:\d{4}-\d{2}$/.test(v), "l3"),
    from: one("from", isDay, ""),
    to: one("to", isDay, ""),
    basis: one("basis", (v) => v === "billed" || v === "paid", "paid"),
    client: many("client"), via: many("via"), cat: many("cat"),
    min: one("min", isAmt, ""), max: one("max", isAmt, ""),
    q: one("q", (v) => v.length <= 200, ""),
    group: one("group", (v) => ["none", "client", "month", "via", "cat"].includes(v), "none"),
    sort: one("sort", (v) => ["dt", "u", "who", "rail", "cat"].includes(v), "dt"),
    dir: p.get("dir") === "asc" ? 1 : -1,
  };
}

/** state → the query string (what and when always written; defaults otherwise left out) */
export function txStateTo(st) {
  const p = new URLSearchParams();
  p.set("view", "tx");
  p.set("what", st.what);
  p.set("when", st.when);
  if (st.when === "custom") {
    if (st.from) p.set("from", st.from);
    if (st.to) p.set("to", st.to);
  }
  if (st.basis === "billed") p.set("basis", "billed");
  st.client.forEach((v) => p.append("client", v));
  st.via.forEach((v) => p.append("via", v));
  st.cat.forEach((v) => p.append("cat", v));
  if (st.min) p.set("min", st.min);
  if (st.max) p.set("max", st.max);
  if (st.q) p.set("q", st.q);
  if (st.group !== "none") p.set("group", st.group);
  if (st.sort !== "dt") p.set("sort", st.sort);
  if (st.dir === 1) p.set("dir", "asc");
  return p.toString();
}

/* ── words ────────────────────────────────────────────────────────────────── */

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
  "September", "October", "November", "December"];
const monthWords = (ym) => {
  const m = /^(\d{4})-(\d{2})$/.exec(String(ym || ""));
  return m ? `${MONTHS[Number(m[2]) - 1]} ${m[1]}` : String(ym || "");
};
const monShort = (ym) => {
  const m = /^(\d{4})-(\d{2})$/.exec(String(ym || ""));
  return m ? MONTHS[Number(m[2]) - 1].slice(0, 3) : String(ym || "");
};
const dayWords = (iso) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ""));
  return m ? `${Number(m[3])} ${MONTHS[Number(m[2]) - 1].slice(0, 3)} ${m[1]}` : String(iso || "");
};
const k$ = (cents) => {
  const n = cents / 100, v = Math.abs(n);
  const s = v >= 1000 ? (v / 1000).toFixed(v >= 100000 ? 0 : 1).replace(/\.0$/, "") + "k" : Math.round(v).toString();
  return (n < 0 ? "−$" : "$") + s;
};
const usd2c = (cents) => fmt.usd2(cents / 100);

function rangeWords(st, rng, thisM) {
  if (st.when === "this") return `This month (${monthWords(thisM)})`;
  if (st.when === "last") return `Last month (${monthWords(monthAdd(thisM, -1))})`;
  if (st.when === "l3") return `Last 3 months (${monShort(rng.lo)} – ${monShort(rng.hi)} ${rng.hi.slice(0, 4)})`;
  if (st.when === "ytd") return `This year (${thisM.slice(0, 4)})`;
  if (st.when === "all") return "All time";
  if (st.when.startsWith("m:")) return monthWords(rng.lo);
  if (rng.lo && rng.hi) return `${dayWords(rng.lo)} – ${dayWords(rng.hi)}`;
  if (rng.lo) return `From ${dayWords(rng.lo)}`;
  if (rng.hi) return `Up to ${dayWords(rng.hi)}`;
  return "All time";
}

function shortDate(iso, thisYear) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ""));
  if (!m) return iso ? String(iso) : "—";
  const base = `${Number(m[3])} ${MONTHS[Number(m[2]) - 1].slice(0, 3)}`;
  return m[1] === thisYear ? base : `${base} ${m[1]}`;
}

/* ── the view ─────────────────────────────────────────────────────────────── */

/**
 * txView(ctx, opts) → node
 *   opts.load()   the full-ledger read (the Money page's cached loader)
 *   opts.thisM    the server's current month (IST), "2026-12"
 *   opts.asOf     the ledger's newest date
 *   opts.whoOf    money.js's counterparty reader, for rows the server did not name
 *   opts.params   the URL's query at render time (a bookmark, a Refresh)
 *   opts.holder   an object that outlives tab switches inside one render
 */
export function txView(ctx, opts) {
  // drawn at once with the shape of what is coming; the ledger read (one
  // request, cached for the page) fills it in
  const wrap = el("div", "mx stack");
  append(wrap, skeleton({ lines: 2, height: 30, widths: ["100%", "100%"] }),
    el("div", { class: "skel", style: { height: "190px", width: "100%" } }),
    skeleton({ lines: 8 }));
  (async () => {
    let res;
    try {
      res = await opts.load();
    } catch (e) {
      clear(wrap).appendChild(el("div", "errstate", "Could not read the ledger: " + String((e && e.message) || e)));
      return;
    }
    clear(wrap);
    if (res.blocked) {
      wrap.appendChild(notice("bad", "The finance doctor turned RED between two reads, so no"
        + " transaction is shown. Refresh the page for what clears it."));
      return;
    }
    buildTx(wrap, ctx, opts, res);
  })();
  return wrap;
}

function buildTx(wrap, ctx, opts, res) {
  const all = prepRows(res.rows || [], opts.whoOf);
  const thisM = opts.thisM || String(opts.asOf || "").slice(0, 7);
  const thisYear = thisM.slice(0, 4);
  const now = new Date();
  const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  const firstDay = all.reduce((m, x) => (x.dt && (!m || x.dt < m) ? x.dt : m), "");

  // THE PARITY CHECK: the unfiltered read, re-summed here in whole cents,
  // against the server's own integer-minor total. If they ever disagree no
  // figure on this view can be trusted, and the view says so before any.
  const cents = all.reduce((s, x) => s + x.c, 0);
  const serverCents = Math.round((Number(res.sum_usd) || 0) * 100);
  if (cents !== serverCents || all.length !== Number(res.count)) {
    wrap.appendChild(notice("bad", `These ${fmt.num(all.length)} rows re-sum to ${usd2c(cents)}; the`
      + ` server's own total is ${fmt.usd2(res.sum_usd)} over ${fmt.num(res.count)} rows. Trust`
      + ` bin/finance-pnl and treat every total below as unverified until they agree.`));
  }

  const holder = opts.holder || {};
  if (!holder.st) holder.st = initialState(opts.params);
  const st = holder.st;
  let sel = null, shown = PAGE;
  const expanded = new Set();               // groups drawn in full
  const openDetails = new Set();            // rows whose detail is open

  /* ── the chips: one click per view ── */
  const viewsBar = el("div", { class: "mx-views", attrs: { role: "group", "aria-label": "What to show" } });
  TX_VIEWS.forEach(([k, label, hint]) => {
    viewsBar.appendChild(el("button", {
      class: "mx-view", type: "button", title: hint,
      attrs: { "aria-pressed": "false", "data-k": k },
      on: { click: () => { st.what = k; st.cat = []; resetPaging(); refresh(); } },
    }, label));
  });

  /* ── the filter bar ── */
  const menus = [];
  const whenM = menuButton("calendar", "When", (m, close) => whenMenu(m, close));
  const whoM = menuButton("users", "Client / payee", (m) => facetMenu(m, "client", "Client or payee",
    "Find a client or payee…"));
  const viaM = menuButton("wallet", "Paid through", (m) => facetMenu(m, "via", "Paid through"));
  const catM = menuButton("filter", "Category", (m) => facetMenu(m, "cat", "Category"));
  const amtM = menuButton(null, "Amount", (m, close) => amountMenu(m, close));
  menus.push(whenM, whoM, viaM, catM, amtM);

  const search = el("input", {
    type: "search", value: st.q,
    placeholder: "Search — or try  client:hermon  via:wise  >1000",
    attrs: { "aria-label": "search transactions; understands client:, via:, cat:, >, <", autocomplete: "off",
      spellcheck: "false" },
  });
  let typing = null;
  search.addEventListener("input", () => {
    clearTimeout(typing);
    typing = setTimeout(() => { st.q = search.value; resetPaging(); refresh(); }, 160);
  });
  const qbox = el("label", "mx-qbox", [icon("search", { size: 14 }), search]);

  const groupSel = el("select", { class: "mx-group", attrs: { "aria-label": "group the rows" } });
  GROUPS.forEach(([k, l]) => groupSel.appendChild(new Option(l, k)));
  groupSel.addEventListener("change", () => { st.group = groupSel.value; expanded.clear(); refresh(); });

  const resetBtn = btn("Reset", () => {
    const keep = st.what;
    Object.assign(st, txStateFrom(new URLSearchParams("")), { what: keep });
    search.value = "";
    resetPaging();
    refresh();
  }, { sm: true, variant: "ghost", icon: "x", aria: "Reset the filters (keeps the view)" });

  // two fixed rows, so nothing jumps between lines as a label grows: what
  // narrows the rows, then the search and how the rows are laid out
  const bar = el("div", "mx-bar", [
    el("div", "mx-bar-row", [whenM.wrap, whoM.wrap, viaM.wrap, catM.wrap, amtM.wrap]),
    el("div", "mx-bar-row", [qbox, groupSel, resetBtn]),
  ]);
  const parsed = el("div", { class: "mx-parsed", attrs: { "aria-live": "polite" } });
  const viewHint = el("div", "mx-viewhint muted small");
  const chartHost = el("div", "mx-chart");
  const totalsHost = el("div", "mx-totals");
  const tableHost = el("div", "mx-tablebox");
  const moreHost = el("div", "mx-more");
  const foot = el("p", "muted small mx-foot");

  append(wrap, viewsBar, viewHint, bar, parsed, chartHost, totalsHost, tableHost, moreHost, foot);

  function resetPaging() { shown = PAGE; expanded.clear(); openDetails.clear(); }

  /* ── one redraw for every change ── */
  function refresh() {
    sel = selectTx(all, st, thisM);
    menus.forEach((mm) => mm.refreshLabel && mm.refreshLabel());
    viewsBar.querySelectorAll(".mx-view").forEach((b) => b.setAttribute("aria-pressed",
      String(b.getAttribute("data-k") === st.what)));
    const v = TX_VIEWS.find(([k]) => k === st.what);
    viewHint.textContent = v ? `${v[1]}: ${v[2]}.` : "";
    groupSel.value = st.group;
    if (search.value !== st.q && document.activeElement !== search) search.value = st.q;
    resetBtn.style.visibility = isDefault() ? "hidden" : "visible";
    drawParsed();
    drawChart();
    drawTotals();
    drawTable();
    drawFoot();
    writeUrl();
  }

  function isDefault() {
    const d = txStateFrom(new URLSearchParams(""));
    return st.when === d.when && st.basis === d.basis && !st.client.length && !st.via.length
      && !st.cat.length && !st.min && !st.max && !st.q && st.group === "none";
  }

  function writeUrl() {
    const qs = txStateTo(st);
    try { history.replaceState(null, "", "#/money?" + qs); } catch (e) { /* ignore */ }
    try { localStorage.setItem(TX_KEY, qs); } catch (e) { /* private mode */ }
  }

  /* ── the menus ── */
  function menuButton(iconName, title, build) {
    const wrapM = el("div", "mx-fb");
    const label = el("span", "mx-fb-l", title);
    const b = el("button", {
      class: "mx-fbtn", type: "button",
      attrs: { "aria-haspopup": "dialog", "aria-expanded": "false" },
    }, [iconName ? icon(iconName, { size: 13 }) : el("span", "mx-dollar", "$"), label,
      icon("chevron-down", { size: 13, class: "mx-caret" })]);
    wrapM.appendChild(b);
    let menu = null;
    const api = { wrap: wrapM, button: b };
    const outside = (e) => { if (!wrapM.contains(e.target)) close(); };
    const onKey = (e) => {
      if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); close(); b.focus(); }
    };
    function close() {
      if (!menu) return;
      menu.remove();
      menu = null;
      b.setAttribute("aria-expanded", "false");
      document.removeEventListener("mousedown", outside, true);
      document.removeEventListener("keydown", onKey, true);
    }
    api.close = close;
    b.addEventListener("click", () => {
      if (menu) { close(); return; }
      menus.forEach((o) => o !== api && o.close && o.close());
      menu = el("div", { class: "mx-menu", attrs: { role: "dialog", "aria-label": title } });
      build(menu, close);
      wrapM.appendChild(menu);
      b.setAttribute("aria-expanded", "true");
      document.addEventListener("mousedown", outside, true);
      document.addEventListener("keydown", onKey, true);
      const first = menu.querySelector("input, button");
      if (first) first.focus();
    });
    api.refreshLabel = () => {
      const [text, set] = labelFor(title);
      label.textContent = text;
      b.classList.toggle("set", !!set);
    };
    return api;
  }

  function labelFor(title) {
    if (title === "When") {
      return [rangeWords(st, sel.rng, thisM) + (st.basis === "billed" ? " · by billed month" : ""),
        st.when !== "l3" || st.basis === "billed"];
    }
    const listLabel = (arr, word) => (arr.length ? `${word}: ${arr.slice(0, 2).join(", ")}`
      + (arr.length > 2 ? ` +${arr.length - 2}` : "") : word);
    if (title === "Client / payee") return [listLabel(st.client, "Client / payee"), st.client.length];
    if (title === "Paid through") return [listLabel(st.via, "Paid through"), st.via.length];
    if (title === "Category") return [listLabel(st.cat, "Category"), st.cat.length];
    if (title === "Amount") {
      const lo = amountOf(st.min), hi = amountOf(st.max);
      if (lo == null && hi == null) return ["Amount", false];
      if (lo != null && hi != null) return [`$${lo.toLocaleString("en-US")} – $${hi.toLocaleString("en-US")}`, true];
      return [lo != null ? `$${lo.toLocaleString("en-US")} or more` : `Up to $${hi.toLocaleString("en-US")}`, true];
    }
    return [title, false];
  }

  function whenMenu(m, close) {
    m.classList.add("wide");                 // two date fields side by side
    const pick = (k) => () => { st.when = k; resetPaging(); refresh(); close(); };
    const item = (k, label) => el("button", {
      class: "mx-mi" + (st.when === k ? " on" : ""), type: "button",
      attrs: { "aria-pressed": String(st.when === k) }, on: { click: pick(k) },
    }, label);
    m.appendChild(el("div", "mx-mh", "Range"));
    WHEN.forEach(([k, l]) => m.appendChild(item(k, l)));
    m.appendChild(el("div", "mx-mh", "One month"));
    const months = el("div", "mx-mgrid");
    for (let i = 0; i < 12; i += 1) {
      const ym = monthAdd(thisM, -i);
      if (firstDay && ym < firstDay.slice(0, 7)) break;
      months.appendChild(item("m:" + ym, `${monShort(ym)} ’${ym.slice(2, 4)}`));
    }
    m.appendChild(months);
    m.appendChild(el("div", "mx-mh", "Custom dates"));
    const f = el("input", { type: "date", value: st.from, attrs: { "aria-label": "from date" } });
    const t = el("input", { type: "date", value: st.to, attrs: { "aria-label": "to date" } });
    const apply = () => {
      st.when = "custom"; st.from = f.value || ""; st.to = t.value || "";
      if (st.from && st.to && st.from > st.to) [st.from, st.to] = [st.to, st.from];
      resetPaging(); refresh(); close();
    };
    m.appendChild(el("div", "mx-mrow", [f, el("span", "muted", "→"), t,
      btn("Apply", apply, { sm: true })]));
    m.appendChild(el("div", "mx-mh", "Count each row in"));
    const basis = (k, label, sub) => el("label", "mx-radio", [
      el("input", { type: "radio", name: "mx-basis", checked: st.basis === k,
        on: { change: () => { st.basis = k; resetPaging(); refresh(); } } }),
      el("span", null, [label, el("small", null, sub)]),
    ]);
    m.appendChild(basis("paid", "the day the money moved", "the bank's date — what landed when"));
    m.appendChild(basis("billed", "the month it was billed",
      "how This month and History count: Upwork work billed in one month and paid the next stays in the first"));
  }

  function facetMenu(m, key, title, placeholder) {
    const counts = new Map();
    const q = sel.q;
    sel.pre.forEach((x) => {
      if (!passTx(x, st, q, key)) return;
      const k = key === "client" ? x.who : key === "via" ? x.rail : x.cat;
      const g = counts.get(k) || { n: 0, c: 0 };
      g.n += 1;
      if (countedTx(x, st.what)) g.c += x.c;
      counts.set(k, g);
    });
    st[key].forEach((k) => { if (!counts.has(k)) counts.set(k, { n: 0, c: 0 }); });
    const items = [...counts.entries()].sort((a, b) =>
      (st[key].includes(b[0]) ? 1 : 0) - (st[key].includes(a[0]) ? 1 : 0)
      || b[1].n - a[1].n || String(a[0]).localeCompare(String(b[0])));
    m.appendChild(el("div", "mx-mh", title));
    let find = null;
    if (placeholder && items.length > 8) {
      find = el("input", { type: "search", placeholder, class: "mx-find",
        attrs: { "aria-label": placeholder } });
      m.appendChild(find);
    }
    const list = el("div", "mx-mlist");
    const draw = () => {
      clear(list);
      const needle = find ? find.value.trim().toLowerCase() : "";
      const hits = items.filter(([k]) => !needle || String(k).toLowerCase().includes(needle));
      hits.slice(0, 200).forEach(([k, g]) => {
        const on = st[key].includes(k);
        list.appendChild(el("label", "mx-check", [
          el("input", { type: "checkbox", checked: on, on: { change: (e) => {
            const set = new Set(st[key]);
            if (e.target.checked) set.add(k); else set.delete(k);
            st[key] = [...set];
            resetPaging();
            refresh();
          } } }),
          el("span", "mx-check-l", k),
          el("span", "mx-check-n", `${g.n} · ${k$(g.c)}`),
        ]));
      });
      if (!hits.length) list.appendChild(el("div", "mx-mnote", "Nothing by that name in this selection."));
      if (hits.length > 200) list.appendChild(el("div", "mx-mnote", `…${hits.length - 200} more — type to narrow.`));
    };
    if (find) find.addEventListener("input", draw);
    draw();
    m.appendChild(list);
    if (!items.length) m.appendChild(el("div", "mx-mnote", "Nothing to pick in this selection."));
    if (st[key].length) {
      m.appendChild(el("div", "mx-mfoot", btn("Clear", () => {
        st[key] = []; resetPaging(); refresh();
        clear(m); facetMenu(m, key, title, placeholder);
      }, { sm: true, variant: "ghost" })));
    }
  }

  function amountMenu(m, close) {
    m.appendChild(el("div", "mx-mh", "Amount, in or out"));
    const lo = el("input", { type: "text", inputMode: "decimal", value: st.min, placeholder: "at least $",
      attrs: { "aria-label": "at least, dollars" } });
    const hi = el("input", { type: "text", inputMode: "decimal", value: st.max, placeholder: "at most $",
      attrs: { "aria-label": "at most, dollars" } });
    const err = el("div", "mx-mnote");
    const apply = () => {
      const a = lo.value.trim(), b = hi.value.trim();
      if ((a && amountOf(a) == null) || (b && amountOf(b) == null)) {
        err.textContent = "Use a number like 1000, 1,000 or 1.5k.";
        return;
      }
      st.min = a; st.max = b;
      resetPaging(); refresh(); close();
    };
    [lo, hi].forEach((i) => i.addEventListener("keydown", (e) => { if (e.key === "Enter") apply(); }));
    m.appendChild(el("div", "mx-amt", [lo, hi]));
    m.appendChild(el("div", "mx-mnote", "Either direction: $1,200 out counts as $1,200."));
    m.appendChild(err);
    m.appendChild(el("div", "mx-mfoot", [
      btn("Clear", () => { st.min = ""; st.max = ""; resetPaging(); refresh(); close(); }, { sm: true, variant: "ghost" }),
      btn("Apply", apply, { sm: true }),
    ]));
  }

  /* ── what the search box understood ── */
  function drawParsed() {
    clear(parsed);
    const toks = sel.q.tokens;
    if (!toks.length) { parsed.style.display = "none"; return; }
    parsed.style.display = "";
    parsed.appendChild(el("span", "muted small", "Searching for"));
    toks.forEach((t) => {
      parsed.appendChild(el("button", {
        class: "mx-tok " + t.kind, type: "button",
        attrs: { "aria-label": `remove ${t.label} from the search`, title: "remove from the search" },
        on: { click: () => {
          const rest = toks.filter((o) => o !== t).map((o) => o.raw).join(" ");
          st.q = rest; search.value = rest; resetPaging(); refresh();
        } },
      }, [t.label, icon("x", { size: 11 })]));
    });
  }

  /* ── the chart ── */
  function drawChart() {
    clear(chartHost);
    const ser = seriesTx(sel.rows, st.what, st.basis, sel.rng, today);
    const pts = ser.points;
    const maxIn = Math.max(0, ...pts.map((p) => p.inC));
    const maxOut = Math.max(0, ...pts.map((p) => -p.outC));
    const unitWord = ser.unit === "day" ? "day" : "month";
    const head = el("div", "mx-chart-head", [
      el("span", "mx-chart-t", ser.unit === "day" ? "By day" : "By month"),
      el("span", "mx-legend", [
        maxIn > 0 ? el("span", null, [el("i", st.what === "moves" ? "sw-mv" : "sw-in"), "in"]) : null,
        maxOut > 0 ? el("span", null, [el("i", st.what === "moves" ? "sw-mv out" : "sw-out"), "out"]) : null,
      ]),
      el("span", "muted small", st.what === "moves"
        ? "money moving between your own accounts"
        : st.what === "all" ? "money between your own accounts is left out" : ""),
      el("span", "mx-chart-hint muted small", `click a ${unitWord} to see only it`),
    ]);
    if (!pts.length || (maxIn === 0 && maxOut === 0)) {
      append(chartHost, head, el("div", "mx-chart-empty muted small",
        sel.rows.length ? "Nothing in this selection is counted in the totals — so there is nothing to chart."
          : "No money moved in this selection."));
      return;
    }
    const both = maxIn > 0 && maxOut > 0;
    const upMax = both || maxIn > 0 ? maxIn : maxOut;       // a one-sided chart stands up
    const downMax = both ? maxOut : 0;
    const share = (v, of) => (of > 0 ? Math.max(v > 0 ? 1.5 : 0, (100 * v) / of) : 0) + "%";
    const plot = el("div", "mx-plot");
    // the zero line sits where the in-half ends; labels that would collide
    // with each other are left out (the bars' tooltips carry every figure)
    const zeroAt = both ? maxIn / (maxIn + maxOut) : 1;
    const roomBelow = 1 - zeroAt >= 0.14;
    const yaxis = el("div", "mx-yaxis", [
      el("span", { class: "mx-y top" }, k$(both || maxIn > 0 ? maxIn : -maxOut)),
      both && roomBelow && zeroAt >= 0.14
        ? el("span", { class: "mx-y zero", style: { top: 100 * zeroAt + "%" } }, "$0") : null,
      el("span", { class: "mx-y bot" }, both && roomBelow ? k$(-maxOut) : "$0"),
    ]);
    const cols = el("div", { class: "mx-cols", style: { gridTemplateColumns: `repeat(${pts.length}, minmax(0, 1fr))` } });
    const labels = el("div", { class: "mx-xlabels", style: { gridTemplateColumns: `repeat(${pts.length}, minmax(0, 1fr))` } });
    // which bars get a label: all of them when they fit; past that, days every
    // fifth, months at the quarters (Jan carries the year) or the half-years
    const labelled = (p, i) => {
      if (pts.length <= 18 || i === 0) return true;
      if (ser.unit === "day") return Number(p.k.slice(8, 10)) % 5 === 0;
      const mm = Number(p.k.slice(5, 7));
      return pts.length <= 40 ? (mm - 1) % 3 === 0 : (mm === 1 || mm === 7);
    };
    pts.forEach((p, i) => {
      const when = ser.unit === "day" ? dayWords(p.k) : monthWords(p.k);
      const tip = `${when}: ${p.n} transaction${p.n === 1 ? "" : "s"}`
        + (p.inC ? ` · in ${usd2c(p.inC)}` : "") + (p.outC ? ` · out ${usd2c(p.outC)}` : "")
        + (p.inC && p.outC ? ` · net ${usd2c(p.inC + p.outC)}` : "")
        + (p.n ? "" : " (nothing moved)") + ` — show only this ${unitWord}`;
      const upV = both || maxIn > 0 ? p.inC : -p.outC;
      const col = el("button", {
        class: "mx-col" + (p.n ? "" : " none") + (!both && maxIn === 0 ? " outonly" : ""),
        type: "button", title: tip, attrs: { "aria-label": tip },
        on: { click: () => {
          if (ser.unit === "day") { st.when = "custom"; st.from = p.k; st.to = p.k; }
          else { st.when = "m:" + p.k; }
          resetPaging(); refresh();
        } },
      }, [
        el("span", { class: "mx-up", style: { flexGrow: String(upMax) } },
          el("i", { class: st.what === "moves" ? "mv" : "", style: { height: share(upV, upMax) } })),
        both ? el("span", "mx-zero") : null,
        both ? el("span", { class: "mx-down", style: { flexGrow: String(downMax) } },
          el("i", { class: st.what === "moves" ? "mv" : "", style: { height: share(-p.outC, downMax) } })) : null,
      ]);
      cols.appendChild(col);
      let lab = "";
      if (labelled(p, i)) {
        if (ser.unit === "day") lab = String(Number(p.k.slice(8, 10)));
        else lab = monShort(p.k) + (i === 0 || p.k.endsWith("-01") ? " ’" + p.k.slice(2, 4) : "");
      }
      labels.appendChild(el("span", null, lab));
    });
    plot.append(yaxis, el("div", "mx-plotarea", [cols, labels]));
    append(chartHost, head, plot);
  }

  /* ── the totals line ── */
  function drawTotals() {
    clear(totalsHost);
    const t = totalsTx(sel.rows, st.what);
    const counted = sel.rows.filter((x) => countedTx(x, st.what));
    const rl = rangeWords(st, sel.rng, thisM);
    const vl = (TX_VIEWS.find(([k]) => k === st.what) || [0, "Everything"])[1];
    const where = `${vl} · ${rl}` + (sel.rows.length !== sel.pre.length ? " · with your filters" : "");
    const fig = (label, value, cls, rows, title) => el("button", {
      class: "mx-fig", type: "button",
      attrs: { "aria-label": `${label} ${value} — show the rows behind it` },
      on: { click: () => drill(rows, title, where) },
    }, [el("span", "mx-fig-l", label), el("b", cls || "", value)]);
    // payroll arrives as one line per month, so a count that includes it is a
    // count of LINES, and says so (the payments behind it are in the title)
    const folded = counted.filter((x) => x.agg);
    const word = folded.length ? (t.n === 1 ? "line" : "lines") : (t.n === 1 ? "transaction" : "transactions");
    const count = el("button", {
      class: "mx-fig", type: "button",
      title: folded.length ? `payroll is ${folded.length} monthly line${folded.length === 1 ? "" : "s"}`
        + ` covering ${fmt.num(folded.reduce((s, x) => s + x.n, 0))} payments` : null,
      attrs: { "aria-label": `${fmt.num(t.n)} ${word} counted — show them` },
      on: { click: () => drill(counted, "Every line in the totals", where) },
    }, [el("b", null, fmt.num(t.n)), el("span", "mx-fig-l", word)]);
    const rule = st.what === "moves"
      ? "These rows are money moving between your own accounts — totalled because you chose this view. None of it is income or a cost."
      : st.what === "all"
        ? (t.moved
          ? `Money moving between your own accounts is left out of these totals: ${fmt.num(t.moved)} such row${t.moved === 1 ? " is" : "s are"} in the list, greyed, and not counted.`
          : "Money moving between your own accounts is left out of these totals — none is in this selection.")
        : "Money moving between your own accounts is never counted here — choose “Between your accounts” to see it.";
    append(totalsHost,
      el("div", "mx-figs", [
        count,
        fig("in", usd2c(t.inC), t.inC > 0 ? "pos" : "", counted.filter((x) => x.c > 0), "What came in"),
        fig("out", usd2c(t.outC), t.outC < 0 ? "neg" : "", counted.filter((x) => x.c < 0), "What went out"),
        fig("net", usd2c(t.netC), t.netC >= 0 ? "" : "neg", counted, "In less out — every row in the totals"),
      ]),
      el("div", "mx-rule", rule),
      btn("Export CSV", exportCsv, { sm: true, icon: "download",
        aria: `Export these ${sel.rows.length} rows as CSV`, class: "mx-export" }),
    );
  }

  function drill(rows, title, where) {
    openDrill({
      title,
      subtitle: (where ? where + " — " : "") + "the exact rows behind this figure, from the reconciled ledger",
      rows,
      total: rows.length,
      columns: [
        { key: "dt", label: "Date", render: (x) => el("span", "muted", shortDate(x.dt, thisYear)) },
        { key: "who", label: "Client / payee" },
        { key: "d", label: "What", render: (x) => el("span", { class: "mx-drill-what", title: x.d }, x.d || "—") },
        { key: "rail", label: "Paid through", cls: "muted" },
        { key: "c", label: "Amount", num: true,
          render: (x) => el("span", x.c >= 0 ? "pos" : "neg", usd2c(x.c)) },
      ],
      amount: (x) => x.c / 100,
      time: (x) => x.dt,
      search: (x) => `${x.who} ${x.d} ${x.rail} ${x.cat}`,
      facets: [
        { label: "client / payee", allLabel: "Everyone", of: (x) => x.who },
        { label: "paid through", allLabel: "Every rail", of: (x) => x.rail },
      ],
      emptyText: "No rows behind this figure — it is a real zero.",
    });
  }

  /* ── the table ── */
  function drawTable() {
    clear(tableHost);
    clear(moreHost);
    const rows = sortTx(sel.rows, st.sort, st.dir);
    if (!rows.length) {
      tableHost.appendChild(emptyState("No transaction matches — a real zero, not a failed read.",
        { icon: "search", detail: `${(TX_VIEWS.find(([k]) => k === st.what) || [0, "Everything"])[1]} · `
          + `${rangeWords(st, sel.rng, thisM)}. Widen the range, clear a filter, or reset.`,
          action: isDefault() ? null : btn("Reset the filters", () => resetBtn.click(), { sm: true }) }));
      return;
    }
    const t = el("table", "mx-table");
    t.appendChild(el("colgroup", null, ["c-date", "c-who", "c-what", "c-via", "c-cat", "c-amt"]
      .map((c) => el("col", c))));
    const hr = el("tr");
    [["dt", "Date", "c-date"], ["who", "Client / payee", "c-who"], [null, "What", "c-what"],
      ["rail", "Paid through", "c-via"], ["cat", "Category", "c-cat"], ["u", "Amount", "c-amt num"]]
      .forEach(([k, label, cls]) => {
        const th = el("th", cls);
        if (!k) { th.textContent = label; hr.appendChild(th); return; }
        const active = st.sort === k;
        const dir = st.dir === 1 ? "ascending" : "descending";
        if (active) th.setAttribute("aria-sort", dir);
        th.appendChild(el("button", {
          class: "mx-sort", type: "button",
          attrs: { "aria-label": active ? `sorted by ${label}, ${dir} — press to reverse` : `sort by ${label}` },
          on: { click: () => {
            if (st.sort === k) st.dir = st.dir === 1 ? -1 : 1;
            else { st.sort = k; st.dir = k === "dt" || k === "u" ? -1 : 1; }
            refresh();
          } },
        }, label + (active ? (st.dir === 1 ? " ▲" : " ▼") : "")));
        hr.appendChild(th);
      });
    t.appendChild(el("thead", null, hr));
    const tb = el("tbody");
    if (st.group === "none") {
      rows.slice(0, shown).forEach((x) => addRow(tb, x));
      if (rows.length > shown) {
        moreHost.append(
          el("span", "muted small", `Showing ${fmt.num(shown)} of ${fmt.num(rows.length)} rows — the totals and the export cover all ${fmt.num(rows.length)}.`),
          btn(`Show ${fmt.num(Math.min(PAGE, rows.length - shown))} more`, () => { shown += PAGE; drawTable(); }, { sm: true }),
        );
      }
    } else {
      const vl = (TX_VIEWS.find(([k]) => k === st.what) || [0, "Everything"])[1];
      const where = `${vl} · ${rangeWords(st, sel.rng, thisM)}`;
      groupTx(rows, st.group, st.what, st.basis).forEach((g) => {
        const label = st.group === "month" ? monthWords(g.key) : g.key;
        const split = g.inC && g.outC ? ` · in ${usd2c(g.inC)} · out ${usd2c(g.outC)}` : "";
        const inTotals = g.rows.filter((x) => countedTx(x, st.what));
        tb.appendChild(el("tr", "mx-ghead", [
          el("td", { attrs: { colspan: "5" } }, el("button", {
            class: "mx-glabel", type: "button",
            attrs: { "aria-label": `${label}: ${g.n} rows — show them in the side panel` },
            on: { click: () => drill(inTotals.length ? inTotals : g.rows, label, where) },
          }, [el("b", null, label), el("span", "muted", ` · ${fmt.num(g.n)} row${g.n === 1 ? "" : "s"}${split}`)])),
          el("td", "c-amt num " + (g.counted ? (g.netC >= 0 ? "" : "neg") : "muted"),
            g.counted ? usd2c(g.netC) : "not totalled"),
        ]));
        const cap = expanded.has(g.key) ? g.rows.length : GROUP_CAP;
        g.rows.slice(0, cap).forEach((x) => addRow(tb, x));
        if (g.rows.length > cap) {
          tb.appendChild(el("tr", "mx-gmore", el("td", { attrs: { colspan: "6" } },
            el("button", { class: "linktext", type: "button",
              on: { click: () => { expanded.add(g.key); drawTable(); } } },
            `Show all ${fmt.num(g.rows.length)} in ${label}`))));
        }
      });
    }
    t.appendChild(tb);
    tableHost.appendChild(t);
  }

  function addRow(tb, x) {
    const counted = countedTx(x, st.what);
    const whatBtn = el("button", {
      class: "mx-what", type: "button",
      attrs: { "aria-expanded": "false", title: x.d || "" },
    }, x.d || "—");
    const tr = el("tr", {
      class: "mx-row" + (counted ? "" : " mv") + (x.agg ? " agg" : ""),
    }, [
      el("td", "c-date muted", shortDate(x.dt, thisYear)),
      el("td", { class: "c-who" + (x.named ? " named" : ""), title: x.who }, x.who),
      el("td", "c-what", whatBtn),
      el("td", { class: "c-via", title: x.agg ? x.s : `${x.rail} — read by the ${x.s} system` }, x.rail),
      el("td", { class: "c-cat", title: x.cat }, chip(x.cat, x.b)),
      el("td", {
        class: "c-amt num " + (counted ? (x.c >= 0 ? "pos" : "neg") : "mvamt"),
        title: counted ? "" : "money moving between your own accounts — not in the totals",
      }, usd2c(x.c)),
    ]);
    tr.addEventListener("click", (e) => {
      if (e.target.closest("a")) return;
      toggleDetail(tr, x, whatBtn);
    });
    tb.appendChild(tr);
    if (openDetails.has(x.i)) toggleDetail(tr, x, whatBtn);
  }

  function toggleDetail(tr, x, whatBtn) {
    const next = tr.nextElementSibling;
    if (next && next.classList.contains("mx-detail")) {
      next.remove();
      tr.classList.remove("open");
      whatBtn.setAttribute("aria-expanded", "false");
      openDetails.delete(x.i);
      return;
    }
    tr.after(el("tr", "mx-detail", el("td", { attrs: { colspan: "6" } }, detailOf(x))));
    tr.classList.add("open");
    whatBtn.setAttribute("aria-expanded", "true");
    openDetails.add(x.i);
  }

  function detailOf(x) {
    const month = st.basis === "billed" ? x.bm : x.mo;
    const fact = (k, v) => [el("dt", null, k), el("dd", null, v)];
    const notes = [];
    if (x.agg) {
      notes.push(`${x.n} payment${x.n === 1 ? "" : "s"} to the team in ${monthWords(x.mo)}, shown as one line.`
        + " Individual pay is kept off business pages — it is in Payroll.");
    }
    if (x.redacted) {
      notes.push("The bank's line names the salary payment this sweep covered; the name is left off here"
        + " (individual pay stays in Payroll).");
    }
    if (x.mv) {
      notes.push("Money moving between your own accounts — a payout reaching the bank, savings moving to or"
        + " from a fixed deposit, the card bill. The sale was counted once, when the client paid;"
        + " this is never income or a cost.");
    }
    if (x.b === "uncategorized") notes.push("Not given a P&L bucket yet, so it is in no revenue or cost figure.");
    return el("div", "mx-dwrap", [
      el("div", "mx-dmain", [
        el("div", "mx-damt " + (x.c >= 0 ? "pos" : "neg"), usd2c(x.c)),
        el("div", "mx-ddesc", x.d || "—"),
        ...notes.map((n) => el("div", "mx-dnote", n)),
      ]),
      el("dl", "mx-dfacts", [
        ...fact(x.agg ? "Last paid" : "Date", dayWords(x.dt)),
        ...fact("Counted in", monthWords(x.bm) + (x.bm !== x.mo ? ` — billed then; the money moved in ${monthWords(x.mo)}` : "")),
        ...fact("Client / payee", x.who + (x.named ? " — the ledger's own client match"
          : x.agg || x.mv ? "" : " — read from the transaction's line")),
        ...fact("Paid through", x.rail + (x.agg ? "" : ` — read by the ${x.s} system`)),
        ...fact("Category", `${x.cat} (ledger bucket: ${x.b})`),
        x.t && !x.agg ? fact("Type", x.t) : null,
      ]),
      el("div", "mx-dacts", [
        x.agg || x.mv ? null : btn(`Only ${x.who}`, () => { st.client = [x.who]; resetPaging(); refresh(); },
          { sm: true, icon: "users" }),
        btn(`Only ${monthWords(month)}`, () => { st.when = "m:" + month; resetPaging(); refresh(); },
          { sm: true, icon: "calendar" }),
        btn("Copy", (e) => copyText(`${x.dt}  ${x.who}  ${x.d}  ${x.rail}  ${x.cat}  ${usd2c(x.c)}`,
          e.currentTarget), { sm: true, icon: "copy", aria: "copy this transaction" }),
      ]),
    ]);
  }

  function drawFoot() {
    const folded = sel.rows.some((x) => x.agg);
    foot.textContent = `Every reconciled row of the ledger (${fmt.num(all.length)}, from ${dayWords(firstDay)}`
      + ` to ${dayWords(opts.asOf || "")}), read once and filtered here; totals are summed in whole cents and`
      + ` the full read re-sums to the server's own total. Dates are ${st.basis === "billed"
        ? "the month each row was billed — as This month and History count them"
        : "the day the money moved"}.`
      + (folded ? " Payroll is one line per month — individual pay stays in Payroll." : "")
      + " Click any row for its full detail; click a total for the rows behind it.";
  }

  function exportCsv() {
    const rows = sortTx(sel.rows, st.sort, st.dir);
    const text = "\uFEFF" + csvTx(rows, st.what);
    const rng = sel.rng;
    const span = rng.lo || rng.hi ? `${rng.lo || "start"}_to_${rng.hi || "now"}` : "all-time";
    const name = `etherwise-${st.what}-${span}.csv`;
    const url = URL.createObjectURL(new Blob([text], { type: "text/csv;charset=utf-8" }));
    const a = el("a", { href: url, download: name, style: { display: "none" } });
    wrap.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
    toast(`Exported ${fmt.num(rows.length)} rows — ${name}`);
  }

  refresh();
}

/** the URL wins; a bare #/money?view=tx picks up where he left off */
function initialState(params) {
  if (params && params.get("what")) return txStateFrom(params);
  try {
    const saved = localStorage.getItem(TX_KEY);
    if (saved) return txStateFrom(new URLSearchParams(saved));
  } catch (e) { /* private mode */ }
  return txStateFrom(new URLSearchParams(""));
}

/** a state for a link from elsewhere on the page ("see it in Transactions") */
export function txLink(partial) {
  const st = Object.assign(txStateFrom(new URLSearchParams("")), partial || {});
  return "#/money?" + txStateTo(st);
}
