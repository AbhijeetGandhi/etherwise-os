"""Pull Ops into the cockpit DB. Read-only on Ops, idempotent, one transaction.

The cutover and the reader rule (filter `source = 'ops'`, period by work_day)
are in modules/ops/__init__.py and migration 050_ops.sql (staged in
core/migrations/staged/ until released — see MIGRATION below). This module
writes:

    hours_entries  one row per Ops time entry      id 'ops:<entry id>'
    hours_tasks    one row per Ops task            id 'ops:<task id>'
    hours_periods  one row per Ops sprint          list_id 'ops:sprint:<id>'
    ops_fleet      one row per client per IST day  (Ops' Overview, 24h)
    ops_incidents  one row per Make incident       serviceRef|since

Ops' hierarchy maps onto ClickUp's columns one level up: an Ops FOLDER (one per
client) is the old space ('ops:folder:<id>'), an Ops PROJECT is the old folder
('ops:project:<id>' — so "70 of those hours were Vibe Coding" stays answerable),
and an Ops SPRINT is the old sprint list.

WHAT A RUN DOES
  1. GET /me, first, every run. A missing key file or a refused key stops the
     run here with one line, before anything is read or written.
  2. READS EVERYTHING before writing anything (fetch). A folder that cannot be
     read is skipped WHOLE and reported (ops_sync_folder_failed): it is neither
     written nor used to mark anything gone.
  3. WRITES in one transaction (store), keyed on Ops' ids, so a re-run changes
     nothing that has not changed.

ENTRIES, NEVER TOTALS (migration 041's rule, kept). An entry Ops stops
returning inside a window that was re-read is marked gone_at, never deleted —
and only when the read is PROVEN complete: Ops' meta.total and meta.seconds
count everything that matched, so the rows must add up to them. A read that
does not is retried once, then kept but trusted for nothing: it marks nothing
gone and is filed as ops_sync_short_read. A short read that marked live hours
gone would under-bill, the worst thing this feature can do. A folder whose
read comes back EMPTY when it held live rows marks nothing either (the
LinkedIn sync's rule: far likelier a hiccup than a whole history deleted).

WHICH READ, WHEN
  window (default): entries whose work day falls in the last
    OPS_SYNC_WINDOW_DAYS, for every folder. For folders with a sprint running
    or time in the window: the folder (its sprints), the tasks of its
    OPS_TASK_SPRINTS latest sprints, tickets waiting for a sprint, and
    OPS_ACTIVITY_DAYS of task activity.
  full: every entry, every sprint's and every project's tasks. The first run
    after OPS_FULL_EVERY_HOURS does one by itself — it is what catches an edit
    to an entry older than the window, which a window can never see.
  --full (and the very first run) also reads ALL task activity, so a
    backfilled task's status gets the date it actually changed.

STATUS DATES ARE CLAIMED ONLY WHEN KNOWN. The EOW report lists what entered a
done status inside the week (status_changed_ms); a wrong date is a false
"shipped" line on a client's report. Ops' updatedAt is NOT that date: on every
migrated task it is the migration (task 4261, done in January, reads updatedAt
2026-12-03 11:13). In order:
  1. the activity line that set the current status — exact;
  2. the stored date, when the sync already holds this status;
  3. the sync saw the status change between two reads — updatedAt, which is
     the task's latest change inside that interval;
  4. first sight, and the task's own clock never moved after it was made
     (updated within 5 minutes of creation): made in this status — createdAt;
  5. otherwise NULL. Unknown, and every reader already treats it as unknown.

CLIENTS come from the registry through modules/knowledge/clients.load_client_map(),
by exact id, then exact (normalised) name or alias — Ops' 'globaltize' is the
registry's 'globatize', reached through its alias 'Globaltize'. A folder with no
linked client ('Diskover Data', 'Netfly') is matched by its own name. Nothing
is matched as a substring; what does not resolve is client_id NULL and listed in
the run's report — never a guess.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import sqlite3
import sys
import tempfile
import urllib.parse
from pathlib import Path
from typing import Optional

from core import config, db, registry, runner
from modules.ops import cfg
from modules.ops import client as oc

TASK_NAME = "ops_sync"
SOURCE = "ops"
FULL_CURSOR = "ops_sync_last_full"
# Migration 050 is written STAGED (core/migrations/staged/), not released:
# runner.run_task refuses to start ANY task while a .sql file in
# core/migrations/ is unapplied to the live DB — measured 2026-12-04 17:34-17:45
# IST, four live jobs failed MigrationsPending within 13 minutes of the file
# landing there. Releasing it is one move plus `python3 -m core.db`, done
# together; until then only scratch and test databases get it, via ensure_schema.
MIGRATION = "050_ops"
STAGED_MIGRATION = db.MIGRATIONS_DIR / "staged" / f"{MIGRATION}.sql"
MS_H = 3_600_000
OPEN_STATES = ("failing", "not_running", "recovering")
_MADE_IN_STATUS_MS = 5 * 60_000
_SEVERITY = {"critical": 0, "high": 1, "medium": 2, "low": 3}
_TOP_ERROR_LEN = 240

SHORT_READ = "ops_sync_short_read"
FOLDER_FAILED = "ops_sync_folder_failed"
RECONCILE_MISMATCH = "ops_sync_reconcile_mismatch"


# ── ids and time ─────────────────────────────────────────────────────────────

def _sid(v) -> Optional[str]:
    return None if v is None or v == "" else str(v)


def _space(fid) -> str:
    return f"ops:folder:{fid}"


def _sprint(sid) -> Optional[str]:
    return f"ops:sprint:{sid}" if sid else None


def _project(pid) -> Optional[str]:
    return f"ops:project:{pid}" if pid else None


def _num(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _ist_now() -> str:
    return dt.datetime.now(config.TZ).strftime("%Y-%m-%d %H:%M:%S")


def _ist_today() -> str:
    return dt.datetime.now(config.TZ).strftime("%Y-%m-%d")


def _shift(day: str, n: int) -> str:
    return (dt.date.fromisoformat(day) + dt.timedelta(days=n)).isoformat()


def _now_ms(now: str) -> int:
    t = dt.datetime.strptime(now, "%Y-%m-%d %H:%M:%S").replace(tzinfo=config.TZ)
    return oc.dt_ms(t)


def _iso_utc(ms: int) -> str:
    t = dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (ms % 1000)


def _day_ms(day, *, end: bool = False) -> Optional[int]:
    """A YYYY-MM-DD IST day boundary as epoch ms (Ops days are IST)."""
    try:
        d = dt.date.fromisoformat(str(day))
    except (TypeError, ValueError):
        return None
    t = dt.time(23, 59, 59, 999000) if end else dt.time(0, 0)
    return oc.dt_ms(dt.datetime.combine(d, t, tzinfo=config.TZ))


# ── clients ──────────────────────────────────────────────────────────────────

class Resolver:
    """Ops client / folder -> registry client id, by EXACT match only.

    The roster is the registry, through load_client_map() — never a list kept
    here. Identifiers are compared whole after registry.norm (case, accents,
    whitespace); an identifier two clients share resolves to neither."""

    def __init__(self, client_map: Optional[list] = None):
        if client_map is None:
            from modules.knowledge import clients as kc
            client_map = kc.load_client_map()
        self._ids = {c["client_id"] for c in client_map}
        idx: dict = {}
        for c in client_map:
            for ident in [c.get("name"), *(c.get("identifiers") or [])]:
                k = registry.norm(ident or "")
                if k:
                    idx.setdefault(k, set()).add(c["client_id"])
        self._idx = idx

    def by_name(self, name) -> Optional[str]:
        hits = self._idx.get(registry.norm(name or ""))
        return next(iter(hits)) if hits and len(hits) == 1 else None

    def client(self, ops_id, name=None) -> Optional[str]:
        """An Ops client: the same id in the registry, else its name, else its
        id read as words ('the-cradle-company' -> 'the cradle company')."""
        oid = (ops_id or "").strip()
        if oid and oid in self._ids:
            return oid
        return self.by_name(name) or (
            self.by_name(oid.replace("-", " ")) if oid else None)

    def folder(self, f: dict) -> tuple:
        """(client_id, how). The folder's linked Ops clients decide; a folder
        with none is matched by its own name."""
        linked = [c for c in (f.get("clients") or []) if isinstance(c, dict)]
        got = {self.client(c.get("id"), c.get("name")) for c in linked} - {None}
        if len(got) == 1:
            return next(iter(got)), "linked client"
        if len(got) > 1:
            return None, "ambiguous: linked clients resolve to " + ", ".join(
                sorted(got))
        cid = self.by_name(f.get("name"))
        if cid:
            return cid, "folder name"
        if linked:
            return None, "linked client not in the registry: " + ", ".join(
                str(c.get("id")) for c in linked)
        return None, "no linked client and the name is not in the registry"


# ── fetch: every read, before any write ──────────────────────────────────────

def _adds_up(rows: list, meta: dict) -> bool:
    """Do the rows read add up to what Ops says matched?"""
    total = meta.get("total")
    if total is None or _num(total) != len(rows):
        return False
    secs = sum(_num(r.get("seconds")) for r in rows)
    if meta.get("seconds") is not None:
        return _num(meta["seconds"]) == secs
    if meta.get("hours") is not None:
        try:
            return abs(float(meta["hours"]) - secs / 3600) < 0.006
        except (TypeError, ValueError):
            return False
    return True


def _read_entries(api, fid: str, lo: Optional[str]) -> tuple:
    """(entries, meta, verified). Retried once when the read does not add up
    — an entry logged mid-read shifts the pages under the reader."""
    rows, meta, ok = [], {}, False
    for _ in range(2):
        got, meta = api.time_entries(fid, frm=lo)
        uniq = {}
        for r in got:
            rid = _sid(r.get("id"))
            if rid:
                uniq[rid] = r
        rows = list(uniq.values())
        ok = _adds_up(rows, meta)
        if ok:
            break
    return rows, meta, ok


def _fetch_folder(api, f: dict, fid: str, *, lo, act_lo, full: bool) -> dict:
    entries, meta, verified = _read_entries(api, fid, lo)
    rec = {"id": fid, "folder": f, "entries": entries, "entries_meta": meta,
           "verified": verified, "detail": None, "tasks": {},
           "covered_sprints": [], "tasks_full": False, "activity": [],
           "sprint_check": None}
    cur = f.get("currentSprint") or {}
    if _sid(cur.get("id")):
        # straight after the entries, so the two reads see the same moment
        rec["sprint_check"] = {"sprint_id": str(cur["id"]),
                               "name": cur.get("name"),
                               "seconds": api.sprint_seconds(fid, cur["id"])}
    if not (full or _sid(cur.get("id")) or entries):
        return rec          # dormant: no sprint running, nothing in the window
    detail = api.folder(fid)
    rec["detail"] = detail
    sprints = sorted((s for s in detail.get("sprints") or []
                      if _sid(s.get("id"))),
                     key=lambda s: (s.get("startDay") or "", _num(s.get("id"))),
                     reverse=True)
    pick = sprints if full else sprints[:int(cfg("OPS_TASK_SPRINTS"))]
    tasks: dict = {}
    for s in pick:
        for t in api.tasks(fid, sprint_id=s["id"]):
            if _sid(t.get("id")):
                tasks[str(t["id"])] = t
        rec["covered_sprints"].append(str(s["id"]))
    if full:
        for p in detail.get("projects") or []:
            n = p.get("tasks")
            if not _sid(p.get("id")) or (n is not None and _num(n) == 0):
                continue
            for t in api.tasks(fid, project_id=p["id"]):
                if _sid(t.get("id")):
                    tasks.setdefault(str(t["id"]), t)
    for t in api.tasks(fid, waiting=True):
        if _sid(t.get("id")):
            tasks.setdefault(str(t["id"]), t)
    rec["tasks"] = tasks
    rec["tasks_full"] = full
    rec["activity"] = api.activity(fid, frm=act_lo)
    return rec


def _lookup_tasks(api, out: dict, known: dict, log) -> None:
    """get_task for (a) tasks an entry points at that no listing returned and
    the DB does not know, and (b) stored tasks that left a scope this run
    re-read — deleted, or only moved? Asking is the only way to tell, and a
    task wrongly marked gone drops out of the client's report."""
    cap = int(cfg("OPS_TASK_LOOKUPS"))
    listed = {tid for rec in out["folders"] for tid in rec["tasks"]}
    want = []
    for rec in out["folders"]:
        for e in rec["entries"]:
            tid = _sid(e.get("taskId"))
            if tid and tid not in listed and tid not in known:
                want.append((rec["id"], tid, "entry"))
        if rec["detail"] is None:
            continue
        covered = {_sprint(s) for s in rec["covered_sprints"]}
        space = _space(rec["id"])
        for tid, k in known.items():
            if k["space_id"] != space or tid in listed:
                continue
            if rec["tasks_full"] or k.get("list_id") in covered:
                want.append((rec["id"], tid, "vanished"))
    asked = set()
    for fid, tid, why in want:
        if tid in asked:
            continue
        asked.add(tid)
        if len(out["lookups"]) >= cap:
            out["lookups_skipped"] += 1
            continue
        try:
            t = api.task(tid)
        except oc.OpsAuthError:
            raise
        except oc.OpsReadError as exc:
            log(f"ops: task {tid} lookup failed: {exc}")
            out["lookups"][tid] = {"folder": fid, "why": why, "task": None,
                                   "error": str(exc)[:200]}
            continue
        out["lookups"][tid] = {"folder": fid, "why": why, "task": t,
                               "error": None}


