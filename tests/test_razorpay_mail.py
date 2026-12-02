"""Razorpay money from email (2026-12-02) — fully offline.

The mail below is the REAL merchant notification's layout (no-reply@razorpay.com
to contact@; the amount split across table cells exactly as it arrives; the
customer's phone left out). Pinned here:

  * a MERCHANT "Payment successful for Etherwise" is USD revenue keyed on the
    gateway's payment id, booked to the client the registry finds for the
    customer's address — and the customer-side receipt for something HE bought
    ("Payment successful for CHAAYOS"), or another merchant's, is never a sale;
  * account mail is quiet; a settlement / refund / dispute subject no rule
    knows is `unrecognised`; a rupee payment or a mail missing its payment id
    is `incomplete` — loud, never booked on a guess;
  * the bank credit naming the gateway is paired to the payment(s) it settles
    and becomes transfer_in, and the cost it reveals (gross less what reached
    the bank) is written once as a platform fee; his card-bill debit and the
    deposit sweep that carry the same word are never candidates;
  * finance doctor #18: N/A, GREEN with the in-flight list, RED while a
    settlement is still income, RED when it cannot be told apart, RED when a
    sale is overdue and the bank has been read past it;
  * the bin reads contact@ through injected Gmail calls, dates in IST, and
    names the payer from the registry; the rail is registered and scheduled.
"""
from __future__ import annotations

import base64
import importlib.machinery
import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

from core import config, db
from modules.finance import doctor, pnl, razorpay_mail as rz

ROOT = Path(__file__).resolve().parents[1]
PAD = "    \n       \n        \n      "          # the table cells between everything
SENDER = "Payments <no-reply@razorpay.com>"
PID = "pay_U6yKjGm2Jacfg3"


def paid_body(amount="$  471  .25", pid=PID, customer="brandi@thecradlecompany.com"):
    return (f"#outlook a {{ padding:0; }}{PAD}{amount}   Payment Successful{PAD}"
            f"Payment Id  {pid}    Amount    {amount}      Customer Details   {customer}"
            f"   &nbsp;  +10000000000{PAD}You can view the payment details on the&nbsp; "
            f"Merchant Dashboard.   For further assistance, you can reach out to us&nbsp; here{PAD}")


PAID = ("Razorpay | Payment successful for Etherwise", paid_body())
OURS = ("Etherwise",)


