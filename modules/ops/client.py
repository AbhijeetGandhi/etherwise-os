"""Ops transport for the v3 Ops sync — GET ONLY, enforced in code.

READ-ONLY IS A LAW, NOT A HABIT. Ops (ops.etherwise.io) is where the team now
logs time, runs sprints and watches Make; v3 reads it and nothing else. The key
this module holds is an ADMIN key: /me lists 170-odd endpoints it may call,
among them DELETE /work/time/{id} and POST /work/bin/delete-forever. So
`_request` refuses every method but GET before it touches the network, the
default transport can only build a GET, and there is no other door — a future
edit cannot quietly add a write path. Same construction as
modules/hours/client.py (ClickUp) and modules/upwork/feeds/mcp_client.py.

WHAT THE API ACTUALLY DOES (read through the Ops MCP on 2026-12-04, which maps
one-to-one onto these endpoints; measurements, not documentation):

  * Every answer is {"data": ..., "meta": {...}}. Lists page with limit (at
    most 200) and offset, and meta.nextOffset says where the next page starts
    (null on the last). meta.total — and, for time entries, meta.seconds and
    meta.hours — count EVERYTHING that matched, not the page. That is what lets
    the sync prove a read was complete instead of hoping.
  * 120 requests a minute. Calls are paced under it; a 429 is waited out
    (Retry-After honoured), as are 5xx and dropped connections.
  * Timestamps come in two dialects. startedAt is ISO with a Z
    ("2026-11-30T06:07:00.000Z"); createdAt/updatedAt are Postgres text with a
    two-digit offset and 0-6 fractional digits ("2026-11-26 22:09:56.04046+00").
    Python 3.9's fromisoformat reads neither, so ts_ms() does.
  * The key's header format is not documented to us. It is ONE config value
    (OPS_AUTH_HEADER, default "Authorization: Bearer <key>") and GET /me is the
    first call of every run, so a wrong guess fails on that call, by name.
"""
from __future__ import annotations

import datetime as dt
import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Iterable, Optional, Tuple

from modules.ops import cfg

_TIMEOUT = 60
_MAX_RETRIES = 5
_PAGE = 200                 # the API's own ceiling per page
_MAX_PAGES = 500            # 100,000 rows: past this, refuse rather than truncate
_RETRY_AFTER_CAP_S = 60
_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$")
_EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)

# (status, headers, body) for one GET. Injected by the tests; the default
# below is the only thing in this package that opens a socket.
Transport = Callable[[str, dict, float], Tuple[int, dict, bytes]]


class OpsReadError(Exception):
    """Ops could not be read. The message is safe to print — never the key."""


class OpsKeyMissing(OpsReadError):
    """No usable key on file. Raised before any network call."""


class OpsAuthError(OpsReadError):
    """Ops refused the key (401/403): a wrong key or a wrong header format."""


class OpsNotFound(OpsReadError):
    """404 — a task that was deleted, a folder that no longer exists."""


def api_key(path=None) -> str:
    """The key, read fresh. Never logged, echoed or put in metrics."""
    p = Path(path or cfg("OPS_API_KEY_FILE"))
    try:
        key = p.read_text().strip()
    except FileNotFoundError:
        raise OpsKeyMissing(f"no Ops API key on file: {p} — save the key there"
                            " (one line, chmod 600)") from None
    except OSError as exc:
        raise OpsKeyMissing(f"cannot read the Ops API key file {p}:"
                            f" {exc.strerror or exc}") from None
    if not key:
        raise OpsKeyMissing(f"the Ops API key file is empty: {p}")
    return key


def _urllib_transport(url: str, headers: dict, timeout: float):
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers.items()), r.read()
    except urllib.error.HTTPError as exc:
        hdrs = dict(exc.headers.items()) if exc.headers else {}
        try:
            body = exc.read() or b""
        except (OSError, http.client.HTTPException):
            body = b""
        return exc.code, hdrs, body


def dt_ms(t: dt.datetime) -> int:
    """Epoch ms of an aware datetime, exactly (no float rounding)."""
    return (t - _EPOCH) // dt.timedelta(milliseconds=1)


_TS = re.compile(
    r"^\s*(\d{4})-(\d{2})-(\d{2})"
    r"(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?)?"
    r"\s*(Z|[+-]\d{2}(?::?\d{2})?)?\s*$", re.I)


