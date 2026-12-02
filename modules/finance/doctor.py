"""finance-doctor (§3.6) — the blocking gate. Evaluates the §3.3 reconciliation
invariants exact-to-the-minor-unit and returns GREEN/RED with the precise
discrepancy. HARD RULE: no finance number is shown in the cockpit, written to a
brief, or synced to Airtable unless the doctor is GREEN for that period.

Step-0 skeleton implements the invariants checkable now:
  #5 dedup integrity   — canonical_key UNIQUE; nothing silently vanishes
  #8 sanity bounds     — no NULL amount/currency in the live ledger
  #1 statement integrity (over account_balances; trivially GREEN when empty)
  #6 payroll (over payroll runs; N/A until Phase 5)
Invariants #2/#3/#4 (continuity, tie-out, cash) + #7 (FX) land with Phase 1-2.
Every check reports delta in MINOR UNITS — never a float.
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from typing import List, Optional

from core import config, db


@dataclass
class Check:
    invariant: str            # e.g. "#5 dedup integrity"
    status: str               # GREEN | RED | N/A
    detail: str = ""
    deltas: List[dict] = field(default_factory=list)  # offending rows, minor units
    # WHAT A PERSON DOES ABOUT IT, in plain words and WITHOUT A FIGURE: the
    # blocked Money page prints this, and no finance number may appear there.
    # Added 2026-10-07, after he read "#11 Stripe arrival" on a blocked page and
    # had to ask a chat what it wanted from him. Empty means nobody has written
    # the remedy down yet, not that there is none.
    fix: str = ""
    # THINGS THIS CHECK IS LETTING THROUGH ON A DEADLINE: GREEN today, RED once
    # `due` passes. Each item carries its own `due` ('YYYY-MM-DD'). Reported, so
    # a deadline is never a surprise — a quiet allowance nobody can see is how a
    # safety check stops being one.
    pending: List[dict] = field(default_factory=list)


@dataclass
class DoctorResult:
    checks: List[Check]

    @property
    def green(self) -> bool:
        return all(c.status != "RED" for c in self.checks)

    def reds(self) -> List[Check]:
        return [c for c in self.checks if c.status == "RED"]

    def pending(self) -> List[dict]:
        """Every allowance still running, each labelled with the invariant that
        is waiting on it and what clears it."""
        return [dict(item, invariant=c.invariant, fix=c.fix)
                for c in self.checks for item in c.pending]

    def summary(self) -> dict:
        return {"green": self.green,
                "checks": [{"invariant": c.invariant, "status": c.status,
                            "detail": c.detail, "deltas": c.deltas[:20],
                            "fix": c.fix, "pending": c.pending[:20]}
                           for c in self.checks]}


# ── invariants ────────────────────────────────────────────────────────────────

def _check_dedup(conn) -> Check:
    """#5: canonical_key UNIQUE *and PRESENT*. A NULL/empty canonical_key is now
    a FAILURE (not just a duplicate non-null key): such a row is invisible to
    dedup and can silently double-count an already-keyed twin across namespaces
    — exactly the 2026-06-25 recovery double-count. Strengthened so the doctor
    catches that class."""
    dups = [dict(r) for r in conn.execute(
        "SELECT canonical_key, COUNT(*) n FROM transactions"
        " WHERE canonical_key IS NOT NULL AND canonical_key!=''"
        " GROUP BY canonical_key HAVING n > 1")]
    if dups:
        return Check("#5 dedup integrity", "RED",
                     f"{len(dups)} duplicated canonical_key(s)",
                     [{"canonical_key": d["canonical_key"], "count": d["n"]}
                      for d in dups])
    nullkey = [dict(r) for r in conn.execute(
        "SELECT record_id FROM transactions WHERE canonical_key IS NULL"
        " OR canonical_key=''")]
    if nullkey:
        return Check("#5 dedup integrity", "RED",
                     f"{len(nullkey)} transactions with NULL canonical_key"
                     " (invisible to dedup — can double-count a keyed twin)",
                     [{"record_id": r["record_id"]} for r in nullkey[:50]])
    live = conn.execute("SELECT COUNT(*) n FROM transactions").fetchone()["n"]
    quar = conn.execute("SELECT COUNT(*) n FROM quarantine WHERE source IN"
                        " ('bank','wise','card','upwork','Bank','Direct',"
                        "'upwork-api')").fetchone()["n"]
    return Check("#5 dedup integrity", "GREEN",
                 f"{live} live + {quar} quarantined; canonical_key unique")


def _check_sanity(conn) -> Check:
    """#8: no NULL amount_minor / currency in the LIVE ledger (the malformed
    rows surface here until recovered or quarantined)."""
    bad = [dict(r) for r in conn.execute(
        "SELECT record_id, amount_minor, currency FROM transactions"
        " WHERE amount_minor IS NULL OR currency IS NULL OR currency=''")]
    if bad:
        return Check("#8 sanity bounds", "RED",
                     f"{len(bad)} live transactions with NULL amount/currency"
                     " (recover or quarantine — see step-0 finding)",
                     [{"record_id": b["record_id"]} for b in bad[:50]])
    return Check("#8 sanity bounds", "GREEN", "no NULL amount/currency live")


def _check_statement_integrity(conn) -> Check:
    """#1: for each statement, opening + Σcredits − Σdebits == closing, exact in
    minor units. Over account_balances + the period's transactions. Trivially
    GREEN until Phase-1 imports populate balances."""
    # reconcile only FILE-BACKED statements (opening + Σ txns == closing). Deposit/
    # aggregate balances (the FD principal) carry a 'derived:'/'authoritative:'
    # source and have NO transaction flow in the ledger — they are point-in-time
    # balances, not statements, so #1 must skip them (else they falsely go RED).
    stmts = _file_stmts(conn)     # includes period_start/period_end (011)
    if not stmts:
        return Check("#1 statement integrity", "N/A", "no statements imported yet")
    reds = []
    cut = 0
    for s in stmts:
        # WINDOW attribution when the statement carries its coverage (011) —
        # overlap-safe; else legacy source_file attribution (pre-011 rows).
        flow = None
        if s.get("period_start") and s.get("period_end"):
            later = _later_files(stmts, s)
            flow = _window_flow(conn, s["account"], s["currency"],
                                s["period_start"], s["period_end"], after_cut=later)
            cut += _cut_rows(conn, s["account"], s["currency"], s["period_end"], later)
        if flow is None:
            flow = conn.execute(
                "SELECT COALESCE(SUM(amount_minor),0) f FROM transactions"
                " WHERE source_file=? AND currency=?",
                (s["source_file"], s["currency"])).fetchone()["f"]
        expected = s["opening_minor"] + flow
        if expected != s["closing_minor"]:
            reds.append({"account": s["account"], "statement": s["statement_date"],
                         "expected_minor": expected,
                         "actual_minor": s["closing_minor"],
                         "delta_minor": expected - s["closing_minor"]})
    if reds:
        return Check("#1 statement integrity", "RED",
                     f"{len(reds)} statement(s) don't reconcile", reds)
    return Check("#1 statement integrity", "GREEN",
                 f"{len(stmts)} statement(s) reconcile exactly"
                 + (f" ({cut} row(s) dated a statement's last day arrived after it"
                    " was downloaded, and are counted in the next one)" if cut else ""))


def _check_payroll(conn) -> Check:
    """#6 payroll: per LINE Σcomponents (basic+hra+special+lta) == gross AND
    gross − (TDS+PT) == net; per RUN Σ(line gross/tds/pt/net) == the run totals.
    Exact integer paise. N/A until a Phase-5 run exists."""
    try:
        runs = [dict(r) for r in conn.execute("SELECT * FROM payroll_runs")]
    except Exception:
        return Check("#6 payroll", "N/A", "payroll not built yet (Phase 5)")
    if not runs:
        return Check("#6 payroll", "N/A", "no payroll runs yet")
    bad = []
    for run in runs:
        lines = [dict(r) for r in conn.execute(
            "SELECT * FROM payroll_lines WHERE run_id=?", (run["id"],))]
        for ln in lines:
            comps = ln["basic_minor"] + ln["hra_minor"] + ln["special_minor"] + ln["lta_minor"]
            if comps != ln["gross_minor"]:
                bad.append({"run": run["period"], "emp": ln["employee_id"],
                            "error": "Σcomponents != gross", "delta_minor": comps - ln["gross_minor"]})
            if ln["gross_minor"] - ln["tds_minor"] - ln["pt_minor"] != ln["net_minor"]:
                bad.append({"run": run["period"], "emp": ln["employee_id"],
                            "error": "gross-(tds+pt) != net"})
        for fld in ("gross_minor", "tds_minor", "pt_minor", "net_minor"):
            tot = sum(ln[fld] for ln in lines)
            if tot != run[fld]:
                bad.append({"run": run["period"], "error": f"Σ{fld} != run {fld}",
                            "delta_minor": tot - run[fld]})
    if bad:
        return Check("#6 payroll", "RED", f"{len(bad)} payroll reconciliation error(s)", bad[:20])
    return Check("#6 payroll", "GREEN",
                 f"{len(runs)} run(s) reconcile (Σcomponents=gross, gross-deductions=net, Σnet=run)")


def _check_type_sign(conn) -> Check:
    """#9 type-sign sanity (added 2026-06-25): a category whose sign is fixed by
    its economic meaning must carry that sign — a deduction is always a debit
    (amount_minor <= 0). Two proven classes the Upwork sync recorded as +income:
      - 'Connect Purchase' (a $4.5K P&L distortion), identified by type;
      - GST CHARGES (India tax invoiced to us = a debit), identified by
        accounting_subtype='GST' AND upwork_type='ARInvoice'. Added after the
        full-history import surfaced 19 positive GST charges (-$118.98). A GST
        REFUND (upwork_type='APAdjustment', e.g. ref 794900371 +$3.30, confirmed
        positive by the statement) is LEGITIMATELY positive and is NOT flagged —
        the sign tracks charge-vs-refund, not the GST label (statement is the
        authority, not a blunt rule).
    Rows are corrected from the authoritative CSV; any still + (e.g. out of the
    export range) stay RED until their source statement is available — never
    silently passed. Withdrawals are NOT here: their sign is a transfer
    convention resolved by the #3 statement tie-out, not a fixed-sign rule."""
    bad = [dict(r) for r in conn.execute(
        "SELECT record_id, amount_minor, accounting_subtype, type FROM transactions"
        " WHERE (type='Connect Purchase'"
        "        OR (accounting_subtype='GST' AND upwork_type='ARInvoice'))"
        " AND amount_minor > 0")]
    if bad:
        return Check("#9 type-sign sanity", "RED",
                     f"{len(bad)} fee/tax rows (Connect Purchase / GST charge) are"
                     " + (income) but are deductions (debits) — correct from source",
                     [{"record_id": b["record_id"], "amount_minor": b["amount_minor"],
                       "subtype": b["accounting_subtype"], "type": b["type"]}
                      for b in bad[:50]])
    return Check("#9 type-sign sanity", "GREEN", "fee/tax-type signs correct")


