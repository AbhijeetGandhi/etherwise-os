"""Sales — "Where's the next client?" (the cockpit redesign, phase 3, 2026-12-05 —
modules/cockpit/sales.py, sections/lifecycle.js + sections/sales_views.js).

Pins what he asked for and the laws it lives under:
  * ONE board of deals, every channel, one card per COMPANY, placed by EVIDENCE
    read at request time (a reply, a call, a contract, the first payment) —
    never a dropdown, never a write;
  * existing clients and non-buyers never count as leads (the 4 Dec finding:
    seven CCOH rows and a GST helpdesk ticket among 11 "new leads");
  * the proposal / reply figures are Home's (home._sales), and the rows behind
    each weekly bar are exactly the bar's count;
  * drafts ready = Upwork › Jobs › Drafts to review, same predicate and window;
  * the doctor gate holds the board back on RED; LinkedIn's pause and as-of are
    said, never read as live; nothing on the page sends; every old
    #/pipeline?view= id still lands.
No network: the Money rows, the registry and the funnel's money are fixtures.
"""
from __future__ import annotations

import hashlib
import inspect
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from core import config, db, registry
from modules.cockpit import data, home, sales as SL

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "modules" / "cockpit" / "static"
TODAY = "2026-12-05"
LOW = config.CLICKUP_LISTS["low"]
HOT = config.CLICKUP_LISTS["hot"]

REG = registry.loads_registry("""\
clients:
  -
    id: oldco
    name: OldCo
    aliases:
      - "Olga Old, OldCo"
  -
    id: acme-health
    name: Acme Health
    emails:
      - acmehealth.com
  -
    id: newwin
    name: NewWin
    aliases:
      - "Nina New, NewWin"
  -
    id: cradle
    name: Cradle Co
    emails:
      - cradle.co
  -
    id: hipp
    name: Hipp
    found_via: referral
    referred_by: oldco
  -
    id: prosp
    name: Prospect Inc
    kind: prospect
    emails:
      - prospect.io
  -
    id: stale
    name: Stale Prospect
    kind: prospect
    emails:
      - stale.io
""")


def _r(dt, u, w=None, b="revenue", s="Wise-mail", d="payment"):
    row = {"dt": dt, "m": dt[:7], "cm": dt[:7], "b": b, "u": u, "s": s, "t": "", "d": d}
    if w:
        row["w"] = w
    return row


TX = [
    _r("2026-03-10", 1000.0, "OldCo"),                          # an existing client (before 1 Aug)
    _r("2026-10-10", 500.0, "NewWin", s="Upwork-MCP"),          # NewWin's FIRST payment: Won
    _r("2026-11-10", 700.0, "NewWin", s="Upwork-MCP"),
    _r("2026-05-01", 300.0, "Cradle Co", s="PayPal-mail"),      # a client since May
    _r("2025-09-02", 200.0, "Hipp"),                            # a referral client
    _r("2026-11-15", -900.0, None, b="payroll", s="IDFC"),      # not revenue
]
MONEY = {"rows": TX, "count": len(TX)}


