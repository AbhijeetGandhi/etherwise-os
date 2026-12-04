"""Money › Transactions — the explorer's arithmetic, driven under node (2026-12-04).

His words: "in money tab the filter needs to be better." What this pins:
  * the views pick the right ledger buckets; the totals LEAVE OUT money moving
    between his own accounts unless that is the view, and count what they left;
  * sums are whole cents (0.10 + 0.20 is 0.30, not 0.30000000000000004);
  * payroll is one row per month and no filter, amount or search can pick an
    individual salary back out — nor a fixed-deposit sweep's bank line;
  * the date range, by the day the money moved or by the billed month;
  * the search syntax: client:hermon via:wise >1000 <5000 cat:fees "two words";
  * plain rail names for every source the live ledger has;
  * the URL round-trips the whole selection; junk in it falls back safely;
  * the CSV quotes properly, cannot carry a spreadsheet formula, and writes
    amounts from cents;
plus the wiring: money.js mounts Transactions and Owed to you, a remembered
or bookmarked "ledger" lands on Transactions, money2.css is linked after
home.css and holds no colour literal.

The pure functions are lifted out of the shipped module by their column-0
closing brace (the house style, as TestPayerLabels does for whoOf), so the
test runs the exact code the browser runs.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "modules" / "cockpit" / "static"
SECTIONS = STATIC / "js" / "sections"

PURE = ("railOf", "categoryOf", "isMove", "viewBuckets", "amountOf", "parseTxQuery", "payeeOf",
        "shownDesc", "prepRows", "foldPayroll", "monthAdd", "rangeOf", "inRangeTx", "passTx",
        "selectTx", "countedTx", "totalsTx", "sortTx", "groupTx", "seriesTx", "csvTx",
        "txStateFrom", "txStateTo")

DRIVER = r"""
const fs = require("fs");
const lift = (src, name) => {
  const start = src.indexOf("export function " + name + "(");
  if (start < 0) throw new Error(name + " not found");
  const end = src.indexOf("\n}\n", start);           // house style: closing brace at column 0
  return src.slice(start + "export ".length, end + 3);
};
const tx = fs.readFileSync(process.argv[2], "utf8");
const money = fs.readFileSync(process.argv[3], "utf8");
const names = JSON.parse(process.argv[4]);
const job = JSON.parse(fs.readFileSync(process.argv[5], "utf8"));
const body = names.map((n) => lift(tx, n)).join("\n") + "\n" + lift(money, "whoOf");
const out = {};
const helpers = "\nconst st = (p) => Object.assign(txStateFrom(new URLSearchParams('')), p || {});"
  + "\nconst prep = (rows) => prepRows(rows, whoOf);";
