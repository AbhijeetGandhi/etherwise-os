"""Home and the Work board — the cockpit redesign he picked (Direction A, 2026-12-04).

Spec: etherwise-v3-cockpit-redesign-2026-12.md. His answers the same day:
  * "I like the design ... in A" — Home answers "are we winning?";
  * "team is moving off clickup today fully ... hours and project are all gonna
    be through ops" — Delivery, hours and tasks read Ops (source='ops');
  * "yes you are allowed to read all my emails" — Owed to you is the invoices
    table (modules/finance/invoices.py);
  * promises: "just do mine and ... close anything older than 14 days" —
    modules/chief_of_staff/promise_lapse.py; the board shows only his;
  * "it's not gonna [be] 8.1k every week because many clients pay us every two
    weeks. so I don't know how to make sure that we are on track" — the month is
    judged against how his own last six months filled up, plus a projection,
    and the weekly row is a ROLLING 4 weeks, so one fortnightly client can
    never turn a single week red;
  * "0 failing automations is difficult but let's figure out how to report every
    failing automation without overwhelming" — every incident is counted; only
    the ones still open after OPS_INCIDENT_STUCK_HOURS get a card (one card).

ONE DEFINITION PER NUMBER. Every money figure here comes from the Money tab's
own readers — data.money() and data.money_transactions(), whose rows carry the
same month ladder (pnl_month -> billed -> received) and the same client key —
and tests/test_home.py proves the month totals equal Money's to the cent. No
finance SQL is written in this file.
"""
from __future__ import annotations

import statistics
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from core import config, db

REVENUE = ("revenue", "refund")
COSTS = ("platform_fee", "tax", "payroll", "opex")
LANES = ("triage", "week", "waiting", "later", "done", "dropped")
WEEK_WIP = 5


