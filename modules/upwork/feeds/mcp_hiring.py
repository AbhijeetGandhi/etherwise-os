"""Phase 3 — the hiring side. Abhijeet, 2026-08-27 00:30: "In — the applicant
pull".

Everything else in `modules/upwork/` is him bidding on other people's work.
This is the other direction: his OWN postings on the CLIENT org
(config.UPWORK_ORGS["client"]) and the people bidding on him. The tables are
deliberately separate — one table holding both sides is how a win rate ends up
counting the wrong direction.

WHY IT MATTERS TODAY. The LinkedIn Ghostwriter post went up on 21 August. Six
days later it had **9 applicants, 4 of them never opened, 6 shortlisted, 0
offered** and nothing in v3 could say so; the only place that number lived was
a browser tab. A shortlist that never becomes an offer is a hire that quietly
does not happen.

WHAT IT READS (daily):
  * `get_job_posting list` — PAGE-based (has_more + next_page, not a cursor).
    It already carries the whole funnel: applicants, new_applicants,
    shortlisted, messaged, offered, hired, pending_invitations. "How many
    applied" needs no second call.
  * `list_client_proposals list` per OPEN posting that has applicants — the
    list card carries a `cover_letter_snippet` and a totalCount.
    NOT `get_client_dashboard`, which inlines every cover letter in full
    (thousands of characters a run) to answer the same question.
  * `get_rate_insights` per open posting, at most once every
    MCP_RATE_INSIGHT_DAYS — what the market pays for the work he is buying.
    This tool REFUSES the freelancer org; the client org is the one that
    answers.

TWO WIRE FACTS:
  * SHORTLISTED AND READ ARE ANNOTATIONS, not statuses. `annotations[]` holds
    Read / Shortlisted / Recommended / Sponsored, while `status.status` is the
    client-side vocabulary (Created = applied, Activated = invitation
    accepted, Archived). A shortlisted applicant is still 'Created'.
  * `bid` is a display string ("USD 15.0") and the wire's rawValue is EMPTY on
    this side, so the number is parsed out of the display or it is not known.
    Never invented.

THE CHATS WITH THE PEOPLE HE HIRED (2026-12-05). The Team page asked him "Is
Kamran working? Did the two developers sign NDAs?"; he answered "bro why do
you need to ask kamran questions are you not checking the upwork chats". So
the same run, on the same org, now also reads those chats:
  * `list_offers list` states=[contract_started] — who he hired, on which
    post, from when (newest first; one call). The offer's own text and terms
    are never kept: they carry the rate;
  * `get_messages find_room` context offer — ONCE per hire, to learn its room
    (the room id is kept, so it is never asked again);
  * `get_messages list_rooms` — the change detector: a hire room whose
    lastActivity has not moved since the last read costs nothing more;
  * `get_messages list_messages` — NEWEST FIRST, paged by cursor while
    hasMore, stopping at the first story already held (a first read goes back
    to two days before the offer's start, at most HIRE_STORIES_MAX_PAGES).
What the stories MEAN (agreement signed, NDA sent or not, who owes the reply)
is modules/upwork/hire_chats.py — network-free, shared by Team and Work.
The text is UNTRUSTED participant content, stored as data; attachment links
(signed S3 URLs — one is a .env file) are never stored, only file names. A
failure here is filed as an anomaly and costs the chats, never the postings.

Read-only. Nothing here posts a job, invites, shortlists, offers, hires,
replies, reacts or marks anything read.
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Callable, Dict, List, Optional, Tuple

from core import config, db, runner
from modules.upwork import hire_chats as hc
from modules.upwork.feeds import mcp_search

POSTING_TOOL = "get_job_posting"
PROPOSAL_TOOL = "list_client_proposals"
RATE_TOOL = "get_rate_insights"
OFFERS_TOOL = "list_offers"
MESSAGES_TOOL = "get_messages"
TASK_NAME = "upwork_hiring"

# The hire chats' bounds (2026-12-05) — proposed for core/config.py, kept here
# because config is not agent-writable. Measured on the live org, 5 Dec: one
# offers page holds every hire of the last 120 days; one room page of 50 holds
# every room that moved in weeks; Kamran's whole chat is 2 pages of 50.
HIRED_STATES = ("contract_started",)
HIRE_OFFERS_PAGE = 10
HIRE_OFFERS_MAX_PAGES = 3
HIRE_ROOMS_PAGE = 50
HIRE_ROOMS_MAX_PAGES = 3
HIRE_STORIES_PAGE = 50
HIRE_STORIES_MAX_PAGES = 6           # a first read: 300 stories at most per room
HIRE_LOOKBACK_DAYS = 2               # a first read reaches this far before the offer's start
NO_ROOM_RETRY_DAYS = 7               # find_room's not-found is final until a chat starts
NO_ROOM_CURSOR = "upwork_hire_noroom:%s"

# a posting still taking applications
OPEN_STATUSES = ("PUBLISHED",)
_WRAP_RE = re.compile(r"</?untrusted_participant_content>", re.I)
_MONEY_RE = re.compile(r"(-?[0-9][0-9,]*(?:\.[0-9]+)?)")


def unwrap(value) -> Optional[str]:
    if value is None:
        return None
    return _WRAP_RE.sub("", str(value)).strip() or None


def bid_minor(display) -> Optional[int]:
    """"USD 15.0" -> 1500. The wire's rawValue is empty on the client side, so
    this is the only number available; anything unparseable is None, never 0."""
    if not display:
        return None
    m = _MONEY_RE.search(str(display))
    if not m:
        return None
    try:
        return int((Decimal(m.group(1).replace(",", "")) * 100).to_integral_value())
    except InvalidOperation:
        return None


# ── postings ─────────────────────────────────────────────────────────────────

def fetch_postings(session, org: str, log: Callable[[str], None],
                   max_pages: Optional[int] = None) -> List[dict]:
    """His own postings. PAGE-based: `next_page`, not a cursor — and a page
    that does not advance ends the loop, same rule as everywhere else."""
    pages = max_pages if max_pages is not None else config.MCP_POSTINGS_MAX_PAGES
    out, page, seen, ids = [], 1, set(), set()
    for _ in range(max(1, pages)):
        res = mcp_search.paced_call(session, POSTING_TOOL, {
            "action": "list", "org_uid": org,
            "params": {"limit": config.MCP_POSTINGS_PAGE, "page": page}}, log) or {}
        rows = res.get("postings")
        if not isinstance(rows, list):
            if not out:
                raise RuntimeError(f"{POSTING_TOOL} list {org}: not a postings answer:"
                                   f" {str(res)[:160]!r}")
            break
        for r in rows:                        # a repeated page must not double-count
            if isinstance(r, dict) and r.get("id") and r["id"] not in ids:
                ids.add(r["id"])
                out.append(r)
        nxt = res.get("next_page")
        if not res.get("has_more") or not nxt or nxt in seen or not rows:
            break
        seen.add(nxt)
        page = nxt
    return out


def posting_row(node: dict) -> Optional[dict]:
    pid = node.get("id")
    if not pid:
        return None

    def n(key):
        v = node.get(key)
        return int(v) if isinstance(v, (int, float)) else None

    return {"id": str(pid), "title": node.get("title"),
            "status": node.get("status"), "posting_type": node.get("type"),
            "access": node.get("access"),
            "created_dt": node.get("created_time"),
            "updated_dt": node.get("updated_time"),
            "premium": 1 if node.get("premium") else 0,
            "applicants": n("applicants"), "new_applicants": n("new_applicants"),
            "shortlisted": n("shortlisted"), "messaged": n("messaged"),
            "offered": n("offered"), "hired": n("hired"),
            "pending_invitations": n("pending_invitations")}


def upsert_posting(conn, row: dict) -> str:
    if conn.execute("SELECT 1 FROM upwork_job_postings WHERE id=?", (row["id"],)).fetchone():
        conn.execute(
            "UPDATE upwork_job_postings SET title=COALESCE(?, title), status=?,"
            " posting_type=COALESCE(?, posting_type), access=COALESCE(?, access),"
            " created_dt=COALESCE(created_dt, ?), updated_dt=?, premium=?,"
            " applicants=?, new_applicants=?, shortlisted=?, messaged=?,"
            " offered=?, hired=?, pending_invitations=?,"
            " last_seen_at=datetime('now') WHERE id=?",
            (row["title"], row["status"], row["posting_type"], row["access"],
             row["created_dt"], row["updated_dt"], row["premium"],
             row["applicants"], row["new_applicants"], row["shortlisted"],
             row["messaged"], row["offered"], row["hired"],
             row["pending_invitations"], row["id"]))
        return "updated"
    conn.execute(
        "INSERT INTO upwork_job_postings (id, title, status, posting_type, access,"
        " created_dt, updated_dt, premium, applicants, new_applicants, shortlisted,"
        " messaged, offered, hired, pending_invitations)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (row["id"], row["title"], row["status"], row["posting_type"], row["access"],
         row["created_dt"], row["updated_dt"], row["premium"], row["applicants"],
         row["new_applicants"], row["shortlisted"], row["messaged"], row["offered"],
         row["hired"], row["pending_invitations"]))
    return "inserted"


# ── applicants ───────────────────────────────────────────────────────────────

def fetch_applicants(session, org: str, posting_id: str, log: Callable[[str], None],
                     max_pages: Optional[int] = None) -> List[dict]:
    pages = max_pages if max_pages is not None else config.MCP_APPLICANTS_MAX_PAGES
    out, cursor, seen, ids = [], None, set(), set()
    for _ in range(max(1, pages)):
        params = {"job_posting_id": posting_id, "limit": config.MCP_APPLICANTS_PAGE}
        if cursor:
            params["cursor"] = cursor
        res = mcp_search.paced_call(session, PROPOSAL_TOOL, {
            "action": "list", "org_uid": org, "params": params}, log) or {}
        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        rows = data.get("proposals")
        if not isinstance(rows, list):
            if not out:
                raise RuntimeError(f"{PROPOSAL_TOOL} list {posting_id}: not a proposals"
                                   f" answer: {str(res)[:160]!r}")
            break
        for r in rows:
            if isinstance(r, dict) and r.get("id") and r["id"] not in ids:
                ids.add(r["id"])
                out.append(r)
        info = data.get("pageInfo") or {}
        nxt = info.get("endCursor") or res.get("next_cursor")
        if not info.get("hasNextPage") or not nxt or nxt in seen or not rows:
            break
        seen.add(nxt)
        cursor = nxt
    return out


def _status_of(node: dict) -> tuple:
    """(status, status_label) from either wire shape.

    THE SHAPE MOVED UNDER US. The 2026-08-27 capture sent
    `status: {status: "Created", status_label: "Invitation accepted"}`; by
    2026-09-25 every one of the 16 applicants on his open posting came back
    with `status: "Created"` — a bare string — and `status.get(...)` raised
    `'str' object has no attribute 'get'` on the first applicant. That took the
    whole hiring rail down from 3 Sep: 23 days of nobody seeing who applied to
    his own postings. Both shapes are accepted now; a label the wire no longer
    sends is None, not invented."""
    st = node.get("status")
    if isinstance(st, dict):
        return st.get("status"), st.get("status_label")
    if isinstance(st, str):
        return st, None
    return None, None


def _org_name_of(node: dict) -> Optional[str]:
    """The applicant's full name. Same drift: `organization: {name}` in the
    August capture, a bare `agency: "<name>"` string by late September. Upwork
    abbreviates the person ("Mark Y.") and the full name only ever lived here,
    so losing it silently would leave every applicant half-named."""
    org = node.get("organization")
    if isinstance(org, dict) and org.get("name"):
        return unwrap(org.get("name"))
    agency = node.get("agency")
    return unwrap(agency) if isinstance(agency, str) else None


def applicant_row(node: dict, posting_id: str) -> Optional[dict]:
    aid = node.get("id")
    if not aid:
        return None
    ann = [a for a in (node.get("annotations") or []) if isinstance(a, str)]
    status, status_label = _status_of(node)
    user = node.get("user") if isinstance(node.get("user"), dict) else {}
    return {"id": str(aid), "job_posting_id": posting_id,
            "freelancer_id": user.get("id") or None,
            "freelancer_name": unwrap(user.get("name")),
            "org_name": _org_name_of(node),
            "bid_display": node.get("bid"),
            "bid_minor": bid_minor(node.get("bid")),
            "status": status, "status_label": status_label,
            "annotations_json": json.dumps(ann),
            # annotations, NOT status: a shortlisted applicant is still 'Created'
            "shortlisted": 1 if "Shortlisted" in ann else 0,
            "seen_by_him": 1 if "Read" in ann else 0,
            "cover_snippet": unwrap(node.get("cover_letter_snippet"))}


def upsert_applicant(conn, row: dict) -> str:
    if conn.execute("SELECT 1 FROM upwork_applicants WHERE id=?", (row["id"],)).fetchone():
        conn.execute(
            "UPDATE upwork_applicants SET status=COALESCE(?, status),"
            " status_label=COALESCE(?, status_label), annotations_json=?,"
            " shortlisted=?, seen_by_him=?,"
            " bid_display=COALESCE(?, bid_display), bid_minor=COALESCE(?, bid_minor),"
            " cover_snippet=COALESCE(?, cover_snippet), last_seen_at=datetime('now')"
            " WHERE id=?",
            (row["status"], row["status_label"], row["annotations_json"],
             row["shortlisted"], row["seen_by_him"], row["bid_display"],
             row["bid_minor"], row["cover_snippet"], row["id"]))
        return "updated"
    conn.execute(
        "INSERT INTO upwork_applicants (id, job_posting_id, freelancer_id,"
        " freelancer_name, org_name, bid_display, bid_minor, status, status_label,"
        " annotations_json, shortlisted, seen_by_him, cover_snippet)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (row["id"], row["job_posting_id"], row["freelancer_id"], row["freelancer_name"],
         row["org_name"], row["bid_display"], row["bid_minor"], row["status"],
         row["status_label"], row["annotations_json"], row["shortlisted"],
         row["seen_by_him"], row["cover_snippet"]))
    return "inserted"


# ── what the market pays ─────────────────────────────────────────────────────

def rate_due(conn, posting_id: str, now: Optional[datetime] = None) -> bool:
    r = conn.execute("SELECT rate_fetched_at FROM upwork_job_postings WHERE id=?",
                     (posting_id,)).fetchone()
    if not r or not r["rate_fetched_at"]:
        return True
    cutoff = ((now or datetime.now(timezone.utc))
              - timedelta(days=config.MCP_RATE_INSIGHT_DAYS)).isoformat()
    return str(r["rate_fetched_at"]) < cutoff


def fetch_rate(session, org: str, text: str, log: Callable[[str], None],
               level: str = "expert") -> Optional[dict]:
    res = mcp_search.paced_call(session, RATE_TOOL, {
        "action": "get", "org_uid": org,
        "params": {"experience_level": level, "project_text": text}}, log) or {}
    if res.get("rate_low") is None and res.get("rate_high") is None:
        return None
    return {"low": res.get("rate_low"), "high": res.get("rate_high"),
            "occupation": res.get("occupation"), "sample": res.get("based_on_jobs")}


def store_rate(conn, posting_id: str, rate: dict) -> None:
    conn.execute(
        "UPDATE upwork_job_postings SET rate_low=?, rate_high=?, rate_occupation=?,"
        " rate_sample=?, rate_fetched_at=datetime('now') WHERE id=?",
        (rate.get("low"), rate.get("high"), rate.get("occupation"),
         rate.get("sample"), posting_id))


# ── the chats with the people he hired ───────────────────────────────────────

def offer_row(node: dict) -> Optional[dict]:
    """One hire from `list_offers`. Who, on which post, from when, hourly or
    fixed — and nothing else: `messageToContractor` and the terms carry the
    rate, so they are never read into a row."""
    if not isinstance(node, dict) or not node.get("id"):
        return None
    if node.get("state") not in HIRED_STATES:
        return None
    prop = node.get("clientProposal") if isinstance(node.get("clientProposal"), dict) else {}
    user = prop.get("user") if isinstance(prop.get("user"), dict) else {}
    job = node.get("job") if isinstance(node.get("job"), dict) else {}
    content = job.get("content") if isinstance(job.get("content"), dict) else {}
    terms = node.get("offerTerms") if isinstance(node.get("offerTerms"), dict) else {}
    start = mcp_search.parse_instant(terms.get("expectedStartDate"))
    kind = {"MARKET_PLACE_HOURLY": "hourly", "MARKET_PLACE_FIXED_PRICE": "fixed"}.get(
        str(node.get("type") or ""), None)
    return {"offer_id": str(node["id"]),
            "freelancer_id": str(user["id"]) if user.get("id") else None,
            "upwork_name": unwrap(user.get("name")),
            "job_id": str(job["id"]) if job.get("id") else None,
            "title": unwrap(content.get("title")) or unwrap(node.get("title")),
            "hired_on": start.date().isoformat() if start else None,
            "contract_kind": kind}


def fetch_hire_offers(session, org: str, log: Callable[[str], None],
                      now: Optional[datetime] = None, days: Optional[int] = None,
                      max_pages: Optional[int] = None) -> List[dict]:
    """His offers that became contracts, started within `days`. Newest first,
    so the first offer older than the window ends the paging (5 Dec: page 1
    already reaches 2025 — one call)."""
    now = now or datetime.now(timezone.utc)
    cut = (now - timedelta(days=days if days is not None else hc.HIRE_DAYS)).date().isoformat()
    out, page, seen, pages = [], 1, set(), set()
    for _ in range(max(1, max_pages or HIRE_OFFERS_MAX_PAGES)):
        res = mcp_search.paced_call(session, OFFERS_TOOL, {
            "action": "list", "org_uid": org,
            "params": {"limit": HIRE_OFFERS_PAGE, "page": page,
                       "states": list(HIRED_STATES)}}, log) or {}
        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        block = data.get("offersByAttribute") if isinstance(data.get("offersByAttribute"), dict) else {}
        rows = block.get("offers")
        if not isinstance(rows, list):
            if not out and page == 1:
                raise RuntimeError(f"{OFFERS_TOOL} list {org}: not an offers answer:"
                                   f" {str(res)[:160]!r}")
            break
        older = False
        for node in rows:
            row = offer_row(node)
            if row is None or row["offer_id"] in seen:
                continue
            seen.add(row["offer_id"])
            if row["hired_on"] and row["hired_on"] >= cut:
                out.append(row)
            elif row["hired_on"]:
                older = True                  # newest first: the rest is older still
        nxt = res.get("next_page")
        if older or not res.get("hasMore") or not nxt or nxt in pages or not rows:
            break
        pages.add(nxt)
        page = nxt
    return out


def find_offer_room(session, org: str, offer_id: str, log: Callable[[str], None]) -> Optional[dict]:
    """The room an offer lives in (one call per hire, ever: the id is kept).
    Upwork: "A not-found is final until a conversation starts; do not retry
    the same context_id" — a miss is remembered (NO_ROOM_CURSOR)."""
    try:
        res = mcp_search.paced_call(session, MESSAGES_TOOL, {
            "action": "find_room", "org_uid": org,
            "params": {"context_type": "offer", "context_id": offer_id}}, log) or {}
    except Exception as exc:                                     # noqa: BLE001
        log(f"find_room offer {offer_id}: {str(exc)[:160]}")
        return None
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    room = data.get("offerRoom") if isinstance(data.get("offerRoom"), dict) else data.get("room")
    return room if isinstance(room, dict) and room.get("id") else None


