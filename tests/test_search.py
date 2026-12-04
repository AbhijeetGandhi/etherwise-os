"""⌘K — the palette's server half and its page list (the cockpit redesign,
phase 4, 2026-12-05 — modules/cockpit/search.py, js/palette.js).

Pins what he asked for and the laws it lives under:
  * one box finds any page, view, client, invoice, transaction, person or
    cited fact; each group ranks exact, then starts-with, then the rest, and
    says how many it matched when it shows fewer;
  * every page-and-view link in the palette is a view its section really
    mounts, under the label its tab shows (Sales' five new ids are checked as
    soon as the rebuilt section carries them);
  * a transaction's link opens Money › Transactions with filters that select
    EXACTLY that row — proven by running the explorer's own code under node;
  * individual pay is never findable: payroll is one line per month, and a
    fixed-deposit sweep that names a payee is matched and shown without it;
  * the doctor gate: on RED there is no amount anywhere in the answer;
  * no Wise pay-link id or url ever leaves the server;
  * Ask is not search: the palette never posts /api/ask itself — it hands the
    question to Knowledge once, in memory, and Knowledge runs its own flow;
  * `q` is the only URL param; the test clock is underscored.
No network, no model: the Money reader and the registry are fixtures.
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
from pathlib import Path
from unittest import mock

from core import db, registry
from modules.cockpit import search as S

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "modules" / "cockpit" / "static"
JS = STATIC / "js"
TODAY = "2026-12-05"

REG = registry.loads_registry("""\
clients:
  -
    id: hermon
    name: Hermon
    aliases:
      - Consulting Systems B.V.
    emails:
      - hermon.example
  -
    id: horizons-aba
    name: Horizons ABA
    aliases:
      - Horizons ABA MidCo LLC
  -
    id: adelye
    name: Adelye
  -
    id: hero-marketing
    name: Hero Marketing Agency
  -
    id: celsius-herbs
    name: Celsius Herbs
  -
    id: southern-co
    name: Northwind Supply
    emails:
      - southernnevada.example
  -
    id: oldco
    name: OldCo
    kind: former
  -
    id: maybeco
    name: MaybeCo
    kind: prospect
    found_via: upwork
  -
    id: phonicflow
    name: PhonicFlow
    no_match: "True"
