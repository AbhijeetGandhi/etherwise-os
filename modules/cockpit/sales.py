"""Sales — "Where's the next client?" (the cockpit redesign he picked, phase 3,
2026-12-05). Spec: etherwise-v3-cockpit-redesign-2026-12.md §1 finding 8, §2
(the Sales row), §5.7 "Leads that move themselves", §6 phase 3.

    GET /api/sales -> sales()

The finding it answers (4 Dec): sales was split three ways — Pipeline, Upwork,
LinkedIn each with a funnel, the Leads view counting 11 "new leads" of which
seven were CCOH (a client since 19 Nov) and one a GST helpdesk ticket — and no
screen named the constraint: one Upwork proposal a week against his ten, with
dozens of drafts written. This reader puts every channel side by side, names
the constraint in his own numbers, and builds ONE board of deals.

ONE DEFINITION PER NUMBER — every figure is its twin's, from its twin's reader:
  * proposals / replies per week, LinkedIn  home._sales() — Home's scorecard rows
    and its "New business" card, imported, never recomputed (home.py is not
    edited from here). The per-week proposal ids behind each bar repeat that
    loop over the same facts, and tests/test_sales.py pins the counts equal.
  * drafts ready   data._drafts_waiting_sql() in the window Upwork › Jobs ›
                   "Drafts to review" uses (config.TODAY_FRESH_LEAD_DAYS)
  * leads          leads.leads() — the old Leads view's rows and counts
  * LinkedIn       linkedin.linkedin() — the tracker copy, with its as-of; the
                   scheduled sync is PAUSED (config.SOURCES) and the page says so
  * payments       data.money_transactions() rows (the Money tab's own ladder,
                   doctor-gated) — no SQL over `transactions` is written here
  * clients        core/registry (kind / found_via / referred_by / emails)

A DEAL MOVES ON EVIDENCE, read at request time — never a dropdown, never a
write. Evidence per company, each with its date and where it came from:
    New lead            a website form / inbound email from a buyer; an Upwork
                        invitation not yet answered
    Talking             they wrote back on Upwork; they wrote again after the
                        first mail; a consultation call booked, accepted or held;
                        a call on the calendar; a LinkedIn buyer conversation
    Proposal / contract an Upwork contract or offer, an invoice sent, work
                        logged in Ops — and no payment yet
    Won                 the FIRST payment (the ledger), since WON_MONTHS back
    Lost                Upwork closed the conversation (they hired someone else,
                        the job expired, you withdrew) inside LOST_DAYS, and
                        nothing moved after it
Existing clients (paid before the evidence, or before the Won window) and
non-buyers (vendor and talent pitches, downloads, helpdesk tickets, our own
mail) never count as leads. Every card carries the evidence that placed it.

No model calls, no writes (cockpit law). `today` is a positional test clock —
no URL can reach it (server.QUERY_PARAMS is opt-in).
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

from core import config

# ── the rules, in one place (the page prints them from `rules`) ──────────────
PROPOSAL_GOAL = 10      # Home's scorecard goal for "Upwork proposals sent" (home.home)
REPLY_GOAL = 2          # Home's scorecard goal for "Upwork clients who wrote back"
WON_MONTHS = 4          # Won = first payment on or after the 1st of the month this many months back
LOST_DAYS = 90          # Lost = a conversation that closed inside this many days
ACTIVE_DAYS = 90        # a deal stays on the board while its newest evidence is this recent
QUIET_DAYS = 180        # older than ACTIVE_DAYS, younger than this: listed under the board as gone quiet
UPWORK_DAYS = 400       # Upwork conversations are read back this far (a won client's first proposal)
TOP_DRAFTS = 6          # the best drafts the Upwork tab lists (all of them open in the drill)
EVIDENCE_CAP = 16       # evidence lines kept per deal (the drill says when it is a cut)

STAGES = [("lead", "New lead"), ("talking", "Talking"), ("contract", "Proposal / contract"),
          ("won", "Won"), ("lost", "Lost")]
_RANK = {"lead": 1, "talking": 2, "contract": 3}
_OURS = ("etherwise.io",)
_FREEMAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com",
             "me.com", "proton.me", "protonmail.com", "aol.com", "live.com", "msn.com"}
# a helpdesk ticket is somebody's support desk answering YOU, never a buyer
_HELPDESK_DOMAIN = re.compile(r"(^|\.)(zohodesk|zendesk|freshdesk|helpscout|kayako)\.", re.I)
_TICKET_SUBJECT = re.compile(r"\[##\s*\d+\s*##\]", re.I)
_REFERRAL_SUBJECT = re.compile(r"\b(referral|referred|introduc\w*|please meet)\b", re.I)
_CALENDAR_SUBJECT = re.compile(r"^(?:re:\s*)?(?:updated invitation|invitation|accepted|new event)\s*:", re.I)
# Calendly: "Appointment booked: Etherwise Consultation Call (30 min) (Name) @ Tue 3 Nov 2026 8:30pm ..."
_BOOKING = re.compile(r"^(Appointment booked|Appointment cancelled|Accepted)\s*:\s*(?:Etherwise\s+)?"
                      r"Consultation Call\s*\(\s*\d+\s*min\s*\)\s*\(([^)]+)\)(?:\s*@\s*([^()]+))?", re.I)
_RECORDED_CALL = re.compile(r"^(?:Etherwise\s+)?Consultation Call\s*\(\s*\d+\s*min\s*\)\s*\(([^)]+)\)", re.I)
_FROM = re.compile(r'From:\s*"?([^"<>\r\n]{2,80}?)"?\s*<([^<>\s]+@[^<>\s]+)>')
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                       "nov", "dec"), start=1)}
_PITCH_WORDS = (("vendor_pitch", "a vendor pitching a service"), ("talent_pitch", "someone offering their services"),
                ("website_download", "a case-study download, not an inquiry"),
                ("download", "a case-study download, not an inquiry"), ("marketing", "marketing mail"))


# ── small helpers ─────────────────────────────────────────────────────────────
def _today(today: Optional[str]) -> date:
    if today:
        return date.fromisoformat(str(today)[:10])
    return datetime.now(config.TZ).date()


def _day(ts) -> Optional[str]:
    """Any timestamp this database holds -> its IST calendar day, or None."""
    if not ts:
        return None
    s = str(ts).strip()
    if len(s) <= 10:
        try:
            return date.fromisoformat(s[:10]).isoformat()
        except ValueError:
            return None
    from modules.cockpit.portfolio import _utc
    dt = _utc(s)
    return dt.astimezone(config.TZ).date().isoformat() if dt else None


def _d(s) -> Optional[date]:
    try:
        return date.fromisoformat(str(s)[:10])
    except (TypeError, ValueError):
        return None


def _dm(day: Optional[str]) -> str:
    dd = _d(day)
    return f"{dd.day} {dd.strftime('%b')}" if dd else "—"


def _usd(x) -> str:
    v = round(float(x or 0), 2)
    return f"${v:,.0f}" if float(v).is_integer() else f"${v:,.2f}"


def _plural(n: int, one: str, many: Optional[str] = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _norm(s: Optional[str]) -> str:
    from modules.cockpit import data
    return data._deaccent(s or "")


def _registry():
    try:
        from core import registry
        return registry.load()
    except Exception:                       # noqa: BLE001 — a broken registry costs names, not the page
        return None


def _has(conn, table: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                             (table,)).fetchone())


def won_since(t: date) -> date:
    """The 1st of the month WON_MONTHS before this one (5 Dec 2026 -> 1 Aug)."""
    y, m = t.year, t.month - WON_MONTHS
    while m < 1:
        y, m = y - 1, m + 12
    return date(y, m, 1)


def rules(t: date) -> dict:
    return {"proposal_goal": PROPOSAL_GOAL, "reply_goal": REPLY_GOAL,
            "won_since": won_since(t).isoformat(), "won_months": WON_MONTHS,
            "lost_days": LOST_DAYS, "active_days": ACTIVE_DAYS, "quiet_days": QUIET_DAYS,
            "drafts_days": config.TODAY_FRESH_LEAD_DAYS, "hot_at": config.HOT_LEAD_THRESHOLD}


# ── who a name / address / Upwork label belongs to ───────────────────────────
def _label(raw: Optional[str], reg) -> dict:
    """An Upwork `client_company` ('<person>, <company>') -> {cid, person,
    company}. The registry answers first — the whole label, then each part,
    exactly one client or none (data._contract_client's composite rule, on the
    registry passed in); otherwise the part after the comma is the company
    unless it is only the person's own name again ('Amanda T', 'Nazareth')."""
    s = (raw or "").strip()
    if not s:
        return {"cid": None, "person": None, "company": None}
    parts = [p.strip() for p in s.split(",") if p.strip()]
    cid = None
    if reg is not None:
        try:
            from modules.cockpit import data
            cid = reg.match_name(s) or data._registry_id(s, reg)
            if not cid and len(parts) > 1:
                ids = {reg.match_name(p) or data._registry_id(p, reg) for p in parts}
                ids.discard(None)
                cid = ids.pop() if len(ids) == 1 else None
        except Exception:                   # noqa: BLE001
            cid = None
    person = parts[0] if parts else s
    company = None
    if len(parts) > 1:
        tail = parts[-1]
        first = _norm(person).split(" ")[0] if person else ""
        tnorm = _norm(tail)
        same = (tnorm == first or tnorm == _norm(person)
                or re.fullmatch(re.escape(first) + r" [a-z]\.?", tnorm) is not None)
        company = None if same else tail
    return {"cid": cid, "person": person, "company": company}


