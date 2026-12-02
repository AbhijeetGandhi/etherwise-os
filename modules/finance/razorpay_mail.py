"""Razorpay money from email — the ledger source for a client who pays through
our Razorpay checkout (2026-12-02).

THIS MODULE READS TEXT AND WRITES LEDGER ROWS. It imports nothing that can
reach a network, holds no key, and calls no gateway API — it cannot move,
refund or request money, and tests/test_finance.py holds it to that. The mail
itself is fetched by bin/finance-razorpay-mail, read-only, from our own inbox.

Why this exists
---------------
Abhijeet, 2 Dec: "check the new email of razorpay, we started using it for TCC
as we are facing problems with paypal — add it to our system so those emails
are monitored." The Cradle Company's weeks went Upwork -> PayPal invoices (one,
17 Nov, still held by PayPal) -> Razorpay. What Razorpay sends the MERCHANT
(a real mail, no-reply@razorpay.com to contact@):

    Subject: Razorpay | Payment successful for Etherwise
    Body:    $ 471 .25  Payment Successful
             Payment Id  pay_U6yKjGm2Jacfg3   Amount  $ 471 .25
             Customer Details  brandi@thecradlecompany.com  +1…
             You can view the payment details on the Merchant Dashboard.

Three things that mail is NOT, and each is handled rather than assumed:
  * It is not the receipt a CUSTOMER gets. Inbox 01 holds "Payment successful
    for CHAAYOS" from the same sender — his own purchases. A sale is only a
    mail whose subject names one of OUR merchant names
    (config.RAZORPAY_MERCHANT_NAMES) and whose body speaks of the Merchant
    Dashboard and carries a payment id. Anything else is never revenue.
  * It does not say what Razorpay kept. The fee and its GST come off the
    settlement, so the sale is booked gross and the cost appears when the
    money lands (see `pair_landings`).
  * It does not name the client — only the customer's address. The caller
    resolves that through the client registry; an address the registry does
    not know is booked under the address itself, visibly unlinked.

The money model — the Wise / Globaltize / PayPal one
---------------------------------------------------
The mail is the REVENUE (USD, the day it was paid, keyed `razorpay:<payment
id>`). Razorpay then settles to the bank in rupees, and THAT credit is the
settlement, not a second sale: `pair_landings` takes an IDFC credit whose
narration names the gateway and files it `transfer_in`, paired both ways. At
that moment the cost becomes knowable — gross less what reached the bank, both
in the ledger's base USD — and is written as one platform_fee line. It is fee,
tax and the rupee conversion together, and it is labelled as exactly that.

What is NOT known yet, said rather than guessed (2 Dec): no settlement has
reached the bank ledger, so the narration and the size of the cut are
assumptions with a wide band (10% under / 0.5% over the gross, within 30
days). finance doctor #18 turns that into a guarantee: it goes RED rather
than let a settlement sit as income beside its sale, or a sale go unsettled
past the day the bank has been read to. A payment in any currency but USD, a
refund, a dispute or a settlement notice is LOUD, not dropped.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

SOURCE = "Razorpay-mail"
SENDER_DOMAIN = "razorpay.com"
CURRENCY = "USD"
CURRENCY_SYMBOLS = {"$": "USD", "USD": "USD", "US$": "USD", "₹": "INR", "INR": "INR",
                    "RS": "INR", "RS.": "INR", "€": "EUR", "EUR": "EUR", "£": "GBP", "GBP": "GBP"}

PAID_SUBJECT = re.compile(r"^\s*Razorpay\s*\|\s*Payment successful for\s+(?P<merchant>.+?)\s*$", re.I)
PAYMENT_ID = re.compile(r"Payment Id\s+(?P<pid>pay_[A-Za-z0-9]{8,24})\b")
AMOUNT = re.compile(r"Amount\s+(?P<sym>[^\s\d.,]{1,3}\.?)\s*(?P<whole>\d[\d,]*)\s*(?:\.\s*(?P<frac>\d{1,2}))?")
CUSTOMER = re.compile(r"Customer Details\s+(?P<email>[\w.+-]+@[\w-]+(?:\.[\w-]+)+)", re.I)
MERCHANT_MARK = re.compile(r"Merchant Dashboard", re.I)

# Razorpay talking about the account, not money moving.
QUIET_SUBJECTS = (
    # the receipt a CUSTOMER gets — his own purchase, if one ever lands here
    re.compile(r"^\s*Payment (?:successful|receipt) for\b", re.I),
    re.compile(r"OTP|verify (your )?email|verification code|password|log(?:ged)? ?in|sign ?in", re.I),
    re.compile(r"international payments", re.I),          # the activation request and its answer
    re.compile(r"KYC|activation|activated|welcome|onboarding|webhook|API key|newsletter", re.I),
)
# A subject with one of these words that no rule here knows is money of a shape
# this module has not met (a refund, a dispute, a settlement notice, a failure).
MONEY_WORDS = re.compile(
    r"\b(pa(?:id|yment\w*)|settle\w*|refund\w*|dispute\w*|chargeback\w*|revers\w*|transfer\w*"
    r"|fail\w*|invoice\w*|on hold|released)\b", re.I)

# The settlement: an IDFC credit naming the gateway, on or after the payment and
# within this many days…
LANDING_DAYS = 30
# …for the GROSS less the gateway's cut (about 3% plus GST on a foreign card)
# and its rupee conversion. Unmeasured until the first settlement lands.
LANDING_LOW, LANDING_HIGH = Decimal("0.90"), Decimal("1.005")
# His word, when the rule cannot tell which payment(s) a credit settles:
# {bank canonical_key: (payment canonical_key, ...)}. Empty until needed.
LANDINGS_BY_HAND: dict = {}


def _minor(d: Decimal) -> int:
    return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def flatten(body: str) -> str:
    """The mail is HTML laid out in table cells: the amount arrives as
    '$  471  .25' across three of them. One space between everything."""
    return re.sub(r"\s+", " ", (body or "").replace("&nbsp;", " ").replace("\xa0", " ")).strip()


def parse_paid(subject: str, body: str, merchants=()) -> Optional[dict]:
    """The sale in a MERCHANT 'Payment successful' mail, or None if this is not
    one — including the customer-side receipt for something he bought.
    `incomplete` when it is ours but lacks a fact a ledger row needs, or is not
    in USD: a template change or a rupee payment must alarm, not skip."""
    ms = PAID_SUBJECT.search(subject or "")
    if not ms:
        return None
    merchant = ms.group("merchant").strip()
    ours = {m.lower() for m in merchants}
    text = flatten(body)
    if (ours and merchant.lower() not in ours) or not MERCHANT_MARK.search(text):
        return None                                    # somebody else's sale: a receipt of his
    mp, ma, mc = PAYMENT_ID.search(text), AMOUNT.search(text), CUSTOMER.search(text)
    cur = CURRENCY_SYMBOLS.get(ma.group("sym").upper()) if ma else None
    have = {"payment_id": bool(mp), "amount": bool(ma), "usd": cur == CURRENCY}
    if not all(have.values()):
        return {"kind": "paid", "incomplete": True, "have": have,
                "payment_id": mp.group("pid") if mp else None, "currency": cur}
    amount = Decimal(ma.group("whole").replace(",", "") + "." + (ma.group("frac") or "0").ljust(2, "0"))
    return {"kind": "paid", "incomplete": False, "payment_id": mp.group("pid"),
            "amount_minor": _minor(amount), "currency": CURRENCY,
            "customer_email": mc.group("email").lower() if mc else None, "merchant": merchant}


def classify(subject: str, sender: str, body: str = "", merchants=()) -> tuple:
    """(verdict, parsed): 'paid' | 'incomplete' | 'quiet' | 'unrecognised'."""
    p = parse_paid(subject, body, merchants)
    if p is not None:
        return ("incomplete" if p.get("incomplete") else "paid"), p
    if PAID_SUBJECT.search(subject or ""):
        return "quiet", None                           # a receipt for his own purchase
    if any(r.search(subject or "") for r in QUIET_SUBJECTS):
        return "quiet", None
    if MONEY_WORDS.search(subject or ""):
        return "unrecognised", None
    return "quiet", None


# ── the ledger rows ──────────────────────────────────────────────────────────

def income_row(p: dict, *, paid_date: str, payer: Optional[str] = None) -> dict:
    """The sale, keyed on the gateway's own payment id. `payer` is the client
    the registry found for the customer's address; without one the address
    itself is the name, so the row is visibly unlinked rather than guessed."""
    who = payer or p.get("customer_email") or "unknown customer"
    by = f" ({p['customer_email']})" if payer and p.get("customer_email") else ""
    return {
        "canonical_key": f"razorpay:{p['payment_id']}", "category": "income",
        "pnl_bucket": "revenue", "amount_minor": p["amount_minor"], "currency": p["currency"],
        "creation_dt": paid_date, "assignment_company": who,
        "description": f"Razorpay payment from {who}{by} [{p['payment_id']}]",
    }


def commit(conn, rows: list) -> dict:
    """Insert rows whose canonical_key is new; never update an existing one."""
    ins = skipped = 0
    for r in rows:
        if conn.execute("SELECT 1 FROM transactions WHERE canonical_key=?",
                        (r["canonical_key"],)).fetchone():
            skipped += 1
            continue
        conn.execute(
            "INSERT INTO transactions (canonical_key, dedup_key, source, category,"
            " pnl_bucket, amount_minor, amount_base_minor, currency, fx_rate,"
            " description, assignment_company, creation_dt, pnl_month,"
            " first_seen_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,'1',?,?,?,?,datetime('now'),datetime('now'))",
            (r["canonical_key"], r["canonical_key"], SOURCE, r["category"],
             r["pnl_bucket"], r["amount_minor"], r["amount_minor"], r["currency"],
             r["description"], r["assignment_company"], r["creation_dt"],
             (r["creation_dt"] or "")[:7]))
        ins += 1
    return {"inserted": ins, "already_present": skipped}


# ── the settlements: a payment's money reaching the bank ────────────────────

def payments(conn) -> list:
    return [dict(r) for r in conn.execute(
        "SELECT canonical_key, amount_minor, substr(creation_dt,1,10) d,"
        " related_transaction_id landing, assignment_company payer FROM transactions"
        " WHERE source=? AND category='income' ORDER BY creation_dt, canonical_key", (SOURCE,))]


def bank_credits(conn, since: str) -> list:
    """IDFC credits whose narration names the gateway, from `since` on. The
    category filter is what keeps out the rows that only LOOK like it: his
    card bill goes out through 'RazorpaySo' (a debit, cc_settlement) and the
    deposit sweep that funds it carries the same word (internal_sweep)."""
    return [dict(r) for r in conn.execute(
        "SELECT record_id, canonical_key, category, amount_minor, amount_base_minor,"
        " substr(creation_dt,1,10) d, related_transaction_id paired FROM transactions"
        " WHERE source='IDFC' AND amount_minor > 0 AND upper(description) LIKE '%RAZORPAY%'"
        " AND upper(description) NOT LIKE 'POS-%' AND category IN ('income','transfer_in')"
        " AND substr(creation_dt,1,10) >= ? ORDER BY creation_dt, canonical_key", (since,))]


def _in_band(base_minor, gross_minor) -> bool:
    if base_minor is None:
        return False
    return (Decimal(gross_minor) * LANDING_LOW) <= Decimal(base_minor) <= (Decimal(gross_minor) * LANDING_HIGH)


def _window(p: dict, day: str) -> bool:
    last = (datetime.fromisoformat(p["d"]) + timedelta(days=LANDING_DAYS)).strftime("%Y-%m-%d")
    return p["d"] <= day <= last


def pair_landings(conn, *, apply: bool = True) -> dict:
    """Pair each gateway credit in the bank with the payment(s) it settles, file
    it `transfer_in`, and write the cost it reveals. In order: his word
    (LANDINGS_BY_HAND); ONE open payment whose gross fits (the oldest, when
    several weeks are the same amount); the SUM of every open payment in the
    window (a settlement is a batch). Anything else is left exactly as it is
    and reported `unexplained` — never guessed. Idempotent."""
    pays = payments(conn)
    rep = {"paired": [], "already": [], "unexplained": []}
    if not pays:
        return rep
    by_key = {p["canonical_key"]: p for p in pays}
    for c in bank_credits(conn, pays[0]["d"]):
        if (c["paired"] or "").startswith("razorpay:") and c["category"] == "transfer_in":
            rep["already"].append({"landing": c["canonical_key"], "payment": c["paired"]})
            continue
        open_ = [p for p in pays if not p["landing"] and _window(p, c["d"])]
        hand = LANDINGS_BY_HAND.get(c["canonical_key"])
        if hand:
            chosen, how = [by_key[k] for k in hand if k in by_key], "his word"
        else:
            singles = [p for p in open_ if _in_band(c["amount_base_minor"], p["amount_minor"])]
            total = sum(p["amount_minor"] for p in open_)
            if singles:
                chosen, how = [singles[0]], "one payment"
            elif len(open_) > 1 and _in_band(c["amount_base_minor"], total):
                chosen, how = list(open_), "the open batch"
            else:
                chosen, how = [], None
        if not chosen:
            rep["unexplained"].append({
                "landing": c["canonical_key"], "date": c["d"], "category": c["category"],
                "amount_base_minor": c["amount_base_minor"],
                "open_payments": [p["canonical_key"] for p in open_]})
            continue
        keys = [p["canonical_key"] for p in chosen]
        gross = sum(p["amount_minor"] for p in chosen)
        cost = gross - int(c["amount_base_minor"] or 0)
        rep["paired"].append({"landing": c["canonical_key"], "landing_date": c["d"],
                              "was": c["category"], "payments": keys, "how": how,
                              "landing_base_minor": c["amount_base_minor"],
                              "cost_minor": cost if cost > 0 else 0})
        for p in chosen:                         # this run's later credits must not reuse them
            p["landing"] = c["canonical_key"]
        if not apply:
            continue
        conn.execute(
            "UPDATE transactions SET category='transfer_in', pnl_bucket='transfer',"
            " related_transaction_id=?, updated_at=datetime('now') WHERE canonical_key=?",
            (keys[0], c["canonical_key"]))
        conn.executemany(
            "UPDATE transactions SET related_transaction_id=?, updated_at=datetime('now')"
            " WHERE canonical_key=?", [(c["canonical_key"], k) for k in keys])
        if cost > 0:
            payers = {p["payer"] for p in chosen}
            commit(conn, [{
                "canonical_key": "razorpay:FEE-" + keys[0].split(":", 1)[1],
                "category": "fee", "pnl_bucket": "platform_fee", "amount_minor": -cost,
                "currency": CURRENCY, "creation_dt": c["d"],
                "assignment_company": payers.pop() if len(payers) == 1 else None,
                "description": "Razorpay fee, tax and rupee conversion — gross less what"
                               f" reached the bank, for {', '.join(k.split(':', 1)[1] for k in keys)}",
            }])
        conn.execute(
            "INSERT INTO audit_log (actor, entity, entity_id, field, old_value, new_value,"
            " source, note) VALUES ('agent:finance-razorpay-mail','transactions',?,"
            " 'category',?,'transfer_in','sqlite',?)",
            (c["record_id"] or c["canonical_key"], c["category"],
             f"the bank settlement of Razorpay payment(s) {', '.join(keys)} ({how}) — the"
             f" 'Payment successful' mail is the revenue, this row is the settlement"))
    return rep


def double_counted(conn) -> list:
    """Bank credits still booked as income that `pair_landings` would pair: the
    same dollars as a sale, on the books twice. Doctor #18."""
    return [p for p in pair_landings(conn, apply=False)["paired"] if p["was"] == "income"]


