"""Money › Owed to you — modules/cockpit/owed.py, GET /api/money/owed (2026-12-04).

Pins what the page promises him:
  * it is built ONLY on the Money readers — invoices.owed() for open invoices,
    paypal_mail / razorpay_mail .payments() for money on its way, data.money()
    for the doctor gate and the Upwork milestones — so it can never disagree
    with Home or the This month view;
  * on a RED doctor it shows the gate and NO figure;
  * the four aging buckets are not due / 1–30 / 31–60 / over 60 (61–90 and
    90+ folded together), totals are per currency and never mixed;
  * a payment with no bank landing is "on its way"; one with a landing is not;
  * "paid this month" uses a date somebody actually saw — the ledger receipt,
    or the first read that found a link closed after one had found it open —
    and never files an invoice first seen already-closed into the month the
    reader happened to start;
  * a source that cannot be read is named, never turned into an empty list.
No network; pay-link ids below are made up (a real one opens a real invoice).
"""
from __future__ import annotations

import inspect
import json
import shutil
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from core import db
from modules.cockpit import data, owed, server
from modules.finance import invoices as inv

TODAY = "2026-12-04"
GREEN = {"doctor": "GREEN", "blocked": False, "as_of": "2026-12-02",
         "in_flight": {"available": True,
                       "hours": {"hours": 2.5, "usd": "100.00", "since": "2026-11-30", "estimate": True,
                                 "by_contract": []},
                       "milestones": {"stalled_usd": "1500.00",
                                      "stalled": [{"who": "Client M", "contract_id": "c1", "usd": "1500.00",
                                                   "seq": 3, "due": "2026-07-22"}],
                                      "open_usd": "0.00", "open": [], "clearing_usd": "0.00", "clearing": []}}}
RED = {"doctor": "RED", "blocked": True, "reds": ["#8 amounts present"],
       "fixes": [{"invariant": "#8 amounts present", "fix": "Re-import the statement."}],
       "note": "Finance blocked — finance-doctor is RED; no figures are shown until every invariant is GREEN."}


class FakeRegistry:
    by_id = {"client-h": {"name": "Client H"}, "client-a": {"name": "Client A"},
             "client-c": {"name": "Client C"}, "cradle": {"name": "Cradle Co"}}

    def match_name(self, text):
        return "cradle" if "brandi" in (text or "").lower() or "cradle" in (text or "").lower() else None


def _db():
    tmp = Path(tempfile.mkdtemp(prefix="owed-"))
    path = tmp / "t.db"
    inv.ensure_schema(path)                 # migrations + 051 (the invoices tables)
    return tmp, path


def _invoice(conn, link, *, client="client-h", no=None, issued="2026-11-17", due=None, amount=None,
             ccy="USD", state="open", reason=None, closed_seen=None, paid_on=None, paid_key=None,
             wise_due=None, customer=None, billed="ap@client-h.example", period="11/2 - 11/15"):
    conn.execute(
        "INSERT INTO invoices (id, provider, url, client_id, billed_to, customer_name, invoice_no,"
        " period_label, mailbox, permalink, issued_on, due_on, wise_due_on, amount_minor, currency,"
        " state, closed_reason, state_checked_at, closed_seen_on, paid_txn_key, paid_on, first_seen_at,"
        " updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (inv.invoice_id(link), "wise", inv.link_url(link), client, billed, customer, no, period,
         "inbox02", "https://mail.google.com/mail/u/?authuser=x#all/" + link, issued,
         due or inv._plus_days(issued, 7), wise_due, amount, ccy, state, reason,
         "2026-12-04 07:30:00", closed_seen, paid_key, paid_on, "2026-12-04 07:00:00",
         "2026-12-04 07:00:00"))


def _sent(conn, link, msg, day, own=1):
    conn.execute(
        "INSERT INTO invoice_mails (invoice_id, msg_id, mailbox, sent_on, own, first_in_mail,"
        " first_seen_at) VALUES (?,?,?,?,?,?,?)",
        (inv.invoice_id(link), msg, "inbox02", day, own, 1, "2026-12-04 07:00:00"))