def _domain(email: Optional[str]) -> Optional[str]:
    e = (email or "").strip().lower()
    return e.rsplit("@", 1)[-1] if "@" in e else None


def _company_key(addr: Optional[str], reg) -> Optional[str]:
    """An email address -> the registry client that claims it, else 'mail:<domain>'
    (the address itself on free mail). Our own domain is nobody's company."""
    a = (addr or "").strip().lower()
    if "@" not in a:
        return None
    if reg is not None:
        try:
            cid = reg.match_email(a)
        except Exception:                   # noqa: BLE001
            cid = None
        if cid:
            return cid
    dom = _domain(a)
    if not dom or dom in _OURS:
        return None
    return "mail:" + (a if dom in _FREEMAIL else dom)


# ── the payments: who paid first when (the Money tab's own rows) ─────────────
def _payments(db_path, reg) -> dict:
    """{blocked, first: {key: {day, usd, source, w}}, rows: {key: [rows]},
    names: {norm name: key}} — keys are registry ids, or 'name:<w>' for a payer
    the registry does not hold (portfolio._Who, the Clients page's keying)."""
    from modules.cockpit import data, portfolio
    tx = data.money_transactions(db_path, bucket="revenue,refund")
    if tx.get("blocked"):
        return {"blocked": True, "reds": tx.get("reds") or [], "first": {}, "rows": {}, "names": {}}
    who = portfolio._Who(reg)
    first: Dict[str, dict] = {}
    rows: Dict[str, list] = defaultdict(list)
    names: Dict[str, str] = {}
    for r in tx.get("rows") or []:
        if r.get("b") not in ("revenue", "refund"):
            continue
        k = who(r.get("w"))
        if not k:
            continue
        rows[k].append(r)
        if r.get("w"):
            names.setdefault(_norm(r["w"]), k)
        if r.get("b") == "revenue" and float(r.get("u") or 0) > 0 and r.get("dt"):
            f = first.get(k)
            if f is None or r["dt"] < f["day"]:
                first[k] = {"day": r["dt"], "usd": float(r["u"]), "source": r.get("s") or "", "w": r.get("w")}
    return {"blocked": False, "first": first, "rows": rows, "names": names}


# ── the deals ─────────────────────────────────────────────────────────────────
class _Deals:
    """Every company with a sales signal, and the evidence that places it."""

    def __init__(self, reg, pay: dict, t: date):
        self.reg, self.pay, self.t = reg, pay, t
        self.won_since = won_since(t).isoformat()
        self.D: Dict[str, dict] = {}

    def is_reg(self, key: Optional[str]) -> bool:
        return bool(key) and self.reg is not None and key in getattr(self.reg, "by_id", {})

    def name_of(self, key: str) -> str:
        if self.is_reg(key):
            return self.reg.canonical(key) or key
        return key.split(":", 1)[-1]

    def first_paid(self, key: Optional[str], *names) -> Optional[dict]:
        f = self.pay["first"].get(key) if key else None
        if f is None:
            for n in names:
                k2 = self.pay["names"].get(_norm(n)) if n else None
                if k2 and self.pay["first"].get(k2):
                    return self.pay["first"][k2]
        return f

    def paid_before(self, key: Optional[str], day: Optional[str], *names) -> Optional[dict]:
        """The first payment when it came BEFORE `day` (a client at the time),
        or before the Won window (an existing client) — else None."""
        f = self.first_paid(key, *names)
        if not f:
            return None
        if f["day"] < self.won_since or (day and f["day"] < day):
            return f
        return None

    def get(self, key: str, name: Optional[str] = None) -> dict:
        d = self.D.get(key)
        if d is None:
            d = self.D[key] = {"key": key, "name": name or self.name_of(key), "ev": [], "channels": set(),
                               "people": set(), "registry_id": key if self.is_reg(key) else None,
                               "names": set(), "rows": {"leads": [], "proposals": [], "payments": []}}
        elif name and not d["registry_id"] and d["name"] == key.split(":", 1)[-1]:
            d["name"] = name
        if name:
            d["names"].add(name)
        return d

    def add(self, key: str, day: Optional[str], kind: str, words: str, *, channel: str,
            stage: Optional[str] = None, link: Optional[str] = None, name: Optional[str] = None,
            person: Optional[str] = None) -> None:
        if not day or not key:
            return
        d = self.get(key, name)
        d["ev"].append({"day": day, "kind": kind, "stage": stage, "words": words, "channel": channel,
                        "link": link})
        d["channels"].add(channel)
        if person:
            d["people"].add(person)