# ── small helpers ─────────────────────────────────────────────────────────────
def _today(today=None) -> date:
    """IST today, or the given day (a YYYY-MM-DD string or a date)."""
    if isinstance(today, date):
        return today
    if today:
        return date.fromisoformat(today[:10])
    return datetime.now(config.TZ).date()


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _month_add(ym: str, n: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    m += n
    while m > 12:
        y, m = y + 1, m - 12
    while m < 1:
        y, m = y - 1, m + 12
    return f"{y:04d}-{m:02d}"


def _d(s: Optional[str]) -> Optional[date]:
    try:
        return date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def _r2(x: float) -> float:
    return round(float(x), 2)


def _ro(db_path: Optional[Path]):
    conn = db.connect(db_path or config.DB_PATH)
    return conn


def _has_table(conn, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _registry():
    try:
        from core import registry
        return registry.load()
    except Exception:                       # a broken registry must not blank Home
        return None


# ── money ─────────────────────────────────────────────────────────────────────
def _money(db_path, today: date, *, n_weeks: int = 13) -> dict:
    """Month, 13 months, pace, projection, owed, in transit, cash, concentration
    and the rolling money row — all from the Money tab's readers. `n_weeks` is
    how many weeks the scorecard's money row covers (the Week page asks for the
    chosen week + the 13 before it)."""
    from modules.cockpit import data
    m = data.money(db_path)
    if m.get("blocked"):
        return {"blocked": True, "doctor": m.get("doctor"), "reds": m.get("reds")}
    tx = data.money_transactions(db_path)
    rows = tx.get("rows") or []
    rev = m.get("revenue") or {}
    target = float(rev.get("target_usd") or 0)
    this_m = today.strftime("%Y-%m")
    months = [_month_add(this_m, -i) for i in range(12, -1, -1)]

    # 13 months: money in, costs, left, draws (by the Money tab's month ladder)
    # every row by the Money tab's own month ladder (row 'm': pnl_month ->
    # billed -> received) — the basis of money()'s by_month, its month card and
    # every drill, so each figure here equals its Money twin to the cent
    agg = {mm: defaultdict(float) for mm in months}
    for r in rows:
        if r["m"] in agg:
            agg[r["m"]][r["b"]] += r["u"]
    series = []
    for mm in months:
        a = agg[mm]
        inn = sum(a[b] for b in REVENUE)
        cost = sum(a[b] for b in COSTS)
        series.append({"m": mm, "in": _r2(inn), "costs": _r2(cost), "left": _r2(inn + cost),
                       "draws": _r2(a["owner_draw"]), "payroll": _r2(a["payroll"]),
                       "fees": _r2(a["platform_fee"]), "tools": _r2(a["opex"]), "tax": _r2(a["tax"])})

    # pace: how the last six full months filled up, day by day (cash day inside
    # the month the row belongs to; a row billed in one month and paid in the
    # next counts on that month's last day)
    curves = []
    for mm in months[-7:-1]:
        y, mo = int(mm[:4]), int(mm[5:7])
        last = monthrange(y, mo)[1]
        per_day = [0.0] * 32
        for r in rows:
            if r["b"] not in REVENUE or r["m"] != mm:
                continue
            dt = _d(r["dt"])
            if dt is None:
                continue
            ym = dt.strftime("%Y-%m")
            day = dt.day if ym == mm else (last if ym > mm else 1)   # billed here, paid next month
            per_day[min(day, last)] += r["u"]
        tot = sum(per_day)
        if tot <= 0:
            continue
        cum, c = [], 0.0
        for dday in range(1, 32):
            c += per_day[dday]
            cum.append(round(c / tot, 4))
        curves.append({"m": mm, "total": _r2(tot), "share": cum})
    dom = today.day
    shares = [cv["share"][dom - 1] for cv in curves] or [0.0]
    pace = {
        "months": [cv["m"] for cv in curves],
        "by_day": [{"day": dd,
                    "lo": round(min(cv["share"][dd - 1] for cv in curves), 4) if curves else 0,
                    "mid": round(statistics.median(cv["share"][dd - 1] for cv in curves), 4) if curves else 0,
                    "hi": round(max(cv["share"][dd - 1] for cv in curves), 4) if curves else 0}
                   for dd in range(1, 32)],
        "today_share": {"lo": min(shares), "mid": statistics.median(shares), "hi": max(shares)},
        "expected_by_today": {"lo": _r2(min(shares) * target), "mid": _r2(statistics.median(shares) * target),
                              "hi": _r2(max(shares) * target)},
    }

    # who paid: client per revenue row, resolved to the registry where we can
    reg = _registry()
    cache: Dict[str, Optional[str]] = {}

    def cid_of(w: Optional[str]) -> Optional[str]:
        if not w:
            return None
        if w not in cache:
            try:
                cache[w] = reg.match_name(w) if reg else None
            except Exception:
                cache[w] = None
        return cache[w]

    # owed (open invoices) and money already paid but not in the bank yet
    owed = {"items": [], "usd": 0.0, "late_usd": 0.0, "count": 0, "available": False}
    transit = {"items": [], "usd": 0.0}
    conn = _ro(db_path)
    try:
        if _has_table(conn, "invoices"):
            from modules.finance import invoices as inv
            o = inv.owed(conn, today.isoformat())
            owed["available"] = True
            names = {}
            for it in o.get("invoices", []):
                if (it.get("currency") or "USD") != "USD":
                    continue
                usd = (it.get("amount_minor") or 0) / 100.0
                cid = it.get("client_id")
                if cid and cid not in names:
                    names[cid] = (reg.by_id.get(cid) or {}).get("name") if reg else cid
                owed["items"].append({
                    "id": it.get("id"), "client_id": cid, "client": names.get(cid) or cid or "?",
                    "invoice_no": it.get("invoice_no"), "period": it.get("period_label"),
                    "usd": _r2(usd), "issued_on": it.get("issued_on"), "due_on": it.get("due_on"),
                    "days_late": it.get("days_late") or 0, "bucket": it.get("bucket"),
                    "url": it.get("url"), "permalink": it.get("permalink"),
                    "reminders": it.get("reminders") or 0})
                owed["usd"] += usd
                if (it.get("days_late") or 0) > 0:
                    owed["late_usd"] += usd
            owed["count"] = len(owed["items"])
            owed["usd"], owed["late_usd"] = _r2(owed["usd"]), _r2(owed["late_usd"])
        for mod_name, rail in (("paypal_mail", "PayPal"), ("razorpay_mail", "Razorpay")):
            try:
                mod = __import__(f"modules.finance.{mod_name}", fromlist=["payments"])
                for p in mod.payments(conn):
                    if not p.get("landing"):
                        usd = (p.get("amount_minor") or 0) / 100.0
                        transit["items"].append({"rail": rail, "usd": _r2(usd), "paid_on": p.get("d"),
                                                 "payer": p.get("payer")})
                        transit["usd"] += usd
            except Exception:
                pass
        transit["usd"] = _r2(transit["usd"])
    finally:
        conn.close()

    # projection: received + open invoices + what each regular client usually
    # still pays this month (average of the last three full months, minus what
    # it already paid or was invoiced this month; clients who paid in the last
    # 45 days only)
    three = months[-4:-1]
    recent = today - timedelta(days=45)
    per_client = defaultdict(lambda: {"avg": 0.0, "mtd": 0.0, "owed": 0.0, "name": None, "active": False})
    for r in rows:
        if r["b"] not in REVENUE:
            continue
        cid = cid_of(r.get("w")) or (f"name:{r['w']}" if r.get("w") else None)
        if not cid:
            continue
        pc = per_client[cid]
        pc["name"] = pc["name"] or r.get("w")
        if r["m"] in three:
            pc["avg"] += r["u"] / 3.0
        if r["m"] == this_m:
            pc["mtd"] += r["u"]
        dt = _d(r["dt"])
        if dt and dt >= recent:
            pc["active"] = True
    for it in owed["items"]:
        if it["client_id"]:
            per_client[it["client_id"]]["owed"] += it["usd"]
            per_client[it["client_id"]]["name"] = per_client[it["client_id"]]["name"] or it["client"]
    expected = []
    for cid, pc in per_client.items():
        if not pc["active"] or pc["avg"] <= 0:
            continue
        rest = pc["avg"] - pc["mtd"] - pc["owed"]
        if rest > 1:
            expected.append({"client_id": cid, "client": pc["name"], "usd": _r2(rest),
                             "usual_month": _r2(pc["avg"])})
    expected.sort(key=lambda e: -e["usd"])
    received = float(rev.get("month_usd") or 0)
    likely = received + owed["usd"] + sum(e["usd"] for e in expected)
    projection = {"received": _r2(received), "owed": owed["usd"],
                  "expected": _r2(sum(e["usd"] for e in expected)), "expected_by_client": expected[:12],
                  "likely": _r2(likely), "target": target,
                  "gap": _r2(max(0.0, target - likely)),
                  "pct": round(100 * likely / target, 1) if target else None}

    # concentration: last 90 days by client
    cut90 = today - timedelta(days=90)
    by90 = defaultdict(float)
    for r in rows:
        dt = _d(r["dt"])
        if r["b"] in REVENUE and dt and dt > cut90:
            by90[r.get("w") or "Unattributed"] += r["u"]
    tot90 = sum(v for v in by90.values() if v > 0)
    conc = sorted(({"client": k, "usd": _r2(v), "share": round(100 * v / tot90, 1) if tot90 else 0}
                   for k, v in by90.items() if v > 0), key=lambda x: -x["usd"])
    # each row opens that client's page (phase 2) — resolved the way the
    # Clients portfolio resolves Money's `w`, so the two pages name one client
    for c in conc:
        try:
            c["client_id"] = data._registry_id(c["client"], reg) if reg else None
        except Exception:                   # a name costs its link, never the card
            c["client_id"] = None

    # the scorecard's money row: received over the 4 weeks ending each week
    weeks = _weeks(today, n_weeks)
    goal_4w = round(target * 12 / 13, 2) if target else None
    cash_rows = [(r["dt"][:10], r["u"]) for r in rows if r["b"] in REVENUE and r.get("dt")]
    # a week that ended before the ledger's first receipt is NOT MEASURED (the
    # Week page can walk back that far; Home's 13 weeks never do)
    first_cash = min((d_ for d_, _ in cash_rows), default=None)
    money_row = []
    for wk in weeks:
        end = min(wk + timedelta(days=6), today)
        if first_cash is None or end.isoformat() < first_cash:
            money_row.append({"v": None, "week_only": None})
            continue
        start = end - timedelta(days=27)
        s4 = sum(u for d_, u in cash_rows if start.isoformat() <= d_ <= end.isoformat())
        s1 = sum(u for d_, u in cash_rows if wk.isoformat() <= d_ <= end.isoformat())
        money_row.append({"v": _r2(s4), "week_only": _r2(s1)})

    return {
        "blocked": False, "doctor": m.get("doctor"), "as_of": m.get("as_of"),
        "target": target,
        "month": {"m": this_m, "received": _r2(received), "day": dom,
                  "days_in_month": monthrange(today.year, today.month)[1],
                  "last_month": series[-2]["m"], "last_month_usd": series[-2]["in"],
                  "same_day_last_month": rev.get("last_month_mtd_usd"),
                  "need_per_day": _r2(max(0.0, target - received)
                                      / max(1, monthrange(today.year, today.month)[1] - dom + 1))},
        "months": series, "pace": pace, "projection": projection,
        "owed": owed, "in_transit": transit,
        "cash": (m.get("cash") or {}).get("value_usd"),
        "concentration": conc[:8], "concentration_total": _r2(tot90),
        "_money_row": money_row, "_goal_4w": goal_4w,
    }


def _weeks(today: date, n: int = 13) -> List[date]:
    mon = _monday(today)
    return [mon - timedelta(weeks=i) for i in range(n - 1, -1, -1)]


# ── delivery + automations (Ops) ──────────────────────────────────────────────
def _ops(db_path, today: date, *, n_weeks: int = 13) -> dict:
    out = {"available": False, "hours_week": [], "tasks_week": [], "by_client_7d": [],
           "automations": {"available": False}}
    conn = _ro(db_path)
    try:
        weeks = _weeks(today, n_weeks)
        if _has_table(conn, "hours_entries"):
            n_ops = conn.execute("SELECT COUNT(*) FROM hours_entries WHERE source='ops'").fetchone()[0]
            if n_ops:
                out["available"] = True
                hw = defaultdict(float)
                for r in conn.execute(
                        "SELECT COALESCE(work_day, date(start_ms/1000,'unixepoch','+330 minutes')) d,"
                        " SUM(duration_ms) ms FROM hours_entries WHERE source='ops' AND gone_at IS NULL"
                        " AND COALESCE(work_day, '') >= ? GROUP BY 1", ((weeks[0]).isoformat(),)):
                    dd = _d(r["d"])
                    if dd:
                        hw[_monday(dd)] += (r["ms"] or 0) / 3.6e6
                # a week with no entry in Ops at all is NOT MEASURED (—), never
                # 0: a team does not log nothing for a week — those hours sit in
                # the archived ClickUp copy (Ops' migrated history is thin
                # before Aug 2025), or the week has only just begun. Home's 13
                # weeks all hold entries; the Week page can walk back further.
                out["hours_week"] = [round(hw[w], 1) if w in hw else None for w in weeks]
                td = defaultdict(int)
                first_done = None
                for r in conn.execute(
                        "SELECT closed_ms FROM hours_tasks WHERE source='ops' AND gone_at IS NULL"
                        " AND status_code='done' AND closed_ms IS NOT NULL"):
                    dd = datetime.fromtimestamp(r["closed_ms"] / 1000, config.TZ).date()
                    first_done = dd if first_done is None or dd < first_done else first_done
                    if dd >= weeks[0]:
                        td[_monday(dd)] += 1
                # tasks migrated from ClickUp carry no finish date, so weeks
                # before the first dated finish are NOT MEASURED (—), not zero
                out["tasks_week"] = [None if first_done is None or w + timedelta(days=6) < first_done
                                     else td.get(w, 0) for w in weeks]
                cut = (today - timedelta(days=6)).isoformat()
                out["by_client_7d"] = [
                    {"client_id": r["client_id"], "name": r["space_name"], "hours": round((r["ms"] or 0) / 3.6e6, 1)}
                    for r in conn.execute(
                        "SELECT client_id, MAX(space_name) space_name, SUM(duration_ms) ms FROM hours_entries"
                        " WHERE source='ops' AND gone_at IS NULL AND work_day >= ? GROUP BY client_id"
                        " ORDER BY ms DESC LIMIT 8", (cut,))]
        if _has_table(conn, "ops_incidents"):
            first = conn.execute("SELECT MIN(first_seen_at) FROM ops_incidents").fetchone()[0]
            if first:
                stuck_h = getattr(config, "OPS_INCIDENT_STUCK_HOURS", 48)
                now = datetime.utcnow()
                open_rows = [dict(r) for r in conn.execute(
                    "SELECT * FROM ops_incidents WHERE resolved_at IS NULL ORDER BY since")]

                def age_h(r):
                    try:
                        s = datetime.fromisoformat(r["since"].replace("Z", "").split("+")[0])
                        return (now - s).total_seconds() / 3600
                    except Exception:
                        return 0.0
                stuck = [r for r in open_rows if age_h(r) >= stuck_h]
                fresh = [r for r in open_rows if age_h(r) < stuck_h]
                week_ago = (now - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
                resolved = [dict(r) for r in conn.execute(
                    "SELECT since, resolved_at FROM ops_incidents WHERE resolved_at IS NOT NULL"
                    " AND replace(substr(resolved_at,1,19),'T',' ') >= ?", (week_ago,))]
                ttr = []
                for r in resolved:
                    try:
                        a = datetime.fromisoformat(r["since"].replace("Z", "").split("+")[0])
                        b = datetime.fromisoformat(r["resolved_at"].replace("Z", "").split("+")[0])
                        ttr.append((b - a).total_seconds() / 60)
                    except Exception:
                        pass
                by_client = defaultdict(lambda: {"stuck": 0, "new": 0, "name": None, "registry_id": None})
                reg = _registry()
                for r in stuck + fresh:
                    k = r["client_id"] or r["ops_client_id"] or "?"
                    # the registry's name when Ops' client is one we hold
                    # (Ops says "Openlaw GmbH"; the Clients page says Beglaubigt)
                    reg_name = (reg.by_id.get(r["client_id"]) or {}).get("name") if (reg and r["client_id"]) else None
                    by_client[k]["name"] = by_client[k]["name"] or reg_name or r["client_name"] or k
                    by_client[k]["stuck" if r in stuck else "new"] += 1
                    # only a registry id opens a client page; an Ops id the
                    # registry does not hold yet stays a plain chip
                    by_client[k]["registry_id"] = by_client[k]["registry_id"] or r["client_id"]
                out["automations"] = {
                    "available": True, "since": first, "stuck_hours": stuck_h,
                    "open": len(open_rows), "stuck": len(stuck), "new": len(fresh),
                    "resolved_7d": len(resolved),
                    "median_minutes_to_fix": round(statistics.median(ttr)) if ttr else None,
                    "by_client": sorted(({"client_id": k, **v} for k, v in by_client.items()),
                                        key=lambda x: (-x["stuck"], -x["new"])),
                    "stuck_rows": [{"client": ((reg.by_id.get(r["client_id"]) or {}).get("name")
                                               if (reg and r["client_id"]) else None) or r["client_name"],
                                    "client_id": r["client_id"],
                                    "automation": r["automation_name"], "since": r["since"],
                                    "days": round(age_h(r) / 24, 1), "error": (r["top_error"] or "")[:160],
                                    "url": r["ops_url"], "state": r["state"]}
                                   for r in sorted(stuck, key=lambda r: r["since"])][:40],
                }
                # the scorecard row: incidents stuck at each week's end (only
                # weeks the sync has watched — never a guessed history)
                rows_all = [dict(r) for r in conn.execute(
                    "SELECT since, resolved_at, first_seen_at FROM ops_incidents")]
                # first_seen_at is the sync's IST clock; since/resolved_at are
                # Ops' UTC. Compare datetimes in UTC, never mixed strings.
                try:
                    first_utc = datetime.fromisoformat(first.replace("T", " ")[:19]) - timedelta(hours=5, minutes=30)
                except ValueError:
                    first_utc = now
                vals = []
                for w in weeks:
                    end = min(datetime.combine(w + timedelta(days=7), datetime.min.time()) - timedelta(hours=5, minutes=30),
                              now)
                    if end < first_utc:
                        vals.append(None)
                        continue
                    n = 0
                    for r in rows_all:
                        try:
                            s = datetime.fromisoformat(r["since"].replace("Z", "").split("+")[0])
                        except Exception:
                            continue
                        res = None
                        if r["resolved_at"]:
                            try:
                                res = datetime.fromisoformat(r["resolved_at"].replace("Z", "").split("+")[0])
                            except Exception:
                                res = None
                        if s <= end - timedelta(hours=stuck_h) and (res is None or res > end):
                            n += 1
                    vals.append(n)
                out["automations"]["stuck_week"] = vals
    finally:
        conn.close()
    return out


# ── sales ─────────────────────────────────────────────────────────────────────
def _sales(db_path, today: date, *, n_weeks: int = 13) -> dict:
    weeks = _weeks(today, n_weeks)
    out = {"proposals_week": [], "cold_week": [], "replies_week": [], "li_comments_week": [],
           "li_posts_week": [], "linkedin": None}
    try:
        from modules.cockpit import proposal_funnel
        facts = proposal_funnel.funnel(db_path).get("facts") or []
        sent, cold, rep = defaultdict(int), defaultdict(int), defaultdict(int)
        first_sent = None
        for f in facts:
            if f.get("k") not in ("cold", "invite"):
                continue
            try:
                st = datetime.fromisoformat((f.get("sent") or "").replace("Z", "+00:00")).astimezone(config.TZ)
            except ValueError:
                continue
            first_sent = st.date() if first_sent is None or st.date() < first_sent else first_sent
            if st.date() >= weeks[0]:
                sent[_monday(st.date())] += 1
                if f.get("k") == "cold":
                    cold[_monday(st.date())] += 1
            if f.get("rep") and f.get("rl") is not None:
                rd = (st + timedelta(hours=float(f["rl"]))).date()
                if rd >= weeks[0]:
                    rep[_monday(rd)] += 1
        # a week that ended before the first proposal on record is NOT MEASURED
        # (—): the Week page can walk back that far; Home's 13 weeks never do
        known = [first_sent is not None and w + timedelta(days=6) >= first_sent for w in weeks]
        out["proposals_week"] = [sent.get(w, 0) if k else None for w, k in zip(weeks, known)]
        out["cold_week"] = [cold.get(w, 0) if k else None for w, k in zip(weeks, known)]
        out["replies_week"] = [rep.get(w, 0) if k else None for w, k in zip(weeks, known)]
    except Exception:
        out["proposals_week"] = out["replies_week"] = out["cold_week"] = [None] * len(weeks)
    try:
        from modules.cockpit import linkedin
        li = linkedin.linkedin(db_path)
        pace = li.get("pace") or {}
        by_day = {r["day"]: r["n"] for r in (pace.get("by_day") or [])}
        first = min(by_day) if by_day else None
        cw = []
        for w in weeks:
            if not first or (w + timedelta(days=6)).isoformat() < first:
                cw.append(None)
                continue
            cw.append(sum(by_day.get((w + timedelta(days=i)).isoformat(), 0) for i in range(7)))
        out["li_comments_week"] = cw
        posts = (li.get("posts") or {}).get("rows") or []
        pdays = [p.get("day") for p in posts if p.get("day")]
        pfirst = min(pdays) if pdays else None
        out["li_posts_week"] = [
            (None if not pfirst or (w + timedelta(days=6)).isoformat() < pfirst
             else sum(1 for d_ in pdays if w.isoformat() <= d_ <= (w + timedelta(days=6)).isoformat()))
            for w in weeks]
        res = li.get("results") or {}
        out["linkedin"] = {"buyer_conversations": res.get("buyer_conversations"), "target": res.get("target"),
                           "day_n": res.get("day_n"), "day90": res.get("day90"),
                           "comments_7d": pace.get("comments_7d"), "comments_target_7d": pace.get("comments_target_7d")}
    except Exception:
        out["li_comments_week"] = out["li_posts_week"] = [None] * len(weeks)
    return out


# ── THE WEEKLY SCORECARD ──────────────────────────────────────────────────────
def scorecard(db_path: Optional[Path] = None, today=None, weeks: int = 13, *,
              parts: Optional[dict] = None) -> dict:
    """The weekly scorecard: the same eight rows, Mon–Sun IST, for the `weeks`
    weeks ending with the one that holds `today` (that last week is the one in
    progress when `today` is a weekday before Sunday). ONE builder for Home and
    the Week page, so the two can never drift — Home passes the parts it has
    already read (`parts`: money/ops/sales from _money/_ops/_sales over the same
    day and week count) instead of reading them twice; `parts` is never changed.

    A value of None is NOT MEASURED for that week (rendered "—"), never 0."""
    t = _today(today)
    n = max(1, int(weeks))
    if parts is None:
        parts = {"money": _money(db_path, t, n_weeks=n), "ops": _ops(db_path, t, n_weeks=n),
                 "sales": _sales(db_path, t, n_weeks=n)}
    money, ops, sales = parts["money"], parts["ops"], parts["sales"]
    wk = _weeks(t, n)
    none = [None] * n

    def row(key, label, goal, values, *, unit="n", higher=True, note=None, detail=None):
        return {"key": key, "label": label, "goal": goal, "values": values, "unit": unit,
                "higher_is_better": higher, "note": note, "detail": detail}

    blocked = bool(money.get("blocked"))
    money_row = [] if blocked else (money.get("_money_row") or [])
    autos = ops.get("automations") or {}
    return {
        "weeks": [w.isoformat() for w in wk],
        "rows": [
            row("money_4w", "Money in, last 4 weeks", money.get("_goal_4w"),
                [w["v"] for w in money_row] if money_row else none, unit="usd",
                note="rolling: the 28 days ending that week, so a fortnightly payer never turns one week red",
                detail=[w["week_only"] for w in money_row] or None),
            row("proposals", "Upwork proposals sent", 10, sales["proposals_week"],
                detail=sales["cold_week"], note="cold + invitations; detail = cold only"),
            row("replies", "Upwork clients who wrote back", 2, sales["replies_week"]),
            row("li_comments", "LinkedIn comments", 70, sales["li_comments_week"],
                note="from the LinkedIn tracker (sync paused by you on 9 Nov)"),
            row("li_posts", "LinkedIn posts", 3, sales["li_posts_week"]),
            row("hours", "Team hours logged (Ops)", None,
                ops["hours_week"] if ops.get("available") else none),
            row("tasks", "Tasks finished (Ops)", None,
                ops["tasks_week"] if ops.get("available") else none,
                note="tasks migrated from ClickUp carry no finish date and are not counted"),
            row("automations_stuck", "Client automations stuck > 2 days", 0,
                (autos.get("stuck_week") if autos.get("available") else none),
                higher=False, note="incidents still open 48 hours after they started (Ops)"),
        ],
    }


# ── HOME ──────────────────────────────────────────────────────────────────────
def home(db_path: Optional[Path] = None, today: Optional[str] = None) -> dict:
    """GET /api/home — Direction A: are we winning, what needs me, the week's
    eight numbers. Doctor-gated through the Money readers it is built on."""
    t = _today(today)
    money = _money(db_path, t)
    ops = _ops(db_path, t)
    sales = _sales(db_path, t)
    board = work(db_path, today=t.isoformat())
    sc = scorecard(db_path, t, 13, parts={"money": money, "ops": ops, "sales": sales})
    for k in ("_money_row", "_goal_4w"):
        money.pop(k, None)
    return {
        "as_of": t.isoformat(), "money": money, "scorecard": sc,
        "delivery": {k: ops[k] for k in ("available", "hours_week", "tasks_week", "by_client_7d")},
        "automations": ops["automations"], "sales": {"linkedin": sales["linkedin"]},
        "needs_you": board["needs_you"], "done_this_week": board["done_this_week"],
        "board_counts": board["counts"],
    }


# ── WORK BOARD ────────────────────────────────────────────────────────────────
def _lanes(conn) -> Dict[str, dict]:
    if not _has_table(conn, "work_lanes"):
        return {}
    return {r["card_key"]: dict(r) for r in conn.execute("SELECT * FROM work_lanes")}


def _call_cards(conn, today: date) -> List[dict]:
    """One card per call: HIS open promises from it (owner 'you'), with how
    many other promises the call produced, never listed one by one."""
    from modules.chief_of_staff import promise_lapse as pl
    calls: Dict[str, dict] = {}
    for r in conn.execute(
            "SELECT id, who, text, due, client_id, source_cite, created_at FROM commitments"
            " WHERE state='open' ORDER BY created_at"):
        cite = (r["source_cite"] or "").split(" @")[0].strip()
        key = "call:" + cite
        c = calls.setdefault(key, {"cite": cite, "mine": [], "others": defaultdict(int),
                                    "client_id": None, "first": r["created_at"]})
        whose = pl.owner(r["text"], r["who"])
        if whose == "you":
            c["mine"].append({"id": r["id"], "text": r["text"], "due": r["due"]})
        else:
            c["others"][whose] += 1
        c["client_id"] = c["client_id"] or r["client_id"]
    out = []
    reg = _registry()
    for key, c in calls.items():
        if not c["mine"]:
            continue
        src = conn.execute("SELECT title, occurred_dt, client_id FROM sources WHERE source_ref=?",
                           (c["cite"],)).fetchone() if c["cite"] else None
        cid = (src["client_id"] if src else None) or c["client_id"]
        cname = ((reg.by_id.get(cid) or {}).get("name") if (reg and cid) else None) or cid
        day = ((src["occurred_dt"] if src else None) or c["first"] or "")[:10]
        kind = c["cite"].split("/")[0] if c["cite"] else "note"
        where = {"fathom": "Call recording", "upwork": "Upwork message", "note": "Your note"}.get(kind, kind)
        title_src = (src["title"] if src else None) or where
        n = len(c["mine"])
        others = dict(c["others"])
        bits = []
        if others.get("unnamed"):
            bits.append(f"{others['unnamed']} with no owner named")
        if others.get("team"):
            bits.append(f"{others['team']} for the team")
        if others.get("client"):
            bits.append(f"{others['client']} by them")
        out.append({
            "key": key, "type": "call", "area": "clients",
            "title": (f"{cname} — " if cname else "") + (f"{title_src}, {day}" if day else title_src)
                     + f": {n} promise{'s' if n != 1 else ''} of yours",
            "why": c["mine"][0]["text"] + (f" (+{n - 1} more)" if n > 1 else ""),
            "client_id": cid, "client": cname, "source": where, "day": day,
            "items": c["mine"], "others": others,
            "others_line": ("Also from this call, not on your plate: " + ", ".join(bits)) if bits else None,
            "default_lane": "triage", "since": day,
            "done_means": "every promise of yours from this call is delivered",
        })
    return out


def _invoice_cards(conn, today: date) -> List[dict]:
    if not _has_table(conn, "invoices"):
        return []
    from modules.finance import invoices as inv
    reg = _registry()
    out = []
    for it in inv.owed(conn, today.isoformat()).get("invoices", []):
        cid = it.get("client_id")
        cname = ((reg.by_id.get(cid) or {}).get("name") if (reg and cid) else None) or cid or "client"
        usd = (it.get("amount_minor") or 0) / 100.0
        no = (it.get("invoice_no") or "").replace("INV-2627-", "#")
        late = it.get("days_late") or 0
        if late > 0:
            out.append({"key": f"invoice:{it['id']}", "type": "invoice", "area": "money",
                        "title": f"Chase {cname} — {no or 'invoice'} ${usd:,.2f}, {late} day{'s' if late != 1 else ''} late",
                        "why": f"Sent {it.get('issued_on')}, due {it.get('due_on')}"
                               + (f", reminded {it.get('reminders')}x" if it.get("reminders") else "")
                               + ". It closes by itself when the money arrives.",
                        "client_id": cid, "client": cname, "source": "Invoice email", "day": it.get("issued_on"),
                        "url": it.get("url"), "default_lane": "triage", "since": it.get("due_on"),
                        "done_means": "the payment arrives (automatic)"})
        else:
            out.append({"key": f"invoice:{it['id']}", "type": "invoice", "area": "money",
                        "title": f"{cname} — {no or 'invoice'} ${usd:,.2f}, due {it.get('due_on')}",
                        "why": f"Sent {it.get('issued_on')} for {it.get('period_label') or 'the period'}. Comes back here if it goes late.",
                        "client_id": cid, "client": cname, "source": "Invoice email", "day": it.get("issued_on"),
                        "url": it.get("url"), "default_lane": "waiting", "since": it.get("issued_on"),
                        "done_means": "the payment arrives (automatic)"})
    return out


def _transit_cards(conn) -> List[dict]:
    out = []
    for mod_name, rail in (("paypal_mail", "PayPal"), ("razorpay_mail", "Razorpay")):
        try:
            mod = __import__(f"modules.finance.{mod_name}", fromlist=["payments"])
            for p in mod.payments(conn):
                if p.get("landing"):
                    continue
                usd = (p.get("amount_minor") or 0) / 100.0
                out.append({"key": f"transit:{p['canonical_key']}", "type": "transit", "area": "money",
                            "title": f"{rail} → bank: ${usd:,.2f} from {p.get('payer') or 'a client'}",
                            "why": f"Paid on {rail} on {p.get('d')}; not in the bank yet.",
                            "source": f"{rail} email", "day": p.get("d"), "default_lane": "waiting",
                            "since": p.get("d"), "done_means": "the bank statement shows it (automatic)"})
        except Exception:
            pass
    return out


def _automation_card(db_path, today: date) -> List[dict]:
    a = _ops(db_path, today)["automations"]
    if not a.get("available") or not a.get("stuck"):
        return []
    worst = ", ".join(f"{c['name']} {c['stuck']}" for c in a["by_client"] if c["stuck"])[:140]
    return [{"key": "automations:stuck", "type": "automations", "area": "systems",
             "title": f"{a['stuck']} client automation{'s' if a['stuck'] != 1 else ''} stuck more than 2 days",
             "why": f"{worst}. {a['resolved_7d']} others closed on their own this week"
                    + (f" (median {a['median_minutes_to_fix']} min)." if a.get("median_minutes_to_fix") else "."),
             "source": "Ops", "default_lane": "triage", "rows": a["stuck_rows"],
             "done_means": "each one is fixed or switched off in Ops"}]


def _hire_cards(conn, now: datetime) -> List[dict]:
    """A person he hired is waiting on him in the Upwork chat (2026-12-05: "are
    you not checking the upwork chats"). The rule is hire_chats.waiting_on_him
    — the hire wrote last, it asks or needs something, it is addressed to him
    or to nobody (a message to Jay is Jay's and shows on Team only), and it
    has waited WAIT_HOURS — the same reader Team uses. Keyed on the room AND
    the story, so a newer message is a new card; his answer in the chat clears
    it on the next read of the hiring rail."""
    from modules.cockpit.data import ROOM_URL
    from modules.upwork import hire_chats as hc
    out = []
    try:
        rooms = hc.load(conn, now=now)
    except Exception:                       # a chat table problem costs these cards, never the board
        return []
    for room in rooms:
        ev = hc.evidence(room, now=now)
        if not hc.waiting_on_him(ev):
            continue
        last = ev["last"]
        d = _d(last.get("day"))
        when = f"{d.day} {d.strftime('%b')}" if d else "a while"
        # the question first — a card shows three lines, and the ask is the point
        why = last.get("line") or ""
        if last.get("ask"):
            why = f"Asks: “{last['ask']}” — {why}" if why else f"Asks: “{last['ask']}”"
        out.append({"key": f"hire:{room['room_id']}:{last['story_id']}", "type": "hire", "area": "team",
                    "title": f"{ev['first']} is waiting on you since {when}",
                    "why": why, "client": None, "who": ev["person"], "source": "Upwork chat",
                    "day": last.get("day"), "url": ROOM_URL.format(tid=room["room_id"]),
                    "default_lane": "triage", "since": last.get("day"),
                    "done_means": "you answer in the Upwork chat — the card clears on the hiring"
                                  " rail's next read (daily 07:05 IST, or Run on Systems)"})
    return out


def _engine_cards(conn) -> List[dict]:
    """The card engine's own open nudges, except promise cards (the call cards
    above replace them)."""
    out = []
    for r in conn.execute(
            "SELECT dedup_key, kind, title, action, due, client, created_at, refreshed_at FROM nudges"
            " WHERE state='open' AND kind != 'commitment_due' ORDER BY urgency DESC"):
        area = {"escalate_client": "clients", "system": "systems", "stalled_milestone": "money",
                "lost_pattern": "sales", "hotlead_no_loom": "sales", "followup": "clients"}.get(r["kind"], "clients")
        out.append({"key": r["dedup_key"], "type": "nudge", "kind": r["kind"], "area": area,
                    "title": r["title"], "why": r["action"] or "", "client": r["client"],
                    "source": "Card engine", "day": (r["created_at"] or "")[:10], "due": r["due"],
                    "default_lane": "triage", "since": (r["created_at"] or "")[:10],
                    "done_means": r["action"] or "done"})
    return out


def work(db_path: Optional[Path] = None, today: Optional[str] = None, *,
         _now: Optional[datetime] = None) -> dict:
    """GET /api/work — the board. The system decides what each card is; the
    lane is his (work_lanes), defaulting by type. Later cards whose day has
    come go back to Triage by themselves. `_now` is a test clock (a leading
    underscore: no URL can set it)."""
    t = _today(today)
    # "waiting 12 hours" needs a clock, not a day: the real one on the real
    # today, noon IST on any other day asked for
    real = datetime.now(config.TZ)
    now = _now or (real if t == real.date() else
                   datetime.combine(t, time(12), config.TZ)).astimezone(timezone.utc)
    conn = _ro(db_path)
    try:
        lanes = _lanes(conn)
        cards = (_call_cards(conn, t) + _invoice_cards(conn, t) + _transit_cards(conn)
                 + _engine_cards(conn) + _hire_cards(conn, now))
    finally:
        conn.close()
    cards += _automation_card(db_path, t)
    cols = {k: [] for k in LANES}
    for c in cards:
        dec = lanes.get(c["key"])
        lane = dec["lane"] if dec else c["default_lane"]
        if lane in ("later", "waiting") and dec and dec.get("wake_on") and dec["wake_on"] <= t.isoformat():
            lane = "triage"
        if lane == "done" and dec:
            continue                              # shown from the Done log below
        c["lane"] = lane
        c["wake_on"] = dec.get("wake_on") if dec else None
        cols[lane].append(c)
    week_start = _monday(t).isoformat()
    done = _done_log(db_path, week_start, lanes)
    # first in a lane: money late, automations stuck, a person waiting on him
    first = ("invoice", "automations", "hire")
    for k in cols:
        cols[k].sort(key=lambda c: (c["type"] not in first, -(int((c.get("day") or "0000-00-00").replace("-", "")))))
    needs = cols["week"][:WEEK_WIP] + [c for c in cols["triage"] if c["type"] in first]
    needs += [c for c in cols["triage"] if c not in needs]
    return {
        "as_of": t.isoformat(), "wip": WEEK_WIP,
        "columns": {k: cols[k] for k in ("triage", "week", "waiting", "later")},
        "done_this_week": done,
        "counts": {k: len(cols[k]) for k in ("triage", "week", "waiting", "later")} | {"done": len(done)},
        "needs_you": [{k: c.get(k) for k in ("key", "type", "area", "title", "why", "client", "source", "lane", "url")}
                      for c in needs[:6]],
    }


def _done_log(db_path, week_start: str, lanes: Dict[str, dict]) -> List[dict]:
    out = []
    for k, d in lanes.items():
        if d["lane"] == "done" and (d["moved_at"] or "")[:10] >= week_start:
            out.append({"title": d["title"] or k, "day": (d["moved_at"] or "")[:10], "how": "you",
                        "area": d.get("area")})
    conn = _ro(db_path)
    try:
        if _has_table(conn, "invoices"):
            for r in conn.execute(
                    "SELECT client_id, invoice_no, amount_minor, closed_seen_on, closed_reason FROM invoices"
                    " WHERE state='closed' AND closed_reason='paid' AND amount_minor IS NOT NULL"
                    " AND closed_seen_on >= ? AND first_seen_at < closed_seen_on", (week_start,)):
                usd = (r["amount_minor"] or 0) / 100.0
                reg = _registry()
                who = ((reg.by_id.get(r["client_id"]) or {}).get("name") if (reg and r["client_id"]) else None) \
                    or r["client_id"] or "A client"
                out.append({"title": f"{who} paid {(r['invoice_no'] or 'an invoice').replace('INV-2627-', '#')}"
                                     + (f" (${usd:,.2f})" if usd else ""),
                            "day": r["closed_seen_on"], "how": "automatic", "area": "money"})
        for r in conn.execute(
                "SELECT text, updated_at FROM commitments WHERE state='done' AND substr(updated_at,1,10) >= ?",
                (week_start,)):
            out.append({"title": r["text"][:120], "day": (r["updated_at"] or "")[:10], "how": "promise kept",
                        "area": "clients"})
    finally:
        conn.close()
    out.sort(key=lambda x: x["day"] or "", reverse=True)
    return out[:20]


def work_move(db_path: Optional[Path], body: dict) -> dict:
    """POST /api/work/move — {key, lane, title?, area?, wake_on?}. Puts a card in
    a lane. Done on a call card closes HIS promises from that call; Drop drops
    them (reversible: review_state='dropped_by_you'). On an engine card, Done
    and Drop also go through the engine's own action so it agrees."""
    key = (body or {}).get("key")
    lane = (body or {}).get("lane")
    if not key or lane not in LANES:
        return {"ok": False, "error": f"need key and lane in {LANES}"}
    wake_on = (body or {}).get("wake_on")
    if wake_on:
        try:
            date.fromisoformat(wake_on)
        except ValueError:
            return {"ok": False, "error": "wake_on must be YYYY-MM-DD"}
    stamp = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    with db.connect(db_path or config.DB_PATH) as conn:
        if lane == "week" and not _lanes(conn).get(key, {}).get("lane") == "week":
            n = conn.execute("SELECT COUNT(*) FROM work_lanes WHERE lane='week'").fetchone()[0]
            if n >= WEEK_WIP:
                return {"ok": False, "error": f"This week already holds {WEEK_WIP}. Finish or move one first."}
        conn.execute(
            "INSERT INTO work_lanes (card_key, lane, wake_on, title, area, moved_at) VALUES (?,?,?,?,?,?)"
            " ON CONFLICT(card_key) DO UPDATE SET lane=excluded.lane, wake_on=excluded.wake_on,"
            " title=COALESCE(excluded.title, work_lanes.title), area=COALESCE(excluded.area, work_lanes.area),"
            " moved_at=excluded.moved_at",
            (key, lane, wake_on, (body or {}).get("title"), (body or {}).get("area"), stamp))
        touched = 0
        if key.startswith("call:") and lane in ("done", "dropped"):
            from modules.chief_of_staff import promise_lapse as pl
            cite = key[5:]
            ids = [r["id"] for r in conn.execute(
                "SELECT id, who, text FROM commitments WHERE state='open' AND"
                " (source_cite = ? OR source_cite LIKE ?)", (cite, cite + " @%"))
                if pl.owner(r["text"], r["who"]) == "you"]
            for i in ids:
                if lane == "done":
                    conn.execute("UPDATE commitments SET state='done', updated_at=? WHERE id=?", (stamp, i))
                else:
                    conn.execute("UPDATE commitments SET state='dropped', review_state='dropped_by_you',"
                                 " updated_at=? WHERE id=?", (stamp, i))
            touched = len(ids)
    if lane in ("done", "dropped") and not key.split(":")[0] in ("call", "invoice", "transit", "automations", "hire"):
        try:
            from modules.cockpit import actions
            actions.cos_nudge(db_path, {"dedup_key": key, "action": "done" if lane == "done" else "dismiss"})
        except Exception:
            pass
    return {"ok": True, "key": key, "lane": lane, "promises_changed": touched}