def _incident_id(r: dict) -> str:
    a = r.get("automation") or {}
    ref = a.get("serviceRef") or f"{r.get('clientId')}:{a.get('scenarioId')}"
    return f"{ref}|{r.get('since')}"


def fetch(api, *, today: str, days: int, full: bool, activity_all: bool,
          known_tasks: dict, log=lambda m: None) -> dict:
    """Every read the run needs. Network only — no database."""
    lo = None if full else _shift(today, -(days - 1))
    act_lo = None if activity_all else _shift(
        today, -(int(cfg("OPS_ACTIVITY_DAYS")) - 1))
    out = {"today": today, "window_from": lo, "activity_from": act_lo,
           "full": full, "folders": [], "failed": {}, "lookups": {},
           "lookups_skipped": 0, "web": api.web_base}
    for f in api.folders():
        fid = _sid(f.get("id"))
        if not fid:
            continue
        try:
            out["folders"].append(_fetch_folder(api, f, fid, lo=lo,
                                                act_lo=act_lo, full=full))
        except oc.OpsAuthError:
            raise
        except oc.OpsReadError as exc:
            out["failed"][fid] = {"folder": f.get("name"),
                                  "error": str(exc)[:300]}
            log(f"ops: folder {f.get('name')!r} skipped: {exc}")
    _lookup_tasks(api, out, known_tasks, log)
    out["fleet"] = api.fleet("24h")
    rng = "30d" if full else cfg("OPS_INCIDENT_RANGE")
    open_rows, open_meta = api.incidents(rng, OPEN_STATES)
    res_rows, _ = api.incidents(rng, ("resolved",))
    total = open_meta.get("total")
    out["incidents"] = {
        "range": rng, "open": open_rows, "resolved": res_rows,
        # only a complete open list may close an incident by its absence
        "open_complete": total is not None and _num(total) == len(
            {_incident_id(r) for r in open_rows}),
        "figures": open_meta.get("figures") or {}}
    out["api_calls"] = api.calls
    return out