def _upwork(conn, deals: _Deals, reg, t: date) -> dict:
    """Upwork: every proposal or invitation the client answered (a room), read
    back UPWORK_DAYS. Returns {key: [proposal ids]} of the conversations Upwork
    still has live (an interview), for the Interviewing figure."""
    from modules.cockpit import data, lifecycle
    if not (_has(conn, "proposal_outcomes") and _has(conn, "proposals")):
        return {}
    lo = (t - timedelta(days=UPWORK_DAYS)).isoformat()
    rows = [dict(r) for r in conn.execute(
        "SELECT po.proposal_id pid, po.sent_dt, po.kind, po.job_title, po.job_url, po.job_id,"
        " po.client_company, po.room_id, po.room_created_dt, po.replied, po.hired, po.client_did,"
        " po.upwork_status, po.status_reason, p.status AS v3_status, p.modified_dt,"
        " t.client_id AS room_client"
        " FROM proposal_outcomes po LEFT JOIN proposals p ON p.id = po.proposal_id"
        " LEFT JOIN threads t ON t.id = po.room_id"
        " WHERE (po.replied = 1 OR po.hired = 1) AND po.sent_dt >= ? ORDER BY po.sent_dt", (lo,))]
    rooms = sorted({r["room_id"] for r in rows if r["room_id"]})
    talk: Dict[str, dict] = {}
    for i in range(0, len(rooms), 400):
        chunk = rooms[i:i + 400]
        for room, dr, dt, msg in conn.execute(
                "SELECT thread_id, lower(direction), created_dt, message FROM messages WHERE thread_id IN ("
                + ",".join("?" * len(chunk)) + ") ORDER BY created_dt", chunk):
            who = lifecycle._DIR.get(dr)
            if not who:
                continue                     # Upwork's own system lines are nobody's reply
            s = talk.setdefault(room, {"them_first": None, "last": None, "last_from": None,
                                       "them": 0, "us": 0, "call": None})
            dd = _day(dt)
            s[who] += 1
            if who == "them" and not s["them_first"]:
                s["them_first"] = dd
            s["last"], s["last_from"] = dd, who
            if msg and not s["call"] and lifecycle._CALL.search(msg):
                s["call"] = dd
    contracts = defaultdict(list)
    if _has(conn, "contracts"):
        for c in conn.execute("SELECT id, title, upwork_status, contract_type, start_dt, thread_id, job_id"
                              " FROM contracts"):
            c = dict(c)
            if c["thread_id"]:
                contracts[c["thread_id"]].append(c)
            if c["job_id"]:
                contracts["job:" + str(c["job_id"])].append(c)
    # (offers are NOT read: that rail has not been fed since June — "offers are
    # never ingested", data.UPWORK_UNMEASURED — so its dates are the sync's,
    # not the offer's. An accepted offer is a contract, and contracts ARE fed.)
    live: Dict[str, list] = defaultdict(list)
    for r in rows:
        lab = _label(r["client_company"], reg)
        cid = r["room_client"] or lab["cid"]
        sent = _day(r["sent_dt"])
        key = cid or "up:" + _norm(lab["company"] or lab["person"] or r["pid"])
        if deals.paid_before(key, sent, lab["company"], lab["person"]):
            continue                         # a client already: their rooms are work, not a deal
        company = (deals.name_of(cid) if cid else None) or lab["company"] or lab["person"] or "An Upwork client"
        room_url = data.ROOM_URL.format(tid=r["room_id"]) if r["room_id"] else None
        job = (r["job_title"] or "a job")[:90]
        d = deals.get(key, company)
        d["rows"]["proposals"].append(r["pid"])
        for n in (lab["company"], lab["person"]):
            if n:
                d["names"].add(n)
        if lab["person"]:
            d["people"].add(lab["person"])
        if r["kind"] == "invite":
            deals.add(key, sent, "invite", f"Invited you to '{job}' on Upwork", channel="upwork",
                      stage="lead", link=r["job_url"])
        else:
            deals.add(key, sent, "proposal", f"You sent a {'cold ' if r['kind'] == 'cold' else ''}proposal"
                      f" for '{job}'", channel="upwork", link=r["job_url"])
        s = talk.get(r["room_id"] or "")
        if s and s["them_first"]:
            deals.add(key, s["them_first"], "wrote",
                      "They wrote on Upwork" if r["kind"] == "invite" else "They wrote back on Upwork",
                      channel="upwork", stage="talking", link=room_url)
        elif r["replied"] and r["kind"] != "invite":
            deals.add(key, _day(r["room_created_dt"]) or sent, "wrote",
                      "They wrote back on Upwork (the messages are not stored yet)", channel="upwork",
                      stage="talking", link=room_url)
        if s and s["call"]:
            # a call MENTIONED is not a call held: it never outranks their reply
            deals.add(key, s["call"], "mention", "A call came up in the Upwork messages", channel="upwork",
                      stage="talking", link=room_url)
        if s and s["last"]:
            deals.add(key, s["last"], "note", ("They" if s["last_from"] == "them" else "You")
                      + f" wrote last ({s.get('them', 0)} from them, {s.get('us', 0)} from you)",
                      channel="upwork", link=room_url)
        seen_c = set()
        for c in contracts.get(r["room_id"] or "", []) + contracts.get("job:" + str(r["job_id"] or ""), []):
            if c["id"] in seen_c:
                continue
            seen_c.add(c["id"])
            deals.add(key, _day(c["start_dt"]), "contract",
                      f"Upwork contract '{(c['title'] or job)[:80]}' started"
                      f" ({(c['contract_type'] or 'contract').lower()})", channel="upwork",
                      stage="contract", link=room_url)
        lost = None
        if not r["hired"]:
            reason = (r["status_reason"] or "").strip()
            if r["client_did"] == "hired_other":
                lost = "Upwork: they hired someone else"
            elif r["v3_status"] == "Withdrawn" or r["upwork_status"] == "Withdrawn":
                lost = "You withdrew the proposal"
            elif r["upwork_status"] == "Declined":
                lost = "Declined on Upwork"
            elif r["v3_status"] in ("Lost", "Expired") or r["upwork_status"] == "Archived":
                lost = ("Upwork: the job expired" if "expired" in reason.lower()
                        else "Upwork: all positions filled" if "filled" in reason.lower()
                        else f"Upwork closed it ({reason})" if reason else "Upwork closed the job")
        if lost:
            when = _day(r["modified_dt"]) or (s or {}).get("last") or sent
            deals.add(key, when, "lost", lost, channel="upwork", stage="lost", link=room_url)
        elif r["v3_status"] == "Interview" or r["upwork_status"] == "Activated":
            live[key].append(r["pid"])
        if r["hired"]:
            deals.add(key, _day(r["modified_dt"]) or sent, "contract", "Upwork marks the proposal hired",
                      channel="upwork", stage="contract", link=room_url)
    if _has(conn, "upwork_invitations"):
        for r in conn.execute("SELECT id, job_title, client_name, state, created_dt, first_seen_at"
                              " FROM upwork_invitations"):
            if (r["state"] or "pending") in ("applied", "resolved", "declined", "expired", "archived"):
                continue
            lab = _label(r["client_name"], reg)
            key = lab["cid"] or "up:" + _norm(lab["company"] or lab["person"] or r["job_title"] or r["id"])
            day = _day(r["created_dt"] or r["first_seen_at"])
            if deals.paid_before(key, day, lab["company"], lab["person"]):
                continue
            deals.add(key, day, "invite", f"Invited you to '{(r['job_title'] or 'a job')[:90]}' — not answered yet",
                      channel="upwork", stage="lead",
                      name=lab["company"] or lab["person"] or "An Upwork client", person=lab["person"])
    return live


def _names_index(conn, reg, lead_rows: list, lo: str) -> Dict[str, str]:
    """{normalised display name: company key} from the From: lines of their
    own mail (a lead's snippet, a mapped email) — so the 'Danielle RILEY' who
    booked a call is the 'Danielle RILEY <danielle@…>' who wrote. A name two
    companies claim is dropped: an ambiguous name is no evidence."""
    owners: Dict[str, set] = defaultdict(set)

    def take(text):
        for m in _FROM.finditer(text or ""):
            name, addr = m.group(1).strip(), m.group(2).strip().lower()
            key = _company_key(addr, reg)
            if key and name and "@" not in name:
                owners[_norm(name)].add(key)
    for r in lead_rows:
        take(r.get("snippet"))
    if _has(conn, "events"):
        for r in conn.execute(
                "SELECT substr(text, 1, 260) AS t FROM events WHERE source='email' AND ts >= ?"
                " AND (client_id IS NOT NULL OR exclude_reason LIKE 'filed:lead:%') AND text LIKE 'From:%'",
                (lo,)):
            take(r["t"])
    return {k: next(iter(v)) for k, v in owners.items() if len(v) == 1}


