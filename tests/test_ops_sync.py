"""Ops sync — ops.etherwise.io into the cockpit DB, read-only (2026-12-04).

Fixtures (tests/fixtures/ops/) are real Ops answers captured 2026-12-04 through
the Ops MCP read tools, which map one-to-one onto GET /api/v1/..., trimmed to a
few rows; no field was removed from a row that was kept. me.json drops the
MCP's tool listing, and long Make error texts are shortened. Rows worth knowing:

  time_24 4114   day 2026-11-23, started 00:15 IST on the 24th — the work day
                 is not the calendar day of the start
  time_24 7496   billing on_us
  time_24 4880   migrated from ClickUp on 2026-12-03 (medium api, loggedBy Jay)
  time_23 3083   a person with no Ops account (id null, noAccount true)
  time_23 3086   outsideAnySprint — Globaltize before its sprints began
  task_4261      migrated: createdAt January, updatedAt = the migration
  tasks_24 3418  made already done (updatedAt 34 ms after createdAt)

What these pin:
  * GET only, refused in code before the network;
  * pagination walks nextOffset, and a read that does not add up to Ops' own
    totals marks nothing gone;
  * an entry keeps its WORK DAY, billing and sprint (or none);
  * a re-run changes nothing; a vanished entry is marked gone, never deleted;
  * clients resolve exactly through the registry (Ops 'globaltize' is the
    registry's 'globatize'); what does not resolve is NULL and reported;
  * an incident closes when Ops closes it, or — saying so — when it leaves
    the open list;
  * the fleet is one row per client per day;
  * a missing key file is one line and exit 2, never a traceback.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import plistlib
import re
import shutil
import sqlite3
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

from core import config, db, registry
from modules.hours import eow
from modules.knowledge import clients as kc
from modules.ops import client as oc
from modules.ops import sync as S

ROOT = Path(__file__).resolve().parents[1]
FIX = Path(__file__).resolve().parent / "fixtures" / "ops"
KEY = "ops_test_key_7Hq2"
TODAY = "2026-12-04"

REG = """\
clients:
  -
    id: globatize
    name: Globaltize LLC
    aliases:
      - Globaltize
      - Globatize
  -
    id: hermon
    name: Hermon
  -
    id: diskover-data
    name: Diskover Data
    aliases:
      - Discover Data
  -
    id: the-cradle-company
    name: The Cradle Company
    aliases:
      - TCC