# ── store: one transaction ───────────────────────────────────────────────────

def _person_key(p: dict) -> str:
    """user_id for an entry. Email first: migrated entries carry people with
    no Ops account (id null, noAccount true — Abhijeet himself on Globaltize's
    history), and the same person must not split in two in the gaps report."""
    email = (p.get("email") or "").strip().lower()
    if email:
        return email
    if p.get("id"):
        return f"ops:{p['id']}"
    if p.get("name"):
        return f"name:{p['name']}"
    return "unknown"


def _label(t: dict) -> Optional[str]:
    code = (t.get("status") or "").strip()
    return t.get("statusLabel") or (code.replace("_", " ").capitalize()
                                    if code else None)


def _status_type(code: Optional[str]) -> Optional[str]:
    """The ClickUp status TYPE vocabulary the readers already speak:
    done -> 'done' (in config.HOURS_DONE_TYPES), to_do -> 'open', any other
    live status -> 'custom'."""
    if not code:
        return None
    return {"done": "done", "to_do": "open"}.get(code, "custom")


def _tags_json(tags) -> Optional[str]:
    """[{name, color}] — Ops' own tag colour names, as ClickUp's were kept."""
    out = [{"name": (t.get("name") or "").strip(), "color": t.get("color")}
           for t in (tags or []) if isinstance(t, dict)
           and (t.get("name") or "").strip()]
    return json.dumps(out) if out else None


def _task_info(t: dict) -> dict:
    proj = t.get("project") or {}
    return {"name": t.get("name"),
            "folder_id": _project(_sid(proj.get("id"))),
            "folder_name": proj.get("name"),
            "tags_json": _tags_json(t.get("tags")),
            "status": _label(t),
            "status_type": _status_type((t.get("status") or "").strip() or None)}


def _stored_task_info(conn, tid: Optional[str]) -> Optional[dict]:
    if not tid:
        return None
    r = conn.execute(
        "SELECT name, folder_id, folder_name, tags_json, status, status_type"
        " FROM hours_tasks WHERE id=?", (f"ops:{tid}",)).fetchone()
    return dict(r) if r else None


def _status_events(activity: list) -> dict:
    """{task id: (at_ms, status code)} — the LATEST activity line per task
    that set a status."""
    out: dict = {}
    for a in activity or []:
        if "status" not in (a.get("fields") or []):
            continue
        code = (a.get("detail") or {}).get("status")
        tid = _sid((a.get("task") or {}).get("id"))
        at = oc.ts_ms(a.get("at"))
        if not (tid and code and at is not None):
            continue
        if tid not in out or at > out[tid][0]:
            out[tid] = (at, code)
    return out


def _changed_ms(code, cur, ev, created, updated, now_ms) -> Optional[int]:
    """When the task entered its current status — see the module docstring."""
    if ev and ev[1] == code:
        return ev[0]
    if cur is not None and cur["status_code"] == code:
        return cur["status_changed_ms"]
    if cur is not None:
        return max(updated or 0, cur["updated_ms"] or 0) or now_ms
    if created is not None and updated is not None and \
            0 <= updated - created <= _MADE_IN_STATUS_MS:
        return created
    return None


def _upsert_task(conn, t: dict, *, fid: str, folder_name, client_id,
                 events: dict, sprint_days: dict, now: str, now_ms: int,
                 rep: dict) -> None:
    tid = str(t["id"])
    code = (t.get("status") or "").strip() or None
    created, updated = oc.ts_ms(t.get("createdAt")), oc.ts_ms(t.get("updatedAt"))
    cur = conn.execute(
        "SELECT status_code, status_changed_ms, updated_ms, gone_at"
        " FROM hours_tasks WHERE id=?", (f"ops:{tid}",)).fetchone()
    changed = _changed_ms(code, cur, events.get(tid), created, updated, now_ms)
    # a task carried across sprints sits in its LATEST one, as a ClickUp task
    # sat in the later list
    sprints = [s for s in (t.get("sprints") or []) if _sid(s.get("id"))]
    latest = max(sprints, key=lambda s: (sprint_days.get(str(s["id"])) or "",
                                         _num(s.get("id"))), default=None)
    info = _task_info(t)
    conn.execute(
        "INSERT INTO hours_tasks (id, name, status, status_type, space_id,"
        " space_name, folder_id, folder_name, list_id, list_name, client_id,"
        " assignees_json, created_ms, updated_ms, status_changed_ms, closed_ms,"
        " due_ms, url, first_seen_at, updated_at, tags_json, source,"
        " status_code) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(id) DO UPDATE SET name=excluded.name,"
        " status=excluded.status, status_type=excluded.status_type,"
        " space_id=excluded.space_id, space_name=excluded.space_name,"
        " folder_id=excluded.folder_id, folder_name=excluded.folder_name,"
        " list_id=excluded.list_id, list_name=excluded.list_name,"
        " client_id=excluded.client_id, assignees_json=excluded.assignees_json,"
        " created_ms=excluded.created_ms, updated_ms=excluded.updated_ms,"
        " status_changed_ms=excluded.status_changed_ms,"
        " closed_ms=excluded.closed_ms, due_ms=excluded.due_ms,"
        " url=excluded.url, tags_json=excluded.tags_json,"
        " source=excluded.source, status_code=excluded.status_code,"
        " gone_at=NULL, updated_at=excluded.updated_at",
        (f"ops:{tid}", t.get("name"), info["status"], info["status_type"],
         _space(fid), folder_name, info["folder_id"], info["folder_name"],
         _sprint(_sid((latest or {}).get("id"))), (latest or {}).get("name"),
         client_id,
         json.dumps([a.get("name") or a.get("email")
                     for a in (t.get("assignees") or [])
                     if isinstance(a, dict)]),
         created, updated, changed, changed if code == "done" else None,
         _day_ms(t.get("dueDay"), end=True) if t.get("dueDay") else None,
         t.get("url"), now, now, info["tags_json"], SOURCE, code))
    rep["tasks"]["read"] += 1
    if cur is None:
        rep["tasks"]["new"] += 1
    else:
        if cur["status_code"] != code:
            rep["tasks"]["status_changed"] += 1
        if cur["gone_at"]:
            rep["tasks"]["revived"] += 1


