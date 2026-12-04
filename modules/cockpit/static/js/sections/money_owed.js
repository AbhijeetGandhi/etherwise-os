// ═══════════════════════════════════════════════════════════════════════════
// sections/money_owed.js — Money › Owed to you (2026-12-04, redesign phase 2).
//
// The ledger records money that ARRIVED. What he has invoiced and not been
// paid, what a client paid that has not reached the bank, and the Upwork
// milestones nobody funded were on no screen at all. Reader: /api/money/owed
// (modules/cockpit/owed.py), built only on the Money readers — the same calls
// Home's "Owed to you" and "On its way" make, so the two never disagree.
//
//   · four aging tiles (not due · 1–30 · 31–60 · over 60 days late); each one
//     narrows the table to its invoices
//   · the open invoices: number, client, billed to, period, sent, due,
//     amount, days late, times reminded, the Wise payment page and the email
//   · paid, not in the bank yet (PayPal / Razorpay with no bank landing)
//   · Upwork: milestones never funded, funded and open, released and clearing
//   · invoices paid this month
//
// Nothing here is ever added to revenue: it is money that is his and is not
// in the bank. Drafts only — this page sends nothing, to anyone.
// ═══════════════════════════════════════════════════════════════════════════

"use strict";

import { el, append, clear, fmt, chip, emptyState, notice, extLink, skeleton, skeletonCards } from "../ui.js";

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
  "September", "October", "November", "December"];