"""


def load(name):
    return json.loads((FIX / name).read_text())


def client_map(text=REG):
    """The roster exactly as the sync gets it: registry -> load_client_map()."""
    with mock.patch.object(registry, "load",
                           return_value=registry.loads_registry(text)):
        return kc.load_client_map()


def ist_day(ms):
    return dt.datetime.fromtimestamp(ms / 1000, config.TZ).strftime("%Y-%m-%d")


class FakeOps:
    """An in-memory Ops serving the captured fixtures the way the API serves
    them: limit/offset/nextOffset paging and meta totals over everything that
    matched."""

    def __init__(self):
        self.me = load("me.json")
        self.folders = load("folders.json")["data"]
        self.detail = {f: load(f"folder_{f}.json")["data"]
                       for f in ("23", "24", "27", "29")}
        self.entries = {"23": load("time_23.json")["data"],
                        "24": load("time_24.json")["data"],
                        "27": load("time_27.json")["data"], "29": []}
        self.tasks = {"23": load("tasks_23.json")["data"],
                      "24": load("tasks_24.json")["data"], "27": [], "29": []}
        self.activity = {"24": load("activity_24.json")["data"]}
        self.task_by_id = {"4261": load("task_4261.json")["data"],
                           "5263": load("task_5263.json")["data"]}
        self.fleet = load("fleet_24h.json")["data"]
        self.open = load("incidents_open.json")["data"]
        self.resolved = load("incidents_resolved.json")["data"]
        self.urls, self.headers = [], None
        self.forced = {}              # path -> status code
        self.total_skew = {}          # folder -> added to meta.total
        self.open_total_skew = 0
        self.sprint_seconds_skew = 0

    @staticmethod
    def _ok(env):
        return 200, {}, json.dumps(env).encode()

    def _page(self, rows, one, meta=None):
        limit, offset = int(one("limit") or 50), int(one("offset") or 0)
        nxt = offset + limit if offset + limit < len(rows) else None
        m = {"total": len(rows), "limit": limit, "offset": offset,
             "nextOffset": nxt}
        m.update(meta or {})
        return self._ok({"data": rows[offset:offset + limit], "meta": m})

    def __call__(self, url, headers, timeout):
        self.urls.append(url)
        self.headers = headers
        u = urllib.parse.urlsplit(url)
        path = u.path.split("/api/v1", 1)[1]
        q = urllib.parse.parse_qs(u.query)

        def one(k):
            return (q.get(k) or [None])[0]

        if path in self.forced:
            return self.forced[path], {}, b'{"error": "forced"}'
        if path == "/me":
            return self._ok(self.me)
        if path == "/work/folders":
            return self._ok({"data": self.folders})
        m = re.match(r"^/work/folders/(\w+)(?:/(\w+))?$", path)
        if m:
            fid, sub = m.groups()
            if sub is None:
                return self._ok({"data": self.detail[fid]})
            if sub == "time":
                rows = sorted(self.entries.get(fid, []),
                              key=lambda e: (e["day"], e.get("startedAt") or ""))
                if one("from"):
                    rows = [e for e in rows if e["day"] >= one("from")]
                if one("to"):
                    rows = [e for e in rows if e["day"] <= one("to")]
                if one("sprintId"):
                    rows = [e for e in rows
                            if (e.get("sprint") or {}).get("id") == one("sprintId")]
                secs = sum(e["seconds"] for e in rows)
                if one("sprintId"):
                    secs += self.sprint_seconds_skew
                return self._page(rows, one, {
                    "total": len(rows) + self.total_skew.get(fid, 0),
                    "seconds": secs, "hours": round(secs / 3600, 2)})
            if sub == "tasks":
                rows = self.tasks.get(fid, [])
                if one("sprintId"):
                    rows = [t for t in rows if any(
                        s["id"] == one("sprintId") for s in t.get("sprints") or [])]
                elif one("projectId"):
                    rows = [t for t in rows if
                            (t.get("project") or {}).get("id") == one("projectId")]
                else:           # waiting=true, or no filter: none in these fixtures
                    rows = []
                return self._page(rows, one)
            if sub == "activity":
                rows = self.activity.get(fid, [])
                if one("from"):
                    rows = [a for a in rows
                            if ist_day(oc.ts_ms(a["at"])) >= one("from")]
                return self._page(rows, one)
        m = re.match(r"^/work/tasks/(\w+)$", path)
        if m:
            t = self.task_by_id.get(m.group(1))
            if t is None:
                return 404, {}, b'{"error": "No task with that id."}'
            return self._ok({"data": t})
        if path == "/fleet":
            return self._ok({"data": self.fleet})
        if path == "/incidents":
            st = q.get("status") or []
            if st == ["resolved"]:
                rows, total = self.resolved, len(self.resolved)
            else:
                rows = [r for r in self.open if r["state"] in st]
                total = len(rows) + self.open_total_skew
            return self._page(rows, one, {"total": total, "figures": {}})
        return 404, {}, b"{}"


class Ctx:
    def __init__(self, db_path):
        self.db_path = db_path
        self.logs, self.anomalies = [], []

    def log(self, m):
        self.logs.append(m)

    def anomaly(self, kind, severity, detail):
        self.anomalies.append((kind, severity, detail))


def api(fake, **kw):
    return oc.OpsClient(key=KEY, transport=fake, sleep=lambda s: None,
                        min_interval=0, **kw)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ops-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db_path = self.tmp / "v3.db"
        S.ensure_schema(self.db_path)          # 050 included, staged or not
        self.resolver = S.Resolver(client_map())
        self.fake = FakeOps()

    def run_sync(self, *, full=False, auto_full=False, today=TODAY, now=None,
                 days=None):
        ctx = Ctx(self.db_path)
        m = S.sync(ctx, full=full, days=days, _api=api(self.fake),
                   _resolver=self.resolver, _today=today,
                   _now=now or f"{today} 12:00:00", _auto_full=auto_full)
        return m, ctx

    def row(self, table, key, value):
        with db.connect(self.db_path) as c:
            r = c.execute(f"SELECT * FROM {table} WHERE {key}=?",
                          (value,)).fetchone()
        return dict(r) if r else None

    def count(self, sql, params=()):
        with db.connect(self.db_path) as c:
            return c.execute(sql, params).fetchone()[0]


# ── read-only, in code ───────────────────────────────────────────────────────

class ReadOnlyIsEnforcedInCode(unittest.TestCase):
    def test_a_write_is_refused_before_the_network(self):
        """The key is an admin key that could delete time entries. The
        refusal is in code, so a future edit cannot quietly add a write."""
        calls = []
        c = api(lambda *a: calls.append(a) or (200, {}, b"{}"))
        for verb in ("POST", "PATCH", "PUT", "DELETE"):
            with self.assertRaises(oc.OpsReadError) as e:
                c._request(verb, "/work/time/4616")
            self.assertIn("read-only", str(e.exception))
        self.assertEqual(calls, [], "a refused method reached the transport")

    def test_no_write_verb_anywhere_in_the_package(self):
        for name in ("client.py", "sync.py", "__init__.py"):
            src = (ROOT / "modules" / "ops" / name).read_text()
            code = re.sub(r'"""[\s\S]*?"""', "", src)  # docstrings may SAY them
            for verb in ('"POST"', '"PATCH"', '"PUT"', '"DELETE"', "'POST'",
                         "'PATCH'", "'PUT'", "'DELETE'"):
                self.assertNotIn(verb, code, f"{name}: {verb}")
        client_src = (ROOT / "modules" / "ops" / "client.py").read_text()
        self.assertEqual(client_src.count("urlopen("), 1)
        self.assertIn('method="GET"', client_src)

    def test_an_id_can_never_become_a_path(self):
        c = api(lambda *a: (200, {}, b"{}"))
        with self.assertRaises(oc.OpsReadError):
            c.folder("24/../../users")


# ── transport: paging, backoff, the key ──────────────────────────────────────

class Transport(unittest.TestCase):
    def test_paging_walks_next_offset_to_the_end(self):
        fake = FakeOps()
        rows, meta = api(fake).paged("/work/folders/24/time", page=2)
        self.assertEqual(len(rows), 6)
        self.assertEqual(len({r["id"] for r in rows}), 6)
        offsets = [urllib.parse.parse_qs(urllib.parse.urlsplit(u).query)
                   ["offset"][0] for u in fake.urls]
        self.assertEqual(offsets, ["0", "2", "4"])
        self.assertIsNone(meta["nextOffset"])

    def test_paging_that_does_not_advance_is_an_error_not_a_loop(self):
        body = json.dumps({"data": [{"id": "1"}], "meta": {"nextOffset": 0}})
        c = api(lambda *a: (200, {}, body.encode()))
        with self.assertRaises(oc.OpsReadError):
            c.paged("/orgs", page=1)

    def test_429_waits_as_told_then_succeeds(self):
        answers = [(429, {"Retry-After": "3"}, b'{"error":"slow down"}'),
                   (200, {}, b'{"data": {"user": {"email": "x@y"}}}')]
        slept = []
        c = oc.OpsClient(key=KEY, transport=lambda *a: answers.pop(0),
                         sleep=slept.append, min_interval=0)
        self.assertEqual(c.me()["user"]["email"], "x@y")
        self.assertEqual(slept, [3.0])
        self.assertEqual(c.calls, 2)

    def test_the_key_is_never_in_an_error(self):
        body = f'{{"error": "bad header Bearer {KEY}"}}'.encode()
        c = api(lambda *a: (500, {}, body))
        with self.assertRaises(oc.OpsReadError) as e:
            c.me()
        self.assertNotIn(KEY, str(e.exception))
        self.assertIn("***", str(e.exception))

    def test_the_key_goes_in_the_one_configured_header(self):
        fake = FakeOps()
        api(fake).me()
        self.assertEqual(fake.headers.get("Authorization"), f"Bearer {KEY}")

    def test_both_timestamp_dialects_parse(self):
        self.assertEqual(oc.ts_ms("2026-11-26 22:09:56.04046+00"),
                         oc.ts_ms("2026-11-26T22:09:56.040460Z"))
        utc = oc.dt_ms(dt.datetime(2026, 11, 30, 6, 7, tzinfo=dt.timezone.utc))
        self.assertEqual(oc.ts_ms("2026-11-30T06:07:00.000Z"), utc)
        self.assertEqual(oc.ts_ms("2026-11-30 11:37:00+05:30"), utc)
        self.assertIsNone(oc.ts_ms(None))
        self.assertIsNone(oc.ts_ms("not a time"))


class TheKey(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ops-key-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.missing = self.tmp / "ops-api-key.txt"

    def test_a_missing_key_file_says_where_it_should_be(self):
        with self.assertRaises(oc.OpsKeyMissing) as e:
            oc.api_key(self.missing)
        self.assertIn(str(self.missing), str(e.exception))
        self.missing.write_text("   \n")
        with self.assertRaises(oc.OpsKeyMissing) as e:
            oc.api_key(self.missing)
        self.assertIn("empty", str(e.exception))

    def _main(self, argv):
        err = io.StringIO()
        with mock.patch.object(config, "OPS_API_KEY_FILE", self.missing,
                               create=True), \
                contextlib.redirect_stderr(err):
            code = S.main(argv)
        return code, err.getvalue()

    def test_dry_run_without_a_key_is_one_line_and_exit_2(self):
        code, err = self._main(["--dry-run"])
        self.assertEqual(code, 2)
        self.assertEqual(len(err.strip().splitlines()), 1, err)
        self.assertIn("no Ops API key on file", err)
        self.assertNotIn("Traceback", err)

    def test_a_scheduled_run_without_a_key_is_one_line_exit_2_and_a_failed_run(self):
        dbp = self.tmp / "v3.db"
        S.ensure_schema(dbp)
        with mock.patch.object(config, "DB_PATH", dbp), \
                mock.patch.object(config, "LOG_DIR", self.tmp / "logs"), \
                mock.patch.object(config, "LOCK_DIR", self.tmp / "locks"):
            code, err = self._main([])
        self.assertEqual(code, 2)
        self.assertEqual(len(err.strip().splitlines()), 1, err)
        with db.connect(dbp) as c:
            run = c.execute("SELECT status, error FROM runs WHERE task_name=?",
                            (S.TASK_NAME,)).fetchone()
        self.assertEqual(run["status"], "failed")
        self.assertIn("OpsKeyMissing", run["error"])

    def test_a_refused_key_stops_at_me_before_anything_else(self):
        tmp = Path(tempfile.mkdtemp(prefix="ops-auth-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        S.ensure_schema(tmp / "v3.db")
        fake = FakeOps()
        fake.forced["/me"] = 401
        with self.assertRaises(oc.OpsAuthError) as e:
            S.sync(Ctx(tmp / "v3.db"), _api=api(fake),
                   _resolver=S.Resolver(client_map()), _today=TODAY)
        self.assertIn("Authorization: Bearer <key>", str(e.exception))
        self.assertEqual(len(fake.urls), 1)
        self.assertNotIn(KEY, str(e.exception))


# ── entries ──────────────────────────────────────────────────────────────────

class EntriesKeepTheWorkDay(Base):
    def test_the_work_day_is_kept_and_is_not_the_starts_calendar_day(self):
        """4114 started 00:15 IST on the 24th and counts on the 23rd. The
        sprint is decided by Ops' day; start_ms keeps the true start."""
        self.run_sync()
        r = self.row("hours_entries", "id", "ops:4114")
        self.assertEqual(r["work_day"], "2026-11-23")
        self.assertEqual(ist_day(r["start_ms"]), "2026-11-24")
        self.assertEqual(r["list_id"], "ops:sprint:105")
        self.assertEqual(r["list_name"], "Hermon 26 (11/23 - 12/6)")
        self.assertEqual(r["end_ms"] - r["start_ms"], 1_800_000)

    def test_entry_mapping(self):
        self.run_sync()
        r = self.row("hours_entries", "id", "ops:4114")
        self.assertEqual((r["source"], r["space_id"], r["space_name"],
                          r["client_id"]),
                         ("ops", "ops:folder:24", "Hermon", "hermon"))
        self.assertEqual((r["duration_ms"], r["billable"], r["billing"],
                          r["medium"]), (1_800_000, 1, "billable", "api"))
        self.assertEqual((r["task_id"], r["task_name"]),
                         ("ops:3418", "Halima Rahman 1-2-1 Discord channel"))
        self.assertEqual((r["folder_id"], r["folder_name"]),
                         ("ops:project:80", "Educate Property"))
        self.assertEqual((r["task_status"], r["task_status_type"]),
                         ("Done", "done"))
        self.assertEqual([t["name"] for t in json.loads(r["task_tags_json"])],
                         ["fix request"])
        self.assertEqual((r["user_id"], r["user_name"]),
                         ("jay@etherwise.io", "Jay Pokharna"))
        self.assertEqual(r["created_ms"],
                         oc.ts_ms("2026-11-23 19:45:44.171052+00"))

    def test_on_us_stays_visible_and_is_not_billable(self):
        self.run_sync(full=True)
        r = self.row("hours_entries", "id", "ops:7496")
        self.assertEqual((r["billing"], r["billable"]), ("on_us", 0))
        self.assertIn("on_us", json.loads(r["tags_json"]))
        # its task was not in any listing read, so it was asked for by id
        self.assertEqual(r["task_name"], "Set up marketing dashboard locally")

    def test_outside_any_sprint_has_no_list(self):
        self.run_sync(full=True)
        r = self.row("hours_entries", "id", "ops:3086")
        self.assertIsNone(r["list_id"])
        self.assertIsNone(r["list_name"])
        self.assertEqual((r["work_day"], r["client_id"]),
                         ("2026-07-28", "globatize"))

    def test_a_person_with_no_ops_account_is_keyed_by_email(self):
        self.run_sync(full=True)
        r = self.row("hours_entries", "id", "ops:3083")
        self.assertEqual((r["user_id"], r["user_name"]),
                         ("contact@etherwise.io", "Abhijeet Gandhi"))

    def test_the_window_reads_only_recent_work_days(self):
        m, _ = self.run_sync()
        self.assertEqual(m["mode"], "window")
        self.assertEqual(m["window_from"], "2026-11-14")
        self.assertIsNone(self.row("hours_entries", "id", "ops:4880"))
        self.assertIsNotNone(self.row("hours_entries", "id", "ops:4616"))
        self.assertTrue(all("from=2026-11-14" in u for u in self.fake.urls
                            if "/time?" in u and "sprintId" not in u))

    def test_an_unknown_task_is_counted_not_guessed(self):
        m, _ = self.run_sync()
        self.assertEqual(m["entries"]["unknown_task"], 1)       # 4824 -> 3936
        r = self.row("hours_entries", "id", "ops:4824")
        self.assertEqual(r["task_id"], "ops:3936")
        self.assertIsNone(r["task_name"])