_ENTRY_COLS = ("id", "task_id", "task_name", "space_id", "space_name",
               "folder_id", "folder_name", "list_id", "list_name", "client_id",
               "user_id", "user_name", "duration_ms", "start_ms", "end_ms",
               "created_ms", "billable", "tags_json", "description", "source",
               "task_tags_json", "task_status", "task_status_type", "work_day",
               "billing", "medium", "source_updated_ms")


def _entry_row(e: dict, *, fid: str, folder_name, client_id,
               info: Optional[dict]) -> dict:
    person = e.get("person") or {}
    secs = _num(e.get("seconds"))
    start = oc.ts_ms(e.get("startedAt"))
    day = e.get("day")
    sprint = e.get("sprint") or {}
    sid = None if e.get("outsideAnySprint") else _sid(sprint.get("id"))
    billing = (e.get("billing") or "").strip() or None
    tags = [(t.get("name") if isinstance(t, dict) else str(t))
            for t in (e.get("tags") or [])]
    tags = [x for x in tags if x]
    if billing == "on_us" and "on_us" not in tags:
        tags.append("on_us")            # the "on us" mark migration 041 meant
    info = info or {}
    return {
        "id": f"ops:{e['id']}",
        "task_id": f"ops:{e['taskId']}" if _sid(e.get("taskId")) else None,
        "task_name": info.get("name"),
        "space_id": _space(fid), "space_name": folder_name,
        "folder_id": info.get("folder_id"), "folder_name": info.get("folder_name"),
        "list_id": _sprint(sid), "list_name": sprint.get("name") if sid else None,
        "client_id": client_id,
        "user_id": _person_key(person),
        "user_name": person.get("name") or person.get("email"),
        "duration_ms": secs * 1000,
        # NOT NULL column. Without a start the work day's first moment stands
        # in, and the run counts it (entries.no_start) rather than hiding it.
        "start_ms": start if start is not None else (_day_ms(day) or 0),
        "end_ms": start + secs * 1000 if start is not None else None,
        "created_ms": oc.ts_ms(e.get("createdAt")),
        "billable": 1 if billing == "billable" else 0,
        "tags_json": json.dumps(tags),
        "description": (e.get("note") or "").strip() or None,
        "source": SOURCE,
        "task_tags_json": info.get("tags_json"),
        "task_status": info.get("status"),
        "task_status_type": info.get("status_type"),
        "work_day": day,
        "billing": billing,
        "medium": e.get("medium"),
        "source_updated_ms": oc.ts_ms(e.get("updatedAt")),
    }


_ENTRY_SQL = (
    "INSERT INTO hours_entries (" + ", ".join(_ENTRY_COLS)
    + ", first_seen_at, updated_at) VALUES ("
    + ",".join("?" * (len(_ENTRY_COLS) + 2)) + ") ON CONFLICT(id) DO UPDATE SET "
    + ", ".join(f"{c}=excluded.{c}" for c in _ENTRY_COLS if c != "id")
    + ", gone_at=NULL, updated_at=excluded.updated_at")


def _store_periods(conn, rec: dict, *, client_id, now: str, rep: dict) -> dict:
    """hours_periods from the folder's sprints (and any sprint an entry names).
    Returns {sprint id: startDay} for choosing a task's latest sprint."""
    space = _space(rec["id"])
    sprints: dict = {}
    for s in (rec["detail"] or {}).get("sprints") or []:
        if _sid(s.get("id")):
            sprints[str(s["id"])] = s
    for e in rec["entries"]:
        s = e.get("sprint") or {}
        if _sid(s.get("id")):
            sprints.setdefault(str(s["id"]), s)
    for sid, s in sprints.items():
        ok = 1 if (s.get("startDay") and s.get("endDay")) else 0
        conn.execute(
            "INSERT INTO hours_periods (list_id, list_name, space_id, client_id,"
            " starts_on, ends_on, parse_ok, parse_note, updated_at, source, url,"
            " gone_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)"
            " ON CONFLICT(list_id) DO UPDATE SET list_name=excluded.list_name,"
            " space_id=excluded.space_id, client_id=excluded.client_id,"
            " starts_on=excluded.starts_on, ends_on=excluded.ends_on,"
            " parse_ok=excluded.parse_ok, parse_note=excluded.parse_note,"
            " updated_at=excluded.updated_at, source=excluded.source,"
            " url=COALESCE(excluded.url, hours_periods.url), gone_at=NULL",
            (_sprint(sid), s.get("name") or f"Sprint {sid}", space, client_id,
             s.get("startDay"), s.get("endDay"), ok,
             None if ok else "Ops gave no start or end day for this sprint",
             now, SOURCE, s.get("url")))
        rep["periods"]["upserted"] += 1
    if rec["detail"] is not None:
        live = {_sprint(sid) for sid in sprints}
        for r in conn.execute(
                "SELECT list_id FROM hours_periods WHERE source=? AND"
                " space_id=? AND gone_at IS NULL", (SOURCE, space)).fetchall():
            if r["list_id"] not in live:
                conn.execute(
                    "UPDATE hours_periods SET parse_ok=0, parse_note=?,"
                    " gone_at=?, updated_at=? WHERE list_id=?",
                    (f"no longer in Ops (deleted or merged) — noticed {now}",
                     now, now, r["list_id"]))
                rep["periods"]["gone"] += 1
    return {sid: s.get("startDay") for sid, s in sprints.items()}