def fetch_room_cards(session, org: str, log: Callable[[str], None],
                     need_back_to: Optional[str] = None,
                     max_pages: Optional[int] = None) -> Tuple[Dict[str, dict], Optional[str]]:
    """({room_id: card}, the oldest lastActivity listed). Most recently active
    first; paging stops once the list is older than `need_back_to` (the
    oldest activity any tracked room had at its last read) — past that line a
    room that is not listed cannot have moved."""
    cards: Dict[str, dict] = {}
    oldest, cursor, seen = None, None, set()
    for _ in range(max(1, max_pages or HIRE_ROOMS_MAX_PAGES)):
        params = {"limit": HIRE_ROOMS_PAGE}
        if cursor:
            params["cursor"] = cursor
        res = mcp_search.paced_call(session, MESSAGES_TOOL, {
            "action": "list_rooms", "org_uid": org, "params": params}, log) or {}
        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        rooms = data.get("rooms")
        if not isinstance(rooms, list):
            if not cards:
                raise RuntimeError(f"{MESSAGES_TOOL} list_rooms {org}: not a room answer:"
                                   f" {str(res)[:160]!r}")
            break
        for r in rooms:
            if isinstance(r, dict) and r.get("id"):
                cards.setdefault(r["id"], r)
                la = hc.norm_ts(r.get("lastActivity"))
                if la and (oldest is None or la < oldest):
                    oldest = la
        nxt = res.get("next_cursor")
        if not res.get("hasMore") or not rooms:
            oldest = None                       # the whole list was read: nothing is older
            break
        if not nxt or nxt in seen:              # a pager that does not move: stop, stay unsure
            break
        if need_back_to is None or (oldest and oldest <= need_back_to):
            break
        seen.add(nxt)
        cursor = nxt
    return cards, oldest


