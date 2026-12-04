"""Week — "how did the week go?" (cockpit redesign phase 3, 2026-12-05).

Spec: etherwise-v3-cockpit-redesign-2026-12.md §2 (Week: five generated lines,
the scorecard, small charts, decisions waiting), §4 (the scorecard) and §5.8
"The week writes itself" — the board memo, automated; the last hand-written one
was 27 Aug. GET /api/week?week=<Monday YYYY-MM-DD>; bin/week-review writes the
same page as markdown every Monday 07:00 IST (reports/week-reviews/).

THE WEEK runs Monday to Sunday, IST. With no ?week= it is the last COMPLETE
week (Sunday-night hours land late, which is why the review is written on
Monday morning); this week so far is one click away and every earlier week is
reachable. A week that is not a Monday, has not started, or is older than any
record is refused with a 200 carrying {"error"} — never an empty page that
reads as "nothing happened".

THE FIVE LINES are written from the numbers by templates — no model call; the
same numbers always give the same words: money, owed, Upwork, delivery, client
automations. Every figure carries the page (and the filter) that lists its rows.
A figure not measured for that week says "—" and why, never 0. Two figures are
NOW figures by nature — what is owed and the likely month are read live — so
they say "as of" today, owed is shown for this week and the last complete one
only, and the saved review keeps what they said when it was written.

THE SCORECARD is home.scorecard(): the very builder Home's scorecard comes
from, over the chosen week and the 13 before it, so the two pages can never
disagree. The small charts are drawn from its rows (the UI), never re-counted.

DECISIONS WAITING ON YOU are read from business/STRATEGY.md's decision log and
the newest board memo — never written to. The rule is decisions()'s docstring.

His words on the goals (4 Dec): money is not judged weekly ("many client pay's
us every two weeks") — the money row is a rolling 4 weeks against $32.3k and
the month is judged on Home; "10 proposals is good. 3 posts is good"; "0
failing automations is difficult but let's figure out how to report every
failing automation without overwhelming" — the row is client automations
stuck more than 2 days, from Ops incidents.

READ-ONLY: query_only connections; no writes, nothing sent, no network. Money
figures come only from the Money tab's readers (through home._money and
data.money_transactions) — no SQL over `transactions` in this file.
"""
from __future__ import annotations

import re
import sqlite3
import statistics
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from core import config
from modules.cockpit import home

HISTORY = 13                              # the chosen week + the 13 weeks before it
FLOOR = date(2023, 1, 2)                  # no record of any kind is older than this
REVIEWS_DIR = config.WORKSPACE_ROOT / "reports" / "week-reviews"
BUSINESS_DIR = config.WORKSPACE_ROOT / "business"
COCKPIT_URL = f"http://{config.COCKPIT_HOST}:{config.COCKPIT_PORT}/"
IST = timedelta(hours=5, minutes=30)
REVIEW_HOUR = 7                           # Monday 07:00 IST (launchd/io.etherwise.v3.week-review)
_MON = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MONTH = ("January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December")


# ── words for numbers and days ────────────────────────────────────────────────
def _day(d: date) -> str:
    return f"{d.day} {_MON[d.month - 1]}"


def _span(a: date, b: date) -> str:
    """23–29 Nov · 30 Nov – 6 Dec · 29 Dec 2025 – 4 Jan 2026"""
    if a.year != b.year:
        return f"{_day(a)} {a.year} – {_day(b)} {b.year}"
    if a.month == b.month:
        return f"{a.day}–{b.day} {_MON[b.month - 1]}" if a != b else _day(b)
    return f"{_day(a)} – {_day(b)}"


def _usd(x, cents: bool = False) -> str:
    if x is None:
        return "—"
    v = abs(float(x))
    s = f"{v:,.2f}" if cents else f"{v:,.0f}"
    return ("−$" if float(x) < 0 and s.strip("0.,") else "$") + s


def _k(x) -> str:
    """$27.6k / $940 — the scorecard's own short form (viz.js money.k)."""
    if x is None:
        return "—"
    v = abs(float(x))
    s = (f"{v / 1000:.1f}".rstrip("0").rstrip(".") + "k") if v >= 1000 else f"{round(v):.0f}"
    return ("−$" if float(x) < 0 else "$") + s


def _h(x) -> str:
    """283.1 · 77 (hours, never '77.0')."""
    return f"{float(x):,.1f}".rstrip("0").rstrip(".")


def _s(n, one: str, many: Optional[str] = None) -> str:
    return one if n == 1 else (many or one + "s")


def _ordinal(n: int) -> str:
    return {2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh",
            8: "eighth", 9: "ninth", 10: "tenth"}.get(n, f"{n}th")


def _inv_no(no: Optional[str]) -> str:
    return re.sub(r"^INV-\d{4}-", "#", no or "") or "an invoice"


def _rel(p: Path) -> str:
    try:
        return str(Path(p).resolve().relative_to(config.WORKSPACE_ROOT.resolve()))
    except ValueError:
        return str(p)


# ── which week ────────────────────────────────────────────────────────────────
def pick_week(raw, today: date) -> Tuple[Optional[date], Optional[str]]:
    """(the Monday, None) or (None, why not). No ?week= is the last complete
    week; a week must be a Monday (IST weeks run Monday to Sunday), must have
    started, and must not be older than any record."""
    this_mon = home._monday(today)
    if raw is None or str(raw).strip() == "":
        return this_mon - timedelta(days=7), None
    s = str(raw).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return None, f"week must be the Monday that starts it, as YYYY-MM-DD — not {s[:24]!r}"
    try:
        d = date.fromisoformat(s)
    except ValueError:
        return None, f"{s} is not a date"
    if d.weekday() != 0:
        return None, (f"{s} is a {d.strftime('%A')}: weeks run Monday to Sunday (IST), so that"
                      f" week is the one starting {home._monday(d).isoformat()}")
    if d > this_mon:
        return None, f"the week of {s} has not started yet — this week began on {this_mon.isoformat()}"
    if d < FLOOR:
        return None, f"no record goes back to the week of {s} — the earliest is {FLOOR.isoformat()}"
    return d, None


