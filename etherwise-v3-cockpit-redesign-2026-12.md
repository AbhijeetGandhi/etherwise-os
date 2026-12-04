# etherwise-v3-cockpit-redesign-2026-12.md — the review, the new shape, three directions

**For:** Abhijeet (to pick), then the build session that builds his pick · **Owner:** Abhijeet · **Written:**
2026-12-04 by the ops chat after walking every tab, sub-view and number of the cockpit on a COPY of the live
database (4 Dec 06:03 IST) served by a throwaway cockpit on a dummy token. Nothing in the cockpit, the
database or any outside system was changed.

**Status: HE PICKED A (4 Dec). PHASE 1 BUILT the same evening** — Home, the Work board, the new nav,
Owed to you (invoices rail), the 14-day promise rule, Ops as the hours source (waiting for its API key).
His answers to §7 and what was built: BUILD_BRIEF.md, "COCKPIT REDESIGN, PHASE 1". Changes against this
spec: the weekly money goal became a rolling 4 weeks plus a month projection (clients pay fortnightly);
the automations goal became "0 stuck more than 2 days" read from Ops incidents; promises are his only.
**PHASE 2 BUILT 5 Dec (early):** Money › Owed to you + Transactions filters, Systems grouped by where
the data comes from (a catalogue a test keeps complete), Clients portfolio + a page per client — BUILD_BRIEF.md,
"COCKPIT REDESIGN, PHASE 2". Changes against this spec: a 4th client word "Quiet"; a Systems state
"Needs a look" beside silent / to teach; "silent" judged on the newest data, not the last run.
**PHASE 3 BUILT 5 Dec:** one Sales page (Overview · Upwork · LinkedIn · Leads & deals · Win-back + Lab),
Team, Week (+ `bin/week-review`, Mondays 07:00 IST — not Sunday night, Ops hours land late) and ⌘K —
BUILD_BRIEF.md, "COCKPIT REDESIGN, PHASE 3". Etherwise Slack skipped on his word ("for now skip").
Changes against this spec: "Lab" lives inside Sales for now (no separate Machine-room page); the
week's lines are templates over the readers (no model); Ask in ⌘K hands off to Knowledge's existing ask.
Left: Etherwise Slack (when he says what to read), removing the old tabs (when he says).

**The clickable prototype (his real numbers, all three directions):**
`~/Desktop/Etherwise/reports/cockpit-redesign-2026-12/cockpit-redesign.html` — one self-contained file, no
network, nothing stored, nothing sent; buttons that would act show what they would do. Opens on the proposal
(`#proposal`); directions at `#A/home`, `#B/home`, `#C/home`; `?theme=light` for light. Source + how to rebuild
it: `reports/cockpit-redesign-2026-12/source/README.md`. Scratch dumps and probes: `var/redesign/` (ignored).

His ask, 4 Dec: *"the today tab is totally useless … the tasks that open up there I don't really know what
that is about … I need this cockpit to be redesigned … so that I can see actual progress we are making … in
money tab the filter needs to be better … the systems that we have I need to arrange in a nicer way like
these are system groups by gmail watcher like wise emails … I just need to see my business in a much nicer
way … even rebranding the tabs that we have in the side panel … propose me multiple designs."*

Build conventions stay those of `CLAUDE.md` and `UI_BUILD_BRIEF.md` (see §8).

---

## 0. The diagnosis in one paragraph

The cockpit is organised around the machines that feed it (the scanner, the mail rails, the review queue),
not around the five questions he opens it with: **Are we winning? What needs me? How is each client? Where is
the money? Is everything running?** The data for all five already exists. It is scattered across ten tabs,
counted differently in different places, and the first screen is 45 promises an AI pulled out of call
transcripts that he cannot act on. The fix is a new shape — business pages first, the machine one level down
— and four changes underneath that make the numbers tell the truth (promise lifecycle, one definition per
number, invoices, a systems catalogue). A new skin over the same data would reproduce the same problems.

---

## 1. What I found (all from the 4 Dec 06:03 IST copy)

1. **Today is a pile of AI-extracted promises.** 54 cards; 45 are promises pulled from call transcripts, all
   45 overdue (median 8 days, oldest 28); 25 titles cut at 80 characters; 44 carry the same action
   ("Deliver or update the client."); 24 come from calls named "Impromptu Google Meet Meeting". **0 of 54 show
   a client — yet 53 of the 68 open promise cards have one in the database** (the screen drops it). Some are
   not his ("Lucas will…", "Raza will…"). Behind them: **1,420 open promises; 17 ever marked done.**
