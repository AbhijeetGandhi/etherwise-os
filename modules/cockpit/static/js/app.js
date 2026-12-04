// ═══════════════════════════════════════════════════════════════════════════
// app.js — the shell: boot, theme, auth, the shared fetch, the hash router,
// the sidebar, the health chip. It owns nothing a section should know about.
//
// THE SECTION CONTRACT (every file in js/sections/ implements exactly this):
//
//   export const meta = { title: "Money", hint: "optional grey sub-line" };
//   export async function render(root, ctx) { … }
//
//   root  an empty <div> already inserted in the page. Append to it.
//   ctx   { api, post, refresh, navigate, section, params, token }
//         api(path)            GET  → parsed JSON. Throws; 401 is handled for you.
//         post(path, body)     POST → parsed JSON.
//         refresh()            re-render this section (after an action)
//         navigate(id)         go to another section
//         params               URLSearchParams from the hash query, e.g. #/activity?day=…
//
//   render() may be async. While it runs the router shows a skeleton. If it
//   throws, the router shows the error state; if the throw is a 401 the router
//   shows the unlock screen. A section NEVER writes to document.body, NEVER
//   registers a global, and NEVER keeps state across renders except in
//   localStorage under an `ew_cockpit_*` key.
//
// AUTH: token in localStorage.ew_cockpit_token, sent as X-Cockpit-Token.
// DRAFTS ONLY: there is no send route on any channel. Do not add one.
// ═══════════════════════════════════════════════════════════════════════════

"use strict";

import { el, append, clear, esc, icon, skeletonSection, toast, fmt } from "./ui.js";
import { closeDrill } from "./drill.js";
import { destroyAll as destroyCharts, THEME_EVENT } from "./charts.js";
// The nav badge counts what REVIEW contains, so Review owns the definition.
// The shell imported it rather than re-deriving `queued + held` inline: two
// copies of "what is waiting on Abhijeet" is exactly how a badge starts lying.
import { badgeCount as reviewBadgeCount } from "./sections/review.js";
// ⌘K (2026-12-05, the redesign §2): jump to any page, client, invoice,
// transaction or person, and ask the knowledge base. The overlay is palette.js;
// the shell owns the key that opens it, the pill that says so, and the jump.
import { initPalette, openPalette, closePalette, isPaletteOpen, isCmdK, isMac } from "./palette.js";

const TOKEN_KEY = "ew_cockpit_token";
const THEME_KEY = "ew_cockpit_theme";      // "light" | "dark" | absent = system
const NAV_KEY = "ew_cockpit_nav";          // "expanded" | "collapsed"
const LAST_SECTION_KEY = "ew_cockpit_section";

/* ── the sections, in two groups ─────────────────────────────────────────── */

const SECTIONS = [
  // ── BUSINESS (the redesign he picked, Direction A, 2026-12-04) ────────────
  // Home answers "are we winning?"; Work is the board that replaced the Today
  // list. The old tabs did not go anywhere: the business ones keep their place
  // here, and the machine ones moved one level down, under MACHINE ROOM.
  { id: "home", group: "Business", label: "Home", icon: "house", load: () => import("./sections/home.js") },
  { id: "work", group: "Business", label: "Work", icon: "kanban", load: () => import("./sections/work.js") },
  { id: "clients", group: "Business", label: "Clients", icon: "users", load: () => import("./sections/clients.js") },
  // Pipeline is BACK as its own tab (2026-10-09, his answer: "New top-level
  // Pipeline tab"): Upwork as the sales engine, job to paying client and back.
  // Named "Sales" in the redesign (2026-12-04); the id stays so links work.
  { id: "pipeline", group: "Business", label: "Sales", icon: "filter", load: () => import("./sections/lifecycle.js") },
  { id: "money", group: "Business", label: "Money", icon: "wallet", load: () => import("./sections/money.js") },
  // Team + Week (2026-12-05, phase 3 — his "build everything else"): "who's
  // doing what?" (joining now, open job posts, hours per person, payroll as
  // monthly totals only) and "how did the week go?" (written from the numbers).
  { id: "team", group: "Business", label: "Team", icon: "user", load: () => import("./sections/team.js") },
  { id: "week", group: "Business", label: "Week", icon: "calendar", load: () => import("./sections/week.js") },
  // ── MACHINE ROOM ──────────────────────────────────────────────────────────
  { id: "upwork", group: "Machine room", label: "Upwork", icon: "trending-up", load: () => import("./sections/upwork.js") },
  // LinkedIn (2026-10-28, his "New LinkedIn tab + Today cards"): the second
  // channel, read-only off the Airtable tracker; spec etherwise-v3-linkedin-brief.md.
  { id: "linkedin", group: "Machine room", label: "LinkedIn", icon: "message-square", load: () => import("./sections/linkedin.js") },
  // Reports is its own tab (2026-10-19). Hours shipped inside Clients and the
  // weekly report sat three clicks deep behind a drill — "currently i only see
  // hours". A thing you have to hunt for is a thing that was not delivered.
  { id: "reports", group: "Machine room", label: "Client reports", icon: "file-text", load: () => import("./sections/reports.js") },
  { id: "knowledge", group: "Machine room", label: "Knowledge", icon: "book-open", load: () => import("./sections/knowledge.js") },
  { id: "activity", group: "Machine room", label: "Systems", icon: "cpu", load: () => import("./sections/activity.js") },
  { id: "review", group: "Machine room", label: "Review", icon: "inbox", load: () => import("./sections/review.js"), badge: true },
  // the old Today list stays reachable until he says remove it (redesign spec §6)
  { id: "today", group: "Machine room", label: "Today (old)", icon: "list-checks", load: () => import("./sections/today.js") },
];

