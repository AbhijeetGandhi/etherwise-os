"""Invoices he has SENT, and whether each is still unpaid — "Owed to you"
(2026-12-04). Run by bin/finance-invoices; schema in migration 051 (STAGED).

Why this exists
---------------
The ledger only records money that ARRIVED. An invoice that went out and was
never paid is invisible to every page, so "who owes us what" lived in his head
and a register he keeps by hand. Abhijeet invoices by EMAIL with a Wise
payment-request link, and on 4 Dec 2026 gave the system permission to read all
of his mail. Measured that day:

  * contact@ (Gmail API): Hermon / Consulting Systems B.V. — "Invoice for the
    period nov 9 - nov 22", one https://wise.com/pay/r/<id> link each.
  * inbox 02 (IMAP): Horizons ABA and Adelye — "Invoice for the period
    11/16 - 11/29 & previous pending invoice". The FIRST link in an email is
    that email's new invoice; later links are reminders of earlier ones
    ("here's the link to previous pending invoice ..."), and a reply quotes
    them all again.
  * inbox 01 sent none in 160 days (it is read anyway; it costs one search).

So one row per PAY LINK. The link is the invoice; every email that carried it
is kept in `invoice_mails`, and the issue date is the earliest of those.

Where the state comes from
--------------------------
A plain GET of the pay link (no login) says whether it is still asking:

    open:    <meta property="og:title" content="Etherwise is invoicing 1914 USD">
    closed:  <meta property="og:title" content="Paying with Wise">

and the page's own data (Next.js __NEXT_DATA__) says WHY it closed —
'payment-request.status.paid', or 'payment-request.status.invalidated' when he
cancelled it (measured on the 29 Jul link he replaced with a corrected one,
and on CCOH's $500 audit-fee link). A cancelled link is not a paid invoice:
only a paid close is ever matched to a ledger receipt. While open the same
data carries the invoice number (INV-2627-092), who it is made out to, and
Wise's own issue and due dates; all are kept.

"PAYING WITH WISE" IS NOT PROOF OF A CLOSE (measured on the first dry run,
2026-12-04): after ~20 reads Wise answered with a rate-limit error page that
carries the very same og:title — and this morning's open $1,254.44 Horizons
invoice read as closed. So a link is only ever CLOSED on an explicit status
code this module knows (CLOSED_STATUSES); a rate-limit stops the run's reads
(the rest wait for the next run); any other code, or a closed-looking page with
no code, is 'unknown' and loud, and the link keeps its last known state.

The amount is only visible while the link is open, so it is captured on every
read while open and kept after the link closes. An invoice first seen already
closed has no amount and is matched only on its invoice number, never on a
guess.

What it never does
------------------
It reads: mail (Gmail API list + get on contact@; IMAP Sent folder opened
readonly with BODY.PEEK on the personal inboxes) and pay-link pages (GET,
https://wise.com/pay/r/... only — `fetch_pay_page` refuses any other method,
host or path before it opens a socket, and refuses a redirect off that path).
It writes only its own two tables. It never touches `transactions`: the ledger
match READS receipts and records which one paid the invoice.

Layout: pure parsers (links, quotes, periods, the pay page) and mail
normalisation; the transports (injectable); the tables; the readers. `run`
keeps network I/O outside every database transaction.
"""
from __future__ import annotations

import base64
import html as _html
import json
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from email import message_from_bytes, policy
from email.header import decode_header, make_header
from email.utils import getaddresses
from typing import Callable, Iterable, Optional

from core import config, db
from modules.finance import money
from modules.jarvis import imap_rail
from modules.knowledge import email_poll as ep

PROVIDER = "wise"
MIGRATION = "051_invoices"
# Staged, not released — see the head of the migration for why. Released, it
# moves to core/migrations/ and `migration_sql` follows it there.
STAGED_MIGRATION = db.MIGRATIONS_DIR / "staged" / f"{MIGRATION}.sql"
IST = config.TZ

# ── tunables ─────────────────────────────────────────────────────────────────
# Proposed for core/config.py (not agent-writable); read from there once they
# exist, these defaults until then.
#
# Payment terms in days, per registry client id. Wise's own due date on the
# 17 Nov Horizons invoice was issue + 7, the default here.
TERMS_DAYS: dict = dict(getattr(config, "INVOICE_TERMS_DAYS", {}))
DEFAULT_TERMS_DAYS: int = getattr(config, "INVOICE_DEFAULT_TERMS_DAYS", 7)
# The Wise profile names whose links are OUR invoices ("<name> is invoicing").
# A link asking money for anyone else is 'foreign': reported, never owed.
REQUESTER_NAMES: tuple = tuple(getattr(config, "INVOICE_REQUESTER_NAMES", ("Etherwise",)))
# Personal inboxes read over IMAP for sent invoices (contact@ is always read
# through the Gmail API). Default: the same inboxes the Jarvis IMAP rail reads.
IMAP_INBOXES: tuple = tuple(getattr(config, "INVOICE_MAIL_IMAP_INBOXES",
                                    config.JARVIS_IMAP_INBOXES))
FIRST_RUN_DAYS: int = getattr(config, "INVOICE_FIRST_RUN_DAYS", 120)
SCAN_DAYS: int = getattr(config, "INVOICE_SCAN_DAYS", 30)
# Be gentle with Wise: one GET per link per run, this many seconds apart.
# Measured 2026-12-04: at ~2 s apart Wise rate-limited the 21st read.
LINK_DELAY_SECONDS = getattr(config, "INVOICE_LINK_DELAY_SECONDS", 4)
LINK_TIMEOUT_SECONDS: int = getattr(config, "INVOICE_LINK_TIMEOUT_SECONDS", 20)
# A receipt pays an invoice when it is the same amount or within this percent
# (a string: it is money, and money is never a binary fraction here).
MATCH_TOLERANCE_PCT: str = getattr(config, "INVOICE_MATCH_TOLERANCE_PCT", "1")
# A link Wise says was PAID, with a known amount, and no receipt in the ledger
# this many days after it was first seen closed: the ledger is missing money.
PAID_NOT_IN_LEDGER_DAYS: int = getattr(config, "INVOICE_PAID_NOT_IN_LEDGER_DAYS", 5)
# Our own domain: an address on it is never a client recipient.
OWN_DOMAINS: tuple = tuple(getattr(config, "INVOICE_OWN_DOMAINS", ("etherwise.io",)))

MAX_MAILS = 500                      # per mailbox per run
MAX_PAGE_BYTES = 2_000_000           # an open page is ~76 KB, a closed one ~8 KB
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15"
              " (KHTML, like Gecko) Version/17.0 Safari/605.1.15")
PAY_HOST, PAY_PATH = "wise.com", "/pay/r/"

# Aging by days PAST DUE; the bucket names are what a page shows.
AGING = ((0, "not due"), (30, "1-30"), (60, "31-60"), (90, "61-90"))
AGING_LAST = "90+"

# open | closed | unknown (not read yet, or unreadable) | foreign
OPEN, CLOSED, UNKNOWN, FOREIGN = "open", "closed", "unknown", "foreign"


# ══════════════════════════════════════════════════════════════════════════════
# pure parsers
# ══════════════════════════════════════════════════════════════════════════════

# Link ids measured on 27 real links: 15 characters of [A-Za-z0-9_-], a few
# starting with '_' or holding '-' (shaped like "_aB3dE5gH7jK9mN" or
# "Qr_S3T-0uVwX9y4"). The bound is wider on purpose. A real id is never
# written into code or tests: whoever holds one can open that invoice.
PAY_LINK = re.compile(r"(?:https?://)?(?:www\.)?wise\.com/pay/r/(?P<id>[A-Za-z0-9_-]{6,64})", re.I)


def link_url(link_id: str) -> str:
    return f"https://{PAY_HOST}{PAY_PATH}{link_id}"


def invoice_id(link_id: str) -> str:
    return f"{PROVIDER}:{link_id}"


def link_id_of(invoice_key: str) -> str:
    return invoice_key.split(":", 1)[1]


def _occurrences(text: str) -> list:
    return [(m.group("id"), m.start(), m.end()) for m in PAY_LINK.finditer(text or "")]


