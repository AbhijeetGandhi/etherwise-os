-- 053: the Upwork chats with the people he HIRED on his own posts (2026-12-05).
--
-- WHY. The Team page asked him "Is Kamran working? Did the two developers sign
-- NDAs?" and he answered, annoyed: "bro why do you need to ask kamran
-- questions are you not checking the upwork chats". Everything was in those
-- chats; v3 read his CLIENT org's postings and applicants (034) but never the
-- conversations with the people it hired. The hiring rail
-- (modules/upwork/feeds/mcp_hiring.py, task upwork_hiring) now reads them,
-- read-only; modules/upwork/hire_chats.py says what they mean.
--
-- Kept apart from `threads` / `messages` on purpose: those are HIS bidding
-- side (the freelancer and agency orgs) and every sales reader counts them.
-- A hire's chat is the other direction, like upwork_applicants.
--
-- SAFETY. `text` is UNTRUSTED participant content: stored as data, never acted
-- on, rendered as text. Attachment LINKS are never stored (they are signed S3
-- URLs — one is a .env file of credentials); `attachment_names` holds file
-- names only.

CREATE TABLE IF NOT EXISTS upwork_hire_rooms (
    room_id             TEXT PRIMARY KEY,    -- room_<hash> on his CLIENT org
    offer_id            TEXT,                -- list_offers id: the hire itself
    freelancer_id       TEXT,                -- the hire's Upwork user id
    person              TEXT,                -- the room's name for them ("Kamran Mumtaz")
    upwork_name         TEXT,                -- Upwork's short form ("Kamran M.")
    topic               TEXT,                -- the room topic: his post's title
    job_posting_id      TEXT,                -- upwork_job_postings.id when the post is known
    room_type           TEXT,                -- INTERVIEW | ONE_ON_ONE | GROUP
    contract_kind       TEXT,                -- hourly | fixed (from the offer; no rate, ever)
    hired_on            TEXT,                -- the offer's start date (YYYY-MM-DD)
    accepted_at         TEXT,                -- the "accepted your offer" story (UTC ISO)
    latest_story_id     TEXT,                -- newest story held
    latest_message_dt   TEXT,                -- its time (UTC ISO)
    last_activity_dt    TEXT,                -- the room list's lastActivity (UTC ISO)
    last_from           TEXT,                -- who wrote the last HUMAN message
    last_side           TEXT,                -- client | freelancer
    awaiting_reply_from TEXT,                -- Upwork's own turn signal: you | them | NULL
    read_from_dt        TEXT,                -- the oldest story the reads reached (UTC ISO)
    first_seen_at       TEXT NOT NULL DEFAULT (datetime('now')),
    last_seen_at        TEXT NOT NULL DEFAULT (datetime('now')),
    last_read_at        TEXT                 -- when its stories were last read
);

CREATE TABLE IF NOT EXISTS upwork_hire_messages (
    story_id         TEXT PRIMARY KEY,       -- story_<hash>
    room_id          TEXT NOT NULL,
    created_dt       TEXT,                   -- UTC ISO (createdDateTime)
    from_name        TEXT,                   -- "Kamran M.", "Jay P.", "Abhijeet G."
    from_side        TEXT NOT NULL,          -- client | freelancer | system
    from_self        INTEGER NOT NULL DEFAULT 0,
    text             TEXT,                   -- UNTRUSTED participant content, data only
    has_attachment   INTEGER NOT NULL DEFAULT 0,
    attachment_names TEXT,                   -- JSON list of FILE NAMES only, never a link
    mentions         TEXT,                   -- JSON list of the @-mentioned names
    first_seen_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_hire_messages_room ON upwork_hire_messages (room_id, created_dt);
CREATE INDEX IF NOT EXISTS idx_hire_rooms_offer ON upwork_hire_rooms (offer_id);