def _nav(mon: Optional[date], today: date, reviews: Path) -> dict:
    this_mon = home._monday(today)
    last_full = this_mon - timedelta(days=7)
    recent = []
    for i in range(0, 17):
        m = this_mon - timedelta(weeks=i)
        e = m + timedelta(days=6)
        recent.append({"week": m.isoformat(), "label": _span(m, e),
                       "kind": "this" if i == 0 else ("last" if i == 1 else "past"),
                       "saved": (reviews / f"{m.isoformat()}.md").is_file()})
    return {
        "this_week": this_mon.isoformat(), "last_complete": last_full.isoformat(),
        "prev": (mon - timedelta(days=7)).isoformat() if mon and mon - timedelta(days=7) >= FLOOR else None,
        "next": (mon + timedelta(days=7)).isoformat() if mon and mon + timedelta(days=7) <= this_mon else None,
        "recent": recent, "floor": FLOOR.isoformat(),
    }


# ── the week's own reads (not on the scorecard) ───────────────────────────────
def _ro(db_path: Optional[Path]) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path or config.DB_PATH), timeout=10)
    conn.execute("PRAGMA query_only=ON")
    conn.row_factory = sqlite3.Row
    return conn


def _utc(s: Optional[str]) -> Optional[datetime]:
    """Ops' ISO UTC stamp -> naive UTC, parsed exactly as home._ops parses it."""
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "").split("+")[0])
    except Exception:                                        # noqa: BLE001
        return None


# Ops' own words for an incident that closed without anyone touching it
_BY_ITSELF = re.compile(r"clean run|runs came back", re.I)


def _automations(conn, mon: date, reg, now_utc: datetime) -> dict:
    """Client automations for one week, from Ops incidents — the scorecard's
    stuck-at-the-end predicate (home._ops) plus what came and went. A week that
    ended before the Ops sync first read is NOT MEASURED, as on Home."""
    if not home._has_table(conn, "ops_incidents"):
        return {"measured": False, "why": "the Ops incidents table does not exist yet"}
    first = conn.execute("SELECT MIN(first_seen_at) FROM ops_incidents").fetchone()[0]
    if not first:
        return {"measured": False, "why": "Ops has not been read yet"}
    try:
        first_utc = datetime.fromisoformat(first.replace("T", " ")[:19]) - IST
    except ValueError:
        first_utc = now_utc
    start = datetime.combine(mon, dtime.min) - IST
    end = min(datetime.combine(mon + timedelta(days=7), dtime.min) - IST, now_utc)
    since_day = (first_utc + IST).date()
    if end < first_utc:
        return {"measured": False, "since": since_day.isoformat(),
                "why": f"Ops incidents are read from {_day(since_day)}, so a week before that has no"
                       " record of what was stuck"}
    stuck_h = getattr(config, "OPS_INCIDENT_STUCK_HOURS", 48)
    stuck, new, closed, by_itself, ttr = [], 0, 0, 0, []
    for r in conn.execute("SELECT * FROM ops_incidents"):
        s = _utc(r["since"])
        if s is None:
            continue
        res = _utc(r["resolved_at"]) if r["resolved_at"] else None
        if s <= end - timedelta(hours=stuck_h) and (res is None or res > end):
            stuck.append(r)
        if start <= s < end:
            new += 1
        if res is not None and start <= res < end:
            closed += 1
            by_itself += 1 if _BY_ITSELF.search(r["closed_how"] or "") else 0
            ttr.append((res - s).total_seconds() / 60)
    by_client: Dict[str, dict] = {}
    for r in stuck:
        k = r["client_id"] or r["ops_client_id"] or "?"
        reg_name = (reg.by_id.get(r["client_id"]) or {}).get("name") if (reg and r["client_id"]) else None
        c = by_client.setdefault(k, {"name": reg_name or r["client_name"] or k, "stuck": 0,
                                     "registry_id": r["client_id"] if reg_name else None})
        c["stuck"] += 1
    return {"measured": True, "since": since_day.isoformat(), "stuck_hours": stuck_h,
            "stuck": len(stuck), "new": new, "closed": closed, "by_itself": by_itself,
            "median_minutes": round(statistics.median(ttr)) if ttr else None,
            "by_client": sorted(by_client.values(), key=lambda c: (-c["stuck"], c["name"]))}


def _drafts(conn, mon: date, upto: date) -> Optional[int]:
    """Proposal drafts the scanner wrote that week (scored_jobs.draft_proposal,
    by the IST day it was scored). Not measured before the first draft."""
    if not home._has_table(conn, "scored_jobs"):
        return None
    # one pass: per IST day (date() reads every timestamp shape this DB stores;
    # a raw string compare would not — CLAUDE.md, "Comparing two timestamps")
    by_day = conn.execute(
        "SELECT date(first_scored_at, '+330 minutes') d, COUNT(*) n FROM scored_jobs"
        " WHERE draft_proposal IS NOT NULL GROUP BY d").fetchall()
    days = [(r["d"], r["n"]) for r in by_day if r["d"]]
    if not days or min(d for d, _ in days) > upto.isoformat():
        return None
    return sum(n for d, n in days if mon.isoformat() <= d <= upto.isoformat())


def _hours_by_client(conn, mon: date, upto: date, reg) -> Optional[List[dict]]:
    """Ops hours that week per client — the rows the scorecard's hours figure
    sums (source='ops', live, by work day), so the clients add up to it."""
    if not home._has_table(conn, "hours_entries"):
        return None
    out = []
    for r in conn.execute(
            "SELECT client_id, MAX(space_name) space, SUM(duration_ms) ms FROM hours_entries"
            " WHERE source='ops' AND gone_at IS NULL AND COALESCE(work_day, '') BETWEEN ? AND ?"
            " GROUP BY client_id ORDER BY ms DESC", (mon.isoformat(), upto.isoformat())):
        cid = r["client_id"]
        name = (reg.by_id.get(cid) or {}).get("name") if (reg and cid) else None
        out.append({"client_id": cid if name else None, "name": name or r["space"] or cid or "No client",
                    "hours": round((r["ms"] or 0) / 3.6e6, 1)})
    return out