class Parse(unittest.TestCase):
    def test_a_merchant_payment_is_revenue_for_the_registrys_client(self):
        verdict, p = rz.classify(PAID[0], SENDER, PAID[1], OURS)
        self.assertEqual(verdict, "paid")
        self.assertEqual((p["payment_id"], p["amount_minor"], p["currency"], p["customer_email"]),
                         (PID, 47125, "USD", "brandi@thecradlecompany.com"))
        r = rz.income_row(p, paid_date="2026-12-02", payer="The Cradle Company")
        self.assertEqual((r["canonical_key"], r["category"], r["pnl_bucket"], r["amount_minor"],
                          r["assignment_company"]),
                         (f"razorpay:{PID}", "income", "revenue", 47125, "The Cradle Company"))
        self.assertIn("brandi@thecradlecompany.com", r["description"])
        self.assertNotIn("+1", r["description"])                       # no phone in the ledger
        self.assertEqual(pnl.bucket(dict(r, source=rz.SOURCE, amount_base_minor=47125)), "revenue")
        # an address the registry does not know is booked under the address, not guessed
        r = rz.income_row(p, paid_date="2026-12-02", payer=None)
        self.assertEqual(r["assignment_company"], "brandi@thecradlecompany.com")

    def test_amount_shapes(self):
        for shown, minor in (("$  1,234  .5", 123450), ("$ 471", 47100), ("$ 0 .99", 99),
                             ("USD 2,000 .00", 200000)):
            p = rz.parse_paid(PAID[0], paid_body(amount=shown), OURS)
            self.assertEqual((p["incomplete"], p["amount_minor"]), (False, minor), shown)

    def test_a_receipt_for_something_he_bought_is_never_a_sale(self):
        # the customer-side receipt: same sender, no "Razorpay |", no Merchant Dashboard
        self.assertEqual(rz.classify("Payment successful for CHAAYOS", SENDER,
                                     "Rs. 240 paid to CHAAYOS  Payment Id pay_Abc12345678", OURS),
                         ("quiet", None))
        self.assertEqual(rz.classify("Payment receipt for your successful transaction on Jineshwari",
                                     SENDER, "", OURS)[0], "quiet")
        # another merchant's notification shape, forwarded or mis-sent: not ours
        self.assertEqual(rz.classify("Razorpay | Payment successful for Someone Else", SENDER,
                                     PAID[1], OURS)[0], "quiet")
        # ours by name but not the merchant mail (no dashboard, a customer copy)
        self.assertIsNone(rz.parse_paid(PAID[0], "Amount $ 471 .25  Payment Id " + PID, OURS))

    def test_account_mail_is_quiet_and_unknown_money_mail_is_loud(self):
        for subj in ("Razorpay | OTP to Verify Email", "Enablement of international payments",
                     "International payments request is successful", "Welcome to Razorpay"):
            self.assertEqual(rz.classify(subj, SENDER, "", OURS)[0], "quiet", subj)
        for subj in ("Settlement of INR 41,200.00 processed", "Refund processed for pay_X",
                     "A dispute has been raised on a payment", "Razorpay | Payment failed for Etherwise"):
            self.assertEqual(rz.classify(subj, SENDER, "", OURS)[0], "unrecognised", subj)

    def test_a_rupee_payment_or_a_missing_id_is_incomplete_never_booked(self):
        verdict, p = rz.classify(PAID[0], SENDER, paid_body(amount="₹  5,000  .00"), OURS)
        self.assertEqual((verdict, p["have"]["usd"], p["currency"]), ("incomplete", False, "INR"))
        verdict, p = rz.classify(PAID[0], SENDER, paid_body(pid="(pending)"), OURS)
        self.assertEqual((verdict, p["have"]["payment_id"]), ("incomplete", False))


