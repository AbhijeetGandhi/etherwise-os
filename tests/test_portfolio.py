"""Clients › Portfolio and the page per client (the cockpit redesign, phase 2,
2026-12-04 — modules/cockpit/portfolio.py).

Pins what he asked for and the laws it lives under:
  * health is EXPLAINABLE — every word carries the reasons that produced it —
    and follows his rule of 27 Aug 2026: receipts alone never make a client
    "at risk"; a drop in payments is Watch at most and says "check invoices
    and hours";
  * one definition per number: the money is the Money tab's own rows, to the
    cent; the 90-day share is Home's "Who pays you"; owed is invoices.owed();
  * "—" is not measured, 0 is a real zero (no Ops -> None, never 0);
  * only HIS promises are listed on a client page, the rest counted;
  * the doctor gate hides every figure on RED; an unknown client is a clean
    error, never a 500; `today` can never be set from a URL.
No network: the Money readers, the registry and Sales' lifecycle are fixtures.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
import urllib.request
from datetime import date
from pathlib import Path
from unittest import mock

from core import db, registry
from modules.cockpit import portfolio as P

TODAY = "2026-12-04"

REG = registry.loads_registry("""\
clients:
  -
    id: hermon
    name: Hermon
    aliases:
      - Consulting Systems B.V.
  -
    id: adelye
    name: Adelye
  -
    id: horizons-aba
    name: Horizons ABA
  -
    id: newco
    name: NewCo
    kind: client
  -
    id: quietco
    name: QuietCo
  -
    id: oldco
    name: OldCo
  -
    id: formerco
    name: FormerCo
    kind: former
  -
    id: refco
    name: RefCo
    found_via: referral
    referred_by: hermon