class ReRunsAreIdempotent(Base):
    def test_a_second_run_changes_nothing(self):
        first, _ = self.run_sync()
        snap = self._snapshot()
        second, _ = self.run_sync(now=f"{TODAY} 12:30:00")
        self.assertGreater(first["entries"]["new"], 0)
        for k in ("new", "changed", "gone", "revived"):
            self.assertEqual(second["entries"][k], 0, k)
        self.assertEqual((second["tasks"]["new"],
                          second["tasks"]["status_changed"]), (0, 0))
        self.assertEqual(self._snapshot(), snap)

    def _snapshot(self):
        with db.connect(self.db_path) as c:
            return (
                [tuple(r) for r in c.execute(
                    "SELECT id, duration_ms, start_ms, work_day, gone_at,"
                    " client_id FROM hours_entries ORDER BY id")],
                [tuple(r) for r in c.execute(
                    "SELECT id, status, status_changed_ms, list_id"
                    " FROM hours_tasks ORDER BY id")],
                c.execute("SELECT COUNT(*) FROM hours_periods").fetchone()[0],
                c.execute("SELECT COUNT(*) FROM ops_incidents").fetchone()[0])


class GoneIsMarkedNeverDeleted(Base):
    def drop(self, eid):
        self.fake.entries["24"] = [e for e in self.fake.entries["24"]
                                   if e["id"] != eid]

    def test_an_entry_ops_stops_returning_is_marked_gone(self):
        self.run_sync()
        kept = load("time_24.json")["data"]
        self.drop("4616")
        m, _ = self.run_sync(now=f"{TODAY} 13:00:00")
        self.assertEqual(m["entries"]["gone"], 1)
        r = self.row("hours_entries", "id", "ops:4616")
        self.assertEqual(r["gone_at"], f"{TODAY} 13:00:00")       # kept, marked
        self.assertIsNone(self.row("hours_entries", "id", "ops:4615")["gone_at"])
        self.fake.entries["24"] = kept                           # it came back
        m, _ = self.run_sync(now=f"{TODAY} 13:30:00")
        self.assertEqual(m["entries"]["revived"], 1)
        self.assertIsNone(self.row("hours_entries", "id", "ops:4616")["gone_at"])

    def test_a_read_that_does_not_add_up_marks_nothing_gone(self):
        """The under-billing guard: a short read must never close live hours."""
        self.run_sync()
        self.drop("4616")
        self.fake.total_skew["24"] = 1                # Ops says one more exists
        m, ctx = self.run_sync(now=f"{TODAY} 13:00:00")
        self.assertIsNone(self.row("hours_entries", "id", "ops:4616")["gone_at"])
        self.assertEqual([s["folder"] for s in m["short_reads"]], ["Hermon"])
        self.assertIn(S.SHORT_READ, [a[0] for a in ctx.anomalies])

    def test_an_empty_read_over_live_rows_marks_nothing_gone(self):
        self.run_sync()
        self.fake.entries["24"] = []
        m, _ = self.run_sync(now=f"{TODAY} 13:00:00")
        self.assertEqual(self.count(
            "SELECT COUNT(*) FROM hours_entries WHERE space_id='ops:folder:24'"
            " AND gone_at IS NOT NULL"), 0)
        self.assertIn("came back empty", m["short_reads"][0]["why"])

    def test_a_window_run_never_touches_entries_older_than_its_window(self):
        self.run_sync(full=True)
        self.assertIsNotNone(self.row("hours_entries", "id", "ops:4880"))
        self.run_sync(now=f"{TODAY} 13:00:00")
        self.assertIsNone(self.row("hours_entries", "id", "ops:4880")["gone_at"])

    def test_a_task_deleted_in_ops_is_marked_gone(self):
        self.run_sync()
        self.fake.tasks["24"] = [t for t in self.fake.tasks["24"]
                                 if t["id"] != "3624"]
        m, _ = self.run_sync(now=f"{TODAY} 13:00:00")     # get_task -> 404
        self.assertEqual(m["tasks"]["gone"], 1)
        self.assertEqual(self.row("hours_tasks", "id", "ops:3624")["gone_at"],
                         f"{TODAY} 13:00:00")