def links_in(text: str) -> list:
    """Every pay-link id in `text`, in order of first appearance, once each.
    Gmail's plain text writes a hyperlink as `url <url>`, so the same id
    routinely appears twice in a row; it is still one link."""
    out, seen = [], set()
    for lid, _, _ in _occurrences(text):
        if lid not in seen:
            seen.add(lid)
            out.append(lid)
    return out


_QUOTED = re.compile(r"^\s*>")
_FORWARDED = re.compile(r"^\s*-{3,}\s*Forwarded message\s*-{3,}", re.I)


def split_quoted(text: str) -> tuple:
    """(his own words, the quoted part). Gmail quotes with '>' on every line;
    a forwarded message has no '>' and starts at its marker line. A link only
    in the quoted part is the client's mail or an old email of his under a
    "thanks" — not a new invoice and not a chase."""
    own, quoted, forwarded = [], [], False
    for line in (text or "").splitlines():
        if not forwarded and _FORWARDED.match(line):
            forwarded = True
        (quoted if forwarded or _QUOTED.match(line) else own).append(line)
    return "\n".join(own), "\n".join(quoted)


_MON = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
        r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_ORD = r"(?:st|nd|rd|th)?"
_DATE = (rf"(?:\d{{1,2}}\s*[/.]\s*\d{{1,2}}"            # 11/16, 10.18
         rf"|{_MON}\.?\s+\d{{1,2}}{_ORD}"                # nov 9
         rf"|\d{{1,2}}{_ORD}\s+{_MON}\b\.?)")            # 24 Aug
PERIOD = re.compile(rf"(?<![\w/.,$])(?P<a>{_DATE})\s*(?:-|–|—|\bto\b|\btill\b|\buntil\b|\bthrough\b)"
                    rf"\s*(?P<b>{_DATE})(?![\w/])", re.I)
FISCAL_YEAR = re.compile(r"\bFY\s*'?(\d{2}(?:\d{2})?)\s*[-–/]\s*(\d{2}(?:\d{2})?)\b", re.I)


def _date_token(tok: str) -> str:
    t = re.sub(r"\s+", " ", tok or "").strip()
    m = re.fullmatch(r"(\d{1,2})\s*[/.]\s*(\d{1,2})", t)
    if m:
        return f"{int(m.group(1))}/{int(m.group(2))}"
    m = re.fullmatch(rf"({_MON})\.?\s+(\d{{1,2}}){_ORD}", t, re.I)
    if m:
        return f"{m.group(1)[:3].title()} {int(m.group(2))}"
    m = re.fullmatch(rf"(\d{{1,2}}){_ORD}\s+({_MON})\.?", t, re.I)
    if m:
        return f"{int(m.group(1))} {m.group(2)[:3].title()}"
    return t


def period_label(text: str, *, last: bool = False) -> Optional[str]:
    """The billing period a subject or sentence names, normalised:
    'Invoice for the period nov 9 - nov 22' -> 'Nov 9 - Nov 22',
    '... 11/16- 11/29 nov' -> '11/16 - 11/29', 'Invoice for FY 26-27' ->
    'FY 26-27', '(24 Aug to 20 Sep)' -> '24 Aug - 20 Sep'. `last` takes the
    one nearest the end (the words just before a link); a subject takes its
    first. None when it names none — never a guess at one."""
    hits = list(PERIOD.finditer(text or ""))
    if hits:
        m = hits[-1] if last else hits[0]
        return f"{_date_token(m.group('a'))} - {_date_token(m.group('b'))}"
    fy = list(FISCAL_YEAR.finditer(text or ""))
    if fy:
        m = fy[-1] if last else fy[0]
        return f"FY {m.group(1)}-{m.group(2)}"
    return None


INVOICE_NO = re.compile(r"\bINV-\d{4}-\d{2,4}\b", re.I)


def invoice_numbers(names: Iterable[str]) -> list:
    """INV-2627-084 from attachment names like 'INV-2627-084.pdf' (contact@
    attaches the PDF), once each, upper-cased."""
    out = []
    for n in names or ():
        for m in INVOICE_NO.findall(n or ""):
            if m.upper() not in out:
                out.append(m.upper())
    return out


# ── the pay page ─────────────────────────────────────────────────────────────