def _booked_for(when: Optional[str]) -> Optional[str]:
    """'Tue 3 Nov 2026 8:30pm - 9pm' / 'Fri Jul 24, 2026 8:30am' -> an ISO day."""
    s = (when or "").strip()
    m = re.search(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})", s)
    if m and m.group(2)[:3].lower() in _MONTHS:
        try:
            return date(int(m.group(3)), _MONTHS[m.group(2)[:3].lower()], int(m.group(1))).isoformat()
        except ValueError:
            return None
    m = re.search(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})", s)
    if m and m.group(1)[:3].lower() in _MONTHS:
        try:
            return date(int(m.group(3)), _MONTHS[m.group(1)[:3].lower()], int(m.group(2))).isoformat()
        except ValueError:
            return None
    return None


def _calls(conn, deals: _Deals, reg, names: Dict[str, str], lo: str) -> list:
    """Consultation calls: Calendly's 'Appointment booked / cancelled' mails, the
    invitee's 'Accepted:', and the recorded call itself (Fathom / Fireflies /
    ClickUp notetaker titles). The person's company is what their own mail says,
    or the registry's alias — else the person is the deal."""
    out = []

    def key_of(person: str) -> tuple:
        cid = None
        if reg is not None:
            try:
                cid = reg.match_name(person)
            except Exception:               # noqa: BLE001
                cid = None
        key = cid or names.get(_norm(person))
        return (key, True) if key else ("call:" + _norm(person), False)

    if _has(conn, "events"):
        # (a mail already filed as a lead row is read there, once — not here again)
        for r in conn.execute(
                "SELECT ts, subject, permalink FROM events WHERE source='email' AND ts >= ?"
                " AND subject LIKE '%Consultation Call%'"
                " AND COALESCE(exclude_reason, '') NOT LIKE 'filed:lead:%' ORDER BY ts", (lo,)):
            m = _BOOKING.match((r["subject"] or "").strip())
            if not m:
                continue
            verb, person, when = m.group(1).lower(), m.group(2).strip(), (m.group(3) or "").strip()
            key, known = key_of(person)
            day = _day(r["ts"])
            if deals.paid_before(key, day):
                continue                      # a client's call, not a sales call
            for_day = _booked_for(when)
            out.append({"day": day, "person": person, "what": verb, "for": for_day, "key": key})
            nm = None if known else person
            if verb.startswith("appointment booked"):
                deals.add(key, day, "call", f"{person} booked a consultation call"
                          + (f" for {_dm(for_day)}" if for_day else ""), channel="calendly", stage="talking",
                          link=r["permalink"], name=nm, person=person)
            elif verb.startswith("appointment cancelled"):
                deals.add(key, day, "note", f"{person} cancelled the consultation call"
                          + (f" of {_dm(for_day)}" if for_day else ""), channel="calendly", link=r["permalink"],
                          name=nm, person=person)
            else:
                deals.add(key, day, "call", f"{person} accepted the consultation call", channel="calendly",
                          stage="talking", link=r["permalink"], name=nm, person=person)
    if _has(conn, "sources"):
        for r in conn.execute(
                "SELECT occurred_dt, title, source_ref, client_id FROM sources WHERE source_type='fathom'"
                " AND occurred_dt >= ? AND title LIKE '%Consultation Call%'", (lo,)):
            m = _RECORDED_CALL.match((r["title"] or "").strip())
            if not m:
                continue
            person = m.group(1).strip()
            key, known = (r["client_id"], True) if r["client_id"] else key_of(person)
            day = _day(r["occurred_dt"])
            if deals.paid_before(key, day):
                continue
            out.append({"day": day, "person": person, "what": "held", "for": day, "key": key})
            deals.add(key, day, "call", f"Consultation call with {person} held (recorded)", channel="calendly",
                      stage="talking", name=None if known else person, person=person)
    return out


def _lead_groups(L: dict, deals: _Deals, reg) -> list:
    """The old Leads list, grouped by company, each with a verdict where the
    rows themselves decide it (one of us, pitches, a helpdesk, an existing
    client or a client's referral) — and every BUYER row placed as evidence on
    its company's deal; those get their verdict from the deal (_verdicts)."""
    groups: Dict[str, dict] = {}
    for r in sorted(L.get("rows") or [], key=lambda x: x.get("first_seen_at") or ""):
        email = (r.get("email") or "").strip().lower()
        dom = _domain(email) or (r.get("domain") or "").lower() or None
        key = _company_key(email, reg) or ("mail:" + (dom or email or str(r.get("id"))))
        cid = key if deals.is_reg(key) else None
        g = groups.get(key)
        if g is None:
            free = (dom in _FREEMAIL) if dom else True
            company = r.get("company")
            if company and dom and not free and r.get("source") != "website_form" and _norm(company) == _norm(
                    (dom.split(".")[0] if dom.count(".") == 1 else dom.split(".")[-2]).replace("-", " ")):
                company = dom                 # 'Dng' was only ever the domain, title-cased: say dng.ai
            g = groups[key] = {"key": key, "registry_id": cid,
                               "company": (deals.name_of(cid) if cid else None) or company
                               or (email if free else dom) or email,
                               "domains": [], "rows": [], "first": None, "last": None}
        if dom and dom not in g["domains"]:
            g["domains"].append(dom)
        day = _day(r.get("first_seen_at"))
        g["rows"].append({"id": r.get("id"), "day": day, "subject": r.get("subject"), "source": r.get("source"),
                          "status": r.get("status"), "note": r.get("note"), "permalink": r.get("permalink"),
                          "email": email, "name": r.get("name"), "snippet": (r.get("snippet") or "")[:240]})
        g["first"] = g["first"] or day
        g["last"] = day or g["last"]
    out = []
    for key, g in groups.items():
        rows = g["rows"]
        doms = g["domains"]
        first = rows[0]
        # the verdict's words never repeat its kind (the page shows the kind as a pill)
        verdict = None
        if any(dm in _OURS for dm in doms) or key is None:
            verdict = ("not_lead", "one of us — our own address")
        elif all(x["status"] == "no" for x in rows):
            note = " ".join((x["note"] or "") for x in rows).lower()
            why = next((w for k, w in _PITCH_WORDS if k in note), None)
            verdict = ("not_lead", why or "marked not a fit")
        elif any(_HELPDESK_DOMAIN.search(dm or "") for dm in doms) or all(
                _TICKET_SUBJECT.search(x["subject"] or "") for x in rows):
            verdict = ("not_lead", "a support desk answering your own ticket"
                       f" ('{(first['subject'] or '')[:60]}')")
        else:
            ex = deals.paid_before(key, first["day"], g["company"])
            if ex:
                if any(_REFERRAL_SUBJECT.search(x["subject"] or "") for x in rows):
                    verdict = ("referral", f"{g['company']}, a client since {_dm(ex['day'])}, introducing someone"
                                           f" ('{(first['subject'] or '')[:40]}', {_dm(first['day'])})")
                else:
                    verdict = ("client", f"a client since {_dm(ex['day'])} — their mail is work, not a lead")
        if verdict is None:
            for i, x in enumerate(rows):
                if x["status"] == "no":
                    continue
                ch = "website" if x["source"] == "website_form" else "email"
                subj = (x["subject"] or "")[:90]
                if _CALENDAR_SUBJECT.match(x["subject"] or ""):
                    deals.add(key, x["day"], "call", f"A call on the calendar: '{subj}'", channel=ch,
                              stage="talking", link=x["permalink"], name=g["company"])
                elif i == 0:
                    deals.add(key, x["day"], "lead", ("Website form: " if ch == "website" else "Email: ")
                              + f"'{subj}'", channel=ch, stage="lead", link=x["permalink"], name=g["company"])
                else:
                    deals.add(key, x["day"], "wrote", f"They wrote again: '{subj}'", channel=ch, stage="talking",
                              link=x["permalink"], name=g["company"])
                deals.get(key, g["company"])["rows"]["leads"].append(x["id"])
        out.append({"key": key, "registry_id": g["registry_id"], "company": g["company"], "domains": doms,
                    "n": len(rows), "n_new": sum(1 for x in rows if x["status"] == "new"),
                    "first": g["first"], "last": g["last"],
                    "verdict": {"kind": verdict[0], "words": verdict[1]} if verdict else None,
                    "next": [], "rows": rows})
    out.sort(key=lambda v: v["last"] or "", reverse=True)
    return out


