"""Promises older than 14 days close themselves unless they matter (2026-12-04).

HIS WORDS. Asked whether the cockpit should only put his own promises on his
plate and close anything older than 14 days, Abhijeet answered: "for now just
do mine and yes close anything older than 14 days if not something very
important". Before this, 1,432 promises were open and 17 had ever been marked
done: the notetaker writes 15-20 per call and nothing ever closed one, so the
Today tab was a pile of week-old "Deliver or update the client." cards.

WHAT "MINE" MEANS. The extractor names an owner at the start of the line when
it can ("Abhijeet will send ..."). Only those are his. A promise with no name
("Add the opt-out tick box ...") is Etherwise's — on a Hermon call that is
nearly always a developer's task, and the team now tracks its work in Ops — so
it is counted on the call's card, never put on his plate one by one. The
team's and the client's promises are not shown at all "for now".

WHAT "VERY IMPORTANT" MEANS. Deterministic and explainable, so the kept list
can say WHY each one was kept:
  * a due date that has not passed yet, or
  * HIS OWN promise about money or paper (invoice, payment, refund, contract,
    proposal, quote, price, budget, milestone, deposit, NDA, tax) made within
    the last MONEY_KEEP_DAYS — older than that it is decided one way or the
    other already.
Measured on 4 Dec before choosing this: keeping every promise that MENTIONS
money kept 71, mostly developer tasks from June about payment automations
("Create a custom property ... for Stripe payment statuses"). A word in a
task is not money at stake; his promise to send a client a proposal is.
Everything else older than LAPSE_DAYS closes.

REVERSIBLE BY CONSTRUCTION. Nothing is deleted. A lapsed promise is
state='dropped' with review_state='lapsed' (commitments' CHECK allows only
open/done/dropped; review_state is free text and already carries 'stale'), so
`reopen()` can put back exactly what this module closed — and nothing a human
dropped by hand. bin/promises-lapse --undo does that.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

LAPSE_DAYS = 14
MONEY_KEEP_DAYS = 45                 # his money/paper promises stay this long
MARK = "lapsed"                      # commitments.review_state for what WE closed
FOUNDER_NAMES = ("abhijeet",)

_LEAD_NAME = re.compile(r"^\s*(?:Mr\.?\s+|Mrs\.?\s+|Ms\.?\s+)?([A-Z][a-z]+)\b")
_MONEY = re.compile(
    r"\b(invoic\w*|payments?|pay|paid|refund\w*|contracts?|agreements?|proposals?|"
    r"quotes?|quotation|pric\w*|milestones?|deposits?|nda|tax\w*|gst|budget)\b",
    re.IGNORECASE)


def owner(text: Optional[str], who: Optional[str]) -> str:
    """'you' | 'unnamed' | 'team' | 'client' — whose promise this is.

    The leading name wins over the extractor's label: "Abhijeet will ..." filed
    under who='us' is his. who='team' / 'client' stay theirs. who='us' with no
    founder name in front is Etherwise's, owner unnamed."""
    m = _LEAD_NAME.match(text or "")
    first = m.group(1).lower() if m else ""
    if first in FOUNDER_NAMES:
        return "you"
    if (who or "") == "team":
        return "team"
    if (who or "") == "client":
        return "client"
    return "unnamed"


def importance(text: Optional[str], due: Optional[str], today: date, *,
               whose: str = "you", made: Optional[date] = None) -> Optional[str]:
    """Why this promise must NOT close on age, or None if it may."""
    d = (due or "")[:10]
    if d:
        try:
            if date.fromisoformat(d) >= today:
                return f"due {d}"
        except ValueError:
            pass
    if whose == "you" and (made is None or (today - made).days <= MONEY_KEEP_DAYS):
        m = _MONEY.search(text or "")
        if m:
            return f"your promise about money or paper ({m.group(1).lower()})"
    return None


def _created_day(created_at: Optional[str]) -> Optional[date]:
    s = (created_at or "")[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def plan(conn, today: Optional[date] = None) -> Dict[str, List[dict]]:
    """What a run WOULD do, without doing it: {'lapse': [...], 'keep': [...]}.

    Only open promises created more than LAPSE_DAYS ago are considered. Kept
    rows carry the reason; lapsed rows carry the owner, so the report can say
    how many of HIS closed versus the team's and the clients'."""
    today = today or date.today()
    cutoff = today - timedelta(days=LAPSE_DAYS)
    out: Dict[str, List[dict]] = {"lapse": [], "keep": []}
    # a promise is as old as the CALL it was made on, not as old as its
    # extraction: Fireflies' backfill on 24 Nov wrote promises from October
    # calls with a November created_at, and those are not fresh
    occurred = {}
    try:
        for r in conn.execute("SELECT source_ref, occurred_dt FROM sources WHERE occurred_dt IS NOT NULL"):
            occurred[r["source_ref"]] = r["occurred_dt"]
    except Exception:
        pass
    for r in conn.execute(
            "SELECT id, who, text, due, created_at, client_id, source_cite FROM commitments"
            " WHERE state='open' ORDER BY id"):
        made = _created_day(r["created_at"])
        said = _created_day(occurred.get((r["source_cite"] or "").split(" @")[0].strip()))
        if said and made and said < made:
            made = said
        if made is None or made >= cutoff:
            continue
        row = {"id": r["id"], "owner": owner(r["text"], r["who"]), "text": r["text"],
               "due": r["due"], "made": made.isoformat(), "client_id": r["client_id"],
               "cite": r["source_cite"]}
        why = importance(r["text"], r["due"], today, whose=row["owner"], made=made)
        if why:
            row["why"] = why
            out["keep"].append(row)
        else:
            out["lapse"].append(row)
    return out


def apply(conn, the_plan: Dict[str, List[dict]], *, now: Optional[str] = None) -> int:
    """Close the planned rows (state='dropped', review_state=MARK). Only rows
    still open are touched, so a promise someone closed in the meantime keeps
    the state they gave it. Returns how many changed."""
    stamp = now or datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    ids = [r["id"] for r in the_plan.get("lapse", [])]
    changed = 0
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        q = ",".join("?" * len(chunk))
        cur = conn.execute(
            f"UPDATE commitments SET state='dropped', review_state=?, updated_at=?"
            f" WHERE state='open' AND id IN ({q})", [MARK, stamp, *chunk])
        changed += cur.rowcount or 0
    return changed


def reopen(conn, *, since: Optional[str] = None) -> int:
    """Undo: reopen what THIS module closed (review_state=MARK), optionally only
    rows it closed at or after `since` (UTC 'YYYY-MM-DD HH:MM:SS')."""
    sql = ("UPDATE commitments SET state='open', review_state=NULL, updated_at=datetime('now')"
           " WHERE state='dropped' AND review_state=?")
    args: list = [MARK]
    if since:
        sql += " AND updated_at >= ?"
        args.append(since)
    cur = conn.execute(sql, args)
    return cur.rowcount or 0


def summary(the_plan: Dict[str, List[dict]]) -> dict:
    by = lambda rows: {k: sum(1 for r in rows if r["owner"] == k)  # noqa: E731
                       for k in ("you", "unnamed", "team", "client")}
    return {"lapse": len(the_plan["lapse"]), "keep": len(the_plan["keep"]),
            "lapse_by_owner": by(the_plan["lapse"]), "keep_by_owner": by(the_plan["keep"])}