def _seed(path: Path) -> None:
    now = "2026-12-04 10:00:00"
    with db.connect(path) as c:
        def prop(pid, sent, kind, company, *, room=None, replied=0, hired=0, did=None, up="Activated", reason=None,
                 status="Interview", modified=None, rl=None, title="A job"):
            c.execute("INSERT INTO proposal_outcomes (proposal_id, sent_dt, kind, job_id, job_title, job_url,"
                      " client_company, room_id, room_created_dt, replied, reply_lag_h, hired, client_did,"
                      " upwork_status, status_reason, source) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'test')",
                      (pid, sent, kind, "job-" + pid, title, "https://www.upwork.com/jobs/~02" + pid, company, room,
                       sent if room else None, replied, rl, hired, did, up, reason))
            c.execute("INSERT INTO proposals (id, status, upwork_status, status_reason, created_dt, modified_dt,"
                      " client_company, thread_id) VALUES (?,?,?,?,?,?,?,?)",
                      (pid, status, up, reason, sent, modified or sent, company, room))
        # Zak: an invitation, a live interview, both sides wrote, a call came up
        prop("p-zak", "2026-12-01T08:58:33.620Z", "invite", "Zak Mahaufer, Zak LLC", room="room_zak", replied=1,
             did="interviewed", rl=0.4, title="AI Bot Integrations")
        c.execute("INSERT INTO threads (id, room_name, room_type, proposal_id) VALUES"
                  " ('room_zak','Zak Mahaufer, Zak LLC','INTERVIEW','p-zak')")
        for i, (d, dt, msg) in enumerate((("inbound", "2026-12-01T09:23:00Z", "Hi, thanks for applying"),
                                          ("outbound", "2026-12-01T10:05:00Z", "Happy to hop on a quick call"))):
            c.execute("INSERT INTO messages (id, thread_id, message, created_dt, direction) VALUES (?,?,?,?,?)",
                      (f"m-zak-{i}", "room_zak", msg, dt, d))
        # Sol Rebel: wrote back, then Upwork says they hired someone else (10 Oct)
        prop("p-sol", "2026-10-07T23:45:08Z", "cold", "Randy Batchelor, Sol Rebel Power Systems", room="room_sol",
             replied=1, did="hired_other", up="Archived", reason="All positions filled", status="Lost",
             modified="2026-10-10T01:16:24+00:00", rl=24.5)
        c.execute("INSERT INTO threads (id, room_name, room_type, proposal_id) VALUES"
                  " ('room_sol','Randy Batchelor, Sol Rebel Power Systems','INTERVIEW','p-sol')")
        c.execute("INSERT INTO messages (id, thread_id, message, created_dt, direction) VALUES"
                  " ('m-sol','room_sol','We went another way','2026-10-09T19:34:14Z','inbound')")
        # GoneCo: closed in June — older than the 90-day Lost window
        prop("p-gone", "2026-06-01T10:00:00Z", "cold", "Bob Gone, GoneCo", room="room_gone", replied=1,
             up="Archived", reason="Job Posting Expired", status="Expired", modified="2026-06-20T00:00:00+00:00")
        # OldCo: an existing client's room is work, never a deal
        prop("p-old", "2026-11-20T10:00:00Z", "cold", "Olga Old, OldCo", room="room_old", replied=1, rl=1.0)
        # NewWin: a cold proposal won, a contract, then the first payment (10 Oct)
        prop("p-new", "2026-09-01T10:00:00Z", "cold", "Nina New, NewWin", room="room_new", replied=1, hired=1,
             did="hired_us", up="Hired", status="Won", modified="2026-09-20T10:00:00+00:00", rl=5.0)
        c.execute("INSERT INTO threads (id, room_name, room_type, proposal_id, contract_id, client_id) VALUES"
                  " ('room_new','Nina New, NewWin','INTERVIEW','p-new','C-NEW','newwin')")
        c.execute("INSERT INTO contracts (id, title, upwork_status, contract_type, start_dt, client_company,"
                  " thread_id, job_id) VALUES ('C-NEW','Automation build','ACTIVE','HOURLY',"
                  " '2026-09-20T10:00:00Z','Nina New, NewWin','room_new','job-p-new')")
        # a cold proposal nobody answered: counted on the bar, never a deal
        prop("p-quiet", "2026-11-24T10:00:00Z", "cold", "Nobody, NoCo", up="Accepted", status="")
        # Acme Health: emails, a call, an Upwork contract — no payment yet
        c.execute("INSERT INTO threads (id, room_name, room_type, contract_id, client_id) VALUES"
                  " ('room_acme','Brit Gab, Brit G','INTERVIEW','C-ACME','acme-health')")
        c.execute("INSERT INTO contracts (id, title, upwork_status, contract_type, start_dt, client_company,"
                  " thread_id) VALUES ('C-ACME','Financial Dashboard','ACTIVE','FIXED','2026-11-19T17:35:51Z',"
                  " 'Brit Gab, Brit G','room_acme')")
        leads = [
            ("dana@acmehealth.com", "Re: Updated invitation: Acme Dashboard @ Wed Nov 4, 2026 9:45pm", "2026-11-05T03:33:48+00:00", "email", "new", None),
            ("dana@acmehealth.com", "Re: Acme financial dashboards", "2026-11-11T17:12:37+00:00", "email", "new", None),
            ("dana@acmehealth.com", "Accepted: Etherwise Consultation Call (30 min) (Dana Rile)", "2026-11-11T19:47:40+00:00", "email", "new", None),
            ("dana@acmehealth.com", "Re: Acme Dashboards – Phase 1: contract sent + next steps", "2026-11-17T16:09:56+00:00", "email", "new", None),
            ("dana@acmehealth.com", "Accepted: Upwork Contract & next steps", "2026-11-17T17:34:35+00:00", "email", "new", None),
            ("dana@acmehealth.com", "Upwork Contract Next Steps", "2026-11-17T17:43:00+00:00", "email", "new", None),
            ("brit@acmehealth.com", "Re: Upwork Contract Next Steps", "2026-11-17T17:43:20+00:00", "email", "new", None),
            ("supportvo@myhqin.zohodesk.com", "Re:[## 289193 ##] I need help with scheduled visit by GST authorities", "2026-11-17T12:44:24+00:00", "email", "new", None),
            ("jane@buyerco.io", "New inquiry from Jane Roe (BuyerCo)", "2026-11-05T17:20:22+00:00", "website_form", "new", None),
            ("evan@plugotech.com", "backend ops", "2026-10-02T15:00:10+00:00", "email", "no",
             "re-judged 2026-11-02 — vendor_pitch: cold vendor pitch, no candidate match"),
            ("brandi@cradle.co", "Referral", "2026-11-02T17:41:28+00:00", "email", "new", None),
            ("jay@etherwise.io", "New case study lead: jay@etherwise.io (Work)", "2026-10-15T12:07:03+00:00", "website_form", "no",
             "re-judged 2026-11-02 — website_download: a case-study download, not an inquiry"),
        ]
        for i, (email, subj, seen, src, status, note) in enumerate(leads):
            dom = email.split("@")[1]
            snippet = f"From: {'Dana Rile' if email.startswith('dana') else 'Someone'} <{email}> Subject: {subj}"
            company = "BuyerCo" if dom == "buyerco.io" else dom.split(".")[0].title()
            c.execute("INSERT INTO leads (name, company, email, domain, source, event_id, subject, snippet, permalink,"
                      " status, note, first_seen_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (None, company, email, dom, src, f"evt:lead:{i}", subj, snippet,
                       f"https://mail.example/{i}", status, note, seen, seen))
        # a prospect the registry holds: their mail and a recorded call
        c.execute("INSERT INTO events (id, source, native_id, ts, author, subject, client_id, state, text) VALUES"
                  " ('evt:e1','email','e1','2026-11-20T10:00:00+00:00','maya@prospect.io','Re: Ai & Dashboards',"
                  " 'prosp','mapped','From: Maya P <maya@prospect.io> Subject: Re: Ai & Dashboards')")
        c.execute("INSERT INTO sources (source_type, source_ref, content_hash, client_id, title, occurred_dt, status)"
                  " VALUES ('fathom','fathom/p1','h-p1','prosp','Prospect Inc discovery','2026-11-25T15:00:00Z','done')")
        # a prospect whose last word was in August: gone quiet, under the board
        c.execute("INSERT INTO events (id, source, native_id, ts, author, subject, client_id, state, text) VALUES"
                  " ('evt:e2','email','e2','2026-08-20T10:00:00+00:00','x@stale.io','Next steps','stale','mapped',"
                  " 'From: X <x@stale.io> Subject: Next steps')")
        # drafts: the Upwork › Jobs predicate — hot, drafted, not applied, card new, last 10 days
        jobs = [("j1", 30, "2026-12-01", None, HOT), ("j2", 25, "2026-11-28", None, LOW),
                ("j3", 33, "2026-11-20", None, HOT), ("j4", 15, "2026-12-02", None, HOT),
                ("j5", 28, "2026-12-03", None, HOT), ("j6", 22, "2026-11-30", "skipped", HOT),
                ("j7", 31, "2026-12-04", "new", HOT)]
        for jid, score, scored, card, lst in jobs:
            c.execute("INSERT INTO scored_jobs (id, title, score, draft_proposal, draft_word_count, first_scored_at,"
                      " fetched_at, job_url, card_status, card_list_id, status) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (jid, f"Job {jid}", score, f"Hi, draft for {jid}.", 200, scored + "T10:00:00", scored + "T10:00:00",
                       "https://www.upwork.com/jobs/~02" + jid, card, lst, "ClickUp Created"))
        c.execute("INSERT INTO connects_history (id, event_date, kind, label, job_id, connects_delta) VALUES"
                  " ('ch1','2026-12-03','applied','Applied','j5',-16)")
        del now