def _file_stmts(conn):
    """File-backed statement balances (exclude derived:/authoritative: aggregates
    like the FD principal — those are not transaction-backed statements)."""
    return [dict(r) for r in conn.execute(
        "SELECT account, currency, opening_minor, closing_minor, statement_date,"
        " source_file, period_start, period_end FROM account_balances"
        " WHERE source_file NOT LIKE 'derived:%'"
        " AND source_file NOT LIKE 'authoritative:%' ORDER BY account, currency,"
        " statement_date")]


# account -> (transactions.source, canonical_key prefix): the rows a statement
# window covers. Window attribution is overlap-safe — a re-downloaded statement
# re-covers months whose rows were first inserted by an earlier file (2026-07-07).
_ACCOUNT_ROWS = {"idfc": ("IDFC", "bank:%"), "wise": ("Wise", "wise:%")}


# A STATEMENT IS DOWNLOADED AT A MOMENT, NOT AT MIDNIGHT. October's export was
# taken at 03:39 on 2 Nov and says so honestly: period to 2 Nov, closing
# Rs 5,00,058.00. Three more rows hit the account later that same day (two Wise
# credits and a card debit, +Rs 1,14,498.32) and arrived with November's
# statement. A window counted in whole days puts them inside October's too, and
# #1 and #2 both went RED on a ledger that was exactly right (2026-12-02).
#
# What a statement covers on its LAST day is knowable without a clock: a row the
# importer had to INSERT from a later statement's file was, by construction, not
# in this one — had it been, it would already have existed and the later import
# would have skipped it. So rows dated a statement's last day whose source_file
# is a later statement of the same account are after the cut, and are left out
# of that statement's flow. ONLY the last day: a later file inserting a row on
# any earlier day of the window means this statement was missing a row on a day
# it claims in full, and that stays RED. Nothing is hidden by this — the later
# statement's own window contains every one of those rows, so a duplicate or a
# stray among them breaks ITS reconcile instead.

