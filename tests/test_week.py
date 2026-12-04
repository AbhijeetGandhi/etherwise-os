"""Week — "how did the week go?" (the cockpit redesign, phase 3, 2026-12-05).

Pins what the page promises:
  * the scorecard IS Home's (home.scorecard, the builder home() itself uses), so
    the two pages show the same rows and values for the same weeks;
  * the five lines are written from those values — every figure on a line is
    the scorecard's figure for that week;
  * a number not measured for a week says "—", never 0;
  * ?week= is a Monday that has started; anything else is a 200 carrying
    {"error"}, and no ?week= is the last complete week;
  * decisions waiting on him: an item stays until a later entry on the same
    subject rules on it or restates what still waits (fixtures shaped like the
    real business/STRATEGY.md entries), each with the file + line it is on;
  * bin/week-review writes the review once and never replaces it unasked.
No network: the Money readers and the Upwork/LinkedIn readers are patched.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import shutil
import tempfile
import threading
import unittest
import urllib.request
from datetime import date
from pathlib import Path
from unittest import mock

from core import db
from modules.cockpit import home, server, week

ROOT = Path(__file__).resolve().parents[1]
TODAY = "2026-12-05"                  # a Saturday: this week began 30 Nov, the last full one 23 Nov
LAST, THIS = "2026-11-23", "2026-11-30"

TX = [  # money_transactions rows (the Money drill's own shape)
    {"dt": "2026-10-20", "m": "2026-10", "cm": "2026-10", "b": "revenue", "u": 2000.0, "w": "Hermon"},
    {"dt": "2026-11-03", "m": "2026-11", "cm": "2026-11", "b": "revenue", "u": 1000.0, "w": "Hermon"},
    {"dt": "2026-11-20", "m": "2026-11", "cm": "2026-11", "b": "revenue", "u": 500.0, "w": "Adelye"},
    {"dt": "2026-11-24", "m": "2026-11", "cm": "2026-11", "b": "refund", "u": -100.0, "w": "Adelye"},
    {"dt": "2026-11-26", "m": "2026-11", "cm": "2026-11", "b": "revenue", "u": 1250.5, "w": "Horizons"},
    {"dt": "2026-11-25", "m": "2026-11", "cm": "2026-11", "b": "payroll", "u": -400.0},
    {"dt": "2026-12-02", "m": "2026-12", "cm": "2026-12", "b": "revenue", "u": 250.0, "w": "Hermon"},
]
MONEY = {"doctor": "GREEN", "blocked": False, "as_of": "2026-12-04", "cash": {"value_usd": 1000.0},
         "revenue": {"month": "2026-12", "month_usd": 250.0, "target_usd": 35000.0, "last_month": "2026-11",
                     "last_month_usd": 2650.5, "last_month_mtd_usd": 0.0,
                     "by_month": [{"month": "2026-11", "usd": 2650.5}, {"month": "2026-12", "usd": 250.0}]}}
FACTS = [  # proposal_funnel facts: sent (UTC), kind, replied + reply lag in hours
    {"k": "cold", "sent": "2026-10-06T09:00:00Z"},
    {"k": "cold", "sent": "2026-11-24T09:00:00Z"},
    {"k": "invite", "sent": "2026-11-25T09:00:00Z", "rep": True, "rl": 30},
    {"k": "cold", "sent": "2026-12-01T09:00:00Z"},
]


def _db():
    tmp = Path(tempfile.mkdtemp(prefix="week-"))
    path = tmp / "t.db"
    db.migrate(path)
    return tmp, path


def _seed(path):
    """Ops hours, tasks and incidents; one open invoice."""
    ms = 3_600_000
    with db.connect(path) as c:
        hours = [("e1", "2026-11-17", "hermon", "Hermon", 10), ("e2", "2026-11-24", "hermon", "Hermon", 6),
                 ("e3", "2026-11-25", "adelye", "Adelye", 3.5), ("e4", "2026-12-01", "hermon", "Hermon", 2)]
        for i, (eid, day, cid, space, h) in enumerate(hours):
            c.execute("INSERT INTO hours_entries (id, space_id, space_name, client_id, user_id, duration_ms, start_ms,"
                      " work_day, source, first_seen_at, updated_at) VALUES (?,?,?,?,?,?,?,?,'ops','x','x')",
                      (eid, "s" + cid, space, cid, "u1", int(h * ms), 1 + i, day))
        # tasks: done on 25 Nov 12:00 IST (= 06:30 UTC) and on 1 Dec
        for tid, closed in (("t1", 1795588200000), ("t2", 1796106600000)):
            c.execute("INSERT INTO hours_tasks (id, space_id, source, status_code, closed_ms, first_seen_at, updated_at)"
                      " VALUES (?,?, 'ops', 'done', ?, 'x', 'x')", (tid, "s", closed))
        inc = [  # (id, client, since UTC, resolved UTC, closed_how)
            ("i1", "hermon", "2026-11-25T10:00:00.000Z", "2026-11-26T10:00:00.000Z", "Closed after 3 clean runs"),
            ("i2", "hermon", "2026-12-01T10:00:00.000Z", None, None),
            ("i3", "adelye", "2026-12-02T04:00:00.000Z", "2026-12-02T09:00:00.000Z",
             "Closed when the automation was paused"),
        ]
        for iid, cid, since, res, how in inc:
            c.execute("INSERT INTO ops_incidents (id, client_id, client_name, automation_name, service_ref, state,"
                      " since, resolved_at, closed_how, first_seen_at, updated_at)"
                      " VALUES (?,?,?,?,?,?,?,?,?, '2026-12-04 21:20:45', 'x')",
                      (iid, cid, cid.title(), "Scenario " + iid, "make:" + iid,
                       "resolved" if res else "failing", since, res, how))
        c.execute("INSERT INTO invoices (id, provider, url, client_id, invoice_no, issued_on, due_on, amount_minor,"
                  " currency, state, first_seen_at, updated_at) VALUES ('wise:1','wise','https://wise.com/pay/r/1',"
                  " 'hermon','INV-2627-095','2026-11-25','2026-12-02',605050,'USD','open','x','x')")


STRATEGY = """# STRATEGY.md — fixture shaped like the real one
## The bets
3. **B3 — Productize one offer.**
   Pending: founder sign-off on ICP + price; Cradle demo date = launch date of the line.

