"""Owed to you — Money › Owed to you (the cockpit redesign, phase 2, 2026-12-04).

GET /api/money/owed. The redesign review found it in one line: "Money he is
owed does not exist in the cockpit." The ledger records cash that ARRIVED; an
invoice that went out and was never paid, a PayPal payment still on its way
to the bank and an Upwork milestone nobody funded were on no screen at all
(spec §1.4, §5.3). This reader puts them on one page:

  1. open invoices — sent, not paid — with their aging  ← invoices.owed()
  2. paid by the client, not in the bank yet            ← paypal_mail.payments()
                                                           razorpay_mail.payments()
  3. Upwork milestones agreed and not paid out          ← data.money()['in_flight']
  4. invoices paid this month (the other side of 1)     ← the invoices table

ONE DEFINITION PER NUMBER. Each figure comes from the reader another screen
already uses — Home's "Owed to you" and "On its way" are these same calls —
so this page cannot disagree with them. No SQL over `transactions` is written
here: a second P&L that disagrees with Money teaches him to trust neither.
The one table this file reads itself is `invoices` (the invoices rail's own
store), for the paid list that `invoices.owed()` does not return.

DOCTOR-GATED like every Money read. data.money() runs the finance doctor; on
RED this returns the gate, what clears it, and NO figure.

Money stays integer minor units until the last step; floats are for the page.
Totals are per currency and never summed across currencies. A source that
could not be read says so (`unreadable`) — it never turns into a reassuring
empty list (UI law: "—" is not measured, 0 is a real zero).
"""
from __future__ import annotations

import importlib
from datetime import date
from pathlib import Path
from typing import Optional

# The page's four aging buckets, by days PAST DUE. invoices.owed() also splits
# 61-90 from 90+; this page folds both into one — his four are not due /
# 1-30 / 31-60 / 60+.
AGING = (("not_due", "Not due yet"), ("1_30", "1–30 days late"),
         ("31_60", "31–60 days late"), ("60_plus", "More than 60 days late"))

# Both mail rails book USD sales (their module docs: "X paid for your invoice"
# = that payer's USD revenue; Razorpay's merchant mail = USD revenue).
_TRANSIT_RAILS = (("paypal_mail", "PayPal"), ("razorpay_mail", "Razorpay"))

_PAID_COLUMNS = ("id", "url", "client_id", "billed_to", "customer_name", "invoice_no",
                 "period_label", "mailbox", "permalink", "issued_on", "due_on",
                 "amount_minor", "currency", "closed_seen_on", "paid_on", "paid_txn_key")


def aging_key(days_late) -> str:
    """not_due | 1_30 | 31_60 | 60_plus — the same edges as
    invoices.aging_bucket (inclusive upper bounds), 61+ folded together."""
    d = int(days_late or 0)
    if d <= 0:
        return "not_due"
    if d <= 30:
        return "1_30"
    if d <= 60:
        return "31_60"
    return "60_plus"


def _amount(minor) -> Optional[float]:
    """int minor -> 2dp float for the page; None stays None (not measured)."""
    from modules.finance import money as fmoney
    if minor is None:
        return None
    return round(float(fmoney.from_minor(int(minor))), 2)


def _days(a: str, b: str) -> Optional[int]:
    try:
        return (date.fromisoformat(a[:10]) - date.fromisoformat(b[:10])).days
    except (TypeError, ValueError):
        return None


def _registry():
    try:
        from core import registry
        return registry.load()
    except Exception:                       # a broken registry must not blank the page
        return None


def _name(reg, cid: Optional[str]) -> Optional[str]:
    if not cid:
        return None
    try:
        return ((reg.by_id.get(cid) or {}).get("name") if reg else None) or cid
    except Exception:                       # noqa: BLE001
        return cid


def _match(reg, payer: Optional[str]) -> Optional[str]:
    if not (reg and payer):
        return None
    try:
        return reg.match_name(payer)
    except Exception:                       # noqa: BLE001
        return None


def _has_invoices(conn) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='invoices'").fetchone())