for (const [k, expr] of Object.entries(job.exprs)) {
  const fn = new Function("ROWS", body + helpers + "\nreturn (" + expr + ");");
  out[k] = fn(job.rows);
}
console.log(JSON.stringify(out));
"""

# rows in the server's own shape (/api/money/transactions)
ROWS = [
    {"dt": "2026-12-02", "m": "2026-12", "cm": "2026-12", "b": "revenue", "u": 471.25, "s": "Razorpay-mail",
     "t": "", "d": "Razorpay payment from The Cradle Company", "w": "The Cradle Company"},
    {"dt": "2026-12-01", "m": "2026-11", "cm": "2026-12", "b": "revenue", "u": 800.0, "s": "Upwork",
     "t": "Hourly", "d": "(44145310) Amanda T - 20:00 hrs @ $40.00/hr", "w": "Amanda Thomas"},
    {"dt": "2026-11-30", "m": "2026-11", "cm": "2026-11", "b": "revenue", "u": 1722.9, "s": "Globaltize-mail",
     "t": "", "d": "Globaltize paid for AI & Automation Dev", "w": "Globaltize LLC"},
    {"dt": "2026-11-30", "m": "2026-11", "cm": "2026-11", "b": "transfer", "u": -1722.9, "s": "Globaltize-mail",
     "t": "", "d": "Withdrawal to Etherwise (no fee)"},
    {"dt": "2026-11-30", "m": "2026-11", "cm": "2026-11", "b": "payroll", "u": -1527.45, "s": "IDFC",
     "t": "salary", "d": "NEFT/IDFB0000001/PERSON ONE/HDFC0001210/Salary nov"},
    {"dt": "2026-11-28", "m": "2026-11", "cm": "2026-11", "b": "payroll", "u": -2339.93, "s": "IDFC",
     "t": "salary", "d": "NEFT/IDFB0000002/PERSON TWO/BARB0GOREAS/Salary nov"},
    {"dt": "2026-11-30", "m": "2026-11", "cm": "2026-11", "b": "sweep", "u": 1408.91, "s": "IDFC",
     "t": "internal_sweep", "d": "Auto sweep in from 1031/Principal:140891/ NEFT/IDFB/PERSON ONE/HDFC/Salary nov"},
    {"dt": "2026-11-24", "m": "2026-11", "cm": "2026-11", "b": "refund", "u": -335.83, "s": "Upwork",
     "t": "Refund", "d": "(44099615) Brandi Jordan/Abhijeet Gandhi - Refund Given", "w": "The Cradle Company"},
    {"dt": "2026-11-18", "m": "2026-11", "cm": "2026-11", "b": "revenue", "u": 1254.0, "s": "Wise-mail",
     "t": "", "d": "Received money from Horizons ABA MIdCo LLC with reference INV-2627-087", "w": "Horizons ABA"},
    {"dt": "2026-11-17", "m": "2026-11", "cm": "2026-11", "b": "platform_fee", "u": -43.21, "s": "PayPal-mail",
     "t": "", "d": "PayPal fee"},
    {"dt": "2026-11-05", "m": "2026-11", "cm": "2026-11", "b": "cc_settlement", "u": -700.0, "s": "IDFC",
     "t": "", "d": "Card bill"},
    {"dt": "2026-11-03", "m": "2026-11", "cm": "2026-11", "b": "uncategorized", "u": -12.22, "s": "Direct",
     "t": "Other", "d": "Wise fee backfill"},
    {"dt": "2026-10-15", "m": "2026-10", "cm": "2026-10", "b": "opex", "u": -120.0, "s": "Card",
     "t": "", "d": "GOOGLE WORKSPACE, MUMBAI"},
    {"dt": "2026-10-05", "m": "2026-10", "cm": "2026-10", "b": "owner_draw", "u": -5000.0, "s": "IDFC",
     "t": "", "d": "IMPS-OPM/619014665543/ABHIJEET ASHOK GANDHI/PUNB0050300/6944/Stocks"},
    {"dt": "2026-09-30", "m": "2026-09", "cm": "2026-09", "b": "payroll", "u": -1000.0, "s": "Bank",
     "t": "salary", "d": "NEFT/IDFB0000003/PERSON ONE/HDFC/Salary sep"},
    {"dt": "2026-09-12", "m": "2026-09", "cm": "2026-09", "b": "tax", "u": -1.1, "s": "Upwork-CSV",
     "t": "Other", "d": "Withholding Tax"},
    {"dt": "2025-12-20", "m": "2025-12", "cm": "2025-12", "b": "revenue", "u": 0.1, "s": "Stripe",
     "t": "", "d": "=HYPERLINK(\"http://x\",\"a, b\")", "w": "Tiny"},
    {"dt": "2025-12-21", "m": "2025-12", "cm": "2025-12", "b": "revenue", "u": 0.2, "s": "Stripe",
     "t": "", "d": "Stripe payment", "w": "Tiny"},
]
THIS_M = "2026-12"


def _node():
    return shutil.which("node")


class Explorer(unittest.TestCase):
    def run_js(self, exprs):
        node = _node()
        if not node:
            self.skipTest("node not installed")
        with tempfile.TemporaryDirectory() as td:
            drv = Path(td) / "drv.cjs"
            drv.write_text(DRIVER)
            job = Path(td) / "job.json"
            job.write_text(json.dumps({"rows": ROWS, "exprs": exprs}))
            r = subprocess.run([node, str(drv), str(SECTIONS / "money_tx.js"), str(SECTIONS / "money.js"),
                                json.dumps(PURE), str(job)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[:800])
            return json.loads(r.stdout)

    def sel(self, **st):
        """the selection's rows (who, cents, bucket, aggregated?) and its totals"""
        spec = json.dumps(st)
        got = self.run_js({
            "rows": f"selectTx(prep(ROWS), st({spec}), '{THIS_M}').rows.map((x) => [x.who, x.c, x.b, x.agg, x.n, x.d])",
            "tot": f"totalsTx(selectTx(prep(ROWS), st({spec}), '{THIS_M}').rows, st({spec}).what)",
        })
        return got["rows"], got["tot"]

    # ── plain names ──────────────────────────────────────────────────────────
    def test_every_live_source_gets_a_plain_rail_name(self):
        live = {"Wise": "Wise", "Wise-mail": "Wise", "Upwork": "Upwork", "Upwork-CSV": "Upwork",
                "Upwork-MCP": "Upwork", "Globaltize-mail": "Globaltize platform", "Stripe": "Stripe",
                "PayPal-mail": "PayPal", "Razorpay-mail": "Razorpay", "IDFC": "Bank", "Bank": "Bank",
                "Card": "Credit card", "Direct": "Booked by hand"}
        got = self.run_js({k: f"railOf({json.dumps(k)})" for k in live})
        self.assertEqual(got, live)
        for name in got.values():
            self.assertNotRegex(name, r"-mail|-CSV|-MCP|IDFC")

    # ── views and totals ─────────────────────────────────────────────────────
    def test_money_in_is_revenue_less_refunds(self):
        rows, tot = self.sel(what="in", when="all")
        self.assertEqual({b for _, _, b, *_ in rows}, {"revenue", "refund"})
        self.assertEqual((tot["inC"], tot["outC"], tot["netC"]), (424845, -33583, 391262))
        self.assertEqual(tot["moved"], 0)

    def test_everything_lists_the_moves_but_leaves_them_out_of_the_totals(self):
        rows, tot = self.sel(what="all", when="all")
        self.assertEqual(sum(1 for r in rows if r[2] in ("transfer", "sweep", "cc_settlement")), 3)
        self.assertEqual(tot["moved"], 3)
        counted = [r for r in rows if r[2] not in ("transfer", "sweep", "cc_settlement")]
        self.assertEqual(tot["n"], len(counted))
        self.assertEqual(tot["netC"], sum(r[1] for r in counted))
        # and the view that is about them totals them
        mrows, mtot = self.sel(what="moves", when="all")
        self.assertEqual((mtot["n"], mtot["moved"]), (3, 0))
        self.assertEqual(mtot["netC"], -172290 + 140891 - 70000)

    def test_cents_not_floats(self):
        got = self.run_js({"t": "totalsTx(selectTx(prep(ROWS), st({what:'in', when:'all', client:['Tiny']}),"
                                f" '{THIS_M}').rows, 'in')"})
        self.assertEqual(got["t"]["inC"], 30)                 # 0.10 + 0.20, exactly

    def test_money_out_is_fees_taxes_payroll_and_tools(self):
        rows, tot = self.sel(what="out", when="all")
        self.assertEqual({r[2] for r in rows}, {"platform_fee", "tax", "payroll", "opex"})
        self.assertNotIn("owner_draw", {r[2] for r in rows})

    # ── individual pay never on a business page ──────────────────────────────
    def test_payroll_is_one_row_per_month(self):
        rows, tot = self.sel(what="payroll", when="all")
        self.assertEqual([(r[1], r[3], r[4]) for r in rows], [(-386738, True, 2), (-100000, True, 1)])
        self.assertTrue(all(r[0] == "The team" for r in rows))
        self.assertTrue(all("PERSON" not in r[5] for r in rows))
        self.assertEqual(tot["netC"], -486738)

    def test_no_filter_picks_a_salary_back_out(self):
        rows, _ = self.sel(what="payroll", when="all", min="1500", max="2000")
        self.assertEqual(rows, [])                            # 1,527.45 is inside a month line, not a row
        for q in ("person one", "PERSON TWO", "salary nov", ">1500 <2000"):
            rows, _ = self.sel(what="all", when="all", q=q)
            self.assertEqual([r for r in rows if "PERSON" in (r[5] or "")], [], q)
        rows, _ = self.sel(what="moves", when="all")
        sweep = [r for r in rows if r[2] == "sweep"][0]
        self.assertNotIn("PERSON", sweep[5])
        self.assertIn("salary payment", sweep[5])

    def test_a_sweep_that_names_a_payee_without_saying_salary_hides_the_name_too(self):
        # 5 Dec 2026: 47 sweep lines carry a NEFT/IMPS leg naming who was paid
        # with no "salary" in them — the amount would read as that person's pay
        got = self.run_js({
            "neft": "shownDesc({b: 'sweep', d: 'Auto sweep in from 1031/Principal:50000/ NEFT/IDFB/PERSON THREE/HDFC/Nov'})",
            "imps": "shownDesc({b: 'sweep', d: 'Auto sweep in from 1031/ IMPS-OPM/6190/PERSON FOUR/PUNB/x'})",
            "plain": "shownDesc({b: 'sweep', d: 'Auto sweep in from 1031/Principal:50000/ interest'})",
            "notsweep": "shownDesc({b: 'opex', d: 'NEFT/IDFB/SOME VENDOR/HDFC/tools'})",
        })
        for k in ("neft", "imps"):
            self.assertEqual(got[k], {"d": "Auto-sweep from a fixed deposit to cover a payment", "redacted": True}, k)
        self.assertEqual(got["plain"]["redacted"], False)              # a sweep with no payment leg stays as is
        self.assertEqual(got["notsweep"]["redacted"], False)           # only sweeps: a vendor payment is shown

    def test_a_cut_month_sums_only_the_payments_inside_it(self):
        rows, _ = self.sel(what="payroll", when="custom", **{"from": "2026-11-29", "to": "2026-11-30"})
        self.assertEqual([(r[1], r[4]) for r in rows], [(-152745, 1)])

    # ── the range ────────────────────────────────────────────────────────────
    def test_presets_by_the_day_the_money_moved(self):
        def dates(**st):
            spec = json.dumps(dict({"what": "in"}, **st))
            return self.run_js({"d": f"selectTx(prep(ROWS), st({spec}), '{THIS_M}').rows.map((x) => x.dt).sort()"})["d"]
        self.assertEqual(dates(when="this"), ["2026-12-01", "2026-12-02"])
        self.assertEqual(dates(when="last"), ["2026-11-18", "2026-11-24", "2026-11-30"])
        self.assertEqual(len(dates(when="l3")), 5)
        self.assertEqual(len(dates(when="ytd")), 5)
        self.assertEqual(len(dates(when="all")), 7)
        self.assertEqual(dates(when="m:2025-12"), ["2025-12-20", "2025-12-21"])
        self.assertEqual(dates(when="custom", **{"from": "2026-11-20", "to": "2026-12-01"}),
                         ["2026-11-24", "2026-11-30", "2026-12-01"])

    def test_the_billed_basis_counts_a_row_in_its_billed_month(self):
        paid, _ = self.sel(what="in", when="this")
        billed, _ = self.sel(what="in", when="this", basis="billed")
        self.assertIn("Amanda Thomas", [r[0] for r in paid])        # paid 1 Dec
        self.assertNotIn("Amanda Thomas", [r[0] for r in billed])   # billed in November
        nov, _ = self.sel(what="in", when="last", basis="billed")
        self.assertIn("Amanda Thomas", [r[0] for r in nov])

    # ── facets and the search syntax ─────────────────────────────────────────
    def test_facets(self):
        rows, _ = self.sel(what="in", when="all", client=["The Cradle Company"])
        self.assertEqual(sorted(r[1] for r in rows), [-33583, 47125])
        rows, _ = self.sel(what="all", when="all", via=["Wise"])
        self.assertEqual([r[0] for r in rows], ["Horizons ABA"])
        rows, _ = self.sel(what="all", when="all", cat=["Platform fees"])
        self.assertEqual([r[1] for r in rows], [-4321])
        # at least / at most are inclusive and either direction; September's
        # payroll line is exactly $1,000.00
        rows, _ = self.sel(what="all", when="all", min="1000", max="1500")
        self.assertEqual(sorted(r[1] for r in rows), [-100000, 125400, 140891])

    def test_the_search_box_understands_the_syntax(self):
        got = self.run_js({
            "a": "parseTxQuery('client:hermon via:wise >1000 <5000')",
            "b": "parseTxQuery('client:\"horizons aba\" >= 1.5k cat:fees invoice \"two words\"')",
            "c": "parseTxQuery('foo:bar >abc')",
        })
        a, b, c = got["a"], got["b"], got["c"]
        self.assertEqual((a["client"], a["via"], a["gt"], a["lt"], a["text"]), (["hermon"], ["wise"], 1000, 5000, []))
        self.assertEqual([t["label"] for t in a["tokens"]],
                         ["client: hermon", "via: wise", "over $1,000", "under $5,000"])
        self.assertEqual((b["client"], b["gte"], b["cat"], b["text"]),
                         (["horizons aba"], 1500, ["fees"], ["invoice", "two words"]))
        self.assertEqual(c["text"], ["foo:bar", ">abc"])           # not understood = plain words

    def test_search_filters_like_the_facets(self):
        rows, _ = self.sel(what="in", when="all", q="client:cradle >400")
        self.assertEqual([r[1] for r in rows], [47125])            # the refund is 335.83
        rows, _ = self.sel(what="in", when="all", q="via:upwork")
        self.assertEqual(sorted(r[0] for r in rows), ["Amanda Thomas", "The Cradle Company"])
        rows, _ = self.sel(what="all", when="all", q="cat:fees")
        self.assertEqual([r[1] for r in rows], [-4321])
        rows, _ = self.sel(what="all", when="all", q="google")
        self.assertEqual([r[0] for r in rows], ["GOOGLE WORKSPACE"])

    # ── who a row is with ────────────────────────────────────────────────────
    def test_payees_are_plain(self):
        rows, _ = self.sel(what="all", when="all")
        who = {r[2]: r[0] for r in rows}
        self.assertEqual(who["transfer"], "Your own accounts")
        self.assertEqual(who["platform_fee"], "PayPal")
        self.assertEqual(who["tax"], "Upwork (withheld)")
        self.assertEqual(who["opex"], "GOOGLE WORKSPACE")
        self.assertEqual(who["payroll"], "The team")

    # ── sort, groups, chart ──────────────────────────────────────────────────
    def test_amount_sort_is_by_size(self):
        got = self.run_js({"s": f"sortTx(selectTx(prep(ROWS), st({{what:'all', when:'all'}}), '{THIS_M}').rows,"
                                " 'u', -1).slice(0, 3).map((x) => x.c)"})
        self.assertEqual(got["s"], [-500000, -386738, 172290])

    def test_group_subtotals_leave_out_the_moves_too(self):
        got = self.run_js({"g": f"groupTx(selectTx(prep(ROWS), st({{what:'all', when:'last'}}), '{THIS_M}').rows,"
                                " 'cat', 'all', 'paid').map((g) => [g.key, g.n, g.counted, g.netC])"})
        g = {k: (n, counted, net) for k, n, counted, net in got["g"]}
        self.assertEqual(g["Between accounts"], (1, 0, 0))
        self.assertEqual(g["Payroll"], (1, 1, -386738))
        self.assertEqual(got["g"][-1][2], 0)                       # moves-only groups sort last

    def test_the_chart_fills_empty_months_and_stops_at_today(self):
        got = self.run_js({
            "m": f"(() => {{ const s = st({{what:'in', when:'l3'}}); const r = selectTx(prep(ROWS), s, '{THIS_M}');"
                 " return seriesTx(r.rows, 'in', 'paid', r.rng, '2026-12-04'); })()",
            "d": f"(() => {{ const s = st({{what:'in', when:'this'}}); const r = selectTx(prep(ROWS), s, '{THIS_M}');"
                 " return seriesTx(r.rows, 'in', 'paid', r.rng, '2026-12-04'); })()",
        })
        m, d = got["m"], got["d"]
        self.assertEqual(m["unit"], "month")
        self.assertEqual([(p["k"], p["n"]) for p in m["points"]], [("2026-10", 0), ("2026-11", 3), ("2026-12", 2)])
        self.assertEqual(d["unit"], "day")
        self.assertEqual([p["k"] for p in d["points"]], ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"])
        self.assertEqual(d["points"][1]["inC"], 47125)

    # ── the URL ──────────────────────────────────────────────────────────────
    def test_the_url_round_trips_the_whole_selection(self):
        full = {"what": "out", "when": "custom", "from": "2026-11-01", "to": "2026-11-30", "basis": "billed",
                "client": ["Hermon", "Adelye"], "via": ["Wise"], "cat": [], "min": "1000", "max": "",
                "q": "client:hermon >1000", "group": "month", "sort": "u", "dir": 1}
        got = self.run_js({
            "back": f"txStateFrom(new URLSearchParams(txStateTo(st({json.dumps(full)}))))",
            "qs": f"txStateTo(st({json.dumps(full)}))",
            "plain": "txStateTo(st({}))",
        })
        self.assertEqual(got["back"], full)
        self.assertTrue(got["qs"].startswith("view=tx&what=out&when=custom&from=2026-11-01"))
        self.assertEqual(got["plain"], "view=tx&what=in&when=l3")   # defaults stay out of the URL

    def test_junk_in_the_url_falls_back_safely(self):
        got = self.run_js({"s": "txStateFrom(new URLSearchParams('what=bogus&when=forever&from=drop%20table"
                                "&min=1e9&group=x&sort=evil&q=' + 'a'.repeat(300)))"})
        s = got["s"]
        self.assertEqual((s["what"], s["when"], s["from"], s["min"], s["group"], s["sort"], s["q"]),
                         ("in", "l3", "", "", "none", "dt", ""))

    # ── the CSV ──────────────────────────────────────────────────────────────
    def test_the_csv_is_safe_and_exact(self):
        got = self.run_js({"csv": f"csvTx(selectTx(prep(ROWS), st({{what:'all', when:'all'}}), '{THIS_M}').rows, 'all')"})
        lines = got["csv"].split("\r\n")
        self.assertEqual(lines[0], "Date,Month counted,Client or payee,Description,Paid through,Read by,"
                                   "Category,Ledger bucket,Amount USD,In the totals")
        formula = next(l for l in lines if "HYPERLINK" in l)
        self.assertIn('"\'=HYPERLINK(""http://x"",""a, b"")"', formula)   # quoted, and never a formula
        self.assertTrue(formula.endswith(",0.10,yes"))
        transfer = next(l for l in lines if "Withdrawal to Etherwise" in l)
        self.assertTrue(transfer.endswith(",-1722.90,no"))            # listed, not in the totals
        self.assertFalse(any("PERSON" in l for l in lines))           # no salary in an export either


class Wiring(unittest.TestCase):
    def test_money_mounts_transactions_and_owed_and_retires_the_ledger(self):
        src = (SECTIONS / "money.js").read_text()
        self.assertIn('from "./money_tx.js"', src)
        self.assertIn('from "./money_owed.js"', src)
        self.assertIn('{ id: "owed", label: "Owed to you" }', src)
        self.assertIn('{ id: "tx", label: "Transactions" }', src)
        self.assertNotIn('{ id: "ledger"', src)
        self.assertNotIn("function explorer(", src)
        # a remembered or bookmarked "ledger" lands on Transactions
        self.assertIn('recall("ew_cockpit_money_view", "") === "ledger"', src)
        self.assertIn('live.get("view") === "ledger"', src)

    def test_the_new_modules_parse_import_only_the_house_and_send_nothing(self):
        node = _node()
        for name in ("money_tx.js", "money_owed.js"):
            src = (SECTIONS / name).read_text()
            for m in re.findall(r'^import .* from "([^"]+)";', src, flags=re.M):
                self.assertTrue(m.startswith("../") or m.startswith("./"), f"{name}: {m}")
            for word in ("send_message", "/api/send", "ctx.post(", "fetch("):
                self.assertNotIn(word, src, f"{name}: {word}")
            if node:
                with tempfile.TemporaryDirectory() as td:
                    mjs = Path(td) / "check.mjs"
                    mjs.write_text(src)
                    r = subprocess.run([node, "--check", str(mjs)], capture_output=True, text=True)
                    self.assertEqual(r.returncode, 0, f"{name}: {r.stderr[:400]}")

    def test_the_stylesheet_is_linked_after_home_and_holds_no_colour_literal(self):
        html = (STATIC / "index.html").read_text().splitlines()
        i = next(n for n, l in enumerate(html) if "/static/css/home.css" in l)
        self.assertIn("/static/css/money2.css", html[i + 1])
        css = (STATIC / "css" / "money2.css").read_text()
        self.assertNotRegex(css, r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(")
        for js in ("money_tx.js", "money_owed.js"):
            self.assertNotRegex((SECTIONS / js).read_text(), r"#[0-9a-fA-F]{6}\b|\brgba?\(|\bhsla?\(", js)


if __name__ == "__main__":
    unittest.main()
