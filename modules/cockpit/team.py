"""Team — who's doing what? (the cockpit redesign, phase 3, 2026-12-05).

Spec: etherwise-v3-cockpit-redesign-2026-12.md §2, the Team row: "Joining now
(onboarding steps), open job posts, hours per person, payroll per month (totals
only)"; §8: "individual pay never on a business page (monthly totals only)".

    GET /api/team                                     -> team()
    GET /api/team/person?person=<id>[&frm=&to=]      -> team_person()  (the drill)

WHERE EACH PART COMES FROM — nothing on the page is typed in by hand:

  * joining now   WHO: Upwork's own "<name> accepted your offer" mails that the
                  mail sweep already holds (`events`), the last JOINING_DAYS
                  days, matched to the applicant row on his own posting (that is
                  the role); plus a hire the Upwork CHATS show that no mail
                  announced; plus anyone Payroll/employees.json has at "Pending
                  Start" who is not in Ops yet; plus an Airtable HR candidate at
                  Offered/Accepted from the same window.
                  STEPS: Airtable HR › Onboarding Tasks when it holds rows for
                  the person (the pipeline of record, HR/README.md); otherwise
                  the People chat's checklist (HR/README.md inbox 2 and 4, 3 Dec),
                  each step ticked ONLY on evidence the cockpit can see —
                  eSignatures' own "… is signed by all parties" mail, the
                  Upwork chat with the hire (the offer accepted, "done" after
                  our agreement message, tool invites, the first project), an
                  @etherwise.io address, an Ops task or time entry under the
                  name. A step with no source says so and what would connect it.
                  Nothing is ticked on a guess.
  * the chats     upwork_hire_rooms / upwork_hire_messages (the hiring rail,
                  2026-12-05: "bro why do you need to ask kamran questions are
                  you not checking the upwork chats"). What a chat MEANS is
                  modules/upwork/hire_chats.evidence() — the Work board reads
                  the same function, so "waiting on you" is one rule. The page
                  gets snippet()s only: no link, email, amount or long number
                  from a message ever reaches it.
  * job posts     upwork_job_postings + upwork_applicants (his CLIENT org; job
                  upwork_hiring). The counts are Upwork's own; the drill is the
                  applicant rows the cockpit holds. A business/hiring doc is
                  added ONLY when its own header says it was posted and Upwork
                  does not list it — "live" is never inferred.
  * hours         Ops only: source='ops' AND gone_at IS NULL, by Ops' work day.
                  That is Home's "Team hours logged" rule, and the team row is
                  computed with Home's own query, so the two can never differ
                  (tests/test_team.py). Who logged nothing on recent weekdays is
                  data.hours_gaps — the Reports rule, reused, not re-derived.
  * open in Ops   hours_tasks not done, by assignee (Ops display names).
  * payroll       data.money_transactions() rows with b == 'payroll', summed in
                  CENTS by the Money tab's month key `m`: the Money tab's own
                  figure, to the cent (test). Doctor-gated: on RED, no payroll
                  figure at all. Never a row, never a payment count.

PRIVACY — A HARD RULE. Payroll/employees.json also holds salary, bank, tax and
identity fields. Only DIRECTORY_KEYS are ever taken out of it; nothing else can
reach the output, a log line or an error message, and tests/test_team.py fails
if any of those keys or values shows up in either reader's JSON. Pay appears
only as a MONTHLY TOTAL: no payroll row, no per-month payment count, and no
applicant bid (a hire's bid is their rate) is in this module's output.

Read-only throughout: data._ro (PRAGMA query_only=ON); Airtable is a cached
GET with the same client data.clients_airtable uses.
"""
from __future__ import annotations

import json
import re
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from core import config
from core.airtable_client import AirtableClient
from modules.upwork import hire_chats as hc

UTC = timezone.utc

# ── the files it reads (module attributes, so a test points them at fixtures) ──
EMPLOYEES_FILE: Path = config.PAYROLL_FILE                     # Payroll/employees.json
HIRING_DIR: Path = config.WORKSPACE_ROOT / "business" / "hiring"
# The ONLY keys ever read out of employees.json. Everything else in that file
# (pay, bank, tax, identity, contact) stays in the file.
DIRECTORY_KEYS = ("employee_id", "name", "designation", "status", "date_of_joining", "email")

# ── the rules, in one place (the page prints them from rules()) ──────────────
WEEKS = 13                  # the per-person spark, Home's 13 weeks
SIX_WEEKS = 6               # "6 full weeks": the six Mon–Sun weeks before this one
JOINING_DAYS = 45           # an offer accepted this recently is "joining now"
GAP_DAYS = 14               # who logged nothing: the last 14 days up to YESTERDAY
DRILL_MAX_DAYS = 120        # the drill's widest window
ENTRY_CAP = 2000            # drill rows (the header states the true count)
TASK_CAP = 300
AIRTABLE_TTL_S = 600        # Airtable HR is a network hop: read at most every 10 min
AIRTABLE_FAIL_TTL_S = 60    # …and a failed read is retried after a minute
HR_TABLES = {"onboarding": "Onboarding Tasks", "candidates": "Candidates"}
ONBOARDING_FIELDS = ["Name", "Employee ID", "Stage", "Task", "Owner", "Due Date", "Status"]
CANDIDATE_FIELDS = ["Name", "Role", "Stage", "Date Hired", "Date Sourced", "Linked Employee ID"]
DONE_WORDS = ("done", "complete", "completed", "signed", "yes")
STAGE_ORDER = ("Pre-Joining", "Day 1", "Week 1", "Month 1", "Month 3", "Confirmed")

# The People chat's onboarding checklist (HR/README.md, inbox 2 and 4, 3 Dec
# 2026): every Upwork hire signs the contractor agreement and the NDA before
# client work; a developer also gets a company email, Ops (tasks + hours) and —
# FOUNDER TO CONFIRM — a Claude Code seat. Each key names the evidence rule in
# _step() that may tick it.
STEPS_UPWORK = (("offer", "Offer accepted on Upwork"),
                ("agreement", "Contractor agreement signed"),
                ("nda", "NDA signed"),
                ("invites", "Tool invites"),
                ("kickoff", "First project kicked off"))
STEPS_DEVELOPER = STEPS_UPWORK[:4] + (("email", "Company email"),) + STEPS_UPWORK[4:] + (
    ("ops_task", "First task in Ops"),
    ("ops_hours", "Logging hours in Ops"),
    ("seat", "Claude Code seat"))
NO_CHAT = ("No Upwork chat is read for this person — the hiring rail reads the chats of"
           f" people hired on your own posts in the last {hc.HIRE_DAYS} days.")
STEPS_PAYROLL = (("offer_letter", "Offer letter signed"),
                 ("agreement", "Contractor agreement signed"),
                 ("nda", "NDA signed"),
                 ("email", "Company email"),
                 ("ops_task", "First task in Ops"),
                 ("ops_hours", "Logging hours in Ops"))
DEV_ROLE = re.compile(r"develop|engineer|coder|programm", re.I)
GATES_DEVELOPER = ("Not on Globaltize work until Globaltize approves and the background"
                   " check is done (People chat, 3 Dec).",)
CHECKLIST_SOURCE = "the People chat's checklist (HR/README.md, inbox 2 and 4, 3 Dec)"

# Ops task states, grouped the way the page counts them
TASK_GROUPS = {"in_progress": "progress", "client_review": "review",
               "internal_review": "review", "to_do": "todo", "on_hold": "hold"}

_OFFER = re.compile(r"^(?P<name>.+?) accepted your offer\s*$", re.I)
# the doc is greedy up to the LAST " - ", so "Jean-Luc" survives as a name
_ESIG = re.compile(r"^The (?P<doc>.+) - (?P<name>.+?) is signed by all parties\s*$", re.I)
_ADDR = re.compile(r"[A-Za-z0-9._%+\-]+@etherwise\.io", re.I)
_DATE = re.compile(r"\b(20\d\d-\d\d-\d\d)\b")
_POSTED = re.compile(r"^[\s*_>#-]*(?:status:\s*)?(?:posted|live)\b", re.I)
_NOT_POSTED = re.compile(r"\bnot posted\b|\bdraft\b|\bnothing posts\b|\bno post\b", re.I)
_POSTING_ID = re.compile(r"\b\d{19}\b")