def _open_invoices(conn, day: str, reg) -> dict:
    """invoices.owed(), reshaped for the page: the client's NAME, the page's
    four buckets, and per-currency totals in minor units until the end."""
    from modules.finance import invoices as inv
    o = inv.owed(conn, day)
    items, totals = [], {}
    for it in o.get("invoices", []):
        ccy = (it.get("currency") or "?").upper()
        key = aging_key(it.get("days_late"))
        late = int(it.get("days_late") or 0)
        due_in = _days(it["due_on"], day) if it.get("due_on") else None
        items.append({
            "id": it["id"], "invoice_no": it.get("invoice_no"),
            "client_id": it.get("client_id"), "client": _name(reg, it.get("client_id")),
            "billed_to": it.get("billed_to"), "customer_name": it.get("customer_name"),
            "period": it.get("period_label"), "subject": it.get("subject"),
            "mailbox": it.get("mailbox"),
            "sent_on": it.get("issued_on"), "last_sent_on": it.get("last_sent_on"),
            "due_on": it.get("due_on"), "wise_due_on": it.get("wise_due_on"),
            "due_in_days": due_in if due_in is not None and due_in >= 0 else None,
            "amount": _amount(it.get("amount_minor")), "amount_minor": it.get("amount_minor"),
            "currency": ccy, "days_late": late,
            "days_outstanding": it.get("days_outstanding"),
            "aging": key, "reminders": int(it.get("reminders") or 0),
            "url": it.get("url"), "permalink": it.get("permalink"),
            "state_checked_at": it.get("state_checked_at"), "check_error": it.get("check_error"),
        })
        t = totals.setdefault(ccy, {"minor": 0, "count": 0, "late_minor": 0, "late_count": 0,
                                    "unpriced": 0,
                                    "aging": {k: {"minor": 0, "count": 0} for k, _ in AGING}})
        minor = it.get("amount_minor")
        t["count"] += 1
        t["aging"][key]["count"] += 1
        if minor is None:                   # a link read open with no amount: counted, not summed
            t["unpriced"] += 1
            continue
        t["minor"] += minor
        t["aging"][key]["minor"] += minor
        if late > 0:
            t["late_minor"] += minor
            t["late_count"] += 1
    out_totals = {}
    for ccy, t in totals.items():
        out_totals[ccy] = {
            "amount": _amount(t["minor"]), "count": t["count"],
            "late_amount": _amount(t["late_minor"]), "late_count": t["late_count"],
            "unpriced": t["unpriced"],
            "aging": {k: {"amount": _amount(v["minor"]), "count": v["count"]}
                      for k, v in t["aging"].items()},
        }
    return {"available": True, "items": items, "totals": out_totals,
            "checked_at": o.get("oldest_check"),
            "unverified": [dict(u, client=_name(reg, u.get("client_id")))
                           for u in o.get("unverified", [])]}


def _paid_invoices(conn, month: str, reg) -> dict:
    """Invoices Wise says were PAID, dated, for `month` (YYYY-MM).

    The date is the strongest one known: the ledger receipt that paid it
    (`paid_on`, matched by invoices.match_payments), else the day a read first
    saw the link closed — but ONLY for an invoice a read had seen open (its
    amount is captured while open, so `amount_minor` set means it was). An
    invoice first seen already closed was paid on a day nobody recorded: it is
    counted in `unknown_date`, never put into the month the rail happened to
    first run in (13 of them on 4 Dec 2026, the first run)."""
    from modules.finance import invoices as inv
    cols = ", ".join(_PAID_COLUMNS)
    items, unknown, totals = [], 0, {}
    for r in conn.execute(
            f"SELECT {cols} FROM invoices WHERE state=? AND closed_reason='paid'"
            " ORDER BY issued_on, id", (inv.CLOSED,)):
        r = dict(r)
        if r.get("paid_on"):
            when, how = r["paid_on"][:10], "ledger"
        elif r.get("amount_minor") is not None and r.get("closed_seen_on"):
            when, how = r["closed_seen_on"][:10], "wise"
        else:
            unknown += 1
            continue
        if when[:7] != month:
            continue
        ccy = (r.get("currency") or "?").upper()
        items.append({
            "id": r["id"], "invoice_no": r.get("invoice_no"), "client_id": r.get("client_id"),
            "client": _name(reg, r.get("client_id")), "billed_to": r.get("billed_to"),
            "customer_name": r.get("customer_name"), "period": r.get("period_label"),
            "sent_on": r.get("issued_on"), "due_on": r.get("due_on"),
            "amount": _amount(r.get("amount_minor")), "amount_minor": r.get("amount_minor"),
            "currency": ccy, "paid_on": when, "date_from": how,
            "in_ledger": bool(r.get("paid_txn_key")), "seen_paid_on": r.get("closed_seen_on"),
            "url": r.get("url"), "permalink": r.get("permalink"),
        })
        t = totals.setdefault(ccy, {"minor": 0, "count": 0, "unpriced": 0})
        t["count"] += 1
        if r.get("amount_minor") is None:
            t["unpriced"] += 1
        else:
            t["minor"] += r["amount_minor"]
    items.sort(key=lambda x: (x["paid_on"], x["id"]), reverse=True)
    return {"month": month, "items": items, "unknown_date": unknown,
            "totals": {c: {"amount": _amount(t["minor"]), "count": t["count"],
                           "unpriced": t["unpriced"]} for c, t in totals.items()}}