_META = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR = re.compile(r"""([a-zA-Z_:.-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
OPEN_TITLE = re.compile(r"^(?P<who>.+?)\s+is\s+invoicing\s+(?P<amt>\d[\d,]*(?:\.\d+)?)\s*(?P<cur>[A-Z]{3})$")
CLOSED_TITLE = re.compile(r"^Paying with Wise$", re.I)
_NEXT_DATA = re.compile(r"<script\b[^>]*\bid=[\"']__NEXT_DATA__[\"'][^>]*>(.*?)</script>", re.I | re.S)
_STATUS_PREFIX = "payment-request.status."
# The status codes that CLOSE a link, measured 2026-12-04 — and only these.
# A code this list does not hold ('expired'?) leaves the link 'unknown' and
# loud until someone decides what it means for the money.
CLOSED_STATUSES = ("paid", "invalidated")
RATE_LIMITED = re.compile(r"too[-_ ]?many[-_ ]?requests|rate[-_ ]?limit|throttl", re.I)


def og_title(page: str) -> Optional[str]:
    for tag in _META.findall(page or ""):
        attrs = {m.group(1).lower(): (m.group(2) if m.group(2) is not None else m.group(3))
                 for m in _ATTR.finditer(tag)}
        if (attrs.get("property") or attrs.get("name") or "").lower() == "og:title":
            return _html.unescape(attrs.get("content") or "").strip()
    return None


def _page_data(page: str) -> dict:
    """pageProps.data from the page's __NEXT_DATA__, numbers as Decimal (never
    a binary fraction), or {} when the page carries none."""
    m = _NEXT_DATA.search(page or "")
    if not m:
        return {}
    try:
        doc = json.loads(m.group(1), parse_float=Decimal)
    except ValueError:
        return {}
    data = ((doc.get("props") or {}).get("pageProps") or {}).get("data") if isinstance(doc, dict) else None
    return data if isinstance(data, dict) else {}


def _to_minor(value) -> Optional[int]:
    """'1,254.44' / Decimal / int -> minor units; None when it is not a number."""
    if value is None or isinstance(value, bool):
        return None
    try:
        d = value if isinstance(value, (Decimal, int)) else Decimal(str(value).replace(",", "").strip())
        return money.to_minor(d)
    except (InvalidOperation, TypeError, ValueError):
        return None


def _ymd(v) -> Optional[str]:
    s = str(v or "").strip()
    return s[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", s) else None


def _norm_name(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip().lower()


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def parse_pay_page(page: str, *, ours: Iterable[str] = None) -> dict:
    """What one pay-link page says, as
    {state, closed_reason, requester, amount_minor, currency, invoice_no,
     customer_name, wise_issued_on, wise_due_on, notes}.

    state: 'open' (asking for money), 'closed' (not asking, and the page says
    why with a code in CLOSED_STATUSES: closed_reason 'paid' | 'invalidated'),
    'foreign' (open, but someone else's request), 'unknown' (anything else —
    a rate-limit page, a code not met before, a closed-looking page with no
    code, or a title and data that contradict each other). `rate_limited` is
    True when Wise refused the read for asking too often."""
    ours_n = {_norm_name(n) for n in (ours if ours is not None else REQUESTER_NAMES)}
    out = {"state": UNKNOWN, "closed_reason": None, "requester": None, "amount_minor": None,
           "currency": None, "invoice_no": None, "customer_name": None,
           "wise_issued_on": None, "wise_due_on": None, "rate_limited": False, "notes": []}
    title = og_title(page)
    data = _page_data(page)
    details = _dict(_dict(data.get("response")).get("requestDetails"))
    errors = _dict(_dict(data.get("error")).get("data")).get("errors") or []
    code = next((str(e.get("code")) for e in errors if isinstance(e, dict) and e.get("code")), None)
    status = code[len(_STATUS_PREFIX):] if code and code.startswith(_STATUS_PREFIX) else None

    mo = OPEN_TITLE.match(title or "")
    if code and RATE_LIMITED.search(code):
        out["rate_limited"] = True
        out["notes"].append(f"Wise refused the read ({code}): asked too often")
    elif mo:
        out.update(state=OPEN, requester=mo.group("who").strip(),
                   amount_minor=_to_minor(mo.group("amt")), currency=mo.group("cur"))
        if code:
            out["notes"].append(f"title says open but the page data says {code}")
            out["state"] = UNKNOWN
    elif code:
        if status in CLOSED_STATUSES:
            out.update(state=CLOSED, closed_reason=status)
            if title is None or not CLOSED_TITLE.match(title):
                out["notes"].append(f"og:title not recognised ({title!r}); closed on the page's code")
        else:
            out["notes"].append(f"Wise says {code!r}, which this rail has not met — state not changed")
    elif details.get("amount"):
        out["state"] = OPEN                        # no recognisable title; the data is asking
        out["notes"].append(f"og:title not recognised ({title!r}); state from the page data")
    elif title is not None and CLOSED_TITLE.match(title):
        out["notes"].append("a closed-looking page with no reason given (an error page looks the"
                            " same) — state not changed")
    else:
        out["notes"].append(f"neither an open nor a closed page (og:title {title!r})")

    if out["state"] == CLOSED and details.get("amount"):
        out["notes"].append("closed by its code but the page data still carries the request")
        out["state"], out["closed_reason"] = UNKNOWN, None

    if details:
        amt = _dict(details.get("amount"))
        j_minor, j_cur = _to_minor(amt.get("value")), (amt.get("currency") or None)
        if out["state"] == OPEN and out["amount_minor"] is None:
            out["amount_minor"], out["currency"] = j_minor, j_cur
        elif j_minor is not None and (j_minor != out["amount_minor"] or (j_cur and j_cur != out["currency"])):
            out["notes"].append(f"page data amount {j_minor} {j_cur} differs from the title's;"
                                " the title is kept")
        inv = _dict(details.get("invoiceDetails"))
        no = str(inv.get("invoiceNumber") or details.get("reference") or "").strip()
        out["invoice_no"] = no[:40] or None
        out["customer_name"] = str(inv.get("customerName") or "").strip() or None
        out["wise_issued_on"] = _ymd(inv.get("issueDate"))
        out["wise_due_on"] = _ymd(details.get("dueAt"))
        who = str(_dict(details.get("requester")).get("fullName") or "").strip()
        if who and not out["requester"]:
            out["requester"] = who

    if out["state"] == OPEN and out["requester"] and _norm_name(out["requester"]) not in ours_n:
        out["state"] = FOREIGN
    if out["state"] == OPEN and out["amount_minor"] is None:
        out["notes"].append("open, but no amount could be read")
        out["state"] = UNKNOWN
    return out


# ══════════════════════════════════════════════════════════════════════════════
# mail -> a normalised dict (pure over the message it is handed)
# ══════════════════════════════════════════════════════════════════════════════

def mailbox_label(inbox: str) -> str:
    """'contact@' for the agency inbox; 'inbox02' for a personal Gmail whose
    name ends in 02."""
    a = (inbox or "").strip().lower()
    if a == ep.CONTACT_INBOX:
        return "contact@"
    m = re.match(r"^[^@]*?(\d+)@gmail\.com$", a)
    return f"inbox{m.group(1)}" if m else a


def own_addresses() -> set:
    return {a.lower() for a in (ep.CONTACT_INBOX, *config.JARVIS_IMAP_INBOXES, *IMAP_INBOXES)}


def _is_ours(addr: str, own: set) -> bool:
    a = (addr or "").lower()
    return a in own or any(a.endswith("@" + d) for d in OWN_DOMAINS)


def _header_str(v) -> str:
    if v is None:
        return ""
    try:
        return str(make_header(decode_header(str(v))))
    except Exception:                                    # noqa: BLE001 — a malformed header
        return str(v)


def recipients(to: str, cc: str = "", *, own: Optional[set] = None) -> list:
    """To + Cc addresses, lower-cased, in order, once each, without ours."""
    own = own_addresses() if own is None else own
    out = []
    for _, addr in getaddresses([to or "", cc or ""]):
        a = (addr or "").strip().lower()
        if a and "@" in a and not _is_ours(a, own) and a not in out:
            out.append(a)
    return out


def _times(dt: Optional[datetime]) -> tuple:
    """(UTC 'YYYY-MM-DD HH:MM:SS', IST 'YYYY-MM-DD'). One format for sent_at,
    so two mails always compare correctly as strings."""
    if dt is None:
        return None, None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            dt.astimezone(IST).strftime("%Y-%m-%d"))


def html_to_text(page: str) -> str:
    """HTML -> text that keeps link targets ('text url' — an <a> whose text is
    'link' still yields the pay link) and marks quoted blocks with '>' like
    Gmail's plain part. The target is written bare, never as '<url>', which
    the tag stripping below would take for a tag and delete."""
    t = re.sub(r"(?is)<(style|script|head)\b[^>]*>.*?</\1>", " ", page or "")
    t = re.sub(r"""(?is)<a\b[^>]*?href\s*=\s*["']([^"']+)["'][^>]*>(.*?)</a>""", r"\2 \1 ", t)
    t = re.sub(r"(?i)<blockquote\b[^>]*>", "\n\x01\n", t)
    t = re.sub(r"(?i)</blockquote\s*>", "\n\x02\n", t)
    t = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h\d)\s*>", "\n", t)
    t = _html.unescape(re.sub(r"(?s)<[^>]+>", " ", t))
    out, depth = [], 0
    for line in t.splitlines():
        if line.strip() == "\x01":
            depth += 1
            continue
        if line.strip() == "\x02":
            depth = max(0, depth - 1)
            continue
        line = re.sub(r"[ \t ]+", " ", line).strip()
        out.append(("> " * depth + line) if depth else line)
    return "\n".join(out)


def _text_of(plains: list, htmls: list) -> str:
    text = "\n".join(p for p in plains if p and p.strip())
    return text if text.strip() else html_to_text("\n".join(htmls))


def mail_from_bytes(raw: bytes, *, inbox: str, provider_id: str) -> Optional[dict]:
    """An RFC 822 message (IMAP BODY.PEEK[]) -> the normalised mail dict, or
    None when it carries no usable Date."""
    msg = message_from_bytes(raw or b"", policy=policy.default)
    plains, htmls, atts = [], [], []
    for part in msg.walk():
        if part.is_multipart():
            continue
        name = part.get_filename()
        if name:
            atts.append(_header_str(name))
            continue
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html") or part.get_content_disposition() == "attachment":
            continue
        try:
            content = part.get_content()
        except (LookupError, ValueError, AssertionError):
            payload = part.get_payload(decode=True) or b""
            content = payload.decode(part.get_content_charset() or "utf-8", "replace")
        (plains if ctype == "text/plain" else htmls).append(content)
    sent_at, sent_on = _times(imap_rail._parse_date(_header_str(msg.get("Date"))))
    if not sent_on:
        return None
    msgid = imap_rail._strip_msgid(_header_str(msg.get("Message-ID")))
    label = mailbox_label(inbox)
    return {"mailbox": label, "inbox": inbox, "msg_id": msgid or f"{label}:{provider_id}",
            "sent_at": sent_at, "sent_on": sent_on, "subject": _header_str(msg.get("Subject")),
            "to": _header_str(msg.get("To")), "cc": _header_str(msg.get("Cc")),
            "text": _text_of(plains, htmls), "attachments": atts,
            "permalink": imap_rail.permalink(inbox, msgid)}


def _b64(data: str) -> str:
    return base64.urlsafe_b64decode((data or "") + "===").decode("utf-8", "replace")


def _gmail_walk(payload: dict, plains: list, htmls: list, atts: list) -> None:
    mime = payload.get("mimeType") or ""
    body = payload.get("body") or {}
    if payload.get("filename"):
        atts.append(payload["filename"])
    elif mime == "text/plain" and body.get("data"):
        plains.append(_b64(body["data"]))
    elif mime == "text/html" and body.get("data"):
        htmls.append(_b64(body["data"]))
    for part in payload.get("parts") or []:
        _gmail_walk(part, plains, htmls, atts)


def mail_from_gmail(msg: dict, *, inbox: str = None) -> Optional[dict]:
    """A Gmail API message (format=full) -> the normalised mail dict."""
    inbox = inbox or ep.CONTACT_INBOX
    payload = msg.get("payload") or {}
    head = {}
    for h in payload.get("headers") or []:
        head.setdefault((h.get("name") or "").lower(), h.get("value") or "")
    when = None
    if msg.get("internalDate"):
        try:
            when = datetime.fromtimestamp(int(msg["internalDate"]) / 1000, timezone.utc)
        except (TypeError, ValueError):
            when = None
    if when is None:
        when = imap_rail._parse_date(head.get("date", ""))
    sent_at, sent_on = _times(when)
    if not sent_on:
        return None
    plains, htmls, atts = [], [], []
    _gmail_walk(payload, plains, htmls, atts)
    msgid = imap_rail._strip_msgid(_header_str(head.get("message-id")))
    label = mailbox_label(inbox)
    link = (imap_rail.permalink(inbox, msgid) if msgid
            else f"https://mail.google.com/mail/u/0/#all/{msg.get('id')}")
    return {"mailbox": label, "inbox": inbox, "msg_id": msgid or f"{label}:{msg.get('id')}",
            "sent_at": sent_at, "sent_on": sent_on, "subject": _header_str(head.get("subject")),
            "to": _header_str(head.get("to")), "cc": _header_str(head.get("cc")),
            "text": _text_of(plains, htmls), "attachments": atts, "permalink": link}


def _linked(text: str, quoted: int) -> list:
    """[(link id, the words since the previous link, quoted)] for each link's
    first occurrence. The words run from the end of the previous OCCURRENCE (a
    `<url>` duplicate included), so 'period 6/15 - 6/28:' between two links
    belongs to the second."""
    out, seen, prev = [], set(), 0
    for lid, s, e in _occurrences(text):
        ctx, prev = text[prev:s], e
        if lid in seen:
            continue
        seen.add(lid)
        out.append((lid, ctx, quoted))
    return out


def mentions_in(mail: dict) -> list:
    """Each pay link in one email, as {link_id, own, first_in_mail,
    period_label, invoice_no}. The first of HIS links is the email's new
    invoice (period from the subject, else the words just before it); later
    ones are reminders (period from the words just before each); links only in
    quoted text are own=0. A single INV-... attachment belongs to the new one."""
    own_text, quoted_text = split_quoted(mail.get("text") or "")
    subject_period = period_label(mail.get("subject") or "")
    numbers = invoice_numbers(mail.get("attachments") or ())
    out, seen = [], set()
    for lid, ctx, quoted in _linked(own_text, 0) + _linked(quoted_text, 1):
        if lid in seen:
            continue
        first = not quoted and not out
        seen.add(lid)
        out.append({"link_id": lid, "own": 0 if quoted else 1, "first_in_mail": 1 if first else 0,
                    "period_label": (subject_period if first else None) or period_label(ctx, last=True),
                    "invoice_no": numbers[0] if first and len(numbers) == 1 else None})
    return out


# ══════════════════════════════════════════════════════════════════════════════
# transports — the only code here that leaves the machine
# ══════════════════════════════════════════════════════════════════════════════

class PayLinkReadError(Exception):
    """A pay-link page could not be read, or a read was refused."""


class MailboxSkip(Exception):
    """A mailbox cannot be read for an expected reason (no app password)."""


def _allowed(url: str) -> bool:
    p = urllib.parse.urlsplit(url or "")
    return (p.scheme == "https" and (p.hostname or "").lower() == PAY_HOST
            and p.path.startswith(PAY_PATH) and not p.username and not p.password)


class _StayOnPayLinks(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only within https://wise.com/pay/r/; anything else is
    refused rather than fetched (the read-only promise is about WHERE, too)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _allowed(newurl):
            raise PayLinkReadError(f"refused a redirect ({code}) off the pay-link path")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_pay_page(url: str, *, method: str = "GET", timeout: int = None, _open=None) -> str:
    """The HTML of one pay-link page. READ-ONLY BY CONSTRUCTION: anything but a
    GET of https://wise.com/pay/r/<id> is refused before a socket is opened
    (the same law as modules/hours/client.py). No retry: one request per link
    per run; a failure is recorded and the next run asks again."""
    if method != "GET":
        raise PayLinkReadError(f"the invoices rail is read-only: refused {method} {url}")
    if not _allowed(url):
        raise PayLinkReadError(f"refused: only https://{PAY_HOST}{PAY_PATH}<id> is ever read ({url})")
    req = urllib.request.Request(url, method="GET", headers={
        "User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9"})
    opener = _open or urllib.request.build_opener(_StayOnPayLinks).open
    try:
        with opener(req, timeout=timeout or LINK_TIMEOUT_SECONDS) as r:
            body = r.read(MAX_PAGE_BYTES + 1)
    except PayLinkReadError:
        raise
    except urllib.error.HTTPError as exc:
        raise PayLinkReadError(f"GET {url} -> HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise PayLinkReadError(f"GET {url} failed: {exc}") from exc
    if len(body) > MAX_PAGE_BYTES:
        raise PayLinkReadError(f"GET {url}: page larger than {MAX_PAGE_BYTES} bytes")
    return body.decode("utf-8", "replace")


def api_queries(days: int) -> tuple:
    """Gmail search for contact@ — verified 2026-12-04 (7 mails with a link in
    160 days; the subject query finds the invoices sent with only a PDF)."""
    return (f'in:sent "wise.com/pay/r" newer_than:{int(days)}d',
            f"in:sent subject:invoice newer_than:{int(days)}d")


def imap_queries(days: int) -> tuple:
    """The same, as Gmail's X-GM-RAW inside the Sent folder — verified
    2026-12-04 on inbox 02 (26 mails with a link in 160 days)."""
    return (f"wise.com/pay/r newer_than:{int(days)}d", f"subject:invoice newer_than:{int(days)}d")


def gmail_sent_mail(days: int, *, _token=None, _list=None, _get=None,
                    max_items: int = MAX_MAILS) -> list:
    """contact@'s sent invoice mail through the Gmail API (read-only: list +
    get). Every call injectable."""
    _token, _list, _get = _token or ep.access_token, _list or ep._list, _get or ep._get
    tok = _token()
    ids = []
    for q in api_queries(days):
        page_token, pages = None, 0
        while pages < ep.PAGE_CAP:
            pages += 1
            page = _list(tok, q, page_token)
            for ref in page.get("messages") or []:
                if ref.get("id") and ref["id"] not in ids:
                    ids.append(ref["id"])
            page_token = page.get("nextPageToken")
            if not page_token:
                break
    out = []
    for mid in ids[:max_items]:
        m = mail_from_gmail(_get(tok, mid))
        if m:
            out.append(m)
    return out


def _imap_quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def sent_folder(client) -> str:
    """The mailbox flagged \\Sent (RFC 6154), quoted for SELECT; Gmail's English
    name when the server lists none."""
    try:
        typ, data = client.list()
    except Exception:                                    # noqa: BLE001
        typ, data = "NO", []
    for raw in data or []:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw or "")
        m = re.match(r'^\((?P<flags>[^)]*)\)\s+(?:"[^"]*"|NIL)\s+(?P<name>.+)$', line.strip())
        if m and "\\sent" in m.group("flags").lower():
            name = m.group("name").strip()
            return name if name.startswith('"') else _imap_quote(name)
    return '"[Gmail]/Sent Mail"'


def imap_sent_mail(inbox: str, days: int, *, conn_factory=None, pw_fn=None, host: str = None,
                   max_items: int = MAX_MAILS) -> list:
    """One personal inbox's sent invoice mail over IMAP. READ-ONLY BY
    CONSTRUCTION, like imap_rail: the Sent folder is selected readonly, and
    only LIST, UID SEARCH and UID FETCH BODY.PEEK[] are issued."""
    pw = (pw_fn or imap_rail.app_password)(inbox)
    if not pw:
        raise MailboxSkip(f"no app password for {mailbox_label(inbox)}")
    client = (conn_factory or imap_rail._connect)(host or config.JARVIS_IMAP_HOST, inbox, pw)
    try:
        box = sent_folder(client)
        typ, _ = client.select(box, readonly=True)
        if typ != "OK":
            raise MailboxSkip(f"{mailbox_label(inbox)}: cannot open {box}")
        uids = set()
        for q in imap_queries(days):
            typ, data = client.uid("SEARCH", "X-GM-RAW", _imap_quote(q))
            raw = data[0] if data else b""
            raw = raw.decode() if isinstance(raw, bytes) else str(raw or "")
            uids |= {int(x) for x in raw.split() if x.isdigit()}
        out = []
        for uid in sorted(uids)[-max_items:]:
            typ, data = client.uid("FETCH", str(uid), "(BODY.PEEK[])")
            m = mail_from_bytes(imap_rail._literal(data), inbox=inbox, provider_id=f"uid:{uid}")
            if m:
                out.append(m)
        return out
    finally:
        try:
            client.logout()
        except Exception:                                # noqa: BLE001
            pass


def collect_mail(days: int, *, gmail=None, imap=None, inboxes: Iterable[str] = None) -> tuple:
    """(every sent mail from contact@ and the IMAP inboxes, oldest first;
    [(mailbox, problem)]). A mailbox that cannot be read is a PROBLEM the caller
    reports — the others are still read."""
    gmail, imap = gmail or gmail_sent_mail, imap or imap_sent_mail
    mails, problems = [], []
    try:
        mails += gmail(days)
    except Exception as exc:                             # noqa: BLE001 — reported, not raised
        problems.append(("contact@", f"{type(exc).__name__}: {str(exc)[:200]}"))
    for inbox in (IMAP_INBOXES if inboxes is None else inboxes):
        try:
            mails += imap(inbox, days)
        except Exception as exc:                         # noqa: BLE001
            problems.append((mailbox_label(inbox), f"{type(exc).__name__}: {str(exc)[:200]}"))
    mails.sort(key=lambda m: (m["sent_at"] or "", m["msg_id"]))
    return mails, problems


# ══════════════════════════════════════════════════════════════════════════════
# the tables
# ══════════════════════════════════════════════════════════════════════════════

class SchemaMissing(RuntimeError):
    """The database has not had migration 051 applied."""


def migration_sql() -> str:
    released = db.MIGRATIONS_DIR / f"{MIGRATION}.sql"
    return (released if released.exists() else STAGED_MIGRATION).read_text()


def has_schema(conn) -> bool:
    names = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('invoices','invoice_mails')")}
    return names == {"invoices", "invoice_mails"}


def require_schema(conn, db_path=None) -> None:
    if not has_schema(conn):
        where = (f"core/migrations/staged/{MIGRATION}.sql" if STAGED_MIGRATION.exists()
                 else f"core/migrations/{MIGRATION}.sql")
        raise SchemaMissing(
            f"migration {MIGRATION} is not applied to {db_path or config.DB_PATH} — it is at"
            f" {where}; move it into core/migrations/ (if staged) and run"
            f" PYTHONPATH=. python3 -m core.db, together")


def ensure_schema(db_path) -> None:
    """Migrate a SCRATCH or TEST database, 051 included while it is staged.
    Never pointed at the live database: releasing 051 there is a deliberate
    move plus `python3 -m core.db`, not a side effect of a run."""
    db.migrate(db_path)
    with db.connect(db_path) as conn:
        if MIGRATION in db.applied_migrations(conn):
            return
        conn.executescript(migration_sql())
        conn.execute("INSERT INTO schema_migrations (version) VALUES (?)", (MIGRATION,))


# The ledger columns the receipt match (and the cockpit's attribution) read.
LEDGER_COLUMNS = ("canonical_key", "source", "category", "pnl_bucket", "amount_minor",
                  "amount_base_minor", "currency", "creation_dt", "description",
                  "assignment_company")


def memory_db(*, ledger_from=None) -> sqlite3.Connection:
    """An in-memory database with 051 and a copy of the ledger's revenue rows —
    what the DRY RUN works on, so it needs nothing new in the live database
    and cannot write to it. `ledger_from` is a (read-only) connection to copy
    from; its invoices, if it already has them, come too."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(migration_sql())
    conn.execute(f"CREATE TABLE transactions ({', '.join(LEDGER_COLUMNS)})")
    if ledger_from is not None:
        cols, marks = ", ".join(LEDGER_COLUMNS), ", ".join("?" * len(LEDGER_COLUMNS))
        rows = ledger_from.execute(f"SELECT {cols} FROM transactions WHERE pnl_bucket='revenue'"
                                   " AND canonical_key IS NOT NULL").fetchall()
        conn.executemany(f"INSERT INTO transactions ({cols}) VALUES ({marks})", [tuple(r) for r in rows])
        if has_schema(ledger_from):
            for table in ("invoices", "invoice_mails"):
                cur = ledger_from.execute(f"SELECT * FROM {table}")
                names = [c[0] for c in cur.description]
                conn.executemany(
                    f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})",
                    [tuple(r) for r in cur.fetchall()])
    conn.commit()
    return conn