_at_cache = {"at": 0.0, "ttl": 0.0, "data": None}


# ── small helpers ─────────────────────────────────────────────────────────────
def _today(today: Optional[str]) -> date:
    if today:
        return date.fromisoformat(str(today)[:10])
    return datetime.now(config.TZ).date()


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _d(s) -> Optional[date]:
    try:
        return date.fromisoformat(str(s)[:10])
    except (TypeError, ValueError):
        return None


def _utc(ts) -> Optional[datetime]:
    """Any stamp this database holds -> aware UTC. '…Z', '…+05:30', '… 14:00:00'
    (a bare stamp is UTC: SQLite's datetime('now')). None when unreadable."""
    s = str(ts or "").strip()
    if not s:
        return None
    if len(s) > 10 and s[10] == " ":
        s = s[:10] + "T" + s[11:]
    s = s.replace("Z", "+00:00")
    m = re.match(r"^(.*T\d\d:\d\d:\d\d)(\.\d+)?(.*)$", s)
    if m and m.group(2):                       # 3.9 takes 3 or 6 fraction digits only
        s = m.group(1) + (m.group(2) + "000000")[:7] + m.group(3)
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _ist_day(dt: Optional[datetime]) -> Optional[str]:
    return dt.astimezone(config.TZ).date().isoformat() if dt else None


def _ist_stamp(dt: Optional[datetime]) -> Optional[str]:
    return dt.astimezone(config.TZ).strftime("%Y-%m-%d %H:%M") if dt else None


def _dm(day: Optional[str]) -> str:
    """'2026-12-03' -> '3 Dec' (evidence sentences are read, not parsed)."""
    d = _d(day)
    return f"{d.day} {d.strftime('%b')}" if d else "?"


def _h(ms) -> float:
    return round((ms or 0) / 3_600_000, 2)


