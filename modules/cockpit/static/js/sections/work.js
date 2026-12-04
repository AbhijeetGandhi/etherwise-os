// ═══════════════════════════════════════════════════════════════════════════
// Work — the board (2026-12-04, replaces the Today list).
//
//   Triage → This week (max 5) → Waiting on others → Later → Done this week
//
// The SYSTEM decides what a card is: one card per call with only HIS promises
// on it (his rule: "just do mine"; anything older than 14 days closed itself
// unless it matters), an invoice to chase, money on its way, ONE card for
// client automations stuck more than two days, a person he hired waiting on
// his reply in the Upwork chat (2026-12-05 — the reply itself clears it), and
// the card engine's own escalations. HE decides where it sits: drag it, or use
// the buttons. Lanes live in work_lanes (POST /api/work/move); nothing here
// sends anything — "Open the chat" opens Upwork, it never answers for him.
// ═══════════════════════════════════════════════════════════════════════════
"use strict";

import { el, append, clear, icon, toast } from "../ui.js";

// wide: the board takes the whole screen (his ask, 5 Dec: "can we not utilize
// proper full screen here") — five columns read better wide than squeezed
export const meta = { title: "Work", hint: "what needs you, and what is moving", wide: true };

const COLS = [
  { id: "triage", label: "Triage", hint: "The system found these. Keep, park or drop." },
  { id: "week", label: "This week", hint: "What you committed to. Five at most." },
  { id: "waiting", label: "Waiting on others", hint: "Comes back by itself if it goes late." },
  { id: "later", label: "Later", hint: "Parked with a date; returns to Triage that day." },
];
const AREAS = [["all", "Everything"], ["money", "Money"], ["clients", "Clients"], ["sales", "Sales"], ["team", "Team"], ["systems", "Systems"]];
// cards HE can close by hand; the rest close themselves (money lands, a fix lands)
const HAND_CLOSED = ["call", "nudge", "hire"];
const FILTER_KEY = "ew_cockpit_work_area";
const DAY = (iso) => (iso ? new Date(iso.slice(0, 10) + "T12:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "");

function ago(iso) {
  if (!iso) return "";
  const d = Math.round((Date.now() - new Date(iso.slice(0, 10) + "T12:00:00").getTime()) / 86400000);
  return d <= 0 ? "today" : d === 1 ? "yesterday" : d < 14 ? `${d} days ago` : `${Math.round(d / 7)} weeks ago`;
}

async function move(ctx, card, lane, extra = {}) {
  try {
    const r = await ctx.post("/api/work/move", Object.assign({ key: card.key, lane, title: card.title, area: card.area }, extra));
    if (!r.ok) { toast(r.error || "Could not move it", true); return false; }
    toast(lane === "done" ? "Done — it is in this week's log"
      : lane === "dropped" ? "Dropped" : `Moved to ${COLS.find((c) => c.id === lane)?.label || lane}`);
    ctx.refresh();
    return true;
  } catch (e) {
    toast(String(e.message || e), true);
    return false;
  }
}

function cardNode(c, ctx) {
  const more = el("div", { class: "more", style: { display: "none" } }, [
    c.items && c.items.length ? el("div", null, [el("b", null, "Your promises from this call"),
      el("ul", { style: { margin: "4px 0 0 16px", padding: 0 } }, c.items.map((p) => el("li", null, p.text + (p.due ? ` (due ${DAY(p.due)})` : ""))))]) : null,
    c.others_line ? el("div", { class: "hm-muted", style: { marginTop: "6px" } }, c.others_line) : null,
    c.rows && c.rows.length ? el("ul", { style: { margin: "4px 0 0 16px", padding: 0 } }, c.rows.slice(0, 12).map((r) =>
      el("li", null, [el("b", null, r.client || "?"), ` — ${r.automation} · ${r.days} days`, r.error ? el("div", "hm-muted", r.error) : null]))) : null,
    c.done_means ? el("div", { class: "hm-muted", style: { marginTop: "6px" } }, "Done means: " + c.done_means) : null,
    el("div", "acts", [
      c.lane !== "week" ? el("button", { class: "pri", type: "button", on: { click: (e) => { e.stopPropagation(); move(ctx, c, "week"); } } }, "This week") : null,
      c.lane !== "waiting" ? el("button", { type: "button", on: { click: (e) => { e.stopPropagation(); move(ctx, c, "waiting"); } } }, "Waiting") : null,
      el("button", { type: "button", on: { click: (e) => {
        e.stopPropagation();
        const d = new Date(Date.now() + 7 * 86400000).toISOString().slice(0, 10);
        const v = window.prompt("Back in Triage on (YYYY-MM-DD):", d);
        if (v) move(ctx, c, "later", { wake_on: v });
      } } }, "Later…"),
      HAND_CLOSED.includes(c.type) ? el("button", { type: "button", on: { click: (e) => { e.stopPropagation(); move(ctx, c, "done"); } } }, "Done") : null,
      HAND_CLOSED.includes(c.type) ? el("button", { type: "button", on: { click: (e) => { e.stopPropagation(); move(ctx, c, "dropped"); } } }, "Drop") : null,
      c.url ? el("button", { type: "button", on: { click: (e) => { e.stopPropagation(); window.open(c.url, "_blank", "noopener"); } } },
        c.type === "hire" ? "Open the chat" : "Open link") : null,
    ]),
  ]);
  // every string here is set as TEXT (el() children), never as html — a hire's
  // message is untrusted participant content
  const node = el("div", { class: `wb-card a-${c.area || "clients"}`, attrs: { draggable: "true", "data-key": c.key } }, [
    el("div", "kt", c.title),
    c.why ? el("div", "kw", c.why) : null,
    el("div", "meta", [
      c.client ? el("span", "hm-chip good", c.client) : null,
      c.who ? el("span", "hm-chip info", c.who) : null,
      c.source ? el("span", "hm-chip", c.source) : null,
      c.wake_on ? el("span", "hm-chip info", "back " + DAY(c.wake_on)) : null,
      el("span", "age", ago(c.day || c.since)),
    ]),
    more,
  ]);
  node.addEventListener("click", () => { more.style.display = more.style.display === "none" ? "block" : "none"; });
  node.addEventListener("dragstart", (e) => { node.classList.add("dragging"); e.dataTransfer.setData("text/plain", c.key); });
  node.addEventListener("dragend", () => node.classList.remove("dragging"));
  return node;
}

export async function render(root, ctx) {
  const w = await ctx.api("/api/work");
  let area = localStorage.getItem(FILTER_KEY) || "all";
  const byKey = {};
  Object.values(w.columns).flat().forEach((c) => { byKey[c.key] = c; });

  const boardHost = el("div");
  const draw = () => {
    const board = el("div", "wb-board");
    COLS.forEach((col) => {
      const cards = (w.columns[col.id] || []).filter((c) => area === "all" || c.area === area);
      const n = (w.columns[col.id] || []).length;
      const head = el("h4", null, [col.label, el("span", { class: "n" + (col.id === "week" && n >= w.wip ? " full" : "") },
        col.id === "week" ? `${n} / ${w.wip}` : String(n))]);
      const colNode = el("div", { class: "wb-col", attrs: { "data-lane": col.id } }, [head, el("div", "hint", col.hint),
        ...cards.map((c) => cardNode(c, ctx)),
        !cards.length ? el("div", { class: "hm-muted hm-small", style: { padding: "6px" } }, "Nothing here.") : null]);
      colNode.addEventListener("dragover", (e) => { e.preventDefault(); colNode.classList.add("over"); });
      colNode.addEventListener("dragleave", () => colNode.classList.remove("over"));
      colNode.addEventListener("drop", (e) => {
        e.preventDefault(); colNode.classList.remove("over");
        const key = e.dataTransfer.getData("text/plain");
        const c = byKey[key];
        if (!c || c.lane === col.id) return;
        if (col.id === "later") {
          const d = new Date(Date.now() + 7 * 86400000).toISOString().slice(0, 10);
          const v = window.prompt("Back in Triage on (YYYY-MM-DD):", d);
          if (v) move(ctx, c, "later", { wake_on: v });
          return;
        }
        move(ctx, c, col.id);
      });
      board.appendChild(colNode);
    });
    const done = el("div", { class: "wb-col", attrs: { "data-lane": "done" } }, [
      el("h4", null, ["Done this week", el("span", "n", String((w.done_this_week || []).length))]),
      el("div", "hint", "Your progress log — what you closed, and what closed itself."),
      ...(w.done_this_week || []).map((d) => el("div", "wb-done", [el("div", null, [icon("check", { size: 12 }), " ", d.title]), el("div", "d", `${DAY(d.day)} · ${d.how}`)])),
      !(w.done_this_week || []).length ? el("div", { class: "hm-muted hm-small", style: { padding: "6px" } }, "Nothing yet this week.") : null,
    ]);
    done.addEventListener("dragover", (e) => { e.preventDefault(); done.classList.add("over"); });
    done.addEventListener("dragleave", () => done.classList.remove("over"));
    done.addEventListener("drop", (e) => {
      e.preventDefault(); done.classList.remove("over");
      const c = byKey[e.dataTransfer.getData("text/plain")];
      if (!c) return;
      if (!HAND_CLOSED.includes(c.type)) { toast("This one closes by itself when the money or the fix lands.", true); return; }
      move(ctx, c, "done");
    });
    board.appendChild(done);
    clear(boardHost).appendChild(board);
  };

  const seg = el("div", "wb-seg", AREAS.map(([k, l]) => el("button", {
    type: "button", attrs: { "aria-pressed": String(k === area) },
    on: { click: () => { area = k; localStorage.setItem(FILTER_KEY, k); seg.querySelectorAll("button").forEach((b, i) => b.setAttribute("aria-pressed", String(AREAS[i][0] === k))); draw(); } },
  }, l)));

  append(root,
    el("div", "hm-head", [el("div", null, [el("h1", null, "Work"),
      el("p", null, "Everything that needs a decision or is moving. Each card says why it is here and what done means. Click a card for the detail; drag it to move it.")])]),
    el("div", "wb-tools", [seg, el("span", "hm-muted hm-small", `${w.counts.triage} to triage · ${w.counts.week} this week · ${w.counts.waiting} waiting · ${w.counts.later} later`)]),
    boardHost,
  );
  draw();
}