class _Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sales-"))
        self.path = self.tmp / "t.db"
        db.migrate(self.path)
        _seed(self.path)
        self.money = mock.patch("modules.cockpit.data.money_transactions", return_value=MONEY)
        self.money.start()
        mock.patch("modules.cockpit.sales._registry", return_value=REG).start()
        mock.patch("modules.cockpit.proposal_funnel._money", return_value={"blocked": True, "reds": []}).start()
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def S(self):
        return SL.sales(self.path, TODAY)

    @staticmethod
    def col(S, cid):
        return {c["key"]: c for col in S["deals"]["columns"] if col["id"] == cid for c in col["cards"]}

    @staticmethod
    def where(S, key):
        for col in S["deals"]["columns"]:
            for c in col["cards"]:
                if c["key"] == key:
                    return col["id"]
        return "quiet" if any(c["key"] == key for c in S["deals"]["quiet"]) else None


class TheBoard(_Case):
    def test_every_card_sits_where_its_evidence_puts_it(self):
        S = self.S()
        self.assertFalse(S["deals"]["blocked"])
        self.assertEqual(self.where(S, "mail:buyerco.io"), "lead")          # a website form, nothing back
        self.assertEqual(self.where(S, "up:zak llc"), "talking")            # they wrote on Upwork
        self.assertEqual(self.where(S, "prosp"), "talking")                 # a call held, 25 Nov
        self.assertEqual(self.where(S, "acme-health"), "contract")          # Upwork contract, no payment
        self.assertEqual(self.where(S, "newwin"), "won")                    # first payment 10 Oct
        self.assertEqual(self.where(S, "up:sol rebel power systems"), "lost")
        self.assertEqual(self.where(S, "stale"), "quiet")                   # last word in August
        self.assertIsNone(self.where(S, "up:goneco"))                        # lost in June: off the board
        self.assertIsNone(self.where(S, "up:noco"))                          # our proposal alone is no deal

    def test_each_card_says_why_with_the_date(self):
        S = self.S()
        won = self.col(S, "won")["newwin"]
        # the rail by its plain name (Money › Transactions' railOf), never the
        # ledger's source key "Upwork-MCP" — integration, 2026-12-05
        self.assertEqual((won["why"], won["why_day"]), ("First payment: $500 via Upwork", "2026-10-10"))
        # a won client's evidence stops at the first payment; the payment rows drill
        self.assertTrue(all(e["day"] <= "2026-10-10" for e in won["evidence"]))
        self.assertEqual([p["dt"] for p in won["payments"]], ["2026-10-10", "2026-11-10"])
        acme = self.col(S, "contract")["acme-health"]
        self.assertEqual(acme["why"], "Upwork contract 'Financial Dashboard' started (fixed)")
        self.assertEqual(acme["why_day"], "2026-11-19")
        lost = self.col(S, "lost")["up:sol rebel power systems"]
        self.assertEqual((lost["why"], lost["why_day"]), ("Upwork: they hired someone else", "2026-10-10"))
        self.assertEqual(S["rules"]["won_since"], "2026-08-01")
        # a call merely MENTIONED in the messages never outranks their reply
        zak = self.col(S, "talking")["up:zak llc"]
        self.assertEqual((zak["why"], zak["why_day"]), ("They wrote on Upwork", "2026-12-01"))
        self.assertIn("A call came up in the Upwork messages", [e["words"] for e in zak["evidence"]])

    def test_existing_clients_never_make_a_deal(self):
        S = self.S()
        keys = {c["key"] for col in S["deals"]["columns"] for c in col["cards"]} | {c["key"] for c in S["deals"]["quiet"]}
        for k in ("oldco", "cradle", "hipp", "up:oldco"):
            self.assertNotIn(k, keys, k)

    def test_a_lead_moves_by_itself_when_the_evidence_arrives(self):
        self.assertEqual(self.where(self.S(), "mail:buyerco.io"), "lead")
        with db.connect(self.path) as c:      # Calendly's booking, and Jane's own mail saying who she is
            c.execute("INSERT INTO events (id, source, native_id, ts, author, subject, state, exclude_reason)"
                      " VALUES ('evt:b1','email','b1','2026-11-30T10:00:00+00:00','contact@etherwise.io',"
                      " 'Appointment booked: Etherwise Consultation Call (30 min) (Jane Roe) @ Tue 1 Dec 2026"
                      " 8:30pm - 9pm (IST) (Abhijeet Gandhi)','excluded','self-noise')")
            c.execute("INSERT INTO events (id, source, native_id, ts, author, subject, state, exclude_reason, text)"
                      " VALUES ('evt:b2','email','b2','2026-11-29T10:00:00+00:00','jane@buyerco.io','Re: our call',"
                      " 'excluded','filed:lead:9','From: Jane Roe <jane@buyerco.io> Subject: Re: our call')")
        S = self.S()
        self.assertEqual(self.where(S, "mail:buyerco.io"), "talking")
        card = self.col(S, "talking")["mail:buyerco.io"]
        self.assertEqual(card["why"], "Jane Roe booked a consultation call for 1 Dec")
        self.assertIn("calendly", card["channels"])

    def test_reading_writes_nothing(self):
        before = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.S()
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), before)

    def test_doctor_red_holds_the_board_back_and_nothing_else_guesses(self):
        self.money.stop()
        with mock.patch("modules.cockpit.data.money_transactions",
                        return_value={"blocked": True, "reds": ["#1 balance"], "rows": []}):
            S = self.S()
        self.money.start()
        self.assertTrue(S["deals"]["blocked"])
        self.assertEqual(S["deals"]["reds"], ["#1 balance"])
        self.assertNotIn("columns", S["deals"])
        self.assertTrue(S["referrals"]["blocked"])
        self.assertIsNone(S["upwork"]["interviewing"])                     # — not measured, never 0
        self.assertEqual(S["upwork"]["proposals_week"][-1], 1)            # non-finance figures still stand