def _later_files(stmts, s) -> tuple:
    """source_file of every later statement of the same account + currency."""
    return tuple(t["source_file"] for t in stmts
                 if t["account"] == s["account"] and t["currency"] == s["currency"]
                 and t["statement_date"] > s["statement_date"]
                 and t["source_file"] != s["source_file"])


def _cut_clause(end: str, after_cut) -> tuple:
    if not after_cut:
        return "", ()
    marks = ",".join("?" * len(after_cut))
    return (f" AND NOT (substr(creation_dt,1,10)=? AND source_file IN ({marks}))",
            (end, *after_cut))


def _cut_rows(conn, account: str, currency: str, end: str, after_cut) -> int:
    """How many rows dated `end` arrived with a later statement (for the detail)."""
    m = _ACCOUNT_ROWS.get(account)
    if not m or not after_cut or not end:
        return 0
    marks = ",".join("?" * len(after_cut))
    return conn.execute(
        "SELECT COUNT(*) n FROM transactions WHERE source=? AND canonical_key LIKE ?"
        f" AND currency=? AND substr(creation_dt,1,10)=? AND source_file IN ({marks})",
        (m[0], m[1], currency, end, *after_cut)).fetchone()["n"]


def _window_flow(conn, account: str, currency: str, start: str, end: str,
                 after_cut=()):
    """Σ amount_minor of the account's ledger rows dated within [start, end];
    None when the account has no row mapping (falls back to file attribution).
    `after_cut`: files of later statements — their rows dated `end` came after
    this window's statement was downloaded and are not part of it (see above)."""
    m = _ACCOUNT_ROWS.get(account)
    if not m or not (start and end) or start > end:
        return None if not m else 0
    src, pref = m
    clause, args = _cut_clause(end, after_cut)
    return conn.execute(
        "SELECT COALESCE(SUM(amount_minor),0) f FROM transactions"
        " WHERE source=? AND canonical_key LIKE ? AND currency=?"
        " AND substr(creation_dt,1,10) BETWEEN ? AND ?" + clause,
        (src, pref, currency, start, end, *args)).fetchone()["f"]


def _check_continuity(conn) -> Check:
    """#2 continuity: consecutive statements of an account must agree at the
    boundary. UNIFIED rule (011, overlap-safe):
        a.closing == b.opening + Σ(account rows in [b.period_start, a.period_end])
    - contiguous statements: the window is empty -> b.opening must equal a.closing
      (the pre-011 rule, unchanged);
    - OVERLAPPING statements (a re-downloaded export): b re-covers part of a's
      window, so b.opening + the overlap flow must land exactly on a.closing;
    - a COVERAGE GAP (b starts later than the day after a ends) is RED — missing
      days can hide missing transactions.
    Statements without windows (pre-011) use the closing==opening equality."""
    import datetime as _dt
    from collections import defaultdict
    groups = defaultdict(list)
    for s in _file_stmts(conn):
        groups[(s["account"], s["currency"])].append(s)
    multi = {k: v for k, v in groups.items() if len(v) > 1}
    if not multi:
        return Check("#2 continuity", "N/A", "one statement per account — no period chain yet")
    breaks = []
    for (acct, ccy), v in multi.items():
        for a, b in zip(v, v[1:]):
            windowed = (a.get("period_end") and b.get("period_start"))
            if windowed:
                day_after_a = (_dt.date.fromisoformat(a["period_end"])
                               + _dt.timedelta(days=1)).isoformat()
                if b["period_start"] > day_after_a:
                    breaks.append({"account": acct, "error": "coverage gap",
                                   "from": a["period_end"], "to": b["period_start"]})
                    continue
                # the overlap is what `a` covers of it: rows dated a's last day
                # that arrived with a later statement came after a was cut
                overlap = _window_flow(conn, acct, ccy,
                                       b["period_start"], a["period_end"],
                                       after_cut=_later_files(v, a))
                if overlap is None:            # unmapped account -> equality rule
                    overlap = 0
                expected = b["opening_minor"] + overlap
                if a["closing_minor"] != expected:
                    breaks.append({"account": acct, "from": a["statement_date"],
                                   "to": b["statement_date"],
                                   "gap_minor": expected - a["closing_minor"]})
            elif a["closing_minor"] != b["opening_minor"]:
                breaks.append({"account": acct, "from": a["statement_date"],
                               "to": b["statement_date"],
                               "gap_minor": b["opening_minor"] - a["closing_minor"]})
    if breaks:
        return Check("#2 continuity", "RED",
                     f"{len(breaks)} boundary break(s) (gap or closing mismatch)", breaks)
    return Check("#2 continuity", "GREEN",
                 f"{sum(len(v) for v in multi.values())} statements chain consistently")