def _extras(db_path, mon: date, upto: date) -> dict:
    reg = home._registry()
    conn = _ro(db_path)
    try:
        return {"drafts": _drafts(conn, mon, upto),
                "hours_by_client": _hours_by_client(conn, mon, upto, reg),
                "automations": _automations(conn, mon, reg, datetime.utcnow())}
    finally:
        conn.close()


# ── the five lines ────────────────────────────────────────────────────────────
def _seg(t: str, page: Optional[str] = None, q: str = "", title: Optional[str] = None,
         dash: bool = False) -> dict:
    """One piece of a line: plain words, or a figure that opens the page (and
    the filter) that lists its rows."""
    s = {"t": t}
    if page:
        s["href"] = {"page": page, "q": q}
    if title:
        s["title"] = title
    if dash:
        s["dash"] = True
    return s


def _line(key: str, head: str, parts: List[dict], *, measured: bool, page: str, q: str = "",
          go: str = "") -> dict:
    return {"key": key, "head": head, "parts": parts, "measured": measured,
            "go": {"page": page, "q": q, "label": go or head},
            "text": "".join(p["t"] for p in parts)}


def _row(sc: dict, key: str) -> dict:
    return next(r for r in sc["rows"] if r["key"] == key)


def _window(sc: dict, size: int, back: int) -> dict:
    """The `size` weeks of a scorecard that end `back` weeks before its last."""
    stop = len(sc["weeks"]) - back
    start = max(0, stop - size)
    cut = (lambda xs: None if xs is None else list(xs[start:stop]))
    return {"weeks": cut(sc["weeks"]),
            "rows": [dict(r, values=cut(r["values"]), detail=cut(r.get("detail"))) for r in sc["rows"]]}


def _tx(a: date, b: date) -> str:
    """Money › Transactions, money in, paid between a and b (the rows behind it)."""
    return f"view=tx&what=in&when=custom&from={a.isoformat()}&to={b.isoformat()}"


def _hidden(key: str, head: str, money: dict, page: str, q: str = "") -> dict:
    reds = ", ".join(money.get("reds") or []) or "see Money"
    return _line(key, head, [_seg("—", dash=True),
                             _seg(f" hidden while the finance doctor is {money.get('doctor') or 'RED'}"
                                  f" ({reds}) — nothing here guesses.")],
                 measured=False, page=page, q=q)


def _line_money(sc: dict, wk: dict, now: dict, month_total) -> dict:
    head = "Money"
    if now.get("blocked"):
        return _hidden("money", head, now, "money")
    row = _row(sc, "money_4w")
    v4, goal = row["values"][-1], row["goal"]
    v1 = (row.get("detail") or [None])[-1]
    mon, upto, cur, today = wk["mon"], wk["upto"], wk["current"], wk["today"]
    if v4 is None or v1 is None:
        return _line("money", head, [_seg("—", dash=True),
                                     _seg(" not measured: the ledger holds no receipts that far back.")],
                     measured=False, page="money", q="view=tx")
    s4 = upto - timedelta(days=27)
    p = [_seg(_usd(v1), "money", _tx(mon, upto),
              f"{_usd(v1, True)} received {_span(mon, upto)}, net of refunds — Money › Transactions"),
         _seg(" came in so far this week" if cur else " came in that week"),
         _seg(f". The 4 weeks to {_day(upto)} brought "),
         _seg(_usd(v4), "money", _tx(s4, upto),
              f"{_usd(v4, True)} received {_span(s4, upto)}, net of refunds")]
    if goal:
        if cur:
            p.append(_seg(f" against the {_usd(goal)} goal"))
        elif v4 >= goal:
            p.append(_seg(f", above the {_usd(goal)} goal"))
        else:
            p.append(_seg(f" against the {_usd(goal)} goal — {_usd(goal - v4)} short"))
    p.append(_seg(". "))
    # the month the week ends in: closed (its total) or this month (as of today)
    me, target = upto.strftime("%Y-%m"), now.get("target") or 0
    name = _MONTH[int(me[5:7]) - 1]
    if me == today.strftime("%Y-%m"):
        mo, pr = now["month"], now["projection"]
        p += [_seg(f"{name} so far: "),
              _seg(_usd(mo["received"]), "money", "", "this month on the Money tab, to the cent"),
              _seg(f" of {_usd(target)} by {_day(today)}; likely month "),
              _seg(_usd(pr["likely"]), "home", "",
                   "received + open invoices + what your regular clients usually still pay (Home)"),
              _seg(f" — {_usd(pr['gap'])} short." if pr.get("gap") else " — on track.")]
    else:
        tot = month_total(me)
        p += [_seg(f"{name} closed at "),
              _seg(_usd(tot), "money", f"view=tx&what=in&when=m:{me}&basis=billed",
                   f"{_usd(tot, True)} — {name}'s money in, by the month it was billed (Money)")]
        if target and tot is not None:
            p.append(_seg(f" — {_usd(target - tot)} short of {_usd(target)}." if tot < target
                          else f", above the {_usd(target)} target."))
        else:
            p.append(_seg("."))
    return _line("money", head, p, measured=True, page="money", q=_tx(mon, upto),
                 go="Money › Transactions")


