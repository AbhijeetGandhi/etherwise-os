"""Systems — every scheduled job and every number-backing source, grouped by
where its data comes from (cockpit redesign §5.5 "A systems catalogue",
Phase 2b, 2026-12-04). GET /api/systems; the Systems tab's default view.

His words, 4 Dec: "the systems that we have I need to arrange in a nicer way
like these are system groups by gmail watcher like wise emails and everything".

WHAT WAS WRONG WITH THE OLD VIEW (the redesign review, finding 6). Activity ›
Health was one flat list of 27 + 3 sources and "Every system" was 60 rows,
June's one-off scripts included, in engineering names ("Jarvis IMAP
(abhijeetgandhi01)", "Card sweep (chief of staff)"), grouped by nothing. It
also missed the one real problem of that week: ClickUp's hours sync ran "fine"
every night while the newest time entry stayed at 24 Nov for ten days — a run
that reads nothing new is still a completed run, so no alarm ever fired. And
the only amber on the screen was a PayPal fee-invoice email the reader had
never seen: no money at risk, but it coloured Today, Money and the header.

THE CATALOGUE below is the one list of what runs: one entry per thing he would
call a system — a launchd job (launchd/*.plist), a config.SOURCES entry, or
both. tests/test_systems_catalogue.py fails the build when a plist label or a
SOURCES key is missing from it, so a new job can never again be forgotten by
this page; and should one slip past the tests anyway, the reader lists it under
"Not sorted yet" rather than hide it.

STATUS comes from the SAME engine as the old Health view (core/source_health:
freshness from `runs`, degradation from the unresolved anomalies bound to the
task's latest run), read into the states he asked for:

  up      ran on time and read what it should
  late    past its freshness limit                      (the engine's 'stale')
  down    its last run failed, or it cannot read at all (signed out, an inbox
          it cannot sign in to, a backup that was not made)
  silent  it runs, but nothing new arrives: no new data past its quiet limit,
          or a degrade kind that means a short read (an empty window)
  check   it ran, but something in its output needs his eye (a reconcile
          mismatch, a pass that failed inside the run, a landing it cannot pair)
  teach   it met an email (or a page) it does not know — teach the reader;
          not an alarm
  paused  stopped on purpose (config says so)
  never   it has never run

READ-ONLY: one query_only connection, no writes, nothing sent, no network.
"""
from __future__ import annotations

import json
import plistlib
import re
import sqlite3
import statistics
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from core import config, source_health

# ── states ────────────────────────────────────────────────────────────────────
# Worst first. The ORDER is the sort: problems float to the top of the page and
# of each family. `never` sits under `down` (a job that never started is broken
# by definition, but "the last run failed" is the more urgent sentence); `teach`
# sits under everything that can lose data, because it cannot — the mail is
# still in the inbox, waiting for a reader that knows its shape.
ORDER = ("down", "never", "late", "silent", "check", "teach", "paused", "up")
RANK = {s: len(ORDER) - i for i, s in enumerate(ORDER)}
ATTENTION = ("down", "never", "late", "silent", "check", "teach")
# The SORT is not the same as RANK in one place: paused is no problem, so a
# family holding a paused job keeps its usual place among the families that
# are all up, and inside a family the paused job goes to the bottom — he
# stopped it himself; it is the last thing on the card he needs to read.
SORT = {"down": 8, "never": 7, "late": 6, "silent": 5, "check": 4, "teach": 3,
        "up": 1, "paused": 0}
WORDS = {"down": "Down", "never": "Never ran", "late": "Late", "silent": "Silent",
         "check": "Needs a look", "teach": "To teach", "paused": "Paused", "up": "Up"}
# the family pill's short form: "1 to teach · 4"
SHORT = {"down": "down", "never": "never ran", "late": "late", "silent": "silent",
         "check": "to check", "teach": "to teach"}
TONE = {"down": "bad", "never": "bad", "late": "warn", "silent": "warn",
        "check": "warn", "teach": "info", "paused": "off", "up": "ok"}

# ── where the data comes from ─────────────────────────────────────────────────
# The families are HIS grouping ("groups by gmail watcher like wise emails"):
# by the door the data comes in through, not by the module that reads it. The
# same Python can sit in two families — the mail sorter reads three inboxes, so
# each inbox's family carries its own row, with that inbox's own health.
FAMILIES = (
    {"id": "contact", "name": "Email watchers — contact@etherwise.io",
     "reads": "Gmail API, read-only", "icon": "inbox",
     "blurb": "Payments that arrive as email, the invoices you send, and client mail."},
    {"id": "inbox01", "name": "Email watchers — inbox 01 (abhijeetgandhi01)",
     "reads": "IMAP, read-only", "icon": "inbox",
     "blurb": "Wise and PayPal send their payment mail here."},
    {"id": "inbox02", "name": "Email watchers — inbox 02 (abhijeetgandhi02)",
     "reads": "IMAP, read-only", "icon": "inbox",
     "blurb": "Client mail. The invoices you send from it are read by"
              " “Invoices you sent”, under contact@."},
    {"id": "upwork", "name": "Upwork", "reads": "Upwork's API, read-only",
     "icon": "trending-up",
     "blurb": "Jobs, proposals, messages and money. Drafts only — nothing is ever sent."},
    {"id": "ops", "name": "Ops (ops.etherwise.io)", "reads": "Ops API, GET only",
     "icon": "kanban",
     "blurb": "Where the team logs hours and tasks since 4 Dec, and where client"
              " automations report their failures."},
    {"id": "payments", "name": "Payments & bank", "reads": "files you upload",
     "icon": "wallet",
     "blurb": "Statements and exports you drop in; the money that does not arrive as email."},
    {"id": "calls", "name": "Calls & knowledge",
     "reads": "Fathom, Fireflies, ClickUp's notetaker, Loom", "icon": "book-open",
     "blurb": "Calls and walkthroughs become client facts, promises and dossiers."},
    {"id": "slack", "name": "Client Slack", "reads": "Slack in Chrome, read-only",
     "icon": "message-square",
     "blurb": "Both sides of the conversation in your clients' workspaces."},
    {"id": "sales", "name": "Sales tools", "reads": "Airtable", "icon": "filter",
     "blurb": "The LinkedIn tracker and the CRM copy."},
    {"id": "house", "name": "Briefs & housekeeping", "reads": "the cockpit's own database",
     "icon": "cpu", "blurb": "The machine looking after itself."},
)
# a job that is in launchd/ or config.SOURCES but not in the catalogue below
# still shows — here — so it can never be invisible (the test fails as well)
OTHER_FAMILY = {"id": "other", "name": "Not sorted yet", "reads": "—", "icon": "info",
                "blurb": "A job this page does not know yet. Add it to"
                         " modules/cockpit/systems.py so it gets a plain name and a family."}

# Cockpit pages a system feeds: section ids from js/app.js SECTIONS (the test
# checks they exist), with an optional sub-view (#/<page>?view=<id>).
PAGES = {"home": "Home", "work": "Work", "clients": "Clients", "pipeline": "Sales",
         "money": "Money", "team": "Team", "upwork": "Upwork", "linkedin": "LinkedIn",
         "reports": "Client reports", "knowledge": "Knowledge", "review": "Review"}
VIEWS = {"money:owed": "Owed to you", "money:statements": "Statements",
         "money:tx": "Transactions", "upwork:inbox": "Inbox", "upwork:jobs": "Jobs",
         "pipeline:proposals": "Proposals", "pipeline:talks": "Conversations",
         "pipeline:after": "After the hire", "pipeline:scanner": "Scanner",
         "reports:hours": "Hours", "knowledge:dossiers": "Dossiers"}


