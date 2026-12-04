"""The systems catalogue (cockpit redesign §5.5, Phase 2b, 2026-12-04).

His words: "the systems that we have I need to arrange in a nicer way like
these are system groups by gmail watcher like wise emails and everything".

What these tests hold:
  * NOTHING IS FORGOTTEN — every launchd/*.plist label and every config.SOURCES
    key is in modules/cockpit/systems.CATALOGUE. Add a job without a catalogue
    entry and this file fails; that is the point. (kb_daily and the ClickUp
    hours sync were on no health list at all on 4 Dec.)
  * THE STATES are the old Health view's engine (core/source_health) read into
    his words — and "silent" exists: ClickUp's hours sync ran "fine" for ten
    days with no new time entry and nothing said so.
  * an email a reader does not know is "to teach", not an alarm;
  * Run is offered exactly for actions.RERUN_JOBS;
  * Client automations count exactly what Home's Delivery card counts.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from core import config, db
from modules.cockpit import actions, server, systems

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "modules" / "cockpit" / "static"
LAUNCHD = ROOT / "launchd"
NOW = datetime(2026, 12, 4, 23, 0, tzinfo=config.TZ)        # a Friday night, IST
TOKEN = "test-systems-token"


def iso(dt: datetime) -> str:
    """runs.started_at / completed_at: IST with its offset, as the runner writes."""
    return dt.astimezone(config.TZ).isoformat(timespec="seconds")


def utc_naive(dt: datetime) -> str:
    """datetime('now') shape: UTC, naive, space-separated."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def plist_xml(label: str, sci: str = "<dict><key>Hour</key><integer>6</integer>"
              "<key>Minute</key><integer>0</integer></dict>") -> str:
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict>'
            f"<key>Label</key><string>{label}</string>"
            f"<key>StartCalendarInterval</key>{sci}</dict></plist>\n")