def _registry_side(conn, deals: _Deals, reg, t: date, lo: str) -> None:
    """What a registry company itself shows, for every deal that is a registry
    client (and every prospect the registry holds): contracts, milestones,
    invoices, work logged in Ops, calls, their mail. Existing clients never get
    this far; a won client's evidence after its first payment is trimmed later."""
    ids = {k for k, d in deals.D.items() if d["registry_id"]}
    if reg is not None:
        for cid in reg.ids():
            try:
                if reg.kind(cid) == "prospect" and not (reg.by_id.get(cid) or {}).get("no_match"):
                    ids.add(cid)
            except Exception:               # noqa: BLE001
                continue
    ids = {i for i in ids if not deals.paid_before(i, None)}
    if not ids:
        return
    from modules.cockpit import data
    act_lo = (t - timedelta(days=ACTIVE_DAYS)).isoformat()
    q = ",".join("?" * len(ids))
    args = sorted(ids)
    if _has(conn, "contracts"):
        for r in conn.execute(
                "SELECT c.id, c.title, c.contract_type, c.start_dt, c.client_company, c.thread_id, t.client_id"
                " FROM contracts c LEFT JOIN threads t ON t.id = c.thread_id"):
            cid = r["client_id"] or _label(r["client_company"], reg)["cid"]
            if cid not in ids:
                continue
            link = data.ROOM_URL.format(tid=r["thread_id"]) if r["thread_id"] else None
            deals.add(cid, _day(r["start_dt"]), "contract",
                      f"Upwork contract '{(r['title'] or 'a contract')[:80]}' started"
                      f" ({(r['contract_type'] or 'contract').lower()})", channel="upwork", stage="contract",
                      link=link)
            if _has(conn, "upwork_milestones"):
                for m in conn.execute("SELECT amount_minor, paid_minor, state_label, first_seen_at"
                                      " FROM upwork_milestones WHERE contract_id=? ORDER BY sequence_id",
                                      (r["id"],)):
                    amt = (m["amount_minor"] or 0) / 100.0
                    deals.add(cid, _day(m["first_seen_at"]) or _day(r["start_dt"]), "note",
                              f"Milestone {_usd(amt)}: {(m['state_label'] or 'on record').lower()}"
                              + (", paid out" if (m["paid_minor"] or 0) > 0 else ", not paid out yet"),
                              channel="upwork", link=link)
    if _has(conn, "invoices"):
        for r in conn.execute(f"SELECT client_id, invoice_no, issued_on, state, closed_reason, amount_minor,"
                              f" url FROM invoices WHERE client_id IN ({q})", args):
            what = "Invoice " + (("#" + str(r["invoice_no"])[-3:] + " ") if r["invoice_no"] else "") + "sent" \
                + (f" ({_usd(r['amount_minor'] / 100.0)})" if r["amount_minor"] else "")
            reason = (r["closed_reason"] or "").lower()
            if r["state"] == "closed" and reason in ("cancelled", "invalidated"):
                # a withdrawn pay link is a fact, not a step forward
                deals.add(r["client_id"], _day(r["issued_on"]), "note",
                          f"{what}; its Wise link was {reason} since", channel="invoice", link=r["url"])
                continue
            if r["state"] == "closed":
                what += f" (Wise says {reason or 'closed'}; no payment on record)" if reason != "paid" \
                    else " (Wise says paid)"
            deals.add(r["client_id"], _day(r["issued_on"]), "contract", what, channel="invoice",
                      stage="contract", link=r["url"])
    if _has(conn, "hours_entries"):
        for r in conn.execute(
                f"SELECT client_id, MIN(work_day) first_day, MAX(work_day) last_day, SUM(duration_ms) ms"
                f" FROM hours_entries WHERE source='ops' AND gone_at IS NULL AND client_id IN ({q})"
                f" GROUP BY client_id", args):
            deals.add(r["client_id"], r["first_day"], "contract",
                      f"Work logged in Ops since {_dm(r['first_day'])} ({round((r['ms'] or 0) / 3.6e6, 1):g} h,"
                      f" last {_dm(r['last_day'])})", channel="ops", stage="contract")
    if _has(conn, "sources"):
        for r in conn.execute(
                f"SELECT client_id, title, occurred_dt FROM sources WHERE source_type='fathom'"
                f" AND occurred_dt >= ? AND client_id IN ({q}) ORDER BY occurred_dt", [lo] + args):
            deals.add(r["client_id"], _day(r["occurred_dt"]), "call",
                      f"A call held: '{(r['title'] or 'a call')[:80]}'", channel="call", stage="talking")
    if _has(conn, "events"):
        newest: Dict[str, tuple] = {}
        counts: Dict[str, int] = defaultdict(int)
        for r in conn.execute(
                f"SELECT client_id, source, ts, subject, permalink, direction FROM events WHERE state='mapped'"
                f" AND source IN ('email','slack') AND ts >= ? AND client_id IN ({q}) ORDER BY ts", [lo] + args):
            if r["source"] == "slack" and (r["direction"] or "") == "outbound":
                continue
            day = _day(r["ts"])
            if (day or "") >= act_lo:
                counts[r["client_id"]] += 1
            newest[r["client_id"]] = (day, r["subject"], r["permalink"], r["source"])
        for cid, (day, subj, link, src) in newest.items():
            n = counts.get(cid, 0)
            if src == "email" and _CALENDAR_SUBJECT.match(subj or ""):
                deals.add(cid, day, "call", f"A call on the calendar: '{(subj or '')[:80]}'", channel="email",
                          stage="talking", link=link)
            else:
                deals.add(cid, day, "wrote", f"They wrote ({'Slack' if src == 'slack' else 'email'})"
                          + (f": '{(subj or '')[:70]}'" if subj else "")
                          + (f" — {n} messages in the last {ACTIVE_DAYS} days" if n > 1 else ""),
                          channel=src, stage="talking", link=link)