def moved(room: dict, card: Optional[dict], listed_back_to: Optional[str]) -> bool:
    """Does this hire room need a read? Never read: yes. Listed: only when its
    lastActivity is past what the last read saw. Not listed: only when the
    list stops short of its last activity (it could have moved unseen)."""
    held = room.get("last_activity_dt")
    if not room.get("last_read_at") or not held:
        return True
    if card is not None:
        la = hc.norm_ts(card.get("lastActivity"))
        return bool(la and la > held)
    return listed_back_to is not None and listed_back_to > held


def fetch_stories(session, org: str, room_id: str, log: Callable[[str], None], *,
                  known: set, floor: Optional[str] = None,
                  max_pages: Optional[int] = None) -> List[dict]:
    """A room's stories, NEWEST FIRST, paged by cursor while hasMore. Stops at
    the first story already held, at `floor` (a first read goes no further
    back than the hire), or at the page budget — whichever comes first."""
    out, cursor, seen = [], None, set()
    for _ in range(max(1, max_pages or HIRE_STORIES_MAX_PAGES)):
        params = {"room_id": room_id, "limit": HIRE_STORIES_PAGE}
        if cursor:
            params["cursor"] = cursor
        res = mcp_search.paced_call(session, MESSAGES_TOOL, {
            "action": "list_messages", "org_uid": org, "params": params}, log) or {}
        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        stories = data.get("roomStories") if isinstance(data.get("roomStories"), dict) else None
        if stories is None:
            if not out:
                raise RuntimeError(f"{MESSAGES_TOOL} list_messages {room_id}: not a story"
                                   f" answer: {str(res)[:160]!r}")
            break
        edges = [e for e in (stories.get("edges") or []) if isinstance(e, dict)]
        stop = False
        for e in edges:
            node = e.get("node") if isinstance(e.get("node"), dict) else e
            if node.get("id") in known:
                stop = True
                break
            ts = hc.norm_ts(node.get("createdDateTime"))
            if floor and ts and ts < floor:
                stop = True
                break
            out.append(node)
        info = stories.get("pageInfo") or {}
        more = res.get("hasMore") if "hasMore" in res else info.get("hasNextPage")
        nxt = res.get("next_cursor") or info.get("endCursor")
        if stop or not more or not nxt or nxt in seen or not edges:
            break
        seen.add(nxt)
        cursor = nxt
    return out