# ══════════════════════════════════════════════════════════════════════════════
# 1. nothing is forgotten
# ══════════════════════════════════════════════════════════════════════════════
class TestCatalogueCoversEverything(unittest.TestCase):
    def test_every_launchd_job_is_in_the_catalogue(self):
        """A plist in launchd/ (the top level — paused/ and retired/ are not
        jobs) that the catalogue does not name is a job this page would only
        show as "Not sorted yet". Name it: family, plain name, reads, feeds."""
        labels = systems.launchd_labels(LAUNCHD)
        self.assertGreater(len(labels), 30)                    # the real directory
        known = {e.get("label") for e in systems.CATALOGUE}
        missing = [lab for lab in labels if lab not in known]
        self.assertEqual(missing, [], "add these launchd jobs to"
                         " modules/cockpit/systems.CATALOGUE: {}".format(missing))

    def test_every_source_is_in_the_catalogue(self):
        known = {k for e in systems.CATALOGUE for k in (e.get("sources") or ())}
        missing = [s["key"] for s in config.SOURCES if s["key"] not in known]
        self.assertEqual(missing, [], "add these config.SOURCES keys to a row of"
                         " modules/cockpit/systems.CATALOGUE: {}".format(missing))

    def test_paused_and_retired_copies_are_not_jobs(self):
        labels = systems.launchd_labels(LAUNCHD)
        for sub in ("paused", "retired"):
            for p in (LAUNCHD / sub).glob("*.plist"):
                if not (LAUNCHD / p.name).exists():
                    self.assertNotIn(p.name[:-len(".plist")], labels, p)

    def test_each_plist_says_the_label_its_file_is_named(self):
        for label in systems.launchd_labels(LAUNCHD):
            d = systems.read_plist(LAUNCHD / f"{label}.plist")
            self.assertIsNotNone(d, f"{label}.plist does not parse")
            self.assertEqual(d.get("Label"), label)

    def test_entries_point_at_real_things(self):
        sources = {s["key"]: s for s in config.SOURCES}
        families = {f["id"] for f in systems.FAMILIES}
        ids = [e["id"] for e in systems.CATALOGUE]
        self.assertEqual(len(ids), len(set(ids)), "catalogue ids must be unique")
        for e in systems.CATALOGUE:
            self.assertIn(e["family"], families, e["id"])
            self.assertTrue(e["name"] and e.get("reads"), e["id"])
            if e.get("label"):
                self.assertTrue((LAUNCHD / f"{e['label']}.plist").is_file(), e["id"])
            for k in e.get("sources") or ():
                self.assertIn(k, sources, e["id"])
                # the row's task IS the source's task — or its health is someone else's
                self.assertEqual(sources[k]["task_name"], e["task"], (e["id"], k))
                if sources[k].get("launchd_label"):
                    self.assertEqual(sources[k]["launchd_label"], e["label"], (e["id"], k))
            if not (e.get("sources") or e.get("always_on") or e.get("paused_by")):
                # a job with no SOURCES entry carries its own freshness limit here
                self.assertTrue(e.get("max_age_hours"), e["id"])

    def test_the_families_he_named_are_there_in_his_order(self):
        names = [f["name"] for f in systems.FAMILIES]
        self.assertTrue(names[0].startswith("Email watchers — contact@"))
        self.assertTrue(names[1].startswith("Email watchers — inbox 01"))
        self.assertTrue(names[2].startswith("Email watchers — inbox 02"))
        for want in ("Upwork", "Ops (ops.etherwise.io)", "Payments & bank", "Calls & knowledge",
                     "Client Slack", "Sales tools", "Briefs & housekeeping"):
            self.assertIn(want, names)
        fam = {e["id"]: e["family"] for e in systems.CATALOGUE}
        self.assertEqual(fam["wise_mail"], "inbox01")            # "wise emails"
        self.assertEqual(fam["paypal_mail"], "inbox01")
        self.assertEqual(fam["globaltize_mail"], "contact")
        self.assertEqual(fam["razorpay_mail"], "contact")
        self.assertEqual(fam["invoices"], "contact")
        self.assertEqual(fam["kb_daily"], "calls")               # was on no health list
        self.assertEqual(fam["ops_sync"], "ops")

    def test_feeds_name_real_pages_and_views(self):
        app = (STATIC / "js" / "app.js").read_text()
        files = dict(re.findall(r'\{ id: "(\w+)",[^\n]*import\("\./sections/(\w+)\.js"\)', app))
        for e in systems.CATALOGUE:
            for f in e.get("feeds") or ():
                page, _, view = f.partition(":")
                self.assertIn(page, files, (e["id"], f))
                self.assertIn(page, systems.PAGES, (e["id"], f))
                if view:
                    self.assertIn(f, systems.VIEWS, (e["id"], f))
                    src = (STATIC / "js" / "sections" / f"{files[page]}.js").read_text()
                    self.assertIn(f'id: "{view}"', src, (e["id"], f))

    def test_every_degrade_kind_reads_as_something_he_can_act_on(self):
        """No SOURCES degrade kind falls through to the bare-name default."""
        for s in config.SOURCES:
            for k in s.get("degrade_kinds") or ():
                state, words = systems.classify_kind(k)
                self.assertIn(state, ("teach", "silent", "down", "check"), k)
                self.assertNotEqual(words, k.replace("_", " "), f"{k}: give it words")

    def test_an_unknown_email_is_to_teach_not_an_alarm(self):
        for k in ("paypal_mail_unrecognised", "razorpay_mail_unparsed", "razorpay_mail_unrecognised"):
            self.assertEqual(systems.classify_kind(k)[0], "teach")
        self.assertEqual(systems.classify_kind("wise_mail_empty_window")[0], "silent")
        self.assertEqual(systems.classify_kind("ops_sync_short_read")[0], "silent")
        self.assertEqual(systems.classify_kind("jarvis_imap_error_abhijeetgandhi02_gmail.com")[0], "down")
        self.assertEqual(systems.classify_kind("loom_fetch_logged_out")[0], "down")
        self.assertEqual(systems.classify_kind("sweep_reconcile_mismatch")[0], "check")
        self.assertEqual(systems.classify_kind("something_new_entirely"), ("check", "something new entirely"))


# ══════════════════════════════════════════════════════════════════════════════
# 2. when it runs, in words, from the plist
# ══════════════════════════════════════════════════════════════════════════════
def _sci(*items):
    return {"Label": "x", "StartCalendarInterval": list(items)}