def _has_table(conn, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _registry():
    try:
        from core import registry
        return registry.load()
    except Exception:                       # noqa: BLE001 — a broken registry costs names, not the page
        return None


def _client_label(reg, client_id: Optional[str], space: Optional[str]) -> str:
    if client_id and reg is not None:
        try:
            nm = reg.canonical(client_id)
            if nm:
                return nm
        except Exception:                   # noqa: BLE001
            pass
    return space or client_id or "No client"


def _tokens(name: Optional[str]) -> List[str]:
    return [t for t in re.split(r"[^a-z]+", (name or "").lower()) if t]


def _same_person(a: Optional[str], b: Optional[str]) -> bool:
    """Upwork shortens people ("Huzaifa S."), eSignatures and Ops do not
    ("Huzaifa Shaikh", "Tanmay Bora" for "Tanmay Abhay Bora"), and Ops has a
    bare "Shruti". Same first name, and the same last initial where both sides
    have a last name. Callers add a time guard, so a new hire can never be
    matched onto somebody who was already here."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb or ta[0] != tb[0]:
        return False
    if len(ta) == 1 or len(tb) == 1:
        return True
    return ta[-1][0] == tb[-1][0]


def _initials(name: str) -> str:
    words = [w for w in re.split(r"[\s\-_.,()]+", name or "") if w]
    return ("".join(w[0] for w in words[:2]) or "?").upper()


def _short_role(title: Optional[str]) -> Optional[str]:
    """'Claude Code Full-Stack Developer (React, …)' -> 'Claude Code Full-Stack
    Developer'; a sentence-long post title is cut at its first full stop."""
    t = (title or "").strip()
    if not t:
        return None
    t = re.split(r"\s+\(|\.\s|\s+—\s|\s+-\s", t, maxsplit=1)[0].strip()
    return t[:70]


def rules() -> dict:
    """The page states the rules it applied; it does not paraphrase them."""
    return {"weeks": WEEKS, "six_weeks": SIX_WEEKS, "joining_days": JOINING_DAYS,
            "gap_days": GAP_DAYS, "drill_max_days": DRILL_MAX_DAYS,
            "hours": "Ops time entries by Ops' work day (archived ClickUp rows excluded) —"
                     " the Everyone row is Home's 'Team hours logged'; a week with no Ops"
                     " entry from anyone is not measured (—), never 0",
            "gaps": "a weekday with nothing logged at all, by the day the time was"
                    " logged (IST); weekends ignored — the Reports rule",
            "open": "Ops tasks not done, by assignee; overdue = past its due date",
            "payroll": "the Money tab's payroll rows, summed per month (its month key)"
                       " — monthly totals only; individual pay stays in Payroll",
            "checklist": CHECKLIST_SOURCE,
            "chats": f"the Upwork chats with the people hired on your own posts in the last"
                     f" {hc.HIRE_DAYS} days, read daily by the hiring rail. A reply is owed by you when"
                     " the hire wrote last, it asks or needs something (a thank-you or an “I'll update"
                     " you” does not), and it is addressed to you or to nobody — a message to Jay is"
                     f" Jay's. After {hc.WAIT_HOURS} h it is a card on Work."}


# ── the directory (Payroll/employees.json — only DIRECTORY_KEYS) ──────────────
def _directory() -> dict:
    """Read the canonical directory, keeping ONLY DIRECTORY_KEYS. The rest of
    the file is never copied anywhere — not even into an error: a failure is
    reported by exception TYPE, because a JSON error can quote the bytes it
    choked on."""
    path = Path(EMPLOYEES_FILE)
    try:
        raw = json.loads(path.read_text())
    except FileNotFoundError:
        return {"read": False, "error": "file not found", "people": []}
    except Exception as exc:                # noqa: BLE001
        return {"read": False, "error": f"unreadable ({type(exc).__name__})", "people": []}
    emps = raw.get("employees") if isinstance(raw, dict) else None
    people = []
    for e in emps if isinstance(emps, list) else []:
        if not isinstance(e, dict):
            continue
        row = {}
        for k in DIRECTORY_KEYS:
            v = e.get(k)
            row[k] = str(v).strip() if isinstance(v, (str, int, float)) and str(v).strip() else None
        if row["email"]:
            row["email"] = row["email"].lower()
        people.append(row)
    del raw, emps
    return {"read": True, "error": None, "people": people}


# ── Airtable HR (cached, read-only, never fatal) ─────────────────────────────
def _airtable_hr(_client=None, _use_cache: bool = True) -> dict:
    """Onboarding Tasks and Candidates from the HR base — the pipeline of
    record. The same client and the same caching idea as
    data.clients_airtable; a failure is a stated "not read", never a blank."""
    now = time.monotonic()
    if _use_cache and _at_cache["data"] is not None and now - _at_cache["at"] < _at_cache["ttl"]:
        return _at_cache["data"]
    out = {"read": False, "base": config.AT_BASE_HR, "tasks": [], "candidates": [],
           "error": None, "read_at": _ist_stamp(datetime.now(UTC))}
    try:
        cl = _client or AirtableClient()
        tasks = cl.list_records(config.AT_BASE_HR, HR_TABLES["onboarding"], fields=ONBOARDING_FIELDS)
        cands = cl.list_records(config.AT_BASE_HR, HR_TABLES["candidates"], fields=CANDIDATE_FIELDS)
        for r in tasks or []:
            f = r.get("fields") or {}
            out["tasks"].append({k: f.get(k) for k in ONBOARDING_FIELDS})
        for r in cands or []:
            f = r.get("fields") or {}
            row = {k: f.get(k) for k in CANDIDATE_FIELDS}
            row["created"] = (r.get("createdTime") or "")[:10] or None
            out["candidates"].append(row)
        out["read"] = True
    except Exception as exc:                # noqa: BLE001 — offline, revoked, renamed: say so
        out["error"] = f"{type(exc).__name__}: {str(exc)[:140]}"
    _at_cache.update({"at": now, "ttl": AIRTABLE_TTL_S if out["read"] else AIRTABLE_FAIL_TTL_S,
                      "data": out})
    return out


# ── Ops people, tasks and the roster ──────────────────────────────────────────
def _ops_users(conn) -> Dict[str, dict]:
    """Every Ops identity with time entries: {user_id lower: {id, name, first, last}}."""
    if not _has_table(conn, "hours_entries"):
        return {}
    out = {}
    for r in conn.execute(
            "SELECT user_id, MAX(user_name) user_name, MIN(work_day) first, MAX(work_day) last"
            " FROM hours_entries WHERE source='ops' AND gone_at IS NULL AND work_day IS NOT NULL"
            " GROUP BY user_id"):
        if r["user_id"]:
            out[str(r["user_id"]).lower()] = {"id": r["user_id"], "name": r["user_name"],
                                              "first": r["first"], "last": r["last"]}
    return out


def _roster(ops: Dict[str, dict], directory: List[dict]) -> List[dict]:
    """One person per Ops identity, joined to the directory by email; then the
    directory's people who have no Ops time. Withdrawn people are dropped."""
    owners = {x.lower() for x in getattr(config, "OWNER_IDENTITIES", ())}
    by_email = {p["email"]: p for p in directory if p.get("email")}
    people, seen = [], set()
    for key, u in ops.items():
        dp = by_email.get(key)
        if dp and (dp.get("status") or "").lower() == "withdrawn":
            dp = None
        people.append({"key": key, "name": (dp or {}).get("name") or u["name"] or key,
                       "ops_name": u["name"],
                       "names": list(dict.fromkeys(n for n in (u["name"], (dp or {}).get("name")) if n)),
                       "email": key if "@" in key else None, "you": key in owners,
                       "directory": dp, "in_ops": True, "first": u["first"], "last": u["last"]})
        seen.add(key)
    for dp in directory:
        if (dp.get("status") or "").lower() == "withdrawn":
            continue
        key = dp.get("email") or ("name:" + (dp.get("name") or "?"))
        if key in seen:
            continue
        people.append({"key": key, "name": dp.get("name") or key, "ops_name": None,
                       "names": [dp["name"]] if dp.get("name") else [], "email": dp.get("email"),
                       "you": key in owners, "directory": dp, "in_ops": False,
                       "first": None, "last": None})
        seen.add(key)
    return people


def _assignee_index(people: List[dict]):
    """An Ops assignee (a display name) -> a person key. Exact name first (Ops
    names its people the same way in tasks and time entries); then the same
    first name + last initial against someone with no Ops time of their own
    ("Tanmay Bora" is the directory's "Tanmay Abhay Bora"). Anyone else stays a
    name ('name:<display>') — counted, never guessed onto a teammate."""
    exact = {}
    for p in people:
        for n in p["names"]:
            exact.setdefault(n.strip().lower(), p["key"])
    loose = [p for p in people if not p["in_ops"]]

    def of(name: str) -> str:
        n = (name or "").strip()
        k = exact.get(n.lower())
        if k:
            return k
        hits = [p for p in loose if any(_same_person(n, x) for x in p["names"])]
        return hits[0]["key"] if len(hits) == 1 else "name:" + n
    return of


def _open_tasks(conn) -> List[dict]:
    if not _has_table(conn, "hours_tasks"):
        return []
    return [dict(r) for r in conn.execute(
        "SELECT id, name, status, status_code, list_name, folder_name, space_name, client_id,"
        " assignees_json, due_ms, created_ms, url FROM hours_tasks"
        " WHERE source='ops' AND gone_at IS NULL AND COALESCE(status_code,'') != 'done'")]


def _assignees(t: dict) -> List[str]:
    try:
        v = json.loads(t.get("assignees_json") or "[]")
    except (TypeError, ValueError):
        return []
    return [str(x).strip() for x in v if isinstance(x, str) and str(x).strip()] if isinstance(v, list) else []


# ── hours ─────────────────────────────────────────────────────────────────────
def _weeks(t: date) -> List[date]:
    mon = _monday(t)
    return [mon - timedelta(weeks=i) for i in range(WEEKS - 1, -1, -1)]


def _team_week(db_path, t: date) -> List[Optional[float]]:
    """The Everyone row IS Home's "Team hours logged" row — home._ops() itself,
    not a copy of its query, so the two screens cannot drift (a sum of rounded
    parts is not the rounded sum) and a rule Home adopts (a week with no Ops
    entry at all is "not measured", 5 Dec) is this page's rule the same day."""
    from modules.cockpit import home
    hw = home._ops(db_path, t).get("hours_week") or []
    return list(hw) if len(hw) == WEEKS else [None] * WEEKS


def _hours(conn, weeks: List[date], reg) -> Dict[str, dict]:
    """Per person, per week, per client — milliseconds, by Ops' work day."""
    out: Dict[str, dict] = defaultdict(lambda: {"week_ms": [0] * WEEKS,
                                                "week_client": [defaultdict(int) for _ in range(WEEKS)]})
    idx = {w: i for i, w in enumerate(weeks)}
    last_day = (weeks[-1] + timedelta(days=6)).isoformat()
    for r in conn.execute(
            "SELECT user_id, client_id, MAX(space_name) space_name, work_day d, SUM(duration_ms) ms"
            " FROM hours_entries WHERE source='ops' AND gone_at IS NULL AND work_day IS NOT NULL"
            " AND work_day >= ? AND work_day <= ? GROUP BY user_id, client_id, work_day",
            (weeks[0].isoformat(), last_day)):
        dd = _d(r["d"])
        i = idx.get(_monday(dd)) if dd else None
        if i is None or not r["user_id"]:
            continue
        p = out[str(r["user_id"]).lower()]
        p["week_ms"][i] += r["ms"] or 0
        p["week_client"][i][_client_label(reg, r["client_id"], r["space_name"])] += r["ms"] or 0
    return out


def _split(ms_by_client: Dict[str, int]) -> List[dict]:
    return [{"client": c, "h": _h(ms)} for c, ms in
            sorted(ms_by_client.items(), key=lambda kv: (-kv[1], kv[0])) if ms]


# ── joining now ───────────────────────────────────────────────────────────────
def _events(conn) -> dict:
    """The mail the sweep already holds that onboarding can be read from:
    Upwork's offer acceptances, eSignatures' completions, @etherwise.io
    senders. Subjects and dates only — no body is read."""
    ev = {"offers": [], "esig": [], "addrs": {}}
    if not _has_table(conn, "events"):
        return ev
    for r in conn.execute(
            "SELECT author, subject, ts, permalink FROM events WHERE source='email'"
            " AND subject LIKE '%accepted your offer%' AND lower(author) LIKE '%upwork.com%'"):
        m = _OFFER.match((r["subject"] or "").strip())
        at = _utc(r["ts"])
        if m and at:
            ev["offers"].append({"name": " ".join(m.group("name").split()), "at": at,
                                 "link": r["permalink"], "subject": r["subject"].strip()})
    for r in conn.execute(
            "SELECT author, subject, ts, permalink FROM events WHERE source='email'"
            " AND lower(author) LIKE '%esignatures.com%' AND subject LIKE '%signed by all parties%'"):
        m = _ESIG.match((r["subject"] or "").strip())
        at = _utc(r["ts"])
        if m and at:
            ev["esig"].append({"doc": m.group("doc").strip(), "name": m.group("name").strip(),
                               "at": at, "link": r["permalink"], "subject": r["subject"].strip()})
    for r in conn.execute(
            "SELECT lower(author) a, MIN(ts) first FROM events WHERE lower(author) LIKE '%@etherwise.io%'"
            " GROUP BY 1"):
        for addr in _ADDR.findall(r["a"] or ""):
            at = _utc(r["first"])
            cur = ev["addrs"].get(addr.lower())
            if at and (cur is None or at < cur):
                ev["addrs"][addr.lower()] = at
    return ev


def _applicant_for(conn, name: str) -> Optional[dict]:
    """The applicant row (and its posting) an Upwork name belongs to."""
    if not (_has_table(conn, "upwork_applicants") and _has_table(conn, "upwork_job_postings")):
        return None
    want = " ".join(name.split()).lower()
    best = None
    for r in conn.execute(
            "SELECT a.freelancer_name, a.job_posting_id, p.title, p.created_dt FROM upwork_applicants a"
            " JOIN upwork_job_postings p ON p.id = a.job_posting_id"):
        if " ".join((r["freelancer_name"] or "").split()).lower() == want:
            if best is None or (r["created_dt"] or "") > (best["created_dt"] or ""):
                best = dict(r)
    return best


def _step(key: str, label: str, who: dict, ev: dict, ops_users: Dict[str, dict],
          tasks: List[dict], team_names: set) -> dict:
    """One checklist step's state, from evidence only.

    done     the evidence says so (date + what was seen + a link where there is one)
    open     the source IS read and shows nothing yet
    you      a decision the People chat left to him; nothing can tick it
    unknown  nothing the cockpit reads could show it — `connect` says what would
    """
    names = [n for n in (who.get("name"), who.get("upwork_name")) if n]
    since = who["since_dt"] - timedelta(days=30)          # paperwork can precede the offer
    fresh = who["since_dt"] - timedelta(days=7)           # an account is made after it
    ch = who.get("chat")                                  # hire_chats.evidence() + room_url
    out = {"key": key, "label": label, "state": "open", "at": None, "evidence": None,
           "link": None, "connect": None, "note": None}

    def done(at: datetime, evidence: str, link=None):
        out.update(state="done", at=_ist_day(at), evidence=evidence, link=link)
        return out

    def said(e: dict) -> str:
        return f"{e['who']}, {_dm(e['day'])}: “{e['text']}”"

    if key == "offer":
        o, co = who.get("offer"), (ch or {}).get("offer")
        if o or co:
            bits = ([f"Upwork: “{o['subject']}”"] if o else []) \
                + ([f"the Upwork chat, {_dm(co['day'])}: “{co['text']}”"] if co else [])
            at = min(x for x in ((o or {}).get("at"), _utc((co or {}).get("at"))) if x)
            return done(at, " · ".join(bits), (o or {}).get("link") or (ch or {}).get("room_url"))
        out.update(state="unknown", connect="Not an Upwork hire — no Upwork offer to accept.")
        return out
    if key in ("agreement", "nda", "offer_letter"):
        pat = {"agreement": r"contractor agreement", "nda": r"\bnda\b|non[- ]disclosure",
               "offer_letter": r"offer letter"}[key]
        hits = sorted((e for e in ev["esig"] if re.search(pat, e["doc"], re.I) and e["at"] >= since
                       and any(_same_person(e["name"], n) for n in names)), key=lambda e: e["at"])
        part = (ch or {}).get(key) if key in ("agreement", "nda") else None
        sent, conf = (part or {}).get("sent"), (part or {}).get("confirmed")
        chat_bits = ([f"sent in the Upwork chat by {said(sent)}"] if sent else []) \
            + ([f"confirmed by {said(conf)}"] if conf else [])
        if hits:
            e = hits[0]
            return done(e["at"], " · ".join([f"eSignatures: “{e['subject']}”"] + chat_bits), e.get("link"))
        if conf:
            return done(_utc(conf["at"]), "The Upwork chat: " + " · ".join(chat_bits), ch["room_url"])
        what = {"agreement": "contractor agreement", "nda": "NDA", "offer_letter": "offer letter"}[key]
        if sent:
            out.update(note=f"sent {_dm(sent['day'])}", link=ch["room_url"],
                       evidence=f"Sent in the Upwork chat by {said(sent)} — no reply yet that it is"
                                " signed, and no eSignatures “signed by all parties” mail.")
            return out
        if ch and part is not None:
            promised = (" The job post promised one (“You'll sign an NDA and our contractor agreement”)."
                        if key == "nda" and part.get("mentioned_before_hire") else "")
            out.update(note="not sent", link=ch["room_url"],
                       evidence=f"Not sent: no {what} in the Upwork chat since the hire (read to"
                                f" {_dm(_ist_day(_utc(ch.get('read_through'))))}), and no eSignatures"
                                f" mail for this name.{promised}")
            return out
        out["evidence"] = "No eSignatures “signed by all parties” mail for this name yet."
        return out
    if key in ("invites", "kickoff"):
        if not ch:
            out.update(state="unknown", connect=NO_CHAT)
            return out
        out["link"] = ch["room_url"]
        if key == "kickoff":
            k = ch.get("kickoff")
            if k:
                return done(_utc(k["at"]), f"The Upwork chat — {said(k)}", ch["room_url"])
            out["evidence"] = "Nothing in the Upwork chat kicks off a project yet."
            return out
        inv = ch.get("invites") or {}
        g, e, a = inv.get("granted"), inv.get("email_given"), inv.get("asked")
        if g:
            return done(_utc(g["at"]), f"The Upwork chat — {said(g)}", ch["room_url"])
        if e:
            out.update(note=f"email given {_dm(e['day'])}",
                       evidence=(f"You asked for their email for the tool invites on {_dm(a['day'])};" if a else "")
                       + f" {ch['first']} sent it on {_dm(e['day'])}. No message in the chat says the"
                         " invites went out yet.")
            out["evidence"] = out["evidence"].strip()
            return out
        if a:
            out.update(note=f"email asked {_dm(a['day'])}",
                       evidence=f"Asked in the Upwork chat — {said(a)}; no address in the chat yet.")
            return out
        out["evidence"] = "No tool invite or email exchange in the Upwork chat since the hire."
        return out
    if key == "email":
        first = (_tokens(names[0]) or [""])[0]
        cands = []
        for addr, at in list(ev["addrs"].items()) + [(k, _utc(u["first"] + "T00:00:00+05:30"))
                                                     for k, u in ops_users.items()]:
            local = addr.split("@")[0]
            if addr.endswith("@etherwise.io") and first and (_tokens(local) or [""])[0] == first \
                    and at and at >= fresh and addr not in team_names:
                cands.append((at, addr))
        if cands:
            at, addr = min(cands)
            return done(at, f"{addr} seen in mail or Ops")
        out["evidence"] = "No @etherwise.io address for this name in mail or Ops yet."
        return out
    if key == "ops_task":
        hits = []
        for t in tasks:
            if not t.get("created_ms"):
                continue
            at = datetime.fromtimestamp(t["created_ms"] / 1000, UTC)
            if at < fresh:
                continue
            if any(a.lower() not in team_names and any(_same_person(a, n) for n in names)
                   for a in t["_assignees"]):
                hits.append((at, t))
        if hits:
            at, t = min(hits, key=lambda x: x[0])
            return done(at, f"Ops: “{t.get('name') or 'a task'}”", t.get("url"))
        out["evidence"] = "No Ops task with this name on it yet."
        return out
    if key == "ops_hours":
        hits = [(u["first"], u) for u in ops_users.values()
                if u["first"] and (u["name"] or "").lower() not in team_names
                and any(_same_person(u["name"], n) for n in names)
                and _d(u["first"]) and _d(u["first"]) >= fresh.astimezone(config.TZ).date()]
        if hits:
            first, u = min(hits, key=lambda x: x[0])
            return done(datetime.fromisoformat(first + "T12:00:00+05:30"),
                        f"Ops: first time entry {first} ({u['name']})")
        out["evidence"] = "No Ops time entry under this name yet."
        return out
    if key == "seat":
        out.update(state="you", evidence="Yours to confirm (People chat, 3 Dec): a Claude Code seat"
                                         " paid by Etherwise, client code only in company accounts.",
                   connect="No system the cockpit reads records seats. Tick it in Airtable HR ›"
                           " Onboarding Tasks to track it here.")
        return out
    out.update(state="unknown", connect="No source for this step.")
    return out


def _airtable_steps(rows: List[dict]) -> List[dict]:
    def order(r):
        st = r.get("Stage") or ""
        return (STAGE_ORDER.index(st) if st in STAGE_ORDER else 99, r.get("Task") or "")
    out = []
    for r in sorted(rows, key=order):
        status = str(r.get("Status") or "").strip()
        done = status.lower() in DONE_WORDS
        out.append({"key": "airtable", "label": r.get("Task") or "(untitled task)",
                    "state": "done" if done else "open", "at": None,
                    "evidence": " · ".join(x for x in (f"Airtable HR › Onboarding Tasks: {status or 'no status'}",
                                                       r.get("Stage"), r.get("Owner"),
                                                       f"due {r['Due Date']}" if r.get("Due Date") else None) if x),
                    "link": None, "connect": None})
    return out


def _chats(conn, now: datetime) -> List[dict]:
    """The hire chats the hiring rail holds — what each says
    (hire_chats.evidence, the Work board's own reader) plus the link to the
    room on upwork.com (data.ROOM_URL, the one spelling)."""
    from modules.cockpit import data
    try:
        rooms = hc.load(conn, now=now)
    except Exception:                       # noqa: BLE001 — a chat table problem costs the chats, not the page
        return []
    out = []
    for room in rooms:
        e = hc.evidence(room, now=now)
        e["room_url"] = data.ROOM_URL.format(tid=room["room_id"])
        out.append(e)
    return out


def _chat_for(chats: List[dict], name: str, at: Optional[datetime]) -> Optional[dict]:
    """The chat an "accepted your offer" mail belongs to: the same person
    (Upwork's short name or the room's full one), hired within 3 days of it."""
    best = None
    for c in chats:
        if not (_same_person(name, c.get("upwork_name")) or _same_person(name, c.get("person"))):
            continue
        h = _utc(c.get("hired_at")) or _utc(c.get("hired_on"))
        if at and h and abs((h - at).total_seconds()) > 3 * 86400:
            continue
        gap = abs((h - at).total_seconds()) if (h and at) else 9e9
        if best is None or gap < best[0]:
            best = (gap, c)
    return best[1] if best else None


def chat_view(c: dict, now: datetime) -> dict:
    """What the page draws of one chat — snippets only (hire_chats.snippet():
    no link, email, amount or long number from a message reaches it)."""
    t, last, s = c.get("turn") or {}, c.get("last"), c.get("since_hire") or {}
    since = _utc(t.get("since"))
    return {"room_url": c["room_url"], "person": c["person"], "first": c["first"],
            "topic": c.get("topic"), "role": _short_role(c.get("topic")),
            "hired_on": _ist_day(_utc(c.get("hired_at"))) or c.get("hired_on"),
            "read_at": _ist_stamp(_utc(c.get("last_read_at"))),
            "read_through": _ist_day(_utc(c.get("read_through"))),
            "last": ({k: last.get(k) for k in ("who", "side", "at_ist", "day", "line", "ask", "files")}
                     if last else None),
            "turn": {"owes": t.get("owes"), "name": t.get("name"),
                     "first": (t.get("name") or "").split()[0] if t.get("name") else None,
                     "why": t.get("why"), "since": _ist_day(since),
                     "days": (now - since).days if since else None,
                     "card": hc.waiting_on_him(c)},
            "since_hire": {"from": _ist_day(_utc(s.get("from"))), "theirs": s.get("theirs"),
                           "ours": s.get("ours"), "files_theirs": s.get("files_theirs"),
                           "last_theirs": _ist_day(_utc(s.get("last_theirs")))},
            "jobs_invited": ({"n": c["jobs_invited"]["n"], "day": c["jobs_invited"]["day"]}
                             if c.get("jobs_invited") else None)}


def _joining(conn, t: date, now: datetime, directory: dict, at_hr: dict,
             ops_users: Dict[str, dict], tasks: List[dict], people: List[dict], ev: dict,
             chats: Optional[List[dict]] = None) -> dict:
    chats = chats or []
    cut = now - timedelta(days=JOINING_DAYS)
    team_names = set()
    for p in people:
        if p["in_ops"] and p["first"] and _d(p["first"]) and _d(p["first"]) < (cut.date() - timedelta(days=7)):
            team_names |= {n.lower() for n in p["names"]}
            if p.get("email"):
                team_names.add(p["email"])
    joiners: List[dict] = []
    used = set()                                         # chats already attached to someone

    # 1. Upwork offers accepted in the window (one per name, the newest)
    latest: Dict[str, dict] = {}
    for o in ev["offers"]:
        k = o["name"].lower()
        if o["at"] >= cut and (k not in latest or o["at"] > latest[k]["at"]):
            latest[k] = o
    for o in sorted(latest.values(), key=lambda x: x["at"], reverse=True):
        chat = _chat_for([c for c in chats if c["room_id"] not in used], o["name"], o["at"])
        if chat:
            used.add(chat["room_id"])
        app = _applicant_for(conn, o["name"])
        full = next((e["name"] for e in sorted(ev["esig"], key=lambda e: e["at"])
                     if _same_person(e["name"], o["name"]) and e["at"] >= o["at"] - timedelta(days=30)), None)
        role_full = (app or {}).get("title") or (chat or {}).get("topic")
        joiners.append({"key": "upwork:" + o["name"], "name": full or (chat or {}).get("person") or o["name"],
                        "upwork_name": o["name"], "source": "upwork",
                        "posting_id": (app or {}).get("job_posting_id") or (chat or {}).get("job_posting_id"),
                        "role": _short_role(role_full), "role_full": role_full,
                        "started": _ist_day(o["at"]), "since_dt": o["at"], "offer": o, "chat": chat,
                        "kind": "developer" if role_full and DEV_ROLE.search(role_full) else "upwork"})

    # 1b. a hire the chats show that no mail announced (the mail sweep can miss one)
    for c in chats:
        at = _utc(c.get("hired_at")) or _utc(c.get("hired_on"))
        if c["room_id"] in used or not at or at < cut:
            continue
        used.add(c["room_id"])
        nm = c.get("upwork_name") or c["person"]
        joiners.append({"key": "upwork:" + nm, "name": c["person"], "upwork_name": c.get("upwork_name"),
                        "source": "upwork", "posting_id": c.get("job_posting_id"),
                        "role": _short_role(c.get("topic")), "role_full": c.get("topic"),
                        "started": _ist_day(at), "since_dt": at, "offer": None, "chat": c,
                        "kind": "developer" if c.get("topic") and DEV_ROLE.search(c["topic"]) else "upwork"})

    # 2. the directory's "Pending Start" people who are not in Ops yet
    for dp in directory.get("people") or []:
        if (dp.get("status") or "").lower() != "pending start":
            continue
        email = dp.get("email")
        if email and email in ops_users:
            continue                                     # working already: a note, not a joiner
        if any(_same_person(j["name"], dp.get("name")) for j in joiners):
            continue
        start = _d(dp.get("date_of_joining"))
        since = datetime.combine(start or t, datetime.min.time(), config.TZ).astimezone(UTC)
        joiners.append({"key": "directory:" + (dp.get("employee_id") or dp.get("name") or "?"),
                        "name": dp.get("name"), "upwork_name": None, "source": "directory",
                        "employee_id": dp.get("employee_id"), "posting_id": None,
                        "role": dp.get("designation"), "role_full": dp.get("designation"),
                        "started": start.isoformat() if start else None, "since_dt": since,
                        "offer": None, "kind": "payroll"})

    # 3. Airtable HR candidates at Offered / Accepted, created in the window
    for c in at_hr.get("candidates") or []:
        stage = (c.get("Stage") or "").strip().lower()
        created = _d(c.get("created"))
        if stage not in ("offered", "accepted") or not created or created < cut.date():
            continue
        if any(_same_person(j["name"], c.get("Name")) for j in joiners):
            continue
        if any(_same_person(p["name"], c.get("Name")) and p["in_ops"] for p in people):
            continue
        since = datetime.combine(created, datetime.min.time(), config.TZ).astimezone(UTC)
        joiners.append({"key": "airtable:" + (c.get("Name") or "?"), "name": c.get("Name"),
                        "upwork_name": None, "source": "airtable", "posting_id": None,
                        "employee_id": c.get("Linked Employee ID"),
                        "role": c.get("Role"), "role_full": c.get("Role"),
                        "started": c.get("Date Hired"), "since_dt": since, "offer": None, "kind": "payroll"})

    # the steps: Airtable's rows when it has any for the person, else the checklist
    at_rows = at_hr.get("tasks") or []
    out = []
    for j in joiners:
        mine = [r for r in at_rows
                if (j.get("employee_id") and r.get("Employee ID") == j.get("employee_id"))
                or any(_same_person(r.get("Name"), n) for n in (j["name"], j.get("upwork_name")) if n)]
        if mine:
            steps, steps_from = _airtable_steps(mine), "airtable"
        else:
            spec = {"developer": STEPS_DEVELOPER, "upwork": STEPS_UPWORK, "payroll": STEPS_PAYROLL}[j["kind"]]
            steps = [_step(k, lbl, j, ev, ops_users, tasks, team_names) for k, lbl in spec]
            steps_from = "checklist"
        out.append({"key": j["key"], "name": j["name"], "upwork_name": j.get("upwork_name"),
                    "initials": _initials(j["name"] or "?"), "source": j["source"],
                    "role": j.get("role"), "role_full": j.get("role_full"), "posting_id": j.get("posting_id"),
                    "started": j.get("started"), "kind": j["kind"], "steps": steps, "steps_from": steps_from,
                    "done": sum(1 for s in steps if s["state"] == "done"), "total": len(steps),
                    "gates": list(GATES_DEVELOPER) if j["kind"] == "developer" else [],
                    "chat": chat_view(j["chat"], now) if j.get("chat") else None})
    # hired on his posts inside the chat window but no longer "joining": their
    # chat still says who owes whom a reply
    also = [chat_view(c, now) for c in chats if c["room_id"] not in used]
    return {"people": out, "also": also,
            "airtable": {"read": at_hr.get("read"), "error": at_hr.get("error"),
                         "read_at": at_hr.get("read_at"),
                         "onboarding_rows": len(at_rows),
                         "candidates": len(at_hr.get("candidates") or [])},
            "chats": {"rooms": len(chats), "days": hc.HIRE_DAYS, "wait_hours": hc.WAIT_HOURS,
                      "read_at": _ist_stamp(max((_utc(c.get("last_read_at")) for c in chats
                                                 if c.get("last_read_at")), default=None)),
                      "waiting_on_you": sum(1 for c in chats if hc.waiting_on_him(c))},
            "sources": {"who": f"Upwork “accepted your offer” mails and the Upwork chats, the last"
                               f" {JOINING_DAYS} days; Payroll/employees.json at “Pending Start” and not"
                               " in Ops yet; Airtable HR candidates at Offered/Accepted",
                        "steps": "Airtable HR › Onboarding Tasks when it has rows for the person;"
                                 f" otherwise {CHECKLIST_SOURCE}, ticked from mail, the Upwork chat"
                                 " and Ops"}}


# ── open job posts ────────────────────────────────────────────────────────────
def _doc_posts(known_ids: set) -> List[dict]:
    """A job post that lives only as a doc in business/hiring/ — shown ONLY when
    the doc's own header says it was posted ("**POSTED 1 Dec on LinkedIn**",
    "Status: live") and Upwork does not already list it. A draft, a "Not
    posted", or the word in a sentence further down is never "live"."""
    d = Path(HIRING_DIR)
    out = []
    try:
        files = sorted(d.glob("*.md"))
    except OSError:
        return out
    for f in files:
        try:
            text = f.read_text(errors="replace")
        except OSError:
            continue
        head = text.splitlines()[:8]
        title = next((ln.lstrip("# ").strip() for ln in head if ln.startswith("# ")), f.stem)
        if not re.search(r"job[- ]post|posting", f.name + " " + title, re.I):
            continue
        if any(_NOT_POSTED.search(ln) for ln in head):
            continue
        line = next((ln for ln in head if _POSTED.match(ln)), None)
        if not line:
            continue
        if set(_POSTING_ID.findall(text)) & known_ids:
            continue                                  # Upwork lists it; its row is the truth
        when = _DATE.search(line)
        where = next((w for w in ("LinkedIn", "Upwork", "Naukri", "Wellfound", "Indeed", "website")
                      if w.lower() in line.lower()), None)
        out.append({"file": f.name, "title": title[:120],
                    "posted": when.group(1) if when else None, "where": where})
    return out


def _posts(conn, ev: dict, now: datetime, chats: Optional[List[dict]] = None) -> dict:
    chats = chats or []
    if not _has_table(conn, "upwork_job_postings"):
        return {"available": False, "open": [], "closed": [], "docs": _doc_posts(set())}
    rows = [dict(r) for r in conn.execute(
        "SELECT id, title, status, posting_type, created_dt, applicants, new_applicants, shortlisted,"
        " messaged, offered, hired, pending_invitations, last_seen_at FROM upwork_job_postings"
        " ORDER BY created_dt DESC")]
    read_at = max((_utc(r["last_seen_at"]) for r in rows if r.get("last_seen_at")), default=None)

    def app_rows(pid: str) -> List[dict]:
        if not _has_table(conn, "upwork_applicants"):
            return []
        # NO bid and NO cover letter: a hire's bid is their rate (individual pay)
        apps = [dict(r) for r in conn.execute(
            "SELECT id, freelancer_name, status, status_label, annotations_json, shortlisted,"
            " first_seen_at, last_seen_at FROM upwork_applicants WHERE job_posting_id=?", (pid,))]
        newest = max((_utc(a["last_seen_at"]) for a in apps if a.get("last_seen_at")), default=None)
        out = []
        for a in apps:
            seen = _utc(a["last_seen_at"])
            name = " ".join((a["freelancer_name"] or "").split()) or "(no name)"
            first = _utc(a["first_seen_at"])
            # hired = Upwork's own "<name> accepted your offer", after they applied
            # here — or the hire's chat on this very post (the mail can be missed)
            hire = next((o for o in ev["offers"] if o["name"].lower() == name.lower()
                         and (first is None or o["at"] >= first - timedelta(days=1))), None)
            if hire is None:
                c = next((c for c in chats if c.get("job_posting_id") == pid
                          and (c.get("upwork_name") or "").lower() == name.lower()), None)
                hat = (_utc(c.get("hired_at")) or _utc(c.get("hired_on"))) if c else None
                hire = {"at": hat} if hat else None
            try:
                labels = [x for x in json.loads(a["annotations_json"] or "[]")
                          if isinstance(x, str) and x in ("Recommended", "BestMatch", "Sponsored", "Read")]
            except (TypeError, ValueError):
                labels = []
            listed = bool(newest and seen and (newest - seen) <= timedelta(hours=2))
            out.append({"name": name, "status": a["status"], "status_label": a["status_label"],
                        "shortlisted": bool(a["shortlisted"]), "labels": labels,
                        "first_seen": _ist_day(first),
                        "last_seen": _ist_day(seen),
                        "state": "hired" if hire else ("listed" if listed else "gone"),
                        "hired_on": _ist_day(hire["at"]) if hire else None})
        order = {"hired": 0, "listed": 1, "gone": 2}
        out.sort(key=lambda x: (order[x["state"]], not x["shortlisted"], x["first_seen"] or "", x["name"]))
        return out

    def n(v):
        return int(v) if isinstance(v, (int, float)) else None

    open_, closed = [], []
    for r in rows:
        posted = _utc(r["created_dt"])
        base = {"id": r["id"], "title": r["title"], "status": r["status"],
                "type": {"HOURLY": "Hourly", "FIXED_PRICE": "Fixed price", "FIXED": "Fixed price"}
                .get(r["posting_type"] or "", r["posting_type"]),
                "posted": _ist_day(posted),
                "days_open": (now.astimezone(config.TZ).date() - posted.astimezone(config.TZ).date()).days
                if posted else None,
                "applied": n(r["applicants"]), "not_opened": n(r["new_applicants"]),
                "shortlisted": n(r["shortlisted"]), "messaged": n(r["messaged"]),
                "offered": n(r["offered"]), "hired": n(r["hired"]),
                "invitations": n(r["pending_invitations"]),
                "read_at": _ist_stamp(_utc(r["last_seen_at"]))}
        if r["status"] == "PUBLISHED":
            apps = app_rows(r["id"])
            base["applicants"] = apps
            base["listed_now"] = sum(1 for a in apps if a["state"] == "listed")
            base["shortlisted_now"] = sum(1 for a in apps if a["state"] == "listed" and a["shortlisted"])
            base["hires"] = [{"name": a["name"], "on": a["hired_on"]} for a in apps if a["state"] == "hired"]
            for c in chats:                    # a hire on this post the applicant rows do not carry
                if c.get("job_posting_id") == r["id"] and not any(
                        _same_person(h["name"], c.get("upwork_name") or c["person"]) for h in base["hires"]):
                    base["hires"].append({"name": c.get("upwork_name") or c["person"],
                                          "on": _ist_day(_utc(c.get("hired_at")) or _utc(c.get("hired_on")))})
            open_.append(base)
        else:
            closed.append(base)
    return {"available": True, "open": open_, "closed": closed,
            "closed_by_status": {s: sum(1 for c in closed if c["status"] == s)
                                 for s in sorted({c["status"] for c in closed if c["status"]})},
            "read_at": _ist_stamp(read_at),
            "docs": _doc_posts({r["id"] for r in rows})}


# ── payroll (monthly totals only) ─────────────────────────────────────────────
def _month_add(ym: str, k: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7]) + k
    while m > 12:
        y, m = y + 1, m - 12
    while m < 1:
        y, m = y - 1, m + 12
    return f"{y:04d}-{m:02d}"


