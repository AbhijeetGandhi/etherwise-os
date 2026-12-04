-- 050: Ops (ops.etherwise.io) replaces ClickUp as the source of hours, tasks,
-- sprints and Make incidents (2026-12-04). Written by modules/ops/sync.py.
--
-- THE CUTOVER. The team moved off ClickUp onto Etherwise's own Ops platform,
-- and Jay migrated the ClickUp history INTO Ops (Horizons and Globaltize on
-- 2026-11-09, Hermon's 2,996 entries back to January on 2026-12-03). So from
-- 2026-12-04 Ops is the ONLY hours source, and it holds the full history.
--
-- THE SAME HOUR NOW EXISTS TWICE. The ClickUp rows stay in hours_entries as an
-- archive — a number that went to a client has to stay explicable — and the
-- Ops copy of the same work lands beside them with source='ops'. A reader that
-- sums hours_entries without `source = 'ops'` counts every migrated hour
-- twice. Filter POSITIVELY on 'ops': the archive's own source column holds
-- ClickUp's entry source ('clickup', 'clickup_automatic' AND 'api' — measured
-- on the live DB 2026-12-04: 3,390 / 1,352 / 1,338 rows), so `source !=
-- 'clickup'` would still let two ClickUp kinds through. hours_tasks and
-- hours_periods had no source column; they get one here, and NULL there means
-- the ClickUp archive.
--
-- THE WORK DAY IS THE BILLING RULE. Ops dates every entry with the work day it
-- counts on ('day', IST), and that is not always the calendar day of its start:
-- entry 4114 started 2026-11-24 00:15 IST and counts on 2026-11-23, because a
-- day that ends at 4 AM is still the same working day. A sprint's hours are
-- "every entry dated inside its days" by THAT day. start_ms keeps the true
-- start; work_day keeps the rule. A reader that decides an Ops period by
-- start_ms puts late-night hours in the wrong sprint at every boundary.
ALTER TABLE hours_entries ADD COLUMN work_day TEXT;           -- YYYY-MM-DD, Ops' 'day'
ALTER TABLE hours_entries ADD COLUMN billing TEXT;            -- 'billable' | 'on_us', Ops' word
ALTER TABLE hours_entries ADD COLUMN medium TEXT;             -- ui | api: how it was logged
ALTER TABLE hours_entries ADD COLUMN source_updated_ms INTEGER; -- Ops' updatedAt: an edit is visible
CREATE INDEX IF NOT EXISTS idx_hours_entries_source_day
    ON hours_entries (source, work_day);
CREATE INDEX IF NOT EXISTS idx_hours_entries_source_space
    ON hours_entries (source, space_id);

-- status keeps Ops' DISPLAY label ("Client review"), the same kind of value the
-- ClickUp rows hold ("NEEDS CLIENT REVIEW"), so the EOW report's substring rule
-- (config.HOURS_AWAITING_CLIENT) and the text a client reads both still work.
-- status_code is Ops' own enum: to_do | in_progress | on_hold |
-- internal_review | client_review | done.
ALTER TABLE hours_tasks ADD COLUMN source TEXT;               -- 'ops'; NULL = ClickUp archive
ALTER TABLE hours_tasks ADD COLUMN status_code TEXT;
CREATE INDEX IF NOT EXISTS idx_hours_tasks_source
    ON hours_tasks (source, space_id);

-- One row per Ops sprint. A sprint Ops stops returning is not deleted: it is
-- set parse_ok=0 with a note and gone_at, which is how this table already
-- shows a period it cannot stand behind — visibly, never by silence.
ALTER TABLE hours_periods ADD COLUMN source TEXT;             -- 'ops'; NULL = ClickUp archive
ALTER TABLE hours_periods ADD COLUMN url TEXT;
ALTER TABLE hours_periods ADD COLUMN gone_at TEXT;

-- Make incidents as Ops tracks them: one row per incident, keyed on the
-- automation and the moment it opened, so a scenario that fails, recovers and
-- fails again is two incidents, not one row overwritten. An open incident that
-- leaves Ops' open list without a resolvedAt gets resolved_at = when the sync
-- first saw it gone, and closed_how says so — the cockpit never shows a
-- resolution time Ops did not give without saying whose it is.
-- top_error is INTERNAL: Ops warns its raw Make error text can carry record ids
-- and customer names. It is never copied into anything a client receives.
CREATE TABLE IF NOT EXISTS ops_incidents (
    id                 TEXT PRIMARY KEY,      -- service_ref || '|' || since
    client_id          TEXT,                  -- registry id; NULL = not resolved, never guessed
    ops_client_id      TEXT,
    client_name        TEXT,                  -- Ops' name for the client
    automation_name    TEXT,
    scenario_id        TEXT,
    service_ref        TEXT NOT NULL,         -- make:<zone>:org_<id>:scn_<id>
    shared_with_client INTEGER,
    state              TEXT NOT NULL,         -- failing | not_running | recovering | resolved
    severity           TEXT,
    since              TEXT NOT NULL,         -- ISO UTC, as Ops gives it
    last_seen          TEXT,
    resolved_at        TEXT,                  -- Ops' resolvedAt, else when the sync saw it go
    closed_how         TEXT,
    minutes            INTEGER,
    occurrences        INTEGER,
    acked_by           TEXT,
    top_error          TEXT,
    ops_url            TEXT,
    first_seen_at      TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ops_incidents_open
    ON ops_incidents (resolved_at, client_id);
CREATE INDEX IF NOT EXISTS idx_ops_incidents_client
    ON ops_incidents (client_id, since);

-- Ops' Overview per client, one row per client per IST day; the last read of
-- the day wins. A day's row is what the fleet looked like over the 24 hours
-- before that read. uptime is NULL when none of the client's shared
-- automations ran — Ops' own rule, and not the same claim as 0%.
CREATE TABLE IF NOT EXISTS ops_fleet (
    day              TEXT NOT NULL,           -- IST day of the read
    ops_client_id    TEXT NOT NULL,
    client_id        TEXT,                    -- registry id; NULL = not resolved
    client_name      TEXT,
    automations      INTEGER,
    runs             INTEGER,
    failed_runs      INTEGER,
    needs_attention  INTEGER,
    uptime           REAL,
    quota_pct        REAL,
    projected_pct    REAL,
    risk             TEXT,                    -- Ops' word: clear | attention | over_quota | no_runs
    status           TEXT,                    -- Ops' sentence: "9 need attention"
    plan             TEXT,
    range_label      TEXT NOT NULL DEFAULT '24h',
    ops_synced_at    TEXT,                    -- when Ops last polled Make
    synced_at        TEXT NOT NULL,           -- when this sync read it
    PRIMARY KEY (day, ops_client_id)
);
CREATE INDEX IF NOT EXISTS idx_ops_fleet_client
    ON ops_fleet (client_id, day);