2. **Progress is real and nowhere he looks first.** Revenue $12,633 (Dec 2025) → $29,405 (Nov 2026), +133%;
   November the best month, +34% on October. That lives in a table on Money › History (its chart drew empty in
   the capture); delivery (Hermon's Sprint 25: 220 h, 135 tasks) under Reports; the $240,020 from clients first
   met on Upwork this year is the third sub-tab of Pipeline; the LinkedIn 90-day check is its own tab.
3. **The same question gets different answers.** Clients says 32 "working with you now" (17 have not paid in
   4+ months); Pipeline says 9 paying; the context pack says "73 paying" (it means ever paid). Today says one
   system is late, Upwork says every rail is fine, Activity says two need a look. Money calls December's $471
   "billed" when it was received. November is $29,405 on Money and $29,743 in the context pack (one nets
   refunds, the other does not).
4. **Money he is owed does not exist in the cockpit.** The ledger records cash that arrived; it has no
   invoices. **$8,614.50 owed:** Horizons #092 $1,914 (10 days late), Adelye #085 $650 (20 days late),
   Consulting Systems (Hermon) #095 $6,050.50 (due 2 Dec). **$1,296.75 paid but not in the bank:** PayPal
   $825.50 since 17 Nov, Razorpay $471.25 since 2 Dec. Source: his Wise register (screenshots, 2 Dec).
5. **The Money filter cannot answer simple questions.** Month, bucket, source + a search box — no client, no
   in-vs-out, no date range, no amount. The amount column is pushed off-screen by long bank descriptions; the
   default total (−$107,263) mixes in transfers between his own accounts; sources show internal names
   ("Razorpay-mail", "Upwork-CSV").
6. **Systems are a flat list in engineering words, and it missed the real problem.** Health lists 27 + 3
   rows and "Every system" 60 (one-off June scripts included); names like "Jarvis IMAP (abhijeetgandhi01)";
   nothing grouped by where the data comes from. `kb_daily` (call recordings) and the ClickUp hours sync are not
   on the health list — and **ClickUp's newest time entry is 24 Nov**, so hours, finished tasks and the
   weekly client report have been quietly frozen 10 days with no alarm. The one amber alarm (colouring Today,
   Money and the header) is a PayPal fee-invoice email the reader did not recognise; no money at risk.
7. **Clients' broken automations are a footnote.** 152 Make.com failure emails across 54 scenarios in 30
   days — Horizons ABA 75, Hipp Health 35, Homestyling 23 (by scenario name). One tile at the bottom of
   Activity.
8. **Sales is split three ways and the constraint is not named.** Pipeline, Upwork and LinkedIn each have a
   funnel (two for Upwork). Leads shows 11 "new leads": 7 rows are CCOH (a client since 19 Nov), one is a GST
   helpdesk ticket. No screen says: **one Upwork proposal a week for four weeks against his quota of ten, with
   65 drafts written**, while LinkedIn is at 0 of 5 buyer conversations on day 56 of 90.

**Verified:** every monthly revenue figure in the prototype (Dec 2025 → Dec 2026, 13 months) equals the
cockpit's own Money reader to the cent; October's and November's costs by bucket (payroll, platform fees,
tax, tools, owner draws) equal `/api/money/transactions` sums to the cent (`var/redesign/verify_money.sh`).

---

## 2. The new shape (all three directions share it)

**Business** — seven pages, each answering one question:

| Page | Question | What's on it |
|---|---|---|
| **Home** | Are we winning? | Depends on the direction (§3) |
| **Work** | What needs me? | The board: Triage → This week (max 5) → Waiting on others → Later → Done this week |
| **Clients** | How is each account? | Portfolio: health with reasons, 12 months, last 90 days + share, owed, done (2 wks), automation fails (30 d), last contact, calls (14 d); **a page per client** (overview, money, delivery, promises by call, automations) |
| **Sales** | Where's the next client? | Every channel side by side (Upwork, LinkedIn, cold email, referrals & inbound) + one deals board; tabs Upwork · LinkedIn · Leads & deals · Win-back |
| **Money** | Where's the money? | Overview (in / out / left / draws for any month, who paid, how it arrived, what it cost, 13 months) · **Owed to you** (new) · Transactions (new filters) · Cash · Statements |
| **Team** | Who's doing what? | Joining now (onboarding steps), open job posts, hours per person, payroll per month (totals only) |
| **Week** | How did the week go? | Five generated lines, the scorecard, small charts, decisions waiting (from STRATEGY.md) |

**Machine room** — Systems (grouped, §5.5) · Client reports · Knowledge · Lab (scanner lists, proposal
research, tests) · Run log (the day's runs, AI spend, the doctor's checks). **⌘K** jumps to any page, client
or transaction and asks the knowledge base.

Where today's tabs go (nothing is thrown away):