class Ledger(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rz-"))
        self.db_path = self.tmp / "v3.db"
        db.migrate(self.db_path)
        self.conn = db.connect(self.db_path)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _pay(self, pid=PID, day="2026-12-02", gross=47125, payer="The Cradle Company"):
        p = {"payment_id": pid, "amount_minor": gross, "currency": "USD",
             "customer_email": "brandi@thecradlecompany.com"}
        return rz.commit(self.conn, [rz.income_row(p, paid_date=day, payer=payer)])

    def _bank(self, key, day, usd_minor, category="income", sign=1,
              desc="NEFT/N338261234567/RAZORPAY SOFTWARE PRIVATE LIMITED/HDFC0000523/"):
        self.conn.execute(
            "INSERT INTO transactions (canonical_key, record_id, source, category, pnl_bucket,"
            " amount_minor, amount_base_minor, currency, description, creation_dt)"
            " VALUES (?,?,?,?,?,?,?,'INR',?,?)",
            (key, key, "IDFC", category, "revenue" if category == "income" else "transfer",
             sign * usd_minor * 89, sign * usd_minor, desc, day))

    def _row(self, key):
        r = self.conn.execute("SELECT category, pnl_bucket, related_transaction_id, amount_minor,"
                              " substr(creation_dt,1,10) d FROM transactions WHERE canonical_key=?",
                              (key,)).fetchone()
        return dict(r) if r else None

    def _c18(self, today="2026-12-03"):
        self.conn.commit()
        res = doctor.run(self.db_path, today=today)
        return [c for c in res.checks if c.invariant.startswith("#18")][0]

    def test_commit_is_idempotent(self):
        self.assertEqual(self._pay()["inserted"], 1)
        self.assertEqual(self._pay(), {"inserted": 0, "already_present": 1})
        self.assertEqual(tuple(self.conn.execute(
            "SELECT pnl_bucket, amount_base_minor, fx_rate, assignment_company FROM transactions"
            " WHERE canonical_key=?", (f"razorpay:{PID}",)).fetchone()),
            ("revenue", 47125, "1", "The Cradle Company"))

    def test_the_settlement_becomes_a_transfer_and_reveals_the_cost(self):
        self._pay()
        self._bank("bank:rz1", "2026-12-05", 45500)                  # 96.6% of the $471.25
        # the two rows that only LOOK like it: his card bill, and the sweep that funds it
        self._bank("bank:ccbill", "2026-12-05", 45500, category="cc_settlement", sign=-1,
                   desc="Ecom/68354480/RazorpaySo/Tqw14FNsDj/Creditcardbill")
        self._bank("bank:sweep", "2026-12-05", 45500, category="internal_sweep",
                   desc="Auto sweep in from 10310484881/Principal:188573/ Ecom/68354480/RazorpaySo")
        self.assertEqual(len(rz.double_counted(self.conn)), 1)
        rep = rz.pair_landings(self.conn)
        self.assertEqual([(p["landing"], p["payments"], p["how"], p["cost_minor"]) for p in rep["paired"]],
                         [("bank:rz1", [f"razorpay:{PID}"], "one payment", 1625)])
        self.assertEqual(self._row("bank:rz1")["category"], "transfer_in")
        self.assertEqual(self._row("bank:rz1")["related_transaction_id"], f"razorpay:{PID}")
        self.assertEqual(self._row(f"razorpay:{PID}")["related_transaction_id"], "bank:rz1")
        fee = self._row(f"razorpay:FEE-{PID}")
        self.assertEqual((fee["category"], fee["pnl_bucket"], fee["amount_minor"], fee["d"]),
                         ("fee", "platform_fee", -1625, "2026-12-05"))
        self.assertEqual(self._row("bank:ccbill")["category"], "cc_settlement")
        self.assertEqual(self._row("bank:sweep")["category"], "internal_sweep")
        self.assertEqual(rz.in_flight(self.conn, "2026-12-06"), [])
        rep2 = rz.pair_landings(self.conn)                           # idempotent: no second fee
        self.assertEqual((rep2["paired"], len(rep2["already"])), ([], 1))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions WHERE canonical_key"
                                           " LIKE 'razorpay:FEE-%'").fetchone()[0], 1)

    def test_a_batch_settles_several_payments_and_an_escrow_credit_still_pairs(self):
        self._pay("pay_AAAAAAAAAAAA01", "2026-12-02", 47125)
        self._pay("pay_AAAAAAAAAAAA02", "2026-12-03", 32500)
        # the importer already filed this one as a transfer (its narration says ESCROW)
        self._bank("bank:batch", "2026-12-07", 76800, category="transfer_in",
                   desc="NEFT/N341/RAZORPAY SOFTWARE PVT LTD PAYMENT AGGREGATOR ESCROW ACCOUNT/")
        self.assertEqual(rz.double_counted(self.conn), [])           # never income: not counted twice
        rep = rz.pair_landings(self.conn)
        self.assertEqual((rep["paired"][0]["payments"], rep["paired"][0]["how"], rep["paired"][0]["cost_minor"]),
                         (["razorpay:pay_AAAAAAAAAAAA01", "razorpay:pay_AAAAAAAAAAAA02"],
                          "the open batch", 79625 - 76800))
        self.assertEqual(rz.in_flight(self.conn, "2026-12-08"), [])
        self.assertIsNotNone(self._row("razorpay:FEE-pay_AAAAAAAAAAAA01"))

    def test_a_credit_that_fits_nothing_is_left_alone_until_his_word(self):
        self._pay()
        self._bank("bank:odd", "2026-12-05", 20000)                  # under half: not it
        rep = rz.pair_landings(self.conn)
        self.assertEqual((rep["paired"], [u["landing"] for u in rep["unexplained"]]), ([], ["bank:odd"]))
        self.assertEqual(self._row("bank:odd")["category"], "income")
        self.assertEqual([u["landing"] for u in rz.ambiguous(self.conn)], ["bank:odd"])
        rz.LANDINGS_BY_HAND["bank:odd"] = (f"razorpay:{PID}",)
        try:
            rep = rz.pair_landings(self.conn)
        finally:
            rz.LANDINGS_BY_HAND.clear()
        self.assertEqual(rep["paired"][0]["how"], "his word")

    def test_doctor_18(self):
        self.assertEqual(self._c18().status, "N/A")
        self._pay()
        c = self._c18()
        self.assertEqual(c.status, "GREEN")
        self.assertIn("1 payment(s) not settled in the bank ledger yet", c.detail)
        self.assertEqual((c.deltas[0]["payer"], c.deltas[0]["amount_minor"], c.deltas[0]["expected_by"]),
                         ("The Cradle Company", 47125, "2027-01-01"))
        self._bank("bank:rz1", "2026-12-05", 45500)
        c = self._c18()
        self.assertEqual(c.status, "RED")
        self.assertIn("bucketize", c.fix)
        rz.pair_landings(self.conn)
        self.assertEqual(self._c18().status, "GREEN")

    def test_doctor_18_red_when_unclear_or_overdue(self):
        self._pay()
        self._bank("bank:odd", "2026-12-05", 20000)
        c = self._c18()
        self.assertEqual(c.status, "RED")
        self.assertIn("LANDINGS_BY_HAND", c.fix)
        self.conn.execute("DELETE FROM transactions WHERE canonical_key='bank:odd'")
        self._bank("bank:other", "2027-01-05", 1000, desc="UPI/someone")      # bank read past the window
        c = self._c18(today="2027-01-06")
        self.assertEqual(c.status, "RED")
        self.assertIn("another narration", c.detail)
        self.assertNotRegex(c.fix, r"\d")


