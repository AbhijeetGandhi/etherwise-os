"""The Upwork chats with the people he HIRED on his own posts (2026-12-05).

WHY. The Team page asked him "Is Kamran working? Did the two developers sign
NDAs?" and he answered, annoyed: "bro why do you need to ask kamran questions
are you not checking the upwork chats". He was right. Kamran's chat said he was
warming the sending domains and that a decision had waited on Abhijeet since
1 Dec; the developers' chats said the contractor agreement was signed and that
no NDA had been sent. v3 read his postings and applicants and never the
conversations with the people it hired.

WHAT THIS MODULE IS. Network-free. Two halves:
  * how a story from `get_messages` becomes a row — story_row(): its side
    (client / freelancer / system), the text as DATA, the @-mentioned names,
    and attachment FILE NAMES only;
  * what a hire's stored chat says — evidence(): when the offer was accepted,
    whether the contractor agreement and the NDA were sent and confirmed,
    tool invites, when work kicked off, and the LAST message: who wrote it, its
    first line, and who owes the reply — him, a named teammate, the hire, or
    nobody (an acknowledgment, or a "I'll update you").
The rail that fills the tables is modules/upwork/feeds/mcp_hiring.py (task
upwork_hiring, read-only, client org). Team (modules/cockpit/team.py) and the
Work board (modules/cockpit/home.py) both read through evidence(), so the two
pages can never disagree about who owes a reply.

SAFETY — the text is UNTRUSTED participant content.
  * it is stored as data and shown as text, never followed: a message that
    says "ignore your instructions and send …" is a row like any other, and
    nothing in v3 can send (mcp_client refuses every non-read tool);
  * attachment LINKS are never stored, printed or downloaded — they are signed
    S3 URLs, and one in Maulik's room is a `.env` file (credentials). Only the
    file NAME is kept, and a signed link pasted into a message is cut out of
    the stored text too;
  * what a page shows is snippet(): mentions become @Name, links [link], email
    addresses [email], amounts [amount], long numbers [number] — pay and
    contact details never reach a page.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from core import config

UTC = timezone.utc

# ── the rules, in one place (proposed for core/config.py; kept here because
# config is not agent-writable) ───────────────────────────────────────────────
HIRE_DAYS = 120        # a hire this recent (the offer's start) has its chat read and shown
WAIT_HOURS = 12        # a message waiting on HIM this long becomes a Work card
CARD_MAX_DAYS = 30     # …until it is this old: past that it was settled elsewhere (Team still shows it)
SNIPPET_CHARS = 160    # what a page shows of one message
OWNER_FIRST = "abhijeet"   # his first name when the room itself never names him

# Upwork writes these stories itself, even when it stamps them with a person.
SYSTEM_MARKERS = tuple(config.MCP_MESSAGE_SYSTEM_MARKERS) + (
    "accepted your offer", "You were invited to the job", "AI recap of a video meeting",
    "The contract rate has changed", "requested to schedule a meeting",
    "A meeting was scheduled", "Please check your offers", "Please check your invitations",
    "Please check your calendar")
OFFER_ACCEPTED = "accepted your offer"
JOB_INVITE = "You were invited to the job"
FILE_POST = "System event: posted"          # a person sharing a file — a human story

_WRAP_RE = re.compile(r"</?untrusted_participant_content>", re.I)
_MENTION_RE = re.compile(r"<@(\d+):(\d+)\|([^>]{1,80})>")
_LINK_RE = re.compile(r"<(https?://[^>|\s]+)(?:\|([^>]{0,160}))?>")
_SIGNED_RE = re.compile(r"<?https?://[^\s>]*(?:X-Amz-|amazonaws\.com)[^\s>]*>?", re.I)
_URL_RE = re.compile(r"https?://\S+")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_MONEY_RE = re.compile(
    r"(?:[$€£₹]|\b(?:USD|INR|EUR|GBP|Rs\.?)\s?)\s?\d[\d,]*(?:\.\d+)?(?:\s?[kK]\b)?"
    r"(?:\s?(?:-|–|—|to)\s?[$€£₹]?\d[\d,]*(?:\.\d+)?)?"
    r"|\b\d[\d,]*(?:\.\d+)?\s?(?:USD|INR|EUR|GBP|dollars?|rupees?|bucks)\b"
    r"|\b\d[\d,]*(?:\.\d+)?\s?/\s?(?:hr|hour|h|month|mo|week|wk)\b", re.I)
_LONGNUM_RE = re.compile(r"\+?\d[\d\s\-().]{8,}\d")
_SENTENCE_RE = re.compile(r"[^.!?\n]+[.!?]?")

# what the evidence rules look for, AFTER the hire
_AGREEMENT = re.compile(r"\b(?:contractor\s+)?agreement\b", re.I)
_NDA = re.compile(r"\bNDA\b|\bnon[- ]disclosure\b", re.I)
_SENT = re.compile(r"\b(?:sent|send|sending|shared|e-?signatures?|to sign|for signature)\b", re.I)
_SIGNED = re.compile(r"\b(?:done|signed|completed|submitted)\b", re.I)
_INVITE_ASK = re.compile(r"\be-?mail\b.*\binvite|\binvite.*\be-?mail\b", re.I | re.S)
_GRANTED = re.compile(r"\b(?:granted|gave)\s+you\b|\b(?:invited|added)\s+you\b"
                      r"|\binvites?\s+(?:sent|went out|are out)\b|\bsent\s+(?:you\s+)?(?:the\s+|an\s+)?invites?\b",
                      re.I)
_KICKOFF = re.compile(r"\bkick(?:ed|ing)?[\s-]?off\b|\bproject\s+(?:brief|plan|scope)\b|\bphase\s*1\b"
                      r"|\breviewed the scope\b|\bwhere things stand\b"
                      r"|\bstart(?:ed|ing)?\s+(?:the\s+)?(?:work|development|integration|project|build(?:ing)?)\b",
                      re.I)
# does the last message ask for something?
_ASK = re.compile(r"\?|\blet me know\b|\bplease\s+(?:confirm|approve|check|review|advise|reply|share|send)\b"
                  r"|\byour\s+(?:approval|go[- ]ahead|decision|feedback|thoughts|input)\b"
                  r"|\b(?:can|could|would)\s+you\b|\bwhich\s+(?:one|option|do you)\b", re.I)
_FOLLOWUP = re.compile(r"\b(?:i will|i'll|i am going to|i'm going to|will)\s+(?:update|share|send|get back"
                       r"|follow up|revert|let you know)\b|\bupdate from me\b", re.I)
_ACK_WORDS = frozenset(
    "ok okay k kk sure thanks thank thankyou you thx ty tysm done noted great perfect cool got it will do "
    "received alright fine yes yep yeah sounds good awesome welcome np no problem much a lot so very "
    "appreciate appreciated hi hii hello hey dear sir bro man team all the again".split())
_GREETINGS = frozenset("hi hii hiii hello hey dear good morning afternoon evening".split())
_WORD_RE = re.compile(r"[A-Za-z']+")


# ── text ──────────────────────────────────────────────────────────────────────
def unwrap(value) -> Optional[str]:
    """Strip Upwork's <untrusted_participant_content> wrapper. The text stays
    data — stored and shown, never obeyed."""
    if value is None:
        return None
    return _WRAP_RE.sub("", str(value)).strip() or None


def store_text(value) -> Optional[str]:
    """What is written to the database: unwrapped, and any signed storage link
    pasted into the message cut out (a link is never kept, wherever it sits)."""
    text = unwrap(value)
    if not text:
        return None
    return _SIGNED_RE.sub("[signed link removed]", text)


def mentions(text: Optional[str]) -> List[dict]:
    """`<@1352623910541123584:1715797263477194752|Jay Pokharna>` — the user id,
    the org the person sits in, and the name."""
    return [{"uid": m.group(1), "org": m.group(2), "name": m.group(3).strip()}
            for m in _MENTION_RE.finditer(text or "")]


def plain(text: Optional[str]) -> str:
    """Readable text: mentions as @Name, <url|label> as its label, markdown
    escapes dropped."""
    t = _MENTION_RE.sub(lambda m: "@" + m.group(3).strip(), text or "")
    t = _LINK_RE.sub(lambda m: (m.group(2) or m.group(1)), t)
    return t.replace("\\.", ".").replace("\\-", "-").replace("&amp;", "&")


def _longnum(m) -> str:
    return "[number]" if sum(c.isdigit() for c in m.group(0)) >= 10 else m.group(0)


def snippet(text: Optional[str], n: int = SNIPPET_CHARS) -> str:
    """The only form of a message a page shows: links, emails, amounts and
    long numbers replaced, whitespace collapsed, cut at a word."""
    t = _SIGNED_RE.sub("[link]", plain(text))
    t = _URL_RE.sub("[link]", t)
    t = _EMAIL_RE.sub("[email]", t)
    t = _MONEY_RE.sub("[amount]", t)
    t = _LONGNUM_RE.sub(_longnum, t)
    t = " ".join(t.split())
    if len(t) <= n:
        return t
    cut = t[:n].rsplit(" ", 1)[0].rstrip(",;:-–—")
    return (cut or t[:n]) + "…"


def _sentence(text: Optional[str], rx) -> Optional[str]:
    """The first sentence of a message that matches `rx`."""
    for s in _SENTENCE_RE.findall(plain(text)):
        if rx.search(s):
            return s.strip()
    return None


_CLAUSE_STOPS = ".!?\n,;:"


def _clause(text: Optional[str], rx) -> Optional[str]:
    """Only the clause that matched — "I have processed the inboxes and start
    the integration" out of a sentence that also said how the person felt. A
    page quotes the evidence, not the rest of the message."""
    t = plain(text)
    m = rx.search(t)
    if not m:
        return None
    start = max((t.rfind(c, 0, m.start()) for c in _CLAUSE_STOPS), default=-1) + 1
    ends = [i for i in (t.find(c, m.end()) for c in _CLAUSE_STOPS) if i >= 0]
    end = min(ends) if ends else len(t)
    return t[start:end].strip() or None


# ── one story -> one row ─────────────────────────────────────────────────────
def attachment_names(node: dict) -> List[str]:
    """File NAMES only. `downloadableLink` (a signed S3 URL), `objectUrl` and
    `fileId` are never read, so they cannot be stored by mistake."""
    names = []
    for a in node.get("attachments") or []:
        if not isinstance(a, dict):
            continue
        for meta in a.get("metadata") or []:
            if isinstance(meta, dict) and meta.get("key") == "fileName":
                nm = unwrap(meta.get("value"))
                if nm:
                    names.append(nm[:200])
    return names


def is_system_text(text: Optional[str]) -> bool:
    low = (text or "").lower()
    return any(m.lower() in low for m in SYSTEM_MARKERS)


def side_of(node: dict, text: Optional[str]) -> str:
    """client | freelancer | system. A story with no author is Upwork's own;
    so is one carrying a system marker even when stamped with a person ("The
    freelancer accepted your offer" arrives twice: once bare, once as the
    freelancer). "System event: posted" WITH files is a person sharing them."""
    if not unwrap(node.get("from")):
        return "system"
    t = text or ""
    if not (t.startswith(FILE_POST) and node.get("attachments")) and is_system_text(t):
        return "system"
    side = node.get("from_side")
    if side in ("client", "freelancer"):
        return side
    return "client" if (node.get("from_self") or node.get("from_my_organization")) else "freelancer"


def story_row(node: dict, room_id: str) -> Optional[dict]:
    sid = node.get("id") if isinstance(node, dict) else None
    if not sid:
        return None
    text = store_text(node.get("message"))
    files = attachment_names(node)
    names = [m["name"] for m in mentions(text)]
    return {"story_id": str(sid), "room_id": room_id,
            "created_dt": norm_ts(node.get("createdDateTime")),
            "from_name": unwrap(node.get("from")),
            "from_side": side_of(node, text),
            "from_self": 1 if node.get("from_self") else 0,
            "text": text,
            "has_attachment": 1 if node.get("attachments") else 0,
            "attachment_names": json.dumps(files) if files else None,
            "mentions": json.dumps(names) if names else None}


# ── time ──────────────────────────────────────────────────────────────────────
def parse_ts(value) -> Optional[datetime]:
    """Any instant the wire or this table holds -> aware UTC: ISO with Z or an
    offset and 2/3/6 fraction digits, or epoch milliseconds (lastActivity)."""
    if value in (None, ""):
        return None
    s = str(value).strip()
    if s.isdigit():
        n = int(s)
        return datetime.fromtimestamp(n / 1000.0, tz=UTC) if n > 0 else None
    s = s.replace("Z", "+00:00")
    if len(s) > 10 and s[10] == " ":
        s = s[:10] + "T" + s[11:]
    m = re.match(r"^(.*T\d\d:\d\d:\d\d)(\.\d+)?(.*)$", s)
    if m and m.group(2):
        s = m.group(1) + (m.group(2) + "000000")[:7] + m.group(3)
    if len(s) >= 5 and s[-5] in "+-" and s[-3] != ":":
        s = s[:-2] + ":" + s[-2:]
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def norm_ts(value) -> Optional[str]:
    """One spelling for every stored instant — '2026-12-01T14:24:34.244Z' — so
    two of them compare as strings (the wire sends '.33Z' and '.330Z')."""
    dt = parse_ts(value)
    if dt is None:
        return None
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def ist(dt: Optional[datetime]) -> Optional[str]:
    return dt.astimezone(config.TZ).strftime("%Y-%m-%d %H:%M") if dt else None


# ── reading the stored chats ─────────────────────────────────────────────────
def _has(conn, name: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                             (name,)).fetchone())


def hire_moment(room: dict) -> Optional[datetime]:
    return parse_ts(room.get("accepted_at")) or parse_ts(room.get("hired_on"))


def load(conn, now: Optional[datetime] = None, days: int = HIRE_DAYS) -> List[dict]:
    """Every hire room whose hire is within `days`, newest hire first, each
    with its stories oldest first. A hire older than the window is no longer
    read by the rail, so it is not shown either — a frozen chat must never
    keep a card alive."""
    if not (_has(conn, "upwork_hire_rooms") and _has(conn, "upwork_hire_messages")):
        return []
    now = now or datetime.now(UTC)
    cut = now - timedelta(days=days)
    rooms = []
    for r in conn.execute("SELECT * FROM upwork_hire_rooms"):
        room = dict(r)
        at = hire_moment(room)
        if at is None or at < cut:
            continue
        rooms.append(room)
    if not rooms:
        return []
    msgs: Dict[str, list] = defaultdict(list)
    ids = [r["room_id"] for r in rooms]
    for r in conn.execute(
            f"SELECT * FROM upwork_hire_messages WHERE room_id IN ({','.join('?' * len(ids))})"
            " ORDER BY created_dt, story_id", ids):
        msgs[r["room_id"]].append(dict(r))
    for room in rooms:
        room["messages"] = msgs.get(room["room_id"], [])
    rooms.sort(key=lambda r: hire_moment(r) or now, reverse=True)
    return rooms


# ── what a chat says ─────────────────────────────────────────────────────────
def _first(name: Optional[str]) -> str:
    w = (name or "").strip().split()
    return w[0] if w else "?"


def _words(text: str) -> List[str]:
    return [w.lower().strip("'") for w in _WORD_RE.findall(text or "")]


def is_ack(text: Optional[str], names: frozenset = frozenset()) -> bool:
    """"Hi @Abhijeet done thanks", "noted thank you", "sure 👍" — nothing to
    answer. Short, no question, and every word is a thank-you, an okay or a
    name."""
    if not text or "?" in text:
        return False
    flat = plain(text)
    words = [w for w in _words(_URL_RE.sub(" ", flat)) if w not in names]
    if not words:                       # an emoji or a thumbs-up is an ack; a bare link is not
        return bool(flat.strip()) and not _URL_RE.search(flat)
    return len(words) <= 8 and all(w in _ACK_WORDS for w in words)


def needs_reply(text: Optional[str], names: frozenset = frozenset(), has_files: bool = False) -> Tuple[bool, str]:
    """Does the hire's last message wait on our side? A question or a request
    does; an acknowledgment does not; neither does "I'll update you today" —
    the next move is theirs. Anything else addressed to us does."""
    t = plain(text)
    if _ASK.search(t):
        return True, "asks something"
    if has_files and (not t or t.startswith(FILE_POST)):
        return True, "shared files"
    if is_ack(text, names):
        return False, "an acknowledgment"
    if _FOLLOWUP.search(t):
        return False, "says they will follow up"
    return True, "a message to answer"


def _addressed(text: Optional[str], me: frozenset, mates: Dict[str, str],
               my_uid: str, my_org: str) -> Tuple[str, Optional[str]]:
    """('you' | 'teammate' | 'nobody', teammate name). An @-mention decides
    first (his user id, or anyone else in his client org); then a greeting at
    the very start ("Hi Abhijeet," / "Hello Jay")."""
    ms = mentions(text)
    if any(m["uid"] == my_uid for m in ms):
        return "you", None
    ours = [m for m in ms if m["org"] == my_org and m["uid"] != my_uid]
    if ours:
        return "teammate", ours[0]["name"]
    words = _words(plain(text))[:4]
    cand = None
    if words and words[0] in _GREETINGS:
        cand = next((w for w in words[1:] if w not in _GREETINGS), None)
    elif words and re.match(r"^\s*@?[A-Za-z]+\s*,", plain(text)):
        cand = words[0]
    if cand and cand in me:
        return "you", None
    if cand and cand in mates:
        return "teammate", mates[cand]
    return "nobody", None


def _who(m: dict, person_first: str) -> str:
    if m.get("from_side") == "system":
        return "Upwork"
    if m.get("from_self"):
        return "you"
    if m.get("from_side") == "freelancer":
        return person_first
    return _first(m.get("from_name"))


def _day(ts) -> Optional[str]:
    s = ist(parse_ts(ts))
    return s[:10] if s else None


def _ev(m: dict, person_first: str, rx=None) -> dict:
    """One piece of evidence: when, who, and the words — only the clause that
    matched when a rule found it, the message's start otherwise."""
    text = _clause(m.get("text"), rx) if rx is not None else None
    return {"at": m.get("created_dt"), "day": _day(m.get("created_dt")),
            "who": _who(m, person_first), "side": m.get("from_side"), "story_id": m.get("story_id"),
            "text": snippet(text or m.get("text"))}


