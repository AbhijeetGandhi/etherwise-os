"""⌘K — jump to anything, search the knowledge base (the cockpit redesign,
phase 4 — 2026-12-05).

    GET /api/search?q=<text>   -> search()

Spec: etherwise-v3-cockpit-redesign-2026-12.md §2 — "⌘K jumps to any page,
client or transaction and asks the knowledge base"; the Knowledge row: "⌘K
'Ask…' anywhere". The PAGES half lives in js/palette.js: every page and view
is static, so the browser matches them with no read at all. This module is the
half that has to be looked up:

  clients       the registry (names + aliases)          -> #/clients?client=<id>
  invoices      the invoices rail's own table           -> Money › Owed to you while open,
                (number, client, amount, state)            the client's Money tab once closed
  transactions  data.money_transactions() rows,         -> Money › Transactions with the
                filtered here in Python                    filters that select exactly that row
  people        Ops users (hours_entries,               -> Team
                source='ops' AND gone_at IS NULL)
  knowledge     the facts full-text index               -> Knowledge › Ask, with the free
                (data._kb_search)                          fact search already run

"Ask the knowledge base…" is NOT in here. It is the palette's last row, and it
hands the question to the Knowledge tab, which runs the one ask flow that
already exists (POST /api/ask -> actions.ask -> bin/kb-ask, out of process).
Nothing in this module calls a model, writes, or sends: search is free; only
an ask uses AI credit, and only when he picks that row.

THE LAWS IT KEEPS
  * One definition per number. Money is the Money tab's own reader — the same
    rows, the same row shape, no SQL over `transactions` (house rule).
    Invoices come from the rail's own table with Owed to you's days-late rule
    (invoices.owed). A person row carries no hours: Team counts those by week.
  * The doctor gate. On finance-doctor RED there is no amount anywhere in the
    answer: invoices and transactions become one "Money is gated" row that
    opens Money, which says what clears it.
  * Individual pay is never on a business page. Payroll is ONE line per month
    here, exactly as Money › Transactions folds it, so no name and no amount
    can pick a single salary back out; a fixed-deposit sweep whose bank line
    names the payee of the payment it funded is matched and shown without it.
  * "—" is not measured. A group that could not be read says so (`error`); it
    never comes back as a reassuring empty list.
  * A capped list admits it. Every group carries the true `total` it matched.
  * A Wise pay-link id is never written out (invoices.py: "whoever holds one
    can open that invoice"): no invoice id or url is in the answer.

CACHING. Each keystroke is a request. The ledger read (the finance doctor plus
~4,500 rows) is kept for at most CACHE_TTL_S, and only while the database
files are byte-for-byte where they were: any write — a sync, an import — moves
the file or its WAL and the next search reads afresh. An empty `q` warms that
cache when the palette opens, so the first real keystroke does not pay for it.
"""
from __future__ import annotations

import re
import threading
import time
from datetime import date
from pathlib import Path
from typing import Callable, List, Optional, Tuple
from urllib.parse import quote, urlencode

from core import config
from core.registry import norm

Q_MAX = 120            # characters of a query that are read; the rest is ignored
MIN_LEN = 2            # shorter than this, only the pages answer (in the browser)
KB_MIN_LEN = 3         # the fact index needs a real word, not a letter
CAP = {"clients": 6, "invoices": 5, "transactions": 6, "people": 5, "knowledge": 4}
KB_LIMIT = 40          # data._kb_search's own LIMIT: 40 back means "40 or more"
CACHE_TTL_S = 60.0

# Money › Transactions' views (money_tx.js viewBuckets): the one whose buckets
# hold a row is the one the row's link opens.
_VIEW_OF = {"revenue": "in", "refund": "in", "platform_fee": "fees", "tax": "taxes",
            "opex": "tools", "owner_draw": "draws", "payroll": "payroll",
            "transfer": "moves", "sweep": "moves", "cc_settlement": "moves"}