# ── data checks ("silent") ────────────────────────────────────────────────────
# "Ran but read nothing new" is invisible to the run log, so the rails where it
# matters carry a query for the newest thing they produced. `quiet_hours` is
# the alarm: past it, a system that still runs on time reads SILENT. It is set
# ONLY where the rail has no short-read signal of its own (the money mail rails
# have their *_empty_window degrade kinds; Slack has jarvis_slack_empty_window)
# and where the data comes every day whatever the clients do. Elsewhere the
# newest datum is shown, never judged: a client who pays fortnightly is not a
# broken reader.
def _mail(pattern: str, what: str) -> dict:
    # every mail the sorter collects becomes an `events` row (even an excluded
    # one keeps its metadata), and raw_ref says which inbox: 'email/<id>' is
    # contact@ (the Gmail API), 'imap/<inbox>/<uid>' the IMAP inboxes.
    # first_seen_at is the sweep's own UTC clock — when it was READ. In the 90
    # days to 4 Dec each inbox brought new mail at almost every sweep, the
    # longest gap 26.5 h (a missed sweep), so 36 h is a dead read, not a quiet day.
    return {"sql": "SELECT MAX(first_seen_at) FROM events WHERE source='email'"
                   " AND raw_ref LIKE ?", "args": (pattern,), "kind": "ts",
            "what": what, "noun": "mail", "quiet_hours": 36}


def _booked(source: str) -> dict:
    # revenue rows only: a fee or a withdrawal is not "a payment arrived".
    # creation_dt is a date on some rails and an ISO stamp on others, so the
    # day is all that is compared or shown.
    return {"sql": "SELECT MAX(substr(creation_dt,1,10)) FROM transactions"
                   " WHERE source=? AND pnl_bucket='revenue'", "args": (source,),
            "kind": "day", "what": "newest payment it booked", "noun": "payment",
            "quiet_hours": None}