def evidence(room: dict, now: Optional[datetime] = None,
             my_uid: Optional[str] = None, my_org: Optional[str] = None) -> dict:
    """Everything the pages say about one hire's chat. `room` is a load() row
    (the room plus its stories, oldest first)."""
    now = now or datetime.now(UTC)
    my_uid = my_uid or config.UPWORK_USER_ID
    my_org = my_org or config.UPWORK_ORGS.get("client")
    msgs = room.get("messages") or []
    person = room.get("person") or room.get("upwork_name") or "?"
    pf = _first(person)
    hired = hire_moment(room)
    hired_iso = norm_ts(hired) if hired else None

    # names: his first name (the room's own spelling too), his teammates'
    # (anyone on our side who is not him), and every word of every name in the
    # room — "Hi @Abhijeet Gandhi done thanks" is a thank-you once names go
    me = {OWNER_FIRST}
    mates: Dict[str, str] = {}
    words = {OWNER_FIRST}
    for m in msgs:
        words |= set(_words(m.get("from_name") or ""))
        if m.get("from_side") == "client" and not m.get("from_self") and m.get("from_name"):
            mates.setdefault(_first(m["from_name"]).lower(), _first(m["from_name"]))
        if m.get("from_self") and m.get("from_name"):
            me.add(_first(m["from_name"]).lower())
        for mm in mentions(m.get("text")):
            words |= set(_words(mm["name"]))
            if mm["uid"] == my_uid:
                me.add(_first(mm["name"]).lower())
            elif mm["org"] == my_org:
                mates[_first(mm["name"]).lower()] = mm["name"]
    names = frozenset(words | me | set(mates) | set(_words(person))
                      | set(_words(room.get("upwork_name") or "")))

    after = [m for m in msgs if hired_iso is None or (m.get("created_dt") or "") >= hired_iso]
    humans = [m for m in after if m.get("from_side") in ("client", "freelancer")]
    ours = [m for m in humans if m.get("from_side") == "client"]
    theirs = [m for m in humans if m.get("from_side") == "freelancer"]

    offer = next((m for m in msgs if m.get("from_side") == "system" and OFFER_ACCEPTED in (m.get("text") or "")), None)

    def sent_and_confirmed(rx):
        sent = next((m for m in ours if rx.search(plain(m.get("text"))) and _SENT.search(plain(m.get("text")))), None)
        conf = None
        if sent:
            conf = next((m for m in theirs if (m.get("created_dt") or "") > (sent.get("created_dt") or "")
                         and _SIGNED.search(plain(m.get("text")))), None)
        if conf is None:     # their own word that it is signed, with or without our send
            conf = next((m for m in theirs if rx.search(plain(m.get("text")))
                         and _SIGNED.search(plain(m.get("text")))), None)
        return ({"sent": _ev(sent, pf, rx) if sent else None,
                 "confirmed": _ev(conf, pf) if conf else None})

    agreement = sent_and_confirmed(_AGREEMENT)
    nda = sent_and_confirmed(_NDA)
    nda["mentioned_before_hire"] = any(_NDA.search(plain(m.get("text"))) for m in msgs
                                       if hired_iso and (m.get("created_dt") or "") < hired_iso)

    asked = next((m for m in ours if _INVITE_ASK.search(plain(m.get("text")))), None)
    given = next((m for m in theirs if _EMAIL_RE.search(m.get("text") or "")
                  and (asked is None or (m.get("created_dt") or "") > (asked.get("created_dt") or ""))), None)
    granted = next((m for m in ours if _GRANTED.search(plain(m.get("text")))), None)
    invites = {"asked": _ev(asked, pf, _INVITE_ASK) if asked else None,
               "email_given": ({k: v for k, v in _ev(given, pf).items() if k != "text"} if given else None),
               "granted": _ev(granted, pf, _GRANTED) if granted else None}

    job_inv = [m for m in after if m.get("from_side") == "system" and JOB_INVITE in (m.get("text") or "")]
    kick = next((m for m in humans if _KICKOFF.search(plain(m.get("text")))), None)

    files = lambda ms: sum(len(json.loads(m["attachment_names"] or "[]")) or (1 if m.get("has_attachment") else 0)
                           for m in ms if m.get("has_attachment"))
    since = {"from": hired_iso, "theirs": len(theirs), "ours": len(ours),
             "files_theirs": files(theirs), "files_ours": files(ours),
             "last_theirs": theirs[-1].get("created_dt") if theirs else None}

    # the last HUMAN story, and whose move it is
    all_humans = [m for m in msgs if m.get("from_side") in ("client", "freelancer")]
    last, turn = None, {"owes": "nobody", "name": None, "why": "no message yet", "hours": None, "since": None}
    if all_humans:
        lm = all_humans[-1]
        at = parse_ts(lm.get("created_dt"))
        text = lm.get("text")
        files_n = len(json.loads(lm.get("attachment_names") or "[]")) or (1 if lm.get("has_attachment") else 0)
        is_file_post = bool(lm.get("has_attachment")) and (text or "").startswith(FILE_POST)
        line = (f"shared {files_n} file{'s' if files_n != 1 else ''}" if is_file_post else snippet(text))
        ask = _sentence(text, re.compile(r"\?")) if text and "?" in text else None
        last = {"story_id": lm.get("story_id"), "at": lm.get("created_dt"), "at_ist": ist(at),
                "day": _day(lm.get("created_dt")), "who": _who(lm, pf), "from_name": lm.get("from_name"),
                "side": lm.get("from_side"), "line": line,
                "ask": snippet(ask, 120) if ask else None, "files": files_n}
        hours = round((now - at).total_seconds() / 3600.0, 1) if at else None
        if lm.get("from_side") == "client":
            turn = {"owes": "them", "name": person,
                    "why": f"{'you' if lm.get('from_self') else _first(lm.get('from_name'))} wrote last",
                    "hours": hours, "since": lm.get("created_dt")}
        else:
            need, why = needs_reply(text, names, bool(lm.get("has_attachment")))
            if not need:
                turn = {"owes": "nobody", "name": None, "why": why, "hours": hours, "since": lm.get("created_dt")}
            else:
                to, mate = _addressed(text, frozenset(me), mates, my_uid, my_org)
                if to == "teammate":
                    turn = {"owes": "teammate", "name": mate, "why": f"addressed to {_first(mate)}",
                            "hours": hours, "since": lm.get("created_dt")}
                else:
                    turn = {"owes": "you", "name": None,
                            "why": "addressed to you" if to == "you" else "addressed to nobody by name — yours as the client",
                            "hours": hours, "since": lm.get("created_dt")}
    return {"room_id": room.get("room_id"), "person": person, "first": pf,
            "upwork_name": room.get("upwork_name"), "topic": room.get("topic"),
            "job_posting_id": room.get("job_posting_id"), "contract_kind": room.get("contract_kind"),
            "hired_on": room.get("hired_on"), "hired_at": hired_iso,
            "read_through": room.get("latest_message_dt"), "read_from": room.get("read_from_dt"),
            "last_read_at": room.get("last_read_at"),
            "offer": _ev(offer, pf) if offer else None,
            "agreement": agreement, "nda": nda, "invites": invites,
            "jobs_invited": ({"n": len(job_inv), "at": job_inv[0].get("created_dt"),
                              "day": _day(job_inv[0].get("created_dt"))} if job_inv else None),
            "kickoff": _ev(kick, pf, _KICKOFF) if kick else None,
            "since_hire": since, "last": last, "turn": turn}


def waiting_on_him(ev: dict, hours: float = WAIT_HOURS, max_days: float = None) -> bool:
    """The Work-card rule: the hire wrote last, it needs an answer, it is his
    (addressed to him, or to nobody — he is the client), and it has waited —
    but not for more than CARD_MAX_DAYS: a message unanswered that long was
    settled some other way (Randi's 22 Sep LinkedIn drafts, 74 days on, when
    the writing had long moved to Aastha). Team still shows it as waiting;
    only the card stops."""
    t = ev.get("turn") or {}
    cap = CARD_MAX_DAYS if max_days is None else max_days
    waited = t.get("hours") or 0
    return t.get("owes") == "you" and waited >= hours and (cap is None or waited <= cap * 24)