# ══════════════════════════════════════════════════════════════════════════════
# writing what the mail says
# ══════════════════════════════════════════════════════════════════════════════

def _utc(now: Optional[datetime]) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def record_mail(conn, mail: dict, *, now: datetime = None) -> list:
    """One invoice_mails row per pay link in `mail` (idempotent on the email).
    Returns [(invoice id, mention, inserted?)]."""
    out = []
    for m in mentions_in(mail):
        iid = invoice_id(m["link_id"])
        cur = conn.execute(
            "INSERT OR IGNORE INTO invoice_mails (invoice_id, msg_id, mailbox, sent_at, sent_on, own,"
            " first_in_mail, period_label, recipients, subject, permalink, first_seen_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (iid, mail["msg_id"], mail["mailbox"], mail["sent_at"], mail["sent_on"], m["own"],
             m["first_in_mail"], m["period_label"], ", ".join(recipients(mail.get("to"), mail.get("cc"))),
             (mail.get("subject") or "")[:300], mail.get("permalink"), _utc(now)))
        out.append((iid, m, bool(cur.rowcount)))
    return out


def resolve_client(addresses: Iterable[str], reg, customer_name: Optional[str] = None) -> tuple:
    """(client id or None, how, note). Recipients through the registry first;
    only when none resolves, the exact name the Wise invoice is made out to.
    Two different clients among the recipients is no evidence for either."""
    if reg is None:
        return None, None, None
    ids = []
    for a in addresses or ():
        cid = reg.match_email(a)
        if cid and cid not in ids:
            ids.append(cid)
    if len(ids) == 1:
        by_name = reg.match_name(customer_name) if customer_name else None
        note = (f"Wise invoice is made out to {customer_name!r}, which the registry files under"
                f" {by_name}" if by_name and by_name != ids[0] else None)
        return ids[0], "email", note
    if len(ids) > 1:
        return None, None, f"recipients belong to different clients ({', '.join(ids)})"
    cid = reg.match_name(customer_name) if customer_name else None
    return (cid, "customer_name", None) if cid else (None, None, None)