def _sale(conn, source, key, minor, day, payer, landing=None, fee_minor=None):
    conn.execute(
        "INSERT INTO transactions (record_id, canonical_key, type, category, amount_minor,"
        " amount_base_minor, currency, creation_dt, source, pnl_bucket, related_transaction_id,"
        " assignment_company, description) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (key, key, "income", "income", minor, minor, "USD", day + "T10:00:00+0000", source, "revenue",
         landing, payer, f"{source} payment"))
    if fee_minor is not None:
        fk = key.replace("paypal:", "paypal:FEE-", 1)
        conn.execute(
            "INSERT INTO transactions (record_id, canonical_key, type, category, amount_minor,"
            " amount_base_minor, currency, creation_dt, source, pnl_bucket) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (fk, fk, "fee", "fee", fee_minor, fee_minor, "USD", day + "T10:00:00+0000", source, "platform_fee"))


class Aging(unittest.TestCase):
    def test_the_four_buckets_and_their_edges(self):
        cases = {0: "not_due", -3: "not_due", 1: "1_30", 30: "1_30", 31: "31_60", 60: "31_60",
                 61: "60_plus", 90: "60_plus", 400: "60_plus"}
        for days, want in cases.items():
            self.assertEqual(owed.aging_key(days), want, days)
        # the same inclusive edges as the invoices module's own buckets
        for days in (0, 1, 30, 31, 60):
            self.assertEqual(owed.aging_key(days).replace("_", "-").replace("not-due", "not due"),
                             inv.aging_bucket(days))


class ReaderCase(unittest.TestCase):
    def setUp(self):
        self.tmp, self.path = _db()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patches = [mock.patch("modules.cockpit.data.money", return_value=GREEN),
                   mock.patch.object(owed, "_registry", return_value=FakeRegistry())]
        for p in patches:
            p.start()
        self.addCleanup(mock.patch.stopall)

    def read(self):
        return owed.owed(self.path, TODAY)


class OpenInvoices(ReaderCase):
    def setUp(self):
        super().setUp()
        with db.connect(self.path) as c:
            _invoice(c, "fakeLATE18days1", client="client-a", no="INV-2627-085", issued="2026-11-09",
                     due="2026-11-16", wise_due="2026-11-14", amount=65000)
            _invoice(c, "fakeLATE10days1", client="client-h", no="INV-2627-092", amount=191400,
                     customer="Client H Holdings LLC")
            _invoice(c, "fakeNOTDUE00001", client="client-h", no="INV-2627-107", issued="2026-12-04",
                     amount=125444)
            _invoice(c, "fakeLATE45days1", client="client-c", issued="2026-10-13", amount=10000)
            _invoice(c, "fakeLATE80days1", client=None, issued="2026-09-08", amount=5000,
                     billed="someone@stranger.example")
            _invoice(c, "fakeEUROinvoice", client="client-c", issued="2026-11-20", amount=30000, ccy="EUR")
            _invoice(c, "fakeNEVERread01", state="unknown", amount=None)
            _invoice(c, "fakePAIDalready", state="closed", reason="paid", amount=99900,
                     closed_seen="2026-11-20")
            for i, d in enumerate(("2026-11-09", "2026-11-23", "2026-12-04")):
                _sent(c, "fakeLATE18days1", f"m{i}", d)
            _sent(c, "fakeLATE18days1", "quoted", "2026-12-04", own=0)   # a quote is not a chase

    def test_open_invoices_with_their_client_aging_and_reminders(self):
        o = self.read()
        items = {x["id"]: x for x in o["invoices"]["items"]}
        self.assertEqual(len(items), 6)                      # open only: not the unknown, not the paid
        a = items[inv.invoice_id("fakeLATE18days1")]
        self.assertEqual((a["client"], a["invoice_no"], a["days_late"], a["aging"], a["reminders"],
                          a["last_sent_on"], a["amount"], a["wise_due_on"]),
                         ("Client A", "INV-2627-085", 18, "1_30", 2, "2026-12-04", 650.0, "2026-11-14"))
        self.assertTrue(a["url"].startswith("https://wise.com/pay/r/"))
        self.assertTrue(a["permalink"].startswith("https://mail.google.com/"))
        self.assertEqual(items[inv.invoice_id("fakeNOTDUE00001")]["due_in_days"], 7)
        self.assertEqual(items[inv.invoice_id("fakeLATE45days1")]["aging"], "31_60")
        self.assertEqual(items[inv.invoice_id("fakeLATE80days1")]["aging"], "60_plus")
        self.assertIsNone(items[inv.invoice_id("fakeLATE80days1")]["client"])   # unmatched stays unmatched

    def test_totals_are_per_currency_to_the_cent_and_never_mixed(self):
        t = self.read()["invoices"]["totals"]
        self.assertEqual(set(t), {"USD", "EUR"})
        usd = t["USD"]
        self.assertEqual((usd["count"], usd["amount"]), (5, 3968.44))         # 650 + 1914 + 1254.44 + 100 + 50
        self.assertEqual((usd["late_count"], usd["late_amount"]), (4, 2714.0))
        self.assertEqual(usd["aging"], {"not_due": {"amount": 1254.44, "count": 1},
                                        "1_30": {"amount": 2564.0, "count": 2},
                                        "31_60": {"amount": 100.0, "count": 1},
                                        "60_plus": {"amount": 50.0, "count": 1}})
        self.assertEqual(sum(b["amount"] for b in usd["aging"].values()), usd["amount"])
        self.assertEqual((t["EUR"]["count"], t["EUR"]["amount"]), (1, 300.0))

    def test_a_link_never_read_is_listed_apart_and_not_added_in(self):
        o = self.read()
        self.assertEqual([u["id"] for u in o["invoices"]["unverified"]], [inv.invoice_id("fakeNEVERread01")])
        self.assertEqual(o["invoices"]["unverified"][0]["client"], "Client H")

    def test_the_same_numbers_as_the_invoices_module(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            ref = inv.owed(conn, TODAY)
        finally:
            conn.close()
        mine = self.read()["invoices"]
        self.assertEqual([x["id"] for x in mine["items"]], [x["id"] for x in ref["invoices"]])
        self.assertEqual(round(mine["totals"]["USD"]["amount"] * 100), ref["totals"]["USD"]["amount_minor"])


class InTransit(ReaderCase):
    def setUp(self):
        super().setUp()
        with db.connect(self.path) as c:
            _sale(c, "PayPal-mail", "paypal:FAKE1", 82550, "2026-11-17", "Brandi Jordan", fee_minor=-4321)
            _sale(c, "PayPal-mail", "paypal:FAKE0", 50000, "2026-10-01", "Brandi Jordan", landing="bank:landed")
            _sale(c, "Razorpay-mail", "razorpay:pay_FAKE2", 47125, "2026-12-02", "The Cradle Company")

    def test_only_payments_with_no_bank_landing_are_on_their_way(self):
        t = self.read()["in_transit"]
        self.assertEqual([x["key"] for x in t["items"]], ["paypal:FAKE1", "razorpay:pay_FAKE2"])
        self.assertEqual((t["count"], t["total"], t["unreadable"]), (2, 1296.75, []))
        pp, rp = t["items"]
        self.assertEqual((pp["rail"], pp["client"], pp["paid_on"], pp["days_waiting"], pp["net"]),
                         ("PayPal", "Cradle Co", "2026-11-17", 17, 782.29))
        self.assertEqual((rp["rail"], rp["days_waiting"], rp["net"]), ("Razorpay", 2, None))

    def test_the_same_list_home_shows_as_on_its_way(self):
        from modules.cockpit import home
        with mock.patch("modules.cockpit.data.money_transactions", return_value={"rows": []}), \
                mock.patch.object(home, "_registry", return_value=None):
            h = home._money(self.path, __import__("datetime").date(2026, 12, 4))
        self.assertEqual(h["in_transit"]["usd"], self.read()["in_transit"]["total"])


class PaidThisMonth(ReaderCase):
    def setUp(self):
        super().setUp()
        with db.connect(self.path) as c:
            # in the bank on 2 Dec (a ledger receipt matched it)
            _invoice(c, "fakePAIDledger1", state="closed", reason="paid", amount=191400, no="INV-2627-092",
                     closed_seen="2026-12-03", paid_on="2026-12-02", paid_key="wise:rcpt1")
            # seen open, then seen closed on 1 Dec, no receipt matched yet
            _invoice(c, "fakePAIDseen001", client="client-a", state="closed", reason="paid", amount=65000,
                     closed_seen="2026-12-01")
            # paid in November (a receipt says so) — not this month
            _invoice(c, "fakePAIDnov0001", state="closed", reason="paid", amount=10000,
                     closed_seen="2026-12-04", paid_on="2026-11-28", paid_key="wise:rcpt0")
            # first seen ALREADY closed (no amount ever read) on the reader's first day
            _invoice(c, "fakeFIRSTclosed", state="closed", reason="paid", amount=None,
                     closed_seen="2026-12-04")
            _invoice(c, "fakeFIRSTclose2", state="closed", reason="paid", amount=None,
                     closed_seen="2026-12-04")
            # cancelled, never paid
            _invoice(c, "fakeCANCELLED01", state="closed", reason="invalidated", amount=50000,
                     closed_seen="2026-12-02")

    def test_paid_this_month_uses_a_date_someone_saw(self):
        p = self.read()["paid_this_month"]
        self.assertEqual(p["month"], "2026-12")
        self.assertEqual([(x["id"], x["paid_on"], x["date_from"], x["in_ledger"]) for x in p["items"]],
                         [(inv.invoice_id("fakePAIDledger1"), "2026-12-02", "ledger", True),
                          (inv.invoice_id("fakePAIDseen001"), "2026-12-01", "wise", False)])
        self.assertEqual(p["totals"]["USD"], {"amount": 2564.0, "count": 2, "unpriced": 0})

    def test_an_invoice_first_seen_closed_is_in_no_month(self):
        p = self.read()["paid_this_month"]
        self.assertEqual(p["unknown_date"], 2)
        ids = {x["id"] for x in p["items"]}
        self.assertNotIn(inv.invoice_id("fakeFIRSTclosed"), ids)
        self.assertNotIn(inv.invoice_id("fakeCANCELLED01"), ids)      # cancelled is not paid


class Upwork(ReaderCase):
    def test_milestones_are_money_s_own_object_untouched(self):
        o = self.read()
        self.assertEqual(o["upwork"]["milestones"], GREEN["in_flight"]["milestones"])
        self.assertEqual(o["upwork"]["hours"], GREEN["in_flight"]["hours"])
        self.assertTrue(o["upwork"]["available"])

    def test_no_rail_means_not_available_not_zero(self):
        with mock.patch("modules.cockpit.data.money", return_value=dict(GREEN, in_flight={"available": False})):
            o = owed.owed(self.path, TODAY)
        self.assertEqual(o["upwork"], {"available": False, "milestones": None, "hours": None})


class Unreadable(unittest.TestCase):
    """A database with no invoices table and no ledger columns the rails read:
    every part says it could not look — nothing reads as a reassuring zero."""

    def test_missing_tables_are_said_not_zeroed(self):
        tmp = Path(tempfile.mkdtemp(prefix="owed-bare-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = tmp / "bare.db"
        sqlite3.connect(path).close()
        with mock.patch("modules.cockpit.data.money", return_value=GREEN), \
                mock.patch.object(owed, "_registry", return_value=None):
            o = owed.owed(path, TODAY)
        self.assertEqual(o["invoices"], {"available": False})
        self.assertIsNone(o["paid_this_month"])
        self.assertEqual(o["in_transit"]["unreadable"], ["PayPal", "Razorpay"])
        self.assertEqual(o["in_transit"]["items"], [])


class Gate(unittest.TestCase):
    def setUp(self):
        self.tmp, self.path = _db()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        with db.connect(self.path) as c:
            _invoice(c, "fakeLATE10days1", amount=191400)
            _sale(c, "PayPal-mail", "paypal:FAKE1", 82550, "2026-11-17", "Brandi Jordan")

    def test_red_shows_the_gate_and_no_figure(self):
        with mock.patch("modules.cockpit.data.money", return_value=RED):
            o = owed.owed(self.path, TODAY)
        self.assertTrue(o["blocked"])
        self.assertEqual(o["reds"], RED["reds"])
        self.assertEqual(o["fixes"], RED["fixes"])
        blob = json.dumps(o)
        for figure in ("1914", "191400", "825", "82550"):
            self.assertNotIn(figure, blob)
        for key in ("invoices", "in_transit", "upwork", "paid_this_month"):
            self.assertNotIn(key, o)

    def test_a_real_red_doctor_blocks_it(self):
        """No mock: the finance doctor itself. A NULL amount is invariant #8."""
        with db.connect(self.path) as c:
            c.execute("INSERT INTO transactions (record_id, canonical_key, type, amount_minor, currency)"
                      " VALUES ('bad','kbad','Other',NULL,'USD')")
        o = owed.owed(self.path, TODAY)
        self.assertTrue(o["blocked"])
        self.assertNotIn("1914", json.dumps(o))


class RealGreenDoctor(unittest.TestCase):
    """No mock on the Money reader: the seeded GREEN ledger the cockpit tests
    use, so `upwork` is provably data.money()'s own in_flight."""

    def test_green_ledger_passes_the_gate_and_matches_money(self):
        from tests.test_cockpit import seed_money
        tmp, path = _db()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        seed_money(path)
        m = data.money(path, today="2026-06-15")
        self.assertFalse(m["blocked"])
        o = owed.owed(path, "2026-06-15")
        self.assertFalse(o["blocked"])
        self.assertEqual(o["ledger_as_of"], m["as_of"])
        self.assertEqual(o["upwork"]["available"], m["in_flight"]["available"])
        self.assertEqual(o["invoices"]["items"], [])
        self.assertEqual(o["in_transit"], {"items": [], "total": 0.0, "count": 0, "unreadable": []})


class Route(unittest.TestCase):
    def test_routed_with_no_url_reachable_params(self):
        self.assertIs(server.GET_ROUTES["/api/money/owed"], owed.owed)
        params = inspect.signature(owed.owed).parameters.values()
        self.assertFalse([p.name for p in params if p.kind == p.KEYWORD_ONLY])
        # `today` is a test clock: positional, so ?today= can never set it
        self.assertEqual([p.name for p in params], ["db_path", "today"])

    def test_served_over_http_with_the_token_and_refused_without(self):
        from tests.test_cockpit import seed_money
        tmp, path = _db()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        seed_money(path)
        srv = server.make_server(host="127.0.0.1", port=0, db_path=path, token="t0k")
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close(), t.join(timeout=5)))
        port = srv.server_address[1]

        def get(path_q, token):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path_q}")
            if token:
                req.add_header("X-Cockpit-Token", token)
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return r.status, json.loads(r.read().decode())
            except urllib.error.HTTPError as e:
                return e.code, None

        status, body = get("/api/money/owed?today=2020-01-01", "t0k")
        self.assertEqual(status, 200)
        self.assertIn("blocked", body)
        self.assertNotEqual(body.get("as_of"), "2020-01-01")        # the clock is not a URL param
        self.assertEqual(get("/api/money/owed", None)[0], 401)


if __name__ == "__main__":
    unittest.main()