// old deep links keep working (Nudges folded into Today, System into Activity,
// Mapping into Review) — a bookmark must not 404 into an empty screen
const ALIASES = { nudges: "today", system: "activity", mapping: "review" };

const byId = (id) => SECTIONS.find((s) => s.id === id);

/* ── theme ────────────────────────────────────────────────────────────────────
   index.html applies the stored/system theme in a tiny inline <script> so the
   first paint is already correct (a module is deferred — it always flashes).
   This is the owner of every subsequent change. */

export function currentTheme() {
  return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
}

function setTheme(next, persist = true) {
  document.documentElement.setAttribute("data-theme", next);
  if (persist) localStorage.setItem(THEME_KEY, next);
  const b = document.getElementById("themeToggle");
  if (b) {
    clear(b).appendChild(icon(next === "dark" ? "sun" : "moon", { size: 16 }));
    b.setAttribute("aria-label", next === "dark" ? "Switch to light theme" : "Switch to dark theme");
    b.title = b.getAttribute("aria-label");
  }
  window.dispatchEvent(new CustomEvent(THEME_EVENT, { detail: { theme: next } }));
}

// follow the OS until the founder makes an explicit choice
window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", (e) => {
  if (!localStorage.getItem(THEME_KEY)) setTheme(e.matches ? "dark" : "light", false);
});

/* ── auth + fetch ─────────────────────────────────────────────────────────── */

function bootToken() {
  const u = new URL(location.href);
  const t = u.searchParams.get("token");
  if (t) {                                  // ?token=… → store once, then strip
    localStorage.setItem(TOKEN_KEY, t);
    u.searchParams.delete("token");
    history.replaceState({}, "", u.pathname + u.search + u.hash);
  }
  return localStorage.getItem(TOKEN_KEY) || "";
}

function unauthorized() {
  const e = new Error("unauthorized");
  e.unauthorized = true;
  return e;
}

/** GET a JSON endpoint. Throws on !ok; .unauthorized is set on a 401. */
export async function api(path) {
  const r = await fetch(path, { headers: { "X-Cockpit-Token": bootToken() } });
  if (r.status === 401) throw unauthorized();
  if (!r.ok) throw new Error(`${path} → HTTP ${r.status}`);
  return r.json();
}