def _check_ledger_tieout(conn) -> Check:
    """#3 ledger<->statement tie-out (the key one): the LEDGER reproduces each
    statement. Per (account, currency) with file-backed statements, the earliest
    opening + Σ(all ledger amount_minor tagged to those source_files & currency)
    == the latest closing — exact in minor units. Also: a file-backed statement
    with ZERO ledger rows is RED (claimed but unbacked)."""
    from collections import defaultdict
    groups = defaultdict(list)
    for s in _file_stmts(conn):
        groups[(s["account"], s["currency"])].append(s)
    if not groups:
        return Check("#3 ledger-statement tie-out", "N/A", "no file-backed statements yet")
    reds = []
    for (acct, ccy), v in groups.items():
        v.sort(key=lambda r: r["statement_date"])
        sources = [s["source_file"] for s in v]
        marks = ",".join("?" * len(sources))
        row = conn.execute(
            f"SELECT COALESCE(SUM(amount_minor),0) f, COUNT(*) n FROM transactions"
            f" WHERE currency=? AND source_file IN ({marks})", (ccy, *sources)).fetchone()
        if row["n"] == 0:
            reds.append({"account": acct, "error": "statement has no ledger rows"})
            continue
        expected = v[0]["opening_minor"] + row["f"]
        if expected != v[-1]["closing_minor"]:
            reds.append({"account": acct, "expected_minor": expected,
                         "actual_minor": v[-1]["closing_minor"],
                         "delta_minor": expected - v[-1]["closing_minor"]})
    if reds:
        return Check("#3 ledger-statement tie-out", "RED",
                     f"{len(reds)} account(s) where the ledger doesn't reproduce the statement", reds)
    return Check("#3 ledger-statement tie-out", "GREEN",
                 f"{len(groups)} account(s): ledger reproduces statement (opening+Σ==closing)")


def _check_cash(conn) -> Check:
    """#4 cash: the cash position is fully SOURCED — every account_balances closing
    is non-null and traceable, i.e. either a file-backed statement (reconciled by
    #1/#3) or an explicit 'authoritative:'/'derived:' source (e.g. the FD principal).
    A closing with no source, or NULL, is an unexplained cash number -> RED."""
    bals = [dict(r) for r in conn.execute(
        "SELECT account, currency, closing_minor, source_file FROM account_balances")]
    if not bals:
        return Check("#4 cash", "N/A", "no cash balances yet")
    bad = [{"account": b["account"], "reason": "null closing" if b["closing_minor"] is None
            else "no source_file"}
           for b in bals if b["closing_minor"] is None or not b["source_file"]]
    if bad:
        return Check("#4 cash", "RED", f"{len(bad)} unexplained cash balance(s)", bad)
    n_auth = sum(1 for b in bals if (b["source_file"] or "").startswith(("authoritative:", "derived:")))
    return Check("#4 cash", "GREEN",
                 f"{len(bals)} cash balance(s) sourced ({len(bals)-n_auth} statement, {n_auth} authoritative)")


def _check_transfer_integrity(conn) -> Check:
    """#7 transfer-integrity (§3.10): a transfer moves money between our OWN
    accounts, so the bucket is EXCLUDED from P&L (the core guarantee enforced
    here) and both legs must reconcile. The Upwork withdrawal legs reconcile to
    the Upwork statement (principal + fee). The CROSS-CURRENCY both-legs tie-out
    (Upwork/Wise -USD leg <-> IDFC +INR leg) is done by the dedicated tie-out step
    (bin/finance-tieout-transfers) against the realized INR in the source CSVs —
    validated 32/32 in-window on the Upwork legs. It is NOT a date-proximity rule
    (that produced false orphans). The Etherwise Wise USD->INR legs await the Wise
    v3 re-import, so the full reconcile is reported here as PENDING (N/A), not RED;
    no transfer leg is allowed to leak into P&L meanwhile."""
    from modules.finance import transfers
    rows = [dict(r) for r in conn.execute(
        "SELECT record_id, type, upwork_type, accounting_subtype, category,"
        " description FROM transactions WHERE upwork_type='APPayment'"
        " OR accounting_subtype IN ('Withdrawal','Withdrawal Fee')"
        " OR category='transfer_in' OR lower(description) LIKE '%withdrawal fee%'")]
    legs = [r for r in rows if transfers.is_transfer_leg(r)]
    ins = [r for r in legs if (r.get("category") or "") == "transfer_in"]
    outs = [r for r in legs if transfers.leg_role(r) == "out_principal"]
    return Check("#7 transfer-integrity", "N/A",
                 f"{len(ins)} transfer_in + {len(outs)} out legs identified +"
                 " excluded from P&L; cross-currency tie-out via"
                 " finance-tieout-transfers (Wise re-import pending)")


def _check_bucket_reproducibility(conn) -> Check:
    """#10 P&L reproducibility (added 2026-06-26): the stored pnl_bucket must equal
    pnl.bucket(row) for every canonical row, so the money picture is re-derivable
    from the DB (not recomputed ad hoc) and auditable by query. A stale stored
    bucket (!= recomputed) is RED; rows not yet bucketized are N/A (run
    finance-bucketize). Guards against the stored-category vs computed-bucket drift
    that made the P&L non-reproducible."""
    from modules.finance import pnl
    # amount_base_minor: bucket() is amount-DEPENDENT (2026-07-08 salary floor) —
    # recompute with the same fields bucketize writes from, or the check would
    # agree with a truncated (wrong) computation on both sides.
    rows = [dict(r) for r in conn.execute(
        "SELECT record_id, source, type, upwork_type, category, accounting_subtype,"
        " description, pnl_bucket, amount_base_minor FROM transactions"
        " WHERE canonical_key IS NOT NULL")]
    if not rows or all(r.get("pnl_bucket") is None for r in rows):
        return Check("#10 P&L reproducibility", "N/A", "not bucketized yet (run finance-bucketize)")
    null = [r for r in rows if r.get("pnl_bucket") is None]
    stale = [r for r in rows if r.get("pnl_bucket") is not None
             and r["pnl_bucket"] != pnl.bucket(r)]
    if stale:
        return Check("#10 P&L reproducibility", "RED",
                     f"{len(stale)} rows: stored pnl_bucket != bucket() — re-bucketize",
                     [{"record_id": s["record_id"], "stored": s["pnl_bucket"],
                       "computed": pnl.bucket(s)} for s in stale[:20]])
    if null:
        return Check("#10 P&L reproducibility", "N/A",
                     f"{len(null)} rows not yet bucketized (run finance-bucketize)")
    return Check("#10 P&L reproducibility", "GREEN",
                 f"{len(rows)} rows: stored pnl_bucket reproduces bucket()")