_MOVES = ("transfer", "sweep", "cc_settlement")
# money_tx.js categoryOf, word for word
_CATEGORY = {"revenue": "Income", "refund": "Refund", "platform_fee": "Platform fees",
             "tax": "Taxes", "payroll": "Payroll", "opex": "Tools & costs",
             "owner_draw": "Owner draws", "transfer": "Between accounts",
             "sweep": "Savings ↔ deposit", "cc_settlement": "Card bill paid",
             "uncategorized": "Not categorised yet"}
# money_tx.js shownDesc hides a sweep line that says "salary". Here ANY sweep
# line with a payment leg is hidden: measured 5 Dec 2026, 157 sweep lines carry
# a NEFT/IMPS leg that names who the money went to and only 110 of them say
# "salary" — the other 47 name a payee all the same, and a palette that found
# them by that person's name would be a salary finder.
_SWEEP_SALARY = re.compile(r"salar", re.I)
_SWEEP_PAYMENT = re.compile(r"\b(?:NEFT|IMPS|RTGS)\b", re.I)
_SWEEP_SHOWN = "Auto-sweep from a fixed deposit to cover a salary payment"
_SWEEP_SHOWN_PAYMENT = "Auto-sweep from a fixed deposit to cover a payment"

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December")
_KINDS = {"client": "Client", "former": "Former client", "prospect": "Prospect"}
_FOUND = {"upwork": "found on Upwork", "referral": "a referral", "other": None}
_SCOPE = {"agency": "About Etherwise", "cross-client": "Across clients"}

# "late", "paid"… typed on their own: the invoices in that state
_STATE_WORDS = {
    "open": "open", "unpaid": "open", "owed": "open", "outstanding": "open",
    "late": "late", "overdue": "late",
    "paid": "paid",
    "cancelled": "cancelled", "canceled": "cancelled", "void": "cancelled",
    "unknown": "unknown", "unread": "unknown",
}


# ── small pure helpers ────────────────────────────────────────────────────────

def _clean(q) -> str:
    """The query as read: control characters out, one space, at most Q_MAX."""
    s = re.sub(r"[\x00-\x1f\x7f]", " ", str(q or ""))
    return re.sub(r"\s+", " ", s).strip()[:Q_MAX]


def _tokens(nq: str) -> List[str]:
    """The words of a folded query, outer quotes and a leading '#' dropped."""
    out = []
    for t in nq.split(" "):
        t = t.strip("\"'“”‘’").lstrip("#")
        if t:
            out.append(t)
    return out[:8]


_WORD = re.compile(r"[^0-9a-z]+")


def _words(s: str) -> List[str]:
    return [w for w in _WORD.split(s) if w]


def _tier(name: str, nq: str, toks: List[str]) -> Optional[int]:
    """How well a folded NAME matches: 0 exactly · 1 starts with the query ·
    2 every word typed starts a word of it · 3 every word typed is inside it ·
    None no match. Lower is better; groups sort on it before anything else."""
    if not name or not nq:
        return None
    if name == nq:
        return 0
    if name.startswith(nq):
        return 1
    ws = _words(name)
    parts = [p for t in toks for p in _words(t)]
    if parts and all(any(w.startswith(p) for w in ws) for p in parts):
        return 2
    if toks and all(t in name for t in toks):
        return 3
    return None


_AMOUNT = re.compile(r"^[+\-−]?\$?\s*(\d[\d,]*(?:\.\d+)?|\.\d+)\s*(k)?$", re.I)


def _amount(tok: str) -> Optional[Tuple[int, bool]]:
    """'1,914' -> (191400, False) · '1914.50' -> (191450, True) · '1.9k' ->
    (190000, True) · anything else -> None. The flag says the cents were
    given: a bare whole number also matches every amount inside that dollar,
    so '1254' finds $1,254.44."""
    m = _AMOUNT.match(str(tok or "").strip())
    if not m:
        return None
    raw = m.group(1).replace(",", "")
    try:
        value = float(raw) * (1000 if m.group(2) else 1)
    except ValueError:
        return None
    return int(round(value * 100)), bool(m.group(2) or "." in raw)