""")


def _r(dt, u, b="revenue", s="Wise-mail", d="payment", w=None, t=""):
    row = {"dt": dt, "m": dt[:7], "cm": dt[:7], "b": b, "u": u, "s": s, "t": t, "d": d}
    if w:
        row["w"] = w
    return row


# the ledger in the Money reader's own row shape (/api/money/transactions)
TX = [
    _r("2026-12-04", 650.0, d="Received money from Adelye Ltd with reference INV-2627-085", w="Adelye"),
    _r("2026-11-12", 5469.89, d="Received money from Consulting Systems BV", w="Hermon"),
    _r("2026-11-06", 4290.97, d="Received money from Consulting Systems B.V.", w="Hermon"),
    _r("2026-11-06", 120.0, d="Received money from Consulting Systems B.V. (expenses)", w="Hermon"),
    _r("2026-11-18", 1254.44, d="Received money from Horizons ABA MidCo LLC", w="Horizons ABA"),
    _r("2026-11-20", -250.0, b="refund", s="Upwork", d="(1) Hermon/Abhijeet - Refund Given", w="Hermon", t="Refund"),
    _r("2026-11-30", -1527.45, b="payroll", s="IDFC", d="NEFT/IDFB0000001/PERSON ONE/HDFC0001210/Salary nov",
       t="salary"),
    _r("2026-11-28", -2339.93, b="payroll", s="IDFC", d="NEFT/IDFB0000002/PERSON TWO/BARB0GOREAS/Salary nov",
       t="salary"),
    _r("2026-10-30", -1000.0, b="payroll", s="IDFC", d="NEFT/IDFB0000003/PERSON ONE/HDFC/Salary oct", t="salary"),
    _r("2026-11-30", 1408.91, b="sweep", s="IDFC",
       d="Auto sweep in from 1031/Principal:140891/ NEFT/IDFB/PERSON ONE/HDFC/Salary nov", t="internal_sweep"),
    _r("2025-11-30", 1342.38, b="sweep", s="IDFC",
       d="Auto sweep in from 1025/Principal:119973/ NEFT/IDFB/PERSON THREE/AMDN0000103/Nov", t="internal_sweep"),
    _r("2026-10-03", -114.67, b="opex", s="Card", d="GOOGLE WORKSPACE CYBS SI, MUMBAI"),
    _r("2026-11-27", -13.73, b="platform_fee", s="Wise", d="Wise Charges for: TRANSFER-2519560471"),
    _r("2026-11-30", -1722.9, b="transfer", s="Globaltize-mail", d="Withdrawal to Etherwise (no fee)"),
    _r("2026-10-05", -5000.0, b="owner_draw", s="IDFC", d="IMPS-OPM/619014665543/OWNER/PUNB0050300/Stocks"),
    _r("2026-09-12", -1.1, b="tax", s="Upwork-CSV", d="Withholding Tax", t="Other"),
    _r("2026-11-03", -12.22, b="uncategorized", s="Direct", d="Wise fee backfill", t="Other"),
]
GREEN = {"doctor": "GREEN", "blocked": False, "rows": TX, "count": len(TX)}
RED = {"doctor": "RED", "blocked": True, "reds": ["#1 dedup"], "rows": [], "count": 0, "sum_usd": 0.0}


def _seed(path: Path) -> None:
    now = "2026-12-05 10:00:00"
    with db.connect(path) as c:
        # ── invoices. The ids are FAKE ('…TESTONLY'): a real pay-link id is never
        # written into code or tests (invoices.py), and none may leave search().
        for iid, cid, no, issued, due, minor, state, reason, cust, paid_on in (
                ("wise:a1", "adelye", "INV-2627-085", "2026-11-09", "2026-11-16", 65000, "open", None, None, None),
                ("wise:h1", "hermon", "INV-2627-095", "2026-11-25", "2026-12-02", 605050, "open", None,
                 "Consulting Systems B.V.", None),
                ("wise:z2", "horizons-aba", "INV-2627-107", "2026-12-04", "2026-12-11", 125444, "open", None, None,
                 None),
                ("wise:z1", "horizons-aba", "INV-2627-092", "2026-11-17", "2026-11-24", 191400, "open", None, None,
                 None),
                ("wise:z0", "horizons-aba", None, "2026-11-01", "2026-11-08", None, "closed", "paid", None, None),
                ("wise:a0", "adelye", "INV-2627-080", "2026-10-20", "2026-10-27", 65000, "closed", "paid", None,
                 "2026-10-29"),
                ("wise:x1", None, "INV-2627-077", "2026-11-02", "2026-11-09", 50000, "closed", "invalidated",
                 "Somebody Else", None),
                ("wise:u1", "hermon", None, "2026-12-03", None, None, "unknown", None, None, None),
                ("wise:f1", None, "INV-9999-001", "2026-11-03", None, 99900, "foreign", None, "Not Us", None)):
            c.execute("INSERT INTO invoices (id, provider, url, client_id, customer_name, invoice_no, issued_on,"
                      " due_on, amount_minor, currency, state, closed_reason, paid_on, first_seen_at, updated_at)"
                      " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (iid, "wise", "https://wise.com/pay/r/" + iid[5:] + "TESTONLY", cid, cust, no, issued,
                       due, minor, "USD" if minor else None, state, reason, paid_on, now, now))
        # ── Ops people: two on Ops, one only in the ClickUp archive (gone_at)
        for i, (uid, name, day, src, gone) in enumerate((
                ("pat.kumar@team.example", "Pat Kumar", "2026-12-04", "ops", None),
                ("pat.kumar@team.example", "Pat Kumar", "2026-11-10", "ops", None),
                ("riya@team.example", "Riya Shah", "2026-11-25", "ops", None),
                ("ghost@team.example", "Ghost Person", "2026-12-01", "clickup", "2026-12-04"))):
            c.execute("INSERT INTO hours_entries (id, space_id, client_id, user_id, user_name, duration_ms,"
                      " start_ms, source, work_day, gone_at, first_seen_at, updated_at)"
                      " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                      (f"e{i}", "s1", "hermon", uid, name, 3600000, 0, src, day, gone, now, now))
        # ── cited facts (the FTS index fills itself from the facts triggers)
        c.execute("INSERT INTO sources (source_type, source_ref, content_hash, client_id, title, occurred_dt)"
                  " VALUES ('fathom','fathom/1','h1','hermon','Weekly','2026-12-01T09:00:00Z')")
        sid = c.execute("SELECT id FROM sources").fetchone()[0]
        facts = [("hermon", f"Hermon syncs HubSpot deal {i} every night", "stack", "client") for i in range(6)]
        facts += [(None, "The agency builds Make.com scenarios for onboarding", "overview", "agency")]
        for cid, text, cat, scope in facts:
            c.execute("INSERT INTO facts (source_id, client_id, category, fact_text, citation, confidence, scope)"
                      " VALUES (?,?,?,?,?,?,?)", (sid, cid, cat, text, "fathom/1 @ 00:01", "CONFIRMED", scope))


class _Case(unittest.TestCase):
    money = GREEN

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="search-"))
        self.path = self.tmp / "t.db"
        db.migrate(self.path)
        _seed(self.path)
        S.clear_cache()
        self.tx_mock = mock.patch("modules.cockpit.data.money_transactions", return_value=self.money).start()
        mock.patch("modules.cockpit.search._registry", return_value=REG).start()
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(S.clear_cache)
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def find(self, q):
        return S.search(self.path, q=q, _today=TODAY)

    @staticmethod
    def group(out, gid):
        return next((g for g in out["groups"] if g["id"] == gid), None)

    def titles(self, out, gid):
        g = self.group(out, gid)
        return [i["title"] for i in g["items"]] if g else []


# ── the shape of an answer ───────────────────────────────────────────────────
class Answer(_Case):
    def test_an_empty_box_answers_nothing_but_warms_the_ledger(self):
        out = self.find("")
        self.assertEqual(out["groups"], [])
        self.assertTrue(out["warmed"])
        self.assertEqual(self.tx_mock.call_count, 1)        # the next keystroke reads the cache
        self.find("hermon")
        self.assertEqual(self.tx_mock.call_count, 1)

    def test_one_letter_is_left_to_the_pages(self):
        out = self.find("h")
        self.assertEqual(out["groups"], [])
        self.assertTrue(out["short"])

    def test_every_item_says_what_it_is_and_where_it_goes(self):
        out = self.find("hermon")
        order = ["clients", "invoices", "transactions", "people", "knowledge"]
        ids = [g["id"] for g in out["groups"]]
        self.assertEqual(ids, ["clients", "invoices", "transactions", "knowledge"])   # nobody on Ops is "hermon"
        self.assertEqual(ids, sorted(ids, key=order.index))
        for g in out["groups"]:
            for it in g["items"]:
                for k in ("kind", "title", "sub", "where", "href"):
                    self.assertTrue(it.get(k), (g["id"], k, it))
                self.assertRegex(it["href"], r"^#/[a-z]+(\?|$)")

    def test_a_long_query_is_cut_and_control_characters_dropped(self):
        out = self.find("hermon\x00\x07" + "x" * 500)
        self.assertLessEqual(len(out["q"]), S.Q_MAX)
        self.assertNotIn("\x00", out["q"])


# ── clients ──────────────────────────────────────────────────────────────────
class Clients(_Case):
    def test_exact_then_starts_with_then_a_word_then_inside(self):
        self.assertEqual(self.titles(self.find("her"), "clients")[:3],
                         ["Hermon", "Hero Marketing Agency", "Celsius Herbs"])
        self.assertEqual(self.titles(self.find("hermon"), "clients"), ["Hermon"])

    def test_an_alias_finds_the_client_and_says_so(self):
        it = self.group(self.find("consulting systems"), "clients")["items"][0]
        self.assertEqual(it["title"], "Hermon")
        self.assertIn("also known as Consulting Systems B.V.", it["sub"])
        self.assertEqual(it["href"], "#/clients?client=hermon")
        self.assertEqual(it["where"], "Clients › Hermon")

    def test_a_mail_domain_counts_only_from_the_start_of_a_word(self):
        self.assertNotIn("Northwind Supply", self.titles(self.find("her"), "clients"))  # not "southern…"
        it = self.group(self.find("southernnevada"), "clients")["items"][0]
        self.assertEqual(it["title"], "Northwind Supply")
        self.assertIn("mail from southernnevada.example", it["sub"])

    def test_kinds_are_named_and_a_product_is_never_a_client(self):
        self.assertIn("Former client", self.group(self.find("oldco"), "clients")["items"][0]["sub"])
        maybe = self.group(self.find("maybeco"), "clients")["items"][0]["sub"]
        self.assertIn("Prospect", maybe)
        self.assertIn("found on Upwork", maybe)
        self.assertIsNone(self.group(self.find("phonicflow"), "clients"))

    def test_a_broken_registry_says_so_instead_of_finding_nobody(self):
        with mock.patch("modules.cockpit.search._registry", return_value=None):
            g = self.group(self.find("hermon"), "clients")
        self.assertIn("could not be read", g["error"])
        self.assertIsNone(g["total"])


# ── invoices ─────────────────────────────────────────────────────────────────
class Invoices(_Case):
    def test_by_number_in_any_spelling(self):
        for q in ("092", "#092", "INV-2627-092", "inv 092", "92"):
            items = self.group(self.find(q), "invoices")["items"]
            self.assertEqual(items[0]["title"], "INV-2627-092 · Horizons ABA", q)

    def test_by_amount_and_by_client(self):
        self.assertEqual(self.group(self.find("1914"), "invoices")["items"][0]["title"], "INV-2627-092 · Horizons ABA")
        self.assertEqual(self.group(self.find("$6,050.50"), "invoices")["items"][0]["title"],
                         "INV-2627-095 · Hermon")
        both = [i["title"] for i in self.group(self.find("adelye 650"), "invoices")["items"]]
        self.assertEqual(both, ["INV-2627-085 · Adelye", "INV-2627-080 · Adelye"])     # open before paid

    def test_state_words_list_that_state_latest_first(self):
        late = self.group(self.find("late"), "invoices")["items"]
        self.assertEqual([i["title"] for i in late],
                         ["INV-2627-085 · Adelye", "INV-2627-092 · Horizons ABA", "INV-2627-095 · Hermon"])
        self.assertIn("19 days late", late[0]["sub"])
        self.assertEqual(late[0]["tone"], "late")
        self.assertIn("INV-2627-077 · Somebody Else",
                      [i["title"] for i in self.group(self.find("cancelled"), "invoices")["items"]])

    def test_open_opens_owed_to_you_and_closed_opens_the_clients_money_tab(self):
        out = self.find("horizons")
        by = {i["title"]: i for i in self.group(out, "invoices")["items"]}
        self.assertEqual(by["INV-2627-092 · Horizons ABA"]["href"], "#/money?view=owed")
        self.assertEqual(by["INV-2627-092 · Horizons ABA"]["where"], "Money › Owed to you")
        paid = by["Invoice (no number) · Horizons ABA"]
        self.assertEqual(paid["href"], "#/clients?client=horizons-aba&tab=money")
        self.assertIn("Paid (the day is not recorded)", paid["sub"])
        self.assertIn("amount not known", paid["sub"])
        self.assertNotIn("amount", paid)                     # not known is not $0
        self.assertEqual(self.group(self.find("080"), "invoices")["items"][0]["sub"].split(" · ")[0], "Paid 29 Oct")

    def test_an_unverified_link_says_so(self):
        it = [i for i in self.group(self.find("unknown"), "invoices")["items"]][0]
        self.assertIn("Not verified", it["sub"])
        self.assertEqual(it["href"], "#/money?view=owed")

    def test_someone_elses_link_and_every_pay_link_stay_on_the_server(self):
        out = self.find("INV-9999-001")
        self.assertIsNone(self.group(out, "invoices"))
        for q in ("hermon", "horizons", "late", "paid", "092", "wise"):
            blob = json.dumps(self.find(q))
            self.assertNotIn("wise.com/pay", blob, q)
            self.assertNotIn("TESTONLY", blob, q)
            self.assertNotIn("wise:", blob, q)


# ── transactions ─────────────────────────────────────────────────────────────
class Transactions(_Case):
    def test_an_amount_to_the_cent_comes_first_and_whole_dollars_next(self):
        items = self.group(self.find("1254.44"), "transactions")["items"]
        self.assertEqual((items[0]["title"], items[0]["amount"]), ("Horizons ABA", 1254.44))
        self.assertEqual(self.group(self.find("1254"), "transactions")["items"][0]["amount"], 1254.44)

    def test_a_client_name_finds_their_payments_newest_first(self):
        g = self.group(self.find("hermon"), "transactions")
        self.assertEqual([i["amount"] for i in g["items"]], [-250.0, 5469.89, 4290.97, 120.0])
        self.assertTrue(all(i["where"] == "Money › Transactions" for i in g["items"]))
        self.assertIn("Income via Wise", g["items"][1]["sub"])

    def test_words_are_anded_like_the_explorers_box(self):
        self.assertEqual([i["amount"] for i in self.group(self.find("hermon expenses"), "transactions")["items"]],
                         [120.0])

    def test_payroll_is_one_line_per_month_and_never_a_salary(self):
        g = self.group(self.find("payroll"), "transactions")
        self.assertEqual([(i["title"], i["amount"]) for i in g["items"]],
                         [("Payroll for November 2026", -3867.38), ("Payroll for October 2026", -1000.0)])
        self.assertEqual(g["items"][0]["href"], "#/money?view=tx&what=payroll&when=m%3A2026-11")
        for q in ("person one", "PERSON TWO", "1527.45", "2339.93", "1527", "hdfc0001210"):
            blob = json.dumps(self.find(q)["groups"])          # the answer, not the echo of the question
            self.assertNotIn("PERSON", blob, q)
            self.assertNotIn("1527.45", blob, q)
            self.assertNotIn("2339.93", blob, q)

    def test_a_sweep_that_names_a_payee_is_found_and_shown_without_it(self):
        for q in ("person one", "person three", "amdn0000103"):
            self.assertIsNone(self.group(self.find(q), "transactions"), q)
        moves = self.group(self.find("auto-sweep"), "transactions")["items"]
        self.assertEqual({i["title"] for i in moves},
                         {"Auto-sweep from a fixed deposit to cover a salary payment",
                          "Auto-sweep from a fixed deposit to cover a payment"})

    def test_a_long_list_admits_it_and_offers_the_explorer(self):
        g = self.group(self.find("wise"), "transactions")
        self.assertGreater(g["total"], len(g["items"]))
        self.assertEqual(len(g["items"]), S.CAP["transactions"])
        self.assertEqual(g["more"]["href"], "#/money?view=tx&what=all&when=all&q=wise")
        amt = self.group(self.find("650"), "transactions")
        self.assertNotIn("more", amt)                         # one match: nothing more to see

    def test_vendor_rows_read_by_vendor_the_rest_by_their_own_line(self):
        self.assertEqual(self.titles(self.find("google"), "transactions"), ["GOOGLE WORKSPACE CYBS SI"])
        self.assertEqual(self.titles(self.find("withdrawal"), "transactions"), ["Withdrawal to Etherwise (no fee)"])


# ── people ───────────────────────────────────────────────────────────────────
class People(_Case):
    def test_ops_users_only_the_archive_never_and_no_address(self):
        g = self.group(self.find("pat"), "people")
        self.assertEqual([i["title"] for i in g["items"]], ["Pat Kumar"])
        self.assertEqual(g["items"][0]["href"], "#/team")
        self.assertIn("last logged 4 Dec", g["items"][0]["sub"])
        self.assertIsNone(self.group(self.find("ghost"), "people"))
        self.assertNotIn("team.example", json.dumps(self.find("riya")))
        self.assertNotIn(" h ", g["items"][0]["sub"])         # hours are Team's, by week


# ── knowledge ────────────────────────────────────────────────────────────────
class Knowledge(_Case):
    def test_facts_link_to_the_free_search_and_a_cap_admits_itself(self):
        g = self.group(self.find("hubspot"), "knowledge")
        self.assertEqual(g["total"], 6)
        self.assertEqual(len(g["items"]), S.CAP["knowledge"])
        self.assertFalse(g["capped"])
        self.assertEqual(g["items"][0]["href"], "#/knowledge?view=ask&q=hubspot")
        self.assertTrue(g["items"][0]["sub"].startswith("Hermon · stack · confirmed"))
        agency = self.group(self.find("onboarding"), "knowledge")["items"][0]
        self.assertTrue(agency["sub"].startswith("About Etherwise"))

    def test_two_letters_are_not_a_question_for_the_index(self):
        self.assertIsNone(self.group(self.find("hu"), "knowledge"))


# ── the doctor gate, and a group that fails ──────────────────────────────────
class GatedMoney(_Case):
    money = RED

    def test_red_shows_why_and_no_amount_anywhere(self):
        for q in ("hermon", "1914", "late", "payroll", "092"):
            out = self.find(q)
            self.assertEqual(out["doctor"], "RED")
            self.assertIsNone(self.group(out, "invoices"), q)
            self.assertIsNone(self.group(out, "transactions"), q)
            gate = self.group(out, "money")
            self.assertTrue(gate["blocked"])
            self.assertEqual(gate["items"][0]["href"], "#/money")
            blob = json.dumps(out)
            self.assertNotIn('"amount"', blob, q)
            self.assertNotIn("6050", blob, q)
        self.assertEqual(self.titles(self.find("hermon"), "clients"), ["Hermon"])   # names are not figures


class Failure(_Case):
    def test_one_group_failing_says_so_and_spares_the_rest(self):
        with mock.patch("modules.cockpit.search._invoices", side_effect=RuntimeError("table locked")):
            out = self.find("hermon")
        g = self.group(out, "invoices")
        self.assertIn("could not be searched", g["error"])
        self.assertIsNone(g["total"])
        self.assertEqual(g["items"], [])
        self.assertTrue(self.group(out, "clients")["items"])
        self.assertTrue(self.group(out, "transactions")["items"])


# ── the cache ────────────────────────────────────────────────────────────────
class Cache(_Case):
    def test_the_ledger_is_read_once_until_the_database_moves(self):
        self.find("hermon")
        self.find("horizons")
        self.assertEqual(self.tx_mock.call_count, 1)
        with db.connect(self.path) as c:                     # a sync writes something
            c.execute("INSERT INTO sync_cursors (name, value) VALUES ('palette-test', 'x')")
        self.find("hermon")
        self.assertEqual(self.tx_mock.call_count, 2)

    def test_it_never_outlives_its_minute(self):
        self.find("hermon")
        with mock.patch.object(S, "CACHE_TTL_S", -1.0):     # every read is past its minute
            self.find("hermon")
        self.assertEqual(self.tx_mock.call_count, 2)


# ── the route ────────────────────────────────────────────────────────────────
class Route(_Case):
    def setUp(self):
        super().setUp()
        from modules.cockpit import server
        self.server = server
        self.httpd = server.make_server("127.0.0.1", 0, self.path, "tok")
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def get(self, path, token="tok"):
        req = urllib.request.Request(self.base + path, headers={"X-Cockpit-Token": token} if token else {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_registered_with_q_as_its_only_url_param(self):
        self.assertIs(self.server.GET_ROUTES["/api/search"], S.search)
        status, out = self.get("/api/search?q=hermon&_today=2020-01-01&today=2020-01-01")
        self.assertEqual(status, 200, out)
        self.assertEqual(out["q"], "hermon")
        self.assertNotEqual(out["as_of"], "2020-01-01")          # the clock is not a request param
        self.assertEqual(out["groups"][0]["items"][0]["title"], "Hermon")

    def test_locked_without_the_token(self):
        self.assertEqual(self.get("/api/search?q=hermon", token=None)[0], 401)


# ═══════════════════════════════════════════════════════════════════════════
# The browser half, under node: the page list, the pure helpers, and the proof
# that a transaction's link selects exactly its row in the explorer.
# ═══════════════════════════════════════════════════════════════════════════

def _node():
    return shutil.which("node")


LIFT = r"""
const fs = require("fs");
const lift = (src, name) => {
  const start = src.indexOf("export function " + name + "(");
  if (start < 0) throw new Error(name + " not found");
  const end = src.indexOf("\n}\n", start);              // house style: closing brace at column 0
  return src.slice(start + "export ".length, end + 3);
};
const liftConst = (src, name) => {
  const start = src.indexOf("export const " + name + " = ");
  if (start < 0) throw new Error(name + " not found");
  const end = src.indexOf("\n};\n", start);
  return src.slice(start + "export ".length, end + 4);
};
"""

PAL_PURE = ("fold", "tokensOf", "tierOf", "buildPages", "rankPages", "highlight", "sanitizeRecent",
            "pushRecent", "isCmdK")
TX_PURE = ("railOf", "categoryOf", "isMove", "viewBuckets", "amountOf", "parseTxQuery", "payeeOf", "shownDesc",
           "prepRows", "foldPayroll", "monthAdd", "rangeOf", "inRangeTx", "passTx", "selectTx", "txStateFrom")


def _sections():
    """app.js SECTIONS, as the browser receives them (id, group, label, icon, file)."""
    app = (JS / "app.js").read_text()
    out = []
    for m in re.finditer(r'\{ id: "(\w+)", group: "([^"]+)", label: "([^"]+)", icon: "([^"]+)",'
                         r'[^\n]*import\("\./sections/(\w+)\.js"\)', app):
        out.append({"id": m.group(1), "group": m.group(2), "label": m.group(3), "icon": m.group(4),
                    "file": m.group(5)})
    return out


class _Node(unittest.TestCase):
    def node(self, script, payload):
        node = _node()
        if not node:
            self.skipTest("node not installed")
        with tempfile.TemporaryDirectory() as td:
            drv = Path(td) / "drv.cjs"
            drv.write_text(LIFT + script)
            job = Path(td) / "job.json"
            job.write_text(json.dumps(payload))
            r = subprocess.run([node, str(drv), str(job)], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr[:1200])
            return json.loads(r.stdout)

    def palette(self, exprs, extra=None):
        script = r"""