# ── THE CATALOGUE ─────────────────────────────────────────────────────────────
# Fields: id (stable, unique) · family · name (plain words) · label (launchd
# label, or None) · task (runs.task_name, or None) · sources (config.SOURCES
# keys whose health this row carries) · reads · feeds (page or page:view) ·
# feeds_also (words for what is not a cockpit page) · why (what breaks if it
# stops) · data (see above) · max_age_hours / empty_ok (only for jobs with no
# SOURCES entry — their freshness limit lives here, display only) · no_run (why
# there is no Run button, where the reason is known) · note.
CATALOGUE: Tuple[dict, ...] = (
    # ── Email watchers — contact@ ────────────────────────────────────────────
    {"id": "globaltize_mail", "family": "contact", "name": "Globaltize payments",
     "label": "io.etherwise.v3.finance-globaltize-mail", "task": "finance_globaltize_mail",
     "sources": ("globaltize_mail",),
     "reads": "Globaltize's “You've been paid” and withdrawal mails",
     "feeds": ("money", "clients", "home"),
     "why": "the only record of Globaltize's revenue; the bank credit that follows"
            " is paired as a transfer, never counted twice",
     "data": _booked("Globaltize-mail")},
    {"id": "razorpay_mail", "family": "contact", "name": "Razorpay payments",
     "label": "io.etherwise.v3.finance-razorpay-mail", "task": "finance_razorpay_mail",
     "sources": ("razorpay_mail",),
     "reads": "Razorpay's “Payment successful” merchant mails",
     "feeds": ("money", "clients", "home"),
     "why": "the only record of what The Cradle Company pays through the Razorpay"
            " checkout (since 2 Dec)",
     "data": _booked("Razorpay-mail")},
    {"id": "invoices", "family": "contact", "name": "Invoices you sent → Owed to you",
     "label": "io.etherwise.v3.finance-invoices", "task": "finance_invoices",
     "sources": ("invoices",),
     # WHY it reads two inboxes from this one family: the job is one job; most
     # invoices go out from inbox 02 (18 of 22 on 4 Dec), the Hermon ones from
     # contact@. inbox 02's family card says where it lives.
     "reads": "your sent invoice mails (contact@ and inbox 02) and each Wise"
              " pay-link page",
     "feeds": ("money:owed", "home", "work"),
     "why": "the only record of money billed and not yet paid",
     "data": {"sql": "SELECT MAX(issued_on) FROM invoices", "args": (), "kind": "day",
              "what": "newest invoice it saw", "noun": "invoice", "quiet_hours": None}},
    {"id": "mail_contact", "family": "contact", "name": "Client mail sorter — contact@",
     "label": "io.etherwise.v3.jarvis-sweep", "task": "jarvis_sweep",
     "sources": ("jarvis_sweep",),
     "reads": "every new mail on contact@",
     "feeds": ("review", "work", "clients", "knowledge"),
     "why": "files each mail under its client, or asks you on Review; when it stops,"
            " client mail goes unseen",
     "note": "one job reads all three inboxes; each inbox has its own row",
     "data": _mail("email/%", "newest mail read")},

    # ── Email watchers — inbox 01 ────────────────────────────────────────────
    {"id": "wise_mail", "family": "inbox01", "name": "Wise payments",
     "label": "io.etherwise.v3.finance-wise-mail", "task": "finance_wise_mail",
     "sources": ("wise_mail",),
     "reads": "Wise's “Your money's been sent” mails",
     "feeds": ("money", "clients", "home"),
     "why": "the only source of Wise revenue and fees since the CSV export was"
            " retired (10 Aug)",
     "data": _booked("Wise-mail")},
    {"id": "paypal_mail", "family": "inbox01", "name": "PayPal payments",
     "label": "io.etherwise.v3.finance-paypal-mail", "task": "finance_paypal_mail",
     "sources": ("paypal_mail",),
     "reads": "PayPal's “paid your invoice” mails",
     "feeds": ("money", "clients", "home"),
     "why": "the only record of a PayPal invoice payment until the bank statement",
     "data": _booked("PayPal-mail")},
    {"id": "payment_mail", "family": "inbox01", "name": "Payment notices (cross-check)",
     "label": "io.etherwise.v3.finance-payment-mail", "task": "finance_payment_mail",
     "sources": ("finance_payment_mail",),
     "reads": "Wise and Stripe payment notices",
     "feeds": ("money",),
     "why": "says when money seen in email is not in the ledger yet, so a stale"
            " import cannot pass for a quiet month"},
    {"id": "mail_inbox01", "family": "inbox01", "name": "Client mail sorter — inbox 01",
     "label": "io.etherwise.v3.jarvis-sweep", "task": "jarvis_sweep",
     "sources": ("jarvis_imap_01",),
     "reads": "every new mail in abhijeetgandhi01",
     "feeds": ("review", "work", "clients"),
     "why": "client mail that reaches this inbox goes unseen when it stops",
     "note": "part of the mail sorter (the contact@ row); Run starts all three inboxes",
     "data": _mail("imap/abhijeetgandhi01@%", "newest mail read")},

    # ── Email watchers — inbox 02 ────────────────────────────────────────────
    {"id": "mail_inbox02", "family": "inbox02", "name": "Client mail sorter — inbox 02",
     "label": "io.etherwise.v3.jarvis-sweep", "task": "jarvis_sweep",
     "sources": ("jarvis_imap_02",),
     "reads": "every new mail in abhijeetgandhi02",
     "feeds": ("review", "work", "clients"),
     "why": "client mail that reaches this inbox goes unseen when it stops",
     "note": "part of the mail sorter (the contact@ row); Run starts all three inboxes",
     "data": _mail("imap/abhijeetgandhi02@%", "newest mail read")},

    # ── Upwork ───────────────────────────────────────────────────────────────
    {"id": "upwork_scan", "family": "upwork", "name": "Job scanner",
     "label": "io.etherwise.v3.upwork-scan", "task": "upwork_scan",
     "sources": ("scanner",),
     "reads": "Upwork's job feed — your standing searches",
     "feeds": ("upwork:jobs", "pipeline:scanner"),
     "why": "every job you could bid on; a thin round under-scans without failing",
     "data": {"sql": "SELECT MAX(first_scored_at) FROM scored_jobs", "args": (),
              "kind": "ts", "what": "newest job scored", "noun": "job", "quiet_hours": None}},
    {"id": "upwork_pulse", "family": "upwork", "name": "Heartbeat — offers, invitations, new messages",
     "label": "io.etherwise.v3.upwork-pulse", "task": "upwork_pulse",
     "sources": ("upwork_pulse",),
     "reads": "Upwork's offers, invitations and newest messages",
     "feeds": ("work", "upwork:inbox"),
     "why": "the only thing that sees an offer or an invitation; stale means one"
            " can wait a day"},
    {"id": "upwork_sync", "family": "upwork", "name": "Proposals, rooms and contracts",
     "label": "io.etherwise.v3.upwork-sync", "task": "upwork_sync",
     "sources": ("upwork_sync",),
     "reads": "every proposal's status, message rooms and contracts",
     "feeds": ("pipeline", "upwork", "clients"),
     "why": "the pipeline, the win rate and the Sunday outcome email all read it"},
    {"id": "upwork_inbox", "family": "upwork", "name": "Messages",
     "label": "io.etherwise.v3.upwork-inbox", "task": "upwork_inbox",
     "sources": ("upwork_inbox",),
     "reads": "the messages in every Upwork room",
     "feeds": ("upwork:inbox", "work"),
     "why": "sees your replies, so a reply-owed card clears itself"},
    {"id": "upwork_financials", "family": "upwork", "name": "Earnings ledger + connects",
     "label": "io.etherwise.v3.upwork-financials", "task": "upwork_financials",
     # one job, two health lines: the earnings and the connects history it
     # also fills (the connects rail retired into it on 27 Aug)
     "sources": ("upwork_financials", "connects_rail"),
     "reads": "both Upwork orgs' transactions and the connects you spent",
     "feeds": ("money", "upwork"),
     "why": "new Upwork earnings and fees reach the P&L through it",
     "data": _booked("Upwork-MCP")},
    {"id": "upwork_funnel_refresh", "family": "upwork", "name": "Proposal funnel — nightly refresh",
     "label": "io.etherwise.v3.upwork-funnel-refresh", "task": "upwork_funnel_refresh",
     "sources": ("upwork_funnel_refresh",),
     "reads": "every proposal: opened, replied, hired",
     "feeds": ("pipeline:proposals",),
     "why": "the proposal funnel and the running test stop counting without it"},
    {"id": "upwork_funnel_topup", "family": "upwork", "name": "Proposal funnel — hourly top-up",
     "label": "io.etherwise.v3.upwork-funnel-topup", "task": "upwork_funnel_topup",
     "sources": ("upwork_funnel_topup",),
     "reads": "proposals sent since the nightly refresh",
     "feeds": ("pipeline:proposals",),
     "why": "a proposal you send reaches the funnel within the hour",
     "note": "most hours there is nothing new — that is its normal state"},
    {"id": "upwork_conversation_codes", "family": "upwork", "name": "Conversation reader (AI)",
     "label": "io.etherwise.v3.upwork-conversation-codes", "task": "upwork_conversation_codes",
     "sources": ("upwork_conversation_codes",),
     "reads": "the Upwork conversations already stored here",
     "feeds": ("pipeline:talks",),
     "why": "why conversations did or did not become hires; never reads Globaltize",
     # actions.py: not catch-up eligible, so not on the run list
     "no_run": "spends AI credit; runs every 2 h on its own"},
    {"id": "upwork_hiring", "family": "upwork", "name": "Your own job posts (hiring)",
     "label": "io.etherwise.v3.upwork-hiring", "task": "upwork_hiring",
     "sources": ("upwork_hiring",),
     "reads": "applicants on the jobs you posted, and the chats with the people you hired",
     "feeds": ("upwork", "team", "work"),
     "why": "the applicants waiting on you, and a hire waiting on your reply;"
            " stale means a shortlist sits and Team shows an old chat"},
    {"id": "upwork_outcomes", "family": "upwork", "name": "Sunday outcome email",
     "label": "io.etherwise.v3.upwork-outcomes", "task": "upwork_outcomes",
     "sources": ("upwork_outcomes",),
     "reads": "the week's closed proposals",
     "feeds": ("pipeline",), "feeds_also": "an email to you",
     "why": "asks why each proposal was won or lost; it refuses a second send in a week"},
    {"id": "upwork_progress", "family": "upwork", "name": "Progress email",
     "label": "io.etherwise.v3.upwork-progress", "task": "upwork_progress",
     "sources": ("upwork_progress",),
     "reads": "proposals, replies and hires so far",
     "feeds": (), "feeds_also": "an email to you",
     "why": "the game's scoreboard in your inbox; it refuses a second send the same day"},
    {"id": "upwork_reactivation", "family": "upwork", "name": "Win-back drafts",
     "label": "io.etherwise.v3.upwork-reactivation", "task": "upwork_reactivation",
     "sources": ("upwork_reactivation",),
     "reads": "past clients in the ledger and their rooms",
     "feeds": ("pipeline:after",),
     "why": "at most five check-in drafts a week; you send them"},

    # ── Ops ──────────────────────────────────────────────────────────────────
    {"id": "ops_sync", "family": "ops", "name": "Hours, tasks and automation incidents",
     "label": "io.etherwise.v3.ops-sync", "task": "ops_sync",
     "sources": ("ops_sync",),
     "reads": "time entries, tasks, sprints and incidents in Ops",
     "feeds": ("home", "reports", "clients", "work"),
     "why": "the only source of the team's hours and finished tasks since 4 Dec;"
            " client reports, the scorecard and Delivery freeze without it",
     # THE ClickUp LESSON, applied to its successor. ClickUp's sync completed
     # every night from 24 Nov to 4 Dec while no new time entry arrived, and
     # nothing said so. created_ms is when an entry was WRITTEN in Ops; across
     # the 120 days to 4 Dec the longest gap between two was 27.6 h (weekends
     # included — the team logs on Saturdays and Sundays too), so 36 h without
     # one means the team stopped logging here, not a quiet evening.
     "data": {"sql": "SELECT MAX(created_ms) FROM hours_entries"
                     " WHERE source='ops' AND gone_at IS NULL", "args": (),
              "kind": "ms", "what": "newest time entry", "noun": "entry", "quiet_hours": 36}},
    {"id": "hours_sync", "family": "ops", "name": "ClickUp hours + tasks",
     "label": "io.etherwise.v3.hours-sync", "task": "hours_sync",
     "sources": (),
     "reads": "ClickUp time entries",
     "feeds": (),
     "why": "replaced by Ops: the team left ClickUp on 4 Dec",
     # paused BY CONFIG: bin/hours-sync exits at once while HOURS_SOURCE is
     # 'ops' and writes no run, so freshness would call it late forever
     "paused_by": ("HOURS_SOURCE", "ops",
                   "Ops replaced ClickUp on 4 Dec; it still starts at 04:10 and"
                   " stops at once — unloading it is optional"),
     "paused_word": "Retired",
     "max_age_hours": 30,
     "no_run": "retired"},

    # ── Payments & bank ──────────────────────────────────────────────────────
    {"id": "finance_stripe", "family": "payments", "name": "Stripe payments (Optimize IS)",
     "label": "io.etherwise.v3.finance-stripe", "task": "finance_stripe",
     "sources": ("finance_stripe",),
     "reads": "the Stripe exports you drop in finance-inbox/stripe",
     "feeds": ("money", "clients"),
     "why": "Optimize IS pays through Stripe; new payments reach the P&L through it",
     "data": _booked("Stripe")},
    {"id": "statements", "family": "payments", "name": "Bank and card statements",
     "label": None, "task": "finance_import",
     "sources": ("finance_ledger",),
     "reads": "the statements you upload (IDFC bank, credit card)",
     "feeds": ("money",),
     "why": "cash, costs and payroll; an unfed ledger looks complete while months behind",
     "runs": "when you upload one (Money › Statements)",
     "no_run": "fed by you — upload on Money › Statements",
     # what each statement covers, read off the ledger (bank to 30 Nov, card to 22 Oct)
     "coverage": (("bank", ("IDFC", "Bank")), ("card", ("Card",)))},
    {"id": "finance_upwork_weekly", "family": "payments", "name": "Upwork agency CSV (weekly check)",
     "label": "io.etherwise.v3.finance-upwork-weekly", "task": "finance_upwork_weekly",
     "sources": ("finance_upwork_weekly",),
     "reads": "the agency transaction CSV you export each week",
     "feeds": ("money",), "feeds_also": "an email when an import is needed",
     "why": "the agency side has no API; it says when the CSV would fix the ledger"},

    # ── Calls & knowledge ────────────────────────────────────────────────────
    {"id": "kb_daily", "family": "calls", "name": "Call recordings → knowledge",
     "label": "io.etherwise.v3.kb-daily", "task": "kb_daily",
     # NOT in config.SOURCES (the 4 Dec review found it on no health list). Its
     # freshness limit lives here until it is: daily 05:15 + a missed wake.
     "sources": (), "max_age_hours": 30,
     "reads": "Fathom, Fireflies (your Globaltize calls) and ClickUp's notetaker",
     "feeds": ("clients", "knowledge:dossiers", "work"),
     "why": "calls become client facts, your promises and the dossiers",
     # calls do not happen every day; the longest gap between two ingested in
     # the 120 days to 4 Dec was 6 days (end of September), so a week with no
     # new call while the job runs says the recorders are not reaching it
     "data": {"sql": "SELECT MAX(ingested_at) FROM sources WHERE source_type='fathom'",
              "args": (), "kind": "ts", "what": "newest call read", "noun": "call",
              "quiet_hours": 168}},
    {"id": "fathom_bridge", "family": "calls", "name": "Calls matched to clients",
     "label": "io.etherwise.v3.jarvis-fathom-bridge", "task": "jarvis_fathom_bridge",
     "sources": (), "max_age_hours": 30,           # daily 05:45 + a missed wake
     "reads": "calls the registry could not place yet",
     "feeds": ("review", "knowledge"),
     "why": "when a client gains an alias, re-files the calls it now explains",
     "no_run": "on its own schedule — not on the cockpit's run list"},
    {"id": "loom_fetch", "family": "calls", "name": "Loom recordings",
     "label": "io.etherwise.v3.kb-loom-fetch", "task": "loom_fetch",
     "sources": ("loom_fetch",),
     "reads": "your loom.com library",
     "feeds": ("knowledge",),
     "why": "your walkthroughs — the richest evidence of what you deliver",
     "data": {"sql": "SELECT MAX(ingested_at) FROM sources WHERE source_type='loom'",
              "args": (), "kind": "ts", "what": "newest Loom read", "noun": "Loom",
              "quiet_hours": None}},
    {"id": "loom_classify", "family": "calls", "name": "Loom sorter (AI)",
     "label": "io.etherwise.v3.jarvis-loom-classify", "task": "jarvis_loom_classify",
     # daily 06:05 + a missed wake; a day with nothing to sort ends
     # skipped_empty, which is its healthy quiet state
     "sources": (), "max_age_hours": 30, "empty_ok": True,
     "reads": "Looms not matched to a client yet",
     "feeds": ("knowledge", "review"),
     "why": "puts each walkthrough under its client, or asks you",
     "no_run": "on its own schedule — not on the cockpit's run list"},

    # ── Client Slack ─────────────────────────────────────────────────────────
    {"id": "jarvis_slack", "family": "slack", "name": "Client Slack workspaces",
     "label": "io.etherwise.v3.jarvis-slack", "task": "jarvis_slack",
     "sources": ("jarvis_slack",),
     "reads": "your clients' Slack workspaces, both sides of the thread",
     "feeds": ("clients", "work", "review"),
     "why": "without it client Slack goes unseen and replies cannot be checked",
     "data": {"sql": "SELECT MAX(first_seen_at) FROM events WHERE source='slack'",
              "args": (), "kind": "ts", "what": "newest message read", "noun": "message",
              "quiet_hours": None}},

    # ── Sales tools ──────────────────────────────────────────────────────────
    {"id": "linkedin_sync", "family": "sales", "name": "LinkedIn tracker",
     "label": "io.etherwise.v3.linkedin-sync", "task": "linkedin_sync",
     "sources": ("linkedin_sync",),
     "reads": "the LinkedIn engagement tracker in Airtable",
     "feeds": ("linkedin", "home"),
     "why": "the LinkedIn tab and the scorecard's comments and posts",
     # config.SOURCES says why in its own words ("paused 2026-11-09 on
     # Abhijeet's word"); this is the same fact, said to him
     "paused_words": "you stopped it on 9 Nov; the LinkedIn tab keeps its last copy",
     "no_run": "paused by you on 9 Nov"},
    {"id": "crm_mirror", "family": "sales", "name": "CRM copy to Airtable",
     "label": "io.etherwise.v3.crm-mirror", "task": "crm_mirror",
     "sources": ("crm_mirror",),
     "reads": "this cockpit's proposals, contracts and money",
     "feeds": (), "feeds_also": "your Airtable CRM",
     "why": "a one-way copy; when it stops, Airtable quietly drifts"},

    # ── Briefs & housekeeping ────────────────────────────────────────────────
    {"id": "cos_brief_am", "family": "house", "name": "Morning brief email",
     "label": "io.etherwise.v3.cos-brief-am", "task": "cos_brief_am",
     "sources": (), "max_age_hours": 30,           # daily 11:00 + a missed wake
     "reads": "the cards, the money and every system's health",
     "feeds": (), "feeds_also": "an email to you",
     "why": "the day's first look, in your inbox",
     # actions.py: it SENDS, so it is never kickable from the UI
     "no_run": "sends you an email — runs on its schedule only"},
    {"id": "cos_brief_pm", "family": "house", "name": "Evening brief email",
     "label": "io.etherwise.v3.cos-brief-pm", "task": "cos_brief_pm",
     "sources": (), "max_age_hours": 30,           # daily 20:00 + a missed wake
     "reads": "what changed since the morning",
     "feeds": (), "feeds_also": "an email to you",
     "why": "the day's close, in your inbox",
     "no_run": "sends you an email — runs on its schedule only"},
    {"id": "cos_sweep", "family": "house", "name": "Card sweep",
     "label": "io.etherwise.v3.cos-sweep", "task": "cos_sweep",
     "sources": ("cos_sweep",),
     "reads": "every open card and the condition it waits on",
     "feeds": ("work", "home"),
     "why": "closes cards whose reason is gone; without it nothing clears itself"},
    {"id": "catch_up", "family": "house", "name": "Catch-up (re-runs missed jobs)",
     "label": "io.etherwise.v3.catch-up", "task": "catch_up",
     # every 30 min: three missed starts in a row is late
     "sources": (), "max_age_hours": 2,
     "reads": "this page's freshness limits",
     "feeds": (), "feeds_also": "every system above",
     "why": "a Mac that slept skips scheduled runs; this restarts what is overdue",
     # actions.py: it kicks other jobs — an indirect exec surface
     "no_run": "starts other jobs — never from a button"},
    {"id": "week_review", "family": "house", "name": "The week's review (Monday)",
     "label": "io.etherwise.v3.week-review", "task": "week_review",
     # weekly, Mondays 07:00: a week and a day before a missed one reads late
     "sources": (), "max_age_hours": 192,
     "reads": "the scorecard, money, invoices, Ops and the decision log in STRATEGY.md",
     "feeds": (), "feeds_also": "reports/week-reviews/ and the Week page",
     "why": "the board memo, written every week from the numbers — the last by hand was 27 Aug",
     "no_run": "on its own schedule — by hand: bin/week-review"},
    {"id": "backup_db", "family": "house", "name": "Database backup (verified)",
     "label": "io.etherwise.v3.backup-db", "task": "backup_db",
     "sources": ("db_backup",),
     "reads": "the cockpit's database",
     "feeds": (), "feeds_also": "a restore point on this Mac (same disk)",
     "why": "the ledger, every decision and the audit log live in one file"},
    {"id": "cockpit", "family": "house", "name": "This cockpit",
     "label": "io.etherwise.v3.cockpit", "task": None,
     "sources": (), "always_on": True,
     "reads": "the database, read-only",
     "feeds": (), "feeds_also": "this page",
     "why": "it restarts itself if it stops",
     "no_run": "it is this page"},
)