def _top_error(faults: list) -> Optional[str]:
    """The fault worth one line: an error over Make's deactivation notice
    (which only repeats it), then the worst severity, then the latest."""
    fs = [f for f in faults or [] if isinstance(f, dict)
          and (f.get("errorName") or f.get("errorMessage"))]
    if not fs:
        return None
    fs.sort(key=lambda f: (f.get("kind") != "error",
                           _SEVERITY.get(f.get("severity"), 9),
                           -(oc.ts_ms(f.get("lastSeen")) or 0)))
    f = fs[0]
    text = " ".join(f"{f.get('errorName') or ''}: {f.get('errorMessage') or ''}"
                    .strip(": ").split())
    return text[:_TOP_ERROR_LEN] or None


def _acked(v) -> Optional[str]:
    if not v:
        return None
    if isinstance(v, dict):
        return v.get("name") or v.get("email") or json.dumps(v)
    return str(v)


def _store_incident(conn, r: dict, *, resolver, web: str, now: str,
                    rep: dict) -> str:
    iid = _incident_id(r)
    a = r.get("automation") or {}
    ops_cid = _sid(r.get("clientId"))
    cid = resolver.client(ops_cid, r.get("clientName"))
    resolved = r.get("state") == "resolved"
    cur = conn.execute("SELECT resolved_at FROM ops_incidents WHERE id=?",
                       (iid,)).fetchone()
    conn.execute(
        "INSERT INTO ops_incidents (id, client_id, ops_client_id, client_name,"
        " automation_name, scenario_id, service_ref, shared_with_client, state,"
        " severity, since, last_seen, resolved_at, closed_how, minutes,"
        " occurrences, acked_by, top_error, ops_url, first_seen_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(id) DO UPDATE SET client_id=excluded.client_id,"
        " ops_client_id=excluded.ops_client_id,"
        " client_name=excluded.client_name,"
        " automation_name=excluded.automation_name,"
        " scenario_id=excluded.scenario_id,"
        " shared_with_client=excluded.shared_with_client,"
        " state=excluded.state, severity=excluded.severity,"
        " last_seen=excluded.last_seen, resolved_at=excluded.resolved_at,"
        " closed_how=excluded.closed_how, minutes=excluded.minutes,"
        " occurrences=excluded.occurrences, acked_by=excluded.acked_by,"
        " top_error=excluded.top_error, ops_url=excluded.ops_url,"
        " updated_at=excluded.updated_at",
        (iid, cid, ops_cid, r.get("clientName"), a.get("name"),
         _sid(a.get("scenarioId")),
         a.get("serviceRef") or iid.rsplit("|", 1)[0],
         None if a.get("sharedWithClient") is None
         else (1 if a.get("sharedWithClient") else 0),
         r.get("state") or "unknown", r.get("severity"), r.get("since") or "",
         r.get("lastSeen"),
         (r.get("resolvedAt") or _iso_utc(_now_ms(now))) if resolved else None,
         r.get("closedHow") if resolved else None,
         r.get("minutes"), r.get("occurrences"), _acked(r.get("ackedBy")),
         _top_error(r.get("faults")),
         f"{web}/c/{ops_cid}" if ops_cid else None, now, now))
    inc = rep["incidents"]
    if cur is None:
        inc["new"] += 1
    elif resolved and cur["resolved_at"] is None:
        inc["resolved_by_ops"] += 1
    if cid is None and ops_cid and not resolved:
        rep["unresolved"]["incidents"].add(ops_cid)
    return iid