def _payroll(db_path, t: date) -> dict:
    """Thirteen months of payroll from the Money tab's own rows, in CENTS, by
    its month key — the figure Money shows, to the cent. Rows are summed and
    dropped right here: nothing per payment leaves this function."""
    from modules.cockpit import data
    tx = data.money_transactions(db_path)
    if tx.get("blocked"):
        return {"blocked": True, "doctor": tx.get("doctor") or "RED", "reds": tx.get("reds") or []}
    this_m = t.strftime("%Y-%m")
    months = [_month_add(this_m, -i) for i in range(12, -1, -1)]
    pay, inn = defaultdict(int), defaultdict(int)
    newest = ""
    for r in tx.get("rows") or []:
        b, m = r.get("b"), r.get("m")
        newest = max(newest, str(r.get("dt") or ""))
        if b == "payroll":
            pay[m] += int(round(float(r.get("u") or 0) * 100))
        elif b in ("revenue", "refund"):
            inn[m] += int(round(float(r.get("u") or 0) * 100))
    series = []
    for m in months:
        p, i = pay.get(m, 0), inn.get(m, 0)
        series.append({"m": m, "usd": p / 100, "in_usd": i / 100,
                       "share": round(100 * abs(p) / i, 1) if i > 0 and p else None,
                       "current": m == this_m})
    return {"blocked": False, "doctor": tx.get("doctor") or "GREEN", "months": series,
            "total_usd": sum(pay.get(m, 0) for m in months) / 100,
            "ledger_as_of": newest[:10] or None}