# ── degrade kinds, read as what he should do ──────────────────────────────────
# A degrade kind (config.SOURCES) is an anomaly that says "it ran, but…". The
# engine calls every one of them DEGRADED and the old Health view printed "ran,
# but its output was thin" for all of them — including a PayPal fee-invoice
# email the reader had never met, which was the only amber in the cockpit on
# 4 Dec. Here they split by what to DO. First match wins; '*' marks a prefix or
# a suffix. A kind no rule names lands on `check` with its own name in words.
_KIND_RULES: Tuple[Tuple[str, str, str], ...] = (
    ("*_unrecognised", "teach", "saw an email it doesn't know"),
    ("*_unparsed", "teach", "saw an email it could not read"),
    ("razorpay_customer_unlinked", "teach", "a payer it cannot match to a client"),
    ("invoices_unattributed", "teach", "an invoice it cannot match to a client"),
    ("invoices_unknown_state", "teach", "a Wise pay-link page it doesn't know"),
    ("*_empty_window", "silent", "read nothing in its whole window"),
    ("ops_sync_short_read", "silent", "read fewer rows than Ops says it has"),
    ("loom_fetch_empty_index", "silent", "Loom's list of recordings came back empty"),
    ("loom_fetch_zero_ingest", "silent", "every new recording failed to come in"),
    ("scan_feed_degraded", "silent", "a thin round — fewer jobs than the feeds give"),
    ("financials_truncated", "silent", "the ledger read was cut short"),
    ("financials_no_agency", "silent", "the agency side came back empty"),
    ("invoices_link_unreadable", "silent", "a pay-link page could not be read"),
    ("*_logged_out", "down", "signed out — it cannot read anything"),
    ("jarvis_imap_error_*", "down", "cannot sign in to this inbox"),
    ("backup_failed", "down", "the backup was not made"),
    ("proposals_pass_failed", "check", "the proposals pass failed (rooms and contracts landed)"),
    ("contracts_pass_failed", "check", "the contracts pass failed"),
    ("pulse_failed", "check", "the heartbeat read failed"),
    ("messages_pass_failed", "check", "the messages pass failed"),
    ("inflight_failed", "check", "the money-in-flight read failed"),
    ("hire_chats_failed", "check", "the chats with your hires were not read (the job posts did land)"),
    ("sweep_reconcile_mismatch", "check", "mail collected and mail filed do not add up"),
    ("ops_sync_folder_failed", "check", "a folder could not be read"),
    ("ops_sync_reconcile_mismatch", "check", "hours do not match Ops' own total"),
    ("globaltize_landing_ambiguous", "check", "a bank credit fits more than one withdrawal"),
    ("*_landing_unexplained", "check", "a bank credit it cannot pair to a payment"),
    ("invoices_paid_not_in_ledger", "check", "Wise says paid; the receipt is not in the ledger yet"),
    ("finance_stripe_reconcile", "check", "the Stripe export does not reconcile"),
    ("finance_stripe_doctor_red", "check", "the finance doctor is RED"),
    ("finance_payment_mail_unmatched", "check", "payments seen in email are still not in the ledger"),
    ("linkedin_schema_drift", "check", "the tracker's columns changed in Airtable"),
)