def _line_owed(wk: dict, now: dict, saved: bool) -> dict:
    head = "Owed to you"
    if now.get("blocked"):
        return _hidden("owed", head, now, "money", "view=owed")
    today = wk["today"]
    if not (wk["current"] or wk["mon"] == wk["last_full"]):
        return _line("owed", head, [
            _seg("—", dash=True),
            _seg(" not kept for past weeks: owed is read live, so it shows for this week and last"
                 " week only" + ("; the saved review for this week says what was owed then." if saved else "."))],
            measured=False, page="money", q="view=owed", go="Money › Owed to you")
    o, tr = now.get("owed") or {}, now.get("in_transit") or {}
    if not o.get("available"):
        return _line("owed", head, [_seg("—", dash=True),
                                    _seg(" not measured: the invoices rail has not read your sent invoices yet.")],
                     measured=False, page="money", q="view=owed", go="Money › Owed to you")
    if not o.get("count"):
        p = [_seg("Nothing", "money", "view=owed", "no open invoice the rail can see"),
             _seg(f" — every invoice the rail can see is paid, as of {_day(today)}.")]
    else:
        late = sorted((i for i in o["items"] if (i.get("days_late") or 0) > 0),
                      key=lambda i: -(i.get("days_late") or 0))
        p = [_seg(_usd(o["usd"], True), "money", "view=owed", "open invoices — Money › Owed to you"),
             _seg(f" on {o['count']} {_s(o['count'], 'invoice')}, as of {_day(today)}")]
        if late:
            names = ", ".join(f"{i['client']} {_inv_no(i.get('invoice_no'))} ({i['days_late']}"
                              f" {_s(i['days_late'], 'day')})" for i in late[:3])
            more = f" and {len(late) - 3} more" if len(late) > 3 else ""
            p += [_seg("; "), _seg(_usd(o["late_usd"], True), "money", "view=owed", "past their due date"),
                  _seg(f" of it late: {names}{more}.")]
        else:
            p.append(_seg("; none of it late."))
    if tr.get("usd"):
        rails = sorted({i.get("rail") for i in tr.get("items") or [] if i.get("rail")})
        p += [_seg(" "), _seg(_usd(tr["usd"], True), "money", "view=owed", "paid by the client, not in the bank yet"),
              _seg(" is paid and on its way" + (f" ({', '.join(rails)})." if rails else "."))]
    return _line("owed", head, p, measured=True, page="money", q="view=owed", go="Money › Owed to you")


def _under_streak(values: List, goal, current: bool) -> int:
    """How many weeks in a row, ending with the chosen one (the last full week
    when the chosen one is still running), sent fewer than the goal."""
    vals = values[:-1] if current else values
    n = 0
    for x in reversed(vals):
        if x is None or goal is None or x >= goal:
            break
        n += 1
    return n


def _line_upwork(sc: dict, wk: dict, drafts: Optional[int], streak: int) -> dict:
    head = "Upwork"
    prop, rep = _row(sc, "proposals"), _row(sc, "replies")
    v, goal = prop["values"][-1], prop["goal"]
    cold = (prop.get("detail") or [None])[-1]
    r = rep["values"][-1]
    cur = wk["current"]
    if v is None:
        return _line("sales", head, [_seg("—", dash=True), _seg(" not measured: no proposal on record goes back that far.")],
                     measured=False, page="pipeline", q="view=proposals", go="Sales › Proposals")
    p = [_seg(str(v), "pipeline", "view=proposals", "proposals sent that week — Sales › Proposals"),
         _seg(f" {_s(v, 'proposal')} sent" + (" so far" if cur else "") + f" against {goal}")]
    if cold is not None:
        p.append(_seg(f" ({cold} cold, {v - cold} {_s(v - cold, 'invitation')})"))
    # the streak is counted inside the 14 weeks this page holds; when every one
    # of them is under, say so rather than claim a number of weeks in a row
    whole = streak >= len(prop["values"]) - (1 if cur else 0)
    if streak >= 2 and whole:
        p.append(_seg(f" — every one of the {streak} {'full ' if cur else ''}weeks on this page was under {goal}"))
    elif cur and streak >= 2:
        p.append(_seg(f" — each of the last {streak} full weeks was under {goal}"))
    elif streak >= 2:
        p.append(_seg(f" — the {_ordinal(streak)} week in a row under {goal}"))
    p.append(_seg(". "))
    if r is not None:
        p += [_seg(str(r), "pipeline", "view=proposals", "clients who wrote back to a proposal that week"),
              _seg(f" {_s(r, 'client')} wrote back. ")]
    if drafts is None:
        p += [_seg("Drafts written: "), _seg("—", dash=True), _seg(" (no draft on record goes back that far).")]
    else:
        p += [_seg(str(drafts), "upwork", "view=jobs", "proposal drafts the scanner wrote that week — Upwork › Jobs"),
              _seg(f" {_s(drafts, 'draft')} written" + (" so far." if cur else " that week."))]
    return _line("sales", head, p, measured=True, page="pipeline", q="view=proposals", go="Sales › Proposals")


def _line_delivery(sc: dict, wk: dict, by_client: Optional[List[dict]]) -> dict:
    head = "Delivery"
    hrs, tasks = _row(sc, "hours"), _row(sc, "tasks")
    h, t = hrs["values"][-1], tasks["values"][-1]
    hp = hrs["values"][-2] if len(hrs["values"]) > 1 else None
    tp = tasks["values"][-2] if len(tasks["values"]) > 1 else None
    cur = wk["current"]
    before = "last week" if cur else "the week before"
    if h is None:
        return _line("delivery", head, [_seg("—", dash=True),
                                        _seg(" not measured: Ops holds no hours for that week.")],
                     measured=False, page="reports", q="view=hours", go="Client reports › Hours")
    p = [_seg(f"{_h(h)} h", "reports", "view=hours", "hours the team logged in Ops — Client reports › Hours"),
         _seg(" logged in Ops" + (" so far" if cur else "")
              + (f" ({_h(hp)} h {before})" if hp is not None else "") + "; ")]
    if t is None:
        p += [_seg("tasks finished: "), _seg("—", dash=True),
              _seg(" (tasks migrated from ClickUp carry no finish date)")]
    else:
        p += [_seg(str(t), "reports", "view=eow", "tasks marked done in Ops that week — Client reports"),
              _seg(f" {_s(t, 'task')} finished" + (f" ({tp} {before})" if tp is not None else ""))]
    top = [c for c in (by_client or []) if c["hours"] > 0][:3]
    if top:
        p.append(_seg(". Most hours: "))
        for i, c in enumerate(top):
            if i:
                p.append(_seg(" · "))
            if c["client_id"]:
                p.append(_seg(f"{c['name']} {_h(c['hours'])} h", "clients",
                              f"client={c['client_id']}&tab=delivery", f"Open {c['name']} › Delivery"))
            else:
                p.append(_seg(f"{c['name']} {_h(c['hours'])} h"))
    p.append(_seg("."))
    return _line("delivery", head, p, measured=True, page="reports", q="view=hours", go="Client reports › Hours")