# ── the page ──────────────────────────────────────────────────────────────────
def team(db_path: Optional[Path] = None, today: Optional[str] = None, *,
         _client=None, _use_cache: bool = True) -> dict:
    """Everything the Team page draws. `today` is a test clock (positional, so
    no URL can set it); `_client`/`_use_cache` are Airtable injection slots."""
    from modules.cockpit import data
    t = _today(today)
    now = datetime.now(UTC) if today is None \
        else datetime.combine(t, datetime.min.time().replace(hour=12), config.TZ).astimezone(UTC)
    weeks = _weeks(t)
    reg = _registry()
    directory = _directory()
    at_hr = _airtable_hr(_client, _use_cache)

    conn = data._ro(db_path)
    try:
        ops_users = _ops_users(conn)
        people = _roster(ops_users, directory["people"])
        tasks = _open_tasks(conn)
        for tk in tasks:
            tk["_assignees"] = _assignees(tk)
        ev = _events(conn)
        chats = _chats(conn, now)
        hours = _hours(conn, weeks, reg) if _has_table(conn, "hours_entries") else {}
        hours_as_of = None
        if _has_table(conn, "hours_entries"):
            r = conn.execute("SELECT MAX(updated_at) m FROM hours_entries WHERE source='ops'").fetchone()
            hours_as_of = r["m"] if r else None
        joining = _joining(conn, t, now, directory, at_hr, ops_users, tasks, people, ev, chats)
        posts = _posts(conn, ev, now, chats)
    finally:
        conn.close()

    team_week = _team_week(db_path, t)

    # gaps — the Reports reader itself, over the last GAP_DAYS days to YESTERDAY
    # (today is never a gap: nobody has finished logging it yet)
    g_lo, g_hi = (t - timedelta(days=GAP_DAYS)).isoformat(), (t - timedelta(days=1)).isoformat()
    gaps = data.hours_gaps(db_path, frm=g_lo, to=g_hi)
    gap_by = {str(p.get("user_id") or "").lower(): p for p in (gaps.get("people") or [])}

    # open tasks by person
    who_of = _assignee_index(people)
    now_ms = int(now.timestamp() * 1000)
    open_by: Dict[str, dict] = defaultdict(lambda: {"total": 0, "progress": 0, "review": 0, "todo": 0,
                                                    "hold": 0, "other": 0, "overdue": 0})
    for tk in tasks:
        for a in tk["_assignees"]:
            o = open_by[who_of(a)]
            o["total"] += 1
            o[TASK_GROUPS.get(tk.get("status_code") or "", "other")] += 1
            if tk.get("due_ms") and tk["due_ms"] < now_ms:
                o["overdue"] += 1
    unassigned = sum(1 for tk in tasks if not tk["_assignees"])

    six_idx = list(range(WEEKS - 1 - SIX_WEEKS, WEEKS - 1))
    rows = []
    for p in people:
        h = hours.get(p["key"])
        active = p["in_ops"] and p["last"] and p["last"] >= weeks[0].isoformat()
        dp = p["directory"] or {}
        if not active and not dp and not p["you"]:
            continue                                   # an old Ops identity: not the team now
        if not active and dp and (dp.get("status") or "").lower() not in ("active",):
            continue                                   # pending start: joining, not the team yet
        first = _d(p["first"]) if p["first"] else None
        wk = []
        for i, w in enumerate(weeks):
            if not p["in_ops"] or first is None or w + timedelta(days=6) < first or team_week[i] is None:
                # not in Ops yet, or a week with no Ops entry from anyone (Home's
                # rule): not measured — never a 0 bar
                wk.append(None)
            else:
                wk.append(_h(h["week_ms"][i]) if h else 0.0)
        split = [_split(h["week_client"][i]) if h else [] for i in range(WEEKS)]
        six_vals = [wk[i] for i in six_idx if wk[i] is not None]
        g = gap_by.get(p["key"])
        rows.append({
            "key": p["key"], "name": p["name"], "ops_name": p["ops_name"], "initials": _initials(p["name"]),
            "you": p["you"], "in_ops": bool(p["in_ops"]), "email": p["email"],
            "role": dp.get("designation") or ("Founder" if p["you"] else None),
            "since": dp.get("date_of_joining"), "status": dp.get("status") or ("Founder" if p["you"] else None),
            "employee_id": dp.get("employee_id"),
            "weeks": wk, "weeks_by_client": split,
            "this_week": wk[-1], "last_week": wk[-2],
            "six": round(sum(six_vals), 2) if six_vals else None,
            "six_weeks_counted": len(six_vals),
            "first_logged": p["first"], "last_logged": p["last"],
            "open": dict(open_by[p["key"]]) if p["key"] in open_by else ({"total": 0, "progress": 0, "review": 0,
                                                                          "todo": 0, "hold": 0, "other": 0,
                                                                          "overdue": 0} if p["in_ops"] else None),
            "gaps": ({"missing": g["missing_days"], "of": g["of_weekdays"], "days": g.get("days") or [],
                      "nothing_all_period": bool(g.get("nothing_all_period"))} if g else
                     ({"missing": 0, "of": gaps.get("weekdays"), "days": [], "nothing_all_period": False}
                      if p["in_ops"] and not gaps.get("error") else None)),
        })
    rows.sort(key=lambda r: (not r["in_ops"], -(r["six"] or 0), -(r["this_week"] or 0), r["name"]))
    keys = {r["key"] for r in rows}
    others = sorted(({"key": k, "name": k[5:], "open": v["total"], "overdue": v["overdue"]}
                     for k, v in open_by.items() if k.startswith("name:") and v["total"]),
                    key=lambda x: (-x["open"], x["name"]))
    for k, v in open_by.items():
        if not k.startswith("name:") and k not in keys and v["total"]:
            nm = next((p["name"] for p in people if p["key"] == k), k)
            others.append({"key": k, "name": nm, "open": v["total"], "overdue": v["overdue"]})

    pay = _payroll(db_path, t)
    loose = _loose_ends(directory, at_hr, people, ops_users, posts, rows, others)
    return {
        "as_of": t.isoformat(),
        "hours_as_of": hours_as_of,
        "weeks": [w.isoformat() for w in weeks],
        # this week's drill runs to Sunday, the same edge as its weekly figure
        "windows": {"this_week": {"frm": weeks[-1].isoformat(), "to": (weeks[-1] + timedelta(days=6)).isoformat(),
                                  "today": t.isoformat()},
                    "last_week": {"frm": weeks[-2].isoformat(), "to": (weeks[-2] + timedelta(days=6)).isoformat()},
                    "six": {"frm": weeks[six_idx[0]].isoformat(),
                            "to": (weeks[six_idx[-1]] + timedelta(days=6)).isoformat(), "idx": six_idx},
                    "gaps": {"frm": g_lo, "to": g_hi, "weekdays": gaps.get("weekdays"),
                             "error": gaps.get("error")}},
        "rules": rules(),
        "joining": joining,
        "posts": posts,
        "people": rows,
        "team_week": team_week,
        "open_elsewhere": others,
        "open_unassigned": unassigned,
        "payroll": pay,
        "directory": {"read": directory["read"], "error": directory["error"],
                      "file": "Payroll/employees.json",
                      "active": sum(1 for p in directory["people"] if (p.get("status") or "").lower() == "active"),
                      "pending": sum(1 for p in directory["people"]
                                     if (p.get("status") or "").lower() == "pending start"),
                      "withdrawn": sum(1 for p in directory["people"]
                                       if (p.get("status") or "").lower() == "withdrawn")},
        "loose_ends": loose,
    }