# ── tasks and sprints ────────────────────────────────────────────────────────

class TasksAndSprints(Base):
    def test_status_label_code_and_type(self):
        """The label is what the EOW report prints and matches its 'client
        review' rule on; the code is Ops' own enum."""
        self.run_sync()
        t = self.row("hours_tasks", "id", "ops:3634")
        self.assertEqual((t["status"], t["status_code"], t["status_type"],
                          t["source"]),
                         ("Client review", "client_review", "custom", "ops"))
        self.assertEqual(eow.status_class(t["status"], t["status_type"]),
                         "review")
        self.assertEqual((t["folder_id"], t["folder_name"], t["list_id"]),
                         ("ops:project:97", "e-Skool new website",
                          "ops:sprint:105"))
        todo = self.row("hours_tasks", "id", "ops:3696")
        self.assertEqual((todo["status_type"], todo["assignees_json"]),
                         ("open", "[]"))

    def test_a_carried_task_sits_in_its_latest_sprint(self):
        self.run_sync()
        self.assertEqual(self.row("hours_tasks", "id", "ops:3709")["list_id"],
                         "ops:sprint:111")

    def test_a_task_made_already_done_is_dated_by_its_creation(self):
        self.run_sync()
        t = self.row("hours_tasks", "id", "ops:3418")
        made = oc.ts_ms("2026-11-23 19:45:37.380502+00")
        self.assertEqual((t["status_changed_ms"], t["closed_ms"]), (made, made))

    def test_no_completion_date_is_invented(self):
        """updatedAt on a migrated task is the migration. A 'shipped' line
        dated by it would put January's work in the week of 3 December."""
        self.run_sync(full=True)
        migrated = self.row("hours_tasks", "id", "ops:4261")
        self.assertEqual(migrated["status_type"], "done")
        self.assertIsNone(migrated["status_changed_ms"])
        self.assertIsNone(migrated["closed_ms"])
        # done between creation and first sight, with no activity line read
        later = self.row("hours_tasks", "id", "ops:3664")
        self.assertIsNone(later["status_changed_ms"])

    def test_an_activity_line_dates_the_status_exactly(self):
        self.fake.activity["24"].append({
            "id": "7001", "task": {"id": "3425", "name": "x", "inTrash": False},
            "at": "2026-12-03 10:00:00.5+00", "who": "Jay Pokharna",
            "kind": "edited", "fields": ["status"],
            "detail": {"status": "in_progress"}})
        self.run_sync()
        self.assertEqual(
            self.row("hours_tasks", "id", "ops:3425")["status_changed_ms"],
            oc.ts_ms("2026-12-03 10:00:00.5+00"))

    def test_a_status_change_seen_between_two_runs_takes_updated_at(self):
        self.run_sync()
        before = self.row("hours_tasks", "id", "ops:3425")["status_changed_ms"]
        t = next(x for x in self.fake.tasks["24"] if x["id"] == "3425")
        t.update(status="done", statusLabel="Done",
                 updatedAt="2026-12-04 05:00:00.25+00")
        m, _ = self.run_sync(now=f"{TODAY} 13:00:00")
        row = self.row("hours_tasks", "id", "ops:3425")
        flip = oc.ts_ms("2026-12-04 05:00:00.25+00")
        self.assertNotEqual(before, flip)
        self.assertEqual((row["status_changed_ms"], row["closed_ms"],
                          row["status_type"]), (flip, flip, "done"))
        self.assertEqual(m["tasks"]["status_changed"], 1)

    def test_sprints_become_periods(self):
        self.run_sync()
        p = self.row("hours_periods", "list_id", "ops:sprint:105")
        self.assertEqual((p["list_name"], p["space_id"], p["client_id"],
                          p["starts_on"], p["ends_on"], p["parse_ok"],
                          p["source"]),
                         ("Hermon 26 (11/23 - 12/6)", "ops:folder:24", "hermon",
                          "2026-11-23", "2026-12-06", 1, "ops"))
        self.assertEqual(p["url"], "https://ops.etherwise.io/work/24/sprints/105")

    def test_a_sprint_ops_no_longer_has_is_flagged_not_dropped(self):
        self.run_sync()
        self.fake.detail["24"]["sprints"] = [
            s for s in self.fake.detail["24"]["sprints"] if s["id"] != "92"]
        self.run_sync(now=f"{TODAY} 13:00:00")
        p = self.row("hours_periods", "list_id", "ops:sprint:92")
        self.assertEqual(p["parse_ok"], 0)
        self.assertIn("no longer in Ops", p["parse_note"])
        self.assertIsNotNone(p["gone_at"])

    def test_the_running_sprint_reconciles_with_ops_own_total(self):
        m, ctx = self.run_sync()
        self.assertTrue(m["reconcile"])
        self.assertTrue(all(r["ok"] for r in m["reconcile"]), m["reconcile"])
        self.fake.sprint_seconds_skew = 60
        m, ctx = self.run_sync(now=f"{TODAY} 13:00:00")
        self.assertFalse(all(r["ok"] for r in m["reconcile"]))
        self.assertIn(S.RECONCILE_MISMATCH, [a[0] for a in ctx.anomalies])