# A Stripe settlement leaves Stripe and lands at IDFC 1-3 days later; 7 days is slack
# for a weekend plus a bank holiday, not a licence to pair unrelated amounts.
_STRIPE_ARRIVAL_DAYS = 7
# The PAYMENT behind a landing is older than its settlement: Stripe holds it a day
# or two first. Seven of seven so far landed 4-6 days after the payment was made.
_STRIPE_PAYMENT_DAYS = 10
# How long a landing may wait for the export that proves it. Abhijeet, 2026-10-07:
# "yeah wait upto 14 days for stripe export". Counted from the day the bank row
# ENTERED THE LEDGER, not the day it landed: a statement is imported weeks after
# its first row, and a clock that had already run out on arrival is no wait at all.
_STRIPE_EXPORT_GRACE_DAYS = 14


def _day_words(iso: str) -> str:
    """'2026-09-28' -> '28 Sep 2026'; anything unparseable passes through."""
    try:
        d = _dt.date.fromisoformat(iso)
    except (TypeError, ValueError):
        return str(iso)
    return f"{d.day} {d.strftime('%b %Y')}"


def _stripe_fix(rows: List[dict]) -> str:
    """What clears a landing that has no settlement row. No amount in it — this
    is printed on the blocked Money page."""
    days = sorted({r["date"] for r in rows if r.get("date")})
    if not days:
        return ""
    shown = ", ".join(_day_words(d) for d in days[:3]) + (" …" if len(days) > 3 else "")
    need = ("the bank credit of " + shown + " needs the Stripe settlement that sent it"
            if len(days) == 1 else
            "the bank credits of " + shown + " each need the Stripe settlement that sent them")
    return ("Upload a Stripe balance export (Stripe › Balances › Export) that covers up to "
            f"{_day_words(days[-1])} — {need}.")


def _check_stripe_arrival(conn, today: Optional[str] = None) -> Check:
    """#11 Stripe arrival (added 2026-09-05). A 'GLOBAL REMITTANCE' credit on the
    bank is kept OUT of revenue because it is the INR landing of a Stripe
    settlement whose revenue the Stripe rail has already booked. Citi's wire carries no
    remitter name, so that exclusion rests entirely on the pairing -- and the
    failure it would cause is the expensive one: a genuine client wire labelled
    the same way would disappear from the top line rather than merely double.
    So every one of them must tie, to the paisa, to a Stripe transfer-out inside
    _STRIPE_ARRIVAL_DAYS. An unpaired landing is RED and names itself.

    WAITING FOR THE EXPORT (added 2026-10-07). The rule above assumes the Stripe
    export is at least as fresh as the bank statement, and on 6 Oct it was not:
    Rs 78,464.85 landed on 28 Sep, his last export was from the 26th, and Stripe
    had sent the settlement on the 27th. The ledger held the PAYMENT of exactly
    that amount and no settlement row, #11 went RED, and the Money page was dark
    for eleven and a half hours over a file that was one day too old.

    A landing with no settlement row may now WAIT when Stripe's own books
    explain it: a Stripe payment of the same amount, to the paisa, made in the
    _STRIPE_PAYMENT_DAYS before it, that no settlement row has consumed. That is
    money Stripe still shows as not sent, arriving at the bank — which is what a
    stale export looks like and nothing else does. It waits
    _STRIPE_EXPORT_GRACE_DAYS from the day the bank row entered the ledger. The
    check stays GREEN and the wait is REPORTED (`pending`, each with its `due`)
    so the Money page can say an export is owed and by when; past `due` it is
    RED like any other orphan.

    WHAT THIS DOES NOT RELAX. A landing that matches no waiting payment is RED
    at once, exactly as before — that is the genuine-client-wire case this check
    exists for. A payment whose settlement IS in the ledger excuses nothing: it
    has been sent, and a second credit of that amount is an orphan. And one
    payment excuses one landing."""
    today = today or _dt.datetime.now(config.TZ).date().isoformat()
    arrivals = [dict(r) for r in conn.execute(
        "SELECT record_id, substr(creation_dt,1,10) d, amount_minor,"
        " substr(COALESCE(first_seen_at,''),1,10) seen FROM transactions"
        " WHERE source IN ('IDFC','Bank') AND amount_minor > 0"
        "   AND upper(COALESCE(description,'')) LIKE '%GLOBAL REMITTANCE%'"
        " ORDER BY creation_dt")]
    if not arrivals:
        return Check("#11 Stripe arrival", "N/A", "no GLOBAL REMITTANCE credits on the bank")
    settlements = [dict(r) for r in conn.execute(
        "SELECT record_id, substr(creation_dt,1,10) d, amount_minor FROM transactions"
        " WHERE source='Stripe' AND amount_minor < 0")]
    used, unpaired = set(), []
    for a in arrivals:
        hit = next((p for p in settlements
                    if p["record_id"] not in used
                    and -p["amount_minor"] == a["amount_minor"]
                    and p["d"] <= a["d"] <= _plus_days(p["d"], _STRIPE_ARRIVAL_DAYS)), None)
        if hit is None:
            unpaired.append(a)
        else:
            used.add(hit["record_id"])

    # Which payments has Stripe already sent on? Each settlement row consumes the
    # oldest unconsumed payment of its own amount made on or before it; what is
    # left is money Stripe's books still show as waiting to go.
    waiting = []
    if unpaired:
        waiting = [dict(r) for r in conn.execute(
            "SELECT record_id, substr(creation_dt,1,10) d, amount_minor FROM transactions"
            " WHERE source='Stripe' AND amount_minor > 0 AND COALESCE(category,'')='income'"
            " ORDER BY creation_dt, record_id")]
        for s in sorted(settlements, key=lambda p: p["d"]):
            sent = next((p for p in waiting if p["amount_minor"] == -s["amount_minor"]
                         and p["d"] <= s["d"]), None)
            if sent is not None:
                waiting.remove(sent)

    orphans, pending = [], []
    for a in unpaired:
        base = {"record_id": a["record_id"], "date": a["d"], "amount_minor": a["amount_minor"]}
        pay = next((p for p in waiting if p["amount_minor"] == a["amount_minor"]
                    and p["d"] <= a["d"] <= _plus_days(p["d"], _STRIPE_PAYMENT_DAYS)), None)
        if pay is None:
            orphans.append(dict(base, error="no Stripe settlement of this amount in the window"))
            continue
        waiting.remove(pay)                          # one payment excuses one landing
        # first_seen_at is a UTC stamp and the landing date is IST, so a row can
        # read as "seen" the evening before it landed; never start the clock
        # earlier than the landing itself.
        seen = a["seen"] if len(a["seen"] or "") == 10 and a["seen"] >= a["d"] else a["d"]
        item = dict(base, stripe_payment=pay["record_id"], paid=pay["d"], seen=seen,
                    due=_plus_days(seen, _STRIPE_EXPORT_GRACE_DAYS))
        if today <= item["due"]:
            pending.append(item)
        else:
            orphans.append(dict(item, error="matches a Stripe payment, but no export has"
                                            " shown its settlement — the wait ran out on"
                                            f" {item['due']}"))
    if orphans:
        if all("due" in o for o in orphans):
            detail = (f"{len(orphans)} GLOBAL REMITTANCE credit(s) match a Stripe payment, but"
                      f" no Stripe export has shown the settlement within"
                      f" {_STRIPE_EXPORT_GRACE_DAYS} days of the bank row arriving")
        else:
            detail = (f"{len(orphans)} of {len(arrivals)} GLOBAL REMITTANCE credits tie to no"
                      " Stripe settlement — they are excluded from revenue and may be real income")
        # one export clears both kinds, so the remedy names every day that is
        # short of a settlement — the orphans and the ones still inside their wait
        return Check("#11 Stripe arrival", "RED", detail, orphans[:20],
                     fix=_stripe_fix(orphans + pending), pending=pending)
    if pending:
        return Check("#11 Stripe arrival", "GREEN",
                     f"{len(arrivals) - len(pending)} GLOBAL REMITTANCE credits each tie to a"
                     f" Stripe settlement; {len(pending)} more"
                     f" {'matches' if len(pending) == 1 else 'match'} a Stripe payment whose"
                     " settlement is not in an export yet — Stripe export due by"
                     f" {min(p['due'] for p in pending)}",
                     fix=_stripe_fix(pending), pending=pending)
    return Check("#11 Stripe arrival", "GREEN",
                 f"{len(arrivals)} GLOBAL REMITTANCE credits each tie to a Stripe settlement")