def _loose_ends(directory: dict, at_hr: dict, people: List[dict], ops_users: Dict[str, dict],
                posts: dict, rows: List[dict], others: List[dict]) -> List[dict]:
    """Records that disagree with each other — said once, with where each side
    comes from, so a stale file gets fixed instead of believed. Statuses and
    dates only: nothing from the directory beyond DIRECTORY_KEYS."""
    notes = []
    # 1. the directory says "not started" while Ops has their time
    for dp in directory.get("people") or []:
        u = ops_users.get(dp.get("email") or "")
        if (dp.get("status") or "").lower() == "pending start" and u:
            notes.append({"text": f"Payroll/employees.json still has {dp.get('name')} at “Pending Start”"
                                  + (f" (from {dp.get('date_of_joining')})" if dp.get("date_of_joining") else "")
                                  + f"; Ops has their time since {u['first']}.",
                          "source": "Payroll/employees.json · Ops"})
    # 2. the HR base still has a working person at an offer stage
    for c in at_hr.get("candidates") or []:
        stage = (c.get("Stage") or "").strip()
        if stage.lower() not in ("offered", "accepted"):
            continue
        p = next((p for p in people if _same_person(p["name"], c.get("Name"))
                  and (p["in_ops"] or ((p.get("directory") or {}).get("status") or "").lower() == "active")), None)
        if p:
            notes.append({"text": f"Airtable HR › Candidates still shows {c.get('Name')} at “{stage}”;"
                                  + (" Ops has their time." if p["in_ops"] else " the directory says Active."),
                          "source": "Airtable HR · " + ("Ops" if p["in_ops"] else "Payroll/employees.json")})
    # 3. tasks in Ops, but no time in Ops at all
    for r in rows:
        if not r["in_ops"] and r["open"] and r["open"]["total"]:
            notes.append({"text": f"{r['name']} has {r['open']['total']} open task(s) in Ops but no time"
                                  f" entries" + (f" under {r['email']}" if r.get("email") else "") + ".",
                          "source": "Ops tasks · Ops time"})
    # 4. Upwork counts more hires than the cockpit can name (offer mails + the chats)
    for p in posts.get("open") or []:
        seen = len(p.get("hires") or [])
        if p.get("hired") is not None and p["hired"] > seen:
            notes.append({"text": f"Upwork counts {p['hired']} hire(s) on “{_short_role(p['title'])}”;"
                                  f" the cockpit can name {seen} (“accepted your offer” mails and the"
                                  " Upwork chats).",
                          "source": "Upwork job post · mail · Upwork chat"})
    # 5. open work sitting with people the team list does not know
    if others:
        notes.append({"text": "Open Ops tasks also sit with "
                              + ", ".join(f"{o['name']} ({o['open']})" for o in others[:6])
                              + " — not in Payroll/employees.json and no time in Ops.",
                      "source": "Ops tasks"})
    return notes