# ── clients ──────────────────────────────────────────────────────────────────

class ClientsResolveThroughTheRegistry(Base):
    def test_ops_globaltize_is_the_registrys_globatize(self):
        self.assertEqual(self.resolver.client("globaltize", "Globaltize"),
                         "globatize")
        self.run_sync()
        self.assertEqual(self.row("hours_entries", "id", "ops:4408")["client_id"],
                         "globatize")
        self.assertEqual(self.row("ops_fleet", "ops_client_id",
                                  "globaltize")["client_id"], "globatize")

    def test_same_id_and_id_as_words(self):
        self.assertEqual(self.resolver.client("the-cradle-company", None),
                         "the-cradle-company")
        alias_only = S.Resolver([{"client_id": "tcc-x", "name": "Cradle",
                                  "identifiers": ["The Cradle Company"]}])
        self.assertEqual(alias_only.client("the-cradle-company", None), "tcc-x")

    def test_a_folder_with_no_linked_client_resolves_by_its_name(self):
        f = next(x for x in self.fake.folders if x["id"] == "27")
        self.assertEqual(self.resolver.folder(f), ("diskover-data",
                                                   "folder name"))

    def test_nothing_is_matched_as_a_substring(self):
        self.assertIsNone(self.resolver.client("hermon-labs", "Hermon Labs"))
        self.assertIsNone(self.resolver.by_name("Globaltize Recruiting"))

    def test_an_identifier_two_clients_share_resolves_to_neither(self):
        r = S.Resolver([{"client_id": "a", "name": "A", "identifiers": ["Acme"]},
                        {"client_id": "b", "name": "B", "identifiers": ["acme"]}])
        self.assertIsNone(r.by_name("ACME"))

    def test_an_unresolved_client_is_null_and_reported(self):
        m, _ = self.run_sync()
        self.assertIsNone(self.row("ops_fleet", "ops_client_id",
                                   "openlaw-gmbh")["client_id"])
        self.assertEqual(sorted(m["unresolved"]["fleet"]),
                         ["etherwise", "openlaw-gmbh"])
        self.assertEqual(m["unresolved"]["incidents"], ["openlaw-gmbh"])
        self.assertGreaterEqual(m["unresolved_count"], 3)
        f = next(x for x in self.fake.folders if x["id"] == "29")   # Netfly
        cid, why = self.resolver.folder(f)
        self.assertIsNone(cid)
        self.assertIn("not in the registry", why)

    def test_the_live_registry_resolves_the_real_ops_ids(self):
        """Against config/clients.yaml itself: if the registry changes so that
        Ops' ids stop resolving, every Ops hour lands on nobody."""
        live = S.Resolver()
        g = live.client("globaltize", "Globaltize")
        self.assertIsNotNone(g)
        self.assertIn("Globaltize", registry.load().by_id[g]["name"])
        self.assertEqual(live.client("hermon", "Hermon"), "hermon")
        self.assertEqual(live.client("the-cradle-company", "The Cradle Company"),
                         "the-cradle-company")
        self.assertEqual(live.client("horizons-aba", "Horizons ABA"),
                         "horizons-aba")
        # his word, 4 Dec 2026: "openlaw is the beglaubigt" — the registry
        # carries Openlaw GmbH as a Beglaubigt alias, so its incidents land there
        self.assertEqual(live.client("openlaw-gmbh", "Openlaw GmbH"), "beglaubigt")
        # an Ops client the registry does not hold still lands on nobody
        self.assertIsNone(live.client("no-such-ops-client", "Nobody At All GmbH"))


