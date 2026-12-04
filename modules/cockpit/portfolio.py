"""Clients — a portfolio, and a page per client (the cockpit redesign, phase 2,
2026-12-04). Spec: etherwise-v3-cockpit-redesign-2026-12.md §2, the Clients row:
"How is each account? Portfolio: health with reasons, 12 months, last 90 days +
share, owed, done (2 wks), automation fails (30 d), last contact, calls (14 d);
a page per client (overview, money, delivery, promises by call, automations)."

    GET /api/clients/portfolio                 -> portfolio()
    GET /api/clients/page?client=<registry id> -> client_page()

HEALTH IS EXPLAINABLE, AND IT FOLLOWS HIS RULE OF 27 AUG 2026: never call a
client "at risk" from receipts alone. Hermon pays a few days late, CMF invoices
twice a month, and Horizons' $0 month was unpaid invoices, not churn — so a drop
in payments is never more than Watch and always says "check invoices and
hours", with the invoices and hours beside it. `health()` is pure and every
rule that fires writes the reason it saw:

    Act     an invoice more than INVOICE_ACT_DAYS late · STUCK_ACT or more
            client automations stuck past config.OPS_INCIDENT_STUCK_HOURS
    Watch   an invoice 1..INVOICE_ACT_DAYS late · 1..STUCK_ACT-1 automations
            stuck · over SHARE_LINE % of the last 90 days (concentration) · the
            last 90 days under DROP_RATIO of the client's usual · no payment for
            QUIET_DAYS+ days while the client is still active
    Healthy none of those, and paid in the last 45 days, or new
    Quiet   none of those, and not paying now. Not "Healthy" — a client who
            stopped paying is not healthy — and not "at risk" either: the
            reason line says how long, and whether anything happened since.

ONE DEFINITION PER NUMBER — each figure comes from the reader another screen
already uses, so this page cannot disagree with it:
  * money       data.money_transactions() rows (the Money tab's own ladder),
                keyed by `w` — the client the Money page names — made a registry
                id; last 90 days and share exactly as Home's "Who pays you".
                No SQL over `transactions` is written here.
  * paying now  paid in the last 45 days (reactivation.PAYING_DAYS; spec §5.2)
  * owed        invoices.owed() — Home's and Money's "Owed to you"
  * hours/tasks Ops only: source='ops' AND gone_at IS NULL (Home's rule; tasks
                before the first dated finish in Ops are not measured)
  * automations ops_incidents with Home's stuck rule (OPS_INCIDENT_STUCK_HOURS)
  * promises    home._call_cards() (the Work board's one card per call), so
                only HIS are listed and the rest are counted (promise_lapse.owner)
  * how found   the registry (found_via / referred_by) + Sales' lifecycle reader
DOCTOR-GATED like Money and the old Clients tab: on RED, no figure at all.
Read-only: data._ro (PRAGMA query_only) everywhere.
"""
from __future__ import annotations

import re
import statistics
from collections import defaultdict
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from core import config

REVENUE = ("revenue", "refund")
UTC = timezone.utc

# ── the rules, in one place (the page's legend prints them from rules()) ─────
INVOICE_ACT_DAYS = 7        # an invoice more than this many days late -> Act (1..7: Watch)
STUCK_ACT = 3               # this many automations stuck, or more -> Act (fewer: Watch)
SHARE_LINE = 25.0           # % of the last 90 days -> Watch (his 25% line)
DROP_RATIO = 0.5            # the last 90 days under half the usual -> Watch
DROP_MIN_USUAL = 1000.0     # ...only when the usual 90 days is at least this
USUAL_DAYS = 180            # "usual" = the 180 days before the last 90, per 90 days
USUAL_MIN_DAYS = 60         # with less history than this there is no usual yet
QUIET_DAYS = 60             # no payment this long while still active -> Watch
WORK_DAYS = 30              # "still active": Ops hours or tasks, or an open invoice,
                            # in this many days (or contact, for a recent payer)
NEW_MAX_USD = 1000.0        # New: under this paid in all ("little or no money yet")
NEW_DAYS = 90               # ...first payment (if any) inside this many days, with
                            # work under way: Ops, an invoice, a contract, a call
STOPPED_DAYS = 120          # Watch group: stopped paying inside this window (4 months;
                            # longer ago is Sales' win-back list)
DELIVERY_DAYS = 14          # Done (2 wks)
CALL_DAYS = 14              # Calls (14 d)
INCIDENT_DAYS = 30          # Automations (30 d)
IDLE_CONTRACT_DAYS = 120    # More: Upwork contracts with nothing on them for 4+ months
TIMELINE_DAYS = 90          # the client page's "what's been happening"
OPEN_TASKS_CAP = 200        # the open-task list on a page (its count is the whole)

_WORDS = {2: ("Act", "bad"), 1: ("Watch", "warn"), 0: ("Healthy", "good")}


def _paying_days() -> int:
    from modules.upwork import reactivation
    return int(reactivation.PAYING_DAYS)


def _stuck_hours() -> float:
    return float(getattr(config, "OPS_INCIDENT_STUCK_HOURS", 48))


def rules() -> dict:
    """The thresholds — the page states the rules it applied, it does not
    paraphrase them."""
    return {"invoice_act_days": INVOICE_ACT_DAYS, "stuck_act": STUCK_ACT,
            "stuck_hours": _stuck_hours(), "share_line": SHARE_LINE,
            "drop_ratio": DROP_RATIO, "drop_min_usual": DROP_MIN_USUAL,
            "usual_days": USUAL_DAYS, "quiet_days": QUIET_DAYS, "work_days": WORK_DAYS,
            "paying_days": _paying_days(), "new_max_usd": NEW_MAX_USD, "new_days": NEW_DAYS,
            "stopped_days": STOPPED_DAYS, "delivery_days": DELIVERY_DAYS,
            "call_days": CALL_DAYS, "incident_days": INCIDENT_DAYS,
            "idle_contract_days": IDLE_CONTRACT_DAYS, "timeline_days": TIMELINE_DAYS}


# ── small helpers ─────────────────────────────────────────────────────────────
def _today(today: Optional[str]) -> date:
    if today:
        return date.fromisoformat(str(today)[:10])
    return datetime.now(config.TZ).date()


def _now_utc(today: Optional[str]) -> datetime:
    """The instant ages are measured from. A test clock is noon IST that day."""
    if today:
        return datetime.combine(_today(today), dtime(12, 0), config.TZ).astimezone(UTC)
    return datetime.now(UTC)


def _d(s) -> Optional[date]:
    try:
        return date.fromisoformat(str(s)[:10])
    except (TypeError, ValueError):
        return None


_FRAC = re.compile(r"\.(\d+)")


def _utc(ts) -> Optional[datetime]:
    """Any timestamp this database holds -> an aware UTC datetime, or None.
    It stores '…Z', '…+00:00', '…-05:00', '… 14:00:00' and 3- or 6-digit
    fractions; Python 3.9's fromisoformat takes neither 'Z' nor 5 digits. A
    stamp with no offset is UTC (the syncs' own clocks write UTC)."""
    s = str(ts or "").strip()
    if not s:
        return None
    if len(s) > 10 and s[10] == " ":
        s = s[:10] + "T" + s[11:]
    if s[-1:] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    m = _FRAC.search(s)
    if m:
        s = s[:m.start()] + "." + (m.group(1) + "000000")[:6] + s[m.end():]
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        dd = _d(s)
        if dd is None:
            return None
        dt = datetime.combine(dd, dtime(0, 0))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def _ist_day(dt: Optional[datetime]) -> Optional[str]:
    return dt.astimezone(config.TZ).date().isoformat() if dt else None


def _r2(x) -> float:
    return round(float(x or 0), 2)


def _cents(u) -> int:
    """A Money row's 2-dp dollars back to whole cents. They were integer minor
    units on the server, so this is exact; every sum here is made in cents."""
    return int(round(float(u or 0) * 100))


def _month_add(ym: str, n: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7]) + n
    while m > 12:
        y, m = y + 1, m - 12
    while m < 1:
        y, m = y - 1, m + 12
    return f"{y:04d}-{m:02d}"


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _ms_at(d: date) -> int:
    """Epoch ms of IST midnight opening day `d` (Ops' closed_ms is epoch ms)."""
    return int(datetime.combine(d, dtime(0, 0), config.TZ).timestamp() * 1000)