def _posting_for(conn, offer: dict, topic: Optional[str]) -> Optional[str]:
    """The post a hire belongs to: the offer's own job id when the postings
    table holds it, else a post whose title is the room's topic."""
    if offer.get("job_id") and conn.execute("SELECT 1 FROM upwork_job_postings WHERE id=?",
                                            (offer["job_id"],)).fetchone():
        return offer["job_id"]
    for title in (topic, offer.get("title")):
        if title:
            r = conn.execute("SELECT id FROM upwork_job_postings WHERE title=?"
                             " ORDER BY created_dt DESC LIMIT 1", (title,)).fetchone()
            if r:
                return r["id"]
    return None


def upsert_hire_room(conn, offer: dict, card: dict) -> str:
    """One hire's room. `card` is find_room's answer (it carries the topic) on
    the first sighting, the room list's card afterwards (it does not)."""
    rid = card["id"]
    card_topic = unwrap(card.get("topic"))
    topic = card_topic or offer.get("title")
    row = {"room_id": rid, "offer_id": offer["offer_id"], "freelancer_id": offer.get("freelancer_id"),
           "person": unwrap(card.get("roomName")) or offer.get("upwork_name"),
           "upwork_name": offer.get("upwork_name"), "topic": topic,
           "job_posting_id": _posting_for(conn, offer, topic),
           "room_type": card.get("roomType"), "contract_kind": offer.get("contract_kind"),
           "hired_on": offer.get("hired_on")}
    if conn.execute("SELECT 1 FROM upwork_hire_rooms WHERE room_id=?", (rid,)).fetchone():
        conn.execute(
            "UPDATE upwork_hire_rooms SET offer_id=?, freelancer_id=COALESCE(?, freelancer_id),"
            " person=COALESCE(?, person), upwork_name=COALESCE(?, upwork_name),"
            " topic=COALESCE(?, topic, ?), job_posting_id=COALESCE(job_posting_id, ?),"
            " room_type=COALESCE(?, room_type), contract_kind=COALESCE(?, contract_kind),"
            " hired_on=COALESCE(?, hired_on), last_seen_at=datetime('now') WHERE room_id=?",
            (row["offer_id"], row["freelancer_id"], row["person"], row["upwork_name"],
             card_topic, offer.get("title"), row["job_posting_id"], row["room_type"],
             row["contract_kind"], row["hired_on"], rid))
        return "updated"
    conn.execute(
        "INSERT INTO upwork_hire_rooms (room_id, offer_id, freelancer_id, person, upwork_name,"
        " topic, job_posting_id, room_type, contract_kind, hired_on) VALUES (?,?,?,?,?,?,?,?,?,?)",
        tuple(row[k] for k in ("room_id", "offer_id", "freelancer_id", "person", "upwork_name",
                               "topic", "job_posting_id", "room_type", "contract_kind", "hired_on")))
    return "inserted"