# ── incidents and fleet ──────────────────────────────────────────────────────

class Incidents(Base):
    def iid(self, ref, since):
        return f"{ref}|{since}"

    def test_open_and_resolved_land_as_ops_says(self):
        m, _ = self.run_sync()
        self.assertEqual(self.count("SELECT COUNT(*) FROM ops_incidents WHERE"
                                    " resolved_at IS NULL"), 4)
        g = self.row("ops_incidents", "id", self.iid(
            "make:us2:org_3135030:scn_6090449", "2026-10-23T15:52:16.286Z"))
        self.assertEqual((g["client_id"], g["ops_client_id"], g["state"],
                          g["shared_with_client"]),
                         ("globatize", "globaltize", "failing", 1))
        # the underlying error, not Make's deactivation notice that repeats it
        self.assertTrue(g["top_error"].startswith("RuntimeError: [401]"),
                        g["top_error"])
        self.assertNotIn("\n", g["top_error"])
        self.assertEqual(g["ops_url"], "https://ops.etherwise.io/c/globaltize")
        r = self.row("ops_incidents", "id", self.iid(
            "make:eu2:org_4174967:scn_9566482", "2026-12-02T07:34:27.931Z"))
        self.assertEqual((r["state"], r["resolved_at"], r["closed_how"]),
                         ("resolved", "2026-12-04T11:40:08.770Z",
                          "Closed after a clean run and 4 h without a failure"))

    def test_open_to_resolved(self):
        self.run_sync()
        whop = next(x for x in self.fake.open if x["state"] == "recovering")
        openlaw = next(x for x in self.fake.open
                       if x["clientId"] == "openlaw-gmbh")
        self.fake.open = [x for x in self.fake.open
                          if x is not whop and x is not openlaw]
        self.fake.resolved.append({**whop, "state": "resolved",
                                   "resolvedAt": "2026-12-04T12:30:00.000Z",
                                   "closedHow": "Closed after 3 clean runs"})
        m, _ = self.run_sync(now=f"{TODAY} 13:00:00")
        self.assertEqual((m["incidents"]["resolved_by_ops"],
                          m["incidents"]["resolved_by_sync"]), (1, 1))
        w = self.row("ops_incidents", "id", self.iid(
            whop["automation"]["serviceRef"], whop["since"]))
        self.assertEqual((w["state"], w["resolved_at"], w["closed_how"]),
                         ("resolved", "2026-12-04T12:30:00.000Z",
                          "Closed after 3 clean runs"))
        o = self.row("ops_incidents", "id", self.iid(
            openlaw["automation"]["serviceRef"], openlaw["since"]))
        self.assertEqual(o["state"], "resolved")
        self.assertIsNotNone(o["resolved_at"])
        self.assertIn("the sync", o["closed_how"])

    def test_an_incomplete_open_list_closes_nothing(self):
        self.run_sync()
        self.fake.open = self.fake.open[1:]
        self.fake.open_total_skew = 1
        m, _ = self.run_sync(now=f"{TODAY} 13:00:00")
        self.assertEqual(m["incidents"]["resolved_by_sync"], 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM ops_incidents WHERE"
                                    " resolved_at IS NULL"), 4)