def classify_kind(kind: str) -> Tuple[str, str]:
    """(state, words) for one degrade kind."""
    for pat, state, words in _KIND_RULES:
        if pat.startswith("*") and kind.endswith(pat[1:]):
            return state, words
        if pat.endswith("*") and kind.startswith(pat[:-1]):
            return state, words
        if pat == kind:
            return state, words
    return "check", kind.replace("_", " ")


# ── schedules, from the plists themselves ─────────────────────────────────────
_PLIST_CACHE: Dict[str, tuple] = {}
_DAY = {0: "Sun", 1: "Mon", 2: "Tue", 3: "Wed", 4: "Thu", 5: "Fri", 6: "Sat", 7: "Sun"}
_DAYS = {0: "Sundays", 1: "Mondays", 2: "Tuesdays", 3: "Wednesdays", 4: "Thursdays",
         5: "Fridays", 6: "Saturdays", 7: "Sundays"}


def launchd_dir() -> Path:
    return Path(config.V3_ROOT) / "launchd"


def launchd_labels(directory: Optional[Path] = None) -> List[str]:
    """Every job in launchd/ — the top level only. launchd/paused/ holds a
    copy of a plist he stopped, launchd/retired/ the ones that are gone; the
    install script (launchd/install.sh) reads the top level the same way, and
    names a job by its file name."""
    d = directory or launchd_dir()
    return sorted(p.name[:-len(".plist")] for p in d.glob("*.plist"))


def read_plist(path: Path) -> Optional[dict]:
    """A plist as a dict, or None. Two of the repo's plists carry `--` inside
    an XML comment (a command-line flag, explained in prose), which is not
    well-formed XML: launchd shrugs, Python's expat refuses. Comments carry no
    configuration, so on a parse error they are stripped and it is read again."""
    try:
        st = path.stat()
    except OSError:
        return None
    key = str(path)
    hit = _PLIST_CACHE.get(key)
    if hit and hit[0] == st.st_mtime_ns:
        return hit[1]
    raw = path.read_bytes()
    try:
        d = plistlib.loads(raw)
    except Exception:                        # noqa: BLE001 — retry without comments
        try:
            d = plistlib.loads(re.sub(rb"<!--.*?-->", b"", raw, flags=re.S))
        except Exception:                    # noqa: BLE001 — a broken plist must not 500 the page
            d = None
    _PLIST_CACHE[key] = (st.st_mtime_ns, d)
    return d


def _hm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _span(minutes: int) -> str:
    return f"{minutes // 60} h" if minutes % 60 == 0 else f"{minutes} min"


def schedule_words(plist: Optional[dict]) -> Optional[str]:
    """When a job runs, in words, from its plist. launchd reads the hours in
    the Mac's own time zone, which is IST — so these are IST times."""
    if not plist:
        return None
    if plist.get("KeepAlive"):
        return "always on"
    sci = plist.get("StartCalendarInterval")
    si = plist.get("StartInterval")
    if not sci:
        if si:
            return f"every {_span(int(si) // 60)}"
        return "at login" if plist.get("RunAtLoad") else "only when started"
    items = [sci] if isinstance(sci, dict) else list(sci)
    if any("Weekday" in it for it in items):
        by_time: Dict[str, list] = {}
        for it in items:
            by_time.setdefault(_hm(int(it.get("Hour", 0)) * 60 + int(it.get("Minute", 0))),
                               []).append(int(it.get("Weekday", 0)) % 7)
        parts = []
        for t, wds in by_time.items():
            wds = sorted(set(wds), key=lambda w: (w == 0, w))       # Monday first
            parts.append(f"{_DAYS[wds[0]]} {t}" if len(wds) == 1
                         else f"{', '.join(_DAY[w] for w in wds)} {t}")
        return " · ".join(parts)
    if all("Hour" not in it for it in items):                       # hourly
        mins = sorted({int(it.get("Minute", 0)) for it in items})
        if len(mins) == 1:
            return f"hourly at :{mins[0]:02d}"
        steps = {(b - a) for a, b in zip(mins, mins[1:])} | {mins[0] + 60 - mins[-1]}
        if len(steps) == 1:
            return f"every {steps.pop()} min"
        return "hourly at " + ", ".join(f":{m:02d}" for m in mins)
    times = sorted({int(it.get("Hour", 0)) * 60 + int(it.get("Minute", 0)) for it in items})
    if len(times) <= 3:
        return "daily " + " · ".join(_hm(t) for t in times)
    # many a day: the run window starts after the longest gap (the night)
    n = len(times)
    gaps = [((times[(i + 1) % n] - times[i]) % 1440, i) for i in range(n)]
    _, i = max(gaps)
    ring = times[i + 1:] + times[:i + 1]
    steps = {(b - a) % 1440 for a, b in zip(ring, ring[1:])}
    if len(steps) == 1:
        return f"every {_span(steps.pop())}, {_hm(ring[0])}–{_hm(ring[-1])}"
    return "daily " + " · ".join(_hm(t) for t in ring)