def ts_ms(value) -> Optional[int]:
    """Epoch ms for either timestamp dialect Ops uses; None if absent or
    unreadable. No offset means UTC, which is what the API speaks."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    m = _TS.match(str(value))
    if not m:
        return None
    y, mo, d, hh, mi, ss, frac, tz = m.groups()
    micro = int((frac or "0")[:6].ljust(6, "0"))
    off = 0
    if tz and tz.upper() != "Z":
        digits = tz[1:].replace(":", "")
        off = int(digits[:2]) * 60 + int(digits[2:4] or 0)
        if tz[0] == "-":
            off = -off
    try:
        t = dt.datetime(int(y), int(mo), int(d), int(hh or 0), int(mi or 0),
                        int(ss or 0), micro,
                        tzinfo=dt.timezone(dt.timedelta(minutes=off)))
    except ValueError:
        return None
    return dt_ms(t)


def _retry_after(headers: dict) -> Optional[float]:
    for k, v in (headers or {}).items():
        if str(k).lower() == "retry-after":
            try:
                return min(max(float(v), 0.0), _RETRY_AFTER_CAP_S)
            except (TypeError, ValueError):
                return None
    return None


def _query(params: dict) -> str:
    items = []
    for k, v in (params or {}).items():
        if v is None:
            continue
        if isinstance(v, bool):
            items.append((k, "true" if v else "false"))
        elif isinstance(v, (list, tuple)):
            items.extend((k, str(x)) for x in v)
        else:
            items.append((k, str(v)))
    return urllib.parse.urlencode(items)


def _seg(value) -> str:
    """A path segment (folder / task / sprint id), validated the way the API
    itself validates it — an id is never allowed to become a path."""
    s = str(value)
    if not _SEGMENT.match(s):
        raise OpsReadError(f"refusing a malformed Ops id in a path: {s[:40]!r}")
    return s


_MISSING = object()


class OpsClient:
    """The sync's only door to Ops, and it opens one way."""

    def __init__(self, key: Optional[str] = None, *,
                 transport: Optional[Transport] = None,
                 base: Optional[str] = None,
                 sleep: Optional[Callable[[float], None]] = None,
                 min_interval: Optional[float] = None,
                 clock: Optional[Callable[[], float]] = None):
        self._key = key if key is not None else api_key()
        self._transport = transport or _urllib_transport
        self.base = (base or cfg("OPS_API_BASE")).rstrip("/")
        self._sleep = sleep or time.sleep
        self._min_interval = (float(cfg("OPS_MIN_INTERVAL_S"))
                              if min_interval is None else float(min_interval))
        self._clock = clock or time.monotonic
        self._last: Optional[float] = None
        self.calls = 0

    @property
    def web_base(self) -> str:
        """https://ops.etherwise.io — for links a person opens."""
        return self.base.split("/api/", 1)[0]

    # ── transport ────────────────────────────────────────────────────────────
    def _headers(self) -> dict:
        name, template = cfg("OPS_AUTH_HEADER")
        return {name: template.format(key=self._key),
                "Accept": "application/json",
                "User-Agent": "etherwise-v3-ops-sync"}

    def _scrub(self, text: str) -> str:
        return text.replace(self._key, "***") if self._key else text

    def _throttle(self) -> None:
        if self._last is not None and self._min_interval > 0:
            wait = self._min_interval - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)
        self._last = self._clock()

    def _request(self, method: str, path: str,
                 params: Optional[dict] = None) -> dict:
        if method != "GET":
            raise OpsReadError(
                f"the Ops sync is read-only: refused {method} {path}")
        q = _query(params or {})
        url = f"{self.base}{path}" + (f"?{q}" if q else "")
        for attempt in range(_MAX_RETRIES):
            self._throttle()
            self.calls += 1
            last = attempt == _MAX_RETRIES - 1
            try:
                status, headers, body = self._transport(url, self._headers(),
                                                        _TIMEOUT)
            except (OSError, http.client.HTTPException) as exc:
                # a dropped connection is as retryable as a 429 and arrives as
                # a different exception (modules/hours/client.py learned this
                # the hard way, two-thirds through a full sync)
                if last:
                    raise OpsReadError(
                        f"GET {path}: {self._scrub(str(exc))}") from None
                self._sleep(2 ** (attempt + 1))
                continue
            if 200 <= status < 300:
                try:
                    return json.loads((body or b"").decode() or "{}")
                except ValueError:
                    raise OpsReadError(f"GET {path}: the answer was not JSON"
                                       f" ({len(body or b'')} bytes)") from None
            excerpt = self._scrub((body or b"").decode(errors="replace")[:200])
            if status in (401, 403):
                name, template = cfg("OPS_AUTH_HEADER")
                shown = template.replace("{key}", "<key>")
                raise OpsAuthError(
                    f"Ops refused the API key on GET {path} ({status}) — check"
                    f" the key file and the header format, which is now"
                    f" '{name}: {shown}' (config OPS_AUTH_HEADER)")
            if status == 404:
                raise OpsNotFound(f"GET {path} -> 404: {excerpt}")
            if status == 429 or 500 <= status < 600:
                if last:
                    raise OpsReadError(f"GET {path} -> {status} after"
                                       f" {_MAX_RETRIES} tries: {excerpt}")
                self._sleep(_retry_after(headers) or 2 ** (attempt + 1))
                continue
            raise OpsReadError(f"GET {path} -> {status}: {excerpt}")
        raise OpsReadError(f"GET {path}: retries exhausted")     # unreachable

    def get(self, path: str, params: Optional[dict] = None) -> dict:
        return self._request("GET", path, params)

    def paged(self, path: str, params: Optional[dict] = None, *,
              page: int = _PAGE, max_pages: int = _MAX_PAGES) -> tuple:
        """(every row, the LAST page's meta). Walks meta.nextOffset to the end;
        more than max_pages is an error, never a silent truncation."""
        rows, offset, pages, meta = [], 0, 0, {}
        while True:
            env = self.get(path, {**(params or {}), "limit": page,
                                  "offset": offset})
            data = env.get("data")
            if data is None:
                data = []
            if not isinstance(data, list):
                raise OpsReadError(f"GET {path}: expected a list in data")
            meta = env.get("meta") or {}
            rows.extend(data)
            pages += 1
            nxt = meta.get("nextOffset", _MISSING)
            if nxt is _MISSING:             # no cursor given: a short page ends it
                nxt = None if len(data) < page else offset + len(data)
            if nxt is None or not data:
                break
            if int(nxt) <= offset:
                raise OpsReadError(f"GET {path}: paging did not advance"
                                   f" (offset {offset} -> {nxt})")
            if pages >= max_pages:
                raise OpsReadError(
                    f"GET {path}: more than {max_pages} pages — refusing to"
                    f" treat a partial read as the whole")
            offset = int(nxt)
        return rows, meta

    # ── endpoints (all GET) ──────────────────────────────────────────────────
    def me(self) -> dict:
        """Whose key this is. The first call of every run."""
        return self.get("/me").get("data") or {}

    def folders(self) -> list:
        env = self.get("/work/folders")
        if (env.get("meta") or {}).get("nextOffset"):
            return self.paged("/work/folders")[0]
        return list(env.get("data") or [])

    def folder(self, folder) -> dict:
        """One folder with its sprints (newest first) and projects."""
        return self.get(f"/work/folders/{_seg(folder)}").get("data") or {}

    def time_entries(self, folder, *, frm: Optional[str] = None,
                     to: Optional[str] = None,
                     sprint_id=None) -> tuple:
        """(entries, meta). from/to are Ops WORK days, oldest first."""
        return self.paged(f"/work/folders/{_seg(folder)}/time",
                          {"from": frm, "to": to,
                           "sprintId": None if sprint_id is None
                           else _seg(sprint_id)})

    def sprint_seconds(self, folder, sprint_id) -> Optional[int]:
        """Ops' own total for a sprint: every entry dated inside its days."""
        env = self.get(f"/work/folders/{_seg(folder)}/time",
                       {"sprintId": _seg(sprint_id), "limit": 1})
        secs = (env.get("meta") or {}).get("seconds")
        return None if secs is None else int(secs)

    def tasks(self, folder, *, sprint_id=None, project_id=None,
              waiting: bool = False) -> list:
        """A sprint's tasks, a project's, or tickets' tasks waiting for a
        sprint. With none of the three the API answers only for the sprint
        running today, so the sync always names one."""
        return self.paged(
            f"/work/folders/{_seg(folder)}/tasks",
            {"sprintId": None if sprint_id is None else _seg(sprint_id),
             "projectId": None if project_id is None else _seg(project_id),
             "waiting": True if waiting else None})[0]

    def task(self, task_id) -> Optional[dict]:
        """One task, or None when Ops says it does not exist (404)."""
        try:
            return self.get(f"/work/tasks/{_seg(task_id)}").get("data") or None
        except OpsNotFound:
            return None

    def activity(self, folder, *, frm: Optional[str] = None) -> list:
        """Every task's history in a folder, newest first; from = IST day."""
        return self.paged(f"/work/folders/{_seg(folder)}/activity",
                          {"from": frm})[0]

    def fleet(self, range_: str = "24h") -> dict:
        return self.get("/fleet", {"range": range_}).get("data") or {}

    def incidents(self, range_: str, statuses: Iterable[str]) -> tuple:
        """(incidents, meta). Open ones are listed whatever the range; the
        range only bounds the resolved ones."""
        return self.paged("/incidents", {"range": range_,
                                         "status": list(statuses)})

    def orgs(self) -> list:
        return self.paged("/orgs")[0]