class TestScheduleWords(unittest.TestCase):
    def test_shapes(self):
        w = systems.schedule_words
        self.assertEqual(w(_sci({"Hour": 6, "Minute": 10})), "daily 06:10")
        self.assertEqual(w({"StartCalendarInterval": {"Hour": 3, "Minute": 20}}), "daily 03:20")
        self.assertEqual(w(_sci({"Hour": 6, "Minute": 35}, {"Hour": 18, "Minute": 35})),
                         "daily 06:35 · 18:35")
        self.assertEqual(w(_sci({"Hour": 11, "Minute": 0}, {"Hour": 19, "Minute": 0},
                                {"Hour": 0, "Minute": 0})), "daily 00:00 · 11:00 · 19:00")
        self.assertEqual(w(_sci({"Minute": 50})), "hourly at :50")
        self.assertEqual(w(_sci({"Minute": 5}, {"Minute": 20}, {"Minute": 35}, {"Minute": 50})),
                         "every 15 min")
        self.assertEqual(w(_sci({"Weekday": 1, "Hour": 6, "Minute": 0})), "Mondays 06:00")
        self.assertEqual(w(_sci({"Weekday": 1, "Hour": 8, "Minute": 30}, {"Weekday": 3, "Hour": 8, "Minute": 30},
                                {"Weekday": 5, "Hour": 8, "Minute": 30}, {"Weekday": 0, "Hour": 10, "Minute": 30})),
                         "Mon, Wed, Fri 08:30 · Sundays 10:30")
        self.assertEqual(w({"StartInterval": 1800, "RunAtLoad": True}), "every 30 min")
        self.assertEqual(w({"StartInterval": 7200}), "every 2 h")
        self.assertEqual(w({"KeepAlive": True, "RunAtLoad": True}), "always on")
        self.assertIsNone(w(None))

    def test_a_run_window_across_midnight_starts_after_the_night(self):
        """cos-sweep: every 2 h from 12:30 to 04:30 — the window starts after the
        longest gap, not at midnight."""
        two_h = [{"Hour": h, "Minute": 30} for h in (12, 14, 16, 18, 20, 22, 0, 2, 4)]
        self.assertEqual(systems.schedule_words(_sci(*two_h)), "every 2 h, 12:30–04:30")
        half = [{"Hour": h, "Minute": m} for h in list(range(10, 24)) + [0, 1, 2, 3] for m in (7, 37)]
        self.assertEqual(systems.schedule_words(_sci(*half)), "every 30 min, 10:07–03:37")

    def test_a_plist_with_a_double_dash_in_a_comment_still_reads(self):
        """jarvis-fathom-bridge explains `--recheck-all` inside an XML comment;
        that is not well-formed XML and plistlib refuses it. Comments carry no
        configuration, so they are stripped and it is read again."""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "io.etherwise.v3.x.plist"
            p.write_text(plist_xml("io.etherwise.v3.x").replace(
                "<dict><key>Label", "<dict><!-- never --recheck-all on a timer --><key>Label"))
            d = systems.read_plist(p)
            self.assertEqual(d["Label"], "io.etherwise.v3.x")
            self.assertEqual(systems.schedule_words(d), "daily 06:00")
        real = systems.read_plist(LAUNCHD / "io.etherwise.v3.jarvis-fathom-bridge.plist")
        self.assertTrue(systems.schedule_words(real).startswith("daily "))


# ══════════════════════════════════════════════════════════════════════════════
# 3. the states, on a fixture database
# ══════════════════════════════════════════════════════════════════════════════
def _src(key, task, max_age=30, kinds=(), **kw):
    return {"key": key, "label": key, "task_name": task, "max_age_hours": max_age,
            "degrade_kinds": tuple(kinds), "critical": True, "backs": "money",
            "launchd_label": f"io.etherwise.v3.{task}", "catch_up": True, "why": "test", **kw}


def _entry(eid, family, task, sources=(), **kw):
    e = {"id": eid, "family": family, "name": eid.replace("_", " ").title(),
         "label": f"io.etherwise.v3.{task}" if task else None, "task": task,
         "sources": tuple(sources), "reads": "test", "feeds": ("money",)}
    e.update(kw)
    return e


class StatesCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="systems-"))
        self.db_path = self.tmp / "v3.db"
        db.migrate(self.db_path)
        self.ldir = self.tmp / "launchd"
        self.ldir.mkdir()
        self.run_id = 0

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_row(self, task, hours_ago, status="completed", error=None):
        t = NOW - timedelta(hours=hours_ago)
        with db.connect(self.db_path) as conn:
            cur = conn.execute(
                "INSERT INTO runs (task_name, started_at, completed_at, status, shadow, error,"
                " duration_ms, metrics_json) VALUES (?,?,?,?,0,?,?,?)",
                (task, iso(t), iso(t + timedelta(seconds=30)), status, error, 30000,
                 json.dumps({"read": 3})))
            return cur.lastrowid

    def anomaly(self, run_id, task, kind, detail=None, resolved=False):
        with db.connect(self.db_path) as conn:
            conn.execute("INSERT INTO anomalies (task_name, kind, severity, run_id, detail_json,"
                         " resolved_at) VALUES (?,?,?,?,?,?)",
                         (task, kind, "warn", run_id, json.dumps(detail) if detail else None,
                          utc_naive(NOW) if resolved else None))

    def read(self, catalogue, sources, rerun=None):
        for e in catalogue:
            if e.get("label"):
                (self.ldir / f"{e['label']}.plist").write_text(plist_xml(e["label"]))
        with mock.patch.object(systems, "CATALOGUE", tuple(catalogue)), \
                mock.patch.object(config, "SOURCES", tuple(sources)), \
                mock.patch.object(actions, "RERUN_JOBS", rerun if rerun is not None else
                                  {e["task"]: e["label"] for e in catalogue
                                   if e.get("task") and e.get("label")}):
            return systems.systems(self.db_path, _now=NOW, _launchd_dir=self.ldir)

    @staticmethod
    def row(out, rid):
        for f in out["families"]:
            for r in f["rows"]:
                if r["id"] == rid:
                    return r
        raise KeyError(rid)