def terms_for(client_id: Optional[str]) -> int:
    return int(TERMS_DAYS.get(client_id, DEFAULT_TERMS_DAYS))


def _plus_days(day: str, n: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=n)).isoformat()


def _notes(*parts) -> Optional[str]:
    seen = []
    for p in parts:
        for s in (p or "").split("; "):
            s = s.strip()
            if s and s not in seen:
                seen.append(s)
    return "; ".join(seen) or None


# Notes `derive` writes. They describe the mail AS LAST READ, so each upsert
# replaces them rather than piling up: once a wider scan finds the issue
# email, "older than the scan window" must stop being said.
_DERIVED_NOTES = ("the email that issued it is older than the scan window",
                  "issue date from the Wise invoice", "Wise invoice is made out to",
                  "recipients belong to different clients")


def _without_derived(note: Optional[str]) -> Optional[str]:
    return _notes(*[s for s in (note or "").split("; ") if not s.strip().startswith(_DERIVED_NOTES)])


def derive(conn, iid: str, *, reg) -> Optional[dict]:
    """The mail-derived fields of one invoice, recomputed from ALL its emails —
    so an earlier email found by a later, wider scan moves the issue date back,
    and nothing depends on the order mail was read in."""
    mails = [dict(r) for r in conn.execute(
        "SELECT * FROM invoice_mails WHERE invoice_id=? ORDER BY sent_at, own DESC,"
        " first_in_mail DESC, msg_id", (iid,))]
    if not mails:
        return None
    row = conn.execute("SELECT customer_name, wise_issued_on FROM invoices WHERE id=?", (iid,)).fetchone()
    row = dict(row) if row else {}
    first = mails[0]
    own = [m for m in mails if m["own"]] or mails
    issued_on, notes = first["sent_on"], []
    if not (first["own"] and first["first_in_mail"]):
        notes.append("the email that issued it is older than the scan window")
        if row.get("wise_issued_on") and row["wise_issued_on"] < issued_on:
            issued_on = row["wise_issued_on"]
            notes.append("issue date from the Wise invoice")
    addrs = []
    for m in own:
        for a in (m["recipients"] or "").split(", "):
            if a and a not in addrs:
                addrs.append(a)
    cid, how, cnote = resolve_client(addrs, reg, row.get("customer_name"))
    return {"client_id": cid, "client_via": how, "billed_to": own[0]["recipients"] or None,
            "period_label": next((m["period_label"] for m in mails if m["period_label"]), None),
            "subject": first["subject"], "mailbox": first["mailbox"],
            "first_msg_id": first["msg_id"], "permalink": first["permalink"],
            "issued_on": issued_on, "due_on": _plus_days(issued_on, terms_for(cid)),
            "notes": _notes(*notes, cnote)}