def _plus_days(iso: str, n: int) -> str:
    return (_dt.date.fromisoformat(iso) + _dt.timedelta(days=n)).isoformat()


def _check_effective_month(conn) -> Check:
    """#12 effective month (added 2026-09-07). A bank line that names the month it
    is FOR must be attributed to that month, not to the day it cleared.

    Abhijeet, 2026-09-07: "I know I sent some salries in september but that really
    is of august. I know we discussed this in the past I don't know why this
    mistake was made." He had: migration 016, 2026-08-03, quotes him deciding it.
    Two rows were fixed by hand that day and NOTHING WAS BUILT, so it drifted
    every month for five months and nobody could see it. A decision that lives
    only in a migration comment is not a decision, it is a memory — this is the
    check that makes it a fact.

    Self-healing: `bin/finance-bucketize` writes the months, and the cockpit runs
    bucketize after every import, so RED here means the pass has not run yet
    rather than that the ledger is unfixable."""
    from modules.finance import accrual
    try:
        wrong = accrual.rows_to_set(conn)
    except Exception:                            # noqa: BLE001 — pre-016 DB
        return Check("#12 effective month", "N/A", "pnl_month not available")
    if not wrong:
        return Check("#12 effective month", "GREEN",
                     "every bank row that names its month is attributed to it")
    return Check("#12 effective month", "RED",
                 f"{len(wrong)} bank row(s) sit on their payment month while the line"
                 " names another — run bin/finance-bucketize",
                 [{"record_id": r["record_id"], "paid": (r["creation_dt"] or "")[:10],
                   "stored": r["pnl_month"], "named": r["want"],
                   "amount_minor": r["amount_minor"]} for r in wrong[:20]])


def _check_salary_lines(conn) -> Check:
    """#13 unnarrated salary (added 2026-09-07). A bank debit to someone who has
    been paid a narrated salary before, that is NOT filed as salary and whose
    line does not say what else it is.

    Abhijeet, 2026-09-07: "There's something wrong yogita must have got paid on
    july". She was. Both her lines that day stopped at the IFSC with no "Salary
    july" on the end, so the classifier saw a generic bank expense and Rs 49,800
    of payroll became an owner draw — with nothing anywhere that could notice.
    Alphons and Dnyaneshwari went the same way. Payroll cannot depend on a word
    being typed, and it cannot depend on him reading a table to spot the gap.

    Self-healing, like #12: `bin/finance-bucketize` runs the pass and the cockpit
    runs bucketize after every import."""
    from modules.finance import salary_lines
    try:
        missed = salary_lines.rows_to_fix(conn)
    except Exception:                            # noqa: BLE001
        return Check("#13 unnarrated salary", "N/A", "category not available")
    if not missed:
        return Check("#13 unnarrated salary", "GREEN",
                     "no bank debit to a payroll payee is filed as anything else")
    return Check("#13 unnarrated salary", "RED",
                 f"{len(missed)} payment(s) to a payroll payee are not filed as salary"
                 " and the line does not say why — run bin/finance-bucketize",
                 [{"record_id": r["record_id"], "paid": (r["creation_dt"] or "")[:10],
                   "who": salary_lines.payee(r["description"]),
                   "bucket": r["pnl_bucket"], "amount_minor": r["amount_minor"]}
                  for r in missed[:20]])