const monthWords = (ym) => {
  const m = /^(\d{4})-(\d{2})/.exec(String(ym || ""));
  return m ? `${MONTHS[Number(m[2]) - 1]} ${m[1]}` : String(ym || "");
};
const day = (iso) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ""));
  return m ? `${Number(m[3])} ${MONTHS[Number(m[2]) - 1].slice(0, 3)}` : "—";
};
const dayY = (iso) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ""));
  return m ? `${Number(m[3])} ${MONTHS[Number(m[2]) - 1].slice(0, 3)} ${m[1]}` : "—";
};
/** an amount in its own currency: USD as $, anything else named */
const amt = (v, ccy) => {
  if (v == null) return "—";
  if (!ccy || ccy === "USD") return fmt.usd2(v);
  return `${ccy} ${Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
};
/** a stored UTC stamp ("2026-12-04 13:17:55") in his clock */
const ist = (utc) => {
  if (!utc) return null;
  const d = new Date(String(utc).replace(" ", "T").replace(/Z?$/, "Z"));
  if (Number.isNaN(+d)) return String(utc);
  return d.toLocaleString("en-GB", { timeZone: "Asia/Kolkata", day: "numeric", month: "short",
    hour: "2-digit", minute: "2-digit", hour12: false }) + " IST";
};
const plural = (n, one, many) => `${fmt.num(n)} ${n === 1 ? one : (many || one + "s")}`;

/**
 * owedView(ctx, opts) → node
 *   opts.load()          the /api/money/owed read (started with the page)
 *   opts.txHref(partial) a #/money?view=tx… link for a Transactions selection
 *   opts.goTx(partial)   open Transactions in place with that selection
 */
export function owedView(ctx, opts) {
  // drawn at once in the page's shape; the read (started with the page) fills it
  const wrap = el("div", "mo stack");
  append(wrap, skeleton({ lines: 2, height: 16 }), skeletonCards(4),
    el("div", { class: "skel", style: { height: "260px", width: "100%" } }));
  (async () => {
    let o;
    try {
      o = await opts.load();
    } catch (e) {
      clear(wrap).appendChild(el("div", "errstate", "Could not read what you are owed: " + String((e && e.message) || e)));
      return;
    }
    clear(wrap);
    if (o.blocked) {
      wrap.appendChild(notice("bad", "The finance doctor is RED, so nothing here is shown. "
        + (o.reds || []).join(", ")));
      return;
    }
    buildOwed(wrap, ctx, opts, o);
  })();
  return wrap;
}

function buildOwed(wrap, ctx, opts, o) {
  const inv = o.invoices || {};
  const usd = ((inv.totals || {}).USD) || null;
  const others = Object.entries(inv.totals || {}).filter(([c]) => c !== "USD");
  const transit = o.in_transit || { items: [], unreadable: [] };
  const up = o.upwork || {};
  const ms = up.milestones || {};
  let ageFilter = null;

  /* the anchors the lede's figures jump to */
  const secInvoices = el("section", { class: "mo-sec", attrs: { "aria-label": "Open invoices" } });
  const secTransit = el("section", { class: "mo-card", attrs: { "aria-label": "Paid, not in the bank yet" } });
  const secUpwork = el("section", { class: "mo-card", attrs: { "aria-label": "Upwork" } });
  const secPaid = el("section", { class: "mo-card", attrs: { "aria-label": "Invoices paid this month" } });
  const jump = (node, label, text, cls) => el("button", {
    class: "mo-jump " + (cls || ""), type: "button",
    attrs: { "aria-label": `${label} ${text} — go to the rows behind it` },
    on: { click: () => { node.scrollIntoView({ behavior: "smooth", block: "start" }); } },
  }, text);

  /* ── the sentence ── */
  const lede = el("p", "mo-lede");
  if (!inv.available) {
    append(lede, "Invoices are not readable on this database yet — the invoices table is missing, so what"
      + " you are owed is ", el("b", null, "not measured"), ".");
  } else if (!usd || !usd.count) {
    append(lede, el("b", null, "No open invoice"), " — every invoice the system has seen is paid or cancelled.");
  } else {
    append(lede, jump(secInvoices, "owed", fmt.usd2(usd.amount)), ` owed on ${plural(usd.count, "open invoice")}`);
    if (usd.late_count) {
      append(lede, " — ", jump(secInvoices, "late", fmt.usd2(usd.late_amount), "warn"),
        ` of it late (${plural(usd.late_count, "invoice")})`);
    } else {
      append(lede, " — none of it late");
    }
    append(lede, ".");
  }
  if (transit.count) {
    append(lede, " ", jump(secTransit, "in transit", fmt.usd2(transit.total)),
      ` paid by ${transit.count === 1 ? "a client" : "clients"} and on its way to the bank.`);
  }
  if (up.available && Number(ms.stalled_usd) > 0) {
    append(lede, " Upwork: ", jump(secUpwork, "never funded", fmt.usd2(ms.stalled_usd), "warn"),
      " in milestones the client never funded.");
  }
  wrap.appendChild(lede);

  /* ── aging tiles + the invoice table ── */
  if (inv.available) {
    const tiles = el("div", { class: "mo-aging", attrs: { role: "group", "aria-label": "How late" } });
    const tableHost = el("div");
    const drawTiles = () => {
      clear(tiles);
      (o.aging_buckets || []).forEach(([k, label]) => {
        const a = usd ? usd.aging[k] : { amount: 0, count: 0 };
        const tone = k === "not_due" ? "" : a.count ? (k === "1_30" ? "warn" : "bad") : "";
        tiles.appendChild(el("button", {
          class: `mo-age ${tone}` + (ageFilter === k ? " on" : "") + (a.count ? "" : " zero"),
          type: "button",
          attrs: { "aria-pressed": String(ageFilter === k),
            "aria-label": `${label}: ${fmt.usd2(a.amount)} on ${plural(a.count, "invoice")} — show them` },
          on: { click: () => { ageFilter = ageFilter === k ? null : k; drawTiles(); drawTable(); } },
        }, [
          el("span", "l", label),
          el("span", "v", fmt.usd2(a.amount)),
          el("span", "s", a.count ? plural(a.count, "invoice") : k === "not_due"
            ? "no invoice waiting on its due date" : "no invoice this late"),
        ]));
      });
    };
    const drawTable = () => {
      clear(tableHost);
      const rows = (inv.items || []).filter((x) => !ageFilter || x.aging === ageFilter)
        .slice().sort((a, b) => b.days_late - a.days_late || String(a.due_on).localeCompare(String(b.due_on)));
      const label = ageFilter ? ((o.aging_buckets || []).find(([k]) => k === ageFilter) || [0, ""])[1] : null;
      tableHost.appendChild(el("div", "mo-tablehead", [
        el("h3", "mo-h", "Open invoices"),
        el("span", "muted small", ageFilter
          ? `${plural(rows.length, "invoice")} ${label.toLowerCase()} · `
          : `${plural((inv.items || []).length, "invoice")} sent and not paid`),
        ageFilter ? el("button", { class: "linktext small", type: "button",
          on: { click: () => { ageFilter = null; drawTiles(); drawTable(); } } }, "show all") : null,
        inv.checked_at ? el("span", "muted small mo-right", `Wise pages read ${ist(inv.checked_at)}`) : null,
      ]));
      if (!rows.length) {
        tableHost.appendChild(emptyState(ageFilter ? `No invoice is ${label.toLowerCase()}.`
          : "Nothing is owed — no invoice is open.", { icon: "circle-check" }));
        return;
      }
      const t = el("table", "mo-table");
      t.appendChild(el("thead", null, el("tr", null, [
        el("th", null, "Invoice · period"), el("th", null, "Client"), el("th", null, "Billed to"),
        el("th", null, "Sent"), el("th", null, "Due"),
        el("th", "num", "Amount"), el("th", null, "How late"), el("th", null, "Reminded"),
        el("th", null, "Open"),
      ])));
      const tb = el("tbody");
      let total = 0;
      const ccys = new Set();
      rows.forEach((x) => {
        total += x.amount_minor || 0;
        ccys.add(x.currency);
        const late = x.days_late > 0
          ? chip(`${plural(x.days_late, "day")} late`, x.days_late > 30 ? "late-bad" : "late-warn")
          : chip(x.due_in_days === 0 ? "due today" : x.due_in_days != null
            ? `due in ${plural(x.due_in_days, "day")}` : "not due", "late-no");
        const client = x.client
          ? el("a", { href: opts.txHref({ what: "in", when: "all", client: [x.client] }),
            class: "mo-client", title: `Every payment from ${x.client}, in Transactions`,
            on: { click: (e) => { e.preventDefault(); opts.goTx({ what: "in", when: "all", client: [x.client] }); } } },
          x.client)
          : el("span", "muted", "not matched to a client");
        tb.appendChild(el("tr", null, [
          el("td", null, [el("div", "mo-no", x.invoice_no || el("span", "muted", "no number")),
            el("div", "muted small", x.period ? `for ${x.period}` : "period not stated")]),
          el("td", null, client),
          el("td", "mo-billed", [el("div", { title: x.customer_name || "" }, x.customer_name || "—"),
            x.billed_to ? el("div", { class: "muted small mo-mail", title: x.billed_to }, x.billed_to) : null]),
          el("td", { title: `${dayY(x.sent_on)} · from ${x.mailbox || "?"}` }, day(x.sent_on)),
          el("td", null, [day(x.due_on), x.wise_due_on && x.wise_due_on !== x.due_on
            ? el("div", { class: "muted small", title: "the due date written on the Wise invoice" },
              `Wise says ${day(x.wise_due_on)}`) : null]),
          el("td", "num mo-amt", amt(x.amount, x.currency)),
          el("td", null, late),
          el("td", null, x.reminders
            ? [el("span", null, `${x.reminders}×`), el("div", "muted small", `last ${day(x.last_sent_on)}`)]
            : el("span", "muted", "not yet")),
          el("td", "mo-links", [
            x.url ? extLink(x.url, "Wise page", { class: "mo-link" }) : null,
            x.permalink ? extLink(x.permalink, "Email", { class: "mo-link" }) : null,
          ]),
        ]));
      });
      if (rows.length > 1 && ccys.size === 1) {
        tb.appendChild(el("tr", "mo-total", [
          el("td", { attrs: { colspan: "5" } }, ageFilter ? `Total, ${label.toLowerCase()}` : "Total owed"),
          el("td", "num mo-amt", amt(total / 100, [...ccys][0])),
          el("td", { attrs: { colspan: "3" } }),
        ]));
      }
      t.appendChild(tb);
      tableHost.appendChild(el("div", "mo-tablewrap", t));
    };
    drawTiles();
    drawTable();
    append(secInvoices, tiles, tableHost);
    if (others.length) {
      secInvoices.appendChild(notice("info", "Also open in other currencies (never converted or added to the"
        + " dollars above): " + others.map(([c, t]) => `${amt(t.amount, c)} on ${plural(t.count, "invoice")}`).join(", ") + "."));
    }
    if (usd && usd.unpriced) {
      secInvoices.appendChild(notice("warn", `${plural(usd.unpriced, "open invoice")} had no amount on its Wise page`
        + " — counted above, not added to the total."));
    }
    if ((inv.unverified || []).length) {
      secInvoices.appendChild(notice("warn", [
        el("b", null, `${plural(inv.unverified.length, "invoice link")} could not be read yet`),
        " — not counted above, because whether it is still open is not known: ",
        inv.unverified.map((u) => `${u.client || u.billed_to || "a client"}${u.period_label ? " (" + u.period_label + ")" : ""}`
          + `, sent ${day(u.issued_on)}`).join(" · "),
        ".",
      ]));
    }
  } else {
    secInvoices.appendChild(notice("warn", "The invoices table is not on this database, so open invoices are not"
      + " measured. The rest of this page is."));
  }
  wrap.appendChild(secInvoices);

  /* ── paid, not in the bank yet ── */
  const tItems = transit.items || [];
  append(secTransit,
    el("div", "mo-ch", [el("h3", "mo-h", "Paid, not in the bank yet"),
      el("span", "muted small", tItems.length ? fmt.usd2(transit.total) : "")]),
    tItems.length ? tItems.map((x) => el("div", "mo-item", [
      el("div", "mo-item-main", [
        el("div", "tt", [`${x.rail} → bank · `, el("b", null, amt(x.amount, x.currency))]),
        el("div", "why", `${x.client || x.payer || "A client"} paid on ${dayY(x.paid_on)}; not in the bank`
          + ` ${x.days_waiting != null ? `${plural(x.days_waiting, "day")} later` : "yet"}.`
          + (x.net != null ? ` ${fmt.usd2(x.net)} should land after ${x.rail}'s cut.` : "")),
        el("a", { href: opts.txHref({ what: "in", when: "m:" + String(x.paid_on).slice(0, 7), via: [x.rail] }),
          class: "mo-see small", on: { click: (e) => { e.preventDefault();
            opts.goTx({ what: "in", when: "m:" + String(x.paid_on).slice(0, 7), via: [x.rail] }); } } },
        "See the sale in Transactions"),
      ]),
      chip(x.days_waiting != null ? plural(x.days_waiting, "day") : "—", x.days_waiting > 14 ? "late-warn" : "late-no"),
    ])) : el("div", "mo-empty", (transit.unreadable || []).length
      ? "Nothing listed — but see below: a rail could not be read."
      : "Nothing on its way: every PayPal and Razorpay payment has reached the bank."),
    (transit.unreadable || []).length ? el("div", "mo-warnline small",
      `${transit.unreadable.join(" and ")} could not be read on this database — this list may be incomplete.`) : null,
    el("div", "muted small mo-src", "From the PayPal and Razorpay payment emails. A payment leaves this list"
      + " when its bank credit is paired to it."),
  );

  /* ── Upwork ── */
  const msRow = (x, tone, word, sub) => el("div", "mo-item", [
    el("div", "mo-item-main", [
      el("div", "tt", [x.seq ? `${x.who} · milestone ${x.seq} · ` : `${x.who} · `, el("b", null, fmt.usd2(x.usd))]),
      el("div", "why", sub(x)),
    ]),
    chip(word, tone),
  ]);
  const upBits = [el("div", "mo-ch", [el("h3", "mo-h", "Upwork"),
    el("span", "muted small", "agreed, not paid out yet")])];
  if (!up.available) {
    upBits.push(el("div", "mo-empty", "Not readable here — the Upwork contracts sync has not run on this database."));
  } else {
    const st = ms.stalled || [], op = ms.open || [], cl = ms.clearing || [];
    st.forEach((x) => upBits.push(msRow(x, "late-bad", "never funded",
      (y) => `the client set it and never put the money in escrow · its date was ${dayY(y.due)}`)));
    op.forEach((x) => upBits.push(msRow(x, "late-no", "funded",
      (y) => `funded and open${y.due ? ` · due ${dayY(y.due)}` : ""} — the money is in escrow`)));
    cl.forEach((x) => upBits.push(msRow(x, "late-ok", "released",
      (y) => `released${y.released ? ` ${dayY(y.released)}` : ""} — Upwork holds it a few days before it is an earning`)));
    if (!st.length && !op.length && !cl.length) {
      upBits.push(el("div", "mo-empty", "No milestone is waiting: nothing unfunded, open or clearing."));
    }
    const h = up.hours || {};
    upBits.push(el("div", "mo-hours small", Number(h.usd) > 0
      ? [el("b", null, fmt.usd2(h.usd)), ` of hours logged since ${dayY(h.since)}, not invoiced yet`
        + ` (Upwork invoices the week on Sunday) — your own entries, an estimate to the cent.`]
      : `No Upwork hours logged since ${dayY(h.since)} — nothing waiting to be invoiced.`));
  }
  append(secUpwork, ...upBits);

  /* ── paid this month ── */
  const paid = o.paid_this_month;
  const paidBits = [el("div", "mo-ch", [el("h3", "mo-h", `Paid in ${monthWords(o.month)}`),
    paid && paid.items.length && paid.totals.USD ? el("span", "muted small", fmt.usd2(paid.totals.USD.amount)) : null])];
  if (!paid) {
    paidBits.push(el("div", "mo-empty", "Not measured — the invoices table is not on this database."));
  } else {
    if (!paid.items.length) {
      paidBits.push(el("div", "mo-empty", `No invoice paid yet in ${monthWords(o.month)}.`));
    }
    paid.items.forEach((x) => paidBits.push(el("div", "mo-item", [
      el("div", "mo-item-main", [
        el("div", "tt", [`${x.client || x.customer_name || "A client"}${x.invoice_no ? " · " + x.invoice_no : ""} · `,
          el("b", null, amt(x.amount, x.currency))]),
        el("div", "why", (x.date_from === "ledger" ? `in the bank ${dayY(x.paid_on)}`
          : `Wise showed it paid on ${dayY(x.paid_on)}; not matched to a bank receipt yet`)
          + (x.period ? ` · for ${x.period}` : "")),
      ]),
      x.url ? extLink(x.url, "Wise page", { class: "mo-link" }) : null,
    ])));
    if (paid.unknown_date) {
      paidBits.push(el("div", "muted small mo-src", `${plural(paid.unknown_date, "earlier invoice")}`
        + ` ${paid.unknown_date === 1 ? "was" : "were"} already paid when the invoice reader first looked;`
        + " the day each was paid was not recorded, so they are counted in no month."));
    }
  }
  append(secPaid, ...paidBits);

  wrap.appendChild(el("div", "mo-grid", [secTransit, secUpwork]));
  wrap.appendChild(secPaid);
  wrap.appendChild(el("p", "muted small mo-foot",
    "Open invoices come from the invoices you sent (contact@ and inbox 02) and each one's Wise payment page —"
    + " an invoice leaves this page when Wise says it was paid. Late means past its due date (sent + the"
    + ` client's terms). Ledger through ${dayY(o.ledger_as_of)}. None of this is in revenue until it lands;`
    + " nothing here sends anything."));
}

/** the subtab badge: what is late (warn), else what is owed */
export function owedBadge(o) {
  if (!o || o.blocked || !o.invoices || !o.invoices.available) return null;
  const t = (o.invoices.totals || {}).USD;
  if (!t || !t.count) return null;
  const k = (n) => (n >= 1000 ? "$" + (n / 1000).toFixed(1).replace(/\.0$/, "") + "k" : "$" + Math.round(n));
  return t.late_count
    ? el("span", { class: "n warn", title: `${fmt.usd2(t.late_amount)} late of ${fmt.usd2(t.amount)} owed` }, k(t.late_amount) + " late")
    : el("span", { class: "n", title: `${fmt.usd2(t.amount)} owed, none late` }, k(t.amount));
}