def _amount_hit(cents: Optional[int], want: Tuple[int, bool]) -> Optional[int]:
    """0 the amount to the cent · 1 the same whole dollars · None no."""
    if cents is None:
        return None
    a, (w, exact) = abs(int(cents)), want
    if a == w:
        return 0
    if not exact and a // 100 == w // 100:
        return 1
    return None


def _tokens_hit(toks: List[str], hay: str, cents: Optional[int],
                extra: Optional[Callable[[str], bool]] = None) -> bool:
    """Every word typed is somewhere: in the text, as the amount, or (extra) as
    a number or state the caller knows about. AND, like the explorer's box."""
    for t in toks:
        if t in hay:
            continue
        a = _amount(t)
        if a is not None and _amount_hit(cents, a) is not None:
            continue
        if extra is not None and extra(t):
            continue
        return False
    return True


def _day(iso: Optional[str], today: str) -> str:
    """'2026-12-03' -> '3 Dec' this year, '3 Dec 2025' otherwise."""
    try:
        d = date.fromisoformat(str(iso or "")[:10])
    except ValueError:
        return str(iso or "—")
    out = f"{d.day} {_MONTHS[d.month - 1][:3]}"
    return out if str(d.year) == today[:4] else f"{out} {d.year}"


def _month_words(ym: str) -> str:
    try:
        return f"{_MONTHS[int(ym[5:7]) - 1]} {ym[:4]}"
    except (ValueError, IndexError):
        return ym