def _linkedin_deals(li: dict, deals: _Deals, reg) -> None:
    """A LinkedIn message ticked 'Buyer conversation' in the tracker is a deal;
    'Call booked' and 'Became: Proposal sent / Client' move it on."""
    msgs = (((li or {}).get("results") or {}).get("rows") or {}).get("messages") or []
    for m in msgs:
        if not m.get("buyer"):
            continue
        person = m.get("person") or m.get("crm_name") or "a LinkedIn contact"
        cid = None
        if reg is not None and m.get("crm_name"):
            try:
                from modules.cockpit import data
                cid = reg.match_name(m["crm_name"]) or data._registry_id(m["crm_name"], reg)
            except Exception:               # noqa: BLE001
                cid = None
        key = cid or "li:" + _norm(m.get("crm_name") or person)
        sent = _day(m.get("sent_on"))
        if deals.paid_before(key, sent):
            continue
        name = None if cid else (m.get("crm_name") or person)
        deals.add(key, sent, "lead", f"LinkedIn: a buyer conversation with {person}", channel="linkedin",
                  stage="lead", name=name, person=person)
        reply = _day(m.get("reply_date")) or sent
        if m.get("replied"):
            deals.add(key, reply, "wrote", f"{person} replied on LinkedIn", channel="linkedin", stage="talking",
                      name=name)
        if m.get("outcome") == "Call booked":
            deals.add(key, reply, "call", "A call booked from LinkedIn", channel="linkedin", stage="talking",
                      name=name)
        if m.get("became") in ("Proposal sent", "Client"):
            deals.add(key, reply, "contract", f"The tracker says: {m['became'].lower()}", channel="linkedin",
                      stage="contract", name=name)


def _place(deals: _Deals, t: date) -> dict:
    """Each company's column from its evidence: the board, the gone-quiet list,
    every deal, and {key: card} for the leads' verdicts."""
    lost_lo = (t - timedelta(days=LOST_DAYS)).isoformat()
    act_lo = (t - timedelta(days=ACTIVE_DAYS)).isoformat()
    quiet_lo = (t - timedelta(days=QUIET_DAYS)).isoformat()
    cols = {k: [] for k, _ in STAGES}
    quiet, every, by_key = [], [], {}
    pay = deals.pay
    for key, d in deals.D.items():
        seen, ev = set(), []
        for e in sorted(d["ev"], key=lambda e: (e["day"], e["kind"])):
            sig = (e["day"], e["words"])
            if sig not in seen:
                seen.add(sig)
                ev.append(e)
        if not ev:
            continue
        fp = deals.first_paid(key, d["name"], *sorted(d["names"]))
        if fp and fp["day"] < deals.won_since:
            by_key[key] = {"stage": "client", "first_paid": fp}
            continue                          # an existing client after all
        fwd = [e for e in ev if e["stage"] in _RANK]
        losses = [e for e in ev if e["stage"] == "lost"]
        stage, why = None, None
        if fp:
            ev = [e for e in ev if e["day"] <= fp["day"]]
            # the rail by its plain name — Money › Transactions' own words
            # ("Upwork", "PayPal"), never the ledger's source key ("upwork-csv")
            from modules.cockpit.search import _rail
            ev.append({"day": fp["day"], "kind": "paid", "stage": "won",
                       "words": f"First payment: {_usd(fp['usd'])} via {_rail(fp['source']) if fp['source'] else 'the ledger'}",
                       "channel": "ledger", "link": None})
            stage, why = "won", ev[-1]
            pkey = key if pay["first"].get(key) is fp else next(
                (k for k, f in pay["first"].items() if f is fp), key)
            # the rows behind "first payment" (and what followed), as the Money
            # drill shows them — date, amount, rail, description
            d["rows"]["payments"] = [{"dt": r.get("dt"), "u": r.get("u"), "b": r.get("b"), "s": r.get("s"),
                                      "d": (r.get("d") or "")[:110]}
                                     for r in sorted((r for r in pay["rows"].get(pkey, []) if r.get("dt")),
                                                     key=lambda r: r["dt"])[:30]]
        else:
            last_fwd = max((e["day"] for e in fwd), default=None)
            last_loss = max((e["day"] for e in losses), default=None)
            if last_loss and (last_fwd is None or last_loss >= last_fwd):
                stage = "lost" if last_loss >= lost_lo else "gone"
                why = [e for e in losses if e["day"] == last_loss][-1]
            elif fwd:
                top = max(_RANK[e["stage"]] for e in fwd)
                stage = next(k for k, v in _RANK.items() if v == top)
                tops = [e for e in fwd if _RANK[e["stage"]] == top]
                # a New lead is said by how it arrived; a later column by its
                # newest step — a call before a message on the same day
                why = tops[0] if stage == "lead" else max(
                    tops, key=lambda e: (e["day"], {"call": 2, "wrote": 1}.get(e["kind"], 0)))
            else:
                continue                      # only our own proposals: not a deal
        newest = ev[-1]["day"]
        if stage in ("lead", "talking", "contract") and newest < act_lo:
            stage = "quiet" if newest >= quiet_lo else "gone"
        card = {
            "key": key, "name": d["name"], "registry_id": d["registry_id"], "stage": stage,
            "why": why["words"] if why else None, "why_day": why["day"] if why else None,
            "first": ev[0]["day"], "last": newest,
            "quiet_days": (t - _d(newest)).days if _d(newest) else None,
            # where it was seen — from the evidence kept (a won client's later
            # Slack and calls are client work, not how the deal was won)
            "channels": sorted({e["channel"] for e in ev if e.get("channel")}), "people": sorted(d["people"])[:4],
            "evidence": list(reversed(ev))[:EVIDENCE_CAP], "evidence_total": len(ev),
            "proposals": d["rows"]["proposals"], "leads": d["rows"]["leads"], "payments": d["rows"]["payments"],
            "first_paid": fp, "found_via": None, "referred_by": None,
        }
        if card["registry_id"] and deals.reg is not None:
            try:
                card["found_via"] = deals.reg.found_via(card["registry_id"])
                card["referred_by"] = deals.reg.referred_by(card["registry_id"])
            except Exception:                 # noqa: BLE001
                pass
        by_key[key] = card
        if stage == "gone":
            continue
        every.append(card)
        if stage == "quiet":
            quiet.append(card)
        else:
            cols[stage].append(card)
    for k in cols:
        cols[k].sort(key=lambda c: (c["why_day"] or "", c["last"] or ""), reverse=True)
    quiet.sort(key=lambda c: c["last"] or "", reverse=True)
    # every card once (the page lists them all from columns + quiet; the
    # counts here let a test hold the two together)
    return {"columns": [{"id": k, "label": lbl, "cards": cols[k]} for k, lbl in STAGES],
            "quiet": quiet, "count": len(every), "_by_key": by_key}


def _verdicts(groups: list, by_key: dict) -> None:
    """A buyer's verdict is where its deal stands — said with the evidence —
    and 'what happened next' is the deal's evidence after the first lead."""
    for g in groups:
        card = by_key.get(g["key"])
        if g["verdict"] is None:
            st = (card or {}).get("stage")
            why = f"{card['why']} ({_dm(card['why_day'])})" if card and card.get("why") else ""
            if st == "won":
                v = ("client", f"became a client — {why}")
            elif st == "contract":
                v = ("client", f"{why}; no payment on record yet")
            elif st == "client":
                v = ("client", f"paying since {_dm(card['first_paid']['day'])} — their mail is work, not a lead")
            elif st == "talking":
                v = ("open", f"talking — {why}")
            elif st == "lost":
                v = ("lost", why)
            elif st in ("quiet", "gone"):
                v = ("open", f"gone quiet — nothing since {_dm(card['last'])}")
            else:
                v = ("open", "no later message or call on record")
            g["verdict"] = {"kind": v[0], "words": v[1]}
        if card and card.get("evidence"):
            # what moved it, newest first — the steps, not the notes beside them
            g["next"] = [{"day": e["day"], "words": e["words"], "channel": e["channel"], "link": e.get("link")}
                         for e in card["evidence"] if (e["day"] or "") >= (g["first"] or "")
                         and e["kind"] != "lead" and (e.get("stage") or e["kind"] == "paid")][:10]
        g["deal_stage"] = (card or {}).get("stage")