def store(conn, fetched: dict, now: str, *, resolver: Resolver) -> dict:
    """Write one complete read. Pure over (conn, fetched, now, resolver), so
    the tests drive it without a network."""
    now_ms = _now_ms(now)
    rep = {
        "entries": {"read": 0, "new": 0, "changed": 0, "revived": 0, "gone": 0,
                    "unknown_task": 0, "no_start": 0, "hours_read": 0.0},
        "tasks": {"read": 0, "new": 0, "status_changed": 0, "revived": 0,
                  "gone": 0},
        "periods": {"upserted": 0, "gone": 0},
        "incidents": {"open": 0, "new": 0, "resolved_by_ops": 0,
                      "resolved_by_sync": 0},
        "fleet": {"clients": 0},
        "short_reads": [], "reconcile": [], "per_folder": {},
        "unresolved": {"folders_with_hours": [], "folders_without_hours": 0,
                       "fleet": [], "incidents": set()},
    }
    seen, windows = set(), []
    for rec in fetched["folders"]:
        f, fid = rec["folder"], rec["id"]
        name = (rec["detail"] or f).get("name") or f.get("name")
        client_id, how = resolver.folder(rec["detail"] or f)
        sprint_days = _store_periods(conn, rec, client_id=client_id, now=now,
                                     rep=rep)

        # tasks first, so every entry below can carry its task's name and tags
        events = _status_events(rec["activity"])
        tasks = dict(rec["tasks"])
        mine = {tid: L for tid, L in fetched["lookups"].items()
                if L["folder"] == fid}
        for tid, L in mine.items():
            if L["task"] and not L["task"].get("deleted"):
                tasks.setdefault(tid, L["task"])
        info = {}
        for tid, t in tasks.items():
            _upsert_task(conn, t, fid=fid, folder_name=name,
                         client_id=client_id, events=events,
                         sprint_days=sprint_days, now=now, now_ms=now_ms,
                         rep=rep)
            info[tid] = _task_info(t)
        for tid, L in mine.items():
            if L["error"] or (L["task"] and not L["task"].get("deleted")):
                continue            # alive (upserted above) or unknown: untouched
            cur = conn.execute(
                "UPDATE hours_tasks SET gone_at=?, updated_at=? WHERE id=?"
                " AND gone_at IS NULL", (now, now, f"ops:{tid}"))
            rep["tasks"]["gone"] += cur.rowcount or 0

        stats = {"client": client_id, "how": how, "entries": 0, "hours": 0.0,
                 "verified": rec["verified"], "new": 0, "changed": 0,
                 "gone": 0, "tasks": len(tasks)}
        for e in rec["entries"]:
            tid = _sid(e.get("taskId"))
            ti = info.get(tid) or _stored_task_info(conn, tid)
            if tid and ti is None:
                rep["entries"]["unknown_task"] += 1
            row = _entry_row(e, fid=fid, folder_name=name, client_id=client_id,
                             info=ti)
            if oc.ts_ms(e.get("startedAt")) is None:
                rep["entries"]["no_start"] += 1
            cur = conn.execute(
                "SELECT duration_ms, start_ms, work_day, gone_at FROM"
                " hours_entries WHERE id=?", (row["id"],)).fetchone()
            conn.execute(_ENTRY_SQL, tuple(row[c] for c in _ENTRY_COLS)
                         + (now, now))
            seen.add(row["id"])
            stats["entries"] += 1
            stats["hours"] += row["duration_ms"] / MS_H
            if cur is None:
                stats["new"] += 1
            else:
                if (cur["duration_ms"], cur["start_ms"], cur["work_day"]) != (
                        row["duration_ms"], row["start_ms"], row["work_day"]):
                    stats["changed"] += 1
                if cur["gone_at"]:
                    rep["entries"]["revived"] += 1
        for k in ("new", "changed"):
            rep["entries"][k] += stats[k]
        rep["entries"]["read"] += stats["entries"]
        rep["entries"]["hours_read"] += stats["hours"]

        lo = fetched["window_from"]
        held = conn.execute(
            "SELECT COUNT(*) FROM hours_entries WHERE source=? AND space_id=?"
            " AND gone_at IS NULL" + (" AND work_day >= ?" if lo else ""),
            (SOURCE, _space(fid)) + ((lo,) if lo else ())).fetchone()[0]
        if not rec["verified"]:
            m = rec["entries_meta"] or {}
            rep["short_reads"].append({
                "folder": name, "read": len(rec["entries"]),
                "ops_total": m.get("total"), "ops_seconds": m.get("seconds"),
                "why": "the rows read do not add up to Ops' own totals"})
        elif not rec["entries"] and held:
            rep["short_reads"].append({
                "folder": name, "read": 0, "held": held,
                "why": "came back empty while holding live entries — nothing"
                       " marked gone"})
        else:
            windows.append((fid, lo, stats))

        if client_id is None:
            if rec["entries"]:
                rep["unresolved"]["folders_with_hours"].append(
                    {"folder": name, "entries": stats["entries"],
                     "hours": round(stats["hours"], 2), "why": how})
            else:
                rep["unresolved"]["folders_without_hours"] += 1
        if rec["entries"] or rec["detail"] is not None:
            stats["hours"] = round(stats["hours"], 2)
            rep["per_folder"][name] = stats

    # gone AFTER every folder is written: an entry that moved folders is
    # seen under its new one before the old one's window is closed
    for fid, lo, stats in windows:
        rows = conn.execute(
            "SELECT id FROM hours_entries WHERE source=? AND space_id=? AND"
            " gone_at IS NULL" + (" AND work_day >= ?" if lo else ""),
            (SOURCE, _space(fid)) + ((lo,) if lo else ())).fetchall()
        for r in rows:
            if r["id"] not in seen:
                conn.execute("UPDATE hours_entries SET gone_at=?, updated_at=?"
                             " WHERE id=?", (now, now, r["id"]))
                stats["gone"] += 1
                rep["entries"]["gone"] += 1

    # does what we now hold for each running sprint equal Ops' own total?
    for rec in fetched["folders"]:
        chk = rec.get("sprint_check")
        if not chk or chk.get("seconds") is None:
            continue
        ours = conn.execute(
            "SELECT COALESCE(SUM(duration_ms),0) FROM hours_entries WHERE"
            " source=? AND list_id=? AND gone_at IS NULL",
            (SOURCE, _sprint(chk["sprint_id"]))).fetchone()[0]
        rep["reconcile"].append({
            "folder": (rec["detail"] or rec["folder"]).get("name"),
            "sprint": chk.get("name"),
            "ops_hours": round(chk["seconds"] / 3600, 2),
            "ours_hours": round(ours / MS_H, 2),
            "ok": ours == chk["seconds"] * 1000})

    # fleet: one row per client per IST day, the day's last read wins
    fl = fetched.get("fleet") or {}
    ops_synced = (fl.get("sync") or {}).get("lastSyncAt")
    for c in fl.get("clients") or []:
        oid = _sid(c.get("id"))
        if not oid:
            continue
        cid = resolver.client(oid, c.get("name"))
        if cid is None:
            rep["unresolved"]["fleet"].append(oid)
        conn.execute(
            "INSERT INTO ops_fleet (day, ops_client_id, client_id, client_name,"
            " automations, runs, failed_runs, needs_attention, uptime,"
            " quota_pct, projected_pct, risk, status, plan, range_label,"
            " ops_synced_at, synced_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(day, ops_client_id) DO UPDATE SET"
            " client_id=excluded.client_id, client_name=excluded.client_name,"
            " automations=excluded.automations, runs=excluded.runs,"
            " failed_runs=excluded.failed_runs,"
            " needs_attention=excluded.needs_attention,"
            " uptime=excluded.uptime, quota_pct=excluded.quota_pct,"
            " projected_pct=excluded.projected_pct, risk=excluded.risk,"
            " status=excluded.status, plan=excluded.plan,"
            " range_label=excluded.range_label,"
            " ops_synced_at=excluded.ops_synced_at,"
            " synced_at=excluded.synced_at",
            (fetched["today"], oid, cid, c.get("name"), c.get("automations"),
             c.get("runs"), c.get("failedRuns"), c.get("needsAttention"),
             c.get("uptime"), c.get("quotaPct"), c.get("projectedPct"),
             c.get("risk"), c.get("status"), c.get("plan"),
             fl.get("range") or "24h", ops_synced, now))
        rep["fleet"]["clients"] += 1

    # incidents: resolved first (Ops' resolvedAt wins), then what is open
    inc = fetched.get("incidents") or {}
    web = fetched.get("web") or ""
    for r in inc.get("resolved") or []:
        _store_incident(conn, {**r, "state": "resolved"}, resolver=resolver,
                        web=web, now=now, rep=rep)
    still_open = set()
    for r in inc.get("open") or []:
        still_open.add(_store_incident(conn, r, resolver=resolver, web=web,
                                       now=now, rep=rep))
    rep["incidents"]["open"] = len(still_open)
    if inc.get("open_complete"):
        for r in conn.execute("SELECT id FROM ops_incidents WHERE"
                              " resolved_at IS NULL").fetchall():
            if r["id"] not in still_open:
                conn.execute(
                    "UPDATE ops_incidents SET state='resolved', resolved_at=?,"
                    " closed_how=?, updated_at=? WHERE id=?",
                    (_iso_utc(now_ms), "left Ops' open list without a"
                     " resolution time; resolved_at is when the sync saw it"
                     " go", now, r["id"]))
                rep["incidents"]["resolved_by_sync"] += 1

    lo7 = _shift(fetched["today"], -6)
    rep["hours_7d"] = {
        (r["client_id"] or "(unattributed)"): round((r["ms"] or 0) / MS_H, 2)
        for r in conn.execute(
            "SELECT client_id, SUM(duration_ms) ms FROM hours_entries WHERE"
            " source=? AND gone_at IS NULL AND work_day BETWEEN ? AND ?"
            " GROUP BY client_id", (SOURCE, lo7, fetched["today"]))}
    rep["entries"]["hours_read"] = round(rep["entries"]["hours_read"], 2)
    rep["unresolved"]["incidents"] = sorted(rep["unresolved"]["incidents"])
    u = rep["unresolved"]
    rep["unresolved_count"] = (len(u["folders_with_hours"]) + len(u["fleet"])
                               + len(u["incidents"]))
    return rep


# ── the run ──────────────────────────────────────────────────────────────────

class SchemaMissing(RuntimeError):
    """The database has not had migration 050 applied."""


