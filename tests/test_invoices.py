"""The invoices rail (2026-12-04) — fully offline.

Fixtures are MADE UP but shaped exactly like what was measured on 4 Dec: the
two og:title shapes of a Wise pay-link page and the __NEXT_DATA__ it carries
(open: amount, invoice number, customer, issue/due dates; closed: a
'payment-request.status.*' code; and the rate-limit page that LOOKS closed),
Gmail's plain text ("url <url>" duplicates, '>' quoting), and his three subject
shapes. No real link id, client address or mailbox address appears here:
whoever holds a pay link can open that invoice.

Pinned:
  * parsing — periods, links (order, dedupe, '_'/'-' ids), quoting, the pay
    page (open / paid / invalidated / foreign / rate-limited / code not met /
    closed-looking with no code / title vs data contradictions);
  * mail — the first of his links is the email's new invoice, later ones are
    reminders, quoted ones are neither; the earliest email is the issue date,
    whatever order mail is read in; attribution through the registry, never a
    guess; Gmail API and IMAP normalisation in IST; IMAP is read-only;
  * pages — the amount is captured while open and kept after the close; a
    close with a reason is final and never re-read; a rate limit stops the run
    and writes nothing for the links not read; GET-only, wise.com/pay/r only;
  * the ledger — by invoice number, then client + amount within 1%, oldest
    invoice first, a receipt never reused, a cancelled link never matched;
  * owed() — days outstanding / late, aging buckets, totals per currency;
  * the bin's dry run writes nothing to the live database; the migration is
    staged; the plist is proposed, not installed.
"""
from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import io
import plistlib
import shutil
import sqlite3
import tempfile
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core import db, registry
from modules.finance import invoices as inv

ROOT = Path(__file__).resolve().parents[1]

NEW, PREV, OLD, FIX = "Ab3dE5gH7jK9mN1", "Qr_S3T-0uVwX9y4", "_aB3dE5gH7jK9mZ", "Zz9yX8wV7uT6s-5"

REG = registry.loads_registry("""\
clients:
  -
    id: client-h
    name: Client H
    aliases:
      - Client H Holdings LLC
    emails:
      - client-h.example
    billing:
      canonical: Client H
  -
    id: client-a
    name: Client A
    emails:
      - client-a.example
  -
    id: client-c
    name: Client C
    aliases:
      - Consulting Example B.V.
    emails:
      - client-c.example
""")


def page(title, data_json=None):
    """A pay-link page: the og:title meta and the __NEXT_DATA__ script, the
    two things the rail reads (raw JSON text, numbers as Wise writes them)."""
    meta = "" if title is None else (
        f'<meta property="twitter:title" content="{title}" data-next-head=""/>'
        f'<meta property="og:title" content="{title}" data-next-head=""/>')
    nd = ('{"props":{"pageProps":{"linkId":"x","data":' + (data_json or "{}") + '}},'
          '"page":"/pay/r/[linkId]","buildId":"request-payer-page_main_1"}')
    return (f'<!DOCTYPE html><html><head>{meta}<meta property="og:site_name" content="Wise"/>'
            f'</head><body><div id="__next"></div>'
            f'<script id="__NEXT_DATA__" type="application/json">{nd}</script></body></html>')


def open_page(amount="1914", ccy="USD", who="Etherwise", no="INV-2627-092",
              customer="Client H Holdings LLC", issued="2026-11-17", due="2026-11-24"):
    data = ('{"response":{"requestDetails":{"id":"r1","requester":{"profileId":1,"fullName":"' + who
            + '","profileType":"BUSINESS"},"amount":{"value":' + amount + ',"currency":"' + ccy + '"},'
            '"requestType":"INVOICE","reference":"' + no + '","invoiceDetails":{"invoiceNumber":"' + no
            + '","customerName":"' + customer + '","issueDate":"' + issued + 'T00:00:00Z",'
            '"lineItems":[{"name":"AI and Automation Development","quantity":87}]},'
            '"dueAt":"' + due + 'T00:00:00Z","expiryAt":"2027-02-22T00:00:00Z"}}}')
    return page(f"{who} is invoicing {amount} {ccy}", data)


def error_page(code, title="Paying with Wise"):
    return page(title, '{"error":{"data":{"errors":[{"code":"' + code + '","message":"m",'
                       '"arguments":null}]},"traceId":"t"}}')


PAID = error_page("payment-request.status.paid")
INVALIDATED = error_page("payment-request.status.invalidated")
RATE_LIMITED = error_page("too-many-requests")
NOW = datetime(2026, 12, 4, 6, 0, tzinfo=timezone.utc)
TODAY = "2026-12-04"


def mail(subject, text, *, sent="2026-12-04 00:02:27", on=None, msg_id="m1", to="Alex <alex@client-h.example>",
         cc="", mailbox="inbox02", attachments=()):
    return {"mailbox": mailbox, "inbox": "someone02@gmail.com", "msg_id": msg_id, "sent_at": sent,
            "sent_on": on or sent[:10], "subject": subject, "to": to, "cc": cc, "text": text,
            "attachments": list(attachments), "permalink": f"https://mail.example/{msg_id}"}


ISSUE_TEXT = (f"Hey Alex and Mia,\n\nhere's the invoice for the period 11/2 - 11/15 -\n"
              f"https://wise.com/pay/r/{PREV}\n\nHere's the breakdown of hours\n")
REMINDER_TEXT = (f"Hey Alex and Mia,\n\nhere's the invoice for the period 11/16 - 11/29 -\n"
                 f"https://wise.com/pay/r/{NEW}\n\n"
                 f"here's the link to previous pending invoice for the period 11/2 - 11/15 -\n"
                 f" https://wise.com/pay/r/{PREV}\n<https://wise.com/pay/r/{PREV}>\n\n"
                 "Here's the breakdown of hours\n")


# ══════════════════════════════════════════════════════════════════════════════
class Periods(unittest.TestCase):
    def test_his_three_subject_shapes_and_the_rest(self):
        for subject, want in (
                ("Invoice for the period nov 9 - nov 22", "Nov 9 - Nov 22"),
                ("Invoice for the period 10/26 - 11/8", "10/26 - 11/8"),
                ("Invoice for FY 26-27", "FY 26-27"),
                ("Invoice for the period 11/16- 11/29 nov", "11/16 - 11/29"),
                ("invoice for the period 6/15 to 6/28", "6/15 - 6/28"),
                ("Invoice for the period (10/12 - 10/25)", "10/12 - 10/25"),
                ("invoice for the period 11/2 - 11/15 & previous pending invoice", "11/2 - 11/15"),
                ("Invoice for the sprint 43 (21 sep to 4 oct)", "21 Sep - 4 Oct"),
                ("Client H invoice, Sprints 41 and 42 (24 Aug to 20 Sep)", "24 Aug - 20 Sep"),
                ("Intro next steps and a short access list for the audit", None),
                ("", None)):
            self.assertEqual(inv.period_label(subject), want, subject)

    def test_amounts_are_not_periods_and_the_last_one_before_a_link_wins(self):
        self.assertIsNone(inv.period_label("which is $1,349.92 - thanks"))
        self.assertIsNone(inv.period_label("61.36 hours at $22 per hour"))
        self.assertEqual(inv.period_label("period 6/29 - 7/12 : x\n- period 6/15 - 6/28:", last=True),
                         "6/15 - 6/28")
        self.assertEqual(inv.period_label("here's the invoice for the period 10/5 - 10.18 -", last=True),
                         "10/5 - 10/18")
        self.assertEqual(inv.period_label("   - *8/10 – 8/23:* $880\n   ", last=True), "8/10 - 8/23")


