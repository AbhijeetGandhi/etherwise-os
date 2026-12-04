"""Ops — Etherwise's own operations platform (https://ops.etherwise.io), read into v3.

THE CUTOVER (2026-12-04). The team moved off ClickUp onto Ops: time is logged
there, tasks and sprints live there, and Ops watches every client's Make
organisations. Jay migrated the ClickUp history into Ops first (Horizons and
Globaltize on 2026-11-09, Hermon on 2026-12-03 — 2,996 entries back to January),
so Ops holds the WHOLE history and, from 2026-12-04, is the ONLY source of
hours, tasks and sprints. modules/hours/sync.py (ClickUp) is retired as a
source; its rows stay in hours_entries / hours_tasks / hours_periods as an
archive, because a number already reported to a client must stay explicable.

READERS MUST FILTER ON SOURCE. The migrated history means the same hour now
exists twice — once as the ClickUp row, once as the Ops row. Every reader of
hours_entries has to say `source = 'ops'` (and hours_tasks / hours_periods
`source = 'ops'`), POSITIVELY: the archive's source column carries ClickUp's
own entry source, which is 'clickup', 'clickup_automatic' or 'api', so
`source != 'clickup'` would still double-count two kinds of ClickUp row. And
an Ops period is decided by `work_day` (Ops' own work day), not by the IST date
of start_ms — see migration 050_ops.sql, which is STAGED in
core/migrations/staged/ until it is released (moved into core/migrations/ and
applied with `python3 -m core.db` in the same step — an unapplied file there
stops every scheduled task; sync.py says why).

THIS PACKAGE IS READ-ONLY ON OPS. client.py refuses any method but GET before it
touches the network (the key is an admin key that could delete time entries).

    client.py   the GET-only transport, pagination, 429 backoff
    sync.py     Ops -> hours_entries / hours_tasks / hours_periods (source='ops'),
                ops_fleet, ops_incidents; bin/ops-sync runs it

CONFIGURATION. Every constant this package reads is looked up through `cfg()`
below, which reads core/config.py first. The defaults here are only the values
PROPOSED for core/config.py (agents may not edit it); once a constant is added
there, config wins and the default here is dead — delete it in the same commit.
"""
from __future__ import annotations

from typing import Any

from core import config

# Proposed for core/config.py — see the module docstring. Never read directly;
# go through cfg() so config.py always wins.
_PROPOSED = {
    # The REST base. Every Ops call is a GET under it.
    "OPS_API_BASE": "https://ops.etherwise.io/api/v1",
    # The API key, one line, mode 600, never in git. Missing => a one-line error.
    "OPS_API_KEY_FILE": config.CREDENTIALS_DIR / "ops-api-key.txt",
    # How the key is presented: (header, value template). The format is not
    # documented to us; GET /me is the first call of every run, so a wrong
    # guess fails loudly there instead of half-way through a sync.
    "OPS_AUTH_HEADER": ("Authorization", "Bearer {key}"),
    # Ops allows 120 requests a minute; pace under it rather than meet the 429.
    "OPS_MIN_INTERVAL_S": 0.55,
    # The rolling window re-read on every run (by Ops work day). Entries are
    # edited and moved between days after the fact; anything older is caught by
    # the daily full read.
    "OPS_SYNC_WINDOW_DAYS": 21,
    # A full read (every entry, every sprint's and project's tasks) at least this
    # often; the first run after the gap does it.
    "OPS_FULL_EVERY_HOURS": 24,
    # Tasks are read for this many most recent sprints per active folder on a
    # window run (the EOW report covers the period and the one before it).
    "OPS_TASK_SPRINTS": 3,
    # Days of task activity read on a window run, to date status changes.
    "OPS_ACTIVITY_DAYS": 3,
    # get_task lookups per run: tasks an entry points at that no listing
    # returned, and tasks that left a re-read sprint (deleted or moved?).
    "OPS_TASK_LOOKUPS": 60,
    # Resolved incidents are read over this window ('7d' or '30d').
    "OPS_INCIDENT_RANGE": "7d",
}


def cfg(name: str) -> Any:
    """config.<name> if core/config.py defines it, else the proposed default."""
    if hasattr(config, name):
        return getattr(config, name)
    return _PROPOSED[name]
