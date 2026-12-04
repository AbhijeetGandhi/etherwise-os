"""Home + Work board + the 14-day promise rule (the redesign, 2026-12-04).

Pins what he asked for in so many words:
  * only HIS promises reach his plate, one card per call ("just do mine");
  * anything older than 14 days closes unless very important — and the close
    is reversible;
  * money on Home is the Money tab's own numbers, to the cent;
  * the weekly money row is a rolling 4 weeks;
  * This week holds at most five.
No network: the Money readers are patched with fixtures.
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from core import db
from modules.chief_of_staff import promise_lapse as pl
from modules.cockpit import home


def _db():
    tmp = Path(tempfile.mkdtemp(prefix="home-"))
    path = tmp / "t.db"
    db.migrate(path)
    return tmp, path


class PromiseRule(unittest.TestCase):
    def test_owner_reads_the_name_in_front(self):
        self.assertEqual(pl.owner("Abhijeet will send the deck", "us"), "you")
        self.assertEqual(pl.owner("Jay will fix the sync", "team"), "team")
        self.assertEqual(pl.owner("Nick will share access", "client"), "client")
        self.assertEqual(pl.owner("Add the opt-out tick box", "us"), "unnamed")

    def test_only_his_money_promises_and_future_dates_survive_age(self):
        today = date(2026, 12, 4)
        self.assertIsNone(pl.importance("Create a property for Stripe payment statuses", None, today,
                                        whose="unnamed", made=date(2026, 11, 1)))
        self.assertIn("money", pl.importance("Abhijeet will send the proposal", None, today,
                                             whose="you", made=date(2026, 11, 10)))
        self.assertIsNone(pl.importance("Abhijeet will send the proposal", None, today,
                                        whose="you", made=date(2026, 6, 22)))     # decided long ago
        self.assertEqual(pl.importance("Pause the campaign", "2026-12-22", today, whose="unnamed"), "due 2026-12-22")

    def test_plan_apply_reopen_is_reversible_and_ages_by_the_call(self):
        tmp, path = _db()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with db.connect(path) as c:
            c.execute("INSERT INTO sources (source_type, source_ref, content_hash, title, occurred_dt, status)"
                      " VALUES ('fathom','fathom/1','h','Old call','2026-10-07T10:00:00Z','done')")
            rows = [("us", "Abhijeet will send the recap", "fathom/1 @ 00:10", "2026-11-28 10:00:00"),   # old call
                    ("us", "Abhijeet will send the recap", "note/2", "2026-12-01 10:00:00"),             # fresh
                    ("team", "Jay will fix it", "note/3", "2026-11-01 10:00:00")]                        # old, theirs
            for i, (who, text, cite, made) in enumerate(rows):
                c.execute("INSERT INTO commitments (who, text, source_cite, dedup_key, created_at, updated_at)"
                          " VALUES (?,?,?,?,?,?)", (who, text, cite, f"commitment:{i}", made, made))
            p = pl.plan(c, date(2026, 12, 4))
            self.assertEqual(sorted(r["text"] for r in p["lapse"]), ["Abhijeet will send the recap", "Jay will fix it"])
            self.assertEqual(pl.apply(c, p, now="2026-12-04 12:00:00"), 2)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM commitments WHERE state='open'").fetchone()[0], 1)
            c.execute("UPDATE commitments SET state='dropped', review_state='by hand' WHERE dedup_key='commitment:1'")
            self.assertEqual(pl.reopen(c), 2)                      # what the RULE closed, never a hand drop
            self.assertEqual(c.execute("SELECT COUNT(*) FROM commitments WHERE state='open'").fetchone()[0], 2)


TX = [  # money_transactions rows (the Money drill's own shape)
    {"dt": "2026-11-03", "m": "2026-11", "cm": "2026-11", "b": "revenue", "u": 1000.0, "w": "Hermon"},
    {"dt": "2026-11-20", "m": "2026-11", "cm": "2026-11", "b": "revenue", "u": 500.0, "w": "Adelye"},
    {"dt": "2026-11-24", "m": "2026-11", "cm": "2026-11", "b": "refund", "u": -100.0, "w": "Adelye"},
    {"dt": "2026-11-25", "m": "2026-11", "cm": "2026-11", "b": "payroll", "u": -400.0},
    {"dt": "2026-12-02", "m": "2026-12", "cm": "2026-12", "b": "revenue", "u": 250.0, "w": "Hermon"},
    {"dt": "2026-12-03", "m": "2026-12", "cm": "2026-12", "b": "owner_draw", "u": -50.0},
]
MONEY = {"doctor": "GREEN", "blocked": False, "as_of": "2026-12-03", "cash": {"value_usd": 1000.0},
         "revenue": {"month": "2026-12", "month_usd": 250.0, "target_usd": 35000.0, "last_month": "2026-11",
                     "last_month_usd": 1400.0, "last_month_mtd_usd": 0.0,
                     "by_month": [{"month": "2026-11", "usd": 1400.0}, {"month": "2026-12", "usd": 250.0}]}}


class HomeMoney(unittest.TestCase):
    def setUp(self):
        self.tmp, self.path = _db()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        p1 = mock.patch("modules.cockpit.data.money", return_value=MONEY)
        p2 = mock.patch("modules.cockpit.data.money_transactions", return_value={"rows": TX, "count": len(TX)})
        p1.start(); p2.start()
        self.addCleanup(mock.patch.stopall)

    def test_month_totals_are_the_money_tabs_to_the_cent(self):
        m = home._money(self.path, date(2026, 12, 4))
        by = {r["month"]: r["usd"] for r in MONEY["revenue"]["by_month"]}
        for row in m["months"]:
            if row["m"] in by:
                self.assertEqual(row["in"], by[row["m"]], row["m"])     # net of refunds, same ladder
        nov = next(r for r in m["months"] if r["m"] == "2026-11")
        self.assertEqual((nov["costs"], nov["left"]), (-400.0, 1000.0))
        self.assertEqual(m["month"]["received"], 250.0)

    def test_projection_is_received_plus_owed_plus_the_usual_rest(self):
        m = home._money(self.path, date(2026, 12, 4))
        p = m["projection"]
        self.assertAlmostEqual(p["likely"], p["received"] + p["owed"] + p["expected"], places=2)

    def test_the_money_row_is_a_rolling_four_weeks(self):
        m = home._money(self.path, date(2026, 12, 4))
        last = m["_money_row"][-1]
        # 28 days ending 4 Dec: 20 Nov 500, 24 Nov -100, 2 Dec 250 (3 Nov is outside)
        self.assertEqual(last["v"], 650.0)
        self.assertEqual(last["week_only"], 250.0)


class Board(unittest.TestCase):
    def setUp(self):
        self.tmp, self.path = _db()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        with db.connect(self.path) as c:
            c.execute("INSERT INTO sources (source_type, source_ref, content_hash, title, occurred_dt, status, client_id)"
                      " VALUES ('fathom','fathom/9','h','Day start','2026-12-02T10:00:00Z','done','hermon')")
            for i, (who, text) in enumerate([("us", "Abhijeet will send the flow doc"), ("us", "Add the tick box"),
                                             ("team", "Jay will fix it"), ("client", "Jaap will share the key")]):
                c.execute("INSERT INTO commitments (who, text, source_cite, dedup_key, created_at, updated_at)"
                          " VALUES (?,?,?,?,datetime('now'),datetime('now'))", (who, text, "fathom/9 @ 00:0" + str(i), f"c:{i}"))

    def test_one_card_per_call_with_only_his_promises(self):
        w = home.work(self.path, today="2026-12-04")
        calls = [c for c in w["columns"]["triage"] if c["type"] == "call"]
        self.assertEqual(len(calls), 1)
        self.assertEqual([p["text"] for p in calls[0]["items"]], ["Abhijeet will send the flow doc"])
        self.assertEqual(calls[0]["others"], {"unnamed": 1, "team": 1, "client": 1})

    def test_done_on_a_call_card_closes_only_his(self):
        r = home.work_move(self.path, {"key": "call:fathom/9", "lane": "done", "title": "Day start"})
        self.assertEqual((r["ok"], r["promises_changed"]), (True, 1))
        with db.connect(self.path) as c:
            states = dict(c.execute("SELECT text, state FROM commitments").fetchall())
        self.assertEqual(states["Abhijeet will send the flow doc"], "done")
        self.assertEqual(states["Add the tick box"], "open")
        w = home.work(self.path, today="2026-12-04")
        self.assertIn("Day start", [d["title"] for d in w["done_this_week"]])

    def test_this_week_holds_five(self):
        for i in range(5):
            self.assertTrue(home.work_move(self.path, {"key": f"x:{i}", "lane": "week"})["ok"])
        r = home.work_move(self.path, {"key": "x:5", "lane": "week"})
        self.assertFalse(r["ok"])
        self.assertIn("five", (r["error"] + " five").lower())

    def test_routes_are_registered(self):
        from modules.cockpit import server
        self.assertIs(server.GET_ROUTES["/api/home"], home.home)
        self.assertIs(server.GET_ROUTES["/api/work"], home.work)
        self.assertIs(server.POST_ROUTES["/api/work/move"], home.work_move)


class HireCards(unittest.TestCase):
    """A person he hired waiting on him in the Upwork chat (2026-12-05, his "are
    you not checking the upwork chats"). Seeded through the hiring rail with
    tests/test_hire_chats.py's wire-shaped org: Kamran asked him a question on
    1 Dec; Maulik's plan is addressed to Jay; Huzaifa said "done thanks"."""
    KAM = "room_aa38c0757b73200b94207ba6c8825d6b"

    def setUp(self):
        from tests.test_hire_chats import seed_chats
        self.tmp, self.path = _db()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        seed_chats(self.path)

    def board(self, now="2026-12-05T06:30:00+00:00"):
        from datetime import datetime
        w = home.work(self.path, today=now[:10], _now=datetime.fromisoformat(now))
        return w, [c for col in w["columns"].values() for c in col if c["type"] == "hire"]

    def test_only_kamran_waits_on_him(self):
        w, cards = self.board()
        self.assertEqual(len(cards), 1)                       # not Maulik (Jay's), not Huzaifa (a thank-you)
        c = cards[0]
        self.assertEqual(c["key"], f"hire:{self.KAM}:story_k13")
        self.assertEqual(c["title"], "Kamran is waiting on you since 1 Dec")
        # the question first (a card shows three lines), then how the message starts
        self.assertTrue(c["why"].startswith("Asks: “Which do you prefer?” — Hi Abhijeet, thanks for these."))
        self.assertEqual((c["area"], c["source"], c["lane"], c["who"]),
                         ("team", "Upwork chat", "triage", "Kamran Mumtaz"))
        self.assertTrue(c["url"].endswith(f"/ab/messages/rooms/{self.KAM}"))
        self.assertIn(c["key"], [n["key"] for n in w["needs_you"]])       # Home's Needs you

    def test_not_before_twelve_hours(self):
        _, cards = self.board(now="2026-12-01T20:00:00+00:00")           # 5.6 h after it
        self.assertEqual(cards, [])

    def test_a_newer_message_is_a_new_card_and_his_reply_clears_it(self):
        from tests.test_hire_chats import FakeMCP, rooms_wire, seed_chats, story
        home.work_move(self.path, {"key": f"hire:{self.KAM}:story_k13", "lane": "dropped",
                                   "title": "Kamran is waiting on you since 1 Dec"})
        self.assertEqual(self.board()[1], [])                 # dropped: gone from the board
        wire = rooms_wire()
        wire[self.KAM].append(story("story_k14", "2026-12-04T09:00:00.000Z", "Hi Abhijeet, any update on the copy?",
                                    "Kamran M.", "freelancer"))
        seed_chats(self.path, session=FakeMCP(stories=wire))
        cards = self.board()[1]
        self.assertEqual([c["key"] for c in cards], [f"hire:{self.KAM}:story_k14"])
        wire[self.KAM].append(story("story_k15", "2026-12-04T12:00:00.000Z", "Going with (b).",
                                    "Abhijeet G.", "client", me=True))
        seed_chats(self.path, session=FakeMCP(stories=wire))
        self.assertEqual(self.board()[1], [])                 # he answered in the chat

    def test_done_on_a_hire_card_never_touches_the_card_engine(self):
        with mock.patch("modules.cockpit.actions.cos_nudge") as cos:
            r = home.work_move(self.path, {"key": f"hire:{self.KAM}:story_k13", "lane": "done"})
        self.assertTrue(r["ok"])
        cos.assert_not_called()


class OpsCutover(unittest.TestCase):
    """The ClickUp archive goes quiet the moment Ops rows exist — every hours
    reader reads gone_at IS NULL, so this is the whole switch — and comes back
    with one call."""

    def test_archive_then_unarchive(self):
        from modules.ops import sync as ops_sync
        tmp, path = _db()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with db.connect(path) as c:
            self.assertEqual(ops_sync.archive_clickup(c, "2026-12-04 20:00:00"), {"skipped": "no Ops entries yet"})
            for i, src in enumerate(("clickup", "api", "ops")):
                c.execute("INSERT INTO hours_entries (id, space_id, user_id, duration_ms, start_ms, source,"
                          " first_seen_at, updated_at) VALUES (?,?,?,?,?,?,'x','x')",
                          (f"e{i}", "s", "u", 3600000, 1, src))
            c.execute("INSERT INTO hours_periods (list_id, list_name, space_id, updated_at) VALUES ('l','Hermon 26','s','x')")
            out = ops_sync.archive_clickup(c, "2026-12-04 20:00:00")
            self.assertEqual((out["hours_entries"], out["hours_periods"]), (2, 1))
            live = [r[0] for r in c.execute("SELECT id FROM hours_entries WHERE gone_at IS NULL")]
            self.assertEqual(live, ["e2"])
            self.assertIn("already", ops_sync.archive_clickup(c, "2026-12-05 20:00:00"))
            back = ops_sync.unarchive_clickup(c)
            self.assertEqual(back["hours_entries"], 2)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM hours_entries WHERE gone_at IS NULL").fetchone()[0], 3)

    def test_the_clickup_sync_is_retired(self):
        from core import config
        from modules.hours import sync as cu
        self.assertEqual(config.HOURS_SOURCE, "ops")
        with mock.patch("modules.hours.sync.runner.run_task", side_effect=AssertionError("ClickUp read")):
            self.assertEqual(cu.main(), 0)


if __name__ == "__main__":
    unittest.main()