## Decision log (append-only; cofounder writes, Abhijeet approves)
*Rolling: the newest ~10 STRATEGY decisions live here.*

- 2026-08-16 · **BOARD MEMO 003 issued** (business/board-memos/2026-08-16-board-memo-003.md).
  Scoreboard: Aug MTD $10,581. Queued decision: weekly 45-min founder ops slot — PENDING.
- 2026-08-27 · **BOARD MEMO 004 issued** (`business/board-memos/2026-08-27-board-memo-004.md`),
  four days late. Queued decision Q1: with capacity binding and no hire, **which client do we
  deliberately not grow this quarter?** — needed before Globaltize ramps to full width.
- 2026-11-11 · **B2/B3 — Aastha Q3 "who is the buyer": PROPOSED (awaiting founder ruling).**
  Evidence from our own deals: the owner was the buyer in 4 of 4.
- 2026-11-11 · **B2/B3 — Aastha Q3 settled (founder moved on); Q4–Q6 PROPOSED as a set.**
  Q3 final: buyer = the owner.
- 2026-11-11 · **B3/B5 — THE OFFER for the staffing niche: cofounder proposal (awaiting founder
  rulings).** Built on what is already decided. RULINGS NEEDED: plan prices; audit price; the
  guarantee; founding terms.
- 2026-08-16 · **Platform review + roadmap issued** (an older date, written lower: position decides).
- 2026-11-21 · **B2 — Aastha's numbers (WhatsApp, pasted by the founder ~02:25 IST).** She commits
  to a baseline of 10–15 comments a day.
- 2026-11-21 · **CORRECTION (founder): Aastha's "base list of 20–30 profiles" is the seed for
  CONNECTING.** What stands: at least half of all comments on owners; who posts (the login)
  still undecided by the founder; DMs drafted by her and sent by him.