class TestStates(StatesCase):
    def test_up(self):
        self.run_row("wise", 2)
        out = self.read([_entry("wise", "inbox01", "wise", ["wise"])], [_src("wise", "wise")])
        r = self.row(out, "wise")
        self.assertEqual(r["state"], "up")
        self.assertIsNone(r["phrase"])
        self.assertEqual(out["attention"], [])
        self.assertTrue(out["headline"].startswith("Every system is up"))
        self.assertEqual(r["runs"], "daily 06:00")
        self.assertEqual(r["last_success_age_hours"], 2.0)
        self.assertEqual(r["feeds"], [{"page": "money", "view": None, "label": "Money"}])

    def test_late_is_past_its_freshness_limit(self):
        self.run_row("wise", 40)
        r = self.row(self.read([_entry("wise", "inbox01", "wise", ["wise"])],
                               [_src("wise", "wise", max_age=30)]), "wise")
        self.assertEqual(r["state"], "late")
        self.assertEqual(r["phrase"], "no good run for 40 h — late after 30 h")

    def test_down_is_a_failed_last_run_even_inside_the_limit(self):
        self.run_row("wise", 3)
        self.run_row("wise", 1, status="failed", error="IMAPError: login refused\nTraceback …")
        r = self.row(self.read([_entry("wise", "inbox01", "wise", ["wise"])], [_src("wise", "wise")]), "wise")
        self.assertEqual(r["state"], "down")
        self.assertEqual(r["phrase"], "last run failed")
        self.assertEqual(r["reasons"][0]["detail"], "IMAPError: login refused")

    def test_a_run_in_flight_is_judged_by_the_last_finished_one(self):
        self.run_row("wise", 1, status="failed", error="boom")
        self.run_row("wise", 0.1, status="running")
        r = self.row(self.read([_entry("wise", "inbox01", "wise", ["wise"])], [_src("wise", "wise")]), "wise")
        self.assertEqual(r["state"], "down")
        self.assertTrue(r["running"])

    def test_never_ran(self):
        out = self.read([_entry("new_job", "house", "new_job", max_age_hours=30)], [])
        r = self.row(out, "new_job")
        self.assertEqual(r["state"], "never")
        self.assertEqual(r["last_run"], None)

    def test_the_clickup_freeze_reads_silent_not_up(self):
        """ClickUp's hours sync completed every night from 24 Nov to 4 Dec while
        the newest time entry stayed at 24 Nov. The run log said fine; this page
        must say silent."""
        self.run_row("ops_sync", 0.3)
        written = NOW - timedelta(days=10)
        with db.connect(self.db_path) as conn:
            conn.execute("INSERT INTO hours_entries (id, space_id, user_id, duration_ms, start_ms,"
                         " created_ms, source, first_seen_at, updated_at) VALUES"
                         " ('e1','s','u',3600000,?,?,'ops',?,?)",
                         (int(written.timestamp() * 1000), int(written.timestamp() * 1000),
                          utc_naive(written), utc_naive(written)))
        ops = next(e for e in systems.CATALOGUE if e["id"] == "ops_sync")
        out = self.read([dict(ops, label="io.etherwise.v3.ops_sync")],
                        [_src("ops_sync", "ops_sync", max_age=8)])
        r = self.row(out, "ops_sync")
        self.assertEqual(r["state"], "silent")
        self.assertEqual(r["phrase"], "running, but no new time entry for 10 days")
        self.assertEqual(r["data"]["noun"], "entry")
        self.assertEqual(out["attention"][0]["id"], "ops_sync")

    def test_fresh_data_keeps_it_up_and_a_late_job_is_late_not_silent(self):
        self.run_row("mail", 1)
        with db.connect(self.db_path) as conn:
            conn.execute("INSERT INTO events (id, source, native_id, state, raw_ref, first_seen_at)"
                         " VALUES ('evt:1','email','1','mapped','email/1',?)",
                         (utc_naive(NOW - timedelta(hours=5)),))
        spec = systems._mail("email/%", "newest mail read")
        e = _entry("mail", "contact", "mail", ["mail"], data=spec)
        self.assertEqual(self.row(self.read([e], [_src("mail", "mail")]), "mail")["state"], "up")
        with db.connect(self.db_path) as conn:
            conn.execute("DELETE FROM runs")
        self.run_row("mail", 60)                      # late AND no new mail: one reason, late
        r = self.row(self.read([e], [_src("mail", "mail", max_age=16)]), "mail")
        self.assertEqual(r["state"], "late")
        self.assertEqual([x["state"] for x in r["reasons"]], ["late"])

    def test_an_email_it_does_not_know_is_to_teach(self):
        rid = self.run_row("paypal", 2)
        self.anomaly(rid, "paypal", "paypal_mail_unrecognised",
                     {"count": 1, "sample": [["2026-12-02", "Your tax invoice is now available."]]})
        out = self.read([_entry("paypal", "inbox01", "paypal", ["paypal"])],
                        [_src("paypal", "paypal", kinds=["paypal_mail_unrecognised", "paypal_mail_unparsed"])])
        r = self.row(out, "paypal")
        self.assertEqual(r["state"], "teach")
        self.assertEqual(r["state_word"], "To teach")
        self.assertEqual(r["tone"], "info")                   # not the warning colour
        self.assertEqual(r["phrase"], "saw an email it doesn't know")
        self.assertEqual(r["reasons"][0]["samples"], ["2026-12-02 — Your tax invoice is now available."])
        self.assertEqual(out["headline"], "1 needs a look: Paypal (to teach): saw an email it doesn't know.")

    def test_a_short_read_is_silent_and_a_mismatch_needs_a_look(self):
        rid = self.run_row("wise", 2)
        self.anomaly(rid, "wise", "wise_mail_empty_window")
        rid2 = self.run_row("sweep", 2)
        self.anomaly(rid2, "sweep", "sweep_reconcile_mismatch")
        out = self.read([_entry("wise", "inbox01", "wise", ["wise"]), _entry("sweep", "contact", "sweep", ["sweep"])],
                        [_src("wise", "wise", kinds=["wise_mail_empty_window"]),
                         _src("sweep", "sweep", kinds=["sweep_reconcile_mismatch"])])
        self.assertEqual(self.row(out, "wise")["state"], "silent")
        self.assertEqual(self.row(out, "sweep")["state"], "check")

    def test_degradation_heals_itself_like_the_engine(self):
        """Bound to the LATEST run: a clean run after the bad one clears it, and
        an explicitly resolved anomaly never counts."""
        rid = self.run_row("paypal", 5)
        self.anomaly(rid, "paypal", "paypal_mail_unrecognised")
        self.run_row("paypal", 1)
        src = [_src("paypal", "paypal", kinds=["paypal_mail_unrecognised"])]
        e = [_entry("paypal", "inbox01", "paypal", ["paypal"])]
        self.assertEqual(self.row(self.read(e, src), "paypal")["state"], "up")
        rid3 = self.run_row("paypal", 0.5)
        self.anomaly(rid3, "paypal", "paypal_mail_unrecognised", resolved=True)
        self.assertEqual(self.row(self.read(e, src), "paypal")["state"], "up")

    def test_other_warnings_are_shown_and_never_change_the_state(self):
        rid = self.run_row("slack", 2)
        self.anomaly(rid, "slack", "jarvis_slack_error", {"workspace": "Acme", "error": "Chrome closed"})
        self.anomaly(rid, "slack", "jarvis_slack_error", {"workspace": "Beta", "error": "Chrome closed"})
        r = self.row(self.read([_entry("slack", "slack", "slack", ["slack"])],
                               [_src("slack", "slack", kinds=["jarvis_slack_logged_out"])]), "slack")
        self.assertEqual(r["state"], "up")
        self.assertEqual(r["warnings"][0]["n"], 2)
        self.assertEqual(sorted(r["warnings"][0]["examples"]), ["Acme · error: Chrome closed",
                                                                 "Beta · error: Chrome closed"])

    def test_each_inbox_carries_only_its_own_failure(self):
        """The sorter's one run carries every inbox's IMAP error. Inbox 02 that
        cannot sign in is down; inbox 01 stays up and is not handed 02's error."""
        rid = self.run_row("sweep", 2)
        self.anomaly(rid, "sweep", "jarvis_imap_error_b")
        out = self.read([_entry("in_a", "inbox01", "sweep", ["imap_a"]),
                         _entry("in_b", "inbox02", "sweep", ["imap_b"])],
                        [_src("imap_a", "sweep", kinds=["jarvis_imap_error_a"]),
                         _src("imap_b", "sweep", kinds=["jarvis_imap_error_b"])])
        self.assertEqual(self.row(out, "in_b")["state"], "down")
        self.assertEqual(self.row(out, "in_a")["state"], "up")
        self.assertEqual(self.row(out, "in_a")["warnings"], [])

    def test_paused_is_config_and_never_an_alarm(self):
        self.run_row("li", 300)                       # long past its limit
        out = self.read([_entry("li", "sales", "li", ["li"], no_run="paused by you on 9 Nov")],
                        [_src("li", "li", max_age=10, catch_up=False, paused="paused 2026-11-09")])
        r = self.row(out, "li")
        self.assertEqual(r["state"], "paused")
        self.assertFalse(r["run"])
        self.assertEqual(out["attention"], [])

    def test_a_retired_job_is_paused_by_config(self):
        hs = next(e for e in systems.CATALOGUE if e["id"] == "hours_sync")
        self.run_row("hours_sync", 90)
        with mock.patch.object(config, "HOURS_SOURCE", "ops"):
            self.assertEqual(self.row(self.read([hs], []), "hours_sync")["state"], "paused")
        with mock.patch.object(config, "HOURS_SOURCE", "clickup"):
            self.assertEqual(self.row(self.read([hs], []), "hours_sync")["state"], "late")

    def test_statements_are_late_by_their_data(self):
        with db.connect(self.db_path) as conn:
            conn.execute("INSERT INTO transactions (record_id, source, creation_dt, first_seen_at)"
                         " VALUES ('b1','IDFC','2026-10-01',?)", (utc_naive(NOW - timedelta(days=50)),))
        st = next(e for e in systems.CATALOGUE if e["id"] == "statements")
        src = next(s for s in config.SOURCES if s["key"] == "finance_ledger")
        out = self.read([st], [src])
        r = self.row(out, "statements")
        self.assertEqual(r["state"], "late")
        self.assertFalse(r["run"])
        self.assertTrue(r["manual"])
        self.assertEqual(r["runs"], "when you upload one (Money › Statements)")
        self.assertIn("bank to 1 Oct", r["note"])
        self.assertIn("card: none yet", r["note"])

    def test_run_is_offered_exactly_for_the_rerun_allowlist(self):
        for t in ("a", "b"):
            self.run_row(t, 1)
        out = self.read([_entry("a", "house", "a", max_age_hours=30),
                         _entry("b", "house", "b", max_age_hours=30, no_run="sends you an email")],
                        [], rerun={"a": "io.etherwise.v3.a"})
        self.assertTrue(self.row(out, "a")["run"])
        self.assertFalse(self.row(out, "b")["run"])
        self.assertEqual(self.row(out, "b")["run_note"], "sends you an email")

    def test_problems_first_and_paused_last(self):
        for t in ("ok1", "ok2", "bad", "li"):
            self.run_row(t, 1)
        self.run_row("bad", 0.5, status="failed", error="x")
        out = self.read([_entry("ok1", "contact", "ok1", max_age_hours=30),
                         _entry("li", "sales", "li", ["li"]),
                         _entry("ok2", "sales", "ok2", max_age_hours=30),
                         _entry("bad", "sales", "bad", max_age_hours=30)],
                        [_src("li", "li", paused="paused by him")])
        self.assertEqual([f["id"] for f in out["families"]], ["sales", "contact"])
        self.assertEqual([r["id"] for r in out["families"][0]["rows"]], ["bad", "ok2", "li"])
        self.assertEqual(out["families"][0]["pill"]["text"], "1 down · 3")
        self.assertEqual(out["families"][1]["pill"]["text"], "All up · 1")
        self.assertEqual(out["counts"]["down"], 1)

    def test_a_job_nobody_catalogued_still_shows(self):
        (self.ldir / "io.etherwise.v3.brand-new.plist").write_text(plist_xml("io.etherwise.v3.brand-new"))
        out = self.read([], [_src("orphan_src", "orphan_task")])
        fam = out["families"][0]
        self.assertEqual(fam["id"], "other")
        ids = {r["id"]: r for r in fam["rows"]}
        self.assertEqual(ids["plist:io.etherwise.v3.brand-new"]["state"], "check")
        self.assertIn("source:orphan_src", ids)