| Today's tab | Where it goes |
|---|---|
| Today | Home (numbers + "Needs you") and Work (the board). Promise cards become one card per call, in Triage. |
| Pipeline | Flow, Conversations, Leads, After the hire → Sales. Scanner, proposal research, Tests → Lab. |
| Upwork | Inbox → Work (Triage / Waiting). Jobs → Sales › Upwork (best drafts) and Lab (every list). |
| LinkedIn | Sales › LinkedIn — every chart kept, one level down. |
| Money | Overview, Owed to you (new), Transactions (new filters), Cash, Statements. |
| Clients | The portfolio + a page per client. |
| Reports | Weekly client report → Machine room, linked from each client. Hours → Team and each client's Delivery. |
| Knowledge | ⌘K "Ask…" anywhere; dossier facts on client pages; the library stays in Machine room. |
| Activity | Health + Every system → Systems (grouped). Run log and AI spend → Run log. |
| Review | → Work › Triage, one decision per item with a suggested answer (eSignatures mail goes to Team, not "which client?"). |

---

## 3. Three directions — same pages, different first screen

**A · Scoreboard — MY PICK.** Home asks *"Are we winning?"*: this month against $35k with last month's
same-day marker ("by this point in November you had $3,670"), the daily pace needed, owed / on its way / cash;
thirteen months of money in vs left after costs (click a month → its transactions); **Needs you** (at most
six, each saying why); **Done this week**; the **weekly scorecard** (§4); who pays you (25% concentration
line), new business, delivery. Work is the board; Week writes the review every Sunday.
*Best for:* seeing progress, a weekly rhythm, spotting the constraint. *Weaker at:* running a whole day from it.

**B · Board.** Home asks *"What's in motion?"*: the board is the first screen, with four small gauges on top
(December so far, owed, Upwork proposals this week, buyer conversations). The scoreboard is its own page.
*Best for:* working from the cockpit all day. *Weaker at:* trends — what's moving, not whether he's growing.

**C · Clients.** Home asks *"How is each account?"*: the portfolio table is the first screen, grouped
paying now / new / watch, then the 17 idle Upwork contracts and 49 win-back candidates. Sales and the board
sit beside it. *Best for:* account management, concentration, delivery. *Weaker at:* lead generation and
internal work.

**Why A:** he asked to *see the progress we are making*; A puts that first and keeps the board — the thing he
wondered about — one click away (Work), and every card on it says why it is there. If he would rather run his
whole day from the cockpit, B is the same product with the board in front; that is the one call I need from him.

---

## 4. The weekly scorecard (A's centre; B and C show it on Week)

Eight numbers, 13 weeks (Mon–Sun, IST), green = hit the goal, hatched = week in progress / partial, `—` = not
measured (never 0). Every cell drills to its rows.

| Row | Counts | Goal (proposed — §7 Q5) | Source |
|---|---|---|---|
| Money received | received, net of refunds | $8.1k ($35k ÷ 4.33) | ledger (`pnl_bucket` revenue + refund) |
| Upwork proposals sent | cold + invitations (detail splits) | 10 | Upwork proposals |
| Upwork clients who wrote back | replies | 2 | Upwork funnel facts |
| LinkedIn comments | | 70 | LinkedIn tracker |
| LinkedIn posts | | 3 | LinkedIn tracker |
| Team hours logged | | none | ClickUp (or Ops, §7 Q2) |
| Tasks finished | | none | ClickUp (or Ops) |
| Client automations that failed | distinct Make scenarios (detail: emails) | 0 | Make failure emails on contact@ |

---

## 5. What changes underneath (the part that makes the screens honest)

1. **Promises from calls get a lifecycle** (medium). One card per call, not per promise. Each promise is
   sorted once: **yours** → the board; **the team's** → its owner on Team; **the client's** → Waiting;
   unnamed → "no owner". Anything older than 14 days closes itself unless kept. Show the client the database
   already has (53 of 68). Identity rules hold: the board is a view over `nudges`, not a new card store; a call
   card is a new key form (e.g. `call:<source_ref>`) and **must be added to `nudges.followup_key_forms`** with
   `tests/test_card_identity.py` extended; decisions keep flowing through `modules/chief_of_staff/decisions.py`.
2. **One definition per number** (quick). Revenue = received, net of refunds — Money, Home, Clients and the
   context pack alike. A paying client = paid in the last 45 days. One health status for the whole cockpit
   (late = past its freshness limit; silent = ran but no new data).
3. **Invoices come in automatically** (medium). An `invoices` table (number, client, billed to, issued, due,
   amount, state, the receipt that paid it) → Owed to you, aging buckets, chase cards that close themselves
   when the money lands. Source per §7 Q3: Wise's invoice emails (+ PayPal's/Razorpay's), or a weekly drop.