def _require_schema(conn, db_path) -> None:
    if not conn.execute("PRAGMA table_info(ops_incidents)").fetchall():
        where = (f"core/migrations/staged/{MIGRATION}.sql"
                 if STAGED_MIGRATION.exists()
                 else f"core/migrations/{MIGRATION}.sql")
        raise SchemaMissing(
            f"migration {MIGRATION} is not applied to {db_path or config.DB_PATH}"
            f" — it is at {where}; move it into core/migrations/ (if staged)"
            f" and run PYTHONPATH=. python3 -m core.db")


def ensure_schema(db_path) -> None:
    """Migrate a SCRATCH or TEST database, including 050 while it is staged.
    Never pointed at the live database: releasing 050 there is a deliberate
    move plus `python3 -m core.db`, not a side effect of a sync."""
    db.migrate(db_path)
    with db.connect(db_path) as conn:
        if MIGRATION in db.applied_migrations(conn):
            return
        if not STAGED_MIGRATION.exists():
            raise SchemaMissing(f"migration {MIGRATION} is neither in"
                                f" core/migrations/ nor staged")
        conn.executescript(STAGED_MIGRATION.read_text())
        conn.execute("INSERT INTO schema_migrations (version) VALUES (?)",
                     (MIGRATION,))


def _known_tasks(conn) -> dict:
    return {r["id"][len("ops:"):]: dict(r) for r in conn.execute(
        "SELECT id, space_id, list_id, folder_id, status_code FROM hours_tasks"
        " WHERE source=? AND gone_at IS NULL", (SOURCE,))}


def _cursor(conn, name: str) -> Optional[str]:
    r = conn.execute("SELECT value FROM sync_cursors WHERE name=?",
                     (name,)).fetchone()
    return r["value"] if r else None


def _set_cursor(conn, name: str, value: str) -> None:
    conn.execute("INSERT INTO sync_cursors (name, value, updated_at)"
                 " VALUES (?,?,datetime('now')) ON CONFLICT(name) DO UPDATE"
                 " SET value=excluded.value, updated_at=excluded.updated_at",
                 (name, value))