/** POST JSON. Same error discipline. Drafts-only: no route here sends anything. */
export async function post(path, body) {
  const r = await fetch(path, {
    method: "POST",
    headers: { "X-Cockpit-Token": bootToken(), "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  if (r.status === 401) throw unauthorized();
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `${path} → HTTP ${r.status}`);
  return data;
}

/**
 * Kick an allowlisted launchd job / rail and report on the button that asked.
 *
 * TWO RULES LEARNED HERE:
 *  1. The success toast fires AFTER the POST resolves. It used to fire before,
 *     so a refused kick showed "started" and "failed to start" back to back and
 *     the first one was a lie that stayed on screen next to the correction.
 *  2. The toast promises the run log will update, so something has to make that
 *     true. launchd needs a moment to spawn and the job a moment to write its
 *     `runs` row, so one delayed re-render is scheduled — the section that
 *     asked, only if it is still the section on screen. No polling: this is a
 *     local single-user tool and a background fetch loop costs confusion.
 */
const KICK_REFRESH_MS = 6000;

export async function kick(path, body, button, opts = {}) {
  const name = button ? button.textContent : "job";
  if (button) { button.disabled = true; button.textContent = "Starting…"; }
  const refresh = typeof opts.refresh === "function" ? opts.refresh : null;
  try {
    const d = await post(path, body);
    if (button) button.textContent = d.ok ? "Started ✓" : "Failed";
    if (!d.ok) {
      toast(`${name} failed: ${d.error || "see logs"}`, true);
      return d;
    }
    toast(refresh
      ? `${name} started — refreshing this view in ${KICK_REFRESH_MS / 1000}s`
      : `${name} started`);
    if (refresh) {
      const at = currentSection;
      const mine = renderToken;
      setTimeout(() => {
        // only if nothing else has taken over the view in the meantime —
        // yanking a section out from under someone mid-read is worse than
        // making them press Refresh.
        if (currentSection === at && renderToken === mine) refresh();
      }, KICK_REFRESH_MS);
    }
    return d;
  } catch (e) {
    if (button) button.textContent = "Failed";
    toast(`${name} failed to start: ${String((e && e.message) || e)}`, true);
    return { ok: false, error: String(e.message || e) };
  } finally {
    if (button) setTimeout(() => { button.textContent = name; button.disabled = false; }, 2500);
  }
}

/* ── unlock screen ────────────────────────────────────────────────────────── */

function renderUnlock(view, failed) {
  const input = el("input", {
    class: "input grow", type: "password", placeholder: "cockpit token",
    attrs: { "aria-label": "cockpit token", autocomplete: "off" },
  });
  const unlock = () => {
    const t = input.value.trim();
    if (!t) return;
    localStorage.setItem(TOKEN_KEY, t);
    show(currentSection);
  };
  const go = el("button", { class: "btn primary", type: "button", on: { click: unlock } }, "Unlock");
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") unlock(); });

  clear(view).appendChild(el("div", "unlock fade-in", [
    el("h3", null, "Cockpit locked"),
    el("p", null, "Paste your cockpit token to unlock this browser. It is saved locally — you only do this once."),
    failed ? el("p", "unlock-err", "That token didn’t work. Try again.") : null,
    el("div", { class: "field-row", style: { margin: "16px 0" } }, [input, go]),
    el("div", { class: "small muted", html: "Get it: run <code>bin/cockpit url</code> in the repo — or <code>bin/cockpit open</code> to skip this screen." }),
  ]));
  input.focus();
}

/* ── sidebar ──────────────────────────────────────────────────────────────── */

let navBadges = {};

function renderNav(active) {
  const list = document.getElementById("navlist");
  if (!list) return;
  clear(list);
  let group = null;
  SECTIONS.forEach((s) => {
    if (s.group && s.group !== group) {
      group = s.group;
      list.appendChild(el("div", { class: "navgroup", attrs: { "aria-hidden": "true" } }, group));
    }
    const n = navBadges[s.id] || 0;
    const link = el("button", {
      class: "navlink", type: "button",
      attrs: Object.assign({ "data-section": s.id, title: s.label },
        s.id === active ? { "aria-current": "page" } : {}),
      on: { click: () => navigate(s.id) },
    }, [
      icon(s.icon, { size: 16 }),
      el("span", "lbl", s.label),
      // the badge exists ONLY when there is something in it
      s.badge && n > 0 ? el("span", "navbadge", fmt.num(n)) : null,
    ]);
    list.appendChild(link);
  });
}

function setNavState(state) {
  document.getElementById("app").dataset.nav = state;
  if (state !== "open") localStorage.setItem(NAV_KEY, state);
  // The button names what the NEXT click does — the same contract the theme
  // toggle beside it already honoured. It used to say "Collapse sidebar" in
  // BOTH states, so the one control that brings the sidebar back announced
  // itself as the control that takes it away.
  const b = document.getElementById("navToggle");
  if (b) {
    // ≤900px the sidebar is an off-canvas drawer and only "open" shows it
    // (base.css:151); above that it is a rail that is either full-width or
    // icon-only. Same button, two different verbs.
    const narrow = window.matchMedia("(max-width: 900px)").matches;
    const shown = narrow ? state === "open" : state !== "collapsed";
    const label = narrow
      ? (shown ? "Close sidebar" : "Open sidebar")
      : (shown ? "Collapse sidebar" : "Expand sidebar");
    b.setAttribute("aria-label", label);
    b.setAttribute("aria-expanded", String(shown));
    b.setAttribute("aria-controls", "sidebar");
    b.title = label;
  }
}

/* ── health chip + review badge (both on the 5-minute timer) ──────────────── */

async function refreshHealth() {
  const chip = document.getElementById("health");
  if (!chip) return;
  try {
    const d = await api("/api/system");
    const worst = ((d.doctor || {}).worst || "?").toUpperCase();
    const last = (d.jobs || []).map((j) => j.started_at || "").sort().pop() || "";
    // green = all clear · amber = WARN (owner reminders, not faults) · red = FAIL/RED
    const cls = worst === "GREEN" || worst === "PASS" ? "green"
      : worst === "WARN" ? "amber" : worst === "?" ? "" : "red";
    chip.className = "healthchip " + cls;
    append(clear(chip),
      el("span", "dot2"),
      // dateTimeShort, not dateTime().slice(3): the slice was written against a
      // docblock that lied about the format and ate "202" out of the year.
      `doctor ${worst}` + (last ? ` · sync ${fmt.dateTimeShort(last)}` : ""),
    );
    chip.title = `finance-doctor: ${worst}` + (last ? ` · last job ${fmt.dateTime(last)}` : "");
  } catch (e) {
    chip.className = "healthchip";
    append(clear(chip), el("span", "dot2"), "health n/a");
    chip.title = e && e.unauthorized ? "locked — unlock to read system health" : String(e.message || e);
  }
}

async function refreshBadges() {
  try {
    // /api/review/counts, not /api/queue: Review holds THREE backlogs now
    // (queued events, held events, unattributed Upwork threads) and the badge
    // has to count all three — including the fall when he dismisses a batch of
    // threads, or it stops being believed. Counts only: no rows, no registry
    // load, because this runs every five minutes and after every action.
    navBadges.review = reviewBadgeCount(await api("/api/review/counts"));
  } catch (e) {
    navBadges.review = 0;                 // never invent a count out of an error
  }
  renderNav(currentSection);
}

/* ── freshness: an explicit Refresh, and an honest "how old is this?" ─────────
   A section renders ONCE and then never again on its own. That is the right
   default for a local single-user tool — a background poll costs nothing but
   confusion, and half the screens here are things you are reading carefully.
   But it was also unstated, and a screen that quietly serves a five-minute-old
   read looks exactly like a screen that is live. Live proof: the page showed 4
   mapping-queue cards while /api/queue was already returning 5.

   So: say how old the view is, and give one button that makes it new. No
   polling. `refreshView()` re-runs the SAME section with the SAME params, so a
   drilled-into day or filter survives it. */

function ageLabel(at) {
  const secs = Math.floor((Date.now() - at) / 1000);
  if (secs < 20) return "just now";
  if (secs < 60) return secs + "s ago";
  const m = Math.floor(secs / 60);
  if (m < 60) return m + "m ago";
  return Math.floor(m / 60) + "h " + (m % 60) + "m ago";
}

function setStale(at) {
  const node = document.getElementById("stale");
  if (!node) return;
  if (!at) {
    node.textContent = "loading…";
    node.className = "staleline";
    node.removeAttribute("title");
    return;
  }
  const mins = (Date.now() - at) / 60000;
  node.textContent = "read " + ageLabel(at);
  // 5 minutes is where "I am looking at now" stops being true for a board that
  // a launchd job rewrites every few minutes.
  node.className = "staleline" + (mins >= 5 ? " old" : "");
  node.title = "This view was read at " + new Date(at).toLocaleTimeString()
    + " and does not update on its own. Press Refresh (or r) to re-read it.";
}

export function refreshView() {
  show(currentSection, currentParams);
}

/* ── router ───────────────────────────────────────────────────────────────── */

let currentSection = "home";
let currentParams = null;                  // so Refresh re-runs the SAME view
let renderToken = 0;                       // guards against a slow render landing late
let renderedAt = 0;                        // epoch ms of the last successful paint

function parseHash() {
  const raw = (location.hash || "").replace(/^#\/?/, "");
  const [name, query] = raw.split("?");
  const id = ALIASES[name] || name;
  return { id: byId(id) ? id : null, params: new URLSearchParams(query || "") };
}

export function navigate(id, query) {
  const q = query ? "?" + (typeof query === "string" ? query : new URLSearchParams(query).toString()) : "";
  location.hash = "#/" + id + q;
}

/**
 * Go to a "#/section?query" link — the palette's way in. Setting the hash the
 * page is already on fires no hashchange, so the jump would do nothing at all
 * (the Money explorer keeps its filters in the hash; a palette link to the row
 * already on screen is a real case): then the view is re-read instead.
 */
function jump(href) {
  const h = "#/" + String(href || "").replace(/^#?\/?/, "");
  let same = false;
  try { same = new URL(h, location.href).hash === location.hash; } catch (e) { same = false; }
  if (!same) { location.hash = h; return; }
  const { id, params } = parseHash();
  show(id || currentSection, params);
}

/** the "Search or jump ⌘K" pill, in the top bar beside the sidebar toggle */
function mountPalettePill() {
  const bar = document.querySelector(".topbar");
  if (!bar || document.getElementById("palettePill")) return;
  const mac = isMac();
  const pill = el("button", {
    id: "palettePill", class: "pal-pill", type: "button",
    attrs: {
      "aria-label": `Search or jump (${mac ? "⌘K" : "Ctrl+K"})`, "aria-haspopup": "dialog",
      "aria-keyshortcuts": mac ? "Meta+K" : "Control+K",
      title: "Search or jump — any page, client, invoice, transaction, person or fact",
    },
    on: { click: () => openPalette() },
  }, [icon("search", { size: 14 }), el("span", "pal-pill-l", "Search or jump"), el("kbd", null, mac ? "⌘K" : "Ctrl K")]);
  bar.insertBefore(pill, bar.querySelector(".spacer"));
}

async function show(id, params) {
  const sec = byId(id) || SECTIONS[0];
  currentSection = sec.id;
  currentParams = params || new URLSearchParams();
  const mine = ++renderToken;

  closeDrill();
  destroyCharts();
  renderNav(sec.id);
  setNavState(localStorage.getItem(NAV_KEY) === "collapsed" ? "collapsed" : "expanded");
  localStorage.setItem(LAST_SECTION_KEY, sec.id);

  const host = document.getElementById("view");
  clear(host).appendChild(skeletonSection());
  setStale(null);                          // "loading", not "3 minutes old"

  const ctx = {
    api, post,
    section: sec.id,
    params: params || new URLSearchParams(),
    navigate,
    refresh: () => show(sec.id, params),
  };
  // kick() re-renders the section that asked, so it needs that section's own
  // refresh — hence the closure rather than the bare export.
  ctx.kick = (path, body, button, opts) =>
    kick(path, body, button, Object.assign({ refresh: ctx.refresh }, opts || {}));

  try {
    const mod = await sec.load();
    if (mine !== renderToken) return;                       // superseded
    // a section that is a board or a wide table can take the whole width
    // (`export const meta = { …, wide: true }`); every other page keeps the
    // reading width. Both the host and the root carry .view, so both switch.
    const wide = !!(mod.meta && mod.meta.wide);
    host.classList.toggle("view-wide", wide);
    const root = el("div", "view fade-in" + (wide ? " view-wide" : ""));
    if (typeof mod.render !== "function") throw new Error(`${sec.id}.js does not export render()`);
    await mod.render(root, ctx);
    if (mine !== renderToken) return;
    clear(host).appendChild(root);
    document.title = `${sec.label} · Etherwise cockpit`;
    renderedAt = Date.now();
    setStale(renderedAt);
  } catch (e) {
    if (mine !== renderToken) return;
    if (e && e.unauthorized) { renderUnlock(host, !!localStorage.getItem(TOKEN_KEY)); return; }
    clear(host).appendChild(el("div", "view", el("div", "errstate", [
      el("div", "strong", `${sec.label} failed to load.`),
      el("div", { class: "small", style: { marginTop: "6px" } }, String(e && e.message || e)),
      el("div", { class: "small", style: { marginTop: "10px" } },
        "Nothing was changed. Pick the section again to retry."),
    ])));
    console.error(`[cockpit] ${sec.id} render failed`, e);
  }
}

/* ── boot ─────────────────────────────────────────────────────────────────── */

function boot() {
  document.getElementById("envline").textContent = location.host;

  const toggle = document.getElementById("themeToggle");
  toggle.addEventListener("click", () => setTheme(currentTheme() === "dark" ? "light" : "dark"));
  setTheme(currentTheme(), false);          // paint the correct glyph, persist nothing

  document.getElementById("navToggle").addEventListener("click", () => {
    const app = document.getElementById("app");
    if (window.matchMedia("(max-width: 900px)").matches) {
      setNavState(app.dataset.nav === "open" ? "expanded" : "open");
    } else {
      setNavState(app.dataset.nav === "collapsed" ? "expanded" : "collapsed");
    }
  });
  setNavState(localStorage.getItem(NAV_KEY) === "collapsed" ? "collapsed" : "expanded");
  // crossing the drawer breakpoint changes what the toggle's next click DOES,
  // so it has to change what the toggle SAYS
  window.matchMedia("(max-width: 900px)").addEventListener("change", () => {
    setNavState(document.getElementById("app").dataset.nav || "expanded");
  });

  window.addEventListener("hashchange", () => {
    closePalette({ restoreFocus: false });   // Back/Forward while it is open: the page moves, so does he
    const { id, params } = parseHash();
    show(id || currentSection, params);
  });

  const reload = document.getElementById("reloadBtn");
  reload.addEventListener("click", () => { refreshHealth(); refreshBadges(); refreshView(); });

  // ⌘K (Ctrl+K off a Mac) opens the palette from anywhere — inputs included,
  // because no box in the cockpit binds ⌘K itself (checked 2026-12-05). One
  // that ever does keeps it: it calls preventDefault() and this listener, on
  // the bubble phase AFTER it, stands down; or it marks itself data-keeps-cmdk.
  initPalette({ sections: SECTIONS, api, jump });
  mountPalettePill();
  document.addEventListener("keydown", (e) => {
    if (!isCmdK(e, isMac()) || e.defaultPrevented || isPaletteOpen()) return;
    if (e.target && e.target.closest && e.target.closest("[data-keeps-cmdk]")) return;
    e.preventDefault();
    openPalette();
  });

  // keyboard: 1–7 jump to a section, r re-reads it — when nothing is focused
  document.addEventListener("keydown", (e) => {
    if (isPaletteOpen()) return;              // its keys are its own while it is open
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const tag = (e.target && e.target.tagName) || "";
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(tag) || e.target.isContentEditable) return;
    if (e.key === "r" || e.key === "R") {
      e.preventDefault();
      refreshHealth(); refreshBadges(); refreshView();
      return;
    }
    const n = parseInt(e.key, 10);
    if (n >= 1 && n <= SECTIONS.length) navigate(SECTIONS[n - 1].id);
  });

  refreshHealth();
  refreshBadges();
  setInterval(() => { refreshHealth(); refreshBadges(); }, 5 * 60 * 1000);
  // the AGE label ticks; the DATA does not. This timer only re-renders a
  // string that is already true — it fetches nothing.
  setInterval(() => { if (renderedAt) setStale(renderedAt); }, 30 * 1000);

  const { id, params } = parseHash();
  // a remembered section may be an old id (nudges -> today …): alias it too
  const remembered = localStorage.getItem(LAST_SECTION_KEY);
  const rem = remembered && (ALIASES[remembered] || remembered);
  const start = id || (rem && rem !== "today" ? rem : null) || "home";
  if (!location.hash) history.replaceState({}, "", "#/" + start);
  show(start, params);
}

boot();

// exported for sections that need to reach the shell (rare — prefer ctx)
export { show, SECTIONS, bootToken, esc };