def upsert_story(conn, row: dict) -> str:
    """A story id is Upwork's own and never changes; an edited story refreshes
    its text, nothing else (first_seen_at stays the first sighting)."""
    if conn.execute("SELECT 1 FROM upwork_hire_messages WHERE story_id=?",
                    (row["story_id"],)).fetchone():
        conn.execute(
            "UPDATE upwork_hire_messages SET text=?, from_side=?, has_attachment=?,"
            " attachment_names=?, mentions=? WHERE story_id=?",
            (row["text"], row["from_side"], row["has_attachment"], row["attachment_names"],
             row["mentions"], row["story_id"]))
        return "updated"
    conn.execute(
        "INSERT INTO upwork_hire_messages (story_id, room_id, created_dt, from_name, from_side,"
        " from_self, text, has_attachment, attachment_names, mentions) VALUES (?,?,?,?,?,?,?,?,?,?)",
        tuple(row[k] for k in ("story_id", "room_id", "created_dt", "from_name", "from_side",
                               "from_self", "text", "has_attachment", "attachment_names",
                               "mentions")))
    return "inserted"


def refresh_room(conn, room_id: str, card: Optional[dict], read_now: bool) -> None:
    """The room row's summary columns, recomputed from the stories held — the
    newest story, the offer acceptance, the last HUMAN message — plus what the
    room list said (lastActivity, Upwork's own awaiting_reply_from)."""
    newest = conn.execute("SELECT story_id, created_dt FROM upwork_hire_messages WHERE room_id=?"
                          " ORDER BY created_dt DESC, story_id DESC LIMIT 1", (room_id,)).fetchone()
    oldest = conn.execute("SELECT MIN(created_dt) m FROM upwork_hire_messages WHERE room_id=?",
                          (room_id,)).fetchone()
    human = conn.execute("SELECT from_name, from_side FROM upwork_hire_messages WHERE room_id=?"
                         " AND from_side IN ('client','freelancer')"
                         " ORDER BY created_dt DESC, story_id DESC LIMIT 1", (room_id,)).fetchone()
    accepted = conn.execute("SELECT MIN(created_dt) m FROM upwork_hire_messages WHERE room_id=?"
                            " AND from_side='system' AND text LIKE ?",
                            (room_id, f"%{hc.OFFER_ACCEPTED}%")).fetchone()
    la = hc.norm_ts(card.get("lastActivity")) if card else None
    # a room the list did not carry keeps what was seen, or the newest story held
    conn.execute(
        "UPDATE upwork_hire_rooms SET latest_story_id=?, latest_message_dt=?, read_from_dt=?,"
        " last_from=?, last_side=?, accepted_at=COALESCE(?, accepted_at),"
        " last_activity_dt=COALESCE(?, last_activity_dt, ?),"
        " awaiting_reply_from=CASE WHEN ? THEN ? ELSE awaiting_reply_from END,"
        " room_type=COALESCE(?, room_type),"
        " last_read_at=CASE WHEN ? THEN datetime('now') ELSE last_read_at END,"
        " last_seen_at=datetime('now') WHERE room_id=?",
        (newest["story_id"] if newest else None, newest["created_dt"] if newest else None,
         oldest["m"] if oldest else None,
         human["from_name"] if human else None, human["from_side"] if human else None,
         accepted["m"] if accepted else None, la, newest["created_dt"] if newest else None,
         1 if card is not None else 0, (card or {}).get("awaiting_reply_from"),
         (card or {}).get("roomType"), 1 if read_now else 0, room_id))