def _check_payroll_tax(conn) -> Check:
    """#14 payroll TDS (added 2026-09-07). The tax withheld from wages is payroll
    cost, and this is the loop that keeps it honest.

    Abhijeet, 2026-09-07: "Also even if I am sending less salary you need to
    include tds that we share as well?" — and then, when asked how to know what
    each month owed: "Ask me tds amount each month I will give you. then you can
    match it against the deduct from bank account." So his figures are the source
    and the bank is the check, and this is the check, run in BOTH directions:

      HIS FIGURES vs THE BANK. A month's TDS is a number only he has (one
      payment can cover two months, so the statement cannot decompose it). If
      the months he gave do not add up to the payment that carried them, some
      other tax is inside that payment and the payroll figure is wrong.

      THE BANK vs HIS FIGURES. Every bank debit `pnl` books as a TDS remittance
      must be a payment he has given me months for. This is the half that makes
      it self-running: when September's statement lands with August's remittance
      in it — "august you will see in the next statement" — the ledger asks him
      for the figure instead of quietly booking a month's payroll on the day it
      cleared, which is exactly how the effective-month drift (#12) survived for
      five months.

    RED here needs HIM, not a re-run, which is unusual for this doctor and is the
    point: roughly Rs 30,000 of monthly payroll cost has no other source."""
    from modules.finance import payroll_tax
    try:
        bad = payroll_tax.mismatches(conn)
        loose = payroll_tax.uncovered(conn)
        unwritten = payroll_tax.rows_to_write(conn)
    except Exception:                            # noqa: BLE001 — pre-016 DB
        return Check("#14 payroll TDS", "N/A", "pnl_month not available")
    if not payroll_tax.remitted(conn) and not loose:
        return Check("#14 payroll TDS", "N/A", "no TDS remittances in the ledger")
    if loose:
        return Check("#14 payroll TDS", "RED",
                     f"{len(loose)} TDS remittance(s) booked as payroll with no month"
                     " behind them — ask Abhijeet which month(s) each covers and add"
                     " it to payroll_tax.MONTHLY_TDS/REMITTANCES",
                     [{"record_id": r["record_id"], "key": r["canonical_key"],
                       "paid": r["d"], "amount_minor": r["amount_minor"],
                       "line": (r["description"] or "")[:80]} for r in loose[:20]])
    if bad:
        return Check("#14 payroll TDS", "RED",
                     f"{len(bad)} TDS remittance(s) do not equal the months they cover", bad)
    if unwritten:
        return Check("#14 payroll TDS", "RED",
                     f"{len(unwritten)} TDS split row(s) missing — a multi-month"
                     " remittance is sitting whole in one month; run bin/finance-bucketize",
                     [{"key": r["canonical_key"], "month": r["month"],
                       "amount_minor": r["amount_minor"]} for r in unwritten])
    months = sorted(payroll_tax.MONTHLY_TDS)
    total = sum(payroll_tax.MONTHLY_TDS.values())
    return Check("#14 payroll TDS", "GREEN",
                 f"{len(months)} month(s) {months[0]}..{months[-1]} of TDS"
                 f" ({total} paise) tie to {len(payroll_tax.REMITTANCES)} bank remittance(s)")


def _check_bank_splits(conn) -> Check:
    """#15 bank splits (added 2026-10-06). One bank payment that was two things
    is re-filed by a pair of derived rows (`bank_splits`), and this holds that
    pair to the ledger.

    Abhijeet, 2026-10-06, on Rs 1,15,000 to his CA reading "Professional fees":
    "55000 were fees. rest we got cash". The bank row stays whole in owner draws
    and two `Direct` rows carry Rs 55,000 across to opex, net zero.

    THE FAILURE THIS EXISTS FOR IS SILENT AND DOUBLE. The pair is only right
    while the bank row is still in the bucket it is being carried out of. Let a
    later rule file the CA's payments under opex wholesale and the same rows
    would then book the fee TWICE -- with every total still reconciling, because
    the pair nets to zero. Nothing else in this doctor would see it. So: the
    payment must be where the split says it is, the share must sit strictly
    inside it, both legs must exist and still equal the share, and a leg whose
    entry was deleted from the list must not go on moving money.

    Self-healing where it can be: an unwritten leg is `bin/finance-bucketize`'s
    to write, and the cockpit runs that after every import. Everything else is
    RED until someone looks, which is the point."""
    from modules.finance import bank_splits
    try:
        bad = bank_splits.problems(conn)
        unwritten = bank_splits.rows_to_write(conn)
        live = bank_splits.in_ledger(conn)
    except Exception:                            # noqa: BLE001 — pre-016 DB
        return Check("#15 bank splits", "N/A", "pnl_month not available")
    if bad:
        return Check("#15 bank splits", "RED",
                     f"{len(bad)} split payment(s) no longer hold — see"
                     " modules/finance/bank_splits.py", bad[:20])
    if unwritten:
        return Check("#15 bank splits", "RED",
                     f"{len(unwritten)} split row(s) missing — a payment that was"
                     " two things is sitting whole in one bucket; run"
                     " bin/finance-bucketize",
                     [{"key": r["canonical_key"], "bucket": r["bucket"],
                       "amount_minor": r["amount_minor"]} for r in unwritten])
    if not live:
        return Check("#15 bank splits", "N/A", "no split payments in the ledger")
    return Check("#15 bank splits", "GREEN",
                 f"{live} split payment(s): both legs written, each pair nets to"
                 " zero, each payment still where its split takes it from")


def _check_globaltize(conn, today: Optional[str] = None) -> Check:
    """#16 Globaltize counted once (added 2026-11-06). Globaltize pays through
    the platform we built them; the "You've been paid" mail is the revenue
    (bin/finance-globaltize-mail), and the money then LANDS where other rails
    already read — the IDFC RDA credit, the Wise "Whop Inc" arrival — which
    those rails book as income by rule. A landing still booked as income while
    the withdrawal that sent it is in the ledger is the same dollars twice: RED.
    `globaltize_mail.pair_landings` (run by bin/finance-bucketize after every
    import, and by the rail daily) is what clears it. Withdrawals whose landing
    has not arrived are listed, not failed — the bank statement is monthly."""
    from modules.finance import globaltize_mail as gm
    try:
        twice = gm.double_counted(conn)
        flight = gm.in_flight(conn, today or _dt.date.today().isoformat())
        n = conn.execute("SELECT COUNT(*) FROM transactions WHERE source=?",
                         (gm.SOURCE,)).fetchone()[0]
    except Exception as exc:                                        # noqa: BLE001
        return Check("#16 Globaltize counted once", "N/A", f"not readable: {exc!r}"[:120])
    if not n:
        return Check("#16 Globaltize counted once", "N/A", "no Globaltize mail rows yet")
    if twice:
        return Check("#16 Globaltize counted once", "RED",
                     f"{len(twice)} landing(s) still booked as income beside the withdrawal"
                     " that sent them — Globaltize money counted twice", twice[:20],
                     fix="Run bin/finance-bucketize --apply (or bin/finance-globaltize-mail):"
                         " it pairs each Globaltize withdrawal with the bank or Wise credit"
                         " that is its landing and files that credit as a transfer.")
    note = (f"; {len(flight)} withdrawal(s) not landed in the ledger yet"
            + (" (oldest " + str(max(f['age_days'] for f in flight)) + "d)" if flight else ""))
    return Check("#16 Globaltize counted once", "GREEN",
                 f"{n} wallet rows; every landed withdrawal is a transfer{note}",
                 [{"withdrawal": f["withdrawal"], "to": f["to"], "date": f["date"],
                   "amount_minor": f["amount_minor"]} for f in flight])