def _has_table(conn, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _registry():
    try:
        from core import registry
        return registry.load()
    except Exception:                       # noqa: BLE001 — a broken registry costs names, not the page
        return None


def _name(reg, key: Optional[str]) -> Optional[str]:
    if not key:
        return None
    if key.startswith("name:"):
        return key[5:]
    try:
        return (reg.canonical(key) if reg else None) or key
    except Exception:                       # noqa: BLE001
        return key


def _initials(name: str) -> str:
    words = [w for w in re.split(r"[\s\-_.,()]+", name or "") if w]
    return ("".join(w[0] for w in words[:2]) or "?").upper()


def _recorder(ref: str) -> str:
    r = (ref or "").lower()
    if r.startswith("fathom/fireflies-"):
        return "Fireflies"
    if r.startswith("fathom/clickup-"):
        return "ClickUp notetaker"
    return "Fathom" if r.startswith("fathom/") else (r.split("/")[0] or "call")


def _usd(x) -> str:
    v = float(x or 0)
    return f"${v:,.0f}" if float(v).is_integer() else f"${v:,.2f}"


def _k(x) -> str:
    v = float(x or 0)
    if abs(v) >= 1000:
        return ("−" if v < 0 else "") + f"${abs(v) / 1000:,.1f}k".replace(".0k", "k")
    return ("−" if v < 0 else "") + f"${abs(v):,.0f}"


def _dmy(d) -> str:
    dd = _d(d)
    return f"{dd.day} {dd.strftime('%b')}" if dd else "—"


def _hrs(h) -> str:
    return "—" if h is None else f"{h:g} h"


def _ago(days: Optional[int]) -> str:
    if days is None:
        return "never"
    if days <= 0:
        return "today"
    return "yesterday" if days == 1 else f"{days} days ago"


_VIA = {"email": "by email", "Slack": "on Slack", "Upwork message": "on Upwork", "call": "on a call"}


class _Who:
    """A ledger name (Money's `w`) -> its registry id, as the Money page made
    it: `w` IS the registry's canonical name for every registered client
    (data._client_key step 7), so match_name, then the billing/suffix index
    data._registry_id keeps. A name the registry does not hold stays a name
    ('name:<w>') — counted, never guessed onto a client."""

    def __init__(self, reg):
        self.reg = reg
        self.cache: Dict[str, str] = {}

    def __call__(self, w: Optional[str]) -> Optional[str]:
        if not w:
            return None
        if w not in self.cache:
            cid = None
            if self.reg is not None:
                try:
                    from modules.cockpit import data
                    cid = self.reg.match_name(w) or data._registry_id(w, self.reg)
                except Exception:           # noqa: BLE001
                    cid = None
            self.cache[w] = cid or ("name:" + w)
        return self.cache[w]


def _blank(key: str) -> dict:
    return {"key": key, "ledger_name": None, "rows": [], "life_c": 0, "months_c": defaultdict(int),
            "first_paid": None, "last_paid": None, "payments": 0, "v90_c": 0, "usual_c": 0,
            "via": {}, "invoices": [], "owed_items": [], "ops": {}, "auto": {}, "calls": [],
            "contact": {}, "contracts": [], "milestones": []}


def _touch(c: dict, channel: str, at: datetime, direction: Optional[str], what, link) -> None:
    """Keep the newest touch per channel, with its direction, what and link."""
    cur = c["contact"].get(channel)
    if cur is None or at > cur["_at"]:
        c["contact"][channel] = {"channel": channel, "_at": at, "at": _iso(at),
                                 "direction": direction, "what": (what or "")[:140] or None,
                                 "link": link}


# ── the facts, gathered once for every client ─────────────────────────────────
def _gather(db_path: Optional[Path], t: date, now: datetime) -> dict:
    """Everything both readers need, per client key (a registry id, or
    'name:<ledger name>' for a payer the registry does not hold). On doctor
    RED: {"blocked": True, ...} and nothing else is read."""
    from modules.cockpit import data

    tx = data.money_transactions(db_path)
    if tx.get("blocked"):
        return {"blocked": True, "doctor": tx.get("doctor") or "RED", "reds": tx.get("reds") or []}
    reg = _registry()
    who = _Who(reg)
    this_m = t.strftime("%Y-%m")
    months = [_month_add(this_m, -i) for i in range(12, -1, -1)]
    cut90 = t - timedelta(days=90)
    usual_lo = cut90 - timedelta(days=USUAL_DAYS)
    C: Dict[str, dict] = {}

    def client(key: str) -> dict:
        if key not in C:
            C[key] = _blank(key)
        return C[key]

    # ── money: the Money tab's rows, nothing re-derived ──────────────────────
    by90_name: Dict[str, int] = defaultdict(int)     # Home's concentration, keyed as Home keys it
    rows90_all: List[dict] = []                       # the rows behind the 90-day figure
    un = {"life_c": 0, "v90_c": 0, "n": 0, "n90": 0}
    ledger_as_of = None
    for r in tx.get("rows") or []:
        dt = _d(r.get("dt"))
        if dt and (ledger_as_of is None or dt > ledger_as_of):
            ledger_as_of = dt
        if r.get("b") not in REVENUE:
            continue
        cents = _cents(r.get("u"))
        key = who(r.get("w"))
        if dt and dt > cut90:
            by90_name[r.get("w") or "Unattributed"] += cents
            rows90_all.append(dict({k: r.get(k) for k in ("dt", "m", "b", "u", "s", "t", "d", "w")}, key=key))
        if key is None:
            un["life_c"] += cents
            un["n"] += 1
            if dt and dt > cut90:
                un["v90_c"] += cents
                un["n90"] += 1
            continue
        c = client(key)
        c["ledger_name"] = r.get("w")
        c["rows"].append(r)
        c["life_c"] += cents
        c["months_c"][r.get("m")] += cents
        if dt and dt > cut90:
            c["v90_c"] += cents
        elif dt and usual_lo < dt <= cut90:
            c["usual_c"] += cents
        if r.get("b") == "revenue" and cents > 0 and dt:
            c["payments"] += 1
            c["first_paid"] = min(c["first_paid"], dt) if c["first_paid"] else dt
            c["last_paid"] = max(c["last_paid"], dt) if c["last_paid"] else dt
            v = c["via"].setdefault(r.get("s") or "", {"s": r.get("s") or "", "n": 0,
                                                       "first": dt, "last": dt})
            v["n"] += 1
            v["first"], v["last"] = min(v["first"], dt), max(v["last"], dt)
    tot90_c = sum(v for v in by90_name.values() if v > 0)

    owed_total = {"usd_c": 0, "late_c": 0, "count": 0, "late_count": 0,
                  "unattributed": 0, "available": False, "items": []}
    ops_first_done = None
    unmatched_incidents = 0
    unattributed_calls14 = 0
    contract_client: Dict[str, Optional[str]] = {}
    conn = data._ro(db_path)
    try:
        # ── owed: invoices.owed() (Home's and Money's), and every invoice ─────
        if _has_table(conn, "invoices"):
            from modules.finance import invoices as inv
            owed_total["available"] = True
            for it in inv.owed(conn, t.isoformat()).get("invoices", []):
                if (it.get("currency") or "USD").upper() != "USD":
                    continue                # Home sums USD only, and so does this
                minor = it.get("amount_minor")
                late = int(it.get("days_late") or 0)
                owed_total["count"] += 1
                owed_total["usd_c"] += minor or 0
                if late > 0:
                    owed_total["late_c"] += minor or 0
                    owed_total["late_count"] += 1
                item = {"id": it.get("id"), "invoice_no": it.get("invoice_no"),
                        "period": it.get("period_label"), "issued_on": it.get("issued_on"),
                        "due_on": it.get("due_on"), "days_late": late,
                        "usd": _r2(minor / 100.0) if minor is not None else None,
                        "reminders": int(it.get("reminders") or 0),
                        "url": it.get("url"), "permalink": it.get("permalink"),
                        "client_id": it.get("client_id"), "billed_to": it.get("billed_to")}
                owed_total["items"].append(item)
                if not it.get("client_id"):
                    owed_total["unattributed"] += 1
                    continue
                client(it["client_id"])["owed_items"].append(item)
            for r in conn.execute(
                    "SELECT id, client_id, invoice_no, period_label, issued_on, due_on, amount_minor,"
                    " currency, state, closed_reason, closed_seen_on, paid_on, url, permalink"
                    " FROM invoices WHERE client_id IS NOT NULL AND state IN ('open','closed')"
                    " ORDER BY issued_on DESC, id"):
                client(r["client_id"])["invoices"].append(dict(r))

        # ── Ops: hours, tasks, sprints (source='ops' AND gone_at IS NULL) ────
        d14, d30 = t - timedelta(days=DELIVERY_DAYS - 1), t - timedelta(days=WORK_DAYS - 1)
        day_sql = "COALESCE(work_day, date(start_ms/1000,'unixepoch','+330 minutes'))"
        if _has_table(conn, "hours_entries"):
            for r in conn.execute(
                    f"SELECT client_id, MIN({day_sql}) first_day, MAX({day_sql}) last_day,"
                    f" SUM(CASE WHEN {day_sql} >= ? THEN duration_ms ELSE 0 END) ms14,"
                    f" SUM(CASE WHEN {day_sql} >= ? THEN duration_ms ELSE 0 END) ms30"
                    " FROM hours_entries WHERE source='ops' AND gone_at IS NULL"
                    " AND client_id IS NOT NULL GROUP BY client_id",
                    (d14.isoformat(), d30.isoformat())):
                client(r["client_id"])["ops"].update(
                    present=True, hours_present=True, first_day=r["first_day"], last_day=r["last_day"],
                    hours14=round((r["ms14"] or 0) / 3.6e6, 1), hours30=round((r["ms30"] or 0) / 3.6e6, 1))
        if _has_table(conn, "hours_tasks"):
            first = conn.execute(
                "SELECT MIN(closed_ms) FROM hours_tasks WHERE source='ops' AND gone_at IS NULL"
                " AND status_code='done' AND closed_ms IS NOT NULL").fetchone()[0]
            if first:
                ops_first_done = datetime.fromtimestamp(first / 1000, config.TZ).date()
            for r in conn.execute(
                    "SELECT client_id,"
                    " SUM(CASE WHEN status_code='done' AND closed_ms >= ? THEN 1 ELSE 0 END) done14,"
                    " SUM(CASE WHEN status_code='done' AND closed_ms >= ? THEN 1 ELSE 0 END) done30,"
                    " SUM(CASE WHEN COALESCE(status_code,'') != 'done' THEN 1 ELSE 0 END) open_n"
                    " FROM hours_tasks WHERE source='ops' AND gone_at IS NULL AND client_id IS NOT NULL"
                    " GROUP BY client_id", (_ms_at(d14), _ms_at(d30))):
                client(r["client_id"])["ops"].update(
                    present=True, tasks_present=True, tasks14=r["done14"] or 0, tasks30=r["done30"] or 0,
                    open_tasks=r["open_n"] or 0)
        if _has_table(conn, "hours_periods"):
            for r in conn.execute(
                    "SELECT list_id, list_name, client_id, starts_on, ends_on, url FROM hours_periods"
                    " WHERE source='ops' AND gone_at IS NULL AND client_id IS NOT NULL AND parse_ok=1"
                    " ORDER BY starts_on"):
                o = client(r["client_id"])["ops"]
                o["present"] = True
                if (r["starts_on"] or "") <= t.isoformat() <= (r["ends_on"] or ""):
                    o["sprint"] = dict(r)

        # ── automations: Ops incidents + the fleet (Home's stuck rule) ───────
        stuck_h = _stuck_hours()
        since30 = now - timedelta(days=INCIDENT_DAYS)
        if _has_table(conn, "ops_incidents"):
            for r in conn.execute("SELECT * FROM ops_incidents ORDER BY since"):
                r = dict(r)
                s = _utc(r.get("since"))
                is_open = r.get("resolved_at") is None
                if not r.get("client_id"):
                    if is_open or (s and s >= since30):
                        unmatched_incidents += 1          # Ops' client the registry does not hold
                    continue
                a = client(r["client_id"])["auto"]
                for k in ("n30", "stuck", "open"):
                    a.setdefault(k, 0)
                a["present"] = True
                age_h = (now - s).total_seconds() / 3600 if s else 0.0
                stuck = is_open and age_h >= stuck_h
                a["n30"] += 1 if (s and s >= since30) else 0
                a["open"] += 1 if is_open else 0
                if stuck:
                    a["stuck"] += 1
                    a.setdefault("oldest_stuck", _iso(s))        # rows come oldest first
                a.setdefault("rows", []).append(dict(r, _since=s, _age_h=age_h, _open=is_open, _stuck=stuck))
        if _has_table(conn, "ops_fleet"):
            for r in conn.execute(
                    "SELECT f.* FROM ops_fleet f WHERE f.client_id IS NOT NULL AND f.day ="
                    " (SELECT MAX(f2.day) FROM ops_fleet f2 WHERE f2.ops_client_id = f.ops_client_id)"):
                a = client(r["client_id"])["auto"]
                for k in ("n30", "stuck", "open"):
                    a.setdefault(k, 0)
                a["present"] = True
                a["fleet"] = dict(r)

        # ── calls: every recorded call (Fathom / Fireflies / ClickUp notetaker)
        cite_clients: Dict[str, set] = defaultdict(set)
        for r in conn.execute("SELECT source_cite, client_id FROM commitments WHERE client_id IS NOT NULL"):
            cite_clients[(r["source_cite"] or "").split(" @")[0].strip()].add(r["client_id"])
        call_cut = (t - timedelta(days=CALL_DAYS - 1)).isoformat()
        for r in conn.execute(
                "SELECT source_ref, client_id, title, occurred_dt FROM sources"
                " WHERE source_type='fathom' AND occurred_dt IS NOT NULL"):
            at = _utc(r["occurred_dt"])
            if not at:
                continue
            cid = r["client_id"]
            if not cid:                     # the call's own client, else its promises' — one, or none
                cands = cite_clients.get(r["source_ref"]) or set()
                cid = next(iter(cands)) if len(cands) == 1 else None
            day = _ist_day(at)
            if not cid:
                unattributed_calls14 += 1 if (day or "") >= call_cut else 0
                continue
            call = {"ref": r["source_ref"], "title": r["title"] or "Call", "at": _iso(at), "day": day,
                    "recorder": _recorder(r["source_ref"])}
            c = client(cid)
            c["calls"].append(call)
            _touch(c, "call", at, None, call["title"], None)

        # ── last contact: email, Slack, Upwork messages (+ the calls above) ──
        if _has_table(conn, "events"):
            for r in conn.execute(
                    "SELECT client_id, source, direction, ts, author, subject, permalink FROM events"
                    " WHERE state='mapped' AND client_id IS NOT NULL AND source IN ('email','slack')"):
                at = _utc(r["ts"])
                if not at:
                    continue
                if r["source"] == "slack":
                    ch, dr = "Slack", (r["direction"] or "").lower() or None
                elif (r["author"] or "").lower().endswith("@email.upwork.com"):
                    ch, dr = "Upwork message", "inbound"      # Upwork's mail about their message
                else:
                    ch, dr = "email", None
                _touch(client(r["client_id"]), ch, at, dr, r["subject"], r["permalink"])
        for r in conn.execute(
                "SELECT client_id, occurred_dt, title FROM sources WHERE source_type='email'"
                " AND client_id IS NOT NULL AND occurred_dt IS NOT NULL"):
            at = _utc(r["occurred_dt"])
            if at:
                _touch(client(r["client_id"]), "email", at, None, r["title"], None)
        for r in conn.execute(
                "SELECT t.client_id, lower(m.direction) dir, MAX(m.created_dt) last FROM messages m"
                " JOIN threads t ON t.id = m.thread_id WHERE t.client_id IS NOT NULL"
                " AND lower(COALESCE(m.direction,'')) IN ('inbound','outbound') GROUP BY 1, 2"):
            at = _utc(r["last"])
            if at:
                _touch(client(r["client_id"]), "Upwork message", at, r["dir"], None, None)

        # ── Upwork contracts, by client (the conversation's, else the label's)
        if _has_table(conn, "contracts"):
            for r in conn.execute(
                    "SELECT c.id, c.title, c.upwork_status, c.contract_type, c.start_dt,"
                    " c.client_company, t.client_id FROM contracts c"
                    " LEFT JOIN threads t ON t.id = c.thread_id"):
                cid = r["client_id"]
                if not cid and r["client_company"] and reg is not None:
                    try:
                        cid = data._registry_id(data._contract_client(r["client_company"]), reg)
                    except Exception:       # noqa: BLE001
                        cid = None
                contract_client[str(r["id"])] = cid
                if cid:
                    client(cid)["contracts"].append(dict(r))
    finally:
        conn.close()

    # Upwork milestones agreed and not paid out (Money's in-flight reader)
    try:
        flight = data._money_in_flight(db_path) or {}
    except Exception:                       # noqa: BLE001 — pre-033 DB
        flight = {}
    if flight.get("available"):
        for m in (flight.get("milestones") or {}).get("open") or []:
            cid = contract_client.get(str(m.get("contract_id")))
            if cid:
                client(cid)["milestones"].append(m)

    return {"blocked": False, "reg": reg, "C": C, "t": t, "now": now, "months": months,
            "tot90_c": tot90_c, "rows90_all": rows90_all,
            "un": un, "owed_total": owed_total, "ops_first_done": ops_first_done,
            "unmatched_incidents": unmatched_incidents, "unattributed_calls14": unattributed_calls14,
            "ledger_as_of": ledger_as_of}


# ── one client's facts, health and row ────────────────────────────────────────
def _facts(c: dict, g: dict) -> dict:
    """The plain facts health() and the grouping read — no presentation."""
    reg, t, now = g["reg"], g["t"], g["now"]
    key = c["key"]
    rid = None if key.startswith("name:") else key
    kind = None
    if reg is not None and rid:
        entry = reg.by_id.get(rid)
        if entry is not None:
            kind = "internal" if entry.get("no_match") else reg.kind(rid)
    since_paid = (t - c["last_paid"]).days if c["last_paid"] else None
    usual = None
    if c["first_paid"]:
        cut90 = t - timedelta(days=90)
        lo = max(cut90 - timedelta(days=USUAL_DAYS), c["first_paid"] - timedelta(days=1))
        span = (cut90 - lo).days
        if span >= USUAL_MIN_DAYS:          # too little history -> no usual, never a guess
            usual = _r2(c["usual_c"] / 100 * 90 / span)
    ops, a = c["ops"], c["auto"]
    fd = g["ops_first_done"]
    present = bool(ops.get("present"))
    hp, tp = bool(ops.get("hours_present")), bool(ops.get("tasks_present"))
    delivery = {
        # measured per figure: a client whose hours live on Upwork's tracker
        # can still have a task in Ops — its Ops hours are "not in Ops" (—),
        # not a zero
        "measured": present, "hours_measured": hp, "tasks_measured": tp,
        "hours14": ops.get("hours14", 0.0) if hp else None,
        "hours30": ops.get("hours30", 0.0) if hp else None,
        # a dated finish exists only since Ops went live: a window that opens
        # before the first one is NOT measured (Home's rule) — never a zero
        "tasks14": (ops.get("tasks14", 0) if tp and fd
                    and fd <= t - timedelta(days=DELIVERY_DAYS - 1) else None),
        "tasks30": (ops.get("tasks30", 0) if tp and fd
                    and fd <= t - timedelta(days=WORK_DAYS - 1) else None),
        "open_tasks": ops.get("open_tasks", 0) if tp else None,
        "last_day": ops.get("last_day"),
        "sprint": ({k: ops["sprint"].get(k) for k in ("list_id", "list_name", "starts_on", "ends_on", "url")}
                   if ops.get("sprint") else None),
    }
    autos = {"measured": bool(a.get("present")),
             "n30": a.get("n30", 0) if a.get("present") else None,
             "open": a.get("open", 0) if a.get("present") else None,
             "stuck": a.get("stuck", 0) if a.get("present") else None,
             "oldest_stuck": a.get("oldest_stuck"),
             "stuck_names": [x.get("automation_name") for x in a.get("rows", []) if x["_stuck"]][:6]}
    items = sorted(c["owed_items"], key=lambda x: (-(x["days_late"] or 0), x["issued_on"] or ""))
    owed = {"usd": _r2(sum(_cents(x["usd"]) for x in items if x["usd"] is not None) / 100),
            "late_usd": _r2(sum(_cents(x["usd"]) for x in items
                                if x["usd"] is not None and x["days_late"] > 0) / 100),
            "count": len(items), "late_count": sum(1 for x in items if x["days_late"] > 0),
            "max_days_late": max([x["days_late"] for x in items] or [0]), "items": items,
            # has the invoices rail ever seen one of theirs? No -> "nothing owed"
            # is not measured (billed on Upwork/Stripe, or by PDF), never $0
            "seen": bool(c["invoices"]) or bool(items)}
    touches = sorted(c["contact"].values(), key=lambda x: x["_at"], reverse=True)
    contact_days = (now - touches[0]["_at"]).days if touches else None
    call_cut = (t - timedelta(days=CALL_DAYS - 1)).isoformat()
    calls14 = [x for x in c["calls"] if (x["day"] or "") >= call_cut]
    new_contracts = [x for x in c["contracts"]
                     if (x.get("upwork_status") or "") in ("ACTIVE", "PENDING", "PAUSED")
                     and (_d(x.get("start_dt")) or date.min) >= t - timedelta(days=NEW_DAYS)]

    # what says the client is still active — Ops work or an open invoice is
    # hard evidence; contact counts too, but only for a recent payer (a lead
    # emailing a year after the last job is a sales conversation, not a client
    # who owes us a payment)
    hard, soft = [], []
    if (delivery["hours30"] or 0) > 0:
        hard.append(f"{_hrs(delivery['hours30'])} logged in Ops in {WORK_DAYS} days")
    if (delivery["tasks30"] or 0) > 0:
        n = delivery["tasks30"]
        hard.append(f"{n} task{'s' if n != 1 else ''} finished in {WORK_DAYS} days")
    if owed["count"]:
        hard.append(f"{owed['count']} invoice{'s' if owed['count'] != 1 else ''} open")
    if contact_days is not None and contact_days <= WORK_DAYS:
        soft.append(f"in touch {_ago(contact_days)} {_VIA.get(touches[0]['channel'], '')}".strip())
    active = hard + (soft if (hard or (since_paid is not None and since_paid <= STOPPED_DAYS)) else [])

    paying = since_paid is not None and since_paid <= _paying_days()
    first_recent = c["first_paid"] is None or (t - c["first_paid"]).days <= NEW_DAYS
    underway = (((delivery["hours30"] or 0) > 0 or (delivery["tasks30"] or 0) > 0
                 or delivery["sprint"] is not None)
                or owed["count"] > 0 or bool(new_contracts) or bool(c["milestones"]) or bool(calls14))
    life = _r2(c["life_c"] / 100)
    new = (not paying and kind == "client" and life < NEW_MAX_USD and first_recent and underway)
    return {
        "rid": rid, "kind": kind, "life": life, "first_paid": c["first_paid"], "last_paid": c["last_paid"],
        "since_paid": since_paid, "v90": _r2(c["v90_c"] / 100),
        "share": round(100 * c["v90_c"] / g["tot90_c"], 1) if g["tot90_c"] and c["v90_c"] > 0 else 0.0,
        "usual": usual, "owed": owed, "invoices_seen": bool(c["invoices"]),
        "delivery": delivery, "autos": autos, "active": active,
        "paying": paying, "new": new, "new_ish": paying and life < NEW_MAX_USD and first_recent,
        "milestones": c["milestones"], "calls14": sorted(calls14, key=lambda x: x["at"] or "", reverse=True),
        "touches": touches, "contact_days": contact_days, "new_contracts": new_contracts,
    }


def health(f: dict) -> dict:
    """{"level", "word", "tone", "reasons": [{"level", "kind", "text"}]} from a
    client's facts. Pure. Every rule that fires says what it saw; a drop in
    payments is never more than Watch and always says check invoices and hours."""
    R: List[dict] = []

    def add(level, kind, text):
        R.append({"level": level, "kind": kind, "text": text})

    owed = f["owed"]
    for it in owed["items"]:
        no = (it.get("invoice_no") or "").replace("INV-2627-", "#") or "an invoice"
        amt = _usd(it["usd"]) if it.get("usd") is not None else "(amount not read)"
        late = it.get("days_late") or 0
        if late > INVOICE_ACT_DAYS:
            add(2, "invoice", f"{no} {amt} is {late} days late")
        elif late > 0:
            add(1, "invoice", f"{no} {amt} is {late} day{'s' if late != 1 else ''} late")
        else:
            add(0, "invoice", f"{no} {amt} due {_dmy(it.get('due_on'))}")

    a = f["autos"]
    if a["measured"] and (a["stuck"] or 0) > 0:
        n = a["stuck"]
        oldest = (f", oldest since {_dmy(_ist_day(_utc(a['oldest_stuck'])))}"
                  if a.get("oldest_stuck") else "")
        add(2 if n >= STUCK_ACT else 1, "automations",
            f"{n} automation{'s' if n != 1 else ''} stuck more than {_stuck_hours() / 24:g} days{oldest}")

    if f["share"] > SHARE_LINE:
        add(1, "share", f"{f['share']:g}% of your last 90 days — over your {SHARE_LINE:g}% line")

    usual = f.get("usual")
    since = f.get("since_paid")
    # a DROP is money still coming, less of it. Nothing at all in 90 days is a
    # stop, which the quiet rule below judges — with the activity beside it
    if (usual is not None and usual >= DROP_MIN_USUAL and 0 < f["v90"] < DROP_RATIO * usual):
        bits = []
        if owed["count"]:
            bits.append(f"{owed['count']} invoice{'s' if owed['count'] != 1 else ''} open, {_usd(owed['usd'])}")
        elif not f.get("invoices_seen"):
            bits.append("none of their invoices is in the invoices rail")
        else:
            bits.append("no invoice open")
        d = f["delivery"]
        bits.append(f"{_hrs(d['hours30'])} logged in Ops in {WORK_DAYS} days" if d.get("hours_measured")
                    else "hours not in Ops")
        add(1, "drop", f"payments down — {_k(f['v90'])} in the last 90 days against a usual {_k(usual)}:"
                       f" check invoices and hours ({'; '.join(bits)})")

    if since is not None and since >= QUIET_DAYS and f["active"]:
        add(1, "quiet", f"no payment for {since} days while still active ({'; '.join(f['active'])})"
                        " — check invoices and hours")

    # the state of the money, always — a chip that says Watch for a stuck
    # automation should still say when they last paid
    if f.get("new"):
        if f["first_paid"] is None:
            tail = ""
            if f.get("milestones"):
                m0 = f["milestones"][0]
                tail = f" — Upwork milestone {_usd(m0.get('usd'))} {str(m0.get('state') or 'open').lower()}"
            add(0, "new", "new — no payment yet" + tail)
        else:
            add(0, "new", f"new — first paid {_dmy(f['first_paid'])}")
    elif f.get("paying"):
        if f.get("new_ish"):
            add(0, "paid", f"new — first paid {_dmy(f['first_paid'])}, last {_dmy(f['last_paid'])}")
        else:
            line = f"last paid {_dmy(f['last_paid'])} ({_ago(since)})"
            if usual and not any(r["kind"] == "drop" for r in R):     # the drop line already says it
                line += f" · {_k(f['v90'])} in 90 days, usual {_k(usual)}"
            add(0, "paid", line)
    elif since is not None:
        if not any(r["kind"] == "quiet" for r in R):
            add(0, "paid", f"last paid {_dmy(f['last_paid'])}, {since} days ago — "
                + (f"still active ({'; '.join(f['active'])}); flagged at {QUIET_DAYS} days"
                   if f["active"] else "no hours, invoice or contact since"))
    else:
        add(0, "paid", "nothing paid on the ledger yet")

    level = max([r["level"] for r in R] or [0])
    prio = {"new": 0, "paid": 0}
    R.sort(key=lambda r: (-r["level"], prio.get(r["kind"], 1)))
    if level == 0 and not f.get("new") and not f.get("paying"):
        word, tone = "Quiet", "none"
    else:
        word, tone = _WORDS[level]
    return {"level": level, "word": word, "tone": tone, "reasons": R}


def _group(f: dict, h: dict) -> Optional[str]:
    """paying | new | watch | None (a past client: the More footer, win-back)."""
    if f["paying"]:
        return "paying"                     # a payer the registry lacks shows here too: the money is real
    if f["new"]:
        return "new"
    if f["kind"] != "client":
        return None                         # former, prospect, internal, unregistered, or an id it lost
    a = f["autos"]
    failing = a["measured"] and ((a["n30"] or 0) > 0 or (a["stuck"] or 0) > 0)
    stopped = f["since_paid"] is not None and f["since_paid"] <= STOPPED_DAYS
    worked = f["life"] > 0 and any(not x.startswith("in touch") for x in f["active"])
    if h["level"] >= 1 or failing or stopped or worked:
        return "watch"
    return None


def _row(c: dict, g: dict) -> dict:
    """The portfolio row for one client — the same object heads its page."""
    f = _facts(c, g)
    h = health(f)
    key, reg = c["key"], g["reg"]
    name = _name(reg, key) or c.get("ledger_name") or key
    contact = None
    if f["touches"]:
        top = f["touches"][0]
        contact = {k: top[k] for k in ("channel", "at", "direction", "what", "link")}
        contact["days"] = f["contact_days"]
        contact["channels"] = [{k: x[k] for k in ("channel", "at", "direction", "what", "link")}
                               for x in f["touches"]]
    cut90 = g["t"] - timedelta(days=90)
    rows90 = sorted(({k: r.get(k) for k in ("dt", "m", "b", "u", "s", "t", "d")}
                     for r in c["rows"] if (_d(r.get("dt")) or date.min) > cut90),
                    key=lambda r: (r["dt"] or "", r["u"] or 0), reverse=True)
    return {
        "id": f["rid"], "key": key, "name": name, "ledger_name": c.get("ledger_name"),
        "initials": _initials(name), "kind": f["kind"] or ("unregistered" if not f["rid"] else None),
        "group": _group(f, h), "health": h,
        "pays_via": sorted(({"s": v["s"], "n": v["n"], "first": v["first"].isoformat(),
                             "last": v["last"].isoformat()} for v in c["via"].values()),
                           key=lambda v: v["last"], reverse=True),
        "months": [{"m": m, "usd": _r2(c["months_c"].get(m, 0) / 100)} for m in g["months"]],
        "lifetime": f["life"], "payments": c["payments"],
        "first_paid": c["first_paid"].isoformat() if c["first_paid"] else None,
        "last_paid": c["last_paid"].isoformat() if c["last_paid"] else None,
        "days_since_paid": f["since_paid"],
        "v90": f["v90"], "share90": f["share"], "usual90": f["usual"], "rows90": rows90,
        "owed": f["owed"], "delivery": f["delivery"],
        "automations": dict(f["autos"], fleet=_fleet(c["auto"].get("fleet"))),
        "contact": contact,
        "calls14": {"n": len(f["calls14"]), "rows": f["calls14"]},
        "milestones": [{k: m.get(k) for k in ("who", "usd", "due", "state", "seq", "contract_id")}
                       for m in c["milestones"]],
        "active": f["active"],
    }


def _fleet(r: Optional[dict]) -> Optional[dict]:
    if not r:
        return None
    return {k: r.get(k) for k in ("day", "ops_client_id", "client_name", "automations", "runs",
                                  "failed_runs", "needs_attention", "uptime", "quota_pct",
                                  "projected_pct", "risk", "status", "plan", "synced_at")}


def _blocked(g: dict) -> dict:
    return {"doctor": g.get("doctor") or "RED", "blocked": True, "reds": g.get("reds") or [],
            "note": "Client economics are hidden while the finance doctor is RED — the same gate"
                    " as Money. Run bin/finance-doctor for the failing invariant."}


# ── the portfolio ─────────────────────────────────────────────────────────────
def portfolio(db_path: Optional[Path] = None, today: Optional[str] = None) -> dict:
    """GET /api/clients/portfolio — every account, grouped Paying now · New ·
    Watch, with a short More footer. `today` is a TEST clock, positional so no
    URL can set it (server.QUERY_PARAMS forwards keyword-only params only)."""
    t = _today(today)
    g = _gather(db_path, t, _now_utc(today))
    if g.get("blocked"):
        return _blocked(g)
    rows = [_row(c, g) for c in g["C"].values()]
    groups: Dict[str, List[dict]] = {"paying": [], "new": [], "watch": []}
    past = 0
    for r in rows:
        if r["group"] in groups:
            groups[r["group"]].append(r)
        elif r["id"] and r["lifetime"] > 0 and r["kind"] in ("client", "former"):
            past += 1
    groups["paying"].sort(key=lambda r: (-r["v90"], -r["lifetime"], r["name"]))
    groups["new"].sort(key=lambda r: (-(r["delivery"]["hours30"] or 0), r["name"]))
    groups["watch"].sort(key=lambda r: (-r["health"]["level"], r["days_since_paid"] or 10 ** 6, r["name"]))
    shares = sorted((r for r in rows if r["share90"] > 0), key=lambda r: -r["share90"])
    ot = g["owed_total"]
    names = {r["key"]: r["name"] for r in rows}
    reg = g["reg"]
    return {
        "doctor": "GREEN", "blocked": False, "as_of": t.isoformat(),
        "ledger_as_of": g["ledger_as_of"].isoformat() if g["ledger_as_of"] else None,
        "rules": rules(),
        "kpis": {
            "paying_now": len(groups["paying"]),
            "v90_total": _r2(g["tot90_c"] / 100),
            # the rows behind it (Money's own), newest first, each named
            "v90_rows": sorted((dict(r, who=names.get(r["key"]) or r.get("w") or "Unattributed",
                                     id=None if not r["key"] or r["key"].startswith("name:") else r["key"])
                                for r in g["rows90_all"]),
                               key=lambda r: (r["dt"] or "", r["u"] or 0), reverse=True),
            "owed": {"available": ot["available"], "usd": _r2(ot["usd_c"] / 100),
                     "late_usd": _r2(ot["late_c"] / 100), "count": ot["count"],
                     "late_count": ot["late_count"], "unattributed": ot["unattributed"],
                     "items": [dict(x, client=_name(reg, x["client_id"]) if x.get("client_id") else None)
                               for x in sorted(ot["items"], key=lambda x: (-(x["days_late"] or 0),
                                                                          x["issued_on"] or ""))]},
            "concentration": {"share": round(sum(r["share90"] for r in shares[:2]), 1),
                              "names": [r["name"] for r in shares[:2]],
                              "over_line": [r["name"] for r in shares if r["share90"] > SHARE_LINE],
                              "rows": [{"id": r["id"], "name": r["name"], "v90": r["v90"], "share": r["share90"]}
                                       for r in shares]},
        },
        "groups": [
            {"id": "paying", "label": "Paying now", "hint": f"paid in the last {_paying_days()} days",
             "clients": groups["paying"]},
            {"id": "new", "label": "New", "hint": "work under way, little or no money yet",
             "clients": groups["new"]},
            {"id": "watch", "label": "Watch", "hint": "automations failing, or gone quiet",
             "clients": groups["watch"]},
        ],
        "more": _more(db_path, g, past),
        "unattributed": {"v90_usd": _r2(g["un"]["v90_c"] / 100), "n90": g["un"]["n90"],
                         "calls14": g["unattributed_calls14"], "incidents": g["unmatched_incidents"],
                         "invoices": ot["unattributed"]},
    }


def _more(db_path, g: dict, past: int) -> dict:
    """The footer: Upwork contracts still "active" with nothing on them for 4+
    months — mcp_contracts.idle, the reader the Work board's idle-contract card
    uses, at IDLE_CONTRACT_DAYS — and the win-back list (Sales › After the hire).
    A reader that cannot run says so; it never becomes a reassuring zero."""
    from modules.cockpit import data
    out = {"past_clients": past, "idle_contracts": {"available": False}, "winback": {"available": False}}
    try:
        from modules.upwork.feeds import mcp_contracts
        conn = data._ro(db_path)
        try:
            idle = mcp_contracts.idle(conn, days=IDLE_CONTRACT_DAYS,
                                      now=datetime.combine(g["t"], dtime(12, 0), config.TZ))
            thread_client = {str(r["id"]): r["client_id"] for r in conn.execute(
                "SELECT c.id, t.client_id FROM contracts c LEFT JOIN threads t ON t.id = c.thread_id")}
        finally:
            conn.close()
        rows = []
        for r in idle:
            cid = thread_client.get(str(r["id"]))
            if not cid and r.get("client_company") and g["reg"] is not None:
                try:
                    cid = data._registry_id(data._contract_client(r["client_company"]), g["reg"])
                except Exception:           # noqa: BLE001
                    cid = None
            rows.append({"id": r["id"], "title": r.get("title"), "who": r.get("client_company"),
                         "client_id": cid, "client": _name(g["reg"], cid) if cid else None,
                         "type": r.get("contract_type"), "start": r.get("start_dt"),
                         "quiet_since": r.get("quiet_since")})
        out["idle_contracts"] = {"available": True, "days": IDLE_CONTRACT_DAYS, "count": len(rows), "rows": rows}
    except Exception as exc:                # noqa: BLE001
        out["idle_contracts"] = {"available": False, "error": repr(exc)[:200]}
    lc = _lifecycle(db_path, g["t"])
    if lc is not None:
        top = ((lc.get("winback") or {}).get("top")) or []
        out["winback"] = {"available": True, "count": len(top),
                          "top": [{"key": r.get("key"), "name": r.get("name"), "paid_usd": r.get("paid_usd"),
                                   "quiet_days": r.get("quiet_days")} for r in top[:5]]}
    return out


def _lifecycle(db_path, t: date) -> Optional[dict]:
    """Sales' lifecycle reader (where every client is now + the win-back list),
    or None when it cannot be read — the page then says "not read"."""
    try:
        from modules.cockpit import data, lifecycle, proposal_funnel as pf
        conn = data._ro(db_path)
        try:
            facts = pf._facts(conn)
        finally:
            conn.close()
        out = lifecycle._clients(db_path, facts, t.isoformat())
        return None if out.get("blocked") else out
    except Exception:                       # noqa: BLE001
        return None


# ── one client's page ─────────────────────────────────────────────────────────
def client_page(db_path: Optional[Path] = None, today: Optional[str] = None, *,
                client: Optional[str] = None) -> dict:
    """GET /api/clients/page?client=<registry id> — one account: the head
    (health and its reasons, lifetime, last 90 days + share, owed, pays via,
    first/last paid, last contact, how they found us) and the rows behind five
    tabs (overview timeline, money, delivery, promises by call, automations).
    `client` is validated: an unknown one is a 200 carrying {"error"}, never a
    500 and never an empty page that reads like a quiet client."""
    want = (client or "").strip()
    if not want:
        return {"error": "client is required — a registry id, e.g. ?client=hermon"}
    if len(want) > 160:
        return {"error": "client is too long to be a registry id"}
    t = _today(today)
    g = _gather(db_path, t, _now_utc(today))
    if g.get("blocked"):
        return _blocked(g)
    reg = g["reg"]
    key = None
    if want in g["C"] or (reg is not None and want in reg.by_id):
        key = want
    elif reg is not None and not want.startswith("name:"):
        try:
            from modules.cockpit import data
            key = reg.match_name(want) or data._registry_id(want, reg)
        except Exception:                   # noqa: BLE001
            key = None
    if not key:
        return {"error": f"no client {want!r} in the client registry (config/clients.yaml)"}
    c = g["C"].get(key) or _blank(key)
    row = _row(c, g)
    rid = row["id"]
    money = _page_money(c, g)
    delivery = _page_delivery(db_path, rid, g) if rid else {"measured": False}
    promises = (_page_promises(db_path, rid, g) if rid
                else {"calls": [], "mine_total": 0, "other_calls": 0, "other_counts": {}})
    automations = _page_automations(c, g)
    return {
        "doctor": "GREEN", "blocked": False, "as_of": t.isoformat(),
        "ledger_as_of": g["ledger_as_of"].isoformat() if g["ledger_as_of"] else None,
        "rules": rules(), "client": _profile(reg, rid, g, db_path), "summary": row,
        "money": money, "delivery": delivery, "promises": promises, "automations": automations,
        "timeline": _timeline(c, money, delivery, promises, automations, g),
    }


def _profile(reg, rid: Optional[str], g: dict, db_path) -> dict:
    out = {"id": rid, "kind": None, "found_via": None, "referred_by": None, "origin": None,
           "referred": [], "aliases": [], "scope_notes": None}
    if not (reg and rid and rid in reg.by_id):
        return out
    c = reg.by_id.get(rid) or {}
    out.update(kind=reg.kind(rid), found_via=reg.found_via(rid), referred_by=reg.referred_by(rid),
               aliases=list(c.get("aliases") or [])[:12], scope_notes=c.get("scope_notes"))
    lc = _lifecycle(db_path, g["t"])
    if lc is None:
        out["origin"] = {"read": False}
        return out
    for r in lc.get("rows") or []:
        if r.get("key") == rid:
            o = r.get("origin") or {}
            out["origin"] = {"read": True, "words": o.get("words"), "how": o.get("how"),
                             "first_met": o.get("first_met")}
            out["referred"] = r.get("referred") or []
            break
    else:
        out["origin"] = {"read": True, "words": None}
    return out


def _page_money(c: dict, g: dict) -> dict:
    """Every payment row behind the lifetime figure (they sum to it, to the
    cent) and every invoice the invoices rail has seen for the client."""
    rows = sorted(({k: r.get(k) for k in ("dt", "m", "cm", "b", "u", "s", "t", "d")} for r in c["rows"]),
                  key=lambda r: (r["dt"] or "", r["u"] or 0), reverse=True)
    invoices = []
    for r in c["invoices"]:
        late = 0
        if r["state"] == "open" and _d(r.get("due_on")):
            late = max(0, (g["t"] - _d(r["due_on"])).days)
        usd = (_r2(r["amount_minor"] / 100) if r.get("amount_minor") is not None
               and (r.get("currency") or "USD").upper() == "USD" else None)
        invoices.append({
            "id": r["id"], "invoice_no": r.get("invoice_no"), "period": r.get("period_label"),
            "issued_on": r.get("issued_on"), "due_on": r.get("due_on"), "usd": usd,
            "currency": r.get("currency"), "state": r["state"], "closed_reason": r.get("closed_reason"),
            "closed_seen_on": r.get("closed_seen_on"), "paid_on": r.get("paid_on"),
            "days_late": late, "url": r.get("url"), "permalink": r.get("permalink")})
    return {"rows": rows, "count": len(rows), "sum_usd": _r2(c["life_c"] / 100), "invoices": invoices,
            "milestones": [{k: m.get(k) for k in ("who", "usd", "due", "state", "seq", "contract_id")}
                           for m in c["milestones"]]}


def _page_delivery(db_path, rid: str, g: dict) -> dict:
    """Ops hours and tasks finished per week (13 weeks), the current sprint,
    the recent sprints, and the open tasks by status."""
    from modules.cockpit import data
    t = g["t"]
    weeks = [_monday(t) - timedelta(weeks=i) for i in range(12, -1, -1)]
    day_sql = "COALESCE(work_day, date(start_ms/1000,'unixepoch','+330 minutes'))"
    conn = data._ro(db_path)
    try:
        if not (_has_table(conn, "hours_entries") and _has_table(conn, "hours_tasks")):
            return {"measured": False}
        first = conn.execute(
            f"SELECT MIN({day_sql}) FROM hours_entries WHERE source='ops' AND gone_at IS NULL"
            " AND client_id=?", (rid,)).fetchone()[0]
        n_tasks = conn.execute(
            "SELECT COUNT(*) FROM hours_tasks WHERE source='ops' AND gone_at IS NULL AND client_id=?",
            (rid,)).fetchone()[0]
        sprints = [dict(r) for r in conn.execute(
            "SELECT list_id, list_name, starts_on, ends_on, url FROM hours_periods WHERE source='ops'"
            " AND gone_at IS NULL AND client_id=? AND parse_ok=1 ORDER BY starts_on DESC", (rid,))]
        if not first and not n_tasks and not sprints:
            return {"measured": False}
        hw = defaultdict(float)
        for r in conn.execute(
                f"SELECT {day_sql} d, SUM(duration_ms) ms FROM hours_entries WHERE source='ops'"
                f" AND gone_at IS NULL AND client_id=? AND {day_sql} >= ? GROUP BY 1",
                (rid, weeks[0].isoformat())):
            dd = _d(r["d"])
            if dd:
                hw[_monday(dd)] += (r["ms"] or 0) / 3.6e6
        tw = defaultdict(int)
        for r in conn.execute(
                "SELECT closed_ms FROM hours_tasks WHERE source='ops' AND gone_at IS NULL AND client_id=?"
                " AND status_code='done' AND closed_ms >= ?", (rid, _ms_at(weeks[0]))):
            tw[_monday(datetime.fromtimestamp(r["closed_ms"] / 1000, config.TZ).date())] += 1
        for sp in sprints[:8]:
            # a sprint's hours are the entries dated inside its days (Ops' work
            # day — the billing rule); its tasks are the ones that sit in it
            h = conn.execute(
                f"SELECT SUM(duration_ms) FROM hours_entries WHERE source='ops' AND gone_at IS NULL"
                f" AND client_id=? AND {day_sql} BETWEEN ? AND ?",
                (rid, sp["starts_on"], sp["ends_on"])).fetchone()[0]
            sp["hours"] = round((h or 0) / 3.6e6, 1)
            st = {r["code"]: r["n"] for r in conn.execute(
                "SELECT COALESCE(status_code,'') code, COUNT(*) n FROM hours_tasks WHERE source='ops'"
                " AND gone_at IS NULL AND list_id=? GROUP BY 1", (sp["list_id"],))}
            sp["tasks_done"] = st.get("done", 0)
            sp["tasks_open"] = sum(v for k, v in st.items() if k != "done")
            sp["current"] = (sp["starts_on"] or "") <= t.isoformat() <= (sp["ends_on"] or "")
        by_status = [dict(r) for r in conn.execute(
            "SELECT COALESCE(status,'(no status)') status, COALESCE(status_code,'') code, COUNT(*) n"
            " FROM hours_tasks WHERE source='ops' AND gone_at IS NULL AND client_id=?"
            " AND COALESCE(status_code,'') != 'done' GROUP BY 1, 2 ORDER BY n DESC", (rid,))]
        open_tasks = [dict(r) for r in conn.execute(
            "SELECT id, name, status, status_code, list_name, folder_name, due_ms, url FROM hours_tasks"
            " WHERE source='ops' AND gone_at IS NULL AND client_id=? AND COALESCE(status_code,'') != 'done'",
            (rid,))]
    finally:
        conn.close()
    first_day = _d(first)
    fd = g["ops_first_done"]
    order = {"in_progress": 0, "client_review": 1, "internal_review": 2, "on_hold": 3, "to_do": 4}
    for x in open_tasks:
        ms = x.pop("due_ms", None)
        x["due"] = datetime.fromtimestamp(ms / 1000, config.TZ).date().isoformat() if ms else None
    open_tasks.sort(key=lambda x: (order.get(x.get("status_code") or "", 9), x["due"] or "9999", x["name"] or ""))
    return {
        "measured": True, "weeks": [w.isoformat() for w in weeks],
        # before the client's first hour in Ops a week is NOT measured (its
        # history may sit in the ClickUp archive) — never drawn as a zero
        "hours_week": [None if (first_day is None or w + timedelta(days=6) < first_day)
                       else round(hw.get(w, 0.0), 1) for w in weeks],
        "tasks_week": [None if (fd is None or w + timedelta(days=6) < fd) else tw.get(w, 0) for w in weeks],
        "first_day": first, "tasks_dated_from": fd.isoformat() if fd else None,
        "sprint": next((s for s in sprints if s.get("current")), None), "sprints": sprints[:8],
        "open_by_status": by_status, "open_total": len(open_tasks),
        "open_tasks": open_tasks[:OPEN_TASKS_CAP],
    }


def _page_promises(db_path, rid: str, g: dict) -> dict:
    """HIS open promises from this client's calls, one block per call: the Work
    board's call cards (home._call_cards) for this client. Other people's are
    counted, never listed; calls that left promises open, none of them his,
    are counted too."""
    from modules.chief_of_staff import promise_lapse as pl
    from modules.cockpit import data, home
    conn = data._ro(db_path)
    try:
        cards = [c for c in home._call_cards(conn, g["t"]) if c.get("client_id") == rid]
        titles = {}
        refs = [c["key"][5:] for c in cards]
        if refs:
            marks = ",".join("?" * len(refs))
            for r in conn.execute(f"SELECT source_ref, title, occurred_dt FROM sources"
                                  f" WHERE source_ref IN ({marks})", refs):
                titles[r["source_ref"]] = (r["title"], _ist_day(_utc(r["occurred_dt"])))
        others: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for r in conn.execute(
                "SELECT c.who, c.text, c.source_cite, c.client_id, s.client_id src_client FROM commitments c"
                " LEFT JOIN sources s ON s.source_ref = CASE WHEN instr(c.source_cite,' @') > 0"
                " THEN substr(c.source_cite, 1, instr(c.source_cite,' @') - 1) ELSE c.source_cite END"
                " WHERE c.state='open'"):
            if (r["src_client"] or r["client_id"]) != rid:
                continue
            others[(r["source_cite"] or "").split(" @")[0].strip()][pl.owner(r["text"], r["who"])] += 1
    finally:
        conn.close()
    mine = {c["key"][5:] for c in cards}
    rest_totals: Dict[str, int] = defaultdict(int)
    rest_calls = 0
    for cite, counts in others.items():
        if cite in mine:
            continue
        rest_calls += 1
        for k, n in counts.items():
            rest_totals[k] += n
    calls = []
    for c in cards:
        cite = c["key"][5:]
        title, day = titles.get(cite, (None, None))
        calls.append({"key": c["key"], "cite": cite, "title": title or c.get("source") or "Call",
                      "day": day or c.get("day"), "recorder": _recorder(cite),
                      "mine": c.get("items") or [], "others": c.get("others") or {},
                      "others_line": c.get("others_line")})
    calls.sort(key=lambda x: x["day"] or "", reverse=True)
    return {"calls": calls, "mine_total": sum(len(x["mine"]) for x in calls),
            "other_calls": rest_calls, "other_counts": dict(rest_totals), "lapse_days": pl.LAPSE_DAYS}


def _page_automations(c: dict, g: dict) -> dict:
    """The client's Ops incidents — open (stuck first) and closed in the last
    INCIDENT_DAYS — and Ops' own overview of their Make account."""
    a = c["auto"]
    if not a.get("present"):
        return {"measured": False}
    since30 = g["now"] - timedelta(days=INCIDENT_DAYS)
    open_rows, closed = [], []
    for r in a.get("rows", []):
        item = {"id": r["id"], "automation": r.get("automation_name"), "state": r.get("state"),
                "since": r.get("since"), "last_seen": r.get("last_seen"),
                "resolved_at": r.get("resolved_at"), "closed_how": r.get("closed_how"),
                "occurrences": r.get("occurrences"), "error": (r.get("top_error") or "")[:240] or None,
                "url": r.get("ops_url"), "age_days": round(r["_age_h"] / 24, 1), "stuck": r["_stuck"]}
        if r["_open"]:
            open_rows.append(item)
        elif r["_since"] and r["_since"] >= since30:
            res = _utc(r.get("resolved_at"))
            item["took_hours"] = round((res - r["_since"]).total_seconds() / 3600, 1) if res else None
            closed.append(item)
    open_rows.sort(key=lambda x: (not x["stuck"], x["since"] or ""))
    closed.sort(key=lambda x: x["since"] or "", reverse=True)
    took = [x["took_hours"] for x in closed if x.get("took_hours") is not None]
    return {"measured": True, "stuck_hours": _stuck_hours(), "days": INCIDENT_DAYS,
            "fleet": _fleet(a.get("fleet")), "open": open_rows, "closed30": closed,
            "n30": a.get("n30", 0), "stuck": a.get("stuck", 0), "open_count": a.get("open", 0),
            "median_hours_to_close": round(statistics.median(took), 1) if took else None}


def _timeline(c, money, delivery, promises, automations, g) -> dict:
    """What's been happening, newest first, over TIMELINE_DAYS: payments,
    invoices, calls (with his open promises), sprints, and automation incidents
    that got stuck. The whole list and its count — the page shows the top and
    says how many there are."""
    t = g["t"]
    lo = (t - timedelta(days=TIMELINE_DAYS)).isoformat()
    items = []
    for r in money["rows"]:
        if (r["dt"] or "") < lo:
            continue
        if r["b"] == "refund" or (r["u"] or 0) < 0:
            items.append({"d": r["dt"], "kind": "refund", "text": f"Refund {_usd(abs(r['u'] or 0))}", "src": r["s"]})
        else:
            items.append({"d": r["dt"], "kind": "money", "text": f"Paid {_usd(r['u'])}", "src": r["s"]})
    for inv in money["invoices"]:
        if (inv.get("issued_on") or "") < lo:
            continue
        no = (inv.get("invoice_no") or "").replace("INV-2627-", "#")
        what = (f"Invoice {no}" if no else "An invoice") + (f" {_usd(inv['usd'])}" if inv.get("usd") is not None else "")
        link = inv.get("permalink") or inv.get("url")
        if inv["state"] == "open":
            late = inv.get("days_late") or 0
            items.append({"d": inv["issued_on"], "kind": "late" if late > 0 else "invoice", "link": link,
                          "text": f"{what} sent — due {_dmy(inv.get('due_on'))}"
                                  + (f", {late} day{'s' if late != 1 else ''} late" if late else "")})
        elif inv.get("closed_reason") == "invalidated":
            items.append({"d": inv["issued_on"], "kind": "invoice", "link": link,
                          "text": f"{what} sent — later cancelled"})
        else:
            items.append({"d": inv["issued_on"], "kind": "invoice", "link": link,
                          "text": f"{what} sent — paid since"})
    mine = {p["cite"]: len(p["mine"]) for p in promises.get("calls", [])}
    for call in c["calls"]:
        if (call["day"] or "") < lo:
            continue
        n = mine.get(call["ref"], 0)
        items.append({"d": call["day"], "kind": "call", "src": call["recorder"],
                      "text": f"Call “{call['title']}”"
                              + (f" — {n} promise{'s' if n != 1 else ''} of yours open" if n else "")})
    for sp in (delivery.get("sprints") or []) if delivery.get("measured") else []:
        if lo <= (sp.get("starts_on") or "") <= t.isoformat():
            items.append({"d": sp["starts_on"], "kind": "work", "link": sp.get("url"),
                          "text": f"Sprint “{sp['list_name']}” " + ("under way" if sp.get("current") else "ran")
                                  + f" — {sp.get('hours', 0):g} h, {sp.get('tasks_done', 0)} tasks done"})
    if automations.get("measured"):
        for x in automations["open"]:
            d = _ist_day(_utc(x["since"]))
            if x["stuck"] and (d or "") >= lo:
                items.append({"d": d, "kind": "bad", "link": x.get("url"),
                              "text": f"Automation “{x['automation']}” failing, still open after"
                                      f" {x['age_days']:g} days"})
        for x in automations["closed30"]:
            if (x.get("took_hours") or 0) >= automations["stuck_hours"]:
                items.append({"d": _ist_day(_utc(x["since"])), "kind": "warn", "link": x.get("url"),
                              "text": f"Automation “{x['automation']}” failed for"
                                      f" {x['took_hours'] / 24:.1f} days before it closed"})
    items.sort(key=lambda x: x["d"] or "", reverse=True)
    return {"items": items, "count": len(items), "days": TIMELINE_DAYS}