class Links(unittest.TestCase):
    def test_order_dedupe_and_the_url_angle_bracket_duplicate(self):
        self.assertEqual(inv.links_in(REMINDER_TEXT), [NEW, PREV])
        text = (f"a https://wise.com/pay/r/{OLD}. b (wise.com/pay/r/{FIX}) "
                f"c https://wise.com/pay/r/{OLD}?x=1 d https://wise.com/pay/me/someone")
        self.assertEqual(inv.links_in(text), [OLD, FIX])            # '_' and '-' ids; /pay/me is not a request

    def test_quoted_and_forwarded_text_is_not_his(self):
        own, quoted = inv.split_quoted("Thank you\n\nOn Fri, Alex wrote:\n> Paid.\n> "
                                       f"https://wise.com/pay/r/{PREV}\n")
        self.assertEqual((inv.links_in(own), inv.links_in(quoted)), ([], [PREV]))
        own, quoted = inv.split_quoted(f"fyi\n---------- Forwarded message ---------\n"
                                       f"https://wise.com/pay/r/{OLD}\n")
        self.assertEqual((inv.links_in(own), inv.links_in(quoted)), ([], [OLD]))

    def test_the_first_of_his_links_is_new_the_rest_are_reminders(self):
        m = inv.mentions_in(mail("Invoice for the period 11/16- 11/29 nov", REMINDER_TEXT))
        self.assertEqual([(x["link_id"], x["own"], x["first_in_mail"], x["period_label"]) for x in m],
                         [(NEW, 1, 1, "11/16 - 11/29"), (PREV, 1, 0, "11/2 - 11/15")])

    def test_reminder_periods_come_from_the_words_before_each_link(self):
        text = (f"here's the invoice for the period 7/13 - 7/26 -\nhttps://wise.com/pay/r/{NEW}\n\n"
                f"here are links to previous pending invoices\n- period 6/29 - 7/12 : "
                f"https://wise.com/pay/r/{PREV}\n- <https://wise.com/pay/r/{PREV}> period 6/15 - 6/28:\n"
                f"https://wise.com/pay/r/{OLD}\n")
        m = inv.mentions_in(mail("Invoice for the period 7/13 - 7/26", text))
        self.assertEqual([(x["link_id"], x["period_label"]) for x in m],
                         [(NEW, "7/13 - 7/26"), (PREV, "6/29 - 7/12"), (OLD, "6/15 - 6/28")])

    def test_no_subject_takes_the_period_from_the_body_and_a_thanks_reply_issues_nothing(self):
        m = inv.mentions_in(mail("", ISSUE_TEXT))
        self.assertEqual((m[0]["link_id"], m[0]["first_in_mail"], m[0]["period_label"]),
                         (PREV, 1, "11/2 - 11/15"))
        reply = mail("Re: ", "♥️\n\nOn Wed, Alex wrote:\n> Thanks. Just processed prior invoice.\n"
                             f"> https://wise.com/pay/r/{NEW}\n>> https://wise.com/pay/r/{PREV}\n")
        self.assertEqual([(x["link_id"], x["own"], x["first_in_mail"]) for x in inv.mentions_in(reply)],
                         [(NEW, 0, 0), (PREV, 0, 0)])

    def test_a_correction_issues_the_corrected_link(self):
        text = (f"please disregard the email above. Following are the correct links.\n\n"
                f"here's the invoice for the period 7/13 - 7/26 -\nhttps://wise.com/pay/r/{FIX}\n\n"
                f"On Wed, Me wrote:\n> here's the invoice for the period 7/13 - 7/26 -\n"
                f"> https://wise.com/pay/r/{NEW}\n")
        m = inv.mentions_in(mail("Re: Invoice for the period 7/13 - 7/26", text))
        self.assertEqual([(x["link_id"], x["own"], x["first_in_mail"]) for x in m],
                         [(FIX, 1, 1), (NEW, 0, 0)])

    def test_one_invoice_pdf_names_the_new_invoice(self):
        one = inv.mentions_in(mail("Invoice for the period nov 9 - nov 22", ISSUE_TEXT,
                                   attachments=["INV-2627-095.pdf", "image.png"]))
        self.assertEqual(one[0]["invoice_no"], "INV-2627-095")
        two = inv.mentions_in(mail("x", ISSUE_TEXT, attachments=["INV-2627-001.pdf", "inv-2627-002.pdf"]))
        self.assertIsNone(two[0]["invoice_no"])                      # which one? not a guess


# ══════════════════════════════════════════════════════════════════════════════
class PayPage(unittest.TestCase):
    def test_open_reads_amount_number_customer_and_wises_dates(self):
        p = inv.parse_pay_page(open_page())
        self.assertEqual({k: p[k] for k in ("state", "amount_minor", "currency", "requester", "invoice_no",
                                            "customer_name", "wise_issued_on", "wise_due_on", "rate_limited")},
                         {"state": "open", "amount_minor": 191400, "currency": "USD", "requester": "Etherwise",
                          "invoice_no": "INV-2627-092", "customer_name": "Client H Holdings LLC",
                          "wise_issued_on": "2026-11-17", "wise_due_on": "2026-11-24", "rate_limited": False})
        self.assertEqual(inv.parse_pay_page(open_page(amount="1254.44"))["amount_minor"], 125444)

    def test_the_title_alone_and_attribute_order(self):
        p = inv.parse_pay_page('<meta content="Etherwise is invoicing 6,050.50 USD" property="og:title">')
        self.assertEqual((p["state"], p["amount_minor"], p["invoice_no"]), ("open", 605050, None))

    def test_paid_and_invalidated_close_with_their_reason(self):
        self.assertEqual([(p["state"], p["closed_reason"]) for p in map(inv.parse_pay_page, (PAID, INVALIDATED))],
                         [("closed", "paid"), ("closed", "invalidated")])
        self.assertIsNone(inv.parse_pay_page(PAID)["amount_minor"])  # a closed page shows no amount

    def test_paying_with_wise_is_not_proof_of_a_close(self):
        """The first live dry run: Wise's rate-limit page carries the same
        og:title, and this morning's open invoice read as closed."""
        p = inv.parse_pay_page(RATE_LIMITED)
        self.assertEqual((p["state"], p["rate_limited"], p["closed_reason"]), ("unknown", True, None))
        for unknown in (error_page("payment-request.status.expired"), page("Paying with Wise"),
                        page("Something else entirely"), "<html>nothing</html>", ""):
            p = inv.parse_pay_page(unknown)
            self.assertEqual((p["state"], p["rate_limited"]), ("unknown", False))
            self.assertTrue(p["notes"])

    def test_someone_elses_request_is_foreign(self):
        p = inv.parse_pay_page(open_page(amount="50", ccy="EUR", who="Somebody Else"))
        self.assertEqual((p["state"], p["amount_minor"], p["currency"], p["requester"]),
                         ("foreign", 5000, "EUR", "Somebody Else"))

    def test_when_the_title_and_the_data_disagree(self):
        both = page("Etherwise is invoicing 10 USD",
                    '{"error":{"data":{"errors":[{"code":"payment-request.status.paid"}]}}}')
        self.assertEqual(inv.parse_pay_page(both)["state"], "unknown")
        both = page("Paying with Wise", '{"response":{"requestDetails":{"amount":{"value":5,"currency":"USD"}}},'
                                        '"error":{"data":{"errors":[{"code":"payment-request.status.paid"}]}}}')
        self.assertEqual(inv.parse_pay_page(both)["state"], "unknown")   # a code AND a live request
        stale = open_page().replace("Etherwise is invoicing 1914 USD", "Paying with Wise")
        self.assertEqual(inv.parse_pay_page(stale)["state"], "open")   # the data is still asking
        data_only = open_page().replace('property="og:title"', 'property="og:nothing"')
        self.assertEqual(inv.parse_pay_page(data_only)["amount_minor"], 191400)
        odd = open_page().replace('"value":1914', '"value":1915')
        self.assertTrue(any("differs" in n for n in inv.parse_pay_page(odd)["notes"]))


