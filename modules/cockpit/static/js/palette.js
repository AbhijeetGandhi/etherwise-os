// ═══════════════════════════════════════════════════════════════════════════
// palette.js — ⌘K: jump to any page, client, invoice, transaction or person,
// and ask the knowledge base (the cockpit redesign §2, phase 4 — 2026-12-05).
//
// WHAT IT IS
//   ⌘K (Ctrl+K off a Mac) anywhere, or the "Search or jump" pill in the top
//   bar, opens one box. Type, and the answers come back grouped — Pages &
//   views · Clients · Invoices · Transactions · People · Knowledge — each row
//   saying what it is and where it goes. ↑/↓ move, ↵ opens, esc closes, and
//   the mouse does the same. An empty box lists recent jumps and every page.
//
// WHERE THE ANSWERS COME FROM
//   Pages and views are STATIC, here: the sections are app.js SECTIONS
//   (passed in, so a renamed tab is renamed here too) and their views are
//   PAGE_INFO below — every view id is one its section file really mounts,
//   with the label its tab shows (tests/test_search.py holds each one against
//   the file). Everything else is GET /api/search (modules/cockpit/search.py):
//   read-only, no model call, nothing sent.
//
// ASKING COSTS MONEY; SEARCHING DOES NOT
//   "Ask the knowledge base…" is the last row for any query. It never asks
//   from here: it hands the question to the Knowledge tab (takeAskHandoff) and
//   opens it, and that tab runs the one ask flow there is (POST /api/ask →
//   bin/kb-ask, out of process). The hand-off is ONE-SHOT and IN MEMORY —
//   never a URL — so a Refresh, a Back or a bookmark can never ask (and bill)
//   twice. And the Ask row is never picked FOR him: ↵ on a fresh query opens
//   the best result; Ask runs only when he moves onto it, clicks it, or
//   presses ⌘↵.
//
// THE CONTRACT WITH THE SHELL
//   app.js owns the key that opens this and the router; this file owns the
//   overlay. It imports only ui.js — never app.js: knowledge.js imports this
//   file, and a cycle through the shell is how a module ends up half-loaded.
//   The exported functions with no DOM in them are pure and are driven under
//   node by tests/test_search.py (lifted by their column-0 closing brace, the
//   house style) — keep them free of imports and module constants.
// ═══════════════════════════════════════════════════════════════════════════

"use strict";

import { el, append, clear, icon, fmt } from "./ui.js";

const RECENT_KEY = "ew_cockpit_palette_recent";
const PAGE_CAP = 6;            // pages listed for a typed query (an empty box lists them all)
const SERVER_MIN = 2;          // search.MIN_LEN: one letter is answered by the pages alone
const ASK_MIN = 3;             // a question is more than a letter or two
const DEBOUNCE_MS = 140;       // one request per pause in the typing, not one per key
const HANDOFF_TTL_MS = 20000;  // an ask not picked up by Knowledge within this is dropped

/*
 * Per section (app.js SECTIONS ids): what the page is for, words he might type
 * for it, and its views — [view id, the tab's own label, what it shows, more
 * words]. A view id here MUST be one the section mounts (subtabs / its own
 * tab bar), or the jump lands on whatever view was open last. `deep` entries
 * are links into one view with its own filters (Money › Transactions' views):
 * [label, query, what it shows, words]; they appear only when typed for.
 *
 * Sales (pipeline) is being rebuilt in parallel (phase 3a); its five view ids
 * are fixed by the lead and are checked against the section at integration.
 */