class Fleet(Base):
    def test_one_row_per_client_per_day_last_read_wins(self):
        self.run_sync()
        self.assertEqual(self.count("SELECT COUNT(*) FROM ops_fleet"), 5)
        h = next(c for c in self.fake.fleet["clients"] if c["id"] == "hermon")
        h["failedRuns"] = 6
        self.run_sync(now=f"{TODAY} 13:00:00")
        self.assertEqual(self.count("SELECT COUNT(*) FROM ops_fleet"), 5)
        row = self.row("ops_fleet", "ops_client_id", "hermon")
        self.assertEqual((row["failed_runs"], row["client_id"], row["risk"]),
                         (6, "hermon", "attention"))
        self.run_sync(today="2026-12-05")
        self.assertEqual(self.count("SELECT COUNT(*) FROM ops_fleet"), 10)

    def test_no_uptime_stays_null_not_zero(self):
        self.run_sync()
        self.assertIsNone(self.row("ops_fleet", "ops_client_id",
                                   "etherwise")["uptime"])


# ── modes, report, dry run ───────────────────────────────────────────────────

class ModesAndReport(Base):
    def test_first_run_is_full_then_window_then_daily_full(self):
        m, _ = self.run_sync(auto_full=True, now=f"{TODAY} 10:07:00")
        self.assertEqual(m["mode"], "full (first run)")
        self.assertIsNone(m["activity_from"])        # all activity, first time
        m, _ = self.run_sync(auto_full=True, now=f"{TODAY} 10:37:00")
        self.assertEqual(m["mode"], "window")
        m, _ = self.run_sync(auto_full=True, today="2026-12-05",
                             now="2026-12-05 10:07:00")
        self.assertEqual(m["mode"], "full (daily)")
        self.assertEqual(m["activity_from"], "2026-12-03")

    def test_the_report(self):
        m, _ = self.run_sync()
        # last 7 work days (11-28 .. 12-04): Hermon 1500+1080+600 s, Globaltize
        # 2100+3600 s
        self.assertEqual(m["hours_7d"], {"hermon": 0.88, "globatize": 1.58})
        self.assertEqual(m["per_folder"]["Hermon"]["client"], "hermon")
        self.assertEqual(m["per_folder"]["Diskover Data"]["client"],
                         "diskover-data")
        self.assertEqual(m["folders"]["read"], 4)
        self.assertEqual(m["who"], "contact@etherwise.io")
        self.assertGreater(m["api_calls"], 0)
        json.dumps(m)                                 # lands in runs.metrics_json