# ══════════════════════════════════════════════════════════════════════════════
class Transport(unittest.TestCase):
    class _Resp:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=-1):
            return self.body[:n] if n and n > 0 else self.body

    def test_get_only_and_only_pay_links(self):
        calls = []

        def opener(req, timeout):
            calls.append(req)
            return self._Resp(b"ok")
        url = f"https://wise.com/pay/r/{NEW}"
        for bad in ((url, "POST"), (url, "PUT"), ("https://example.com/pay/r/x", "GET"),
                    (f"http://wise.com/pay/r/{NEW}", "GET"), ("https://wise.com/send/x", "GET"),
                    (f"https://u:p@wise.com/pay/r/{NEW}", "GET"), (f"https://wise.com.evil.example/pay/r/x", "GET")):
            with self.assertRaises(inv.PayLinkReadError, msg=bad):
                inv.fetch_pay_page(bad[0], method=bad[1], _open=opener)
        self.assertEqual(calls, [])                                   # refused before any socket
        self.assertEqual(inv.fetch_pay_page(url, _open=opener), "ok")
        self.assertEqual((calls[0].get_method(), calls[0].full_url), ("GET", url))
        self.assertIn("Mozilla/5.0", calls[0].get_header("User-agent"))

    def test_a_redirect_off_the_pay_link_path_is_refused(self):
        h = inv._StayOnPayLinks()
        req = urllib.request.Request(f"https://wise.com/pay/r/{NEW}")
        with self.assertRaises(inv.PayLinkReadError):
            h.redirect_request(req, None, 302, "Found", {}, "https://example.com/login")
        self.assertEqual(h.redirect_request(req, None, 302, "Found", {}, f"https://wise.com/pay/r/{FIX}").full_url,
                         f"https://wise.com/pay/r/{FIX}")

    def test_http_errors_and_oversize_pages_are_read_errors(self):
        def e429(req, timeout):
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many", {}, io.BytesIO(b""))
        with self.assertRaisesRegex(inv.PayLinkReadError, "HTTP 429"):
            inv.fetch_pay_page(f"https://wise.com/pay/r/{NEW}", _open=e429)
        big = lambda req, timeout: self._Resp(b"x" * (inv.MAX_PAGE_BYTES + 5))  # noqa: E731
        with self.assertRaisesRegex(inv.PayLinkReadError, "larger"):
            inv.fetch_pay_page(f"https://wise.com/pay/r/{NEW}", _open=big)

    def test_reads_are_spaced_and_a_rate_limit_stops_the_run(self):
        slept, asked = [], []
        pages = {f"u{i}": p for i, p in enumerate([open_page(), PAID, RATE_LIMITED, open_page(), PAID])}

        def fetch(url):
            asked.append(url)
            return pages[url]
        got = inv.read_pages([(f"wise:{i}", f"u{i}") for i in range(5)], fetch=fetch,
                             sleep=slept.append, delay=4)
        self.assertEqual(asked, ["u0", "u1", "u2"])
        self.assertEqual(slept, [4, 4])
        self.assertEqual((sorted(got["pages"]), got["rate_limited"], got["not_read"]),
                         (["wise:0", "wise:1"], True, ["wise:2", "wise:3", "wise:4"]))

        def boom(url):
            if url == "u0":
                raise inv.PayLinkReadError("GET u0 failed: timed out")
            raise inv.PayLinkReadError("GET u1 -> HTTP 429")
        got = inv.read_pages([("wise:0", "u0"), ("wise:1", "u1"), ("wise:2", "u2")], fetch=boom,
                             sleep=lambda s: None)
        self.assertEqual((got["pages"], got["rate_limited"], got["not_read"]),
                         ({"wise:0": {"error": "GET u0 failed: timed out"}}, True, ["wise:1", "wise:2"]))


RFC822 = (
    "From: Me <me@inbox.example>\r\n"
    "To: Alex Alpha <alex@client-h.example>, Mia Alpha <MIA@client-h.example>\r\n"
    "Cc: Team <team@etherwise.io>\r\n"
    "Subject: Invoice for the period 11/16- 11/29 nov\r\n"
    "Date: Fri, 04 Dec 2026 05:32:27 +0530\r\n"
    "Message-ID: <m-2@mail.example>\r\n"
    "MIME-Version: 1.0\r\n"
    'Content-Type: multipart/mixed; boundary="mx"\r\n\r\n'
    "--mx\r\n"
    'Content-Type: multipart/alternative; boundary="b1"\r\n\r\n'
    "--b1\r\n"
    'Content-Type: text/plain; charset="UTF-8"\r\n\r\n'
    + REMINDER_TEXT.replace("\n", "\r\n") +
    "\r\n--b1\r\n"
    'Content-Type: text/html; charset="UTF-8"\r\n\r\n'
    f'<div>here\'s the invoice <a href="https://wise.com/pay/r/{NEW}">link</a></div>\r\n'
    "--b1--\r\n"
    "--mx\r\n"
    'Content-Type: application/pdf; name="INV-2627-099.pdf"\r\n'
    'Content-Disposition: attachment; filename="INV-2627-099.pdf"\r\n'
    "Content-Transfer-Encoding: base64\r\n\r\nJVBERi0=\r\n"
    "--mx--\r\n").encode()