const job = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const pal = fs.readFileSync(job.palette, "utf8");
const body = job.names.map((n) => lift(pal, n)).join("\n") + "\n" + liftConst(pal, "PAGE_INFO");
const out = {};
for (const [k, expr] of Object.entries(job.exprs)) {
  out[k] = new Function("SECTIONS", "EXTRA", body + "\nconst PAGES = buildPages(SECTIONS, PAGE_INFO);\nreturn (" + expr + ");")(job.sections, job.extra);
}
console.log(JSON.stringify(out));
"""
        return self.node(script, {"palette": str(JS / "palette.js"), "names": PAL_PURE, "exprs": exprs,
                                  "sections": _sections(), "extra": extra})


class PageList(_Node):
    def test_every_view_listed_is_a_tab_its_section_mounts(self):
        info = self.palette({"info": "PAGE_INFO"})["info"]
        files = {s["id"]: s["file"] for s in _sections()}
        checked = 0
        for sid, meta in info.items():
            self.assertIn(sid, files, f"PAGE_INFO names a section app.js does not have: {sid}")
            src = (JS / "sections" / f"{files[sid]}.js").read_text()
            views = meta.get("views") or []
            if sid == "pipeline" and not all(f'id: "{v[0]}"' in src for v in views):
                # Sales is being rebuilt in parallel (phase 3a) with these five FIXED
                # ids; this check switches itself on once the section carries them.
                continue
            for vid, label, *_ in views:
                self.assertIn(f'{{ id: "{vid}", label: "{label}" }}', src,
                              f"{sid}: view {vid!r} / {label!r} is not a tab {files[sid]}.js mounts")
                checked += 1
        self.assertGreaterEqual(checked, 20)

    def test_sales_carries_the_five_ids_the_lead_fixed(self):
        info = self.palette({"info": "PAGE_INFO"})["info"]
        # the five business views lead; the seven Lab views (the old Pipeline
        # tab, ids unchanged) follow them — added at integration, 2026-12-05
        views = [v[:2] for v in info["pipeline"]["views"]]
        self.assertEqual(views[:5],
                         [["overview", "Overview"], ["upwork", "Upwork"], ["linkedin", "LinkedIn"],
                          ["deals", "Leads & deals"], ["winback", "Win-back"]])
        self.assertEqual([v[0] for v in views[5:]],
                         ["flow", "scanner", "proposals", "talks", "after", "leads", "tests"])

    def test_every_section_is_a_page_with_a_line_saying_what_it_is(self):
        got = self.palette({"pages": "PAGES.filter((p) => !p.key.includes(':')).map((p) => [p.key, p.href, p.sub])"})
        ids = [s["id"] for s in _sections()]
        self.assertEqual([p[0] for p in got["pages"]], ids)
        for key, href, sub in got["pages"]:
            self.assertEqual(href, "#/" + key)
            self.assertTrue(sub, key)

    def test_money_deep_links_are_the_explorers_own_views(self):
        deep = self.palette({"d": "PAGE_INFO.money.deep"})["d"]
        tx = (JS / "sections" / "money_tx.js").read_text()
        for label, query, *_ in deep:
            what = re.search(r"what=(\w+)", query).group(1)
            self.assertIn(f'["{what}", "{label.split(" › ")[-1]}"', tx, label)

    def test_ranking(self):
        got = self.palette({
            "owed": "rankPages(PAGES, 'owed')[0].href",
            "money": "rankPages(PAGES, 'money').slice(0, 3).map((p) => p.href)",
            "invoices": "rankPages(PAGES, 'invoices')[0].href",
            "runlog": "rankPages(PAGES, 'run log')[0].href",
            "payroll": "rankPages(PAGES, 'payroll').map((p) => p.href)",
            "empty": "rankPages(PAGES, '').some((p) => p.searchOnly)",
            "nothing": "rankPages(PAGES, 'zzqx').length",
            "tiers": "[tierOf('Hermon', 'hermon'), tierOf('Hermon', 'her'), tierOf('Celsius Herbs', 'her'),"
                     " tierOf('Southern', 'her'), tierOf('Hermon', 'xyz')]",
        })
        self.assertEqual(got["owed"], "#/money?view=owed")
        self.assertEqual(got["money"], ["#/money", "#/money?view=month", "#/money?view=owed"])
        self.assertEqual(got["invoices"], "#/money?view=owed")
        self.assertEqual(got["runlog"], "#/activity?view=today")
        self.assertIn("#/money?view=tx&what=payroll", got["payroll"])
        self.assertFalse(got["empty"])                        # deep links only when typed for
        self.assertEqual(got["nothing"], 0)
        self.assertEqual(got["tiers"], [0, 1, 2, 3, None])

    def test_the_server_ranks_names_the_same_way(self):
        js = self.palette({"t": "EXTRA.map(([n, q]) => tierOf(n, q))"},
                          extra=[["Hermon", "hermon"], ["Hermon", "her"], ["Celsius Herbs", "her"],
                                 ["Southern", "her"], ["Horizons ABA", "aba hor"], ["Hermon", "xyz"]])["t"]
        py = [S._tier(registry.norm(n), registry.norm(q), S._tokens(registry.norm(q)))
              for n, q in [["Hermon", "hermon"], ["Hermon", "her"], ["Celsius Herbs", "her"], ["Southern", "her"],
                           ["Horizons ABA", "aba hor"], ["Hermon", "xyz"]]]
        self.assertEqual(js, py)


class Helpers(_Node):
    def test_recent_jumps_from_storage_are_input_not_truth(self):
        got = self.palette({"r": "sanitizeRecent(EXTRA, ['money', 'clients'])"}, extra=[
            {"title": "Owed to you", "href": "#/money?view=owed", "kind": "page", "icon": "wallet", "at": 1},
            {"title": "again", "href": "#/money?view=owed"},                       # a duplicate link
            {"title": "x", "href": "javascript:alert(1)"},
            {"title": "x", "href": "https://elsewhere.example/#/money"},
            {"title": "x", "href": "#/nosuchsection"},
            {"title": "", "href": "#/clients"},
            {"title": "Hermon", "href": "#/clients?client=hermon", "kind": "<b>", "icon": "\"><svg"},
            "junk", None, 7,
        ])["r"]
        self.assertEqual([x["href"] for x in got], ["#/money?view=owed", "#/clients?client=hermon"])
        self.assertEqual((got[1]["kind"], got[1]["icon"]), ("page", "clock"))
        pushed = self.palette({"p": "pushRecent(EXTRA, {title: 'B', href: '#/b'}, 3).map((x) => x.href)"},
                              extra=[{"href": "#/a"}, {"href": "#/b"}, {"href": "#/c"}, {"href": "#/d"}])["p"]
        self.assertEqual(pushed, ["#/b", "#/a", "#/c"])

    def test_cmd_k_on_a_mac_ctrl_k_elsewhere_and_never_kill_line(self):
        got = self.palette({
            "mac": "[isCmdK({metaKey: true, key: 'k'}, true), isCmdK({ctrlKey: true, key: 'k'}, true),"
                   " isCmdK({metaKey: true, key: 'K', code: 'KeyK'}, true)]",
            "pc": "[isCmdK({ctrlKey: true, key: 'k'}, false), isCmdK({metaKey: true, key: 'k'}, false)]",
            "no": "[isCmdK({metaKey: true, shiftKey: true, key: 'k'}, true), isCmdK({metaKey: true, altKey: true,"
                  " key: 'k'}, true), isCmdK({key: 'k'}, true), isCmdK({metaKey: true, key: 'j'}, true)]",
        })
        self.assertEqual(got["mac"], [True, False, True])
        self.assertEqual(got["pc"], [True, False])
        self.assertEqual(got["no"], [False, False, False, False])

    def test_highlight_marks_what_was_typed(self):
        got = self.palette({"h": "highlight('Horizons ABA', 'aba hor')", "one": "highlight('Hermon', 'h')"})
        self.assertEqual(got["h"], [["Hor", True], ["izons ", False], ["ABA", True]])
        self.assertEqual(got["one"], [["Hermon", False]])     # one letter marks nothing


class TransactionLinks(_Node):
    """Each link the server writes for a transaction, read by the explorer's
    OWN code (txStateFrom → selectTx, lifted from money_tx.js): exactly that row
    comes back — and a payroll month comes back as that month's one line."""

    def test_every_link_selects_exactly_its_row(self):
        prepped = S.prep_transactions(TX)
        links = [{"href": S.tx_link(r), "dt": r["dt"], "c": r["c"], "b": r["b"], "agg": r["agg"]} for r in prepped]
        script = r"""
const job = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const tx = fs.readFileSync(job.tx, "utf8"), money = fs.readFileSync(job.money, "utf8");
const body = job.names.map((n) => lift(tx, n)).join("\n") + "\n" + lift(money, "whoOf");
const run = new Function("ROWS", "LINKS", body + `
  const prep = prepRows(ROWS, whoOf);
  return LINKS.map((l) => {
    const st = txStateFrom(new URLSearchParams(l.href.split("?")[1]));
    const got = selectTx(prep, st, "2026-12").rows;
    return got.map((x) => [x.dt, x.c, x.b, !!x.agg]);
  });`);
console.log(JSON.stringify(run(job.rows, job.links)));
"""
        got = self.node(script, {"tx": str(JS / "sections" / "money_tx.js"), "money": str(JS / "sections" / "money.js"),
                                 "names": TX_PURE, "rows": TX, "links": links})
        self.assertEqual(len(got), len(links))
        for link, rows in zip(links, got):
            self.assertEqual(len(rows), 1, (link["href"], rows))
            dt, c, b, agg = rows[0]
            self.assertEqual((c, b, agg), (link["c"], link["b"], link["agg"]), link["href"])
            if not link["agg"]:
                self.assertEqual(dt, link["dt"], link["href"])

    def test_the_python_names_are_the_explorers_names(self):
        sources = ["Wise", "Wise-mail", "Upwork", "Upwork-CSV", "Upwork-MCP", "Globaltize-mail", "Stripe",
                   "PayPal-mail", "Razorpay-mail", "IDFC", "Bank", "Card", "Direct", "Mystery", ""]
        buckets = ["revenue", "refund", "platform_fee", "tax", "payroll", "opex", "owner_draw", "transfer",
                   "sweep", "cc_settlement", "uncategorized"]
        script = r"""
const job = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const tx = fs.readFileSync(job.tx, "utf8");
const f = new Function("S", "B", lift(tx, "railOf") + lift(tx, "categoryOf") + lift(tx, "viewBuckets")
  + "return [S.map(railOf), B.map(categoryOf), ['in','out','payroll','fees','tools','taxes','draws','moves'].map((w) => [w, viewBuckets(w)])];");
console.log(JSON.stringify(f(job.s, job.b)));
"""
        rails, cats, views = self.node(script, {"tx": str(JS / "sections" / "money_tx.js"), "s": sources, "b": buckets})
        self.assertEqual(rails, [S._rail(s) for s in sources])
        self.assertEqual(cats, [S._category(b) for b in buckets])
        for what, bs in views:
            if what == "out":
                continue                                     # a filter view; no row links to it
            for b in bs:
                self.assertEqual(S._VIEW_OF[b], what, b)