def _in_transit(conn, day: str, reg) -> dict:
    """Sales the client has paid that have no bank landing paired yet. A rail
    that cannot be read is NAMED in `unreadable`, so the page never says
    "nothing waiting" when it simply could not look."""
    items, unreadable, minor_total = [], [], 0
    for mod_name, rail in _TRANSIT_RAILS:
        try:
            mod = importlib.import_module(f"modules.finance.{mod_name}")
            pays = mod.payments(conn)
        except Exception:                   # noqa: BLE001 — table/column absent on this DB
            unreadable.append(rail)
            continue
        for p in pays:
            if p.get("landing"):
                continue
            cid = _match(reg, p.get("payer"))
            minor = p.get("amount_minor")
            items.append({
                "rail": rail, "key": p.get("canonical_key"), "payer": p.get("payer"),
                "client_id": cid, "client": _name(reg, cid) or p.get("payer"),
                "paid_on": p.get("d"), "days_waiting": _days(day, p.get("d") or ""),
                "amount": _amount(minor), "amount_minor": minor, "currency": "USD",
                # PayPal knows its cut the moment it takes it; Razorpay's is
                # only known when the settlement lands
                "net": _amount(p.get("net_minor")) if p.get("net_minor") is not None else None,
            })
            minor_total += minor or 0
    items.sort(key=lambda x: (x["paid_on"] or "", x["key"] or ""))
    return {"items": items, "total": _amount(minor_total), "count": len(items),
            "unreadable": unreadable}


def owed(db_path: Optional[Path] = None, today: Optional[str] = None) -> dict:
    """GET /api/money/owed — everything that is his and not in the bank yet.

    `today` is a TEST clock, positional on purpose (server.QUERY_PARAMS: a URL
    can never set it)."""
    from modules.cockpit import data

    day = (today or data._ist_today())[:10]
    m = data.money(db_path, day)
    if m.get("blocked"):                    # the gate: what clears it, and no figure
        out = {"doctor": m.get("doctor") or "RED", "blocked": True,
               "reds": m.get("reds") or [],
               "note": m.get("note") or "Finance blocked — finance-doctor is RED; no"
                       " figures are shown until every invariant is GREEN."}
        if m.get("fixes"):
            out["fixes"] = m["fixes"]
        return out

    reg = _registry()
    conn = data._ro(db_path)
    try:
        has = _has_invoices(conn)
        invoices = _open_invoices(conn, day, reg) if has else {"available": False}
        paid = _paid_invoices(conn, day[:7], reg) if has else None
        transit = _in_transit(conn, day, reg)
    finally:
        conn.close()

    flight = m.get("in_flight") or {}
    return {
        "doctor": m.get("doctor") or "GREEN", "blocked": False,
        "as_of": day, "month": day[:7], "ledger_as_of": m.get("as_of"),
        "aging_buckets": [list(a) for a in AGING],
        "invoices": invoices,
        "paid_this_month": paid,
        "in_transit": transit,
        # the same object the This-month view draws "Money you are waiting on"
        # from — passed through untouched, so the two can never differ
        "upwork": {"available": bool(flight.get("available")),
                   "milestones": flight.get("milestones") if flight.get("available") else None,
                   "hours": flight.get("hours") if flight.get("available") else None},
    }