class FakeImap:
    """Only the read verbs exist: a STORE, EXPUNGE, APPEND or COPY would be an
    AttributeError, not a quiet change to his mailbox."""

    def __init__(self, messages):
        self.messages, self.calls = messages, []

    def list(self):
        self.calls.append(("LIST",))
        return "OK", [b'(\\All \\HasNoChildren) "/" "[Gmail]/All Mail"',
                      b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Enviados"']

    def select(self, box, readonly=False):
        self.calls.append(("SELECT", box, readonly))
        return "OK", [b"1"]

    def uid(self, cmd, *args):
        self.calls.append(("UID", cmd) + args)
        if cmd == "SEARCH":
            return "OK", [" ".join(str(u) for u in self.messages).encode()]
        if cmd == "FETCH":
            uid = int(args[0])
            return "OK", [(f"{uid} (UID {uid} BODY[] {{1}}".encode(), self.messages[uid]), b")"]
        raise AssertionError(f"unexpected UID {cmd}")

    def logout(self):
        self.calls.append(("LOGOUT",))


class Mail(unittest.TestCase):
    def test_imap_is_read_only_and_normalises_in_ist(self):
        fake = FakeImap({7: RFC822})
        out = inv.imap_sent_mail("someone02@gmail.com", 30, conn_factory=lambda h, u, p: fake,
                                 pw_fn=lambda inbox: "pw")
        self.assertEqual(fake.calls[1], ("SELECT", '"[Gmail]/Enviados"', True))   # \Sent, any language
        searches = [c for c in fake.calls if c[:2] == ("UID", "SEARCH")]
        self.assertEqual([c[2] for c in searches], ["X-GM-RAW", "X-GM-RAW"])
        self.assertIn("wise.com/pay/r newer_than:30d", searches[0][3])
        self.assertTrue(all(c[3] == "(BODY.PEEK[])" for c in fake.calls if c[:2] == ("UID", "FETCH")))
        self.assertEqual(fake.calls[-1], ("LOGOUT",))
        m = out[0]
        self.assertEqual((m["mailbox"], m["msg_id"], m["sent_at"], m["sent_on"], m["attachments"]),
                         ("inbox02", "m-2@mail.example", "2026-12-04 00:02:27", "2026-12-04",
                          ["INV-2627-099.pdf"]))
        self.assertEqual(inv.links_in(m["text"]), [NEW, PREV])        # the plain part, not the html too
        self.assertEqual(inv.recipients(m["to"], m["cc"]), ["alex@client-h.example", "mia@client-h.example"])
        with self.assertRaises(inv.MailboxSkip):
            inv.imap_sent_mail("someone02@gmail.com", 30, conn_factory=lambda *a: fake, pw_fn=lambda i: None)

    def test_html_only_mail_keeps_link_targets_and_quotes(self):
        h = (f'<div>here\'s the invoice <a href="https://wise.com/pay/r/{NEW}">this link</a></div>'
             f'<blockquote class="gmail_quote">old: <a href="https://wise.com/pay/r/{PREV}">x</a></blockquote>')
        own, quoted = inv.split_quoted(inv.html_to_text(h))
        self.assertEqual((inv.links_in(own), inv.links_in(quoted)), ([NEW], [PREV]))

    def test_gmail_api_reads_sent_mail_and_dates_in_ist(self):
        import base64
        queries = []

        def _list(tok, q, page_token=None):
            queries.append(q)
            return {"messages": [{"id": "g1"}]} if "wise.com" in q else {"messages": [{"id": "g1"}, {"id": "g2"}]}

        def _get(tok, mid):
            body = base64.urlsafe_b64encode(ISSUE_TEXT.encode()).decode()
            ts = int(datetime(2026, 12, 3, 22, 0, tzinfo=timezone.utc).timestamp() * 1000)  # 03:30 IST next day
            return {"id": mid, "internalDate": str(ts),
                    "payload": {"mimeType": "multipart/mixed", "headers": [
                        {"name": "Subject", "value": "Invoice for the period nov 9 - nov 22"},
                        {"name": "To", "value": "Billing <billing@client-c.example>"},
                        {"name": "Message-ID", "value": f"<{mid}@mail.example>"}],
                        "parts": [{"mimeType": "text/plain", "body": {"data": body}},
                                  {"mimeType": "application/pdf", "filename": "INV-2627-095.pdf",
                                   "body": {"attachmentId": "a"}}]}}
        out = inv.gmail_sent_mail(120, _token=lambda: "tok", _list=_list, _get=_get)
        self.assertEqual(queries, ['in:sent "wise.com/pay/r" newer_than:120d',
                                   "in:sent subject:invoice newer_than:120d"])
        self.assertEqual([m["msg_id"] for m in out], ["g1@mail.example", "g2@mail.example"])   # once each
        self.assertEqual((out[0]["mailbox"], out[0]["sent_on"], out[0]["attachments"]),
                         ("contact@", "2026-12-04", ["INV-2627-095.pdf"]))

    def test_one_unreadable_mailbox_does_not_stop_the_others(self):
        def gmail(days):
            raise RuntimeError("Gmail not connected")
        mails, problems = inv.collect_mail(30, gmail=gmail, imap=lambda inbox, days: [mail("s", "t")],
                                           inboxes=["someone02@gmail.com"])
        self.assertEqual((len(mails), problems[0][0]), (1, "contact@"))
        self.assertEqual(inv.mailbox_label("someone02@gmail.com"), "inbox02")


# ══════════════════════════════════════════════════════════════════════════════
class Base(unittest.TestCase):
    def setUp(self):
        self.conn = inv.memory_db()

    def tearDown(self):
        self.conn.close()

    def row(self, iid):
        r = self.conn.execute("SELECT * FROM invoices WHERE id=?", (iid,)).fetchone()
        return dict(r) if r else None

    def ingest(self, *mails):
        rep = inv.ingest(self.conn, list(mails), reg=REG, now=NOW)
        self.conn.commit()
        return rep

    def apply(self, pages, today=TODAY):
        rep = inv.apply_pages(self.conn, {inv.invoice_id(k): inv.parse_pay_page(v) for k, v in pages.items()},
                              today=today, now=NOW)
        for k in pages:
            inv.upsert(self.conn, inv.invoice_id(k), inv.derive(self.conn, inv.invoice_id(k), reg=REG), now=NOW)
        return rep

    def invoice(self, link, *, issued="2026-11-01", state="closed", reason="paid", amount=None, ccy="USD",
                client="client-c", no=None, due=None, wise_issued=None, closed_seen=None, billed=None):
        self.conn.execute(
            "INSERT INTO invoices (id, provider, url, client_id, billed_to, invoice_no, issued_on, due_on,"
            " wise_issued_on, amount_minor, currency, state, closed_reason, closed_seen_on, first_seen_at,"
            " updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'x','x')",
            (inv.invoice_id(link), "wise", inv.link_url(link), client, billed, no, issued,
             due or inv._plus_days(issued, 7), wise_issued, amount, ccy, state,
             reason if state == "closed" else None, closed_seen))

    def receipt(self, key, day, minor, desc, ccy="USD"):
        self.conn.execute(
            "INSERT INTO transactions (canonical_key, source, category, pnl_bucket, amount_minor,"
            " amount_base_minor, currency, creation_dt, description) VALUES (?,?,?,?,?,?,?,?,?)",
            (key, "Wise-mail", "income", "revenue", minor, minor if ccy == "USD" else None, ccy, day, desc))


class Ingest(Base):
    def test_the_earliest_email_is_the_issue_date_whatever_order_mail_is_read_in(self):
        later = mail("Invoice for the period 11/16- 11/29 nov", REMINDER_TEXT, sent="2026-12-04 00:02:27", msg_id="m2")
        earlier = mail("invoice for the period 11/2 - 11/15", ISSUE_TEXT, sent="2026-11-17 12:57:16", msg_id="m1")
        self.ingest(later)                                            # a narrow window saw only the reminder
        r = self.row(inv.invoice_id(PREV))
        self.assertEqual((r["issued_on"], r["first_msg_id"], r["state"]), ("2026-12-04", "m2", "unknown"))
        self.assertIn("older than the scan window", r["note"])
        rep = self.ingest(earlier)                                    # a wider one finds the issue email
        r = self.row(inv.invoice_id(PREV))
        self.assertEqual((r["issued_on"], r["due_on"], r["first_msg_id"], r["period_label"], r["note"]),
                         ("2026-11-17", "2026-11-24", "m1", "11/2 - 11/15", None))
        self.assertEqual(rep["updated"], [inv.invoice_id(PREV)])
        new = self.row(inv.invoice_id(NEW))
        self.assertEqual((new["issued_on"], new["period_label"], new["client_id"], new["billed_to"], new["mailbox"]),
                         ("2026-12-04", "11/16 - 11/29", "client-h", "alex@client-h.example", "inbox02"))

    def test_rescanning_is_idempotent(self):
        m = [mail("invoice for the period 11/2 - 11/15", ISSUE_TEXT, sent="2026-11-17 12:57:16", msg_id="m1"),
             mail("Invoice for the period 11/16- 11/29 nov", REMINDER_TEXT, msg_id="m2")]
        self.ingest(*m)
        before = [tuple(r) for r in self.conn.execute("SELECT * FROM invoices ORDER BY id")]
        rep = self.ingest(*m)
        self.assertEqual((rep["inserted"], rep["updated"]), ([], []))
        self.assertEqual([tuple(r) for r in self.conn.execute("SELECT * FROM invoices ORDER BY id")], before)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM invoice_mails").fetchone()[0], 3)

    def test_attribution_is_the_registry_or_nothing(self):
        self.ingest(mail("Invoice for the period 10/26 - 11/8", f"https://wise.com/pay/r/{NEW}",
                         to="Abel <billing@client-c.example>", cc="Team <team@etherwise.io>", msg_id="a"),
                    mail("Invoice for the period 10/26 - 11/8", f"https://wise.com/pay/r/{PREV}",
                         to="Someone <someone@stranger.example>", msg_id="b"),
                    mail("Invoices", f"https://wise.com/pay/r/{OLD}",
                         to="a@client-a.example, h@client-h.example", msg_id="c"))
        c, s, two = (self.row(inv.invoice_id(x)) for x in (NEW, PREV, OLD))
        self.assertEqual((c["client_id"], c["billed_to"]), ("client-c", "billing@client-c.example"))
        self.assertEqual((s["client_id"], s["billed_to"]), (None, "someone@stranger.example"))
        self.assertEqual(two["client_id"], None)
        self.assertIn("different clients", two["note"])
        # the Wise invoice's customer name decides only when no recipient does
        self.apply({PREV: open_page(customer="Client H Holdings LLC")})
        self.assertEqual(self.row(inv.invoice_id(PREV))["client_id"], "client-h")

    def test_an_invoice_subject_without_a_link_is_reported_not_tracked(self):
        rep = self.ingest(mail("Invoice for the period 9/28 - 10/11", "Please find the attached invoice.",
                               attachments=["INV-2627-079.pdf"]))
        self.assertEqual(rep["untracked"][0]["invoice_nos"], ["INV-2627-079"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0], 0)


class Pages(Base):
    def setUp(self):
        super().setUp()
        self.ingest(mail("invoice for the period 11/2 - 11/15", ISSUE_TEXT, sent="2026-11-17 12:57:16",
                         msg_id="m1", attachments=["INV-2627-091.pdf"]))
        self.iid = inv.invoice_id(PREV)

    def test_the_amount_is_captured_while_open_and_kept_after_it_closes(self):
        self.assertEqual(self.row(self.iid)["invoice_no"], "INV-2627-091")       # from the PDF, for now
        self.apply({PREV: open_page()})
        r = self.row(self.iid)
        self.assertEqual((r["state"], r["amount_minor"], r["currency"], r["invoice_no"], r["customer_name"],
                          r["wise_issued_on"], r["wise_due_on"], r["state_checked_at"]),
                         ("open", 191400, "USD", "INV-2627-092", "Client H Holdings LLC", "2026-11-17",
                          "2026-11-24", "2026-12-04 06:00:00"))
        self.assertIn("Wise numbers it INV-2627-092", r["note"])
        self.assertEqual(inv.to_check(self.conn), [(self.iid, inv.link_url(PREV))])
        rep = self.apply({PREV: PAID}, today="2026-12-05")
        r = self.row(self.iid)
        self.assertEqual((r["state"], r["closed_reason"], r["amount_minor"], r["closed_seen_on"]),
                         ("closed", "paid", 191400, "2026-12-05"))
        self.assertEqual(rep["closed"], [{"id": self.iid, "reason": "paid", "was": "open"}])
        self.assertEqual(inv.to_check(self.conn), [])                 # a close with a reason is final
        rep = self.apply({PREV: open_page()})                         # Wise reusing an id: never reopened
        self.assertEqual((rep["reopened"][0]["was"], self.row(self.iid)["state"]), ("paid", "closed"))

    def test_a_failed_or_unrecognised_read_keeps_the_last_state(self):
        self.apply({PREV: open_page()})
        inv.apply_pages(self.conn, {self.iid: {"error": "GET -> HTTP 500"}}, today=TODAY, now=NOW)
        r = self.row(self.iid)
        self.assertEqual((r["state"], r["amount_minor"], r["check_error"]), ("open", 191400, "GET -> HTTP 500"))
        self.apply({PREV: error_page("payment-request.status.expired")})
        r = self.row(self.iid)
        self.assertEqual(r["state"], "open")
        self.assertIn("has not met", r["check_error"])
        self.apply({PREV: open_page(amount="2000")})                  # edited on Wise while open
        r = self.row(self.iid)
        self.assertEqual((r["amount_minor"], r["check_error"]), (200000, None))
        self.assertIn("amount changed", r["note"])

    def test_cancelled_and_foreign_links_are_not_owed(self):
        self.apply({PREV: INVALIDATED})
        self.assertEqual((self.row(self.iid)["state"], self.row(self.iid)["closed_reason"]), ("closed", "invalidated"))
        self.ingest(mail("x", f"https://wise.com/pay/r/{OLD}", msg_id="m9"))
        self.apply({OLD: open_page(who="Somebody Else")})
        self.assertEqual(self.row(inv.invoice_id(OLD))["state"], "foreign")
        self.assertEqual(inv.owed(self.conn, TODAY)["invoices"], [])
        self.assertEqual(inv.to_check(self.conn), [])

    def test_open_links_are_read_first_then_the_newest(self):
        self.ingest(mail("a", f"https://wise.com/pay/r/{OLD}", sent="2026-10-01 10:00:00", msg_id="o"),
                    mail("b", f"https://wise.com/pay/r/{NEW}", sent="2026-12-01 10:00:00", msg_id="n"))
        self.apply({OLD: open_page()})
        self.assertEqual([i for i, _ in inv.to_check(self.conn)],
                         [inv.invoice_id(OLD), inv.invoice_id(NEW), self.iid])

    def test_the_run_holds_no_transaction_across_the_network(self):
        seen = []

        def fetch(url):
            seen.append(self.conn.in_transaction)
            return {inv.link_url(NEW): open_page(amount="1254.44"), inv.link_url(PREV): RATE_LIMITED}[url]
        rep = inv.run(self.conn, [mail("Invoice for the period 11/16- 11/29 nov", REMINDER_TEXT, msg_id="m2")],
                      reg=REG, today=TODAY, now=NOW, fetch=fetch, sleep=lambda s: None, delay=0)
        self.assertEqual(seen, [False, False])                       # newest first: NEW, then PREV
        self.assertEqual((rep["rate_limited"], rep["not_read"]), (True, [self.iid]))
        self.assertEqual(self.row(self.iid)["state"], "unknown")      # rate-limited: untouched
        self.assertIsNone(self.row(self.iid)["check_error"])
        self.assertEqual((self.row(inv.invoice_id(NEW))["state"], self.row(inv.invoice_id(NEW))["amount_minor"]),
                         ("open", 125444))
        rep = inv.run(self.conn, [], reg=REG, today=TODAY, now=NOW, read_links=False)
        self.assertEqual(rep["targets"], 0)


class Ledger(Base):
    def match(self, who=None, **kw):
        rep = inv.match_payments(self.conn, who=who or self.who, now=NOW, **kw)
        return rep

    @staticmethod
    def who(row):
        d = row["description"] or ""
        return ("client-h" if "Client H" in d else "client-c" if "Consulting Example" in d
                else "client-a" if "Client A" in d else None)

    def test_by_invoice_number_then_by_client_and_amount(self):
        self.invoice(NEW, client="client-h", amount=191400, no="INV-2627-092", issued="2026-11-17")
        self.invoice(PREV, client="client-c", amount=605050, issued="2026-11-25")
        self.receipt("w:1", "2026-11-28", 191400, "Received money from Client H Holdings LLC with reference INV-2627-092")
        self.receipt("w:2", "2026-12-01", 604000, "Received money from Consulting Example B.V. with reference 11477447-1")
        rep = self.match()
        self.assertEqual([(m["id"], m["receipt"], m["paid_on"], m["how"]) for m in rep["matched"]],
                         [(inv.invoice_id(NEW), "w:1", "2026-11-28", "invoice number"),
                          (inv.invoice_id(PREV), "w:2", "2026-12-01", "client and amount (within 1%)")])
        self.assertEqual((self.row(inv.invoice_id(PREV))["paid_txn_key"], self.row(inv.invoice_id(PREV))["paid_on"]),
                         ("w:2", "2026-12-01"))

    def test_a_receipt_is_never_reused_and_the_oldest_invoice_goes_first(self):
        self.invoice(NEW, amount=300000, issued="2026-11-08")
        self.invoice(PREV, amount=300000, issued="2026-11-01")
        self.receipt("w:1", "2026-11-10", 300000, "Received money from Consulting Example B.V. with reference r1")
        rep = self.match()
        self.assertEqual([(m["id"], m["receipt"]) for m in rep["matched"]], [(inv.invoice_id(PREV), "w:1")])
        self.assertEqual([u["id"] for u in rep["unmatched"]], [inv.invoice_id(NEW)])
        self.assertEqual(self.match()["matched"], [])                 # still nothing to give it
        self.receipt("w:2", "2026-11-20", 300000, "Received money from Consulting Example B.V. with reference r2")
        self.assertEqual([(m["id"], m["receipt"]) for m in self.match()["matched"]], [(inv.invoice_id(NEW), "w:2")])
        with self.assertRaises(sqlite3.IntegrityError):               # the law, in the schema
            self.conn.execute("UPDATE invoices SET paid_txn_key='w:1' WHERE id=?", (inv.invoice_id(NEW),))

    def test_what_is_never_a_match(self):
        self.invoice(NEW, amount=100000, issued="2026-11-10")                       # receipt predates it
        self.invoice(PREV, amount=100000, issued="2026-11-01", client="client-h", no="INV-2627-100")
        self.invoice(OLD, amount=100000, issued="2026-11-01", reason="invalidated")  # cancelled
        self.invoice(FIX, amount=None, issued="2026-11-01")                          # no amount, no number
        self.receipt("w:early", "2026-11-05", 100000, "Received money from Consulting Example B.V. with reference a")
        self.receipt("w:other", "2026-11-12", 100000, "Received money from Client H Holdings LLC with reference INV-2627-099")
        self.receipt("w:far", "2026-11-12", 98000, "Received money from Consulting Example B.V. with reference b")
        rep = self.match()
        self.assertEqual(rep["matched"], [])
        self.assertEqual(sorted(u["id"] for u in rep["unmatched"]),
                         sorted(inv.invoice_id(x) for x in (NEW, PREV, FIX)))  # the cancelled one is not even asked

    def test_wises_earlier_issue_date_widens_the_window_and_a_short_receipt_is_reported(self):
        self.invoice(NEW, amount=65000, issued="2026-11-09", wise_issued="2026-10-31", client="client-a")
        self.receipt("w:1", "2026-11-03", 65000, "Received money from Client A Ltd with reference x")
        self.assertEqual(self.match()["matched"][0]["receipt"], "w:1")
        self.invoice(PREV, amount=100000, issued="2026-11-01", client="client-h", no="INV-2627-101")
        self.receipt("w:half", "2026-11-12", 50000, "Received money from Client H Holdings LLC with reference INV-2627-101")
        rep = self.match()
        self.assertEqual(rep["ref_amount_mismatch"][0]["receipts"], ["w:half"])
        self.assertEqual(rep["matched"], [])

    def test_an_open_invoice_paid_by_transfer_naming_its_number_closes(self):
        # his rule, 5 Dec 2026: Adelye paid #085 by bank transfer with
        # "reference INV-2627-085" — the Wise link never used, so it read open
        self.invoice(NEW, state="open", amount=65000, no="INV-2627-085", issued="2026-11-09", client="client-a")
        self.invoice(PREV, state="open", amount=65000, no="INV-2627-106", issued="2026-12-04", client="client-a")
        self.receipt("w:085", "2026-12-04", 65000, "Received money from Client A Ltd with reference INV-2627-085")
        rep = inv.close_paid_by_reference(self.conn, today="2026-12-05", now=NOW)
        self.assertEqual([(c["id"], c["receipt"], c["paid_on"]) for c in rep["closed"]],
                         [(inv.invoice_id(NEW), "w:085", "2026-12-04")])
        r = self.row(inv.invoice_id(NEW))
        self.assertEqual((r["state"], r["closed_reason"], r["closed_seen_on"], r["paid_txn_key"], r["paid_on"]),
                         ("closed", "paid", "2026-12-05", "w:085", "2026-12-04"))
        self.assertIn("paid by transfer", r["note"])
        self.assertEqual(self.row(inv.invoice_id(PREV))["state"], "open")      # the same client's next one stays owed
        self.assertEqual([i["id"] for i in inv.owed(self.conn, "2026-12-05")["invoices"]], [inv.invoice_id(PREV)])
        self.assertNotIn(inv.invoice_id(NEW), [i for i, _ in inv.to_check(self.conn)])   # final: never re-read
        rep = inv.apply_pages(self.conn, {inv.invoice_id(NEW): inv.parse_pay_page(open_page(amount="650"))},
                              today="2026-12-06", now=NOW)                     # the unused link still reads open
        self.assertEqual((rep["reopened"][0]["was"], self.row(inv.invoice_id(NEW))["state"]), ("paid", "closed"))
        self.assertEqual(self.match()["matched"], [])                          # nothing left for the matcher

    def test_paid_by_transfer_needs_the_number_the_amount_and_an_unused_later_receipt(self):
        self.invoice(NEW, state="open", amount=100000, no="INV-2627-110", issued="2026-11-20", client="client-h")
        self.invoice(PREV, state="open", amount=100000, no="INV-2627-111", issued="2026-11-20", client="client-h")
        self.invoice(OLD, state="open", amount=100000, no="INV-2627-112", issued="2026-11-20", client="client-h")
        self.invoice(FIX, state="open", amount=100000, no="INV-2627-113", issued="2026-11-20", client="client-h")
        self.receipt("w:half", "2026-11-25", 50000, "Received money from Client H Holdings LLC with reference INV-2627-110")
        self.receipt("w:early", "2026-11-10", 100000, "Received money from Client H Holdings LLC with reference INV-2627-111")
        self.receipt("w:near", "2026-11-25", 100000, "Received money from Client H Holdings LLC with reference INV-2627-1120")
        self.receipt("w:taken", "2026-11-26", 100000, "Received money from Client H Holdings LLC with reference INV-2627-113")
        self.conn.execute("INSERT INTO invoices (id, provider, url, invoice_no, issued_on, amount_minor, currency,"
                          " state, closed_reason, paid_txn_key, first_seen_at, updated_at)"
                          " VALUES ('x', 'wise', 'u', 'INV-2627-099', '2026-11-01', 100000, 'USD', 'closed',"
                          " 'paid', 'w:taken', 'x', 'x')")                     # a receipt pays ONE invoice
        rep = inv.close_paid_by_reference(self.conn, today="2026-12-05", now=NOW)
        self.assertEqual(rep["closed"], [])
        self.assertEqual([(m["id"], m["receipts"]) for m in rep["amount_mismatch"]],
                         [(inv.invoice_id(NEW), ["w:half"])])                  # named at another amount: reported
        self.assertEqual({self.row(inv.invoice_id(x))["state"] for x in (NEW, PREV, OLD, FIX)}, {"open"})

    def test_paid_but_not_in_the_ledger_after_the_grace(self):
        self.invoice(NEW, amount=100000, closed_seen="2026-11-20")
        self.invoice(PREV, amount=100000, closed_seen="2026-12-02")
        self.invoice(OLD, amount=None, closed_seen="2026-11-01")
        late = inv.paid_not_in_ledger(self.match()["unmatched"], today=TODAY)
        self.assertEqual([u["id"] for u in late], [inv.invoice_id(NEW)])


class Owed(Base):
    def test_aging_and_totals(self):
        self.invoice(NEW, state="open", amount=125444, issued="2026-12-04", client="client-h")
        self.invoice(PREV, state="open", amount=191400, issued="2026-11-17", client="client-h")
        self.invoice(OLD, state="open", amount=65000, issued="2026-10-01", client="client-a")
        self.invoice(FIX, state="open", amount=10000, issued="2026-08-01", client=None, billed="x@stranger.example")
        self.invoice("EurEurEurEur001", state="open", amount=50000, ccy="EUR", issued="2026-11-30")
        self.invoice("ClosedClosed001", amount=99900, issued="2026-11-01")
        self.invoice("UnreadUnread001", state="unknown", issued="2026-12-01")
        for i, day in enumerate(("2026-11-17", "2026-12-04")):
            self.conn.execute("INSERT INTO invoice_mails (invoice_id, msg_id, mailbox, sent_at, sent_on, own,"
                              " first_in_mail, first_seen_at) VALUES (?,?,?,?,?,1,?,'x')",
                              (inv.invoice_id(PREV), f"m{i}", "inbox02", day + " 10:00:00", day, int(i == 0)))
        o = inv.owed(self.conn, TODAY)
        got = {i["id"]: (i["days_outstanding"], i["days_late"], i["bucket"]) for i in o["invoices"]}
        self.assertEqual(got, {inv.invoice_id(NEW): (0, 0, "not due"),
                               inv.invoice_id(PREV): (17, 10, "1-30"),
                               inv.invoice_id(OLD): (64, 57, "31-60"),
                               inv.invoice_id(FIX): (125, 118, "90+"),
                               "wise:EurEurEurEur001": (4, 0, "not due")})
        self.assertEqual(o["totals"]["USD"]["amount_minor"], 125444 + 191400 + 65000 + 10000)
        self.assertEqual(o["totals"]["USD"]["buckets"],
                         {"not due": 125444, "1-30": 191400, "31-60": 65000, "61-90": 0, "90+": 10000})
        self.assertEqual(o["totals"]["EUR"], {"amount_minor": 50000, "count": 1,
                                              "buckets": {"not due": 50000, "1-30": 0, "31-60": 0,
                                                          "61-90": 0, "90+": 0}})
        self.assertEqual([(c["client_id"], c["amount_minor"], c["count"]) for c in o["by_client"]][:2],
                         [("client-h", 316844, 2), ("client-a", 65000, 1)])
        prev = [i for i in o["invoices"] if i["id"] == inv.invoice_id(PREV)][0]
        self.assertEqual((prev["reminders"], prev["last_sent_on"]), (1, "2026-12-04"))
        self.assertEqual([u["id"] for u in o["unverified"]], ["wise:UnreadUnread001"])
        self.assertNotIn("wise:ClosedClosed001", got)
        self.assertEqual([inv.aging_bucket(d) for d in (-3, 0, 1, 30, 31, 60, 61, 90, 91)],
                         ["not due", "not due", "1-30", "1-30", "31-60", "31-60", "61-90", "61-90", "90+"])


# ══════════════════════════════════════════════════════════════════════════════
def _migrate_without_051(path):
    """A database as the live one was before 051 was released (4 Dec 2026):
    every other migration applied, 051's tables and its version row absent."""
    db.migrate(path)
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("DROP TABLE IF EXISTS invoice_mails")
        conn.execute("DROP TABLE IF EXISTS invoices")
        conn.execute("DELETE FROM schema_migrations WHERE version = '051_invoices'")
        conn.commit()
    finally:
        conn.close()


class Schema(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="inv-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_051_lives_in_exactly_one_place(self):
        """Staged until released together with `python3 -m core.db`: an
        unapplied .sql in core/migrations/ makes runner.run_task refuse EVERY
        task on the live database."""
        released = db.MIGRATIONS_DIR / "051_invoices.sql"
        self.assertNotEqual(released.exists(), inv.STAGED_MIGRATION.exists())
        self.assertEqual(inv.STAGED_MIGRATION.parent.name, "staged")

    def test_ensure_schema_on_a_scratch_database_and_require_schema_on_a_bare_one(self):
        bare = self.tmp / "bare.db"
        _migrate_without_051(bare)
        with db.connect(bare) as conn:
            with self.assertRaisesRegex(inv.SchemaMissing, "051_invoices"):
                inv.require_schema(conn, bare)
        full = self.tmp / "full.db"
        inv.ensure_schema(full)
        inv.ensure_schema(full)                                       # idempotent
        with db.connect(full) as conn:
            inv.require_schema(conn, full)
            self.assertIn("051_invoices", db.applied_migrations(conn))

    def test_the_dry_run_database_copies_only_revenue(self):
        live = self.tmp / "live.db"
        db.migrate(live)
        with db.connect(live) as conn:
            for key, bucket in (("r1", "revenue"), ("c1", "cost")):
                conn.execute("INSERT INTO transactions (record_id, canonical_key, pnl_bucket, amount_minor,"
                             " creation_dt) VALUES (?,?,?,100,'2026-11-01')", (key, key, bucket))
        mem = inv.memory_db(ledger_from=db.connect(live))
        self.assertEqual([r[0] for r in mem.execute("SELECT canonical_key FROM transactions")], ["r1"])
        self.assertTrue(inv.has_schema(mem))


class TheBin(unittest.TestCase):
    def _mod(self):
        loader = importlib.machinery.SourceFileLoader("finv", str(ROOT / "bin" / "finance-invoices"))
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("finv", loader))
        loader.exec_module(mod)
        return mod

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="inv-bin-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.live = self.tmp / "live.db"
        _migrate_without_051(self.live)                               # no 051: like the live DB before 4 Dec
        conn = db.connect(self.live)
        conn.execute("INSERT INTO transactions (record_id, canonical_key, source, category, pnl_bucket,"
                     " amount_minor, amount_base_minor, currency, creation_dt, description)"
                     " VALUES ('w1','w:1','Wise-mail','income','revenue',191400,191400,'USD','2026-11-28',"
                     " 'Received money from Client H Holdings LLC with reference INV-2627-092')")
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.close()

    def _fingerprint(self):
        conn = sqlite3.connect(str(self.live))
        try:
            tables = sorted(r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"))
            runs = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
        finally:
            conn.close()
        return hashlib.sha256(self.live.read_bytes()).hexdigest(), tables, runs

    def test_the_dry_run_writes_nothing_to_the_live_database(self):
        mod = self._mod()
        before = self._fingerprint()
        pages = {inv.link_url(NEW): open_page(amount="1254.44", no="INV-2627-097"), inv.link_url(PREV): PAID}

        def collect(days):
            self.assertEqual(days, inv.FIRST_RUN_DAYS)
            return [mail("Invoice for the period 11/16- 11/29 nov", REMINDER_TEXT, msg_id="m2")], []
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(inv, "LINK_DELAY_SECONDS", 0):
            res = mod.dry_run(SimpleNamespace(days=None, no_fetch=False), db_path=self.live, collect=collect,
                              fetch=lambda url: pages[url], reg=REG, now=NOW)
        self.assertEqual(self._fingerprint(), before)
        self.assertNotIn("invoices", before[1])
        text = out.getvalue()
        self.assertIn("WOULD WRITE: 2 invoice(s)", text)
        self.assertIn("1,254.44 USD", text)
        self.assertEqual(res["owed"]["totals"]["USD"]["amount_minor"], 125444)
        # the closed one was first seen closed: no amount, so no receipt is claimed for it
        self.assertEqual(res["report"]["match"]["matched"], [])

    def test_the_real_run_stops_before_any_network_without_051(self):
        mod = self._mod()
        with mock.patch.object(inv, "collect_mail", side_effect=AssertionError("network touched")):
            with self.assertRaises(inv.SchemaMissing):
                mod._live(SimpleNamespace(db_path=self.live), SimpleNamespace(days=None, no_fetch=True))

    def test_receipts_are_attributed_the_way_the_clients_tab_does_it(self):
        mod = self._mod()
        with sqlite3.connect(str(self.live)) as conn:
            conn.row_factory = sqlite3.Row
            who = mod.receipt_client(REG, conn)
            row = dict(conn.execute("SELECT * FROM transactions WHERE canonical_key='w:1'").fetchone())
        self.assertEqual(who(row), "client-h")
        self.assertIsNone(who(dict(row, description="Received money from Nobody We Know with reference z")))

    def test_the_plist_is_proposed_not_installed(self):
        # proposed until he loads it; installed (launchd/) from 4 Dec 2026
        p = next(q for q in (ROOT / "launchd" / "io.etherwise.v3.finance-invoices.plist",
                             ROOT / "launchd" / "proposed" / "io.etherwise.v3.finance-invoices.plist") if q.exists())
        doc = plistlib.loads(p.read_bytes())
        self.assertEqual(doc["Label"], "io.etherwise.v3.finance-invoices")
        self.assertEqual(doc["ProgramArguments"][-1], "bin/finance-invoices")
        self.assertEqual(doc["StartCalendarInterval"], [{"Hour": 6, "Minute": 35}, {"Hour": 18, "Minute": 35}])
        self.assertFalse(doc["RunAtLoad"])
        self.assertEqual(sum(q.exists() for q in (ROOT / "launchd" / p.name,
                                                  ROOT / "launchd" / "proposed" / p.name)), 1)


if __name__ == "__main__":
    unittest.main()