# ── the wiring: the shell, Knowledge's hook, the stylesheet ──────────────────
class Wiring(unittest.TestCase):
    def test_the_palette_imports_only_the_house_and_never_asks_or_sends(self):
        src = (JS / "palette.js").read_text()
        self.assertEqual(re.findall(r'^import .* from "([^"]+)";', src, flags=re.M), ["./ui.js"])
        for bad in ('"/api/ask"', "fetch(", "innerHTML", "html:", "/api/send", "send_message", "post("):
            self.assertNotIn(bad, src, bad)
        self.assertIn('"/api/search?q="', src)
        self.assertIn("ew_cockpit_palette_recent", src)

    def test_knowledge_takes_the_question_once_and_runs_its_own_ask(self):
        src = (JS / "sections" / "knowledge.js").read_text()
        self.assertIn('import { takeAskHandoff } from "../palette.js";', src)
        hook = src[src.index("const handed = takeAskHandoff();"):]
        self.assertIn("Promise.resolve().then(run)", hook[:300])
        self.assertNotRegex(src, r'params\.get\("(ask|question)"\)')   # never from the URL
        self.assertEqual(src.count('ctx.post("/api/ask"'), 1)         # one ask flow

    def test_the_shell_opens_it_respects_an_input_that_keeps_cmd_k_and_mutes_its_own_keys(self):
        app = (JS / "app.js").read_text()
        self.assertIn('from "./palette.js"', app)
        self.assertIn("initPalette({ sections: SECTIONS, api, jump })", app)
        self.assertIn("mountPalettePill()", app)
        self.assertIn("e.defaultPrevented", app)
        self.assertIn("[data-keeps-cmdk]", app)
        digits = app[app.index("keyboard: 1–7"):]
        self.assertIn("if (isPaletteOpen()) return;", digits[:400])
        # the section list itself is untouched (tests elsewhere read its order)
        self.assertEqual([s["id"] for s in _sections()][:7],
                         ["home", "work", "clients", "pipeline", "money", "team", "week"])

    def test_the_stylesheet_is_linked_and_holds_no_colour_literal(self):
        html = (STATIC / "index.html").read_text()
        self.assertIn('/static/css/palette.css', html)
        css = re.sub(r"/\*.*?\*/", "", (STATIC / "css" / "palette.css").read_text(), flags=re.S)
        self.assertNotRegex(css, r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(")
        for cls in (".pal-pill", ".pal-backdrop", ".pal ", ".pal-opt", ".pal-opt.is-sel", ".pal-ask",
                    ".pal-gate", ".pal-foot", 'html[data-theme="dark"] .pal-backdrop'):
            self.assertIn(cls, css, cls)

    def test_both_files_parse_under_node(self):
        node = _node()
        if not node:
            self.skipTest("node not installed")
        for rel in ("palette.js", "app.js", "sections/knowledge.js"):
            with tempfile.TemporaryDirectory() as td:
                mjs = Path(td) / "check.mjs"
                mjs.write_text((JS / rel).read_text())
                r = subprocess.run([node, "--check", str(mjs)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"{rel}: {r.stderr[:400]}")


if __name__ == "__main__":
    unittest.main()