def _no_room_recently(conn, offer_id: str, now: datetime) -> bool:
    r = conn.execute("SELECT value FROM sync_cursors WHERE name=?",
                     (NO_ROOM_CURSOR % offer_id,)).fetchone()
    when = mcp_search.parse_instant(r["value"]) if r else None
    return bool(when and now - when < timedelta(days=NO_ROOM_RETRY_DAYS))


def read_hire_chats(session, org: str, dbp, log: Callable[[str], None],
                    now: Optional[datetime] = None) -> dict:
    """The whole chats pass: hires -> their rooms -> what moved -> the new
    stories. Network outside every transaction; one write at the end."""
    now = now or datetime.now(timezone.utc)
    m = {"hires": 0, "rooms": 0, "rooms_new": 0, "no_room": 0, "rooms_read": 0,
         "stories": {"read": 0, "inserted": 0, "updated": 0, "skipped": 0}, "waiting_on_you": 0}
    offers = fetch_hire_offers(session, org, log, now=now)
    m["hires"] = len(offers)

    with db.connect(dbp) as conn:
        held = {r["offer_id"]: dict(r) for r in conn.execute(
            "SELECT * FROM upwork_hire_rooms WHERE offer_id IS NOT NULL")}
        skip_lookup = {o["offer_id"] for o in offers
                       if o["offer_id"] not in held and _no_room_recently(conn, o["offer_id"], now)}

    found: Dict[str, dict] = {}                      # offer_id -> its room card (new hires)
    for o in offers:
        if o["offer_id"] in held or o["offer_id"] in skip_lookup:
            continue
        card = find_offer_room(session, org, o["offer_id"], log)
        if card:
            found[o["offer_id"]] = card
        else:
            m["no_room"] += 1

    tracked = [held[o["offer_id"]] for o in offers if o["offer_id"] in held]
    need_back = min((r["last_activity_dt"] for r in tracked if r.get("last_activity_dt")), default=None)
    cards, listed_back_to = fetch_room_cards(session, org, log, need_back_to=need_back) \
        if (tracked or found) else ({}, None)

    rooms, seen_rooms = [], set()            # (room_id, offer, list card or None, held row)
    for o in offers:                         # newest offer first: a re-hire keeps one room
        if o["offer_id"] in held:
            r = held[o["offer_id"]]
            if r["room_id"] not in seen_rooms:
                rooms.append((r["room_id"], o, cards.get(r["room_id"]), r))
                seen_rooms.add(r["room_id"])
        elif o["offer_id"] in found:
            c = found[o["offer_id"]]
            if c["id"] not in seen_rooms:
                rooms.append((c["id"], o, cards.get(c["id"]), None))
                seen_rooms.add(c["id"])
    m["rooms"] = len(rooms)

    with db.connect(dbp) as conn:
        for rid, o, card, prev in rooms:
            if prev is None:
                upsert_hire_room(conn, o, found[o["offer_id"]])
                m["rooms_new"] += 1
            elif card is not None:
                upsert_hire_room(conn, o, dict(card, id=rid))
        known = {rid: {r[0] for r in conn.execute(
            "SELECT story_id FROM upwork_hire_messages WHERE room_id=?", (rid,))}
            for rid, *_ in rooms}
        state = {r["room_id"]: dict(r) for r in conn.execute("SELECT * FROM upwork_hire_rooms")}
        for o in offers:
            if o["offer_id"] not in held and o["offer_id"] not in found \
                    and o["offer_id"] not in skip_lookup:
                conn.execute(
                    "INSERT INTO sync_cursors (name, value, updated_at) VALUES (?,?,datetime('now'))"
                    " ON CONFLICT(name) DO UPDATE SET value=excluded.value,"
                    " updated_at=excluded.updated_at",
                    (NO_ROOM_CURSOR % o["offer_id"], now.isoformat()))

    fetched: Dict[str, list] = {}
    for rid, o, card, _prev in rooms:               # network OUTSIDE the transaction
        if not moved(state.get(rid) or {}, cards.get(rid), listed_back_to):
            continue
        floor = None
        if not known.get(rid) and o.get("hired_on"):
            start = datetime.fromisoformat(o["hired_on"]).replace(tzinfo=timezone.utc)
            floor = hc.norm_ts((start - timedelta(days=HIRE_LOOKBACK_DAYS)).isoformat())
        fetched[rid] = fetch_stories(session, org, rid, log, known=known.get(rid) or set(),
                                     floor=floor)
    m["rooms_read"] = len(fetched)

    with db.connect(dbp) as conn:
        for rid, o, card, _prev in rooms:
            nodes = fetched.get(rid)
            if nodes is not None:
                m["stories"]["read"] += len(nodes)
                for node in nodes:
                    row = hc.story_row(node, rid)
                    if row is None:
                        m["stories"]["skipped"] += 1
                        continue
                    m["stories"][upsert_story(conn, row)] += 1
            refresh_room(conn, rid, cards.get(rid), read_now=nodes is not None)
        for room in hc.load(conn, now=now):
            if hc.waiting_on_him(hc.evidence(room, now=now)):
                m["waiting_on_you"] += 1
    return m