class TheLeads(_Case):
    def test_the_new_rows_are_companies_with_a_verdict(self):
        S = self.S()
        L = S["leads"]
        by = {g["key"]: g for g in L["companies"]}
        self.assertEqual(L["old_new"], 10)                                 # the old list's "new" count, unchanged
        self.assertEqual(by["acme-health"]["n"], 7)                       # seven rows, ONE company
        self.assertEqual(by["acme-health"]["verdict"]["kind"], "client")
        self.assertIn("no payment on record yet", by["acme-health"]["verdict"]["words"])
        self.assertEqual(by["mail:myhqin.zohodesk.com"]["verdict"]["kind"], "not_lead")   # a helpdesk ticket
        self.assertEqual(by["mail:plugotech.com"]["verdict"]["kind"], "not_lead")
        self.assertIn("vendor", by["mail:plugotech.com"]["verdict"]["words"])
        self.assertEqual(by["cradle"]["verdict"]["kind"], "referral")      # a client introducing someone
        self.assertEqual(by["mail:etherwise.io"]["verdict"]["kind"], "not_lead")
        self.assertEqual(by["mail:buyerco.io"]["verdict"]["kind"], "open")
        self.assertEqual(L["new_by_verdict"], {"client": 1, "not_lead": 1, "referral": 1, "open": 1})
        # what happened next is the deal's evidence, newest first, steps only
        nxt = [n["words"] for n in by["acme-health"]["next"]]
        self.assertEqual(nxt[0], "Upwork contract 'Financial Dashboard' started (fixed)")

    def test_referrals_and_inbound(self):
        R = self.S()["referrals"]
        self.assertEqual([c["id"] for c in R["clients"]], ["hipp"])
        self.assertEqual(R["clients"][0]["referred_by"], "OldCo")
        self.assertEqual(R["clients"][0]["first_paid"], "2025-09-02")
        self.assertEqual([e["company"] for e in R["emails"]], ["Cradle Co"])
        self.assertEqual([i["company"] for i in R["inbound"]], ["BuyerCo"])
        self.assertEqual(R["inbound"][0]["via"], "website form")