# ── small helpers ─────────────────────────────────────────────────────────────
def _ro(db_path: Optional[Path]) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path or config.DB_PATH), timeout=10)
    conn.execute("PRAGMA query_only=ON")
    conn.row_factory = sqlite3.Row
    return conn


def _has_table(conn, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _hours_between(now: datetime, ts) -> Optional[float]:
    dt = ts if isinstance(ts, datetime) else source_health._parse(ts)
    if dt is None:
        return None
    return round(max(0.0, (now - dt).total_seconds() / 3600.0), 1)


def age_words(hours: Optional[float]) -> str:
    """'40 min' / '7 h' / '3 days' — the same rule as the old Health view."""
    if hours is None:
        return "—"
    if hours < 1:
        return f"{max(1, round(hours * 60))} min"
    if hours < 48:
        return f"{round(hours)} h"
    return f"{round(hours / 24)} days"


def _limit_words(hours: Optional[float]) -> Optional[str]:
    """30 -> '30 h', 192 -> '8 days', 80 -> '80 h' (never '3.33333 days')."""
    if not hours:
        return None
    if hours >= 48 and hours % 24 == 0:
        return f"{int(hours // 24)} days"
    return f"{hours:g} h"


def _paused(entry: dict, srcs: List[dict]) -> Optional[str]:
    for s in srcs:
        if s.get("paused"):
            return s["paused"]
    pb = entry.get("paused_by")
    if pb and getattr(config, pb[0], None) == pb[1]:
        return pb[2]
    return None


def _feeds(entry: dict) -> List[dict]:
    out = []
    for f in entry.get("feeds") or ():
        page, _, view = f.partition(":")
        label = PAGES.get(page, page)
        if view:
            label = f"{label} › {VIEWS.get(f, view)}"
        out.append({"page": page, "view": view or None, "label": label})
    return out


def _samples(detail) -> List[str]:
    """Up to two examples out of an anomaly's detail, in words — for a 'teach'
    row that is the subject of the mail it did not know."""
    if not isinstance(detail, dict):
        return []
    out = []
    for s in (detail.get("sample") or detail.get("samples") or [])[:2]:
        if isinstance(s, (list, tuple)):
            s = " — ".join(str(x) for x in s if x)
        elif isinstance(s, dict):
            s = " — ".join(str(s.get(k)) for k in ("date", "subject", "title", "what")
                           if s.get(k))
        s = str(s).strip()
        if s:
            out.append(s[:160])
    return out


# ── the runs, read once per task ──────────────────────────────────────────────
_RECENT = 8


def _task_runs(conn, task: str, cache: dict) -> dict:
    if task in cache:
        return cache[task]
    from modules.cockpit import data as _data     # the run log's own one-liner
    rows = [dict(r) for r in conn.execute(
        "SELECT id, status, started_at, completed_at, duration_ms, metrics_json, error"
        " FROM runs WHERE task_name=? ORDER BY id DESC LIMIT ?", (task, _RECENT))]
    total = conn.execute("SELECT COUNT(*) FROM runs WHERE task_name=?", (task,)).fetchone()[0]
    done = next((r for r in rows if r["status"] != "running"), None)
    if done is None and rows:                     # eight runs in flight: look further
        r = conn.execute(
            "SELECT id, status, started_at, completed_at, duration_ms, metrics_json, error"
            " FROM runs WHERE task_name=? AND status != 'running' ORDER BY id DESC LIMIT 1",
            (task,)).fetchone()
        done = dict(r) if r else None
    recent = []
    for r in rows:
        try:
            metrics = json.loads(r["metrics_json"] or "null")
        except (TypeError, ValueError):
            metrics = None
        recent.append({"id": r["id"], "status": r["status"], "started_at": r["started_at"],
                       "completed_at": r["completed_at"], "duration_ms": r["duration_ms"],
                       "summary": _data._metrics_summary(metrics),
                       "error": (r["error"] or "").strip().splitlines()[0][:200]
                       if r["error"] else None})
    out = {"recent": recent, "total": total, "last": recent[0] if recent else None,
           "done": done}
    cache[task] = out
    return out


def _detail_words(detail) -> Optional[str]:
    """One short line out of an anomaly's detail: its short scalar fields."""
    if not isinstance(detail, dict):
        return None
    bits = [f"{v}" if k in ("workspace", "inbox", "client", "folder") else f"{k}: {v}"
            for k, v in detail.items()
            if isinstance(v, (str, int, float)) and not isinstance(v, bool) and str(v).strip()]
    return " · ".join(bits)[:200] or None


def _latest_anomalies(conn, task: str, kinds: Tuple[str, ...],
                      owned: frozenset) -> Tuple[list, list]:
    """(degrade anomalies, other warnings) on the task's LATEST run — the
    engine's own rule (source_health.source_status), kinds kept, so this page
    can say WHICH 'ran, but…' it is. Other unresolved anomalies on that run are
    returned as warnings: shown, never allowed to change the state. A kind
    some OTHER row owns as its degrade kind (the sorter's run carries every
    inbox's IMAP error) is left to that row."""
    latest = conn.execute("SELECT MAX(id) FROM runs WHERE task_name=?", (task,)).fetchone()[0]
    if latest is None:
        return [], []
    degr, warn, examples = [], Counter(), {}
    for r in conn.execute(
            "SELECT kind, detail_json FROM anomalies WHERE run_id=? AND resolved_at IS NULL"
            " ORDER BY id DESC", (latest,)):
        try:
            detail = json.loads(r["detail_json"]) if r["detail_json"] else None
        except (TypeError, ValueError):
            detail = None
        if r["kind"] in kinds:
            if not any(d["kind"] == r["kind"] for d in degr):
                degr.append({"kind": r["kind"], "detail": detail})
        elif r["kind"] not in owned:
            warn[r["kind"]] += 1
            ex = _detail_words(detail)
            if ex and len(examples.setdefault(r["kind"], [])) < 3:
                examples[r["kind"]].append(ex)
    return degr, [{"kind": k, "n": n, "words": k.replace("_", " "),
                   "examples": examples.get(k, [])} for k, n in warn.items()]


def _read_data(conn, spec: Optional[dict], now: datetime) -> Optional[dict]:
    if not spec:
        return None
    out = {"what": spec["what"], "noun": spec.get("noun") or "data", "at": None,
           "day": None, "age_hours": None, "quiet_hours": spec.get("quiet_hours")}
    try:
        row = conn.execute(spec["sql"], spec.get("args") or ()).fetchone()
    except sqlite3.Error:                         # a table this DB does not have yet
        out["unreadable"] = True
        return out
    v = row[0] if row else None
    if v is None or v == "":
        return out
    kind = spec["kind"]
    if kind == "day":
        out["day"] = str(v)[:10]
        out["at"] = out["day"]
        return out
    dt = (datetime.fromtimestamp(int(v) / 1000.0, tz=timezone.utc) if kind == "ms"
          else source_health._parse(str(v)))
    if dt is None:
        return out
    out["at"] = dt.isoformat()
    out["day"] = dt.astimezone(config.TZ).date().isoformat()
    out["age_hours"] = _hours_between(now, dt)
    return out


def _coverage(conn, spec) -> Optional[str]:
    bits = []
    for name, sources in spec:
        marks = ",".join("?" * len(sources))
        d = conn.execute(f"SELECT MAX(substr(creation_dt,1,10)) FROM transactions"
                         f" WHERE source IN ({marks})", sources).fetchone()[0]
        if d:
            try:
                day = datetime.fromisoformat(d)
                bits.append(f"{name} to {day.day} {day.strftime('%b')}")
            except ValueError:
                bits.append(f"{name} to {d}")
        else:
            bits.append(f"{name}: none yet")
    return " · ".join(bits) if bits else None


# ── one row ───────────────────────────────────────────────────────────────────
def _row(conn, entry: dict, now: datetime, src_by_key: dict, runs_cache: dict,
         rerun: set, ldir: Path, owned: frozenset = frozenset()) -> dict:
    srcs = [src_by_key[k] for k in entry.get("sources") or () if k in src_by_key]
    task = entry.get("task")
    label = entry.get("label")
    plist = read_plist(ldir / f"{label}.plist") if label else None
    runs = entry.get("runs") or schedule_words(plist) or "—"
    paused = _paused(entry, srcs)

    # freshness through the engine: the SOURCES entries, or — for a job with no
    # SOURCES entry — the same check built from this catalogue's own limit
    if not srcs and task and entry.get("max_age_hours"):
        srcs_eval = [{"key": entry["id"], "label": entry["name"], "task_name": task,
                      "max_age_hours": entry["max_age_hours"], "degrade_kinds": (),
                      "empty_ok": bool(entry.get("empty_ok")), "critical": False}]
    else:
        srcs_eval = srcs
    health = [source_health.source_status(conn, s, now) for s in srcs_eval]
    manual = any(h.get("manual") for h in health)
    max_age = min((s["max_age_hours"] for s in srcs_eval), default=None)
    last_success = max((h["last_success"] for h in health if h.get("last_success")),
                       default=None, key=lambda t: source_health._parse(t) or datetime.min.replace(tzinfo=timezone.utc))

    tr = _task_runs(conn, task, runs_cache) if task and not manual else None
    kinds = tuple(k for s in srcs_eval for k in (s.get("degrade_kinds") or ()))
    degr, warnings = (_latest_anomalies(conn, task, kinds, owned) if task and not manual
                      else ([], []))
    data = _read_data(conn, entry.get("data"), now)

    # ── the state: every reason that applies, the worst one wins ──────────────
    reasons: List[dict] = []
    if paused:
        reasons.append({"state": "paused", "words": entry.get("paused_words") or paused,
                        "config": paused})
    elif entry.get("orphan"):
        # its task name is not known, so its runs cannot be read honestly
        reasons.append({"state": "check", "words": "not in the catalogue yet — it needs a"
                                                   " family and a plain name"})
    elif entry.get("always_on"):
        pass                                     # serving this request is the proof
    elif manual:
        h = health[0]
        if h["status"] == "down":
            reasons.append({"state": "never", "words": "no statement has been imported yet"})
        elif h["status"] == "stale":
            reasons.append({"state": "late", "words":
                            f"newest import {age_words(h['age_hours'])} ago; one is due every"
                            f" {_limit_words(h['max_age_hours'])}"})
    elif tr is None or tr["last"] is None:
        reasons.append({"state": "never", "words": "has never run"})
    else:
        done = tr["done"]
        if done and done["status"] == "failed":
            err = (done.get("error") or "").strip().splitlines()
            reasons.append({"state": "down", "words": "last run failed",
                            "detail": err[0][:200] if err else None})
        for h in health:
            if h["status"] == "stale":
                reasons.append({"state": "late", "words":
                                f"no good run for {age_words(h['age_hours'])} — late after"
                                f" {_limit_words(h['max_age_hours'])}"})
            elif h["status"] == "down" and not (done and done["status"] == "failed"):
                reasons.append({"state": "silent",
                                "words": "running, but it has never read anything"})
        for d in degr:
            state, words = classify_kind(d["kind"])
            samples = _samples(d["detail"])
            reasons.append({"state": state, "words": words, "kind": d["kind"],
                            "samples": samples})
        if (data and data.get("quiet_hours") and not data.get("unreadable")
                and not any(r["state"] in ("late", "down") for r in reasons)):
            if data["age_hours"] is None:
                reasons.append({"state": "silent", "words":
                                f"running, but no {data['what'].replace('newest ', '')} yet"})
            elif data["age_hours"] > data["quiet_hours"]:
                reasons.append({"state": "silent", "words":
                                f"running, but no {data['what'].replace('newest ', 'new ')}"
                                f" for {age_words(data['age_hours'])}"})
    reasons.sort(key=lambda r: -RANK[r["state"]])
    state = reasons[0]["state"] if reasons else "up"

    last = tr["last"] if tr else None
    note = entry.get("note")
    if entry.get("coverage"):
        cov = _coverage(conn, entry["coverage"])
        note = f"{cov}" + (f" · {note}" if note else "") if cov else note
    # Run = the allowlisted kick (actions.RERUN_JOBS), never a job that is
    # paused or fed by hand
    run_ok = bool(task) and task in rerun and not paused and not manual
    return {
        "id": entry["id"], "family": entry["family"], "name": entry["name"],
        "label": label, "task": task, "sources": list(entry.get("sources") or ()),
        "reads": entry.get("reads"), "runs": runs,
        "feeds": _feeds(entry), "feeds_also": entry.get("feeds_also"),
        "why": entry.get("why") or (srcs[0].get("why") if srcs else None),
        "note": note,
        "state": state, "tone": TONE[state],
        "state_word": (entry.get("paused_word") or WORDS[state]) if state == "paused" else WORDS[state],
        "phrase": reasons[0]["words"] if reasons else None,
        "reasons": reasons, "warnings": warnings,
        "critical": any(s.get("critical") for s in srcs),
        "freshness_hours": max_age,
        "freshness_words": _limit_words(max_age),
        "manual": manual, "paused": paused,
        "last_success": last_success,
        "last_success_age_hours": _hours_between(now, last_success) if last_success else None,
        "last_run": None if not last else {
            "id": last["id"], "status": last["status"], "started_at": last["started_at"],
            "age_hours": _hours_between(now, last["started_at"]),
            "duration_ms": last["duration_ms"]},
        "running": bool(last and last["status"] == "running"),
        "data": data,
        "recent_runs": tr["recent"] if tr else [],
        "runs_total": tr["total"] if tr else 0,
        "run": run_ok,
        "run_note": None if run_ok else (entry.get("no_run") or ("paused" if paused else
                                         "on its own schedule")),
        "paused_word": entry.get("paused_word") if paused else None,
        "always_on": bool(entry.get("always_on")),
        "severity": SORT[state],
    }


# ── client automations (Ops incidents) ────────────────────────────────────────
def _utc(ts) -> Optional[datetime]:
    """Ops' clock: ISO UTC with a Z ('2026-10-11T00:21:53.896Z')."""
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "").split("+")[0]).replace(
            tzinfo=timezone.utc)
    except ValueError:
        return None