# ══════════════════════════════════════════════════════════════════════════════
# 4. client automations — the same numbers as Home
# ══════════════════════════════════════════════════════════════════════════════
class TestAutomations(StatesCase):
    def incident(self, iid, client_id, name, since, resolved=None, automation="Scenario"):
        z = lambda dt: dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")  # noqa: E731
        with db.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO ops_incidents (id, client_id, ops_client_id, client_name, automation_name,"
                " service_ref, state, since, resolved_at, top_error, ops_url, first_seen_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (iid, client_id, "o-" + name, name, automation, "make:" + iid,
                 "resolved" if resolved else "failing", z(since), z(resolved) if resolved else None,
                 "DataError", "https://ops.etherwise.io/c/x", utc_naive(since), utc_naive(since)))

    def seed(self, now):
        self.incident("1", "acme", "Acme Ops", now - timedelta(days=3))              # stuck
        self.incident("2", "acme", "Acme Ops", now - timedelta(hours=5))             # new
        self.incident("3", None, "Openlaw GmbH", now - timedelta(days=9))             # stuck, unmatched
        self.incident("4", "acme", "Acme Ops", now - timedelta(days=2),
                      resolved=now - timedelta(days=1, hours=20))                      # fixed in 7 d
        self.incident("5", "acme", "Acme Ops", now - timedelta(days=12),
                      resolved=now - timedelta(days=10))                               # too old

    def test_per_client_stuck_new_and_fixed(self):
        self.seed(NOW)
        conn = systems._ro(self.db_path)
        try:
            with mock.patch("core.registry.load", side_effect=RuntimeError("no registry")):
                a = systems.automations(conn, NOW)
        finally:
            conn.close()
        self.assertTrue(a["available"])
        self.assertEqual((a["open"], a["stuck"], a["new"], a["fixed_7d"]), (3, 2, 1, 1))
        self.assertEqual(a["median_hours_to_fix"], 4.0)
        by = {c["name"]: c for c in a["clients"]}
        self.assertEqual((len(by["Acme Ops"]["stuck"]), len(by["Acme Ops"]["new"]),
                          len(by["Acme Ops"]["fixed_7d"])), (1, 1, 1))
        self.assertFalse(by["Openlaw GmbH"]["matched"])
        self.assertEqual(a["unmatched"], 1)

    def test_the_registry_names_the_client(self):
        self.seed(NOW)
        reg = mock.Mock()
        reg.canonical.side_effect = lambda cid: {"acme": "Acme Corp"}.get(cid)
        conn = systems._ro(self.db_path)
        try:
            with mock.patch("core.registry.load", return_value=reg):
                a = systems.automations(conn, NOW)
        finally:
            conn.close()
        names = [c["name"] for c in a["clients"]]
        self.assertIn("Acme Corp", names)
        acme = next(c for c in a["clients"] if c["name"] == "Acme Corp")
        self.assertEqual(acme["ops_name"], "Acme Ops")

    def test_the_same_counts_as_home(self):
        """One definition per number: Home's Delivery card and this card count
        stuck, new and fixed-in-7-days the same way."""
        from modules.cockpit import home
        now = datetime.now(config.TZ)
        self.seed(now)
        h = home._ops(self.db_path, now.date())["automations"]
        conn = systems._ro(self.db_path)
        try:
            a = systems.automations(conn, now)
        finally:
            conn.close()
        self.assertEqual((a["stuck"], a["new"], a["fixed_7d"]), (h["stuck"], h["new"], h["resolved_7d"]))
        self.assertEqual(a["stuck_hours"], h["stuck_hours"])

    def test_not_read_yet_is_not_measured_never_zero(self):
        conn = systems._ro(self.db_path)
        try:
            a = systems.automations(conn, NOW)
        finally:
            conn.close()
        self.assertEqual(a, {"available": False, "why": "Ops has not been read yet"})


