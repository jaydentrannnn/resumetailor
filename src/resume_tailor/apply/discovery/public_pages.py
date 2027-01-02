"""Short-lived copies of anonymous requests made here by the home server.

The app has one process. Hold a lock for a request across the miss and download,
but never hold a database transaction while waiting for a board.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from contextlib import closing, suppress
from typing import Any
from weakref import WeakValueDictionary

import httpx

from resume_tailor import config
from resume_tailor.infra import polite_fetch

_HOUR = 60 * 60
#: Long enough for the turns of one night, which come one after another.
_LIST = 3 * _HOUR
_POSTING = 6 * _HOUR
_CATALOG = 12 * _HOUR
_MAX_BYTES = 128 * 1024 * 1024
_LOCK = threading.Lock()
_pending: WeakValueDictionary[str, threading.Lock] = WeakValueDictionary()

DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
_HEADERS = (
    {}, {"Accept": "application/json"}, {"Accept": "text/html"},
    {"User-Agent": DESKTOP_UA, "Accept": "text/html"},
    {"Accept": "application/json", "User-Agent": "ResumeTailor (job search)"},
)

# Match the whole request target, including any query. A new parameter is private
# until its use is known. Greenhouse's numeric token is a public requisition id.
_LISTS = re.compile(
    r"raw\.githubusercontent\.com/(?:[\w.-]+/){3,}[\w.-]+\.md"
    r"|boards-api\.greenhouse\.io/v1/boards/[\w.-]+/jobs"
    r"|api\.lever\.co/v0/postings/[\w.-]+\?mode=json"
    r"|api\.ashbyhq\.com/posting-api/job-board/[\w.-]+"
    r"|api\.smartrecruiters\.com/v1/companies/[\w.-]+/postings\?limit=100&offset=\d+"
    r"|freehire\.me/api/v1/companies/[\w-]+\?limit=1"
    r"|freehire\.me/api/v1/jobs/search\?(?:company_slug=[\w-]+&source_type=ats%2Ccompany"
    r"&sort=posted_at&order=desc&limit=100&offset=\d+"
    r"|q=[\w+.-]*&limit=50&offset=\d+(?:&countries=[a-z]{2})?(?:&posted_within_days=\d+)?)",
    re.ASCII,
)
_POSTINGS = re.compile(
    r"boards-api\.greenhouse\.io/v1/boards/[\w.-]+/jobs/\d+\?content=true"
    r"|(?:boards|job-boards)\.greenhouse\.io/(?:[\w.-]+/jobs/\d+"
    r"|embed/job_app\?(?:for=[\w.-]+&)?token=\d+)"
    r"|api\.lever\.co/v0/postings/[\w.-]+/[\w-]+"
    r"|api\.smartrecruiters\.com/v1/companies/[\w.-]+/postings/[\w-]+"
    r"|jobs\.(?:lever\.co|ashbyhq\.com|smartrecruiters\.com)/[\w.-]+/[\w.-]+"
    r"|(?:[\w-]+\.)+myworkdayjobs\.com/(?:[\w.-]+/)+job/[\w./~%-]+"
    r"|(?:[\w-]+\.)*icims\.com/jobs/\d+/(?:[\w.-]+/)?job(?:\?in_iframe=1)?"
    r"|(?:www\.)?adzuna\.com/details/\d+|www\.usajobs\.gov/job/\d+",
    re.ASCII,
)
_WORKDAY = re.compile(r"(?:[\w-]+\.)+myworkdayjobs\.com/wday/cxs/[\w-]+/[\w-]+/jobs", re.ASCII)


def _lifetime(request: httpx.Request) -> int:
    url = request.url
    if (url.scheme != "https" or url.userinfo or url.port or url.fragment
            or request.headers.get("host") != url.host):
        return 0
    target = str(url).removeprefix("https://")
    if request.method == "POST" and _WORKDAY.fullmatch(target) and request.content:
        body = json.loads(request.content)
        if (isinstance(body, dict) and type(body.get("offset")) is int
                and body == {"limit": 20, "offset": body["offset"],
                             "searchText": "", "appliedFacets": {}}):
            return _LIST
    if request.method != "GET" or request.content:
        return 0
    if _LISTS.fullmatch(target):
        return _LIST
    if (target.startswith("raw.githubusercontent.com/") and target.endswith("/sources.json")
            and re.fullmatch(r"[\w./-]+", target, re.ASCII)):
        return _CATALOG
    return _POSTING if _POSTINGS.fullmatch(target) else 0


def _open() -> sqlite3.Connection:
    directory = config.shared_dir()
    directory.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "public_pages.db")
    db.execute("CREATE TABLE IF NOT EXISTS pages (key TEXT PRIMARY KEY, at REAL, "
               "expires REAL, status INTEGER, landed TEXT, media TEXT, body BLOB)")
    return db


def _read(key: str, request: httpx.Request) -> httpx.Response | None:
    with closing(_open()) as db:
        row = db.execute("SELECT status, landed, media, body FROM pages "
                         "WHERE key=? AND expires>?", (key, time.time())).fetchone()
    if not row:
        return None
    status, landed, media, body = row
    if landed:
        request = httpx.Request(request.method, landed)
    return httpx.Response(status, request=request, headers={"content-type": media}, content=body)


def _save(key: str, request: httpx.Request, response: httpx.Response, ttl: int) -> None:
    for hop in [*response.history, response]:
        sent = hop.request
        if not _lifetime(sent) or {"authorization", "cookie", "proxy-authorization"} & set(
            sent.headers
        ):
            return
    if response.status_code != 200 or not response.content.strip():
        ttl = 30
    elif (request.url.host.startswith(("api.", "boards-api.")) or
          request.url.path.startswith(("/wday/cxs/", "/api/v1/")) or
          request.url.path.endswith("/sources.json")):
        try:
            if not isinstance(response.json(), (dict, list)):
                ttl = 30
        except ValueError:
            ttl = 30
    if len(response.content) > _MAX_BYTES // 8:  # one page must not push out all the others
        return
    landed = str(response.url) if request.url != response.url else ""
    now = time.time()
    with closing(_open()) as db, db:
        db.execute("INSERT OR REPLACE INTO pages VALUES(?,?,?,?,?,?,?)", (
            key, now, now + ttl, response.status_code, landed,
            response.headers.get("content-type", ""), response.content,
        ))
        db.execute("DELETE FROM pages WHERE expires<=?", (now,))
        db.execute("""
            DELETE FROM pages WHERE key IN (
                SELECT key FROM (
                    SELECT key, SUM(length(body) + length(landed) + length(media) + 128)
                    OVER (ORDER BY at DESC, rowid DESC) AS bytes FROM pages
                ) WHERE bytes > ?
            )
        """, (_MAX_BYTES,))


def _fetch(method: str, url: str, kwargs: dict[str, Any]) -> httpx.Response:
    allowed = {"timeout", "follow_redirects", "headers", "params", "json"}
    if (not config.is_server() or kwargs.keys() - allowed
            or (kwargs.get("headers") or {}) not in _HEADERS
            or not kwargs.get("follow_redirects") or str(httpx.URL(url)) != url
            or (kwargs.get("params") and "?" in url)):
        return polite_fetch.request(method, url, **kwargs)
    request = httpx.Request(method, url, headers=kwargs.get("headers"),
                            params=kwargs.get("params"), json=kwargs.get("json"))
    if not (ttl := _lifetime(request)):
        return polite_fetch.request(method, url, **kwargs)
    parts = [method, url, str(request.url), request.headers.multi_items()]
    key = hashlib.sha256(json.dumps(parts).encode() + request.content).hexdigest()
    with _LOCK:
        lock = _pending.setdefault(key, threading.Lock())
    with lock:
        with suppress(sqlite3.Error, OSError):
            if (hit := _read(key, request)) is not None:
                return hit
        response = polite_fetch.request(method, url, **kwargs)
        with suppress(sqlite3.Error, OSError):
            _save(key, request, response, ttl)
        return response


def get(url: str, **kwargs: Any) -> httpx.Response:
    return _fetch("GET", url, kwargs)


def post(url: str, **kwargs: Any) -> httpx.Response:
    return _fetch("POST", url, kwargs)