class TheTwins(_Case):
    def test_proposals_and_replies_are_homes_and_each_bar_opens_its_rows(self):
        S = self.S()
        u = S["upwork"]
        h = home._sales(self.path, date.fromisoformat(TODAY))
        for k in ("proposals_week", "cold_week", "replies_week"):
            self.assertEqual(u[k], h[k], k)
        for i, w in enumerate(u["weeks"]):
            self.assertEqual(len(u["week_ids"]["sent"][w]), u["proposals_week"][i], w)
            self.assertEqual(len(u["week_ids"]["cold"][w]), u["cold_week"][i], w)
            self.assertEqual(len(u["week_ids"]["replies"][w]), u["replies_week"][i], w)
        self.assertEqual(u["proposals_week"][-1], 1)                       # Zak's invitation, this week
        self.assertEqual(u["cold_week"][-1], 0)
        self.assertEqual((SL.PROPOSAL_GOAL, SL.REPLY_GOAL), (10, 2))        # Home's scorecard goals

    def test_interviewing_is_the_live_upwork_conversations_on_the_board(self):
        u = self.S()["upwork"]
        self.assertEqual((u["interviewing"], u["interviewing_keys"]), (1, ["up:zak llc"]))

    def test_drafts_ready_is_upwork_jobs_drafts_to_review(self):
        dr = self.S()["upwork"]["drafts"]
        twin = data.upwork_rows(self.path, stage="drafts_waiting", _today=TODAY)
        self.assertEqual(dr["count"], twin["total"])
        self.assertEqual(dr["count"], 3)                                   # j1, j2, j7
        self.assertEqual([d["id"] for d in dr["top"]], ["j7", "j1"])       # best by score, Low Priority left out
        self.assertEqual(dr["low_skipped"], 1)
        self.assertEqual(dr["top"][0]["draft_proposal"], "Hi, draft for j7.")   # Copy carries the whole draft

    def test_the_constraint_is_named_in_his_numbers(self):
        c = self.S()["constraint"]
        self.assertEqual(c["key"], "sending")
        text = "".join(s.get("t") or s.get("b") for s in c["segments"])
        self.assertIn("0 cold proposals", text)
        self.assertIn("against your 10", text)
        self.assertIn("3 drafts", text)
        self.assertIn("Cold email: not connected yet.", text)