_DERIVED = ("client_id", "billed_to", "period_label", "subject", "mailbox", "first_msg_id",
            "permalink", "issued_on", "due_on")


def upsert(conn, iid: str, d: dict, *, invoice_no: Optional[str] = None, now: datetime = None) -> str:
    """Insert a new invoice ('unknown' until its page is read) or refresh the
    fields its emails decide. Returns 'inserted' | 'updated' | 'unchanged'.
    Never touches what the PAGE decides (state, amount, Wise's facts) — and an
    invoice number from the PDF never replaces the one Wise gives."""
    ts = _utc(now)
    cur = conn.execute("SELECT * FROM invoices WHERE id=?", (iid,)).fetchone()
    if cur is None:
        conn.execute(
            "INSERT INTO invoices (id, provider, url, client_id, billed_to, invoice_no, period_label,"
            " subject, mailbox, first_msg_id, permalink, issued_on, due_on, state, note,"
            " first_seen_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (iid, PROVIDER, link_url(link_id_of(iid)), d["client_id"], d["billed_to"], invoice_no,
             d["period_label"], d["subject"], d["mailbox"], d["first_msg_id"], d["permalink"],
             d["issued_on"], d["due_on"], UNKNOWN, d["notes"], ts, ts))
        return "inserted"
    cur = dict(cur)
    sets = {k: d[k] for k in _DERIVED if d[k] != cur[k]}
    if invoice_no and not cur["invoice_no"]:
        sets["invoice_no"] = invoice_no
    note = _notes(_without_derived(cur["note"]), d["notes"])
    if note != cur["note"]:
        sets["note"] = note
    if not sets:
        return "unchanged"
    sets["updated_at"] = ts
    conn.execute(f"UPDATE invoices SET {', '.join(k + '=?' for k in sets)} WHERE id=?",
                 (*sets.values(), iid))
    return "updated"


def ingest(conn, mails: list, *, reg, now: datetime = None) -> dict:
    """Write what the mail says. {mails, with_links, links, inserted, updated,
    untracked, touched} — untracked are invoice-subject mails with NO pay link
    (a PDF only): this rail cannot see whether those were paid, and says so."""
    rep = {"mails": len(mails), "with_links": 0, "links": 0, "inserted": [], "updated": [],
           "untracked": []}
    touched, numbers = [], {}
    for mail in mails:
        got = record_mail(conn, mail, now=now)
        if got:
            rep["with_links"] += 1
        elif re.search(r"\binvoice", mail.get("subject") or "", re.I):
            rep["untracked"].append({"sent_on": mail["sent_on"], "mailbox": mail["mailbox"],
                                     "subject": mail.get("subject"),
                                     "invoice_nos": invoice_numbers(mail.get("attachments"))})
        for iid, m, _ in got:
            if iid not in touched:
                touched.append(iid)
            if m["invoice_no"] and m["first_in_mail"]:
                numbers.setdefault(iid, m["invoice_no"])
    rep["links"] = len(touched)
    for iid in touched:
        what = upsert(conn, iid, derive(conn, iid, reg=reg), invoice_no=numbers.get(iid), now=now)
        if what in ("inserted", "updated"):
            rep[what].append(iid)
    rep["touched"] = touched
    return rep


# ══════════════════════════════════════════════════════════════════════════════
# what the pay links say
# ══════════════════════════════════════════════════════════════════════════════

def to_check(conn) -> list:
    """[(invoice id, url)] whose page must be read this run: open ones (they
    can close) and never-read ones — OPEN FIRST, then newest first, so that if
    Wise stops answering part-way it is the old, almost certainly settled
    links that wait for the next run, not the ones owed now. A close WITH a
    reason (paid, invalidated) is final and is not asked again — nor is
    someone else's link."""
    return [(r[0], r[1]) for r in conn.execute(
        "SELECT id, url FROM invoices WHERE state IN (?, ?) OR (state=? AND closed_reason IS NULL)"
        " ORDER BY CASE state WHEN ? THEN 0 WHEN ? THEN 1 ELSE 2 END, issued_on DESC, id",
        (OPEN, UNKNOWN, CLOSED, OPEN, UNKNOWN))]


def read_pages(targets: list, *, fetch=None, sleep: Callable = time.sleep, delay=None) -> dict:
    """The network half, run with no database transaction open:
    {'pages': {invoice id: page dict | {'error': text}}, 'rate_limited': bool,
     'not_read': [invoice id]}. One GET per link, `delay` seconds apart. The
    moment Wise says "too many requests" (a 429, or its error page) the run
    stops asking; the links not read keep their state and wait for the next
    run — they are never written as errors, because nothing is wrong with them."""
    fetch = fetch or fetch_pay_page
    delay = LINK_DELAY_SECONDS if delay is None else delay
    pages, not_read, limited, asked = {}, [], False, 0
    for iid, url in targets:
        if limited:
            not_read.append(iid)
            continue
        if asked and delay:
            sleep(delay)
        asked += 1
        try:
            page = parse_pay_page(fetch(url))
        except PayLinkReadError as exc:
            msg = str(exc)[:300]
            if re.search(r"HTTP 429\b", msg):
                limited = True
                not_read.append(iid)
            else:
                pages[iid] = {"error": msg}
            continue
        if page["rate_limited"]:
            limited = True
            not_read.append(iid)
            continue
        pages[iid] = page
    return {"pages": pages, "rate_limited": limited, "not_read": not_read}