def ambiguous(conn) -> list:
    """Gateway credits booked as income that fit no open payment and not their
    sum, WHILE payments are open in the window."""
    return [u for u in pair_landings(conn, apply=False)["unexplained"]
            if u["category"] == "income" and u["open_payments"]]


def bank_read_through(conn) -> Optional[str]:
    row = conn.execute("SELECT MAX(substr(creation_dt,1,10)) FROM transactions"
                       " WHERE source='IDFC'").fetchone()
    return row[0] if row and row[0] else None


def in_flight(conn, today: str) -> list:
    """Sales whose settlement the bank ledger has not shown yet; `overdue` once
    the bank has been read past the last day one could arrive."""
    through = bank_read_through(conn) or ""
    out = []
    for p in payments(conn):
        if p["landing"]:
            continue
        last = (datetime.fromisoformat(p["d"]) + timedelta(days=LANDING_DAYS)).strftime("%Y-%m-%d")
        out.append({"payment": p["canonical_key"], "date": p["d"], "payer": p["payer"],
                    "amount_minor": p["amount_minor"], "expected_by": last,
                    "age_days": (datetime.fromisoformat(today) - datetime.fromisoformat(p["d"])).days,
                    "overdue": bool(through and through > last)})
    return out


def doctor(conn, today: str) -> dict:
    """finance doctor #18, as {status, detail, deltas, fix}. RED when a gateway
    credit is still income beside the sale it settles; when one cannot be told
    apart; when a sale is past due and the bank has been read beyond that day
    with no credit naming the gateway. In-flight sales are listed, not failed."""
    n = conn.execute("SELECT COUNT(*) FROM transactions WHERE source=?", (SOURCE,)).fetchone()[0]
    if not n:
        return {"status": "N/A", "detail": "no Razorpay mail rows yet", "deltas": [], "fix": ""}
    twice, unclear = double_counted(conn), ambiguous(conn)
    flight = in_flight(conn, today)
    if twice:
        return {"status": "RED", "deltas": twice[:20],
                "detail": f"{len(twice)} bank credit(s) from Razorpay still booked as income"
                          " beside the sale they settle — counted twice",
                "fix": "Run bin/finance-bucketize --apply (or bin/finance-razorpay-mail): it pairs"
                       " each Razorpay bank credit with the payment it settles and files the"
                       " credit as a transfer."}
    if unclear:
        return {"status": "RED", "deltas": unclear[:20],
                "detail": f"{len(unclear)} bank credit(s) from Razorpay fit no open payment and"
                          " not their sum — which sale they settle cannot be told",
                "fix": "Tell the ops chat which Razorpay payment(s) the bank credit settles; it is"
                       " recorded in modules/finance/razorpay_mail.py (LANDINGS_BY_HAND)."}
    late = [f for f in flight if f["overdue"]]
    if late:
        return {"status": "RED", "deltas": late[:20],
                "detail": f"{len(late)} Razorpay payment(s) should have been settled to the bank"
                          " by now and no bank credit names Razorpay — the settlement is"
                          " probably in the statement under another narration, booked as income",
                "fix": "Find the bank credit that is the Razorpay settlement (the same week, a"
                       " little under the payment in rupees) and tell the ops chat which it is."}
    note = (f"; {len(flight)} payment(s) not settled in the bank ledger yet"
            + (" (oldest " + str(max(f['age_days'] for f in flight)) + "d)" if flight else ""))
    return {"status": "GREEN",
            "detail": f"{n} Razorpay rows; every bank credit from Razorpay is a transfer{note}",
            "deltas": [{"payment": f["payment"], "payer": f["payer"], "date": f["date"],
                        "amount_minor": f["amount_minor"], "expected_by": f["expected_by"]}
                       for f in flight],
            "fix": ""}