# ══════════════════════════════════════════════════════════════════════════════
# 5. the route
# ══════════════════════════════════════════════════════════════════════════════
class TestRoute(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="systems-route-"))
        self.db_path = self.tmp / "v3.db"
        db.migrate(self.db_path)
        self.srv = server.make_server("127.0.0.1", 0, self.db_path, TOKEN)
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.t.join(timeout=5)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def get(self, path, token=TOKEN):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        if token:
            req.add_header("X-Cockpit-Token", token)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, None

    def test_routed_authed_and_whole(self):
        self.assertEqual(self.get("/api/systems", token=None)[0], 401)
        status, out = self.get("/api/systems")
        self.assertEqual(status, 200)
        rows = [r for f in out["families"] for r in f["rows"]]
        self.assertEqual(len(rows), len(systems.CATALOGUE))        # the real catalogue, no orphans
        self.assertEqual(out["total"], len(rows))
        self.assertEqual(sum(out["counts"].values()), len(rows))
        self.assertIn("automations", out)
        for r in rows:
            self.assertEqual(r["run"], bool(r["task"]) and r["task"] in actions.RERUN_JOBS
                             and not r["paused"], r["id"])

    def test_the_clock_slot_is_not_reachable_from_a_url(self):
        status, out = self.get("/api/systems?_now=2020-01-01T00:00:00%2B05:30")
        self.assertEqual(status, 200)
        self.assertFalse(out["as_of"].startswith("2020"))