class TheChannels(_Case):
    def test_linkedin_never_synced_is_not_measured(self):
        li = self.S()["linkedin"]
        self.assertTrue(li["never_synced"])
        self.assertTrue(li["paused"])                                      # the pause is config's, said either way
        self.assertNotIn("buyer_conversations", li)

    def test_linkedin_says_its_pause_and_as_of_and_a_buyer_is_a_deal(self):
        msg = {"id": "m1", "person": "Lee Buyer", "person_ids": ["p1"], "type": "DM", "sent_on": "2026-11-28",
               "replied": True, "reply_date": "2026-11-30", "outcome": "Call booked", "buyer": True,
               "became": None, "attribution": None, "crm_name": "Lee Co"}
        LI = {"as_of": "2026-12-03T17:23:15+05:30", "today": TODAY,
              "results": {"buyer_conversations": 1, "target": 5, "day_n": 57, "day90": "2027-01-07", "days_left": 33,
                          "rows": {"buyer": [msg], "messages": [msg], "calls": [msg]}},
              "pace": {"comments_7d": 27, "comments_target_7d": 70, "posts_this_week": 1, "posts_target_week": 3,
                       "by_day": [], "rows": {"comments_7d": [], "posts_this_week": [], "comments_today": []}},
              "posts": {"rows": []}, "relationships": {"people": 154}}
        with mock.patch("modules.cockpit.linkedin.linkedin", return_value=LI):
            S = self.S()
        li = S["linkedin"]
        self.assertEqual((li["paused"], li["paused_on"]), (True, "2026-11-09"))
        self.assertEqual((li["as_of"], li["copy_days"]), ("2026-12-03T17:23:15+05:30", 2))
        self.assertEqual((li["buyer_conversations"], li["comments_7d"], li["posts_this_week"]), (1, 27, 1))
        card = self.col(S, "talking")["li:lee co"]
        self.assertEqual(card["why"], "A call booked from LinkedIn")

    def test_cold_email_is_not_connected_and_says_so(self):
        ce = self.S()["cold_email"]
        self.assertFalse(ce["connected"])
        self.assertIn("not measured", ce["words"])