def _line_automations(sc: dict, wk: dict, a: dict) -> dict:
    head = "Client automations"
    v = _row(sc, "automations_stuck")["values"][-1]
    cur = wk["current"]
    if v is None or not a.get("measured"):
        return _line("automations", head, [_seg("—", dash=True),
                                           _seg(" not measured: " + (a.get("why") or "Ops holds nothing for that week") + ".")],
                     measured=False, page="activity", go="Systems")
    days = round(a["stuck_hours"] / 24)
    p = [_seg(str(v), "activity", "", "client automations still failing 2 days after they started — Systems"),
         _seg(f" stuck more than {days} days " + ("right now" if cur else "when the week ended") + " (goal 0)")]
    shown = [c for c in a.get("by_client") or [] if c["stuck"]][:4]
    if v and shown:
        p.append(_seg(": "))
        for i, c in enumerate(shown):
            if i:
                p.append(_seg(", "))
            if c.get("registry_id"):
                p.append(_seg(f"{c['name']} {c['stuck']}", "clients",
                              f"client={c['registry_id']}&tab=automations", f"Open {c['name']} › Automations"))
            else:
                p.append(_seg(f"{c['name']} {c['stuck']}"))
        rest = len([c for c in a["by_client"] if c["stuck"]]) - len(shown)
        if rest > 0:
            p.append(_seg(f" and {rest} more"))
    p.append(_seg(". "))
    p += [_seg(str(a["new"]), "activity", "", "incidents that started that week (Ops)"),
          _seg(" new" + (" so far" if cur else " that week") + "; "),
          _seg(str(a["closed"]), "activity", "", "incidents that closed that week (Ops)"),
          _seg(f" closed ({a['by_itself']} fixed themselves after clean runs"
               + (f", median {_h(a['median_minutes'] / 60)} h to close" if a.get("median_minutes") is not None else "")
               + ").")]
    return _line("automations", head, p, measured=True, page="activity", go="Systems")


def _month_total_fn(db_path, now: dict):
    """A month's money in on the Money tab's month ladder: from Home's 13-month
    series (the same rows), else summed from data.money_transactions."""
    series = {m["m"]: m["in"] for m in (now.get("months") or [])}
    cache: Dict[str, float] = {}

    def total(ym: str) -> Optional[float]:
        if ym in series:
            return series[ym]
        if ym not in cache:
            from modules.cockpit import data
            rows = data.money_transactions(db_path).get("rows") or []
            cache[ym] = round(sum(r["u"] for r in rows if r.get("m") == ym and r["b"] in home.REVENUE), 2)
        return cache[ym]
    return total


# ── decisions waiting on you ──────────────────────────────────────────────────
# Read from business/STRATEGY.md's "## Decision log" (append-only: an entry
# lower in the file is later, whatever date it carries) and the newest file in
# business/board-memos/. Never written to.
#
# AN ITEM is a place in an entry that says something waits for him: a list
# marker whose list IS the decision ("DECISIONS put to the founder:", "RULINGS
# NEEDED:", "Open for the founder:", "Still open with the founder:", "Queued
# decision:", "Open question to the founder:") or a flag on the sentence it sits
# in ("(awaiting founder ruling)", "PENDING", "FOUNDER TO CONFIRM", "still
# undecided by the founder", "pending the founder's word"...).
#
# THE RULE (conservative — fewer true items beat more stale ones): an item stays
# open until a LATER entry on the SAME SUBJECT either records a ruling (his
# decision, answers, correction, "settled", "DECIDED", "hired", "(founder)" ...
# in its headline) or carries its own list of what still waits — the log
# restates what is open, so the newer list replaces the older one. The subject
# is the entry's lead tag, as the log writes it: "B2 — …", "B2/B3 — …", "B5 +
# hiring — …", "Hiring — …", "Website redesign — …", "BOARD MEMO 004 issued";
# a CORRECTION entry belongs to the entry it corrects. A memo's one decision on
# the table is merged with the log entry that issued the memo.
_ENTRY_RE = re.compile(r"^- (\d{4}-\d{2}-\d{2}) · ")
_LOG_HEADING = re.compile(r"^##\s+Decision log\b", re.I)
_WAIT_LIST = re.compile(
    r"\b(?:(?:DECISIONS|QUESTIONS) put to the founder|RULINGS NEEDED|Rulings needed"
    r"|Needs founder rulings?|OPEN FOR THE FOUNDER|OPEN for the founder|Open for the founder"
    r"|STILL OPEN with the founder|Still open with the founder|Queued decision(?: Q\d+)?"
    r"|Open question to the founder)\s*:")
_WAIT_FLAG = re.compile(
    r"\bawaiting (?:the )?founder(?:'s|’s)? (?:rulings?|decision|word)\b"
    r"|\bfounder ruling needed\b|\bPENDING\b|\bFOUNDER TO CONFIRM\b"
    r"|\b(?:still )?undecided by the founder\b|\bpending the founder(?:'s|’s) word\b"
    r"|\brulings pending\b|\bfounder approves STRATEGY changes\b")
_RULED = re.compile(
    r"\b(?:DECIDED|RULED|SETTLED|CONFIRMED|COMPLETE|APPROVED|ACCEPTED|REJECTED|SUPERSEDED|WITHDRAWN)\b"
    r"|\b(?:settled|ruled|saved|accepted|approved|rejects|rejected|keeps|hired|withdrawn|supersedes)\b"
    r"|\b[Ff]ounder(?:'s|’s)? (?:ruling|rulings|decision|answers?|direction|correction|instruction|rule|word)\b"
    r"|\((?:the )?founder\b"
    r"|\b[Ff]ounder: [\"“]")