# ══════════════════════════════════════════════════════════════════════════════
# 6. the page
# ══════════════════════════════════════════════════════════════════════════════
class TestThePage(unittest.TestCase):
    def test_the_view_parses_as_an_es_module(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        for rel in ("js/sections/systems_view.js", "js/sections/activity.js"):
            with tempfile.TemporaryDirectory() as td:
                mjs = Path(td) / "check.mjs"
                mjs.write_text((STATIC / rel).read_text())
                r = subprocess.run([node, "--check", str(mjs)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"{rel}: {r.stderr[:400]}")

    def test_grouped_is_the_first_view_and_the_old_ones_stay(self):
        src = (STATIC / "js" / "sections" / "activity.js").read_text()
        self.assertIn('from "./systems_view.js"', src)
        tabs = src[src.index("tabs: [{ id: \"systems\""):]
        for label in ('label: "Systems"', 'label: "Run log"', 'label: "AI spend"',
                      'label: "Health (old list)"', 'label: "All jobs (old list)"'):
            self.assertIn(label, tabs[:600])
        self.assertIn('storageKey: "ew_cockpit_systems_view"', src)   # first visit lands on it
        self.assertIn('asked === "health"', src)                      # old links still land well
        self.assertIn("/api/systems", src)

    def test_run_is_the_allowlisted_rerun_and_nothing_sends(self):
        src = (STATIC / "js" / "sections" / "systems_view.js").read_text()
        self.assertIn('import { runButton } from "./upwork.js";', src)
        for m in re.findall(r'^import .* from "([^"]+)";', src, flags=re.M):
            self.assertTrue(m.startswith("../") or m.startswith("./"), m)
        self.assertNotIn("/api/send", src)
        self.assertNotIn("send_message", src)
        up = (STATIC / "js" / "sections" / "upwork.js").read_text()
        self.assertIn('ctx.post("/api/rerun", { task })', up)

    def test_the_stylesheet_is_linked_after_money_and_uses_tokens_only(self):
        html = (STATIC / "index.html").read_text()
        a, b = html.index("/static/css/money2.css"), html.index("/static/css/systems.css")
        self.assertLess(a, b)
        css = (STATIC / "css" / "systems.css").read_text()
        body = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(", body),
                          "colours come from tokens.css only")
        for sel in re.findall(r"^\s*([.#][^{]+)\{", body, flags=re.M):
            for part in sel.split(","):
                self.assertTrue(part.strip().startswith(".sy"), part)


if __name__ == "__main__":
    unittest.main()