# ── the screen question ──────────────────────────────────────────────────────

def open_postings(conn) -> list:
    """His live postings with the funnel and, where known, the going rate."""
    return [dict(r) for r in conn.execute(
        "SELECT * FROM upwork_job_postings WHERE status IN"
        f" ({','.join('?' * len(OPEN_STATUSES))}) ORDER BY created_dt DESC",
        OPEN_STATUSES)]


def bid_range(conn, posting_id: str) -> Optional[dict]:
    r = conn.execute(
        "SELECT MIN(bid_minor) lo, MAX(bid_minor) hi, COUNT(bid_minor) n"
        " FROM upwork_applicants WHERE job_posting_id=? AND bid_minor IS NOT NULL",
        (posting_id,)).fetchone()
    if not r or not r["n"]:
        return None
    return {"low_minor": r["lo"], "high_minor": r["hi"], "count": r["n"]}


# ── the pass ─────────────────────────────────────────────────────────────────

class _Counted:
    """The session, counting every call by tool and action — "measure the
    calls a run makes" is a metric of every run, not a one-off probe."""

    def __init__(self, inner):
        self._inner = inner
        self.counts: Dict[str, int] = {}

    def call(self, tool, args):
        key = f"{tool}.{(args or {}).get('action')}"
        self.counts[key] = self.counts.get(key, 0) + 1
        return self._inner.call(tool, args)