def _check_paypal(conn, today: Optional[str] = None) -> Check:
    """#17 PayPal counted once (added 2026-11-18). A client who pays a PayPal
    invoice is booked from the "paid for your invoice" mail
    (bin/finance-paypal-mail); the money then reaches the bank as a credit that
    names PayPal, which the bank rail reads as income. RED when:
      * such a credit is still income and `paypal_mail.pair_landings` would pair
        it — the same sale on the books twice; bucketize clears it;
      * such a credit is income, fits no open payment, and payments ARE open —
        which one it settles cannot be told, so one is probably counted twice;
      * a payment is past the last day its money could land and the bank has
        been read beyond that day with no credit naming PayPal — the landing is
        in the statement under a narration nobody recognised, as income.
    Payments not yet in the bank ledger are listed, not failed: PayPal holds a
    new seller's funds, and the bank statement is monthly."""
    from modules.finance import paypal_mail as pp
    name = "#17 PayPal counted once"
    try:
        n = conn.execute("SELECT COUNT(*) FROM transactions WHERE source=?",
                         (pp.SOURCE,)).fetchone()[0]
        if not n:
            return Check(name, "N/A", "no PayPal mail rows yet")
        twice = pp.double_counted(conn)
        unclear = pp.ambiguous(conn)
        flight = pp.in_flight(conn, today or _dt.date.today().isoformat())
    except Exception as exc:                                        # noqa: BLE001
        return Check(name, "N/A", f"not readable: {exc!r}"[:120])
    if twice:
        return Check(name, "RED",
                     f"{len(twice)} bank credit(s) from PayPal still booked as income beside"
                     " the sale they settle — PayPal money counted twice", twice[:20],
                     fix="Run bin/finance-bucketize --apply (or bin/finance-paypal-mail): it"
                         " pairs each PayPal bank credit with the payment it settles and files"
                         " the credit as a transfer.")
    if unclear:
        return Check(name, "RED",
                     f"{len(unclear)} bank credit(s) from PayPal fit no open payment and not"
                     " their sum — which sale they settle cannot be told", unclear[:20],
                     fix="Tell the ops chat which PayPal payment(s) the bank credit settles; it"
                         " is recorded in modules/finance/paypal_mail.py (LANDINGS_BY_HAND).")
    late = [f for f in flight if f["overdue"]]
    if late:
        return Check(name, "RED",
                     f"{len(late)} PayPal payment(s) should have reached the bank by now and no"
                     " bank credit names PayPal — the landing is probably in the statement"
                     " under another narration, booked as income", late[:20],
                     fix="Find the bank credit that is the PayPal payment (same week, a little"
                         " under its amount in rupees) and tell the ops chat which one it is.")
    note = (f"; {len(flight)} payment(s) not in the bank ledger yet"
            + (" (oldest " + str(max(f['age_days'] for f in flight)) + "d)" if flight else ""))
    return Check(name, "GREEN",
                 f"{n} PayPal rows; every bank credit from PayPal is a transfer{note}",
                 [{"payment": f["payment"], "payer": f["payer"], "date": f["date"],
                   "net_minor": f["net_minor"], "expected_by": f["expected_by"]} for f in flight])


def _check_gateway_settlements(conn, today: Optional[str] = None) -> Check:
    """#18 Razorpay counted once (added 2026-12-02). A client who pays through
    our checkout is booked from the merchant's "Payment successful" mail; the
    rupee settlement that follows names the gateway and reads as income until
    it is paired. The rules live beside the pairing itself, in the mail
    reader's `doctor()`; this check never calls the gateway, it reads the ledger."""
    from modules.finance import razorpay_mail as gw   # a mail reader: it never moves money
    name = "#18 Razorpay counted once"
    try:
        out = gw.doctor(conn, today or _dt.date.today().isoformat())
    except Exception as exc:                                        # noqa: BLE001
        return Check(name, "N/A", f"not readable: {exc!r}"[:120])
    return Check(name, out["status"], out["detail"], out["deltas"], fix=out["fix"])


def run(db_path=None, period: Optional[str] = None,
        today: Optional[str] = None) -> DoctorResult:
    """Evaluate every implemented invariant. RED on any -> the caller must block
    downstream publication for `period`. `today` ('YYYY-MM-DD', IST) is only for
    the one check with a deadline in it (#11's wait for a late Stripe export);
    left None it is the real date."""
    with db.connect(db_path or config.DB_PATH) as conn:
        checks = [_check_dedup(conn), _check_sanity(conn), _check_type_sign(conn),
                  _check_statement_integrity(conn), _check_continuity(conn),
                  _check_ledger_tieout(conn), _check_cash(conn),
                  _check_transfer_integrity(conn), _check_bucket_reproducibility(conn),
                  _check_payroll(conn), _check_stripe_arrival(conn, today),
                  _check_effective_month(conn), _check_salary_lines(conn),
                  _check_payroll_tax(conn), _check_bank_splits(conn),
                  _check_globaltize(conn, today), _check_paypal(conn, today),
                  _check_gateway_settlements(conn, today)]
    return DoctorResult(checks)