def apply_pages(conn, pages: dict, *, today: str, now: datetime = None) -> dict:
    """Write what each page said. A link that closed WITH a reason never reads
    as open again (that would be Wise reusing an id, and is reported). A failed
    or unrecognised read keeps the last known state and records why."""
    ts = _utc(now)
    rep = {"checked": 0, "opened": [], "closed": [], "errors": [], "unknown": [], "foreign": [],
           "reopened": [], "amount_changed": []}
    for iid, page in pages.items():
        cur = conn.execute("SELECT * FROM invoices WHERE id=?", (iid,)).fetchone()
        if cur is None:
            continue
        cur = dict(cur)
        if "error" in page:
            conn.execute("UPDATE invoices SET check_error=?, updated_at=? WHERE id=?",
                         (page["error"], ts, iid))
            rep["errors"].append({"id": iid, "error": page["error"]})
            continue
        rep["checked"] += 1
        note = _notes(cur["note"], "; ".join(page["notes"]))
        if page["state"] == UNKNOWN:
            conn.execute("UPDATE invoices SET check_error=?, note=?, updated_at=? WHERE id=?",
                         ("page not recognised: " + ("; ".join(page["notes"]) or "?")[:250], note, ts, iid))
            rep["unknown"].append({"id": iid, "notes": page["notes"]})
            continue
        if cur["state"] == CLOSED and cur["closed_reason"] and page["state"] != CLOSED:
            rep["reopened"].append({"id": iid, "was": cur["closed_reason"], "now": page["state"]})
            conn.execute("UPDATE invoices SET check_error=?, updated_at=? WHERE id=?",
                         (f"closed ({cur['closed_reason']}) but the page now reads {page['state']}"
                          " — kept closed", ts, iid))
            continue
        sets = {"state": page["state"], "state_checked_at": ts, "check_error": None, "note": note}
        if page["state"] in (OPEN, FOREIGN):
            if cur["amount_minor"] is not None and page["amount_minor"] != cur["amount_minor"]:
                rep["amount_changed"].append({"id": iid, "was": cur["amount_minor"],
                                              "now": page["amount_minor"]})
                sets["note"] = _notes(note, f"amount changed on Wise from {cur['amount_minor']}"
                                            f" to {page['amount_minor']} (minor units)")
            sets["amount_minor"], sets["currency"] = page["amount_minor"], page["currency"]
            if page["state"] == FOREIGN:
                sets["note"] = _notes(sets["note"], f"requested by {page['requester']!r}, not us")
                rep["foreign"].append({"id": iid, "requester": page["requester"]})
            elif cur["state"] != OPEN:
                rep["opened"].append(iid)
        else:                                            # closed: the amount is KEPT
            sets["closed_reason"] = page["closed_reason"] or cur["closed_reason"]
            if not cur["closed_seen_on"]:
                sets["closed_seen_on"] = today
            if cur["state"] != CLOSED:
                rep["closed"].append({"id": iid, "reason": sets["closed_reason"], "was": cur["state"]})
        if page["invoice_no"] and page["invoice_no"] != cur["invoice_no"]:
            if cur["invoice_no"]:
                sets["note"] = _notes(sets["note"], f"Wise numbers it {page['invoice_no']},"
                                                    f" the email's PDF said {cur['invoice_no']}")
            sets["invoice_no"] = page["invoice_no"]
        for k in ("customer_name", "wise_issued_on", "wise_due_on"):
            if page[k]:
                sets[k] = page[k]
        sets = {k: v for k, v in sets.items() if v != cur.get(k)}
        if sets:
            sets["updated_at"] = ts
            conn.execute(f"UPDATE invoices SET {', '.join(k + '=?' for k in sets)} WHERE id=?",
                         (*sets.values(), iid))
    return rep


# ══════════════════════════════════════════════════════════════════════════════
# which ledger receipt paid a closed invoice
# ══════════════════════════════════════════════════════════════════════════════

def _ref(no: str):
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(no)}(?![A-Za-z0-9])", re.I)


def receipts(conn, since: str) -> list:
    """Revenue rows on or after `since`, oldest first (read only)."""
    return [dict(r) for r in conn.execute(
        "SELECT canonical_key, source, category, pnl_bucket, amount_minor, amount_base_minor,"
        " currency, substr(creation_dt,1,10) AS d, description, assignment_company"
        " FROM transactions WHERE pnl_bucket='revenue' AND canonical_key IS NOT NULL"
        " AND amount_minor > 0 AND substr(creation_dt,1,10) >= ?"
        " ORDER BY creation_dt, canonical_key", (since,))]


def _amount_in(r: dict, currency: str) -> Optional[int]:
    if currency == "USD" and r["amount_base_minor"] is not None:
        return r["amount_base_minor"]
    return r["amount_minor"] if (r["currency"] or "").upper() == currency else None


def _close_enough(paid: int, billed: int, pct: str) -> bool:
    return paid == billed or abs(paid - billed) <= money.pct(abs(billed), pct)


def _floor(inv: dict) -> str:
    return min(d for d in (inv["issued_on"], inv["wise_issued_on"]) if d)


def match_payments(conn, *, who: Optional[Callable] = None, pct: str = None,
                   apply: bool = True, now: datetime = None) -> dict:
    """Find the receipt that paid each closed invoice, oldest invoice first.

    A candidate is a revenue row on or after the invoice's earliest known
    issue date that no other invoice has claimed (a receipt pays ONE invoice —
    the unique index makes that a law). In order:
      1. its INVOICE NUMBER in the receipt (Horizons and Adelye pay with
         "reference INV-2627-0xx"), at the same amount or within `pct`%;
      2. the SAME CLIENT (`who(row)` -> client id, the cockpit's own
         attribution) at the same amount or within `pct`% — exact first, then
         the closest, then the earliest — skipping a receipt that names a
         DIFFERENT invoice number.
    Only a close Wise called 'paid' is matched: a cancelled link was never
    paid. No amount and no number: never matched."""
    pct = MATCH_TOLERANCE_PCT if pct is None else pct
    rep = {"matched": [], "unmatched": [], "ref_amount_mismatch": []}
    todo = [dict(r) for r in conn.execute(
        "SELECT * FROM invoices WHERE state=? AND paid_txn_key IS NULL AND closed_reason='paid'"
        " ORDER BY issued_on, id", (CLOSED,))]
    if not todo:
        return rep
    used = {r[0] for r in conn.execute("SELECT paid_txn_key FROM invoices WHERE paid_txn_key IS NOT NULL")}
    pool_all = receipts(conn, min(_floor(i) for i in todo))
    names = {}
    for inv in todo:
        ccy = (inv["currency"] or "USD").upper()
        pool = [r for r in pool_all if r["canonical_key"] not in used and r["d"] >= _floor(inv)]
        hit = how = None
        if inv["invoice_no"]:
            rx = _ref(inv["invoice_no"])
            named = [r for r in pool if rx.search(r["description"] or "")]
            for r in named:
                amt = _amount_in(r, ccy)
                if inv["amount_minor"] is None or (amt is not None
                                                   and _close_enough(amt, inv["amount_minor"], pct)):
                    hit, how = r, "invoice number"
                    break
            if not hit and named:
                rep["ref_amount_mismatch"].append({"id": inv["id"], "invoice_no": inv["invoice_no"],
                                                   "amount_minor": inv["amount_minor"],
                                                   "receipts": [r["canonical_key"] for r in named]})
        if not hit and inv["amount_minor"] is not None and inv["client_id"] and who is not None:
            mine = (inv["invoice_no"] or "").upper()
            cands = []
            for r in pool:
                other = {n.upper() for n in INVOICE_NO.findall(r["description"] or "")}
                if other and mine not in other:
                    continue                           # it names another invoice
                amt = _amount_in(r, ccy)
                if amt is None or not _close_enough(amt, inv["amount_minor"], pct):
                    continue
                if r["canonical_key"] not in names:
                    names[r["canonical_key"]] = who(r)
                if names[r["canonical_key"]] != inv["client_id"]:
                    continue
                cands.append((abs(amt - inv["amount_minor"]), r["d"], r["canonical_key"], r))
            if cands:
                cands.sort(key=lambda c: c[:3])
                hit = cands[0][3]
                how = "client and amount" + ("" if cands[0][0] == 0 else f" (within {pct}%)")
        if not hit:
            rep["unmatched"].append({"id": inv["id"], "client_id": inv["client_id"],
                                     "amount_minor": inv["amount_minor"], "currency": inv["currency"],
                                     "invoice_no": inv["invoice_no"], "issued_on": inv["issued_on"],
                                     "closed_reason": inv["closed_reason"],
                                     "closed_seen_on": inv["closed_seen_on"]})
            continue
        used.add(hit["canonical_key"])
        rep["matched"].append({"id": inv["id"], "receipt": hit["canonical_key"], "paid_on": hit["d"],
                               "how": how, "amount_minor": inv["amount_minor"],
                               "received_minor": _amount_in(hit, ccy)})
        if apply:
            conn.execute("UPDATE invoices SET paid_txn_key=?, paid_on=?, updated_at=? WHERE id=?"
                         " AND paid_txn_key IS NULL", (hit["canonical_key"], hit["d"], _utc(now), inv["id"]))
    return rep


