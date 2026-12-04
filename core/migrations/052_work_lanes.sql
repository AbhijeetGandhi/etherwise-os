-- 052: where each card sits on the Work board (2026-12-04).
--
-- The redesign (etherwise-v3-cockpit-redesign-2026-12.md, his pick: Direction
-- A) replaces the Today list with a board: Triage -> This week (max 5) ->
-- Waiting on others -> Later -> Done this week. The system decides what a card
-- IS (a call's promises, an invoice to chase, an automation stuck for days, a
-- nudge from the card engine); only Abhijeet decides where it SITS. This table
-- holds that decision and nothing else.
--
-- KEYED ON THE CARD KEY. Call cards are 'call:<source_ref>' (a recording's ref
-- never changes), invoice cards 'invoice:<id>', the automations card
-- 'automations:stuck', engine cards their nudge dedup_key.
--
-- title is a SNAPSHOT taken when the card moved, so "Done this week" can still
-- say what was done after the thing behind it has gone (an invoice that was
-- paid, a nudge the engine cleared). wake_on is for Later: a parked card comes
-- back to Triage on that day by itself.
CREATE TABLE IF NOT EXISTS work_lanes (
    card_key    TEXT PRIMARY KEY,
    lane        TEXT NOT NULL
                CHECK (lane IN ('triage','week','waiting','later','done','dropped')),
    wake_on     TEXT,                       -- YYYY-MM-DD (later / waiting)
    title       TEXT,                       -- snapshot for the Done log
    area        TEXT,                       -- money | clients | sales | team | systems
    note        TEXT,
    moved_at    TEXT NOT NULL,              -- UTC 'YYYY-MM-DD HH:MM:SS'
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_work_lanes_lane ON work_lanes (lane, moved_at);