""")


def _r(dt, u, w=None, b="revenue", s="Wise-mail", d="payment"):
    row = {"dt": dt, "m": dt[:7], "cm": dt[:7], "b": b, "u": u, "s": s, "t": "", "d": d}
    if w:
        row["w"] = w
    return row


def _tx():
    rows = []
    # Hermon: every 14 days since March, $4,000 — a steady client
    for d in ("2026-03-05", "2026-03-19", "2026-04-02", "2026-04-16", "2026-04-30", "2026-05-14",
              "2026-05-28", "2026-06-11", "2026-06-25", "2026-07-09", "2026-07-23", "2026-08-06",
              "2026-08-20", "2026-09-03", "2026-09-17", "2026-10-01", "2026-10-15", "2026-10-29",
              "2026-11-12"):
        rows.append(_r(d, 4000.0, "Hermon"))
    rows.append(_r("2026-11-20", -250.0, "Hermon", b="refund", d="refund"))     # net of refunds
    # Adelye: $3,000 a month until August, then one small payment — a DROP
    for d in ("2026-03-10", "2026-04-10", "2026-05-10", "2026-06-10", "2026-07-10", "2026-08-10"):
        rows.append(_r(d, 3000.0, "Adelye"))
    rows.append(_r("2026-11-27", 650.0, "Adelye"))
    # Horizons: one recent payment
    rows.append(_r("2026-11-18", 1200.0, "Horizons ABA"))
    # QuietCo: paid until late September, nothing since, no work, no contact
    rows.append(_r("2026-09-20", 800.0, "QuietCo"))
    # OldCo: paid a year ago — a past client (win-back, not the groups)
    rows.append(_r("2025-11-01", 5000.0, "OldCo"))
    # FormerCo: paid recently-ish but marked former
    rows.append(_r("2026-09-25", 900.0, "FormerCo"))
    # a payer the registry does not hold, paid this week
    rows.append(_r("2026-11-30", 300.0, "Somebody Unknown", s="Upwork-MCP"))
    # revenue nobody could name, and a cost that is not revenue at all
    rows.append(_r("2026-11-15", 99.0, None, s="IDFC"))
    rows.append(_r("2026-11-25", -1500.0, None, b="payroll", s="IDFC"))
    return rows


TX = _tx()
MONEY = {"doctor": "GREEN", "blocked": False, "as_of": "2026-12-03", "cash": {"value_usd": 1000.0},
         "revenue": {"month": "2026-12", "month_usd": 0.0, "target_usd": 35000.0, "last_month": "2026-11",
                     "last_month_usd": 0.0, "last_month_mtd_usd": 0.0, "by_month": []}}
LIFECYCLE = {"rows": [{"key": "hermon", "origin": {"words": "an Upwork invitation", "how": "invite",
                                                  "first_met": "2025-02-20"}, "referred": ["RefCo"]}],
             "winback": {"top": [{"key": "oldco", "name": "OldCo", "paid_usd": 5000.0, "quiet_days": 398}]}}
FLIGHT = {"available": True, "milestones": {"open": [
    {"who": "Brit G", "contract_id": "C-NEW", "usd": "500.00", "seq": 1, "due": "2026-11-20", "state": "Active"}]}}


def _ms(iso_utc: str) -> int:
    from datetime import datetime
    return int(datetime.fromisoformat(iso_utc.replace("Z", "+00:00")).timestamp() * 1000)


def _seed(path: Path) -> None:
    now = "2026-12-04 10:00:00"
    with db.connect(path) as c:
        # ── invoices: Adelye 18 days late (Act), Hermon 2 days late (Watch),
        # Horizons one PAID (so "$0 owed" is a measured zero for them)
        for iid, cid, no, issued, due, minor, state, reason in (
                ("wise:a1", "adelye", "INV-2627-085", "2026-11-09", "2026-11-16", 65000, "open", None),
                ("wise:h1", "hermon", "INV-2627-095", "2026-11-25", "2026-12-02", 605050, "open", None),
                ("wise:z1", "horizons-aba", "INV-2627-082", "2026-11-01", "2026-11-08", None, "closed", "paid")):
            c.execute("INSERT INTO invoices (id, provider, url, client_id, invoice_no, issued_on, due_on,"
                      " amount_minor, currency, state, closed_reason, first_seen_at, updated_at)"
                      " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (iid, "wise", "https://wise.com/pay/r/" + iid[5:], cid, no, issued, due, minor,
                       "USD" if minor else None, state, reason, now, now))
        # ── Ops: Hermon logged 20 h in the last 14 days; NewCo 6 h (a new client)
        for i, (cid, day, hours) in enumerate((("hermon", "2026-11-28", 12), ("hermon", "2026-12-02", 8),
                                               ("hermon", "2026-08-01", 30), ("newco", "2026-12-01", 6))):
            c.execute("INSERT INTO hours_entries (id, space_id, client_id, user_id, duration_ms, start_ms,"
                      " source, work_day, first_seen_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (f"ops:e{i}", "ops:folder:1", cid, "u1", hours * 3600000, _ms(day + "T05:00:00Z"),
                       "ops", day, now, now))
        # a ClickUp-archived hour must never count (gone_at set)
        c.execute("INSERT INTO hours_entries (id, space_id, client_id, user_id, duration_ms, start_ms,"
                  " source, work_day, gone_at, first_seen_at, updated_at) VALUES"
                  " ('cu:1','s','hermon','u1',360000000,1,'clickup','2026-12-01','2026-12-04',?,?)", (now, now))
        # tasks: Hermon finished 3 in the window; the first dated finish is 1 Nov
        for i, (closed, code) in enumerate((("2026-11-01T10:00:00Z", "done"), ("2026-11-27T10:00:00Z", "done"),
                                            ("2026-12-01T10:00:00Z", "done"), ("2026-12-03T10:00:00Z", "done"),
                                            (None, "in_progress"), (None, "client_review"))):
            c.execute("INSERT INTO hours_tasks (id, name, status, status_code, space_id, client_id, list_id,"
                      " list_name, closed_ms, source, first_seen_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                      (f"ops:t{i}", f"Task {i}", code.replace("_", " ").title(), code, "ops:folder:1", "hermon",
                       "ops:sprint:1", "Hermon 26 (11/23 - 12/6)", _ms(closed) if closed else None, "ops", now, now))
        c.execute("INSERT INTO hours_periods (list_id, list_name, space_id, client_id, starts_on, ends_on,"
                  " parse_ok, source, url, updated_at) VALUES ('ops:sprint:1','Hermon 26 (11/23 - 12/6)',"
                  " 'ops:folder:1','hermon','2026-11-23','2026-12-06',1,'ops','https://ops.example/s/1',?)", (now,))
        # ── incidents: Hermon has 3 stuck (Act), 1 fresh, 1 closed
        for i, (since, resolved) in enumerate((("2026-10-19T13:59:02.863Z", None), ("2026-11-09T16:32:09Z", None),
                                               ("2026-11-30T09:00:28Z", None), ("2026-12-04T05:00:00Z", None),
                                               ("2026-11-20T10:00:00Z", "2026-11-20T11:00:00Z"))):
            c.execute("INSERT INTO ops_incidents (id, client_id, ops_client_id, client_name, automation_name,"
                      " service_ref, state, since, resolved_at, ops_url, first_seen_at, updated_at)"
                      " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                      (f"make:{i}|{since}", "hermon", "hermon", "Hermon", f"Scenario {i}", f"make:{i}",
                       "resolved" if resolved else "failing", since, resolved, "https://ops.example/c/hermon",
                       now, now))
        c.execute("INSERT INTO ops_fleet (day, ops_client_id, client_id, client_name, automations, runs,"
                  " failed_runs, needs_attention, uptime, risk, status, synced_at) VALUES"
                  " ('2026-12-04','hermon','hermon','Hermon',320,6240,5,8,99.3,'attention','8 need attention',?)",
                  (now,))
        # ── a recorded call with Hermon: one promise of HIS, two of others
        c.execute("INSERT INTO sources (source_type, source_ref, content_hash, client_id, title, occurred_dt,"
                  " status) VALUES ('fathom','fathom/777','h777','hermon','Day Start','2026-12-02T09:00:00Z','done')")
        for i, (who, text) in enumerate((("us", "Abhijeet will send the flow doc"),
                                         ("team", "Jay will fix the sync"), ("client", "Jaap will share the key"))):
            c.execute("INSERT INTO commitments (who, client_id, text, source_cite, dedup_key, created_at,"
                      " updated_at) VALUES (?,?,?,?,?,?,?)",
                      (who, "hermon", text, f"fathom/777 @ 00:0{i}", f"c:{i}", now, now))
        # ── contact: Horizons wrote on Slack two days ago
        c.execute("INSERT INTO events (id, source, native_id, ts, author, subject, client_id, state, direction,"
                  " permalink) VALUES ('evt:slack:1','slack','1','2026-12-02T08:00:00.123456+00:00','x',"
                  " 'hello','horizons-aba','mapped','inbound','https://slack.example/1')")
        # ── NewCo: an Upwork contract started 20 Nov, its room theirs
        c.execute("INSERT INTO threads (id, room_name, client_id, latest_message_dt) VALUES"
                  " ('room_new','Brit G','newco','2026-11-25T10:00:00Z')")
        c.execute("INSERT INTO contracts (id, title, upwork_status, contract_type, start_dt, client_company,"
                  " thread_id) VALUES ('C-NEW','Dashboard','ACTIVE','FIXED','2026-11-20T10:00:00Z','Brit G',"
                  " 'room_new')")


class _Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="portfolio-"))
        self.path = self.tmp / "t.db"
        db.migrate(self.path)
        _seed(self.path)
        for target, value in (("modules.cockpit.data.money_transactions", {"rows": TX, "count": len(TX)}),
                              ("modules.cockpit.data.money", MONEY),
                              ("modules.cockpit.data._money_in_flight", FLIGHT),
                              ("modules.cockpit.portfolio._lifecycle", LIFECYCLE)):
            mock.patch(target, return_value=value).start()
        mock.patch("modules.cockpit.portfolio._registry", return_value=REG).start()
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def port(self):
        return P.portfolio(self.path, TODAY)

    @staticmethod
    def rows(p):
        return {c["key"]: c for g in p["groups"] for c in g["clients"]}

    @staticmethod
    def group_of(p, key):
        for g in p["groups"]:
            if any(c["key"] == key for c in g["clients"]):
                return g["id"]
        return None


# ── health: pure, explainable, his rule of 27 Aug ─────────────────────────────
def _f(**kw):
    f = {"kind": "client", "life": 10000.0, "first_paid": date(2026, 1, 1), "last_paid": date(2026, 12, 1),
         "since_paid": 3, "v90": 9000.0, "share": 10.0, "usual": 9000.0,
         "owed": {"items": [], "count": 0, "usd": 0.0}, "invoices_seen": False,
         "delivery": {"measured": False, "hours_measured": False, "hours30": None},
         "autos": {"measured": False, "stuck": None}, "active": [], "paying": True, "new": False,
         "new_ish": False, "milestones": []}
    f.update(kw)
    return f


class Health(unittest.TestCase):
    def test_late_invoice_over_seven_days_is_act_under_is_watch(self):
        inv = lambda late: {"items": [{"invoice_no": "INV-2627-085", "usd": 650.0, "days_late": late,
                                       "due_on": "2026-11-16"}], "count": 1, "usd": 650.0}
        h = P.health(_f(owed=inv(18)))
        self.assertEqual((h["level"], h["word"]), (2, "Act"))
        self.assertIn("#085 $650 is 18 days late", h["reasons"][0]["text"])
        self.assertEqual(P.health(_f(owed=inv(2)))["word"], "Watch")
        self.assertEqual(P.health(_f(owed=inv(0)))["word"], "Healthy")    # not due: a fact, not a flag

    def test_stuck_automations_three_is_act_fewer_is_watch(self):
        autos = lambda n: {"measured": True, "stuck": n, "oldest_stuck": "2026-10-19T13:59:02Z"}
        self.assertEqual(P.health(_f(autos=autos(3)))["word"], "Act")
        h = P.health(_f(autos=autos(1)))
        self.assertEqual(h["word"], "Watch")
        self.assertIn("oldest since 19 Oct", h["reasons"][0]["text"])

    def test_concentration_over_the_line_is_watch(self):
        h = P.health(_f(share=32.3))
        self.assertEqual(h["word"], "Watch")
        self.assertIn("over your 25% line", h["reasons"][0]["text"])

    def test_a_drop_in_receipts_alone_is_watch_and_says_check_invoices_and_hours(self):
        h = P.health(_f(v90=2600.0, usual=7200.0))
        self.assertEqual(h["level"], 1)                                   # never Act from receipts
        drop = [r for r in h["reasons"] if r["kind"] == "drop"][0]["text"]
        self.assertIn("check invoices and hours", drop)
        self.assertIn("hours not in Ops", drop)                           # says what it could not see
        for r in h["reasons"]:
            self.assertNotIn("risk", r["text"].lower())

    def test_nothing_at_all_in_ninety_days_is_not_a_drop(self):
        h = P.health(_f(v90=0.0, usual=7200.0, paying=False, since_paid=100, last_paid=date(2026, 8, 26)))
        self.assertNotIn("drop", [r["kind"] for r in h["reasons"]])
        self.assertEqual(h["word"], "Quiet")                              # stopped, nothing since
        self.assertIn("no hours, invoice or contact since", h["reasons"][0]["text"])

    def test_no_payment_for_sixty_days_while_active_is_watch(self):
        h = P.health(_f(v90=0.0, usual=None, paying=False, since_paid=74, last_paid=date(2026, 9, 21),
                        active=["31 h logged in Ops in 30 days"]))
        self.assertEqual(h["word"], "Watch")
        self.assertIn("no payment for 74 days while still active", h["reasons"][0]["text"])
        self.assertIn("check invoices and hours", h["reasons"][0]["text"])

    def test_every_word_comes_with_a_reason(self):
        for f in (_f(), _f(paying=False, since_paid=50, last_paid=date(2026, 10, 15)),
                  _f(new=True, paying=False, first_paid=None, last_paid=None, since_paid=None, life=0.0)):
            h = P.health(f)
            self.assertTrue(h["reasons"], h)
            self.assertIn(h["word"], ("Healthy", "Watch", "Act", "Quiet"))


# ── the portfolio, end to end on a seeded database ────────────────────────────
class Portfolio(_Case):
    def test_groups(self):
        p = self.port()
        self.assertEqual(self.group_of(p, "hermon"), "paying")
        self.assertEqual(self.group_of(p, "adelye"), "paying")
        self.assertEqual(self.group_of(p, "name:Somebody Unknown"), "paying")   # the money is real
        self.assertEqual(self.group_of(p, "newco"), "new")
        self.assertEqual(self.group_of(p, "quietco"), "watch")
        self.assertIsNone(self.group_of(p, "oldco"))                     # past: win-back, not the groups
        self.assertIsNone(self.group_of(p, "formerco"))                  # former: nobody chases it
        r = self.rows(p)
        self.assertEqual(r["quietco"]["health"]["word"], "Quiet")
        self.assertEqual(r["hermon"]["health"]["word"], "Act")           # 3 stuck automations
        self.assertEqual(r["adelye"]["health"]["word"], "Act")           # #085 18 days late
        self.assertIn("payments down", " ".join(x["text"] for x in r["adelye"]["health"]["reasons"]))
        self.assertEqual(r["newco"]["health"]["word"], "Healthy")
        self.assertIn("new — no payment yet", r["newco"]["health"]["reasons"][0]["text"])
        self.assertEqual(p["kpis"]["paying_now"], len(p["groups"][0]["clients"]))
        self.assertEqual(p["more"]["winback"]["count"], 1)

    def test_money_is_the_money_rows_to_the_cent(self):
        p = self.port()
        cents = lambda x: int(round(x * 100))
        for c in self.rows(p).values():
            self.assertEqual(sum(cents(r["u"]) for r in c["rows90"]), cents(c["v90"]), c["key"])
        h = self.rows(p)["hermon"]
        self.assertEqual(h["lifetime"], 19 * 4000.0 - 250.0)              # net of the refund
        # every revenue row is either a client's or unattributed — none lost
        page_sum = sum(cents(P.client_page(self.path, TODAY, client=k)["money"]["sum_usd"])
                       for k in ("hermon", "adelye", "horizons-aba", "quietco", "oldco", "formerco",
                                 "name:Somebody Unknown"))
        ledger = sum(cents(r["u"]) for r in TX if r["b"] in ("revenue", "refund") and r.get("w"))
        self.assertEqual(page_sum, ledger)

    def test_the_ninety_day_shares_are_homes(self):
        from modules.cockpit import home
        p = self.port()
        hm = home._money(self.path, date.fromisoformat(TODAY))
        self.assertEqual(p["kpis"]["v90_total"], hm["concentration_total"])
        by = {r["ledger_name"]: r for r in self.rows(p).values()}
        for x in hm["concentration"]:
            if x["client"] == "Unattributed":
                continue
            row = by.get(x["client"])
            if row is None:                   # FormerCo paid in the window but is in no group
                self.assertEqual(x["client"], "FormerCo")
                row = P.client_page(self.path, TODAY, client="formerco")["summary"]
            self.assertEqual(row["share90"], x["share"], x["client"])
            self.assertEqual(row["v90"], x["usd"], x["client"])
        self.assertEqual(sum(int(round(r["u"] * 100)) for r in p["kpis"]["v90_rows"]),
                         int(round(p["kpis"]["v90_total"] * 100)))

    def test_owed_is_invoices_owed(self):
        p = self.port()
        o = p["kpis"]["owed"]
        self.assertEqual((o["usd"], o["late_usd"], o["count"], o["late_count"]), (6700.5, 6700.5, 2, 2))
        r = self.rows(p)
        self.assertEqual(r["adelye"]["owed"]["max_days_late"], 18)
        self.assertTrue(r["horizons-aba"]["owed"]["seen"])                # measured: $0 is real
        self.assertFalse(r["quietco"]["owed"]["seen"])                    # never seen: "—"

    def test_not_measured_is_none_never_zero(self):
        r = self.rows(self.port())
        self.assertIsNone(r["adelye"]["delivery"]["hours14"])            # not in Ops
        self.assertIsNone(r["adelye"]["automations"]["n30"])
        h = r["hermon"]
        self.assertEqual(h["delivery"]["hours14"], 20.0)                  # 12 + 8; the archived 100 h never counts
        self.assertEqual(h["delivery"]["tasks14"], 3)                     # 27 Nov, 1 Dec, 3 Dec — not 1 Nov
        # opened in 30 days: 9 Nov, 20 Nov (closed), 30 Nov, 4 Dec; stuck: open > 48 h
        self.assertEqual((h["automations"]["n30"], h["automations"]["stuck"]), (4, 3))
        self.assertEqual(h["calls14"]["n"], 1)
        self.assertEqual(r["horizons-aba"]["contact"]["channel"], "Slack")
        self.assertEqual(r["horizons-aba"]["contact"]["direction"], "inbound")
        self.assertEqual(r["quietco"]["calls14"]["n"], 0)                 # a real zero: calls are always read

    def test_it_serialises(self):
        json.dumps(self.port())
        json.dumps(P.client_page(self.path, TODAY, client="hermon"))


class ClientPage(_Case):
    def test_the_page(self):
        d = P.client_page(self.path, TODAY, client="hermon")
        self.assertEqual(d["summary"]["name"], "Hermon")
        self.assertEqual(d["money"]["count"], 20)
        self.assertEqual(d["money"]["sum_usd"], d["summary"]["lifetime"])
        self.assertEqual([i["invoice_no"] for i in d["money"]["invoices"]], ["INV-2627-095"])
        dl = d["delivery"]
        self.assertTrue(dl["measured"])
        self.assertEqual(len(dl["weeks"]), 13)
        self.assertEqual(dl["sprint"]["list_name"], "Hermon 26 (11/23 - 12/6)")
        self.assertEqual(dl["sprint"]["hours"], 20.0)
        self.assertEqual(dl["open_total"], 2)
        self.assertEqual(dl["open_tasks"][0]["status_code"], "in_progress")   # in progress first
        self.assertIsNone(dl["tasks_week"][0])                            # before the first dated finish
        a = d["automations"]
        self.assertEqual((a["stuck"], len(a["open"]), len(a["closed30"])), (3, 4, 1))
        self.assertTrue(a["open"][0]["stuck"])
        self.assertEqual(d["client"]["origin"]["words"], "an Upwork invitation")
        self.assertEqual(d["client"]["referred"], ["RefCo"])
        items = d["timeline"]["items"]
        self.assertEqual(items, sorted(items, key=lambda x: x["d"], reverse=True))
        self.assertTrue(any(x["kind"] == "call" for x in items))

    def test_only_his_promises_are_listed_the_rest_counted(self):
        pr = P.client_page(self.path, TODAY, client="hermon")["promises"]
        self.assertEqual(pr["mine_total"], 1)
        call = pr["calls"][0]
        self.assertEqual([p["text"] for p in call["mine"]], ["Abhijeet will send the flow doc"])
        self.assertEqual(call["others"], {"team": 1, "client": 1})
        self.assertEqual(call["title"], "Day Start")

    def test_a_client_with_no_ops_says_so(self):
        d = P.client_page(self.path, TODAY, client="adelye")
        self.assertFalse(d["delivery"]["measured"])
        self.assertFalse(d["automations"]["measured"])

    def test_found_via_from_the_registry(self):
        c = P.client_page(self.path, TODAY, client="refco")["client"]
        self.assertEqual((c["found_via"], c["referred_by"]), ("referral", "Hermon"))

    def test_unknown_client_is_a_clean_error(self):
        self.assertIn("error", P.client_page(self.path, TODAY, client="nope"))
        self.assertIn("error", P.client_page(self.path, TODAY, client=""))
        self.assertIn("error", P.client_page(self.path, TODAY, client="x" * 500))
        # a display name resolves to its registry id
        self.assertEqual(P.client_page(self.path, TODAY, client="Consulting Systems B.V.")["summary"]["id"], "hermon")


class DoctorGate(unittest.TestCase):
    def test_red_hides_every_figure(self):
        tmp = Path(tempfile.mkdtemp(prefix="portfolio-red-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = tmp / "t.db"
        db.migrate(path)
        red = {"doctor": "RED", "blocked": True, "reds": ["#1 statements reconcile"], "rows": []}
        with mock.patch("modules.cockpit.data.money_transactions", return_value=red):
            p = P.portfolio(path, TODAY)
            self.assertTrue(p["blocked"])
            self.assertNotIn("groups", p)
            self.assertNotIn("kpis", p)
            pg = P.client_page(path, TODAY, client="hermon")
            self.assertTrue(pg["blocked"])
            self.assertNotIn("summary", pg)


class Routes(unittest.TestCase):
    def test_registered_and_no_clock_reaches_a_url(self):
        import inspect
        from modules.cockpit import server
        self.assertIs(server.GET_ROUTES["/api/clients/portfolio"], P.portfolio)
        self.assertIs(server.GET_ROUTES["/api/clients/page"], P.client_page)
        self.assertIn("client", server.QUERY_PARAMS)
        kw = lambda fn: {p.name for p in inspect.signature(fn).parameters.values() if p.kind == p.KEYWORD_ONLY}
        self.assertEqual(kw(P.portfolio), set())
        self.assertEqual(kw(P.client_page), {"client"})

    def test_through_the_server(self):
        from modules.cockpit import server
        tmp = Path(tempfile.mkdtemp(prefix="portfolio-srv-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = tmp / "t.db"
        db.migrate(path)
        _seed(path)
        patches = [mock.patch("modules.cockpit.data.money_transactions", return_value={"rows": TX}),
                   mock.patch("modules.cockpit.data._money_in_flight", return_value=FLIGHT),
                   mock.patch("modules.cockpit.portfolio._lifecycle", return_value=LIFECYCLE),
                   mock.patch("modules.cockpit.portfolio._registry", return_value=REG)]
        for p in patches:
            p.start()
        self.addCleanup(mock.patch.stopall)
        srv = server.make_server(host="127.0.0.1", port=0, db_path=path, token="t0k")
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        port = srv.server_address[1]

        def get(q):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{q}", headers={"X-Cockpit-Token": "t0k"})
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode())

        status, body = get("/api/clients/page?client=nope&today=2020-01-01")
        self.assertEqual(status, 200)
        self.assertIn("error", body)
        status, body = get("/api/clients/page?client=hermon&today=2020-01-01")
        self.assertEqual(status, 200)
        self.assertNotEqual(body["as_of"], "2020-01-01")                  # the clock is the server's
        status, body = get("/api/clients/portfolio")
        self.assertEqual(status, 200)
        self.assertIn("groups", body)


class Page(unittest.TestCase):
    """The section: still a house-built ES module, its stylesheet in its place
    and on tokens only, the old views one level down, nothing that sends."""
    STATIC = Path(__file__).resolve().parents[1] / "modules" / "cockpit" / "static"

    def test_the_stylesheet_is_linked_after_money2_and_uses_tokens_only(self):
        import re
        html = (self.STATIC / "index.html").read_text().splitlines()
        i = next(n for n, line in enumerate(html) if "/static/css/money2.css" in line)
        self.assertIn("/static/css/clients2.css", html[i + 1])
        body = re.sub(r"/\*.*?\*/", "", (self.STATIC / "css" / "clients2.css").read_text(), flags=re.S)
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(", body),
                          "colours come from tokens.css only")
        for sel in re.findall(r"^\s*([.#][^{]+)\{", body, flags=re.M):
            for part in sel.split(","):
                self.assertTrue(part.strip().startswith((".pf-", ".vz-bar.pf-")), part)

    def test_the_section_keeps_the_ledger_and_routes_to_a_page(self):
        src = (self.STATIC / "js" / "sections" / "clients.js").read_text()
        for needle in ('"/api/clients/portfolio"', '"/api/clients/page?client="', '"All clients (ledger)"',
                       '"/api/clients?sort="', '"/api/clients/transactions?client="', 'from "../subtabs.js"'):
            self.assertIn(needle, src)
        self.assertNotIn("/api/send", src)
        self.assertNotIn("send_message", src)
        self.assertNotIn('"At risk"', src)          # never a health word — his rule of 27 Aug


class Timestamps(unittest.TestCase):
    def test_every_shape_the_database_holds(self):
        cases = {"2026-12-03T09:12:59Z": "2026-12-03T09:12:59Z",
                 "2026-12-03T10:53:08-05:00": "2026-12-03T15:53:08Z",
                 "2026-12-04T09:24:11.484729+00:00": "2026-12-04T09:24:11Z",
                 "2026-11-27T16:17:22.719Z": "2026-11-27T16:17:22Z",
                 "2026-12-04 23:37:04": "2026-12-04T23:37:04Z",
                 "2026-12-03T00:58:29+08:00": "2026-12-02T16:58:29Z",
                 "2026-12-03T00:58:29.12345Z": "2026-12-03T00:58:29Z"}
        for raw, want in cases.items():
            self.assertEqual(P._iso(P._utc(raw)), want, raw)
        self.assertIsNone(P._utc(""))
        self.assertIsNone(P._utc("not a date"))


if __name__ == "__main__":
    unittest.main()