class TheRoute(unittest.TestCase):
    def test_route_is_registered_and_no_url_can_set_the_clock(self):
        from modules.cockpit import server
        self.assertIs(server.GET_ROUTES["/api/sales"], SL.sales)
        kw = [p.name for p in inspect.signature(SL.sales).parameters.values() if p.kind == p.KEYWORD_ONLY]
        self.assertEqual(kw, [])

    def test_won_window_is_stated_from_the_clock(self):
        self.assertEqual(SL.won_since(date(2026, 12, 5)), date(2026, 8, 1))
        self.assertEqual(SL.won_since(date(2027, 2, 1)), date(2026, 10, 1))

    def test_label_reads_person_and_company(self):
        self.assertEqual(SL._label("Zak Mahaufer, Zak LLC", None)["company"], "Zak LLC")
        self.assertIsNone(SL._label("Amanda Thomas, Amanda T", None)["company"])     # only her own name again
        self.assertIsNone(SL._label("Nazareth Tankarian, Nazareth", None)["company"])
        self.assertEqual(SL._label("Nina New, NewWin", REG)["cid"], "newwin")


def _node():
    return shutil.which("node")


class ThePage(unittest.TestCase):
    def test_the_view_ids_are_fixed_and_every_old_one_still_lands(self):
        src = (STATIC / "js" / "sections" / "lifecycle.js").read_text()
        for view in ("overview", "upwork", "linkedin", "deals", "winback",        # the palette links to these
                     "flow", "scanner", "proposals", "talks", "after", "leads", "tests"):
            self.assertIn(f'id: "{view}"', src, view)
        self.assertIn('agents: "flow"', src)                                       # an old bookmark lands on Flow
        self.assertIn('api("/api/sales")', src)

    def test_the_views_import_the_house_and_never_send(self):
        src = (STATIC / "js" / "sections" / "sales_views.js").read_text()
        for m in re.findall(r'^import [^;]*? from "([^"]+)";', src, flags=re.M):
            self.assertTrue(m.startswith("../") or m.startswith("./"), m)
        for bad in ("fetch(", "send_message", "/api/send", "/send", "post("):
            self.assertNotIn(bad, src, bad)
        self.assertIn("copyText", src)                                             # drafts are copied, never sent

    def test_styles_use_tokens_only(self):
        css = (STATIC / "css" / "sales.css").read_text()
        self.assertNotRegex(css, r"#[0-9a-fA-F]{3,8}\b")
        self.assertNotRegex(css, r"\b(rgb|rgba|hsl|hsla)\(")
        self.assertIn('href="/static/css/sales.css"', (STATIC / "index.html").read_text())

    def test_parses_under_node(self):
        node = _node()
        if not node:
            self.skipTest("node not installed")
        for rel in ("js/sections/lifecycle.js", "js/sections/sales_views.js"):
            with tempfile.TemporaryDirectory() as td:
                mjs = Path(td) / "check.mjs"
                mjs.write_text((STATIC / rel).read_text())
                r = subprocess.run([node, "--check", str(mjs)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"{rel}: {r.stderr[:400]}")


if __name__ == "__main__":
    unittest.main()