def run(ctx, session_factory=None, now: Optional[datetime] = None) -> dict:
    from modules.upwork.feeds import mcp_client
    org = config.UPWORK_ORGS.get("client")
    if not org:
        raise RuntimeError("no client org in config.UPWORK_ORGS")
    raw = (session_factory or mcp_client.MCPSession)()
    if hasattr(raw, "initialize"):
        raw.initialize()
    session = _Counted(raw)

    postings = fetch_postings(session, org, ctx.log)
    metrics = {"postings": {"seen": len(postings), "inserted": 0, "updated": 0},
               "applicants": {"seen": 0, "inserted": 0, "updated": 0},
               "rates_read": 0, "open": 0}
    dbp = ctx.db_path or config.DB_PATH
    rows = [r for r in (posting_row(p) for p in postings) if r]
    with db.connect(dbp) as conn:
        for row in rows:
            metrics["postings"][upsert_posting(conn, row)] += 1
        targets = [r for r in rows
                   if r["status"] in OPEN_STATUSES and (r["applicants"] or 0) > 0]
        rate_targets = [r for r in rows if r["status"] in OPEN_STATUSES
                        and rate_due(conn, r["id"])]
    metrics["open"] = len([r for r in rows if r["status"] in OPEN_STATUSES])

    fetched, rates = {}, {}                    # network OUTSIDE the transaction
    for r in targets[:config.MCP_APPLICANT_MAX_POSTINGS]:
        fetched[r["id"]] = fetch_applicants(session, org, r["id"], ctx.log)
    for r in rate_targets[:config.MCP_RATE_MAX_READS]:
        got = fetch_rate(session, org, r["title"] or "", ctx.log)
        if got:
            rates[r["id"]] = got

    with db.connect(dbp) as conn:
        for pid, nodes in fetched.items():
            metrics["applicants"]["seen"] += len(nodes)
            for node in nodes:
                row = applicant_row(node, pid)
                if row is None:
                    continue
                metrics["applicants"][upsert_applicant(conn, row)] += 1
        for pid, rate in rates.items():
            store_rate(conn, pid, rate)
        metrics["rates_read"] = len(rates)

    # the chats with the people he hired: a failure costs the chats, never
    # the postings above (already written), and is filed, never swallowed
    try:
        metrics["chats"] = read_hire_chats(session, org, dbp, ctx.log, now=now)
    except Exception as exc:                                     # noqa: BLE001
        metrics["chats"] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        ctx.log(f"hire chats not read: {metrics['chats']['error']}")
        if hasattr(ctx, "anomaly"):
            ctx.anomaly("hire_chats_failed", "warn", {
                "error": metrics["chats"]["error"],
                "note": "the chats with the people he hired were not read this run;"
                        " Team and Work show the last read"})
    metrics["calls"] = dict(sorted(session.counts.items()))
    metrics["calls_total"] = sum(session.counts.values())
    ch = metrics["chats"]
    ctx.log(f"hiring: {metrics['open']} open posting(s),"
            f" {metrics['applicants']['seen']} applicants read"
            f" ({metrics['applicants']['inserted']} new), {metrics['rates_read']} rate read(s);"
            + (f" chats: {ch.get('hires')} hire(s), {ch.get('rooms_read')} room(s) read,"
               f" {ch.get('stories', {}).get('inserted')} new stor(ies),"
               f" {ch.get('waiting_on_you')} waiting on you" if "error" not in ch else " chats FAILED")
            + f"; {metrics['calls_total']} MCP calls")
    return metrics


def task(ctx) -> dict:
    return run(ctx)


def main() -> int:
    result = runner.run_task(TASK_NAME, task, module="upwork")
    print(json.dumps({"run_id": result.run_id, "status": result.status,
                      "metrics": result.metrics}))
    return 0 if result.status in ("completed", "skipped_empty") else 1


if __name__ == "__main__":
    sys.exit(main())