export const PAGE_INFO = {
  home: { hint: "Are we winning? The month so far, owed, cash and the weekly scorecard",
    words: "dashboard overview scoreboard scorecard target pace progress month" },
  work: { hint: "What needs you — Triage, This week, Waiting, Later",
    words: "board tasks todo triage cards promises waiting" },
  clients: { hint: "How is each account doing?", words: "accounts portfolio customers health",
    views: [
      ["portfolio", "Portfolio", "every account — Paying now, New, Watch — with the reasons", "health act watch paying"],
      ["ledger", "All clients (ledger)", "every payer the ledger knows, with what they paid", "revenue payers list"],
    ] },
  pipeline: { hint: "Where's the next client?", words: "sales leads deals proposals channels pipeline",
    views: [
      ["overview", "Overview", "every channel side by side", "channels funnel"],
      ["upwork", "Upwork", "proposals, replies and hires on Upwork", "proposals replies hires"],
      ["linkedin", "LinkedIn", "comments, posts and buyer conversations", "comments posts buyers"],
      ["deals", "Leads & deals", "every lead and deal, moving on evidence", "leads deals board"],
      ["winback", "Win-back", "past clients worth a note", "past clients reactivation"],
      // Lab — the old Pipeline views, one level down, ids and tab labels
      // unchanged (lifecycle.js); "lab" in the words finds all seven
      ["flow", "Flow", "Lab: job → proposal → reply → hire → paying, as a funnel", "lab funnel flow agents engine"],
      ["scanner", "Scanner", "Lab: what the job scanner found, per day", "lab scanner jobs hot scored"],
      ["proposals", "Proposals", "Lab: every proposal, opened, answered or not", "lab proposals research letters"],
      ["talks", "Conversations", "Lab: every proposal conversation, counted", "lab conversations rooms replies talks"],
      ["after", "After the hire", "Lab: where each hired client is now", "lab after hire paying contracts"],
      ["leads", "Lead list", "Lab: the old lead list, row by row", "lab lead list inbound"],
      ["tests", "Tests", "Lab: the proposal tests and how they're going", "lab tests experiments ab"],
    ] },
  money: { hint: "Where's the money?", words: "finance cash revenue income costs",
    views: [
      ["month", "This month", "in, out, left after costs and draws — for any month", "revenue costs profit"],
      ["owed", "Owed to you", "invoices sent and not paid, money on its way", "invoices unpaid late overdue receivables paypal razorpay milestones"],
      ["tx", "Transactions", "every payment in and out, with filters", "payments ledger spend income search"],
      ["cash", "Cash", "what is in the bank now", "bank balance wise idfc"],
      ["history", "History", "month by month", "months trend"],
      ["statements", "Statements", "upload a bank or card statement", "upload import csv pdf card"],
    ],
    deep: [
      ["Transactions › Money in", "view=tx&what=in", "what clients paid you, less refunds", "income revenue received"],
      ["Transactions › Money out", "view=tx&what=out", "fees, taxes, payroll and tools", "costs spend expenses"],
      ["Transactions › Payroll", "view=tx&what=payroll", "one line per month — individual pay stays in Payroll", "salaries salary team"],
      ["Transactions › Platform fees", "view=tx&what=fees", "Upwork, Wise, PayPal and Globaltize's cut", "fees commission"],
      ["Transactions › Tools & costs", "view=tx&what=tools", "software, card spends and services", "software subscriptions card"],
      ["Transactions › Taxes", "view=tx&what=taxes", "withheld at source", "tax tds withholding"],
      ["Transactions › Owner draws", "view=tx&what=draws", "what you took out", "draws owner"],
      ["Transactions › Between your accounts", "view=tx&what=moves", "Wise → bank, savings ↔ deposit, the card bill", "transfers moves sweep"],
    ] },
  team: { hint: "Who's doing what?", words: "people team hires hours onboarding" },
  week: { hint: "How did the week go?", words: "weekly review scorecard" },
  upwork: { hint: "The Upwork channel, end to end", words: "proposals jobs inbox drafts connects",
    views: [
      ["inbox", "Inbox", "rooms waiting on you, with the drafts", "messages rooms replies"],
      ["jobs", "Jobs", "the scanner's hot jobs and their drafts", "drafts scanner hot"],
    ] },
  linkedin: { hint: "Comments, posts and buyer conversations", words: "comments posts buyers" },
  reports: { hint: "What goes to each client every week", words: "eow weekly report hours sprint pdf",
    views: [
      ["eow", "Weekly report", "the branded weekly client report, as a PDF", "eow pdf"],
      ["hours", "Hours", "hours per client and period, and the logging gaps", "time tracking ops"],
    ] },
  knowledge: { hint: "The cited client memory", words: "kb facts dossiers librarian calls",
    views: [
      ["ask", "Ask", "ask the librarian (uses AI credit) or search the facts (free)", "question search facts"],
      ["dossiers", "Dossiers", "one per client, every cited fact", "dossier"],
    ] },
  activity: { hint: "Is everything running?", words: "systems health jobs runs launchd rails watchers",
    views: [
      ["systems", "Systems", "every system, grouped by where its data comes from", "health watchers rails"],
      ["today", "Run log", "every run, day by day", "runs log jobs"],
      ["spend", "AI spend", "what the model calls cost", "cost claude usage"],
      ["oldhealth", "Health (old list)", "the old health table", "health"],
      ["jobs", "All jobs (old list)", "every scheduled job", "launchd jobs"],
    ] },
  review: { hint: "Things that need a name", words: "mapping queue unattributed threads",
    views: [
      ["decide", "To decide", "recordings, mail and threads waiting for a client", "queue"],
      ["decided", "Decided", "what you already placed", "placed"],
      ["dismissed", "Dismissed", "threads you set aside", "dismissed"],
    ] },
  today: { hint: "The old Today list — kept until you say remove it", words: "old promises cards" },
};