def _full_due(last_full: Optional[str], now: str) -> bool:
    if not last_full:
        return True
    try:
        gap = (dt.datetime.strptime(now, "%Y-%m-%d %H:%M:%S")
               - dt.datetime.strptime(last_full, "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return True
    return gap >= dt.timedelta(hours=float(cfg("OPS_FULL_EVERY_HOURS")))


def _run(api, db_path, *, full: bool, days: Optional[int], resolver,
         today: Optional[str], now: Optional[str], auto_full: bool,
         log) -> tuple:
    """Shared by the real run and the dry run: decide the read, fetch, store.
    Returns (report, fetched, mode, who)."""
    with db.connect(db_path) as conn:
        _require_schema(conn, db_path)  # local and free: before the network
    me = api.me()                       # first call: a wrong key fails here
    who = (me.get("user") or {}).get("email") or me.get("email")
    today = today or _ist_today()
    now = now or _ist_now()
    days = int(days or cfg("OPS_SYNC_WINDOW_DAYS"))
    if days < 1:
        raise ValueError("days must be at least 1")
    with db.connect(db_path) as conn:
        known = _known_tasks(conn)
        last_full = _cursor(conn, FULL_CURSOR)
    if full:
        mode = "full (--full)"
    elif last_full is None and auto_full:
        mode = "full (first run)"
    elif auto_full and _full_due(last_full, now):
        mode = "full (daily)"
    else:
        mode = "window"
    full_read = mode != "window"
    activity_all = mode in ("full (--full)", "full (first run)")
    fetched = fetch(api, today=today, days=days, full=full_read,
                    activity_all=activity_all, known_tasks=known, log=log)
    resolver = resolver or Resolver()
    with db.connect(db_path) as conn:
        rep = store(conn, fetched, now, resolver=resolver)
        if full_read and not fetched["failed"]:
            _set_cursor(conn, FULL_CURSOR, now)
            rep["clickup_archived"] = archive_clickup(conn, now)
    return rep, fetched, mode, who


ARCHIVE_CURSOR = "ops_clickup_archived_at"


def archive_clickup(conn, now: str) -> dict:
    """THE CUTOVER, done once, by the first clean FULL read (2026-12-04).

    Jay migrated ClickUp's whole history into Ops on 3 Dec, so once Ops rows
    are here every ClickUp row is a DUPLICATE of an Ops one. Every hours reader
    already reads `gone_at IS NULL`; marking the ClickUp archive gone (one
    timestamp, kept in sync_cursors) switches every reader — Reports, the
    weekly client report, Clients, Home — to Ops at once, with no reader edit
    and no double count. Nothing is deleted. Undo: clear gone_at where it
    equals the recorded timestamp on rows whose source is not 'ops'
    (`unarchive_clickup`). The ClickUp sync itself is retired by
    config.HOURS_SOURCE = 'ops', so it cannot bring the rows back."""
    if _cursor(conn, ARCHIVE_CURSOR):
        return {"already": _cursor(conn, ARCHIVE_CURSOR)}
    if not conn.execute("SELECT 1 FROM hours_entries WHERE source='ops' AND gone_at IS NULL LIMIT 1").fetchone():
        return {"skipped": "no Ops entries yet"}
    out = {}
    for table in ("hours_entries", "hours_tasks", "hours_periods"):
        cur = conn.execute(f"UPDATE {table} SET gone_at=? WHERE COALESCE(source,'') != 'ops'"
                           f" AND gone_at IS NULL", (now,))
        out[table] = cur.rowcount or 0
    _set_cursor(conn, ARCHIVE_CURSOR, now)
    out["at"] = now
    return out


def unarchive_clickup(conn) -> dict:
    at = _cursor(conn, ARCHIVE_CURSOR)
    if not at:
        return {"nothing": True}
    out = {}
    for table in ("hours_entries", "hours_tasks", "hours_periods"):
        cur = conn.execute(f"UPDATE {table} SET gone_at=NULL WHERE COALESCE(source,'') != 'ops'"
                           f" AND gone_at=?", (at,))
        out[table] = cur.rowcount or 0
    conn.execute("DELETE FROM sync_cursors WHERE name=?", (ARCHIVE_CURSOR,))
    return out


def _metrics(rep: dict, fetched: dict, mode: str, who, now: str,
             api_calls: int) -> dict:
    return {
        "mode": mode, "as_of": now, "who": who,
        "window_from": fetched["window_from"],
        "activity_from": fetched["activity_from"],
        "folders": {"read": len(fetched["folders"]),
                    "active": sum(1 for r in fetched["folders"]
                                  if r["detail"] is not None),
                    "failed": fetched["failed"]},
        "entries": rep["entries"], "tasks": rep["tasks"],
        "periods": rep["periods"], "fleet": rep["fleet"],
        "incidents": rep["incidents"],
        "task_lookups": {"asked": len(fetched["lookups"]),
                         "over_cap": fetched["lookups_skipped"]},
        "short_reads": rep["short_reads"], "reconcile": rep["reconcile"],
        "unresolved": rep["unresolved"],
        "unresolved_count": rep["unresolved_count"],
        "hours_7d": rep["hours_7d"], "per_folder": rep["per_folder"],
        "api_calls": api_calls,
    }


def sync(ctx, *, full: bool = False, days: Optional[int] = None, _api=None,
         _resolver=None, _today: Optional[str] = None,
         _now: Optional[str] = None, _auto_full: bool = True) -> dict:
    api = _api if _api is not None else oc.OpsClient()
    now = _now or _ist_now()
    rep, fetched, mode, who = _run(api, ctx.db_path, full=full, days=days,
                                   resolver=_resolver, today=_today, now=now,
                                   auto_full=_auto_full, log=ctx.log)
    if fetched["failed"]:
        ctx.anomaly(FOLDER_FAILED, "warn", {
            "folders": fetched["failed"],
            "what_it_means": "these folders were not read this run; their"
                             " hours, tasks and sprints are as of the last run"
                             " that read them, and nothing in them was marked"
                             " gone"})
    if rep["short_reads"]:
        ctx.anomaly(SHORT_READ, "warn", {
            "folders": rep["short_reads"],
            "what_it_means": "a window read did not add up to Ops' own count or"
                             " seconds (or came back empty), so it was kept but"
                             " nothing was marked gone from it. Usually time"
                             " logged mid-read; if it repeats, compare the"
                             " folder in Ops with `bin/ops-sync --dry-run`."})
    bad = [r for r in rep["reconcile"] if not r["ok"]]
    if bad:
        ctx.anomaly(RECONCILE_MISMATCH, "warn", {
            "sprints": bad,
            "what_it_means": "the hours stored for a running sprint differ from"
                             " Ops' own total for it. Hours the cockpit shows"
                             " for that sprint are not Ops' number until a"
                             " clean run."})
    m = _metrics(rep, fetched, mode, who, now, api.calls)
    ctx.log("ops sync: " + json.dumps({k: m[k] for k in (
        "mode", "entries", "tasks", "incidents", "unresolved_count",
        "api_calls")}, default=str))
    return m


# ── dry run: read Ops, write nothing ─────────────────────────────────────────

_SEED = (("hours_entries", "source=?", (SOURCE,)),
         ("hours_tasks", "source=?", (SOURCE,)),
         ("hours_periods", "source=?", (SOURCE,)),
         ("ops_incidents", "1=1", ()),
         ("ops_fleet", "1=1", ()),
         ("sync_cursors", "name=?", (FULL_CURSOR,)))


def _open_read_only(path: Path) -> sqlite3.Connection:
    """The real database, opened so it cannot be written. mode=ro first; a WAL
    database whose -shm file does not exist yet cannot be opened that way, so
    the fallback is an ordinary connection with query_only on, which refuses
    every statement that would change a row."""
    uri = "file:" + urllib.parse.quote(str(path)) + "?mode=ro"
    c = None
    try:
        c = sqlite3.connect(uri, uri=True, timeout=10)
        c.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
    except sqlite3.OperationalError:
        if c is not None:
            c.close()
        c = sqlite3.connect(str(path), timeout=10)
        c.execute("PRAGMA query_only=ON")
    c.row_factory = sqlite3.Row
    return c


def _seed_from(real: Path, scratch: Path) -> dict:
    """Copy the Ops rows the real database holds into the scratch copy. The
    real one is opened read-only: it cannot be written, even by mistake. Works
    before migration 050 is applied — there is just nothing to copy yet."""
    if not real.exists():
        return {"note": f"{real} does not exist — nothing to compare against"}
    out = {}
    src = _open_read_only(real)
    try:
        with db.connect(scratch) as dst:
            for table, where, params in _SEED:
                have = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
                if not have:
                    out[table] = "absent (migration 050 not applied)"
                    continue
                if where.startswith("source") and "source" not in have:
                    out[table] = "no source column (migration 050 not applied)"
                    continue
                want = {r[1] for r in dst.execute(f"PRAGMA table_info({table})")}
                cols = [c for c in have if c in want]
                rows = src.execute(f"SELECT {', '.join(cols)} FROM {table}"
                                   f" WHERE {where}", params).fetchall()
                if rows:
                    dst.executemany(
                        f"INSERT OR REPLACE INTO {table} ({', '.join(cols)})"
                        f" VALUES ({','.join('?' * len(cols))})",
                        [tuple(r) for r in rows])
                out[table] = len(rows)
    finally:
        src.close()
    return out


def dry_run(*, full: bool = False, days: Optional[int] = None,
            db_path: Optional[Path] = None, _api=None, _resolver=None,
            _today: Optional[str] = None, _now: Optional[str] = None,
            _auto_full: bool = True) -> dict:
    """Everything a real run would read and write, reported — written into a
    throwaway copy seeded with the Ops rows the real database already holds,
    so 'new / changed / gone' are exactly what the real run would do. No runs
    row, no anomaly, no write to the real database."""
    api = _api if _api is not None else oc.OpsClient()
    real = Path(db_path or config.DB_PATH)
    tmp = Path(tempfile.mkdtemp(prefix="ops-dry-"))
    try:
        scratch = tmp / "scratch.db"
        ensure_schema(scratch)
        seeded = _seed_from(real, scratch)
        now = _now or _ist_now()
        rep, fetched, mode, who = _run(api, scratch, full=full, days=days,
                                       resolver=_resolver, today=_today,
                                       now=now, auto_full=_auto_full,
                                       log=lambda m: None)
        return {"dry_run": True,
                "database": f"{real} opened read-only; writes went to a"
                            " scratch copy that is now deleted",
                "seeded_from_real": seeded,
                **_metrics(rep, fetched, mode, who, now, api.calls)}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="ops-sync", description="Read Ops (ops.etherwise.io) into the"
        " cockpit database. Read-only on Ops.")
    ap.add_argument("--dry-run", action="store_true",
                    help="read Ops and report; the database is only read")
    ap.add_argument("--full", action="store_true",
                    help="every entry, task and sprint, and all task activity")
    ap.add_argument("--days", type=int,
                    help="window size in work days (default"
                         " config OPS_SYNC_WINDOW_DAYS)")
    args = ap.parse_args(argv)
    if args.days is not None and args.days < 1:
        ap.error("--days must be at least 1")
    try:
        if args.dry_run:
            out = dry_run(full=args.full, days=args.days)
            print(json.dumps(out, indent=1, default=str))
            return 0
        res = runner.run_task(
            TASK_NAME, lambda ctx: sync(ctx, full=args.full, days=args.days),
            module="ops")
    except (oc.OpsReadError, SchemaMissing, runner.MigrationsPending) as exc:
        print(f"ops-sync: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"status": res.status, "metrics": res.metrics},
                     default=str))
    return 0 if res.status in ("completed", "skipped_empty") else 1


if __name__ == "__main__":
    raise SystemExit(main())