_BET = re.compile(r"\bB([1-6])\b")
_BOUND = re.compile(r"[.?!](?=\s+[A-Z0-9\"“(\[①②③④⑤⑥⑦⑧⑨⑩]|\s*$)")


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("**", "").replace("`", "")).strip()


def _headline(raw: str) -> str:
    """The bold span that opens an entry, else its first sentence."""
    t = raw.lstrip()
    if t.startswith("**"):
        j = t.find("**", 2)
        if j > 2:
            return _clean(t[2:j])
    m = re.match(r"(.+?[.?!:])(?=\s|$)", t)
    return _clean((m.group(1) if m else t)[:240])


def _tags(headline: str) -> set:
    """The subject an entry is about, as the log writes it: the lead before
    " — " (bets B1–B6 by number, else each part's first word)."""
    lead = headline.split(" — ", 1)[0] if " — " in headline else headline
    tags = {f"b{n}" for n in _BET.findall(lead)}
    for part in re.split(r"\s*[+/&]\s*", lead):
        m = re.match(r"[^A-Za-z0-9]*([A-Za-z][A-Za-z0-9-]*)", part)
        if m and not _BET.fullmatch(m.group(1)):
            tags.add(m.group(1).lower())
    return tags


def log_entries(text: str) -> List[dict]:
    """The decision log, one dict per entry, in file order: date, line (the
    entry's first line, 1-based), headline, text (one line, markdown removed),
    tags (its subject), ruled (its headline records a ruling), waits (items)."""
    lines = text.splitlines()
    start = next((i for i, ln in enumerate(lines) if _LOG_HEADING.match(ln)), None)
    if start is None:
        return []
    stop = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    entries: List[dict] = []
    cur = None
    for i in range(start + 1, stop):
        ln = lines[i]
        m = _ENTRY_RE.match(ln)
        if m:
            cur = {"date": m.group(1), "line": i + 1, "raw": [(i + 1, ln[m.end():])]}
            entries.append(cur)
        elif cur is not None and not ln.startswith("#"):
            cur["raw"].append((i + 1, ln))
    parent = None
    for e in entries:
        raw = " ".join(t.strip() for _, t in e["raw"] if t.strip())
        e["headline"] = _headline(raw)
        pieces, starts, pos = [], [], 0
        for ln_no, t in e["raw"]:
            c = _clean(t)
            if not c:
                continue
            if pieces:
                pieces.append(" ")
                pos += 1
            starts.append((pos, ln_no))
            pieces.append(c)
            pos += len(c)
        e["text"], e["starts"] = "".join(pieces), starts
        first = (re.match(r"[^A-Za-z]*([A-Za-z]+)", e["headline"]) or [None, ""])[1].lower()
        if first == "correction" and parent is not None:
            e["tags"], e["parent"] = set(parent["tags"]), parent      # it corrects the entry above
        else:
            e["tags"], e["parent"] = _tags(e["headline"]), None
            parent = e
        bare = _WAIT_FLAG.sub(" ", _WAIT_LIST.sub(" ", e["headline"]))
        e["ruled"] = bool(_RULED.search(bare))
        e["waits"] = _waits(e)
        del e["raw"]
    return entries


def _line_of(e: dict, offset: int) -> int:
    ln = e["line"]
    for pos, no in e["starts"]:
        if pos > offset:
            break
        ln = no
    return ln


def _sentence(text: str, i: int) -> Tuple[int, int]:
    ends = [m.end() for m in _BOUND.finditer(text)]
    a = max((x for x in ends if x <= i), default=0)
    b = min((x for x in ends if x > i), default=len(text))
    return a, b


def _clause(text: str, a: int, b: int, i: int) -> str:
    """The ';'-separated part of text[a:b] holding position i (semicolons inside
    brackets do not split)."""
    depth, cuts = 0, [a]
    for k in range(a, b):
        ch = text[k]
        depth += 1 if ch in "([" else -1 if ch in ")]" else 0
        if ch == ";" and depth <= 0:
            cuts.append(k + 1)
    cuts.append(b)
    for x, y in zip(cuts, cuts[1:]):
        if x <= i < y:
            return text[x:y]
    return text[a:b]


def _trim(s: str, n: int = 240) -> str:
    s = s.strip(" ;,—-").strip()
    if len(s) <= n:
        return s
    cut = s[:n].rsplit(" ", 1)[0].rstrip(" ,;—-")
    return cut + "…"


def _waits(e: dict) -> List[dict]:
    text, head = e["text"], e["headline"]
    in_head = len(head) if text.startswith(head) else 0
    out, taken = [], set()
    for m in _WAIT_LIST.finditer(text):
        a, b = _sentence(text, m.start())
        body = text[m.end():b]
        # `src` is where the words shown begin: the file + line he is sent to
        out.append({"at": m.start(), "src": m.start(), "kind": "list",
                    "marker": m.group(0).rstrip(" :"), "text": _trim(body)})
        taken.add((a, b))
    for m in _WAIT_FLAG.finditer(text):
        a, b = _sentence(text, m.start())
        if (a, b) in taken:
            continue
        taken.add((a, b))
        marker = m.group(0)
        # "Cofounder position (awaiting founder ruling): (1) BUDGET …" — the list follows the colon
        j = m.end()
        opened = text[a:m.start()].count("(") - text[a:m.start()].count(")")
        if opened > 0:
            k = text.find(")", j)
            j = k + 1 if 0 <= k < b else j
        if text[j:j + 1] == ":" and text[j + 1:b].strip():
            body, src = text[j + 1:b], j + 1
        elif m.start() < in_head:
            # a flag on the headline: the headline is the decision (its "(awaiting
            # founder ruling)" bracket is the flag, not part of what to decide)
            body = re.sub(r"\s*\([^()]*" + re.escape(marker) + r"[^()]*\)", "", head)
            src = 0
        else:
            body = _clause(text, a, b, m.start())
            src = text.find(body, a) if body else a
        out.append({"at": m.start(), "src": max(0, src), "kind": "flag", "marker": marker,
                    "text": _trim(body)})
    out.sort(key=lambda w: w["at"])
    for w in out:
        w["line"] = _line_of(e, len(text) - len(text[w["src"]:].lstrip()))
    return out