- 2026-12-01 · **B5 — Kamran's copy, lists and inboxes reviewed (founder: "check all the files").**
  HEALTHCARE FIRST: cofounder agrees (settles the 16 Nov open question, pending the founder's word).
  DECISIONS put to the founder: postal address; the ONE hand-out; and the five offer rulings of 11 Nov
  plus the staffing page, now due by ≈18 Dec. Draft reply to Kamran given in chat; nothing sent.
- 2026-12-03 · **Hiring — founder decision: Huzaifa S. and Maulik J. are hired; both offers sent.**
  Onboarding list written: Claude seats and the same first brief (both FOUNDER TO CONFIRM).
- 2026-12-03 · **Hiring — both accepted (founder, same day).** Huzaifa S. and Maulik J. accepted.
  Still open with the founder: Claude seats and the same first brief (both FOUNDER TO CONFIRM), and
  the close-out owed to Bhavin R.
- 2026-12-04 · **Website redesign — homepage and staffing-page mock-ups.** Built on the canvas.
  OPEN FOR THE FOUNDER: monthly price, office address, phone, founding year.
- 2026-12-04 · **Website — second set of mock-ups: seven generalist design directions.** Seven boards.
  Open: which direction(s).
"""

MEMO = """# Board Memo 004 — week ending 2026-08-27

## The one decision on the table
**Q1: with capacity binding and no hire until revenue lands — which client do we deliberately
NOT grow this quarter?** Globaltize, TCC and Beglaubigt cannot all expand. Founder decision.

## Accountability
"""


def _business(tmp: Path, strategy: str = STRATEGY) -> Path:
    b = tmp / "business"
    (b / "board-memos").mkdir(parents=True, exist_ok=True)
    (b / "STRATEGY.md").write_text(strategy)
    (b / "board-memos" / "2026-08-16-board-memo-003.md").write_text("# Memo 003\n")
    (b / "board-memos" / "2026-08-27-board-memo-004.md").write_text(MEMO)
    return b


def _line_no(text: str, needle: str) -> int:
    return next(i for i, ln in enumerate(text.splitlines(), 1) if needle in ln)


class _Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp, self.path = _db()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        _seed(self.path)
        self.biz = _business(self.tmp)
        self.reviews = self.tmp / "reviews"
        self.reviews.mkdir()
        for p in (mock.patch("modules.cockpit.data.money", return_value=MONEY),
                  mock.patch("modules.cockpit.data.money_transactions", return_value={"rows": TX, "count": len(TX)}),
                  mock.patch("modules.cockpit.proposal_funnel.funnel", return_value={"facts": FACTS}),
                  mock.patch("modules.cockpit.linkedin.linkedin", side_effect=RuntimeError("no tracker here")),
                  mock.patch("modules.cockpit.home._registry", return_value=None)):
            p.start()
        self.addCleanup(mock.patch.stopall)

    def week(self, wk=None, today=TODAY):
        return week.week(self.path, week=wk, _today=today, _business=self.biz, _reviews=self.reviews)

    @staticmethod
    def line(p, key):
        return next(x for x in p["lines"] if x["key"] == key)

    @staticmethod
    def row(sc, key):
        return next(r for r in sc["rows"] if r["key"] == key)

    @staticmethod
    def figures(line):
        return [s["t"] for s in line["parts"] if s.get("href")]


# ══════════════════════════════════════════════════════════════════════════════
# 1. one scorecard: Home's
# ══════════════════════════════════════════════════════════════════════════════
class OneScorecard(_Fixture):
    def test_home_is_built_by_scorecard(self):
        h = home.home(self.path, today=TODAY)
        self.assertEqual(h["scorecard"], home.scorecard(self.path, TODAY, 13))
        self.assertNotIn("_money_row", h["money"])                # still popped off Home's money

    def test_week_shows_homes_values_for_the_same_weeks(self):
        h = home.home(self.path, today=TODAY)["scorecard"]
        for wk in (LAST, THIS, "2026-10-12"):
            sc = self.week(wk)["scorecard"]
            self.assertEqual(len(sc["weeks"]), 14)                  # the week + the 13 before it
            self.assertEqual(sc["weeks"][-1], wk)
            shared = [w for w in sc["weeks"] if w in h["weeks"]]
            self.assertTrue(shared)
            for r in sc["rows"]:
                hr = self.row(h, r["key"])
                for w in shared:
                    i, j = sc["weeks"].index(w), h["weeks"].index(w)
                    self.assertEqual(r["values"][i], hr["values"][j], (wk, r["key"], w))
                    if r.get("detail") and hr.get("detail"):
                        self.assertEqual(r["detail"][i], hr["detail"][j], (wk, r["key"], w))
                self.assertEqual((r["label"], r["goal"], r["unit"]), (hr["label"], hr["goal"], hr["unit"]))

    def test_only_the_week_in_progress_is_partial(self):
        self.assertTrue(self.week(THIS)["scorecard"]["partial"])
        self.assertFalse(self.week(LAST)["scorecard"]["partial"])


# ══════════════════════════════════════════════════════════════════════════════
# 2. the five lines are the scorecard's numbers
# ══════════════════════════════════════════════════════════════════════════════
class FiveLines(_Fixture):
    def test_the_five_lines_equal_the_scorecard(self):
        p = self.week()                                             # the last complete week
        self.assertEqual(p["week"]["start"], LAST)
        sc = p["scorecard"]
        self.assertEqual([x["key"] for x in p["lines"]], ["money", "owed", "sales", "delivery", "automations"])
        m = self.row(sc, "money_4w")
        f = self.figures(self.line(p, "money"))
        # that week: 24 Nov refund −100 + 26 Nov 1,250.50 = 1,150.50; the 28 days from
        # 2 Nov add 3 Nov 1,000 and 20 Nov 500
        self.assertEqual((m["detail"][-1], m["values"][-1]), (1150.5, 2650.5))
        self.assertEqual(f[:2], [week._usd(m["detail"][-1]), week._usd(m["values"][-1])])
        self.assertIn("November closed at", self.line(p, "money")["text"])
        self.assertEqual(f[2], week._usd(2650.5))                     # the month, by Money's month ladder
        up = self.line(p, "sales")
        self.assertEqual(self.figures(up)[:2], [str(self.row(sc, "proposals")["values"][-1]),
                                                str(self.row(sc, "replies")["values"][-1])])
        self.assertIn("2 proposals sent against 10 (1 cold, 1 invitation)", up["text"])
        dl = self.line(p, "delivery")
        hrs, tasks = self.row(sc, "hours")["values"], self.row(sc, "tasks")["values"]
        self.assertEqual(self.figures(dl)[:2], [f"{week._h(hrs[-1])} h", str(tasks[-1])])
        self.assertEqual((hrs[-1], hrs[-2]), (9.5, 10.0))
        self.assertIn("(10 h the week before)", dl["text"])

    def test_hours_by_client_add_up_to_the_hours_figure(self):
        p = self.week()
        self.assertAlmostEqual(sum(c["hours"] for c in p["hours_by_client"]),
                               self.row(p["scorecard"], "hours")["values"][-1], places=1)

    def test_automations_line_is_the_stuck_row(self):
        p = self.week(THIS)
        stuck = self.row(p["scorecard"], "automations_stuck")["values"][-1]
        a = p["automations"]
        self.assertEqual(stuck, a["stuck"])
        self.assertEqual(stuck, 1)                                    # i2: failing since 1 Dec
        self.assertEqual((a["new"], a["closed"], a["by_itself"]), (2, 1, 0))   # paused by hand is not "by itself"
        self.assertEqual(self.figures(self.line(p, "automations"))[0], str(stuck))
        self.assertIn("right now", self.line(p, "automations")["text"])

    def test_owed_is_a_now_figure(self):
        last = self.line(self.week(), "owed")
        self.assertTrue(last["measured"])
        self.assertIn("$6,050.50", last["text"])
        self.assertIn("#095", last["text"])
        old = self.line(self.week("2026-10-12"), "owed")
        self.assertFalse(old["measured"])
        self.assertEqual(old["parts"][0], {"t": "—", "dash": True})

    def test_this_week_so_far_says_so(self):
        p = self.week(THIS)
        self.assertTrue(p["week"]["current"])
        self.assertEqual((p["week"]["upto"], p["week"]["day"]), (TODAY, 6))
        self.assertIn("so far this week", self.line(p, "money")["text"])
        self.assertIn("December so far", self.line(p, "money")["text"])
        self.assertIn("likely month", self.line(p, "money")["text"])

    def test_every_figure_opens_a_page(self):
        pages = {"money", "home", "pipeline", "upwork", "reports", "clients", "activity"}
        for wk in (LAST, THIS):
            for ln in self.week(wk)["lines"]:
                self.assertIn(ln["go"]["page"], pages)
                for s in ln["parts"]:
                    if s.get("href"):
                        self.assertIn(s["href"]["page"], pages, (ln["key"], s))


# ══════════════════════════════════════════════════════════════════════════════
# 3. not measured is "—", never 0
# ══════════════════════════════════════════════════════════════════════════════
class NotMeasured(_Fixture):
    def test_a_week_before_the_ops_sync_shows_a_dash(self):
        p = self.week()                                             # 23–29 Nov: Ops first read 4 Dec
        self.assertIsNone(self.row(p["scorecard"], "automations_stuck")["values"][-1])
        ln = self.line(p, "automations")
        self.assertFalse(ln["measured"])
        self.assertEqual(ln["parts"][0], {"t": "—", "dash": True})
        self.assertIn("not measured", ln["text"])
        self.assertNotIn(" 0 ", ln["text"])

    def test_a_week_with_no_ops_hours_is_a_dash_not_zero(self):
        p = self.week("2026-11-02")
        self.assertIsNone(self.row(p["scorecard"], "hours")["values"][-1])
        dl = self.line(p, "delivery")
        self.assertFalse(dl["measured"])
        self.assertNotIn("0 h", dl["text"])

    def test_a_week_before_the_ledger_and_the_proposals(self):
        p = self.week("2026-09-28")                                 # ledger starts 20 Oct, proposals 6 Oct
        self.assertIsNone(self.row(p["scorecard"], "money_4w")["values"][-1])
        self.assertIsNone(self.row(p["scorecard"], "proposals")["values"][-1])
        for k in ("money", "sales", "delivery", "automations"):
            self.assertFalse(self.line(p, k)["measured"], k)
            self.assertEqual(self.line(p, k)["parts"][0], {"t": "—", "dash": True}, k)

    def test_a_real_zero_stays_zero(self):
        p = self.week("2026-10-12")                                 # proposals known since 6 Oct, none that week
        self.assertEqual(self.row(p["scorecard"], "proposals")["values"][-1], 0)
        self.assertIn("0 proposals sent", self.line(p, "sales")["text"])


# ══════════════════════════════════════════════════════════════════════════════
# 4. which week
# ══════════════════════════════════════════════════════════════════════════════
class WhichWeek(_Fixture):
    def test_default_is_the_last_complete_week(self):
        for today, want in (("2026-12-05", LAST), ("2026-12-06", LAST), ("2026-12-07", THIS)):
            self.assertEqual(week.pick_week(None, date.fromisoformat(today)), (date.fromisoformat(want), None))

    def test_a_bad_week_is_an_error_not_an_empty_page(self):
        for bad, words in (("2026-12-01", "Tuesday"), ("2026-12-07", "not started"), ("lol", "YYYY-MM-DD"),
                           ("2026-02-30", "not a date"), ("2022-12-26", "earliest")):
            out = self.week(bad)
            self.assertIn("error", out, bad)
            self.assertIn(words, out["error"], bad)
            self.assertNotIn("lines", out, bad)
            self.assertEqual(out["nav"]["last_complete"], LAST)

    def test_nav_walks_both_ways_but_not_past_this_week(self):
        n = self.week(LAST)["nav"]
        self.assertEqual((n["prev"], n["next"], n["this_week"]), ("2026-11-16", THIS, THIS))
        self.assertIsNone(self.week(THIS)["nav"]["next"])

    def test_route_and_param(self):
        self.assertIs(server.GET_ROUTES["/api/week"], week.week)
        self.assertIn("week", server.QUERY_PARAMS)

    def test_over_http_a_bad_week_is_a_200_with_error(self):
        httpd = server.make_server("127.0.0.1", 0, self.path, "tok")
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        req = urllib.request.Request(f"http://127.0.0.1:{httpd.server_address[1]}/api/week?week=2026-12-01&_today=2020-01-06",
                                     headers={"X-Cockpit-Token": "tok"})
        with urllib.request.urlopen(req, timeout=10) as r:
            self.assertEqual(r.status, 200)
            body = json.loads(r.read())
        self.assertIn("Tuesday", body["error"])
        self.assertNotIn("2020-01-06", json.dumps(body))           # the clock slot is not reachable


# ══════════════════════════════════════════════════════════════════════════════
# 5. decisions waiting on you
# ══════════════════════════════════════════════════════════════════════════════
class Decisions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="week-dec-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def read(self, strategy=STRATEGY):
        return week.decisions(_business(self.tmp, strategy), date(2026, 12, 5))

    def test_a_resolved_item_goes_and_an_unresolved_one_stays(self):
        d = self.read()
        self.assertIsNone(d["error"])
        texts = " || ".join(i["text"] for i in d["items"])
        # resolved: Aastha Q3 (a later "Aastha Q3 settled"), the offer (restated by the B5 entry),
        # memo 003's ops slot (memo 004 queued its own), the hire's FOUNDER TO CONFIRM (restated)
        self.assertNotIn("who is the buyer", texts)
        self.assertNotIn("plan prices", texts)
        self.assertNotIn("ops slot", texts)
        self.assertEqual(sum("Claude seats" in i["text"] for i in d["items"]), 1)
        # unresolved
        for want in ("who posts (the login) still undecided by the founder",
                     "postal address; the ONE hand-out; and the five offer rulings of 11 Nov plus the staffing page",
                     "HEALTHCARE FIRST: cofounder agrees",
                     "Claude seats and the same first brief (both FOUNDER TO CONFIRM), and the close-out owed to Bhavin R.",
                     "monthly price, office address, phone, founding year",
                     "which client do we deliberately NOT grow this quarter?"):
            self.assertIn(want, texts)
        self.assertEqual(len(d["items"]), 6)
        self.assertEqual(d["found"] - d["settled"], 6)

    def test_an_entry_that_only_reports_does_not_settle(self):
        """The second website entry rules on nothing and lists nothing waiting,
        so the first one's open list stands."""
        site = [i for i in self.read()["items"] if "website" in i["tags"]]
        self.assertEqual(len(site), 1)
        self.assertIn("monthly price", site[0]["text"])

    def test_each_item_says_its_file_and_line(self):
        d = self.read()
        by = {i["text"][:18]: i for i in d["items"]}
        login = next(i for i in d["items"] if "who posts" in i["text"])
        self.assertEqual(login["file"].split("/")[-1], "STRATEGY.md")
        self.assertEqual(login["line"], _line_no(STRATEGY, "who posts (the login)"))
        self.assertEqual(login["date"], "2026-11-21")
        self.assertEqual(login["tags"], ["b2"])                     # a CORRECTION is about the entry it corrects
        kam = next(i for i in d["items"] if i["text"].startswith("postal address"))
        self.assertEqual(kam["line"], _line_no(STRATEGY, "DECISIONS put to the founder"))
        hc = next(i for i in d["items"] if i["text"].startswith("HEALTHCARE"))
        self.assertEqual(hc["line"], _line_no(STRATEGY, "HEALTHCARE FIRST"))
        self.assertTrue(by)

    def test_the_memo_and_its_log_entry_are_one_item(self):
        d = self.read()
        q1 = [i for i in d["items"] if "grow this quarter" in i["text"]]
        self.assertEqual(len(q1), 1)
        self.assertTrue(q1[0]["file"].endswith("2026-08-27-board-memo-004.md"))
        self.assertEqual(q1[0]["line"], _line_no(MEMO, "**Q1:"))
        self.assertEqual(q1[0]["also"], [{"file": q1[0]["also"][0]["file"], "line": _line_no(STRATEGY, "Queued decision Q1")}])

    def test_a_ruling_on_the_memo_closes_it(self):
        ruled = STRATEGY + ("- 2026-12-05 · **BOARD — Q1 answered (founder): Beglaubigt waits until January.**\n"
                            "  Ruled in session.\n")
        self.assertFalse([i for i in self.read(ruled)["items"] if "grow this quarter" in i["text"]])

    def test_markers_outside_the_log_are_not_decisions(self):
        self.assertFalse([i for i in self.read()["items"] if "ICP + price" in i["text"]])

    def test_newest_first_with_ages(self):
        items = self.read()["items"]
        self.assertEqual([i["date"] for i in items], sorted((i["date"] for i in items), reverse=True))
        self.assertEqual(items[-1]["age_days"], (date(2026, 12, 5) - date(2026, 8, 27)).days)

    def test_an_unreadable_log_is_an_error_not_nothing_waiting(self):
        d = week.decisions(self.tmp / "nowhere", date(2026, 12, 5))
        self.assertEqual(d["items"], [])
        self.assertIn("cannot read", d["error"])

    def test_the_real_log_reads(self):
        """The real file: no error, and every item points at a line that exists."""
        real = week.BUSINESS_DIR / "STRATEGY.md"
        if not real.exists():
            self.skipTest("no business/STRATEGY.md on this machine")
        d = week.decisions(week.BUSINESS_DIR, date(2026, 12, 5))
        self.assertIsNone(d["error"])
        n = len(real.read_text().splitlines())
        for i in d["items"]:
            if i["file"].endswith("STRATEGY.md"):
                self.assertTrue(1 <= i["line"] <= n, i)


# ══════════════════════════════════════════════════════════════════════════════
# 6. the Sunday snapshot: bin/week-review
# ══════════════════════════════════════════════════════════════════════════════
def _bin():
    loader = importlib.machinery.SourceFileLoader("week_review_bin", str(ROOT / "bin" / "week-review"))
    spec = importlib.util.spec_from_loader("week_review_bin", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class Snapshot(_Fixture):
    def test_markdown_is_the_page(self):
        p = self.week()
        md = week.markdown(p)
        self.assertTrue(md.startswith("# Week of 23–29 Nov 2026"))
        for i, ln in enumerate(p["lines"], 1):
            self.assertIn(f"{i}. **{ln['head']}.**", md)
        self.assertIn("**23 Nov**", md)                             # the week's own column
        self.assertIn("| Money in, last 4 weeks |", md)
        self.assertIn("## Decisions waiting on you", md)
        self.assertIn(":" + str(_line_no(STRATEGY, "who posts (the login)")) + "`", md)
        self.assertIn("(http://127.0.0.1:", md)                     # figures link into the cockpit

    def test_the_page_finds_a_saved_review(self):
        (self.reviews / f"{LAST}.md").write_text("# Week of 23–29 Nov 2026\n")
        s = self.week()["snapshot"]
        self.assertTrue(s["exists"])
        self.assertIn("# Week of", s["markdown"])
        self.assertFalse(self.week(THIS)["snapshot"]["exists"])

    def test_write_once_then_only_with_force(self):
        mod = _bin()
        target = self.reviews / f"{LAST}.md"
        with mock.patch.object(week, "REVIEWS_DIR", self.reviews), \
                mock.patch.object(week, "BUSINESS_DIR", self.biz), \
                mock.patch("modules.cockpit.home._today", side_effect=lambda t=None: date.fromisoformat(TODAY)):
            self.assertEqual(mod.main(["--write", "--week", LAST, "--db", str(self.path)]), 0)
            first = target.read_text()
            self.assertTrue(first.startswith("# Week of 23–29 Nov 2026"))
            target.write_text(first + "\nhand note\n")
            self.assertEqual(mod.main(["--write", "--week", LAST, "--db", str(self.path)]), 0)
            self.assertIn("hand note", target.read_text())          # a record is never replaced unasked
            self.assertEqual(mod.main(["--write", "--week", LAST, "--force", "--db", str(self.path)]), 0)
            self.assertNotIn("hand note", target.read_text())
            self.assertEqual(mod.main(["--week", "2026-12-01", "--db", str(self.path)]), 2)
        with db.connect(self.path) as c:
            runs = [r["status"] for r in c.execute("SELECT status FROM runs WHERE task_name='week_review' ORDER BY id")]
        self.assertEqual(runs, ["completed", "skipped_empty", "completed"])

    def test_the_plist_is_monday_seven(self):
        import plistlib
        d = plistlib.loads((ROOT / "launchd" / "io.etherwise.v3.week-review.plist").read_bytes())
        self.assertEqual(d["Label"], "io.etherwise.v3.week-review")
        self.assertEqual(d["StartCalendarInterval"], {"Weekday": 1, "Hour": 7, "Minute": 0})
        self.assertEqual(d["ProgramArguments"][1:], ["bin/week-review", "--write"])
        self.assertFalse(d["RunAtLoad"])


if __name__ == "__main__":
    unittest.main()