# ── the channels ──────────────────────────────────────────────────────────────
def _drafts(conn, t: date) -> dict:
    """Upwork › Jobs › "Drafts to review": hot, drafted, not applied, card still
    new, scored inside the fresh window — the same predicate and window, so the
    two counts cannot disagree. The best few by score, skipping a card he moved
    to Low Priority (his "not now", as Today does). Drafts only: nothing sends."""
    from modules.cockpit import data
    fresh_lo = (t - timedelta(days=config.TODAY_FRESH_LEAD_DAYS)).isoformat()
    base = {"count": None, "top": [], "low_skipped": 0, "since": fresh_lo, "days": config.TODAY_FRESH_LEAD_DAYS}
    if not _has(conn, "scored_jobs"):
        return base
    args = (config.HOT_LEAD_THRESHOLD, fresh_lo)
    try:
        n = conn.execute("SELECT COUNT(*) " + data._drafts_waiting_sql(), args).fetchone()[0]
    except Exception:                         # noqa: BLE001 — a DB before the card-status migration
        return base
    low = config.CLICKUP_LISTS.get("low") or ""
    n_low = conn.execute("SELECT COUNT(*) " + data._drafts_waiting_sql()
                         + " AND COALESCE(j.card_list_id, '') = ?", args + (low,)).fetchone()[0] if low else 0
    top = []
    for r in conn.execute(
            "SELECT j.id, j.title, j.score, j.icp_tier, j.job_url, j.draft_proposal, j.draft_word_count,"
            " j.clickup_task_url, j.card_list_id, substr(j.first_scored_at,1,10) AS d "
            + data._drafts_waiting_sql() + " AND COALESCE(j.card_list_id, '') != ?"
            " ORDER BY j.score DESC, CASE j.icp_tier WHEN 'icp' THEN 2 WHEN 'icp_near' THEN 1 ELSE 0 END DESC,"
            " j.first_scored_at DESC LIMIT ?", args + (low, TOP_DRAFTS)):
        r = dict(r)
        r["bucket"] = data._card_bucket(r.get("card_list_id"))
        r["opening"] = re.sub(r"\s+", " ", (r.get("draft_proposal") or "")).strip()[:170]
        top.append(r)
    return dict(base, count=n, top=top, low_skipped=n_low)


def _week_ids(facts: list, weeks: List[date]) -> dict:
    """The proposals behind each bar of Home's "Upwork proposals sent" and
    "clients who wrote back" rows — the SAME loop as home._sales over the same
    facts (pinned equal by tests/test_sales.py), so a bar and the rows it opens
    cannot disagree."""
    from modules.cockpit import home
    sent, cold, rep = defaultdict(list), defaultdict(list), defaultdict(list)
    for f in facts:
        if f.get("k") not in ("cold", "invite"):
            continue
        try:
            st = datetime.fromisoformat((f.get("sent") or "").replace("Z", "+00:00")).astimezone(config.TZ)
        except ValueError:
            continue
        if st.date() >= weeks[0]:
            wk = home._monday(st.date()).isoformat()
            sent[wk].append(f["id"])
            if f.get("k") == "cold":
                cold[wk].append(f["id"])
        if f.get("rep") and f.get("rl") is not None:
            rd = (st + timedelta(hours=float(f["rl"]))).date()
            if rd >= weeks[0]:
                rep[home._monday(rd).isoformat()].append(f["id"])
    ws = [w.isoformat() for w in weeks]
    return {"sent": {w: sent.get(w, []) for w in ws}, "cold": {w: cold.get(w, []) for w in ws},
            "replies": {w: rep.get(w, []) for w in ws}}


def _linkedin(db_path, t: date, home_li: Optional[dict]) -> tuple:
    """The LinkedIn card: Home's twin numbers plus the copy's as-of and the
    pause, so a stale copy is never read as live. Returns (card, reader)."""
    from modules.cockpit import linkedin
    src = next((s for s in getattr(config, "SOURCES", []) if isinstance(s, dict)
                and s.get("key") == "linkedin_sync"), {}) or {}
    paused = src.get("paused")
    m = re.search(r"(\d{4}-\d{2}-\d{2})", paused or "")
    out = {"paused": bool(paused), "paused_on": m.group(1) if m else None, "paused_words": paused,
           "as_of": None, "copy_days": None, "never_synced": False}
    try:
        li = linkedin.linkedin(db_path, t.isoformat())
    except Exception as exc:                 # noqa: BLE001
        out["error"] = repr(exc)
        return out, None
    if li.get("never_synced"):
        out["never_synced"] = True
        return out, li
    res, pace = li.get("results") or {}, li.get("pace") or {}
    h = home_li or {}
    as_day = _day(li.get("as_of"))
    out.update({
        "as_of": li.get("as_of"),
        "copy_days": (t - _d(as_day)).days if _d(as_day) else None,
        "buyer_conversations": h.get("buyer_conversations", res.get("buyer_conversations")),
        "target": h.get("target", res.get("target")), "day_n": h.get("day_n", res.get("day_n")),
        "day90": h.get("day90", res.get("day90")), "days_left": res.get("days_left"),
        "comments_7d": h.get("comments_7d", pace.get("comments_7d")),
        "comments_target_7d": h.get("comments_target_7d", pace.get("comments_target_7d")),
        "posts_this_week": pace.get("posts_this_week"), "posts_target_week": pace.get("posts_target_week"),
        "people": (li.get("relationships") or {}).get("people"),
        # the rows behind the three figures, in the columns the drill shows
        # (the LinkedIn tab keeps every field; this card needs a handful)
        "rows": {"buyer": [_pick(m, ("person", "type", "sent_on", "replied", "outcome", "became"))
                           for m in (res.get("rows") or {}).get("buyer") or []],
                 "comments_7d": [_pick(c, ("at", "person", "angle", "hours_after_post", "impressions",
                                           "author_replied", "author_liked", "url"))
                                 for c in (pace.get("rows") or {}).get("comments_7d") or []],
                 "posts_this_week": [dict(_pick(p, ("at", "impressions", "reactions", "comments", "url")),
                                          post=(p.get("post") or "")[:90])
                                     for p in (pace.get("rows") or {}).get("posts_this_week") or []]},
    })
    return out, li


def _pick(row: dict, keys: tuple) -> dict:
    return {k: row.get(k) for k in keys}