def _memo(memos_dir: Path) -> Optional[dict]:
    """The newest board memo's one decision on the table."""
    try:
        files = sorted(p for p in memos_dir.glob("*.md") if re.match(r"\d{4}-\d{2}-\d{2}", p.name))
    except OSError:
        return None
    if not files:
        return None
    path = files[-1]
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return None
    h = next((i for i, ln in enumerate(lines)
              if re.match(r"^#{2,3}\s+(?:The\s+)?one decision\b", ln, re.I)), None)
    num = (re.search(r"memo-(\d+)", path.name) or [None, None])[1]
    out = {"file": path, "date": path.name[:10], "number": num, "line": None, "text": None}
    if h is None:
        return out
    i = h + 1
    while i < len(lines) and not lines[i].strip():
        i += 1
    para = []
    k = i
    while k < len(lines) and lines[k].strip() and not lines[k].startswith("#"):
        para.append(lines[k].strip())
        k += 1
    if not para:
        return out
    out["line"] = i + 1
    out["text"] = _trim(_headline(" ".join(para)), 260)
    return out


def decisions(business_dir: Optional[Path] = None, today: Optional[date] = None) -> dict:
    """Decisions waiting on him, newest first, each with its date, one line and
    the file + line it came from. See the rule above the regexes."""
    bdir = Path(business_dir or BUSINESS_DIR)
    today = today or datetime.now(config.TZ).date()
    path = bdir / "STRATEGY.md"
    rule = ("Read from business/STRATEGY.md's decision log and the newest board memo (never written"
            " to). An item stays here until a later entry on the same subject — B1–B6, Hiring,"
            " Website, the board memo… — records your ruling or restates what still waits.")
    try:
        text = path.read_text()
    except OSError as exc:
        return {"items": [], "found": 0, "settled": 0, "rule": rule,
                "error": f"cannot read {_rel(path)}: {exc.strerror or exc}"}
    entries = log_entries(text)
    if not entries:
        return {"items": [], "found": 0, "settled": 0, "rule": rule,
                "error": f"{_rel(path)} has no '## Decision log' entries this reader understands"}
    for idx, e in enumerate(entries):
        e["closed_by"] = next((L for L in entries[idx + 1:]
                               if (L["tags"] & e["tags"]) and (L["ruled"] or L["waits"])), None)
    memo = _memo(bdir / "board-memos")
    twin = None
    if memo and memo.get("text"):
        tag = f"memo {memo['number']}" if memo.get("number") else None
        for e in entries:
            if "board" in e["tags"] and e["waits"] and (
                    memo["file"].name in e["text"]
                    or (tag and tag in e["headline"].lower().replace("memo-", "memo "))):
                twin = e
    items, found = [], 0
    strategy_rel = _rel(path)
    for e in entries:
        ctx = (e.get("parent") or e)["headline"]
        for w in e["waits"]:
            found += 1
            if e["closed_by"] is not None:
                continue
            if e is twin:
                continue                      # shown once, from the memo, below
            items.append({"date": e["date"], "text": w["text"], "context": _trim(ctx, 150),
                          "file": strategy_rel, "line": w["line"], "tags": sorted(e["tags"]),
                          "marker": w["marker"], "kind": w["kind"], "also": []})
    if memo and memo.get("text"):
        open_ = twin["closed_by"] is None if twin is not None else not any(
            "board" in e["tags"] and e["date"] >= memo["date"] and (e["ruled"] or e["waits"])
            for e in entries)
        if twin is None:
            found += 1
        if open_:
            items.append({"date": memo["date"], "text": memo["text"],
                          "context": f"Board memo {memo['number'] or ''}: the one decision on the table".replace("  ", " "),
                          "file": _rel(memo["file"]), "line": memo["line"], "tags": ["board"],
                          "marker": "The one decision on the table", "kind": "memo",
                          "also": [{"file": strategy_rel, "line": twin["waits"][0]["line"]}] if twin else []})
    for it in items:
        try:
            it["age_days"] = (today - date.fromisoformat(it["date"])).days
        except ValueError:
            it["age_days"] = None
    items.sort(key=lambda it: (it["date"], it["line"] or 0), reverse=True)
    sources = [{"file": strategy_rel, "entries": len(entries)}]
    if memo:
        sources.append({"file": _rel(memo["file"]), "entries": 1 if memo.get("text") else 0})
    return {"items": items, "found": found, "settled": found - len(items), "rule": rule,
            "sources": sources, "error": None}


# ── the saved review ──────────────────────────────────────────────────────────
def _snapshot(reviews: Path, mon: date) -> dict:
    p = reviews / f"{mon.isoformat()}.md"
    due = datetime.combine(mon + timedelta(days=7), dtime(REVIEW_HOUR, 0))
    out = {"exists": False, "path": _rel(p), "due": due.isoformat(timespec="minutes")}
    if not p.is_file():
        return out
    try:
        st = p.stat()
        text = p.read_text(errors="replace")
    except OSError:
        return out
    out.update(exists=True, bytes=st.st_size, markdown=text[:200_000],
               saved_at=datetime.fromtimestamp(st.st_mtime, config.TZ).isoformat(timespec="minutes"))
    return out