def close_paid_by_reference(conn, *, today: str, pct: str = None, apply: bool = True,
                            now: datetime = None) -> dict:
    """An OPEN invoice is PAID when a receipt names its invoice number at the
    same amount (within `pct`%, the matcher's own tolerance) — his rule, 5 Dec
    2026 ("yes"). Why: Adelye paid #085 by bank transfer on 4 Dec with
    "reference INV-2627-085"; the Wise pay link was never used, so its page
    still read "open" and Owed to you counted the invoice 19 days late.

    Closed as 'paid' — every reader of "paid" (Owed, Home's Done, Clients)
    sees it the same way — with the receipt as `paid_txn_key` and a note
    saying how. A close with a reason is final: `to_check` never reads that
    link again, so the unused, still-"open" link cannot reopen it. A receipt
    that names the number at a DIFFERENT amount closes nothing and is
    reported; a receipt dated before the invoice, or already claimed by
    another invoice, is never used (a receipt pays ONE invoice)."""
    pct = MATCH_TOLERANCE_PCT if pct is None else pct
    rep = {"closed": [], "amount_mismatch": []}
    todo = [dict(r) for r in conn.execute(
        "SELECT * FROM invoices WHERE state=? AND invoice_no IS NOT NULL AND amount_minor IS NOT NULL"
        " AND paid_txn_key IS NULL ORDER BY issued_on, id", (OPEN,))]
    if not todo:
        return rep
    used = {r[0] for r in conn.execute("SELECT paid_txn_key FROM invoices WHERE paid_txn_key IS NOT NULL")}
    pool_all = receipts(conn, min(_floor(i) for i in todo))
    ts = _utc(now)
    for inv in todo:
        ccy = (inv["currency"] or "USD").upper()
        rx = _ref(inv["invoice_no"])
        named = [r for r in pool_all if r["canonical_key"] not in used and r["d"] >= _floor(inv)
                 and rx.search(r["description"] or "")]
        hit = next((r for r in named if _amount_in(r, ccy) is not None
                    and _close_enough(_amount_in(r, ccy), inv["amount_minor"], pct)), None)
        if hit is None:
            if named:
                rep["amount_mismatch"].append({"id": inv["id"], "invoice_no": inv["invoice_no"],
                                               "amount_minor": inv["amount_minor"],
                                               "receipts": [r["canonical_key"] for r in named]})
            continue
        used.add(hit["canonical_key"])
        rep["closed"].append({"id": inv["id"], "invoice_no": inv["invoice_no"], "client_id": inv["client_id"],
                              "receipt": hit["canonical_key"], "paid_on": hit["d"],
                              "amount_minor": inv["amount_minor"], "received_minor": _amount_in(hit, ccy)})
        if apply:
            note = _notes(inv["note"], f"paid by transfer: the receipt of {hit['d']} names {inv['invoice_no']};"
                                       " the Wise link was never used, so its page still reads open")
            conn.execute("UPDATE invoices SET state=?, closed_reason='paid', closed_seen_on=?, paid_txn_key=?,"
                         " paid_on=?, note=?, updated_at=? WHERE id=? AND state=? AND paid_txn_key IS NULL",
                         (CLOSED, today, hit["canonical_key"], hit["d"], note, ts, inv["id"], OPEN))
    return rep


def paid_not_in_ledger(unmatched: list, *, today: str, grace_days: int = None) -> list:
    """Invoices Wise says were PAID, with a known amount, that no receipt has
    been found for `grace_days` after the close was first seen: revenue the
    ledger is missing. (An invoice first seen already closed has no amount and
    cannot be held to this.)"""
    grace = PAID_NOT_IN_LEDGER_DAYS if grace_days is None else grace_days
    return [u for u in unmatched
            if u["closed_reason"] == "paid" and u["amount_minor"] is not None and u["closed_seen_on"]
            and _plus_days(u["closed_seen_on"], grace) < today]


# ══════════════════════════════════════════════════════════════════════════════
# the whole run, and the reader
# ══════════════════════════════════════════════════════════════════════════════

def run(conn, mails: list, *, reg, today: str, now: datetime = None, fetch=None,
        read_links: bool = True, who: Optional[Callable] = None, sleep: Callable = time.sleep,
        delay=None) -> dict:
    """mail -> invoices, pages -> states, closes -> receipts. Commits between
    the phases so the pay-link reads happen with NO transaction open (a run
    must never hold the database's write lock across the network)."""
    rep = {"ingest": ingest(conn, mails, reg=reg, now=now)}
    conn.commit()
    assert not conn.in_transaction                  # nothing held across the network
    targets = to_check(conn) if read_links else []
    got = (read_pages(targets, fetch=fetch, sleep=sleep, delay=delay) if targets
           else {"pages": {}, "rate_limited": False, "not_read": []})
    pages = got["pages"]
    rep.update(targets=len(targets), rate_limited=got["rate_limited"], not_read=got["not_read"])
    rep["pages"] = apply_pages(conn, pages, today=today, now=now)
    for iid in dict.fromkeys(list(rep["ingest"]["touched"]) + list(pages)):
        d = derive(conn, iid, reg=reg)              # Wise's facts can move the client / issue date
        if d:
            upsert(conn, iid, d, now=now)
    # an open invoice the client paid by transfer, naming its number (his rule,
    # 5 Dec 2026) — before the matcher, which only pairs closes Wise reported
    rep["paid_by_reference"] = close_paid_by_reference(conn, today=today, now=now)
    rep["match"] = match_payments(conn, who=who, now=now)
    rep["paid_not_in_ledger"] = paid_not_in_ledger(rep["match"]["unmatched"], today=today)
    conn.commit()
    return rep


def aging_bucket(days_late: int) -> str:
    for edge, name in AGING:
        if days_late <= edge:
            return name
    return AGING_LAST


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(a) - date.fromisoformat(b)).days


_OWED_FIELDS = ("id", "url", "client_id", "billed_to", "customer_name", "invoice_no", "period_label",
                "subject", "mailbox", "permalink", "issued_on", "due_on", "wise_issued_on",
                "wise_due_on", "amount_minor", "currency", "state_checked_at", "check_error")


def owed(conn, today: str) -> dict:
    """Open invoices — what is owed to us — as of `today` (YYYY-MM-DD, IST).
    Pure over the database: no network, no clock. Per invoice: days
    outstanding (since issued), days late (past due, 0 when not yet due), the
    aging bucket, and how often he has sent it; totals per currency (never
    summed across currencies) and per client. Links never read successfully
    are listed apart as `unverified`, not added in."""
    sent = {r["invoice_id"]: dict(r) for r in conn.execute(
        "SELECT invoice_id, MAX(sent_on) AS last_sent_on, COUNT(*) AS sends"
        " FROM invoice_mails WHERE own=1 GROUP BY invoice_id")}
    items, totals, by_client = [], {}, {}
    for r in conn.execute("SELECT * FROM invoices WHERE state=? ORDER BY issued_on, id", (OPEN,)):
        r = dict(r)
        late = max(0, _days(today, r["due_on"])) if r["due_on"] else 0
        s = sent.get(r["id"], {})
        item = {k: r[k] for k in _OWED_FIELDS}
        item.update(days_outstanding=max(0, _days(today, r["issued_on"])), days_late=late,
                    bucket=aging_bucket(late), last_sent_on=s.get("last_sent_on"),
                    reminders=max(0, (s.get("sends") or 0) - 1))
        items.append(item)
        ccy = r["currency"] or "?"
        t = totals.setdefault(ccy, {"amount_minor": 0, "count": 0,
                                    "buckets": dict.fromkeys([n for _, n in AGING] + [AGING_LAST], 0)})
        t["amount_minor"] += r["amount_minor"] or 0
        t["count"] += 1
        t["buckets"][item["bucket"]] += r["amount_minor"] or 0
        key = (r["client_id"] or "?" + (r["billed_to"] or r["id"]), ccy)
        c = by_client.setdefault(key, {"client_id": r["client_id"], "billed_to": r["billed_to"],
                                       "currency": ccy, "amount_minor": 0, "count": 0,
                                       "oldest_issued_on": r["issued_on"], "max_days_late": 0})
        c["amount_minor"] += r["amount_minor"] or 0
        c["count"] += 1
        c["max_days_late"] = max(c["max_days_late"], late)
    unverified = [{k: r[k] for k in ("id", "url", "client_id", "billed_to", "period_label",
                                     "issued_on", "check_error")}
                  for r in conn.execute("SELECT * FROM invoices WHERE state=? ORDER BY issued_on, id",
                                        (UNKNOWN,))]
    checked = [i["state_checked_at"] for i in items if i["state_checked_at"]]
    return {"as_of": today, "invoices": items, "totals": totals,
            "by_client": sorted(by_client.values(), key=lambda c: (-c["amount_minor"], c["oldest_issued_on"])),
            "unverified": unverified, "oldest_check": min(checked) if checked else None}