/* ── pure helpers (no DOM, no imports, no module constants — node drives them) ── */

/** lower case, accents off, one space — the registry's norm(), so both halves fold alike */
export function fold(s) {
  return String(s == null ? "" : s).normalize("NFKD").replace(/[̀-ͯ]/g, "")
    .replace(/\s+/g, " ").trim().toLowerCase();
}

/** the words of a query: outer quotes and a leading # dropped, at most eight */
export function tokensOf(q) {
  return fold(q).split(" ")
    .map((t) => t.replace(/^["'“”‘’]+|["'“”‘’]+$/g, "").replace(/^#+/, ""))
    .filter(Boolean).slice(0, 8);
}

/**
 * How well a NAME matches a query — search.py's _tier, so pages rank the way
 * the server ranks clients: 0 exactly · 1 starts with it · 2 every word typed
 * starts one of its words · 3 every word typed is inside it · null no match.
 */
export function tierOf(name, q) {
  const n = fold(name), nq = fold(q);
  if (!n || !nq) return null;
  if (n === nq) return 0;
  if (n.startsWith(nq)) return 1;
  const toks = tokensOf(q);
  const words = n.split(/[^0-9a-z]+/).filter(Boolean);
  const parts = [];
  toks.forEach((t) => t.split(/[^0-9a-z]+/).filter(Boolean).forEach((p) => parts.push(p)));
  if (parts.length && parts.every((p) => words.some((w) => w.startsWith(p)))) return 2;
  if (toks.length && toks.every((t) => n.includes(t))) return 3;
  return null;
}

/** every page and view, in sidebar order: {key, title, label, section, group, icon, sub, words, href, searchOnly?} */
export function buildPages(sections, info) {
  const out = [];
  (sections || []).forEach((s) => {
    const meta = (info || {})[s.id] || {};
    const base = { section: s.label, group: s.group || "", icon: s.icon || "arrow-up-right" };
    out.push(Object.assign({ key: s.id, title: s.label, label: s.label, sub: meta.hint || "",
      words: meta.words || "", href: "#/" + s.id }, base));
    (meta.views || []).forEach((v) => out.push(Object.assign({
      key: s.id + ":" + v[0], title: s.label + " › " + v[1], label: v[1], sub: v[2] || "",
      words: v[3] || "", href: "#/" + s.id + "?view=" + v[0] }, base)));
    (meta.deep || []).forEach((v) => out.push(Object.assign({
      key: s.id + ":" + v[1], title: s.label + " › " + v[0], label: v[0].split(" › ").pop(),
      sub: v[2] || "", words: v[3] || "", href: "#/" + s.id + "?" + v[1], searchOnly: true }, base)));
  });
  return out;
}

/** the pages a query asks for, best first; an empty query lists every page (deep links stay hidden) */
export function rankPages(pages, q) {
  const nq = fold(q);
  if (!nq) return (pages || []).filter((p) => !p.searchOnly);
  const toks = tokensOf(q);
  const scored = [];
  (pages || []).forEach((p, i) => {
    let best = null;
    [[p.label, 0], [p.title, 0], [p.section, 0.2]].forEach(([text, pen]) => {
      const t = tierOf(text, q);
      if (t != null && (best == null || t + pen < best)) best = t + pen;
    });
    if (best == null && toks.length) {
      const hay = fold([p.title, p.sub, p.words].join(" "));
      const words = hay.split(/[^0-9a-z]+/).filter(Boolean);
      if (toks.every((t) => words.some((w) => w.startsWith(t)))) best = 4;
      else if (toks.every((t) => hay.includes(t))) best = 5;
    }
    if (best != null) scored.push([best + (p.searchOnly ? 0.3 : 0), i, p]);
  });
  scored.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  return scored.map((x) => x[2]);
}

/** a title cut into [text, isMatch] runs, for the bold on what was typed (words of 2+ letters) */
export function highlight(text, q) {
  const s = String(text == null ? "" : text);
  const low = s.toLowerCase();
  const toks = tokensOf(q).filter((t) => t.length >= 2);
  if (!toks.length || low.length !== s.length) return [[s, false]];
  const on = new Array(s.length).fill(false);
  toks.forEach((t) => {
    let i = low.indexOf(t);
    while (i >= 0) {
      for (let k = i; k < i + t.length; k++) on[k] = true;
      i = low.indexOf(t, i + t.length);
    }
  });
  const out = [];
  let run = "", flag = on[0];
  for (let i = 0; i < s.length; i++) {
    if (on[i] !== flag) {
      if (run) out.push([run, flag]);
      run = "";
      flag = on[i];
    }
    run += s[i];
  }
  if (run) out.push([run, flag]);
  return out;
}

/**
 * Recent jumps as read back from localStorage — which is input, not truth: a
 * link must be a cockpit hash for a section that exists ("#/money?view=owed"),
 * nothing else (no javascript:, no other origin); junk is dropped, not mended.
 */
export function sanitizeRecent(list, ids, max) {
  if (!Array.isArray(list)) return [];
  const ok = new Set(ids || []);
  const seen = new Set();
  const out = [];
  list.forEach((x) => {
    if (!x || typeof x !== "object" || typeof x.title !== "string" || !x.title.trim()) return;
    const href = String(x.href || "");
    const m = /^#\/([a-z]+)(\?[^#\s]*)?$/.exec(href);
    if (!m || !ok.has(m[1]) || seen.has(href)) return;
    seen.add(href);
    out.push({
      kind: /^[a-z]{1,20}$/.test(x.kind || "") ? x.kind : "page",
      title: x.title.slice(0, 160), where: String(x.where || "").slice(0, 80),
      icon: /^[a-z-]{1,24}$/.test(x.icon || "") ? x.icon : "clock",
      href, at: Number.isFinite(x.at) ? x.at : null,
    });
  });
  return out.slice(0, max || 6);
}

/** the newest jump first, once per link */
export function pushRecent(list, item, max) {
  const href = item && item.href;
  return [item].concat((list || []).filter((x) => x && x.href !== href)).slice(0, max || 6);
}

/** ⌘K on a Mac, Ctrl+K elsewhere. Ctrl+K on a Mac is the text fields' own kill-line, so it is left alone. */
export function isCmdK(e, mac) {
  if (!e || e.altKey || e.shiftKey) return false;
  if (mac ? !(e.metaKey && !e.ctrlKey) : !(e.ctrlKey && !e.metaKey)) return false;
  return String(e.key || "").toLowerCase() === "k" || e.code === "KeyK";
}

/* ── the overlay ──────────────────────────────────────────────────────────── */

let cfg = null;          // { sections, api, jump, mac }
let PAGES = [];
let S = null;            // the open palette; null when closed
let pendingAsk = null;   // { question, at } — the one-shot hand-off to Knowledge

const ICON = { client: "users", invoice: "file-text", transaction: "wallet", person: "user",
  fact: "book-open", more: "search", gate: "alert-triangle", ask: "message-square" };

export function isMac() {
  try { return /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || ""); } catch (e) { return false; }
}

/** app.js calls this once: the sections, its GET, and its router's jump(href) */
export function initPalette(opts) {
  cfg = Object.assign({ mac: isMac() }, opts || {});
  PAGES = buildPages(cfg.sections || [], PAGE_INFO);
}

export function isPaletteOpen() { return !!S; }

/**
 * The question "Ask the knowledge base…" left for the Knowledge tab — handed
 * over once and forgotten, so nothing can ask with it a second time.
 */
export function takeAskHandoff() {
  const p = pendingAsk;
  pendingAsk = null;
  if (!p || Date.now() - p.at > HANDOFF_TTL_MS) return null;
  return p.question;
}

export function openPalette() {
  if (!cfg) return;
  if (S) { S.input.focus(); S.input.select(); return; }
  const active = document.activeElement;
  const opener = active instanceof HTMLElement && active !== document.body ? active : null;

  const input = el("input", {
    class: "pal-input", type: "text", autocomplete: "off", spellcheck: false,
    placeholder: "Search clients, invoices, money, people, the knowledge base — or jump to a page",
    attrs: {
      role: "combobox", "aria-expanded": "true", "aria-controls": "pal-list",
      "aria-autocomplete": "list", "aria-label": "Search or jump", "aria-describedby": "pal-keys",
      autocapitalize: "off", autocorrect: "off",
    },
  });
  const closeBtn = el("button", {
    class: "pal-esc", type: "button",
    attrs: { "aria-label": "Close (esc)", title: "Close (esc)" },
    on: { click: () => closePalette() },
  }, "esc");
  const list = el("div", { class: "pal-list", id: "pal-list", attrs: { role: "listbox", "aria-label": "Results" } });
  const live = el("div", { class: "sr-only", attrs: { role: "status", "aria-live": "polite" } });
  const panel = el("div", {
    class: "pal", attrs: { role: "dialog", "aria-modal": "true", "aria-label": "Search or jump" },
  }, [
    el("div", "pal-head", [icon("search", { size: 16, class: "pal-head-ico" }), input, closeBtn]),
    list,
    el("div", { class: "pal-foot", id: "pal-keys" }, [
      el("span", null, [el("kbd", null, "↑"), el("kbd", null, "↓"), " move"]),
      el("span", null, [el("kbd", null, "↵"), " open"]),
      el("span", null, [el("kbd", null, cfg.mac ? "⌘↵" : "Ctrl ↵"), " ask the knowledge base"]),
      el("span", null, [el("kbd", null, "esc"), " close"]),
      el("span", "pal-foot-note", "Search is free · Ask uses AI credit"),
    ]),
    live,
  ]);
  const backdrop = el("div", {
    class: "pal-backdrop", attrs: { "aria-hidden": "true" },
    on: { mousedown: (e) => { e.preventDefault(); closePalette(); } },
  });

  S = {
    opener, input, list, live, panel, backdrop, q: "", items: [], sel: -1, selKey: null,
    chosen: false, server: { status: "idle", q: "", groups: [] }, seq: 0, timer: 0,
    pendingEnter: false,
  };
  input.addEventListener("input", update);
  panel.addEventListener("keydown", onPanelKey);
  window.addEventListener("keydown", onWindowKey, true);
  document.addEventListener("focusin", onFocusIn, true);
  document.body.append(backdrop, panel);
  requestAnimationFrame(() => {
    if (S && S.panel === panel) { panel.classList.add("show"); backdrop.classList.add("show"); }
  });
  input.focus();
  update();
  // the server keeps the ledger read warm for a minute; this makes the first
  // keystroke cheap. A locked browser answers 401 — pages still work.
  cfg.api("/api/search?q=").catch(() => null);
}

export function togglePalette() { if (S) closePalette(); else openPalette(); }

/** close; focus goes back to whatever opened it unless a jump is taking over the page */
export function closePalette(opts) {
  if (!S) return;
  const s = S;
  S = null;
  clearTimeout(s.timer);
  window.removeEventListener("keydown", onWindowKey, true);
  document.removeEventListener("focusin", onFocusIn, true);
  s.panel.remove();
  s.backdrop.remove();
  const restore = !opts || opts.restoreFocus !== false;
  if (restore && s.opener && document.contains(s.opener)) {
    try { s.opener.focus(); } catch (e) { /* ignore */ }
  }
}

/* ── keys and focus ── */

// Capture phase on WINDOW, ahead of every other listener: the Money explorer's
// open menus take Escape on document capture, and the drill panel takes it on
// document — esc here closes the palette and nothing underneath it.
function onWindowKey(e) {
  if (!S) return;
  if (e.key === "Escape" || isCmdK(e, cfg.mac)) {
    e.preventDefault();
    e.stopPropagation();
    closePalette();
  }
}

function onPanelKey(e) {
  if (!S) return;
  if (e.key === "Tab") { trapTab(e); return; }
  if (e.target !== S.input) return;            // the esc button keeps its own keys
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    e.stopPropagation();
    move(e.key === "ArrowDown" ? 1 : -1, false);
  } else if (e.key === "PageDown" || e.key === "PageUp") {
    e.preventDefault();
    move(e.key === "PageDown" ? 5 : -5, true);
  } else if (e.key === "Enter") {
    if (e.isComposing || e.keyCode === 229) return;   // an IME is still composing
    e.preventDefault();
    e.stopPropagation();
    if (e.metaKey || e.ctrlKey) askNow();
    else enter();
  }
}

// focus stays inside while it is open: Tab cycles the box and its close button
function trapTab(e) {
  const f = [...S.panel.querySelectorAll("input, button")].filter((x) => !x.disabled);
  if (!f.length) return;
  e.preventDefault();
  const i = f.indexOf(document.activeElement);
  const next = e.shiftKey ? (i <= 0 ? f.length - 1 : i - 1) : (i < 0 || i === f.length - 1 ? 0 : i + 1);
  f[next].focus();
}

// …and if anything behind it grabs focus (a section re-rendering, the unlock
// box), the typing comes back to the palette
function onFocusIn(e) {
  if (S && !S.panel.contains(e.target)) S.input.focus();
}

/* ── the query ── */

function update() {
  if (!S) return;
  S.q = S.input.value;
  S.chosen = false;
  S.selKey = null;
  S.pendingEnter = false;
  clearTimeout(S.timer);
  const q = S.q.trim();
  const nq = fold(q);
  if (nq.length >= SERVER_MIN) {
    // the previous answer stays on screen, dimmed, until this one lands: a
    // list that blanks on every key is harder to read than one a beat behind
    const keep = S.server.groups.length ? S.server.groups : [];
    S.server = { status: "loading", q: nq, groups: keep, stale: keep.length > 0 };
    S.timer = setTimeout(() => fetchResults(q, nq), DEBOUNCE_MS);
  } else {
    S.server = { status: "idle", q: "", groups: [] };
  }
  draw();
}

async function fetchResults(q, nq) {
  if (!S) return;
  const seq = ++S.seq;
  let res = null, err = null;
  try { res = await cfg.api("/api/search?q=" + encodeURIComponent(q)); } catch (e) { err = e; }
  if (!S || seq !== S.seq || fold(S.q.trim()) !== nq) return;   // a newer query owns the list
  S.server = err
    ? { status: err.unauthorized ? "locked" : "error", q: nq, groups: [], error: String((err && err.message) || err) }
    : { status: "done", q: nq, groups: (res && res.groups) || [], doctor: res && res.doctor };
  draw();
  announce();
  if (S.pendingEnter) { S.pendingEnter = false; enter(); }
}

/* ── drawing ── */

function draw() {
  const q = S.q.trim();
  const nq = fold(q);
  const items = [];
  const nodes = [];

  const add = (it, stale) => {
    const i = items.length;
    it.stale = !!stale;
    items.push(it);
    return optionNode(it, i);
  };
  const group = (id, label, rows, opts) => {
    const o = opts || {};
    const hid = "pal-g-" + id;
    nodes.push(el("div", {
      class: "pal-group" + (o.stale ? " is-stale" : ""),
      attrs: { role: "group", "aria-labelledby": hid },
    }, [
      el("div", { class: "pal-ghead", id: hid }, [el("span", null, label),
        o.count ? el("span", "pal-gcount", o.count) : null]),
      o.note ? el("div", "pal-note" + (o.tone ? " " + o.tone : ""), o.note) : null,
      rows.map((it) => add(it, o.stale)),
    ]));
  };

  if (!nq) {
    const recent = loadRecent();
    if (recent.length) {
      group("recent", "Recent", recent.map((r) => ({
        kind: r.kind, title: r.title, where: r.where, icon: r.icon, href: r.href, recent: true,
        sub: r.at ? "opened " + fmt.relative(new Date(r.at).toISOString()) : "opened before",
        key: "r:" + r.href,
      })));
    }
    group("pages", "Pages & views", PAGES.filter((p) => !p.searchOnly).map(pageItem));
  } else {
    const pages = rankPages(PAGES, q);
    if (pages.length) {
      group("pages", "Pages & views", pages.slice(0, PAGE_CAP).map(pageItem),
        { count: pages.length > PAGE_CAP ? `best ${PAGE_CAP} of ${pages.length}` : "" });
    }
    const sv = S.server;
    if (sv.status === "locked") {
      nodes.push(el("div", "pal-note warn", "This browser is locked, so only pages are searched here —"
        + " unlock the cockpit to search clients, money, people and the knowledge base."));
    } else if (sv.status === "error") {
      nodes.push(el("div", "pal-note bad", `The search could not reach the server (${sv.error}).`
        + " Nothing was changed; pages above still work."));
    }
    const stale = sv.status === "loading";
    sv.groups.forEach((g) => {
      const rows = (g.items || []).map((x, k) => Object.assign({}, x, {
        key: g.id + ":" + k + ":" + x.title + "|" + x.href, icon: ICON[x.kind] || "arrow-up-right",
      }));
      if (g.more) rows.push(Object.assign({}, g.more, { key: g.id + ":more", icon: ICON.more }));
      const shown = (g.items || []).length;
      const count = g.total != null && g.total > shown
        ? `best ${shown} of ${g.total}${g.capped ? "+" : ""}`
        : (g.capped ? `${shown} of ${g.total}+` : "");
      group(g.id, g.label || g.id, rows, {
        stale, count,
        note: g.error ? `${g.label || g.id} could not be searched: ${g.error}` : null,
        tone: g.error ? "bad" : "",
      });
    });
    if (sv.status === "loading") {
      nodes.push(el("div", { class: "pal-status", attrs: { "aria-hidden": "true" } }, [
        el("span", "skel pal-skel"),
        "Searching clients, invoices, money, people and the knowledge base…",
      ]));
    } else if (sv.status === "done" && !pages.length && !sv.groups.length) {
      nodes.push(el("div", "pal-empty",
        `Nothing in pages, clients, invoices, money, people or the knowledge base matches “${q}”.`));
    } else if (sv.status === "idle" && !pages.length) {
      nodes.push(el("div", "pal-empty", "No page matches — type one more letter to search everything else."));
    }
    if (q.length >= ASK_MIN) {
      group("ask", "Ask", [{
        kind: "ask", key: "ask", icon: ICON.ask, title: q,
        sub: "A real model call (bin/kb-ask, up to 45 s) that answers only from cited facts",
        where: "Knowledge › Ask",
      }], { count: "uses AI credit" });
    }
  }

  // keep his pick through a redraw; otherwise the best row — never Ask
  let sel = -1;
  if (S.chosen && S.selKey) sel = items.findIndex((x) => x.key === S.selKey);
  if (sel < 0) {
    S.chosen = false;
    sel = items.findIndex((x) => x.kind !== "ask");
  }
  S.items = items;
  S.sel = sel;
  clear(S.list);
  append(S.list, nodes);
  paintSelection(true);
}

function pageItem(p) {
  return { kind: "page", key: "p:" + p.key, title: p.title, sub: p.sub, where: p.group,
    icon: p.icon, href: p.href };
}

function moneyText(it) {
  const n = Number(it.amount);
  if (it.currency && it.currency !== "USD") {
    return n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " " + it.currency;
  }
  return (it.signed && n > 0 ? "+" : "") + fmt.usd2(n);
}

function optionNode(it, i) {
  const amount = it.amount != null
    ? el("span", "pal-amt" + (it.signed ? (Number(it.amount) < 0 ? " neg" : " pos") : "")
      + (it.tone === "late" ? " late" : ""), moneyText(it))
    : null;
  const title = it.kind === "ask"
    ? [el("span", null, "Ask the knowledge base: "), el("b", null, "“" + it.title + "”")]
    : highlight(it.title, S.q).map(([t, hit]) => (hit ? el("mark", "pal-hit", t) : t));
  return el("div", {
    class: "pal-opt pal-" + it.kind,
    id: "pal-opt-" + i,
    attrs: { role: "option", "aria-selected": "false", "data-i": String(i) },
    on: {
      // mousemove, not mouseover: a list redrawn under a still pointer must
      // not move the selection by itself
      mousemove: () => { if (S && S.sel !== i) select(i, false); },
      mousedown: (e) => e.preventDefault(),       // the box keeps the focus
      click: () => activate(it),
    },
  }, [
    el("span", "pal-ico", icon(it.icon || "arrow-up-right", { size: 15 })),
    el("span", "pal-main", [el("span", "pal-title", title), it.sub ? el("span", "pal-sub", it.sub) : null]),
    amount,
    it.where ? el("span", "pal-where", it.where) : null,
    el("span", { class: "pal-ret", attrs: { "aria-hidden": "true" } }, "↵"),
  ]);
}

function paintSelection(scroll) {
  S.list.querySelectorAll(".pal-opt").forEach((o) => {
    const on = Number(o.dataset.i) === S.sel;
    o.classList.toggle("is-sel", on);
    o.setAttribute("aria-selected", String(on));
    if (on && scroll) o.scrollIntoView({ block: "nearest" });
  });
  if (S.sel >= 0) S.input.setAttribute("aria-activedescendant", "pal-opt-" + S.sel);
  else S.input.removeAttribute("aria-activedescendant");
}

function select(i, scroll) {
  S.sel = i;
  S.selKey = i >= 0 && S.items[i] ? S.items[i].key : null;
  S.chosen = true;
  paintSelection(scroll);
}

function move(delta, clamp) {
  const n = S.items.length;
  if (!n) return;
  let i = S.sel;
  if (i < 0) i = delta > 0 ? 0 : n - 1;
  else if (clamp) i = Math.max(0, Math.min(n - 1, i + delta));
  else i = (i + delta + n) % n;
  select(i, true);
}

function announce() {
  const n = S.items.filter((x) => x.kind !== "ask").length;
  S.live.textContent = n ? `${n} result${n === 1 ? "" : "s"}` : "No results";
}

/* ── acting ── */

// ↵ opens the row he picked. With nothing picked yet, the best row — unless
// that row is still the PREVIOUS query's answer (the server has not caught up
// with the last keystroke): then ↵ waits for this query's answer and opens its
// best row. Ask is never the default (see draw()).
function enter() {
  const it = S.sel >= 0 ? S.items[S.sel] : null;
  if (it && (S.chosen || !it.stale)) { activate(it); return; }
  if (S.server.status === "loading") { S.pendingEnter = true; return; }
  if (it) activate(it);
}

function activate(it) {
  if (!it) return;
  if (it.kind === "ask") { askNow(); return; }
  if (!it.href) return;
  if (it.kind !== "more" && it.kind !== "gate") saveRecent(it);
  closePalette({ restoreFocus: false });
  cfg.jump(it.href);
}

function askNow() {
  const question = S.input.value.trim();
  if (question.length < ASK_MIN) {
    S.live.textContent = "Type a question first.";
    S.input.focus();
    return;
  }
  pendingAsk = { question: question.slice(0, 1000), at: Date.now() };
  closePalette({ restoreFocus: false });
  cfg.jump("#/knowledge?view=ask");
}

/* ── recent jumps (localStorage, ew_cockpit_palette_recent) ── */

function sectionIds() { return (cfg.sections || []).map((s) => s.id); }

function loadRecent() {
  try { return sanitizeRecent(JSON.parse(localStorage.getItem(RECENT_KEY) || "[]"), sectionIds()); }
  catch (e) { return []; }
}

function saveRecent(it) {
  // the title and where it went — not the state or the amount, which would be
  // stale the next time the box opens. A transaction keeps its date beside
  // the payer so two rows from one client stay two different jumps.
  const title = it.kind === "transaction" && it.sub ? it.title + " · " + it.sub.split(" · ")[0] : it.title;
  const item = { kind: it.kind, title, where: it.where || "", icon: it.icon || "clock", href: it.href, at: Date.now() };
  try {
    localStorage.setItem(RECENT_KEY, JSON.stringify(pushRecent(loadRecent(), item)));
  } catch (e) { /* private mode or a full store — the jump still happens */ }
}