# ── THE READER ────────────────────────────────────────────────────────────────
def week(db_path: Optional[Path] = None, *, week: Optional[str] = None, _today=None,
         _business: Optional[Path] = None, _reviews: Optional[Path] = None) -> dict:
    """GET /api/week — one week (Mon–Sun IST): five lines written from the
    numbers, the scorecard for that week and the 13 before it (Home's own
    builder), the decisions waiting on him, and the saved review if there is
    one. ?week= is the Monday; none = the last complete week."""
    today = home._today(_today)
    reviews = Path(_reviews) if _reviews else REVIEWS_DIR
    mon, err = pick_week(week, today)
    if err:
        return {"error": err, "as_of": today.isoformat(), "nav": _nav(None, today, reviews)}
    this_mon = home._monday(today)
    end = mon + timedelta(days=6)
    current = mon == this_mon
    upto = today if current else end
    # Home's own scorecard, as of today, reaching back far enough to hold the
    # chosen week and the 13 before it — then that window is cut out. A week
    # that is over reads the same whatever "today" is, so the window's values
    # are exactly what Home shows for those weeks (tests/test_week.py).
    back = (this_mon - mon).days // 7
    n = HISTORY + 1 + back
    parts = {"money": home._money(db_path, today, n_weeks=n), "ops": home._ops(db_path, today, n_weeks=n),
             "sales": home._sales(db_path, today, n_weeks=n)}
    sc = _window(home.scorecard(db_path, today, n, parts=parts), HISTORY + 1, back)
    prop = _row(sc, "proposals")
    streak = _under_streak(prop["values"], prop["goal"], current)
    now = parts["money"]
    extras = _extras(db_path, mon, upto)
    snap = _snapshot(reviews, mon)
    wk = {"mon": mon, "end": end, "upto": upto, "current": current, "today": today,
          "last_full": this_mon - timedelta(days=7)}
    lines = [
        _line_money(sc, wk, now, _month_total_fn(db_path, now)),
        _line_owed(wk, now, snap["exists"]),
        _line_upwork(sc, wk, extras["drafts"], streak),
        _line_delivery(sc, wk, extras["hours_by_client"]),
        _line_automations(sc, wk, extras["automations"]),
    ]
    return {
        "as_of": today.isoformat(),
        "ledger_as_of": now.get("as_of"),
        "week": {"start": mon.isoformat(), "end": end.isoformat(), "upto": upto.isoformat(),
                 "label": _span(mon, end), "current": current, "complete": not current,
                 "day": (upto - mon).days + 1, "last_complete": mon == wk["last_full"]},
        "nav": _nav(mon, today, reviews),
        "lines": lines,
        "scorecard": dict(sc, index=len(sc["weeks"]) - 1, partial=current),
        "automations": extras["automations"],
        "hours_by_client": (extras["hours_by_client"] or [])[:8],
        "decisions": decisions(Path(_business) if _business else BUSINESS_DIR, today),
        "snapshot": snap,
    }


# ── the same page as markdown (bin/week-review) ───────────────────────────────
def _md_part(p: dict) -> str:
    t = p["t"]
    h = p.get("href")
    if not h or p.get("dash"):
        return t
    url = f"{COCKPIT_URL}#/{h['page']}" + (f"?{h['q']}" if h.get("q") else "")
    return f"[{t}]({url})"


def _md_cell(row: dict, v) -> str:
    if v is None:
        return "—"
    return _k(v) if row["unit"] == "usd" else (_h(v) if isinstance(v, float) else str(v))


def markdown(payload: dict, written_at: Optional[datetime] = None) -> str:
    """The week's review as markdown — the Week page, from the same payload."""
    wk, sc = payload["week"], payload["scorecard"]
    written_at = written_at or datetime.now(config.TZ)
    mon, end = date.fromisoformat(wk["start"]), date.fromisoformat(wk["end"])
    title = f"Week of {_span(mon, end)}" + ("" if mon.year != end.year else f" {end.year}")
    out = [f"# {title}" + (" (so far)" if wk["current"] else ""), "",
           f"*Written by `bin/week-review` from the cockpit's own numbers on"
           f" {written_at.strftime('%a %d %b %Y, %H:%M')} IST — templates over the readers, no"
           f" model. \"—\" means not measured that week; 0 is a real zero. Owed to you and the"
           f" likely month are as of writing.*", "",
           "## The week in five lines", ""]
    for i, ln in enumerate(payload["lines"], 1):
        out.append(f"{i}. **{ln['head']}.** " + "".join(_md_part(p) for p in ln["parts"]).strip())
    weeks = [date.fromisoformat(w) for w in sc["weeks"]]
    head = ["", "Goal"] + [("**" if i == len(weeks) - 1 else "") + _day(w)
                           + (" (so far)" if (i == len(weeks) - 1 and wk["current"]) else "")
                           + ("**" if i == len(weeks) - 1 else "") for i, w in enumerate(weeks)]
    out += ["", "## The scorecard", "",
            f"Mon–Sun IST · the week of {_span(mon, date.fromisoformat(wk['end']))} and the 13 before it ·"
            " the same rows and values as Home.", "",
            "| " + " | ".join(head) + " |",
            "|---|---:|" + "---:|" * len(weeks)]
    for r in sc["rows"]:
        goal = "no goal" if r["goal"] is None else ((_k(r["goal"]) if r["unit"] == "usd" else str(r["goal"]))
                                                    if r["higher_is_better"] else f"≤ {r['goal']}")
        cells = [_md_cell(r, v) for v in r["values"]]
        cells[-1] = f"**{cells[-1]}**"
        out.append("| " + " | ".join([r["label"].replace("|", "/"), goal] + cells) + " |")
    dec = payload.get("decisions") or {}
    out += ["", "## Decisions waiting on you", ""]
    if dec.get("error"):
        out.append(f"Could not read the decision log: {dec['error']}.")
    elif not dec.get("items"):
        out.append("Nothing in the decision log or the newest board memo is waiting on you.")
    else:
        for it in dec["items"]:
            src = f"`{it['file']}:{it['line']}`" + "".join(f" · `{a['file']}:{a['line']}`" for a in it.get("also") or [])
            d = date.fromisoformat(it["date"])
            out.append(f"- **{_day(d)}** — {it['text']} — {src}")
        out += ["", f"*{dec.get('rule')} {dec.get('found', 0)} found, {dec.get('settled', 0)} settled since.*"]
    out += ["", "---", "",
            "Sources: Money (the Money tab's readers) · invoices (Owed to you) · Upwork proposals ·"
            " Ops hours, tasks and incidents · the LinkedIn tracker · business/STRATEGY.md and the"
            " newest board memo. Open the cockpit's Week page for the rows behind every figure.", ""]
    return "\n".join(out)