# ── the drill: one person's entries and open tasks ───────────────────────────
def team_person(db_path: Optional[Path] = None, today: Optional[str] = None, *,
                person: Optional[str] = None, frm: Optional[str] = None,
                to: Optional[str] = None) -> dict:
    """The rows behind a person's figures: their Ops time entries in [frm, to]
    by work day (they add up to the figure clicked) and their open Ops tasks.
    A bad request is a 200 carrying {"error"}, never a 500 and never an empty
    list that reads as "nothing here"."""
    from modules.cockpit import data
    key = (person or "").strip()
    if not key:
        return {"error": "person is required", "entries": [], "tasks": []}
    if len(key) > 200:
        return {"error": "person is too long", "entries": [], "tasks": []}
    lo = hi = None
    if frm or to:
        lo, hi = _d(frm), _d(to)
        if not (lo and hi and len(str(frm)) == 10 and len(str(to)) == 10):
            return {"error": "frm and to must both be YYYY-MM-DD", "entries": [], "tasks": []}
        if hi < lo:
            return {"error": "frm is after to", "entries": [], "tasks": []}
        if (hi - lo).days > DRILL_MAX_DAYS:
            return {"error": f"the window is wider than {DRILL_MAX_DAYS} days", "entries": [], "tasks": []}
    t = _today(today)
    now = datetime.combine(t, datetime.min.time().replace(hour=12), config.TZ).astimezone(UTC) \
        if today else datetime.now(UTC)
    reg = _registry()
    directory = _directory()
    conn = data._ro(db_path)
    try:
        ops_users = _ops_users(conn)
        people = _roster(ops_users, directory["people"])
        k = key.lower()
        p = next((x for x in people if x["key"] == k), None)
        if p is None and not k.startswith("name:"):
            return {"error": "unknown person", "entries": [], "tasks": []}
        name = p["name"] if p else key[5:]
        entries, total_ms, total_n = [], 0, 0
        if p and p["in_ops"] and lo and hi:
            for r in conn.execute(
                    "SELECT id, work_day d, client_id, space_name, folder_name, list_name, task_name,"
                    " duration_ms FROM hours_entries WHERE source='ops' AND gone_at IS NULL"
                    " AND lower(user_id)=? AND work_day IS NOT NULL AND work_day BETWEEN ? AND ?"
                    " ORDER BY work_day DESC, start_ms DESC", (k, lo.isoformat(), hi.isoformat())):
                total_ms += r["duration_ms"] or 0
                total_n += 1
                if len(entries) < ENTRY_CAP:
                    entries.append({"d": r["d"], "client": _client_label(reg, r["client_id"], r["space_name"]),
                                    "where": " › ".join(x for x in (r["folder_name"], r["list_name"]) if x) or None,
                                    "task": r["task_name"], "h": _h(r["duration_ms"])})
        tasks = _open_tasks(conn)
    finally:
        conn.close()
    who_of = _assignee_index(people)
    now_ms = int(now.timestamp() * 1000)
    want = (p["key"] if p else k).lower()
    mine = []
    for tk in tasks:
        if any(who_of(a).lower() == want for a in _assignees(tk)):
            due = datetime.fromtimestamp(tk["due_ms"] / 1000, config.TZ).date().isoformat() if tk.get("due_ms") else None
            mine.append({"name": tk.get("name"), "status": tk.get("status"),
                         "group": TASK_GROUPS.get(tk.get("status_code") or "", "other"),
                         "client": _client_label(reg, tk.get("client_id"), tk.get("space_name")),
                         "where": " › ".join(x for x in (tk.get("folder_name"), tk.get("list_name")) if x) or None,
                         "due": due, "overdue": bool(tk.get("due_ms") and tk["due_ms"] < now_ms),
                         "url": tk.get("url")})
    if p is None and not mine:
        # a name: key is only a person through the tasks that carry it
        return {"error": "unknown person", "entries": [], "tasks": []}
    order = {"progress": 0, "review": 1, "todo": 2, "hold": 3, "other": 4}
    mine.sort(key=lambda x: (order.get(x["group"], 9), not x["overdue"], x["due"] or "9999", x["name"] or ""))
    return {"person": p["key"] if p else key, "name": name,
            "window": {"frm": lo.isoformat() if lo else None, "to": hi.isoformat() if hi else None},
            "entries": entries, "entries_total": total_n, "hours_total": _h(total_ms),
            "tasks": mine[:TASK_CAP], "tasks_total": len(mine),
            "rules": {"hours": rules()["hours"], "open": rules()["open"]}}