def automations(conn, now: datetime, last_read: Optional[str] = None) -> dict:
    """Client automations from Ops incidents, per client: open ones stuck more
    than OPS_INCIDENT_STUCK_HOURS vs new, and how many closed in 7 days. The
    SAME definitions as Home's Delivery card (home._ops) — stuck is measured
    from the incident's `since`, fixed-in-7-days from `resolved_at` — and
    tests/test_systems_catalogue.py holds the two equal."""
    if not _has_table(conn, "ops_incidents"):
        return {"available": False, "why": "Ops has not been read yet"}
    first = conn.execute("SELECT MIN(first_seen_at) FROM ops_incidents").fetchone()[0]
    if not first:
        return {"available": False, "why": "Ops has not been read yet"}
    stuck_h = getattr(config, "OPS_INCIDENT_STUCK_HOURS", 48)
    now_utc = now.astimezone(timezone.utc)
    week_ago = now_utc - timedelta(days=7)
    try:
        from core import registry
        reg = registry.load()
    except Exception:                             # noqa: BLE001 — a nicer name, not the card
        reg = None

    def client_of(r) -> Tuple[str, str, bool]:
        if r["client_id"]:
            name = None
            if reg is not None:
                try:
                    name = reg.canonical(r["client_id"])
                except Exception:                 # noqa: BLE001
                    name = None
            return r["client_id"], name or r["client_name"] or r["client_id"], True
        k = "ops:" + (r["ops_client_id"] or r["client_name"] or "?")
        return k, r["client_name"] or r["ops_client_id"] or "?", False

    def as_row(r, kind) -> dict:
        since = _utc(r["since"])
        age = (now_utc - since).total_seconds() / 3600 if since else None
        res = _utc(r["resolved_at"])
        return {"automation": r["automation_name"], "ops_name": r["client_name"],
                "state": r["state"], "since": r["since"],
                "age_hours": round(age, 1) if age is not None else None,
                "last_seen": r["last_seen"], "resolved_at": r["resolved_at"],
                "hours_to_fix": round((res - since).total_seconds() / 3600, 1)
                if (res and since) else None,
                "closed_how": r["closed_how"], "occurrences": r["occurrences"],
                "error": (r["top_error"] or "")[:200] or None,
                "url": r["ops_url"], "kind": kind}

    per: Dict[str, dict] = {}

    def bucket(r) -> dict:
        key, name, matched = client_of(r)
        b = per.get(key)
        if b is None:
            b = per[key] = {"key": key, "name": name, "matched": matched,
                            "ops_name": r["client_name"], "url": r["ops_url"],
                            "stuck": [], "new": [], "fixed_7d": []}
        return b

    for r in conn.execute("SELECT * FROM ops_incidents WHERE resolved_at IS NULL ORDER BY since"):
        since = _utc(r["since"])
        age = (now_utc - since).total_seconds() / 3600 if since else 0.0
        kind = "stuck" if age >= stuck_h else "new"
        bucket(r)[kind].append(as_row(r, kind))
    for r in conn.execute("SELECT * FROM ops_incidents WHERE resolved_at IS NOT NULL"
                          " ORDER BY resolved_at DESC"):
        res = _utc(r["resolved_at"])
        if res and res >= week_ago:
            bucket(r)["fixed_7d"].append(as_row(r, "fixed"))
    fixes = [x["hours_to_fix"] for b in per.values() for x in b["fixed_7d"]
             if x["hours_to_fix"] is not None]
    clients = sorted(per.values(), key=lambda b: (-len(b["stuck"]), -len(b["new"]),
                                                  -len(b["fixed_7d"]), b["name"].lower()))
    return {
        "available": True, "since": first, "stuck_hours": stuck_h,
        "open": sum(len(b["stuck"]) + len(b["new"]) for b in clients),
        "stuck": sum(len(b["stuck"]) for b in clients),
        "new": sum(len(b["new"]) for b in clients),
        "fixed_7d": sum(len(b["fixed_7d"]) for b in clients),
        "median_hours_to_fix": round(statistics.median(fixes), 1) if fixes else None,
        "unmatched": sum(1 for b in clients if not b["matched"]),
        "last_read": last_read,
        "last_read_age_hours": _hours_between(now, last_read) if last_read else None,
        "clients": clients,
    }