class DryRun(Base):
    def test_a_dry_run_writes_nothing(self):
        self.run_sync()
        before = self._dump()
        out = S.dry_run(db_path=self.db_path, _api=api(self.fake),
                        _resolver=self.resolver, _today=TODAY,
                        _now=f"{TODAY} 14:00:00", _auto_full=False)
        self.assertTrue(out["dry_run"])
        # the window run stored 4 Hermon + 2 Globaltize entries
        self.assertEqual(out["seeded_from_real"]["hours_entries"], 6)
        # seeded with what the real DB holds, so nothing reads as new
        self.assertEqual(out["entries"]["new"], 0)
        self.assertEqual(self._dump(), before)

    def test_a_dry_run_works_before_migration_050(self):
        old = self.tmp / "old.db"
        c = sqlite3.connect(old)
        c.execute("CREATE TABLE hours_entries (id TEXT PRIMARY KEY, source TEXT)")
        c.commit()
        c.close()
        out = S.dry_run(db_path=old, _api=api(self.fake),
                        _resolver=self.resolver, _today=TODAY,
                        _now=f"{TODAY} 14:00:00", _auto_full=True)
        self.assertEqual(out["mode"], "full (first run)")
        self.assertIn("050", out["seeded_from_real"]["hours_tasks"])
        self.assertGreater(out["entries"]["new"], 0)

    def _dump(self):
        with db.connect(self.db_path) as c:
            return {t: [tuple(r) for r in c.execute(f"SELECT * FROM {t}")]
                    for t in ("hours_entries", "hours_tasks", "hours_periods",
                              "ops_incidents", "ops_fleet", "runs",
                              "anomalies", "sync_cursors")}


# ── the files around it ──────────────────────────────────────────────────────

class Wiring(unittest.TestCase):
    def test_migration_050_lives_in_exactly_one_place(self):
        """Staged (core/migrations/staged/) until it is released together with
        `python3 -m core.db`: an unapplied .sql in core/migrations/ makes
        runner.run_task refuse EVERY task on the live DB (four live jobs
        failed MigrationsPending on 2026-12-04 within 13 minutes)."""
        released = db.MIGRATIONS_DIR / "050_ops.sql"
        staged = S.STAGED_MIGRATION
        self.assertNotEqual(released.exists(), staged.exists())
        self.assertEqual(staged.parent.name, "staged")

    def test_a_database_without_050_stops_before_the_network(self):
        tmp = Path(tempfile.mkdtemp(prefix="ops-no050-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        fake = FakeOps()
        with self.assertRaises(S.SchemaMissing) as e:
            S.sync(Ctx(tmp / "bare.db"), _api=api(fake),
                   _resolver=S.Resolver(client_map()), _today=TODAY)
        self.assertIn("python3 -m core.db", str(e.exception))
        self.assertEqual(fake.urls, [])

    def test_migration_050_adds_what_the_sync_writes(self):
        tmp = Path(tempfile.mkdtemp(prefix="ops-mig-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        S.ensure_schema(tmp / "v3.db")
        with db.connect(tmp / "v3.db") as c:
            def cols(t):
                return {r[1] for r in c.execute(f"PRAGMA table_info({t})")}
            self.assertLessEqual({"work_day", "billing", "medium",
                                  "source_updated_ms"}, cols("hours_entries"))
            self.assertLessEqual({"source", "status_code"}, cols("hours_tasks"))
            self.assertLessEqual({"source", "url", "gone_at"},
                                 cols("hours_periods"))
            self.assertIn("top_error", cols("ops_incidents"))
            self.assertIn("quota_pct", cols("ops_fleet"))

    def test_the_plist_is_proposed_not_installed(self):
        # proposed until he loads it; installed (launchd/) from 4 Dec 2026
        p = next(q for q in (ROOT / "launchd" / "io.etherwise.v3.ops-sync.plist",
                             ROOT / "launchd" / "proposed" / "io.etherwise.v3.ops-sync.plist") if q.exists())
        doc = plistlib.loads(p.read_bytes())
        self.assertEqual(doc["Label"], "io.etherwise.v3.ops-sync")
        self.assertTrue(doc["ProgramArguments"][-1].endswith("bin/ops-sync"))
        slots = doc["StartCalendarInterval"]
        self.assertEqual(len(slots), 36)
        self.assertFalse([s for s in slots if 4 <= s["Hour"] < 10])
        self.assertEqual(sum(q.exists() for q in (ROOT / "launchd" / p.name,
                                                  ROOT / "launchd" / "proposed" / p.name)), 1)

    def test_the_runner_script_calls_the_sync(self):
        src = (ROOT / "bin" / "ops-sync").read_text()
        self.assertIn("from modules.ops import sync", src)
        self.assertIn("sync.main()", src)


if __name__ == "__main__":
    unittest.main()