4. **Hours and tasks from where the team actually works** (medium). If the team moved to the Ops console,
   read Ops instead of ClickUp — and alarm on "running but no new data", which would have caught 24 Nov the
   next morning.
5. **A systems catalogue** (quick). One entry per system: family, plain name, what it reads, when it runs,
   what it feeds, its freshness limit, whether "Run" is allowed. Families as in the prototype: Email watchers —
   contact@ (Globaltize, Razorpay, client mail sorter) · Email watchers — inbox 01 (Wise, PayPal, receipts
   cross-check) · Upwork (scanner, heartbeat, proposals/rooms/contracts, messages, earnings + connects, weekly
   finance, funnel, conversation reader, own job posts, win-back) · Payments & bank (Stripe, statements) ·
   Calls & knowledge (Fathom/Fireflies/ClickUp notetaker, Loom) · Delivery & team (ClickUp, Slack) · Sales
   tools (LinkedIn tracker, CRM copy) · Briefs & housekeeping (AM/PM brief, card sweep, catch-up, backup). An
   unrecognised email is "to teach", not an alarm. One-off scripts archived. Problems sort to the top.
6. **Client automations matched once** (quick). Map each Make scenario to its client once (confirm in the
   UI); failures show on the client page and the scorecard. Today 11 failures in 5 scenarios match no client,
   and 8 more come from "TEMP … delete me" test scenarios (delete them).
7. **Leads that move themselves** (medium). Group by company; existing clients and non-buyers never count as
   leads; a lead moves on evidence (a reply, a call, a contract) instead of a dropdown nobody changes.
8. **The week writes itself** (medium). Generate Week every Sunday from the scorecard — the board memo,
   automated (the last hand-written one was 27 Aug).

New readers this needs (everything else exists): a monthly P&L series built on `modules.finance.pnl` (the
prototype's left-after-costs, matched to `/api/money/transactions` to the cent), `scorecard(weeks=13)`, the
client health function (explainable; never "at risk" from receipts alone — a payment drop says "check
invoices and hours", his 27 Aug rule), the invoices reader, the systems catalogue.

---

## 6. How I'd build it — four phases, each usable on its own

1. **The new shape.** New sidebar (Business / Machine room) and the Home he picks; the Work board from today's
   data with promises grouped by call; one definition per number; Systems grouped and renamed; every old tab
   reachable under Machine room until he says remove. *Done when:* Home's month, target, same-day and 13 months
   equal Money to the cent (test); the 45 promise cards become one card per call; every card has a why and a
   source, and a client wherever the database has one; This week holds at most 5; ClickUp shows "silent";
   `kb_daily` and the hours sync are on Systems.
2. **Money and clients.** Owed to you + the invoice reader; Transactions with views (money in / out / payroll
   / fees / tools / draws / between accounts / everything), filters (range, client, paid through, category,
   amount), search syntax (`client:hermon via:wise >1000`), group-by, totals that leave out money moving
   between his own accounts, the amount column always visible; the Clients portfolio and a page per client.
3. **Sales, team and the week.** One Sales page; leads that move; Team (hires, roles, hours from Ops or
   ClickUp, payroll as monthly totals); Week generated every Sunday.
4. **Finish.** ⌘K everywhere with "Ask the knowledge base"; remove the old tabs; light + dark screenshots,
   tests, `bin/cockpit reload` — before each phase is his.

---

## 7. Questions for him (asked 2026-12-04)

1. **Which direction?** A (my pick), B or C — or A with a switch that puts the board in front on days he
   wants to work from it.
2. **Did the team move time tracking and tasks from ClickUp to the Ops console?** ClickUp's newest time entry
   is 24 Nov. If yes, the cockpit reads Ops for hours, tasks and the weekly client report.
3. **Can the cockpit read his Wise invoices from email** (so Owed to you fills itself) — or a weekly export?
4. **Promises from calls: only his on his plate?** Team's to the team view, client's tracked as Waiting,
   anything older than 14 days closes unless kept.
5. **Scorecard goals:** $8,100/week received, 10 Upwork proposals, 2 replies, 70 LinkedIn comments, 3 posts,
   0 failing client automations — anything to add (cold-email meetings from January)?
6. **Dark or light?** The prototype does both.

---

## 8. Laws carried (unchanged)

`—` means not measured, `0` is a real zero · every figure drills to its rows · Money is doctor-gated (no
finance figure on RED) and reads the audited readers, never hand-written SQL · drafts only, nothing sent;
read-only on every outside system · individual pay never on a business page (monthly totals only) · card
identity through `followup_key` / `card_subjects` / `decisions.py` · `bin/cockpit reload` after Python changes ·
tests green and both themes screenshotted before a phase is called done.
