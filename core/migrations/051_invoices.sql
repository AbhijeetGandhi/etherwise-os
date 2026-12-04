-- 051: Invoices he has SENT and not yet been paid for — "Owed to you"
-- (2026-12-04). Written by modules/finance/invoices.py (bin/finance-invoices).
--
-- STAGED, NOT RELEASED. This file sits in core/migrations/staged/ on purpose:
-- runner.run_task refuses EVERY task while a .sql in core/migrations/ is
-- unapplied to the live DB (four live jobs failed MigrationsPending on
-- 2026-12-04 within 13 minutes when another module landed one there).
-- Releasing it is one move into core/migrations/ plus `python3 -m core.db`,
-- done together. Until then only test and scratch databases get it
-- (invoices.ensure_schema), and the dry run builds it in memory.
--
-- WHY THIS EXISTS. The ledger only records money that ARRIVED. An invoice
-- that went out and was never paid is invisible to every page, so "who owes
-- us what" lived in Abhijeet's head and a register he keeps by hand. He
-- invoices by EMAIL with a Wise payment-request link (wise.com/pay/r/<id>),
-- from contact@ (Hermon) and from inbox 02 (Horizons, Adelye), and Abhijeet
-- gave the system permission to read all of his mail (4 Dec 2026).
--
-- ONE ROW PER PAY LINK, keyed 'wise:<link id>'. The link IS the invoice: a
-- reminder email ("here's the link to the previous pending invoice ...")
-- carries the same link again, so keying on the link is what stops a chased
-- invoice from being counted once per email. The FIRST link in an email is
-- that email's new invoice; later links are reminders of earlier ones.
--
-- THE STATE COMES FROM WISE, NOT FROM US. A plain GET of the pay link says
-- whether it is still asking for money: og:title "Etherwise is invoicing
-- 1914 USD" while open, "Paying with Wise" once it is not. The page's own
-- data then says WHY it closed: 'payment-request.status.paid', or
-- 'invalidated' (he cancelled it — measured 2026-12-04 on the 29 Jul link he
-- replaced with a corrected one, and on CCOH's $500 audit-fee link). A
-- cancelled link is NOT a paid invoice, which is why closed_reason exists and
-- why only a 'paid' (or unexplained) close is ever matched to a receipt.
--
-- THE AMOUNT IS ONLY VISIBLE WHILE THE LINK IS OPEN. A closed page shows no
-- amount, so amount_minor is captured on every read while open and KEPT after
-- the link closes. An invoice first seen already closed has no amount, and is
-- not matched on a guess.
--
-- DATES. issued_on is the IST date of the earliest email of his that carried
-- the link (the rule he gave); wise_issued_on / wise_due_on are what the Wise
-- invoice itself says, kept as facts beside it because the two differ (an
-- invoice can be raised on Wise days before it is emailed). due_on is
-- issued_on + the client's payment terms (invoices.TERMS_DAYS).
--
-- ATTRIBUTION is the recipients' addresses through the client registry
-- (config/clients.yaml `emails:`), then — only when no recipient resolves —
-- the exact name the Wise invoice is made out to. Unresolved stays
-- client_id NULL with the recipients kept in billed_to, never a guess.
CREATE TABLE IF NOT EXISTS invoices (
    id               TEXT PRIMARY KEY,        -- 'wise:<link id>'
    provider         TEXT NOT NULL,           -- 'wise'
    url              TEXT NOT NULL,           -- https://wise.com/pay/r/<link id>
    client_id        TEXT,                    -- registry id; NULL = not resolved
    billed_to        TEXT,                    -- recipients of the earliest email (To + Cc)
    customer_name    TEXT,                    -- who the Wise invoice is made out to (open pages only)
    invoice_no       TEXT,                    -- INV-2627-092: Wise's reference, else the PDF's name
    period_label     TEXT,                    -- '11/16 - 11/29', 'Nov 9 - Nov 22', 'FY 26-27'
    subject          TEXT,                    -- of the earliest email
    mailbox          TEXT,                    -- 'contact@' | 'inbox02'
    first_msg_id     TEXT,                    -- RFC 822 Message-ID of the earliest email
    permalink        TEXT,                    -- one click to that email
    issued_on        TEXT NOT NULL,           -- YYYY-MM-DD IST, earliest email
    due_on           TEXT,                    -- issued_on + payment terms
    wise_issued_on   TEXT,                    -- the Wise invoice's own issue date
    wise_due_on      TEXT,                    -- the Wise invoice's own due date
    amount_minor     INTEGER,                 -- captured while open, kept after close
    currency         TEXT,
    -- open | closed | unknown (never read yet) | foreign (someone else's link)
    state            TEXT NOT NULL,
    closed_reason    TEXT,                    -- paid | invalidated | <other Wise code> | NULL
    state_checked_at TEXT,                    -- last SUCCESSFUL read of the page (UTC)
    check_error      TEXT,                    -- the last read's failure; NULL when it worked
    closed_seen_on   TEXT,                    -- IST date a read first saw it closed
    -- the ledger receipt that paid it. UNIQUE: one receipt pays one invoice,
    -- so two invoices for the same amount can never both claim one payment.
    paid_txn_key     TEXT,
    paid_on          TEXT,
    note             TEXT,
    first_seen_at    TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_invoices_state_client
    ON invoices (state, client_id);
CREATE INDEX IF NOT EXISTS idx_invoices_issued
    ON invoices (issued_on);
CREATE UNIQUE INDEX IF NOT EXISTS idx_invoices_paid_txn
    ON invoices (paid_txn_key) WHERE paid_txn_key IS NOT NULL;

-- Every email of his that carried a pay link — the issue email and each
-- reminder. ENTRIES, NOT A COUNTER: the issue date is "the earliest of these",
-- and keeping the emails is what lets that be checked (and what makes a
-- rescan over an overlapping window idempotent — the key is the email).
-- own = 0 when the link only appeared in quoted text (a "thanks" reply under
-- the client's message), which is not a chase. first_in_mail = 1 for the
-- first of his own links in that email: the email's new invoice.
CREATE TABLE IF NOT EXISTS invoice_mails (
    invoice_id     TEXT NOT NULL,
    msg_id         TEXT NOT NULL,             -- RFC 822 Message-ID (else the provider's id)
    mailbox        TEXT NOT NULL,
    sent_at        TEXT,                      -- ISO, as the mail says
    sent_on        TEXT NOT NULL,             -- YYYY-MM-DD IST
    own            INTEGER NOT NULL,
    first_in_mail  INTEGER NOT NULL,
    period_label   TEXT,                      -- what this email called the period
    recipients     TEXT,                      -- To + Cc, ours removed
    subject        TEXT,
    permalink      TEXT,
    first_seen_at  TEXT NOT NULL,
    PRIMARY KEY (invoice_id, msg_id)
);
CREATE INDEX IF NOT EXISTS idx_invoice_mails_sent
    ON invoice_mails (invoice_id, sent_on);