def _referrals(reg, pay: dict, groups: list, calls: list, t: date) -> dict:
    """Clients the registry says came by referral / other, with when they first
    paid; referral emails from clients; inbound buyer leads (website form,
    email) with dates; consultation calls booked or held in the last 90 days."""
    out = {"clients": [], "emails": [], "inbound": [], "calls": []}
    if reg is not None:
        for cid in reg.ids():
            try:
                fv = reg.found_via(cid)
            except Exception:                 # noqa: BLE001
                fv = None
            if fv not in ("referral", "other"):
                continue
            f = pay["first"].get(cid)
            out["clients"].append({"id": cid, "name": reg.canonical(cid) or cid, "found_via": fv,
                                   "referred_by": reg.referred_by(cid), "first_paid": f["day"] if f else None})
        out["clients"].sort(key=lambda c: c["first_paid"] or "", reverse=True)
    for g in groups:
        v = g.get("verdict") or {}
        if v.get("kind") == "referral":
            out["emails"].append({"company": g["company"], "day": g["first"], "words": v["words"],
                                  "subject": g["rows"][0]["subject"], "link": g["rows"][0]["permalink"]})
        elif v.get("kind") in ("open", "lost") or g.get("deal_stage") in ("lead", "talking", "quiet"):
            src = {x["source"] for x in g["rows"]}
            out["inbound"].append({"company": g["company"], "day": g["first"], "last": g["last"],
                                   "via": "website form" if "website_form" in src else "email",
                                   "subject": g["rows"][0]["subject"], "key": g["key"],
                                   "verdict": v.get("words")})
    out["inbound"].sort(key=lambda x: x["day"] or "", reverse=True)
    lo = (t - timedelta(days=ACTIVE_DAYS)).isoformat()
    out["calls"] = sorted((c for c in calls if (c["day"] or "") >= lo
                           and c["what"] in ("appointment booked", "held")),
                          key=lambda c: c["day"] or "", reverse=True)
    return out


def _constraint(up: dict, li: dict, drafts_n: Optional[int]) -> dict:
    """Name the constraint in his numbers: sending first (the four-week rule
    Home's New business card uses), then replies, then LinkedIn conversations.
    Segments: {"t": plain} / {"b": bold} so the page can weight the numbers."""
    pw, cw, rw = up.get("proposals_week") or [], up.get("cold_week") or [], up.get("replies_week") or []
    now_sent = pw[-1] if pw else None
    now_cold = cw[-1] if cw else None
    last4 = pw[-5:-1] if len(pw) >= 5 else []
    rep4 = rw[-5:-1] if len(rw) >= 5 else []
    measured = bool(last4) and all(v is not None for v in last4)
    segs: List[dict] = []

    def t(x):
        segs.append({"t": x})

    def b(x):
        segs.append({"b": x})
    li_ok = bool(li) and not li.get("never_synced") and li.get("buyer_conversations") is not None
    if measured and all(v < PROPOSAL_GOAL for v in last4):
        key, tone = "sending", "bad"
        t("The constraint is sending. This week so far: ")
        b(_plural(now_cold or 0, "cold proposal"))
        inv = (now_sent or 0) - (now_cold or 0)
        t((f" (+{_plural(inv, 'invitation')} accepted)" if inv > 0 else "") + f" against your {PROPOSAL_GOAL}."
          " The last four weeks: ")
        b(", ".join(str(v) for v in last4))
        t(" sent.")
        if drafts_n is not None:
            t(" ")
            b(_plural(drafts_n, "draft"))
            t(f" written in the last {config.TODAY_FRESH_LEAD_DAYS} days and not sent.")
    elif measured and len(rep4) == 4 and all(v is not None and v < REPLY_GOAL for v in rep4):
        key, tone = "replies", "warn"
        t("The constraint is replies. Proposals are going out (")
        b(", ".join(str(v) for v in last4))
        t(" in the last four weeks) but clients wrote back ")
        b(", ".join(str(v) for v in rep4))
        t(f" times against your {REPLY_GOAL} a week.")
    elif li_ok and (li.get("buyer_conversations") or 0) < (li.get("target") or 5) and (li.get("day_n") or 0) >= 60:
        key, tone = "linkedin", "warn"
        t("The constraint is LinkedIn conversations.")
    else:
        key, tone = "none", "good"
        t("No single constraint: Upwork is at its weekly goals." if measured
          else "Not enough weeks measured to name a constraint yet.")
    if li_ok:
        t(" LinkedIn: ")
        b(f"{li['buyer_conversations']} of {li.get('target') or 5}")
        t(f" buyer conversations on day {li.get('day_n')} of 90.")
    t(" Cold email: not connected yet.")
    return {"key": key, "tone": tone, "segments": segs}


# ── the route ─────────────────────────────────────────────────────────────────
def sales(db_path: Optional[Path] = None, today: Optional[str] = None) -> dict:
    """GET /api/sales — every channel side by side, the constraint, one deals
    board placed by evidence, the old leads grouped by company, the best drafts.
    Win-back and the deep Upwork views read /api/lifecycle and
    /api/upwork/funnel, which the page loads beside this."""
    from modules.cockpit import data, home, leads, proposal_funnel
    t = _today(today)
    weeks = home._weeks(t)
    reg = _registry()
    up = home._sales(db_path, t)                       # Home's twins, unchanged
    pay = _payments(db_path, reg)
    L = leads.leads(db_path)
    li_card, li = _linkedin(db_path, t, up.get("linkedin"))
    lo = (t - timedelta(days=UPWORK_DAYS)).isoformat()
    deals = _Deals(reg, pay, t)
    groups, calls, live, board = [], [], {}, None
    conn = data._ro(db_path)
    try:
        facts = proposal_funnel._facts(conn) if _has(conn, "proposal_outcomes") else []
        drafts = _drafts(conn, t)
        if not pay["blocked"]:
            live = _upwork(conn, deals, reg, t)
            groups = _lead_groups(L, deals, reg)
            calls = _calls(conn, deals, reg, _names_index(conn, reg, L.get("rows") or [], lo), lo)
            if li:
                _linkedin_deals(li, deals, reg)
            _registry_side(conn, deals, reg, t, lo)
            board = _place(deals, t)
            _verdicts(groups, board.pop("_by_key"))
    finally:
        conn.close()
    by_col = {c["id"]: c for c in (board or {}).get("columns", [])}
    talking_up = [c for c in (by_col.get("talking") or {}).get("cards", []) if c["key"] in live]
    kinds = defaultdict(int)
    for g in groups:
        if g["n_new"]:
            kinds[(g.get("verdict") or {}).get("kind") or "open"] += 1
    out = {
        "as_of": t.isoformat(), "rules": rules(t), "stages": [{"id": k, "label": v} for k, v in STAGES],
        "constraint": _constraint(up, li_card, drafts.get("count")),
        "upwork": {
            "weeks": [w.isoformat() for w in weeks],
            "proposals_week": up.get("proposals_week"), "cold_week": up.get("cold_week"),
            "replies_week": up.get("replies_week"), "week_ids": _week_ids(facts, weeks),
            "goal": PROPOSAL_GOAL, "reply_goal": REPLY_GOAL,
            "interviewing": None if board is None else len(talking_up),
            "interviewing_keys": [c["key"] for c in talking_up],
            "drafts": drafts,
        },
        "linkedin": li_card,
        "cold_email": {"connected": False,
                       "words": "Nothing in the cockpit reads the cold-email inboxes yet, so sends, replies and"
                                " meetings are not measured: every figure is — (not measured), never 0."},
        "leads": {"built": bool(L.get("built")), "reason": L.get("reason"),
                  "old_new": (L.get("by_status") or {}).get("new", 0), "old_open": L.get("open"),
                  "rows_total": len(L.get("rows") or []), "companies": groups,
                  "new_by_verdict": dict(kinds),
                  "new_companies": sum(1 for g in groups if g["n_new"])},
    }
    if pay["blocked"]:
        out["deals"] = {"blocked": True, "reds": pay.get("reds"),
                        "reason": "The board needs the ledger to tell a new client from an existing one, so it"
                                  " is held back while the finance doctor is RED (the same gate as Money)."}
        out["referrals"] = {"blocked": True, "reds": pay.get("reds")}
    else:
        out["deals"] = dict(board, blocked=False)
        out["referrals"] = _referrals(reg, pay, groups, calls, t)
    return out