def _clip(s: Optional[str], n: int) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _plural(n: int, one: str, many: Optional[str] = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _domain(e: str) -> str:
    e = (e or "").strip().lower()
    return e.split("@", 1)[1] if "@" in e else e


def _rail(source: Optional[str]) -> str:
    """money_tx.js railOf, word for word: the plain name of what a row came through."""
    s = str(source or "").lower()
    for pre, name in (("wise", "Wise"), ("upwork", "Upwork"), ("globaltize", "Globaltize platform"),
                      ("stripe", "Stripe"), ("paypal", "PayPal"), ("razorpay", "Razorpay")):
        if s.startswith(pre):
            return name
    if s in ("idfc", "bank"):
        return "Bank"
    if s == "card":
        return "Credit card"
    if s == "direct":
        return "Booked by hand"
    return str(source) if source else "Unknown"


def _category(bucket: Optional[str]) -> str:
    return _CATEGORY.get(bucket or "uncategorized", str(bucket))


def _href(section: str, pairs: List[Tuple[str, str]]) -> str:
    return f"#/{section}?" + urlencode(pairs, quote_via=quote)


# ── the cache: a read is reused only while the database has not moved ────────

_cache_lock = threading.Lock()
_cache: dict = {}


def _signature(db_path) -> tuple:
    """Where the database files stand: any commit moves the WAL, a checkpoint
    moves the file. An EMPTY WAL holds nothing, so it reads like no WAL —
    a reader opening the database creates one, and that must not count as a
    change, or the first two searches would both read the ledger."""
    p = Path(db_path or config.DB_PATH)
    sig = []
    for f in (p, Path(str(p) + "-wal")):
        try:
            st = f.stat()
            sig.append((st.st_mtime_ns, st.st_size) if st.st_size else None)
        except OSError:
            sig.append(None)
    return tuple(sig)


def _cached(name: str, db_path, today: str, load: Callable[[], object]):
    key = (name, str(db_path or config.DB_PATH), today)
    sig, now = _signature(db_path), time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and hit[0] == sig and now - hit[1] < CACHE_TTL_S:
            return hit[2]
    value = load()
    with _cache_lock:
        _cache[key] = (sig, now, value)
    return value


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _registry():
    try:
        from core import registry
        return registry.load()
    except Exception:                       # noqa: BLE001 — a broken registry costs names, not the search
        return None


def _has_table(conn, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name=? AND type IN ('table','view')", (name,)).fetchone())


def _display(reg, cid: Optional[str]) -> Optional[str]:
    if not cid:
        return None
    try:
        return (reg.canonical(cid) if reg is not None else None) or cid
    except Exception:                       # noqa: BLE001
        return cid


# ── clients ───────────────────────────────────────────────────────────────────

def _clients(reg, nq: str, toks: List[str]) -> dict:
    if reg is None:
        return {"id": "clients", "label": "Clients", "items": [], "total": None,
                "error": "the client registry (config/clients.yaml) could not be read"}
    found = []
    for c in reg.clients:
        if c.get("no_match"):               # a product or internal entry, never a client
            continue
        cid = c["id"]
        shown = _display(reg, cid) or c.get("name") or cid
        best = None                         # (score, how, the text that matched)
        for text, how in ([(c.get("name"), "name"), (shown, "name")]
                          + [(a, "alias") for a in c.get("aliases") or []]):
            t = _tier(norm(text or ""), nq, toks)
            if t is not None:
                score = t + (0.5 if how == "alias" else 0)   # the name beats an alias at the same tier
                if best is None or score < best[0]:
                    best = (score, how, text)
        if best is None:                    # the slug and the mail domains come last, and only
            for text, how in ([(cid.replace("-", " "), "id")]   # from the start of a word:
                              + [(_domain(e), "mail") for e in c.get("emails") or []]):
                t = _tier(norm(text), nq, toks)  # "her" is not "southernnevada…"
                if t is not None and t <= 2 and (best is None or 4 + t / 10 < best[0]):
                    best = (4 + t / 10, how, text)
        if best is None:
            continue
        bits = [_KINDS.get(reg.kind(cid) or "client", "Client")]
        if best[1] == "alias" and norm(best[2]) != norm(shown):
            bits.append(f"also known as {best[2]}")
        elif best[1] == "mail":
            bits.append(f"mail from {best[2]}")
        found_via = _FOUND.get(reg.found_via(cid) or "")
        if found_via:
            bits.append(found_via)
        found.append(((best[0], len(shown), shown.lower()), {
            "kind": "client", "title": shown, "sub": " · ".join(bits),
            "where": f"Clients › {shown}", "href": _href("clients", [("client", cid)])}))
    found.sort(key=lambda x: x[0])
    items = [x[1] for x in found]
    return {"id": "clients", "label": "Clients", "total": len(items), "items": items[:CAP["clients"]]}


# ── invoices ──────────────────────────────────────────────────────────────────

def _invoices(conn, reg, nq: str, toks: List[str], today: str) -> dict:
    from modules.finance import invoices as inv
    group = {"id": "invoices", "label": "Invoices", "items": [], "total": 0}
    if not _has_table(conn, "invoices"):
        group.update(total=None, error="the invoices rail has not run on this database")
        return group
    open_late = {it["id"]: it for it in inv.owed(conn, today).get("invoices", [])}
    rows = [dict(r) for r in conn.execute(
        "SELECT id, client_id, billed_to, customer_name, invoice_no, period_label, subject,"
        " issued_on, due_on, amount_minor, currency, state, closed_reason, closed_seen_on, paid_on"
        " FROM invoices WHERE state != ? ORDER BY issued_on DESC, id", (inv.FOREIGN,))]
    q_digits = re.sub(r"^(?:#|inv)[\s-]*", "", nq)
    amt = _amount(nq)
    found = []
    for r in rows:
        no = r.get("invoice_no") or ""
        tail = re.search(r"(\d+)$", no)
        state = r["state"]
        late = int((open_late.get(r["id"]) or {}).get("days_late") or 0)
        states = set()
        if state == inv.OPEN:
            states.add("open")
            if late > 0:
                states.add("late")
        elif state == inv.CLOSED:
            states.add({"paid": "paid", "invalidated": "cancelled"}.get(r.get("closed_reason") or "", "closed"))
        elif state == inv.UNKNOWN:
            states.add("unknown")
        cents = r.get("amount_minor")
        who = _display(reg, r.get("client_id")) or r.get("customer_name")

        def number_hit(t, tail=tail, no=no):
            t = re.sub(r"^(?:#|inv)[\s-]*", "", t)
            return bool(t.isdecimal() and tail and int(t) == int(tail.group(1))) \
                or (len(t) >= 4 and t in norm(no))

        def extra(t, number_hit=number_hit, states=states):
            return number_hit(t) or _STATE_WORDS.get(t) in states

        hay = norm(" ".join(x for x in (no, who or "", r.get("customer_name") or "", r.get("billed_to") or "",
                                        r.get("period_label") or "", r.get("subject") or "") if x))
        if not _tokens_hit(toks, hay, cents, extra):
            continue
        by_name = _tier(norm(who), nq, toks) if who else None
        if number_hit(q_digits) or norm(no) == nq:
            tier = 0
        elif amt is not None and _amount_hit(cents, amt) is not None:
            tier = _amount_hit(cents, amt)
        elif by_name is not None and by_name <= 2:
            tier = 1
        elif len(toks) == 1 and _STATE_WORDS.get(toks[0]):
            tier = 2
        else:
            tier = 3
        found.append(((tier, 0 if state == inv.OPEN else 1, -late, _neg_day(r["issued_on"])),
                      _invoice_item(r, who, late, today, reg)))
    found.sort(key=lambda x: x[0])
    items = [x[1] for x in found]
    group.update(total=len(items), items=items[:CAP["invoices"]])
    return group


def _neg_day(iso: Optional[str]) -> int:
    """newest first inside a tier, without sorting strings backwards"""
    try:
        return -date.fromisoformat(str(iso)[:10]).toordinal()
    except ValueError:
        return 0


def _invoice_item(r: dict, who: Optional[str], late: int, today: str, reg) -> dict:
    no = r.get("invoice_no") or "Invoice (no number)"
    state, reason = r["state"], r.get("closed_reason")
    bits = []
    if state == "open":
        bits.append(f"Open · {_plural(late, 'day')} late" if late > 0
                    else (f"Open · due {_day(r['due_on'], today)}" if r.get("due_on") else "Open"))
        bits.append(f"sent {_day(r['issued_on'], today)}")
    elif state == "closed" and reason == "paid":
        when = r.get("paid_on") or (r.get("closed_seen_on") if r.get("amount_minor") is not None else None)
        bits.append(f"Paid {_day(when, today)}" if when else "Paid (the day is not recorded)")
    elif state == "closed" and reason == "invalidated":
        bits.append("Cancelled")
    elif state == "closed":
        bits.append(f"Closed ({reason})" if reason else "Closed")
    else:
        bits.append("Not verified — Wise has not answered for this link yet")
    if r.get("period_label"):
        bits.append(f"period {r['period_label']}")
    if r.get("amount_minor") is None:
        bits.append("amount not known")      # Wise shows it only while the link is open
    cid = r.get("client_id")
    if state == "closed" and cid:
        href = _href("clients", [("client", cid), ("tab", "money")])
        where = f"Clients › {who or cid} › Money"
    else:
        href, where = "#/money?view=owed", "Money › Owed to you"
    item = {"kind": "invoice", "title": f"{no} · {who or 'no client matched'}",
            "sub": " · ".join(bits), "where": where, "href": href}
    if r.get("amount_minor") is not None:
        item["amount"] = round(int(r["amount_minor"]) / 100, 2)
        item["currency"] = (r.get("currency") or "USD").upper()
    if state == "open" and late > 0:
        item["tone"] = "late"
    return item


# ── transactions ──────────────────────────────────────────────────────────────

def _payee(r: dict) -> str:
    """money_tx.js payeeOf, minus the browser's vendor heuristics: the server's
    client first, then the plain counterparty a category implies."""
    b, rail = r["b"], r["rail"]
    if r.get("w"):
        return r["w"]
    if b in _MOVES:
        return "Your own accounts"
    if b == "payroll":
        return "The team"
    if b == "platform_fee" and rail not in ("Bank", "Credit card"):
        return rail
    if b == "tax":
        return "Upwork (withheld)" if rail == "Upwork" else "Taxes"
    if r.get("s") == "Card" and r.get("d"):
        return r["d"].split(",")[0].strip()[:40] or rail
    return rail


def prep_transactions(rows: list) -> list:
    """The ledger rows the way Money › Transactions shows them: whole cents,
    plain names, a sweep that names a salary shown without it, and PAYROLL AS
    ONE LINE PER MONTH (the month the money moved) — folded BEFORE anything is
    matched, so neither a name nor an amount can pick a salary back out."""
    out, payroll = [], {}
    for x in rows or []:
        b = x.get("b") or "uncategorized"
        dt = str(x.get("dt") or "")[:10]
        cents = int(round(float(x.get("u") or 0) * 100))
        rail = _rail(x.get("s"))
        if b == "payroll":
            g = payroll.get(dt[:7])
            if g is None:
                g = payroll[dt[:7]] = {"b": "payroll", "dt": "", "mo": dt[:7], "c": 0, "n": 0,
                                       "rails": [], "t": "", "agg": True}
                out.append(g)
            g["c"] += cents
            g["n"] += 1
            g["dt"] = max(g["dt"], dt)
            if rail not in g["rails"]:
                g["rails"].append(rail)
            continue
        d = str(x.get("d") or "")
        if b == "sweep" and _SWEEP_SALARY.search(d):
            d = _SWEEP_SHOWN
        elif b == "sweep" and _SWEEP_PAYMENT.search(d):
            d = _SWEEP_SHOWN_PAYMENT
        row = {"b": b, "dt": dt, "mo": dt[:7], "c": cents, "s": x.get("s") or "", "t": x.get("t") or "",
               "d": d, "rail": rail, "w": x.get("w"), "agg": False}
        row["who"] = _payee(row)
        out.append(row)
    for g in payroll.values():
        g["rail"] = " + ".join(g["rails"])
        g["s"] = ", ".join(g["rails"])
        g["d"] = f"Payroll for {_month_words(g['mo'])} — {_plural(g['n'], 'payment')} to the team"
        g["who"] = "The team"
        del g["rails"]
    for r in out:
        r["cat"] = _category(r["b"])
        r["hay"] = norm(" ".join((r["who"], r["d"], r["t"], r["rail"], r["cat"], r["s"])))
    return out


def tx_link(r: dict) -> str:
    """The Money › Transactions URL whose filters select exactly this row: its
    view, the one day it moved (by the day the money moved — the explorer's
    default basis), its amount as both bounds, and its client when the server
    named one. A payroll line opens that month's payroll."""
    if r.get("agg"):
        return _href("money", [("view", "tx"), ("what", "payroll"), ("when", "m:" + r["mo"])])
    amount = f"{abs(r['c']) / 100:.2f}"
    pairs = [("view", "tx"), ("what", _VIEW_OF.get(r["b"], "all")), ("when", "custom"),
             ("from", r["dt"]), ("to", r["dt"])]
    if r.get("w"):
        pairs.append(("client", r["w"]))
    pairs += [("min", amount), ("max", amount)]
    return _href("money", pairs)


_GENERIC_WHO = ("Your own accounts", "Taxes", "Upwork (withheld)")


def _tx_item(r: dict, today: str) -> dict:
    # a row the server named (a client) or a card vendor reads best by that
    # name; anything else ("Bank", "Your own accounts") by its own line
    named = bool(r.get("w")) or (r["who"] != r["rail"] and r["who"] not in _GENERIC_WHO)
    if r.get("agg"):
        title = f"Payroll for {_month_words(r['mo'])}"
        sub = (f"{_plural(r['n'], 'payment')} to the team, one line per month · via {r['rail']}"
               " · individual pay stays in Payroll")
    else:
        title = r["who"] if named else (_clip(r["d"], 70) or r["who"])
        sub = f"{_day(r['dt'], today)} · {r['cat']} via {r['rail']}"
        if named and r["d"]:
            sub += " · " + _clip(r["d"], 90)
    return {"kind": "transaction", "title": title, "sub": sub, "amount": r["c"] / 100, "signed": True,
            "where": "Money › Transactions", "href": tx_link(r)}


def _transactions(prepped: list, nq: str, toks: List[str], q: str, today: str) -> dict:
    whole = _amount(nq)
    found = []
    for r in prepped:
        if not _tokens_hit(toks, r["hay"], r["c"]):
            continue
        hit = _amount_hit(r["c"], whole) if whole is not None else None
        if hit is not None:
            tier = hit
        else:
            t = _tier(norm(r["who"]), nq, toks)
            tier = 1 + t / 10 if t is not None and t <= 2 else 3
        found.append(((tier, _neg_day(r["dt"])), r))
    found.sort(key=lambda x: x[0])
    items = [_tx_item(r, today) for _, r in found[:CAP["transactions"]]]
    group = {"id": "transactions", "label": "Transactions", "total": len(found), "items": items}
    if len(found) > len(items):
        if whole is not None:
            cents, exact = whole
            lo = f"{cents / 100:.2f}"
            hi = lo if exact else f"{cents // 100}.99"
            pairs = [("view", "tx"), ("what", "all"), ("when", "all"), ("min", lo), ("max", hi)]
            words = (f"every transaction of ${cents / 100:,.2f}" if exact
                     else f"every transaction from ${cents // 100:,}.00 to ${cents // 100:,}.99")
        else:
            pairs = [("view", "tx"), ("what", "all"), ("when", "all"), ("q", q)]
            words = f"every transaction matching “{q}”"
        group["more"] = {"kind": "more", "title": f"See {words}",
                         "sub": f"{len(found)} here — Money › Transactions, all time, with its own"
                                " totals and filters",
                         "where": "Money › Transactions", "href": _href("money", pairs)}
    return group


# ── people ────────────────────────────────────────────────────────────────────

def _people_rows(conn) -> list:
    """Everyone with an Ops time entry (the ClickUp archive is gone_at, never
    read) and the last work day they logged. No hours: Team counts hours per
    person by week, and a second window here would be a second definition."""
    if not _has_table(conn, "hours_entries"):
        return []
    day_sql = "COALESCE(work_day, date(start_ms/1000,'unixepoch','+330 minutes'))"
    return [dict(r) for r in conn.execute(
        f"SELECT user_id, MAX(user_name) AS name, MAX({day_sql}) AS last_day"
        " FROM hours_entries WHERE source='ops' AND gone_at IS NULL GROUP BY user_id")]


def _people(rows: list, nq: str, toks: List[str], today: str) -> dict:
    """Matched on the name Ops shows, then on the address's local part — which
    is never written out: a person row says who, not their mail."""
    found = []
    for r in rows:
        local = str(r.get("user_id") or "").split("@", 1)[0]
        name = r.get("name") or local or "someone with no name in Ops"
        t = _tier(norm(name), nq, toks)
        if t is None:
            t2 = _tier(norm(local.replace(".", " ")), nq, toks)
            t = None if t2 is None else 4 + t2 / 10
        if t is None:
            continue
        last = f" · last logged {_day(r['last_day'], today)}" if r.get("last_day") else ""
        found.append(((t, name.lower()), {
            "kind": "person", "title": name, "sub": f"Team · logs hours in Ops{last}",
            "where": "Team", "href": "#/team"}))
    found.sort(key=lambda x: x[0])
    items = [x[1] for x in found]
    return {"id": "people", "label": "People", "total": len(items), "items": items[:CAP["people"]]}


# ── knowledge ─────────────────────────────────────────────────────────────────

def _knowledge(conn, reg, q: str) -> dict:
    from modules.cockpit import data
    group = {"id": "knowledge", "label": "Knowledge", "items": [], "total": 0}
    if not _has_table(conn, "facts_fts"):
        group.update(total=None, error="the knowledge base is not on this database")
        return group
    hits = data._kb_search(conn, q, None)
    href = _href("knowledge", [("view", "ask"), ("q", q)])
    for f in hits[:CAP["knowledge"]]:
        owner = (_display(reg, f.get("client_id")) or _SCOPE.get(f.get("scope") or "")
                 or "no client yet")
        bits = [owner, f.get("category"), (f.get("confidence") or "").lower() or None]
        group["items"].append({
            "kind": "fact", "title": _clip(f.get("fact_text"), 150) or "(a fact with no text)",
            "sub": " · ".join(b for b in bits if b),
            "where": "Knowledge › Search facts", "href": href})
    group["total"] = len(hits)
    group["capped"] = len(hits) >= KB_LIMIT       # the index stops at 40: "40 or more"
    return group


# ── the reader ────────────────────────────────────────────────────────────────

def _money(db_path, today: str) -> dict:
    """The Money tab's own read (doctor first), kept while the files hold still."""
    from modules.cockpit import data

    def load():
        m = data.money_transactions(db_path)
        if m.get("blocked"):
            return {"blocked": True, "rows": []}
        return {"blocked": False, "rows": prep_transactions(m.get("rows") or [])}
    return _cached("money", db_path, today, load)


def _gated() -> dict:
    return {"id": "money", "label": "Money", "blocked": True, "total": None, "items": [{
        "kind": "gate", "title": "Money is gated — the finance doctor is RED",
        "sub": "No invoice or transaction is searched or shown until every check is green."
               " Money says what clears it.",
        "where": "Money", "href": "#/money"}]}


def _safe(group_id: str, label: str, fn: Callable[[], dict]) -> dict:
    try:
        return fn()
    except Exception as exc:                # noqa: BLE001 — one group failing must not blank the rest
        return {"id": group_id, "label": label, "items": [], "total": None,
                "error": f"could not be searched ({exc.__class__.__name__}: {_clip(str(exc), 120)})"}


def search(db_path: Optional[Path] = None, *, q: Optional[str] = None,
           _today: Optional[str] = None) -> dict:
    """GET /api/search?q=<text> — clients, invoices, transactions, people and
    cited facts matching `q`, each group ranked (exact, then starts-with, then
    the rest) and capped, each item saying what it is (`title`, `sub`) and
    where it goes (`where`, `href`). `_today` is a TEST clock (underscored:
    server.QUERY_PARAMS never forwards it). An empty `q` warms the ledger
    cache and answers nothing."""
    from modules.cockpit import data

    t0 = time.perf_counter()
    today = (_today or data._ist_today())[:10]
    query = _clean(q)
    out = {"q": query, "as_of": today, "groups": []}
    if not query:
        try:
            _money(db_path, today)
        except Exception:                   # noqa: BLE001 — warming is best effort
            pass
        out["warmed"] = True
        out["took_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return out
    nq = norm(query)
    toks = _tokens(nq)
    if len(nq) < MIN_LEN or not toks:
        out["short"] = True
        out["took_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return out

    reg = _registry()
    groups = [_safe("clients", "Clients", lambda: _clients(reg, nq, toks))]
    money = _safe("money", "Money", lambda: _money(db_path, today))
    conn = data._ro(db_path)
    try:
        if money.get("error"):
            groups.append(money)
        elif money.get("blocked"):
            out["doctor"] = "RED"
            groups.append(_gated())
        else:
            out["doctor"] = "GREEN"
            groups.append(_safe("invoices", "Invoices", lambda: _invoices(conn, reg, nq, toks, today)))
            groups.append(_safe("transactions", "Transactions",
                                lambda: _transactions(money["rows"], nq, toks, query, today)))
        groups.append(_safe("people", "People", lambda: _people(
            _cached("people", db_path, today, lambda: _people_rows(conn)), nq, toks, today)))
        if len(nq) >= KB_MIN_LEN:
            groups.append(_safe("knowledge", "Knowledge", lambda: _knowledge(conn, reg, query)))
    finally:
        conn.close()
    out["groups"] = [g for g in groups if g.get("items") or g.get("error")]
    out["took_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return out
