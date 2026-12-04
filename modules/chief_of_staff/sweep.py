"""Hybrid sweep (every 2h, 12 PM-4 AM). Deterministic rules surface candidate
nudges; the sweep writes them, clears conditions that vanished, then decides
whether anything MATERIALLY changed. EMPTY-SKIP is mandatory: if the candidate
set is identical to last sweep AND no nudge crossed a due/overdue boundary, it
TaskSkips with ZERO Opus spend. Only on real change does Opus do what rules
can't — cross-signal correlation (new nudges), prioritization, brief narrative.

Opus is the system's main ongoing cost; the empty-skip + the $5 daily cap are
the guards. Shadow-safe: Opus is a reasoning call (no external write); all
nudges stay local.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta
from typing import Callable, List, Optional

# A correlation that ROLLS UP a count ("Five commitments due", "Seven follow-ups
# owed") is a render-time grouping, not a stored card (J1.5). "ManyChat" etc. are
# not count words — a following space is required.
_COUNT_TITLE = re.compile(
    r"^(one|two|three|four|five|six|seven|eight|nine|ten|several|multiple|\d+)\s",
    re.I)


def _is_cluster_card(kind: str, title: str) -> bool:
    return (bool(kind) and (kind.endswith("cluster") or kind == "escalate_pipeline")
            or bool(_COUNT_TITLE.match(title or "")))

from core import config, db, runner
from modules.chief_of_staff import (rules, nudges, commitments, capture,
                                    interrupts, closure)

TASK_NAME = "cos_sweep"

# kinds owned by deterministic rules — reconciled each sweep (vanished -> decay).
# Opus correlation nudges (escalate_client, source='sweep') are NOT reconciled
# here; they decay on their own TTL.
RULE_KINDS = ("owed_reply", "hotlead_no_loom", "won_no_outcome", "lost_pattern",
              "stale_dossier", "commitment_due", "system",
              # priced since 2026-11-01 (they used to canonicalise to
              # escalate_client and so were never reconciled): an answered
              # invite, an accepted offer or a funded milestone clears its card
              "upwork_invitation", "upwork_offer", "stalled_milestone")

def escalation_covers(conn, *, open_only: bool = False) -> dict:
    """{dedup_key -> set(covered dedup_keys)} for every ACTIVE escalation.

    An escalation is anything the SWEEP wrote (source='sweep'), not anything
    whose kind happens to start with 'escalate'. `kind` is a free-text field
    Opus fills in, so matching on it let a correlation named
    'recruiting_pipeline_link:522-568' escape both the cluster filter and this
    reconciliation and sit on the board indefinitely. Provenance is ours;
    vocabulary is the model's.

    Since 2026-08-20 the STORED kind is canonical (nudges.canonical_kind) and
    the model's wording lives in payload.kind_raw — but this function still
    keys on provenance, not kind, and must keep doing so. Canonicalisation
    stops an invented kind escaping the lifecycle TABLES; it does not make kind
    a safe thing to identify a card by, because many situations legitimately
    canonicalise to the same one."""
    out: dict = {}
    # open_only: merge candidates must be OPEN. Refreshing into a SNOOZED card
    # makes a brand-new escalation inherit an unrelated "not until December",
    # silencing something nobody chose to silence.
    states = "('open')" if open_only else "('open','snoozed')"
    for r in conn.execute(
        f"SELECT dedup_key, payload_json FROM nudges WHERE state IN {states}"
        " AND source='sweep' ORDER BY dedup_key"):
        try:
            pl = json.loads(r["payload_json"] or "{}")
        except Exception:
            pl = {}
        out[r["dedup_key"]] = set(pl.get("covers") or [])
    return out


def _constituents(covers) -> set:
    """The CARDS an escalation is about — never other escalations. Opus lists
    its own earlier escalations in `covers` ('escalate_client:cacheswipe-program'
    covering 'escalate_client:cacheswipe-program'); counting those would let a
    card match itself and nothing else."""
    return {k for k in (covers or []) if not str(k).startswith("escalate")}


def _same_situation(new: set, existing: set) -> bool:
    """Two escalations are the same situation when they share a constituent
    card.

    Until 2026-11-01 this demanded CONTAINMENT with at least two shared
    constituents, on the argument that merging two one-card claims ('Acme will
    churn' / 'Acme deadline slipping', both about commitment:1) destroys the
    first because write_nudge refreshes the whole card. Measured on 30 Oct:
    fifteen open escalations describing about five situations — CacheSwipe six
    times under six keys with covers like {876,887,866}, {876,887,943},
    {876,947,951,943}, none containing another. The duplicates were the thing
    he scrolled past; the lost wording never came up. So: one shared card is
    one situation, and the merge now KEEPS the earlier wordings in
    payload.history instead of overwriting them (see run_sweep)."""
    new, existing = _constituents(new), _constituents(existing)
    if not new or not existing:
        return False                 # a card that claims nothing stands alone
    return bool(new & existing)


def collapse_target(cand: dict, covers_by_key: dict) -> Optional[str]:
    """The dedup_key an incoming escalation should REFRESH instead of minting.

    Opus is asked for stable keys, but it is a language model looking at a
    changing queue: on 2026-08-06..11 the same delivery crunch arrived as
    'escalate_commitment:554', 'escalate_client:554-546',
    'escalate_workstream:aug10-crunch', 'escalate_capacity:aug8-10' and
    'escalate_workstream:aug8-10-capacity'. Five keys, one problem, and because
    escalations are not reconciled against rules they simply accumulated —
    Abhijeet's "manychat is in there like 10 times". Identity has to be derived
    from WHAT the escalation is about, not from what it called itself.

    When several open escalations share a card with the newcomer, the one with
    the LARGEST overlap wins (ties: the older key — dict order is insertion
    order and escalation_covers reads by dedup_key, so stable)."""
    key, new = cand.get("dedup_key"), set(cand.get("covers") or [])
    if key in covers_by_key:
        return key                                  # same key: ordinary refresh
    best, best_n = None, 0
    for existing, ex_covers in covers_by_key.items():
        if not _same_situation(new, ex_covers):
            continue
        n = len(_constituents(new) & _constituents(ex_covers))
        if n > best_n:
            best, best_n = existing, n
    return best

OPUS_SCHEMA = {
    "type": "object",
    "properties": {
        "correlations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string"},
                    "dept": {"type": "string", "enum": ["sales", "knowledge", "system"]},
                    "title": {"type": "string"},
                    "action": {"type": "string"},
                    "dedup_key": {"type": "string"},
                    "due": {"type": ["string", "null"]},
                    "rationale": {"type": "string"},
                    # the dedup_keys of the EXISTING cards this escalation is
                    # about. Without it every sweep was free to invent a new key
                    # for the same situation and nothing could tell that
                    # 'escalate_capacity:aug8-10' and
                    # 'escalate_workstream:aug8-10-capacity' were one issue.
                    "covers": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["kind", "dept", "title", "action", "dedup_key",
                             "rationale", "covers"],
                "additionalProperties": False,
            },
        },
        "priorities": {"type": "array", "items": {"type": "string"}},
        "narrative": {"type": "string"},
    },
    "required": ["correlations", "priorities", "narrative"],
    "additionalProperties": False,
}

OPUS_SYSTEM = (
    "You are the Etherwise Chief of Staff running a sweep. You are given the "
    "current nudge queue (deterministic rules already produced these) plus fresh "
    "context. Do ONLY what the rules cannot:\n"
    "1. correlations: genuine CROSS-SIGNAL patterns that span multiple nudges/"
    "facts -> a NEW nudge (e.g. a client gone quiet + an overdue commitment -> "
    "'escalate_client'). Emit at most 3, and ONLY when the multi-signal pattern "
    "is real; [] is the right answer when nothing correlates. Use a stable "
    "dedup_key like 'escalate_client:<client_id>' — derive it from the CLIENT or "
    "ENTITY involved, never from today's date or a phrase, so the same situation "
    "produces the same key on the next sweep.\n"
    "   'covers' MUST list the dedup_keys of the existing queue items this "
    "escalation is about. An escalation REPLACES the cards it covers on the "
    "board, so covering the wrong card hides real work: list only the items your "
    "rationale actually depends on, and [] if you are escalating something the "
    "queue does not already contain.\n"
    "2. priorities: order the dedup_keys you would put in front of Abhijeet "
    "first (most consequential first).\n"
    "3. narrative: 2-4 sentences, direct, no fluff — the situational picture for "
    "the brief.\n"
    "Never invent facts or numbers; reason only over what is given. You SURFACE; "
    "the human decides. Never propose sending a client message."
)


# ── empty-skip machinery ──────────────────────────────────────────────────────

def candidate_hash(candidates: List[dict]) -> str:
    """Stable hash of the actionable picture: (kind, dedup_key, due) sorted."""
    sig = sorted(f"{c['kind']}|{c['dedup_key']}|{c.get('due') or ''}"
                 for c in candidates)
    return hashlib.sha256("\n".join(sig).encode()).hexdigest()


def _parse(ts):
    return nudges._parse(ts)


def _due_trip(active: List[dict], last_swept_at: Optional[str],
              now: datetime) -> bool:
    """True if any active nudge crossed a due-soon (due - N days) or overdue
    (due) boundary since the last sweep — a time-based change rules can't see in
    the candidate set. First sweep (no last_swept_at) is handled by the caller."""
    last = _parse(last_swept_at)
    if not last:
        return True
    win = timedelta(days=config.COS_COMMITMENT_DUE_DAYS)
    for n in active:
        due = _parse(n.get("due"))
        if not due:
            continue
        for boundary in (due - win, due):
            if last < boundary <= now:
                return True
    return False


def _load_state(conn) -> dict:
    row = conn.execute("SELECT * FROM sweep_state WHERE id=1").fetchone()
    return dict(row) if row else {}


def _save_state(db_path, *, candidate_hash: str, last_swept_at: str,
                last_opus_at: Optional[str], metrics: Optional[dict]) -> None:
    with db.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO sweep_state (id, candidate_hash, last_swept_at,"
            " last_opus_at, last_metrics_json) VALUES (1,?,?,?,?)"
            " ON CONFLICT(id) DO UPDATE SET candidate_hash=excluded.candidate_hash,"
            " last_swept_at=excluded.last_swept_at,"
            " last_opus_at=COALESCE(excluded.last_opus_at, sweep_state.last_opus_at),"
            " last_metrics_json=excluded.last_metrics_json",
            (candidate_hash, last_swept_at, last_opus_at,
             json.dumps(metrics) if metrics is not None else None))


# ── fresh context for Opus ────────────────────────────────────────────────────

def _context(db_path, now: datetime) -> dict:
    with db.connect(db_path) as conn:
        wins = conn.execute("SELECT COUNT(*) c FROM proposals WHERE status='Won'"
                            ).fetchone()["c"]
        open_comm = conn.execute("SELECT COUNT(*) c FROM commitments WHERE"
                                 " state='open' AND who='us'").fetchone()["c"]
        spent = conn.execute(
            "SELECT COALESCE(SUM(total_cost_usd),0) s FROM claude_usage WHERE"
            " ist_date=?", (now.strftime("%Y-%m-%d"),)).fetchone()["s"]
    return {"won_total": wins, "open_commitments": open_comm,
            "spend_today_usd": round(spent, 2),
            "daily_cap_usd": config.DAILY_HARD_LIMIT_USD}


# ── Opus correlation (injectable for tests) ──────────────────────────────────

def opus_correlate(db_path, active: List[dict], context: dict) -> dict:
    # cap the queue sent to Opus (it arrives ranked) + summarize the tail by
    # kind, so a heavy day of leads can't bloat the prompt or the cost.
    cap = config.COS_SWEEP_OPUS_MAXITEMS
    head, tail = active[:cap], active[cap:]
    queue = [{"kind": n["kind"], "dept": n["dept"], "title": n["title"],
              "dedup_key": n["dedup_key"], "due": n.get("due"),
              "urgency": round(n.get("urgency_live", n.get("urgency") or 0), 1)}
             for n in head]
    tail_summary: dict = {}
    for n in tail:
        tail_summary[n["kind"]] = tail_summary.get(n["kind"], 0) + 1
    payload = {"nudge_queue": queue, "context": context}
    if tail_summary:
        payload["queue_tail_by_kind"] = tail_summary   # not individually listed
    user = json.dumps(payload, indent=1)
    result = runner.claude_call(
        task_name=TASK_NAME, model_key="reasoning", system=OPUS_SYSTEM,
        schema=OPUS_SCHEMA, user_content=user,
        purpose="sweep correlate+prioritize", max_output_tokens=1500,
        db_path=db_path)
    return result.parsed or {"correlations": [], "priorities": [], "narrative": ""}


# ── the sweep ─────────────────────────────────────────────────────────────────

def run_sweep(ctx, _opus: Callable = opus_correlate,
              _commitments: Optional[Callable] = commitments.extract_new,
              _capture: Optional[Callable] = capture.classify_new,
              _interrupts: Optional[Callable] = interrupts.check_hot_leads,
              _closure: Optional[Callable] = closure.find_and_apply,
              now: Optional[datetime] = None) -> dict:
    db_path = ctx.db_path or config.DB_PATH
    now = now or datetime.now(config.TZ)
    nowiso = now.strftime("%Y-%m-%dT%H:%M:%S")

    # classify captured notes + extract commitments from NEW sources first, so a
    # just-captured to-do or a freshly-promised due-dated item can surface this
    # same sweep. A Sonnet hiccup in either must not break the sweep.
    #
    # THIS IS NO LONGER THE PRIMARY PATH FOR CAPTURE (2026-08-14). /api/note now
    # spawns bin/note-classify the moment a note commits, because "the next
    # sweep" meant up to two hours of a note being invisible and reading as
    # lost. The call stays here as the BACKSTOP — a child that never ran, a
    # `bin/note` from a machine that then slept, a classifier that failed its
    # first attempts. capture.claim() makes the overlap free: a note another
    # process is working on is not claimed twice, so this costs nothing when
    # the fast path already worked.
    for fn in (_capture, _commitments):
        if fn:
            try:
                fn(db_path)
            except Exception:
                pass

    # promises older than 14 days close unless they matter (his rule,
    # 2026-12-04: "close anything older than 14 days if not something very
    # important"). Reversible — modules/chief_of_staff/promise_lapse.py.
    try:
        from modules.chief_of_staff import promise_lapse
        with db.connect(db_path) as conn:
            promise_lapse.apply(conn, promise_lapse.plan(conn, now.date()))
    except Exception:
        pass

    # hot-lead interrupts fire independently of the empty-skip (a new hot lead
    # is interrupt-worthy even if the nudge picture is otherwise unchanged).
    # SHADOW-GATED inside check_hot_leads: records intent, does not email.
    if _interrupts:
        try:
            _interrupts(ctx, now)
        except Exception:
            pass

    candidates = rules.gather(db_path, now)
    # 1. write/refresh candidates
    for c in candidates:
        nudges.write_nudge(db_path, now=now, **c)
    # 2. reconcile rule-owned kinds: clear active nudges whose condition vanished
    live_keys = {c["dedup_key"] for c in candidates}
    qmarks = ",".join("?" * len(RULE_KINDS))
    with db.connect(db_path) as conn:
        stale = [r["dedup_key"] for r in conn.execute(
            f"SELECT dedup_key FROM nudges WHERE state IN ('open','snoozed')"
            f" AND kind IN ({qmarks})", RULE_KINDS)
            if r["dedup_key"] not in live_keys]
    for k in stale:
        nudges.clear(db_path, k, now=now)
    # 3. TTL decay sweep
    nudges.decay_expired(db_path, now=now)

    # 3b. cross-source closure — a recent Fathom call / thread update may have
    # resolved an open ask. Runs BEFORE empty-skip so a new closing signal is
    # caught even when the nudge picture is otherwise unchanged. Metered Haiku
    # (cheap, bounded per client), and only cards not yet decided.
    closure_stats = {"auto_closed": 0, "chipped": 0}
    if _closure:
        try:
            closure_stats = _closure(ctx, db_path, now=now)
        except Exception:
            pass

    # 4. empty-skip decision
    new_hash = candidate_hash(candidates)
    with db.connect(db_path) as conn:
        st = _load_state(conn)
    active = nudges.active_nudges(db_path, now=now)
    unchanged = st.get("candidate_hash") == new_hash
    trip = _due_trip(active, st.get("last_swept_at"), now)

    # empty-skip: nothing to reason about, OR the picture is unchanged and no
    # due/overdue boundary was crossed. Either way -> zero Opus spend.
    if not active or (unchanged and not trip):
        _save_state(db_path, candidate_hash=new_hash, last_swept_at=nowiso,
                    last_opus_at=st.get("last_opus_at"),
                    metrics=json.loads(st["last_metrics_json"])
                    if st.get("last_metrics_json") else None)
        raise runner.TaskSkip(f"no change ({len(active)} active nudges)")

    # 5. material change -> Opus correlate + prioritize + narrate
    opus = _opus(db_path, active, _context(db_path, now))
    new_corr, merged = 0, 0
    live_now = {n["dedup_key"] for n in active} | live_keys
    with db.connect(db_path) as conn:
        covers_by_key = escalation_covers(conn, open_only=True)
        # the earlier wording of every open escalation, so a merge can keep it
        prior: dict = {}
        for r in conn.execute(
                "SELECT dedup_key, title, payload_json FROM nudges"
                " WHERE state='open' AND source='sweep'"):
            try:
                pl = json.loads(r["payload_json"] or "{}")
            except Exception:
                pl = {}
            prior[r["dedup_key"]] = {"title": r["title"],
                                     "history": list(pl.get("history") or [])}
    for c in (opus.get("correlations") or [])[:3]:
        # cluster/count correlations are render-time groupings, never stored
        # cards (J1.5) — an atomic per-client / per-commitment escalation is kept
        if _is_cluster_card(c.get("kind", ""), c.get("title", "")):
            continue
        # only cover cards that EXIST. A hallucinated key in covers would hide
        # nothing today but could silently suppress a real card later.
        covers = [k for k in (c.get("covers") or []) if k in live_now]
        c = {**c, "covers": covers}
        target = collapse_target(c, covers_by_key)
        key = target or c["dedup_key"]
        payload = {"rationale": c.get("rationale")}
        if target:
            # a merge UNIONS the constituents (so the card keeps covering every
            # item it ever covered) and keeps the earlier wording in
            # payload.history — the newest synthesis leads, nothing is destroyed
            covers = sorted(set(covers) | covers_by_key.get(target, set()))
            was = prior.get(target) or {}
            hist = list(was.get("history") or [])
            if was.get("title") and was["title"] != c["title"]:
                hist = ([was["title"]] + [h for h in hist if h != was["title"]])[:5]
            if hist:
                payload["history"] = hist
            if target != c["dedup_key"]:
                merged += 1
        payload["covers"] = covers
        try:
            nudges.write_nudge(
                db_path, now=now, source="sweep", dept=c.get("dept", "sales"),
                # raw, on purpose: write_nudge canonicalises it (and keeps the
                # model's wording in payload.kind_raw). The old default here was
                # a second place that had to know the vocabulary.
                kind=c.get("kind"), title=c["title"],
                action=c.get("action"), due=c.get("due"), dedup_key=key,
                payload=payload)
            covers_by_key[key] = set(covers)
            prior[key] = {"title": c["title"],
                          "history": list(payload.get("history") or [])}
            new_corr += 1
        except Exception:
            continue
    # 5b. reconcile escalations against reality. An escalation is a claim ABOUT
    # other cards; once every card it covers is gone the claim is history, and a
    # stale escalation is the most misleading kind of card because it reads as
    # the most urgent. Escalations covering nothing are left to their own TTL.
    reconciled = 0
    with db.connect(db_path) as conn:
        active_keys = {r["dedup_key"] for r in conn.execute(
            "SELECT dedup_key FROM nudges WHERE state IN ('open','snoozed')")}
        dead = [k for k, cov in escalation_covers(conn).items()
                if cov and not (cov & active_keys)]
    for k in dead:
        nudges.clear(db_path, k, now=now)
        reconciled += 1
    metrics = {"candidates": len(candidates), "active": len(active),
               "cleared": len(stale), "correlations": new_corr,
               "escalations_merged": merged, "escalations_reconciled": reconciled,
               "closure": closure_stats,
               "priorities": opus.get("priorities", []),
               "narrative": opus.get("narrative", "")}
    _save_state(db_path, candidate_hash=new_hash, last_swept_at=nowiso,
                last_opus_at=nowiso, metrics=metrics)
    return metrics


def main() -> int:
    res = runner.run_task(TASK_NAME, run_sweep, module="chief_of_staff")
    print(json.dumps({"run_id": res.run_id, "status": res.status,
                      "metrics": res.metrics}))
    return 0 if res.status in ("completed", "skipped_empty") else 1


if __name__ == "__main__":
    import sys
    sys.exit(main())