# ── the reader ────────────────────────────────────────────────────────────────
def _pill(rows: List[dict]) -> dict:
    n = len(rows)
    probs = Counter(r["state"] for r in rows if r["state"] in ATTENTION)
    paused = sum(1 for r in rows if r["state"] == "paused")
    if probs:
        worst = min(probs, key=ORDER.index)
        text = ", ".join(f"{probs[s]} {SHORT[s]}" for s in ORDER if probs.get(s))
        return {"text": f"{text} · {n}", "tone": TONE[worst], "worst": worst}
    if paused == n:
        return {"text": f"Paused · {n}", "tone": "off", "worst": "paused"}
    if paused:
        return {"text": f"All up, {paused} paused · {n}", "tone": "ok", "worst": "paused"}
    return {"text": f"All up · {n}", "tone": "ok", "worst": "up"}


def _orphans(ldir: Path, sources: tuple) -> List[dict]:
    """Jobs the catalogue does not name. The test fails on these; the page
    shows them anyway, under "Not sorted yet", so nothing is ever invisible."""
    known_labels = {e.get("label") for e in CATALOGUE}
    known_sources = {k for e in CATALOGUE for k in (e.get("sources") or ())}
    out = []
    for label in launchd_labels(ldir):
        if label not in known_labels:
            out.append({"id": "plist:" + label, "family": "other", "orphan": True,
                        "name": label.replace("io.etherwise.v3.", ""),
                        "label": label, "task": None, "sources": (),
                        "reads": "—", "feeds": (), "why": None,
                        "no_run": "not in the catalogue yet"})
    for s in sources:
        if s["key"] not in known_sources:
            # a SOURCES entry names its own task, so its health is honest
            out.append({"id": "source:" + s["key"], "family": "other", "name": s["label"],
                        "label": s.get("launchd_label"), "task": s["task_name"],
                        "sources": (s["key"],), "reads": "—", "feeds": (),
                        "why": s.get("why"),
                        "note": "not in the catalogue yet — it needs a family and a plain name"})
    return out


def systems(db_path: Optional[Path] = None, *, _now: Optional[datetime] = None,
            _launchd_dir: Optional[Path] = None) -> dict:
    """GET /api/systems — the catalogue with its live status, grouped by family,
    problems first; and the client automations from Ops."""
    now = _now or datetime.now(config.TZ)
    ldir = _launchd_dir or launchd_dir()
    sources = tuple(getattr(config, "SOURCES", ()))
    src_by_key = {s["key"]: s for s in sources}
    try:
        from modules.cockpit import actions as _actions
        rerun = set(_actions.RERUN_JOBS)
    except Exception:                             # noqa: BLE001 — the page renders without buttons
        rerun = set()
    owned = frozenset(k for s in sources for k in (s.get("degrade_kinds") or ()))
    conn = _ro(db_path)
    try:
        runs_cache: dict = {}
        entries = list(CATALOGUE) + _orphans(ldir, sources)
        rows = [_row(conn, e, now, src_by_key, runs_cache, rerun, ldir, owned)
                for e in entries]
        ops = next((r for r in rows if r["id"] == "ops_sync"), None)
        auto = automations(conn, now, ops["last_success"] if ops else None)
    finally:
        conn.close()

    order = {f["id"]: i for i, f in enumerate(FAMILIES + (OTHER_FAMILY,))}
    pos = {e["id"]: i for i, e in enumerate(entries)}
    fams = []
    for f in FAMILIES + (OTHER_FAMILY,):
        fr = sorted((r for r in rows if r["family"] == f["id"]),
                    key=lambda r: (-r["severity"], pos[r["id"]]))
        if not fr:
            continue
        for r in fr:
            r["family_name"] = f["name"]
        fams.append({**f, "rows": fr, "pill": _pill(fr),
                     "severity": max(max(r["severity"] for r in fr), SORT["up"])})
    fams.sort(key=lambda f: (-f["severity"], order[f["id"]]))

    counts = Counter(r["state"] for r in rows)
    attention = sorted((r for r in rows if r["state"] in ATTENTION),
                       key=lambda r: (-r["severity"], order[r["family"]], pos[r["id"]]))
    att = [{"id": r["id"], "name": r["name"], "family": r["family"], "state": r["state"],
            "state_word": r["state_word"], "phrase": r["phrase"]} for r in attention]
    if att:
        headline = (f"{len(att)} need{'s' if len(att) == 1 else ''} a look: "
                    + "; ".join(f"{a['name']} ({a['state_word'].lower()}): {a['phrase']}"
                                for a in att) + ".")
    else:
        headline = (f"Every system is up — {counts.get('up', 0)} running"
                    + (f", {counts['paused']} paused" if counts.get("paused") else "") + ".")
    return {
        "as_of": now.isoformat(timespec="seconds"),
        "tz": "IST",
        "total": len(rows),
        "counts": {s: counts.get(s, 0) for s in ORDER},
        "attention": att,
        "headline": headline,
        "families": fams,
        "automations": auto,
        "states": {s: {"word": WORDS[s], "tone": TONE[s]} for s in ORDER},
    }