class TheBin(unittest.TestCase):
    def _mod(self):
        loader = importlib.machinery.SourceFileLoader("frz", str(ROOT / "bin" / "finance-razorpay-mail"))
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("frz", loader))
        loader.exec_module(mod)
        return mod

    def test_fetch_reads_contact_through_the_gmail_api_and_dates_in_ist(self):
        mod = self._mod()
        calls = []

        def _list(tok, q, page_token=None):
            calls.append(q)
            return {"messages": [{"id": "m1"}]}

        def _get(tok, mid):
            return {"id": mid, "internalDate": "1796169537000",          # 2026-12-01 23:58:57 UTC
                    "payload": {"headers": [{"name": "From", "value": SENDER},
                                            {"name": "Subject", "value": PAID[0]}],
                                "mimeType": "text/html",
                                "body": {"data": base64.urlsafe_b64encode(PAID[1].encode()).decode()}}}
        mails = mod.fetch(45, _list=_list, _get=_get, _token=lambda: "tok")
        self.assertEqual(calls, ["from:razorpay.com newer_than:45d"])
        subj, text, day, sender = mails[0]
        self.assertEqual((subj, day, sender), (PAID[0], "2026-12-02", SENDER))     # 05:28 IST next day
        self.assertEqual(rz.classify(subj, sender, text, OURS)[1]["amount_minor"], 47125)

    def test_the_payer_is_the_registrys_billing_name(self):
        mod = self._mod()

        class Reg:
            by_id = {"the-cradle-company": {"name": "The Cradle Company",
                                            "billing": {"canonical": "The Cradle Company"}},
                     "no-billing": {"name": "Plain Name"}}

            def match_email(self, e):
                return {"brandi@thecradlecompany.com": "the-cradle-company",
                        "x@plain.com": "no-billing"}.get(e)
        self.assertEqual(mod.payer_of(Reg(), "brandi@thecradlecompany.com"), "The Cradle Company")
        self.assertEqual(mod.payer_of(Reg(), "x@plain.com"), "Plain Name")
        self.assertIsNone(mod.payer_of(Reg(), "stranger@example.com"))
        self.assertIsNone(mod.payer_of(Reg(), None))


class Registry(unittest.TestCase):
    def test_the_rail_is_registered_scheduled_and_rerunnable(self):
        from modules.cockpit import actions
        src = [s for s in config.SOURCES if s["key"] == "razorpay_mail"][0]
        self.assertEqual((src["task_name"], src["critical"], src["backs"], src["catch_up"]),
                         ("finance_razorpay_mail", True, "money", True))
        plist = ROOT / "launchd" / f"{src['launchd_label']}.plist"
        self.assertIn("bin/finance-razorpay-mail", plist.read_text())
        self.assertEqual(actions.RERUN_JOBS["finance_razorpay_mail"], src["launchd_label"])
        self.assertEqual(config.RAZORPAY_MERCHANT_NAMES, ("Etherwise",))


if __name__ == "__main__":
    unittest.main()
