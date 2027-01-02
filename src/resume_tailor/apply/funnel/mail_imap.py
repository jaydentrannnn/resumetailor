"""Job email read straight from the student's mailbox over IMAP, read-only. No LLM.

Beside the Claude Desktop path (`mail_inbox`, fed by the MCP server), for mailboxes that
connector cannot reach. The reader never changes the mailbox: every folder is opened
with EXAMINE (read-only) and every fetch is a ``BODY.PEEK``, so nothing is marked read;
`_Box` exposes no command that flags, moves, copies or deletes. Login is over TLS only
(implicit on 993, STARTTLS on 143), never plain text.

Only job mail is read past its headers. Headers since a date are fetched for every
folder except sent, drafts and trash; a message gets its body fetched only when its
sender is an application or hiring system (`mail_signals.ATS_DOMAINS`, `HIRING_HOSTS`),
it names a company the student applied to, or its subject reads like hiring mail.
Bodies are reduced to guarded plain text (`posting_guard`), capped like a Claude
Desktop post, and handed to `mail_inbox.ingest`; nothing raw is kept.

That filter can miss hiring mail, so `list_headers` lists every message (sender, subject,
date) and `read_one` opens one, for the student's agent to look over; neither saves
anything. Senders the student blocked (`blocked`) are left out of all three.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import email
import email.policy
import imaplib
import json
import logging
import re
import socket
import ssl
import threading
from collections.abc import Iterable, Iterator
from datetime import date
from email.message import EmailMessage

from pydantic import BaseModel, Field

from resume_tailor import config
from resume_tailor.apply.discovery import fetch_jd, identity
from resume_tailor.infra import polite_fetch
from resume_tailor.pipeline import posting_guard

from . import mail_inbox, mail_signals

_log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 30
#: Bytes of a job email fetched: its text comes first, attachments are cut off.
BODY_BYTES = 300_000
#: Most bodies one check fetches.
MAX_BODIES = 2000
#: Characters of text `read_one` returns.
READ_CHARS = 8000
#: A plain-text part shorter than this may only say "view this email as HTML".
_STUB_CHARS = 200
_BATCH = 200
_STARTTLS_PORT = 143
#: On a server, the longest one connection may keep the others waiting.
_MAX_SECONDS = 30 * 60
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_HEADERS = "(RFC822.SIZE BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)])"
_BODY = f"(BODY.PEEK[]<0.{BODY_BYTES}>)"
#: Folders of the student's own or deleted mail, and duplicates of other folders.
_SKIP_FLAGS = frozenset({"\\sent", "\\drafts", "\\trash", "\\noselect", "\\flagged",
                         "\\important", "\\nonexistent"})
_SKIP_NAMES = re.compile(r"(?:^|/|\.)(?:sent|drafts?|trash|deleted|bin|outbox)\b", re.I)
_LIST_LINE = re.compile(rb'\((?P<flags>[^)]*)\) (?:"[^"]*"|NIL) (?P<name>.+)$')
_UID = re.compile(rb"\bUID (\d+)")
_JOB_SUBJECT = re.compile(
    r"\b(?:application|applying|applied|candidacy|candidate|interview|assessment|offer|"
    r"recruit\w*|hiring|position|talent|phone screen|thanks? (?:you )?for your interest)\b",
    re.I,
)


#: A blocked company's own hiring mail still gets through: "careers@", "Acme Recruiting".
_CAREERS = re.compile(
    r"career|recruit|talent|hiring|university|campus|staffing|workday|human resources|"
    r"(?<![a-z])(?:jobs?|hr)(?![a-z])", re.I)


class MailAccount(BaseModel):
    host: str = Field(min_length=1, max_length=255, pattern=r"^[A-Za-z0-9.-]+$")
    port: int = Field(default=993, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=320)


class MailError(RuntimeError):
    """A check that could not read the mailbox; the message is for the student."""


class MailAuthError(MailError):
    pass


class MailConnectError(MailError):
    pass


class MailNotFound(MailError):
    pass


class HeaderMail(BaseModel):
    """One message as `list_headers` shows it."""

    id: str
    message_id: str = ""
    sender: str = ""
    subject: str = ""
    received_on: str | None = None
    folder: str = ""
    #: The automatic check reads this one too (`wanted`).
    picked_up: bool = False


class HeaderList(BaseModel):
    #: Newest first.
    messages: list[HeaderMail] = Field(default_factory=list)
    #: Messages found before ``limit`` cut the list.
    total: int = 0
    #: Messages left out because the student blocked their sender.
    blocked: int = 0


class OpenedMail(HeaderMail):
    date: str = ""
    body: str = ""


def _public_socket(host: str, port: int, timeout: float | None) -> socket.socket:
    """Connect to the address that was checked, so the name cannot change in between."""
    try:
        address = polite_fetch.public_addresses(host, port)[0]
    except polite_fetch.FetchError as exc:
        raise OSError(str(exc)) from exc
    return socket.create_connection((address, port), timeout)


class _Limited:
    """Hangs up after `_MAX_SECONDS`, also in the middle of an answer: a mail server that
    sends one byte now and then never reaches the timeout of a single read."""

    def open(self, *args, **kwargs) -> None:
        super().open(*args, **kwargs)
        # A second handle of the same connection, since STARTTLS replaces the first.
        sock = self.sock
        self._line = socket.fromfd(sock.fileno(), sock.family, sock.type)
        self._limit = threading.Timer(_MAX_SECONDS, self._hang_up)
        self._limit.daemon = True
        self._limit.start()

    def _hang_up(self) -> None:
        with contextlib.suppress(OSError):  # It ended at this very moment.
            self._line.shutdown(socket.SHUT_RDWR)

    def shutdown(self) -> None:
        self._limit.cancel()
        self._line.close()
        super().shutdown()


class _PublicImap(_Limited, imaplib.IMAP4):
    """For a server: people type the mail server's name, and it must not be one inside the
    server's own network."""

    def _create_socket(self, timeout: float | None) -> socket.socket:
        return _public_socket(self.host, self.port, timeout)


class _PublicImapTls(_Limited, imaplib.IMAP4_SSL):
    def _create_socket(self, timeout: float | None) -> socket.socket:
        return self.ssl_context.wrap_socket(
            _public_socket(self.host, self.port, timeout), server_hostname=self.host
        )


class _Box:
    """The only IMAP calls the reader makes: none of them can change the mailbox."""

    def __init__(self, account: MailAccount) -> None:
        context = ssl.create_default_context()
        server = config.is_server()
        if account.port == _STARTTLS_PORT:
            plain = _PublicImap if server else imaplib.IMAP4
            self._imap = plain(account.host, account.port, timeout=TIMEOUT_SECONDS)
            try:
                self._imap.starttls(ssl_context=context)
            except (imaplib.IMAP4.error, OSError):
                self.logout()
                raise
        else:
            tls = _PublicImapTls if server else imaplib.IMAP4_SSL
            self._imap = tls(account.host, account.port, ssl_context=context,
                             timeout=TIMEOUT_SECONDS)

    def login(self, username: str, password: str) -> None:
        self._imap.login(username, password)

    def folders(self) -> list[bytes]:
        status, lines = self._imap.list()
        return [line for line in lines or [] if line] if status == "OK" else []

    def examine(self, name: bytes) -> bytes:
        """Open ``name`` read-only; returns its UIDVALIDITY (b"" when not given)."""
        status, _ = self._imap.select(_quote(name), readonly=True)
        if status != "OK":
            return b""
        _, value = self._imap.response("UIDVALIDITY")
        return (value or [b""])[0] or b""

    def search_since(self, since: date, before: date | None = None) -> list[bytes]:
        terms = ["SINCE", _imap_day(since)]
        if before is not None:
            terms += ["BEFORE", _imap_day(before)]
        status, data = self._imap.uid("SEARCH", None, *terms)
        return (data[0] or b"").split() if status == "OK" and data else []

    def fetch(self, uids: list[bytes], spec: str) -> list[tuple[bytes, bytes]]:
        """``(uid, bytes)`` per message; ``spec`` is always a ``BODY.PEEK`` read."""
        if "BODY.PEEK" not in spec:
            raise ValueError("Only BODY.PEEK reads are allowed")
        status, data = self._imap.uid("FETCH", b",".join(uids).decode(), spec)
        if status != "OK":
            return []
        return [(uid.group(1), item[1]) for item in data or []
                if isinstance(item, tuple) and (uid := _UID.search(item[0]))]

    def logout(self) -> None:
        try:
            self._imap.logout()
        except (imaplib.IMAP4.error, OSError):  # Already gone: close this end.
            with contextlib.suppress(OSError):
                self._imap.shutdown()


def _imap_day(day: date) -> str:
    return f"{day.day:02d}-{_MONTHS[day.month - 1]}-{day.year}"


def _quote(name: bytes) -> str:
    text = name.decode("ascii", "replace")
    if text.startswith('"') and text.endswith('"'):
        return text
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def readable_folders(lines: Iterable[bytes | tuple]) -> list[bytes]:
    """Folder names from LIST lines, minus sent, drafts, trash and duplicates."""
    names = []
    for line in lines:
        # A name sent as a literal arrives as (b'(\\Flags) "/" {5}', b'Inbox').
        head, literal = (line[0], line[1]) if isinstance(line, tuple) else (line, None)
        if not (found := _LIST_LINE.match(head)):
            continue
        name = literal if literal is not None else found.group("name").strip()
        flags = {f.lower() for f in found.group("flags").decode("ascii", "replace").split()}
        plain = name.strip(b'"').decode("ascii", "replace")
        if flags & _SKIP_FLAGS or _SKIP_NAMES.search(plain):
            continue
        names.append(name)
    return names


def company_terms(companies: Iterable[str]) -> list[list[str]]:
    """Each company's name as words, for `wanted` (common words like "Inc" dropped)."""
    terms = []
    for company in companies:
        words = mail_signals._words(identity.normalize_company(company))
        if any(w not in mail_signals._STOP for w in words):
            terms.append(words)
    return terms


def wanted(sender: str, subject: str, companies: list[list[str]]) -> bool:
    """Whether a message's headers look like hiring mail worth reading the body of."""
    name, address = mail_signals.sender_parts(sender)
    domain = address.rpartition("@")[2].lower()
    if mail_signals.hiring_sender(domain) or _JOB_SUBJECT.search(subject):
        return True
    words = mail_signals._words(f"{name}\n{subject}")
    squashed = domain.replace("-", "")
    for company in companies:
        if mail_signals._phrase_in(company, words):
            return True
        first = next(w for w in company if w not in mail_signals._STOP)
        if len(first) >= 4 and first in squashed:
            return True
    return False


def blocked(sender: str, senders: Iterable[str]) -> bool:
    """Whether the student blocked ``sender``: an address, or a domain with its
    subdomains. Mail from a blocked domain's careers team still gets through, since the
    student may have applied there; block that address itself to stop it."""
    name, address = mail_signals.sender_parts(sender)
    address = address.lower()
    local, _, domain = address.rpartition("@")
    hit = False
    for entry in senders:
        if "@" in entry:
            if address == entry:
                return True
        elif domain == entry or domain.endswith("." + entry):
            hit = True
    if not hit:
        return False
    host = domain.split(".", 1)[0] if domain.count(".") > 1 else ""
    return _CAREERS.search(f"{name} {local} {host}") is None


def _text(message: EmailMessage) -> str:
    """The email's text, as guarded plain text (HTML reduced like a posting).

    Some hiring systems send a plain-text part that is blank, or only says to view the
    HTML one, so a short plain part gives way to a longer HTML part.
    """
    plain = _part_text(message, "plain").strip()
    if len(plain) >= _STUB_CHARS:
        return plain
    html = _part_text(message, "html").strip()
    return html if len(html) > len(plain) else plain


def _part_text(message: EmailMessage, kind: str) -> str:
    try:
        part = message.get_body(preferencelist=(kind,))
        content = part.get_content() if part is not None else ""
    except (LookupError, ValueError, AttributeError, UnicodeError):
        return ""
    if part is not None and part.get_content_type() == "text/html":
        with fetch_jd.collect_hidden() as hidden:
            content = fetch_jd.extract_fragment_text(content)
        text, _ = posting_guard.guard(content, hidden=hidden)
    else:
        text, _ = posting_guard.guard(str(content))
    return text


def _headers(raw: bytes) -> EmailMessage:
    return email.message_from_bytes(raw, policy=email.policy.default)


def _header(message: EmailMessage, name: str) -> str:
    try:
        return " ".join(str(message.get(name, "") or "").split())
    except (ValueError, IndexError):  # A malformed header the parser could not decode.
        return ""


def _incoming(key: str, headers: EmailMessage, raw_body: bytes) -> mail_inbox.IncomingMail:
    body = _text(email.message_from_bytes(raw_body, policy=email.policy.default))
    return mail_inbox.IncomingMail(
        message_id=key[:300], sender=_header(headers, "From")[:300],
        subject=_header(headers, "Subject")[:500], date=_header(headers, "Date")[:100],
        body=body[:4000],
    )


def _batches(items: list[bytes]) -> Iterator[list[bytes]]:
    for start in range(0, len(items), _BATCH):
        yield items[start:start + _BATCH]


def _folder_name(folder: bytes) -> str:
    return folder.strip(b'"').decode("ascii", "replace")


def _key(headers: EmailMessage, folder: bytes, validity: bytes, uid: bytes) -> str:
    """The Message-ID, else the message's place in the mailbox."""
    return _header(headers, "Message-ID") or (
        f"imap:{_folder_name(folder)}:{validity.decode()}:{uid.decode()}")


def _open(account: MailAccount, password: str) -> _Box:
    try:
        box = _Box(account)
    except imaplib.IMAP4.error as exc:  # Something answered, but not an IMAP server.
        pop = " Port 995 is for POP3." if account.port == 995 else ""
        raise MailConnectError(
            f"{account.host} answered on port {account.port}, but not as an IMAP server.{pop} "
            "IMAP over TLS uses port 993."
        ) from exc
    except OSError as exc:  # ssl.SSLError included.
        raise MailConnectError(
            f"Could not reach {account.host} on port {account.port}. Check the server name "
            "and port (993 for IMAP over TLS)."
        ) from exc
    try:
        box.login(account.username, password)
    except imaplib.IMAP4.error as exc:
        box.logout()
        raise MailAuthError("The mail server refused that username or password.") from exc
    except OSError as exc:
        box.logout()
        raise MailConnectError(f"The connection to {account.host} dropped.") from exc
    return box


def test(account: MailAccount, password: str) -> int:
    """Log in and count the readable folders. Raises `MailError`."""
    box = _open(account, password)
    try:
        return len(readable_folders(box.folders()))
    except (OSError, imaplib.IMAP4.error) as exc:
        raise MailConnectError(f"The connection to {account.host} dropped.") from exc
    finally:
        box.logout()


def fetch(
    account: MailAccount, password: str, *, since: date, companies: Iterable[str] = (),
    block: Iterable[str] = (),
) -> list[mail_inbox.IncomingMail]:
    """Hiring mail received since ``since`` in every readable folder, oldest first,
    without the senders in ``block``.

    Raises:
        MailAuthError: The server refused the login.
        MailConnectError: The server could not be reached, or the connection dropped.
    """
    terms, block = company_terms(companies), list(block)
    box = _open(account, password)
    found: dict[str, tuple[str, mail_inbox.IncomingMail]] = {}
    bodies = 0
    try:
        for folder in readable_folders(box.folders()):
            validity = box.examine(folder)
            uids = box.search_since(since)
            keep: dict[bytes, tuple[str, EmailMessage]] = {}
            for batch in _batches(uids):
                for uid, raw in box.fetch(batch, _HEADERS):
                    headers = _headers(raw)
                    key, sender = _key(headers, folder, validity, uid), _header(headers, "From")
                    if (key in found or blocked(sender, block)
                            or not wanted(sender, _header(headers, "Subject"), terms)):
                        continue
                    keep[uid] = (key, headers)
            for batch in _batches(list(keep)[: max(0, MAX_BODIES - bodies)]):
                for uid, raw in box.fetch(batch, _BODY):
                    key, headers = keep[uid]
                    mail = _incoming(key, headers, raw)
                    found[key] = (mail_signals.received_on(mail.date) or "", mail)
                    bodies += 1
    except (OSError, imaplib.IMAP4.error) as exc:
        raise MailConnectError(f"The connection to {account.host} dropped.") from exc
    finally:
        box.logout()
    _log.info("mail check read %d job emails", len(found))
    return [mail for _, mail in sorted(found.values(), key=lambda item: item[0])]


def _listed_id(folder: bytes, validity: bytes, uid: bytes) -> str:
    """Where a message is, as one opaque URL-safe id (`_place` reads it back)."""
    place = json.dumps([folder.decode("latin-1"), validity.decode("latin-1"), uid.decode()])
    return base64.urlsafe_b64encode(place.encode()).decode().rstrip("=")


def _place(listed_id: str) -> tuple[bytes, bytes, bytes]:
    try:
        raw = base64.urlsafe_b64decode(listed_id + "=" * (-len(listed_id) % 4))
        folder, validity, uid = json.loads(raw)
        if not uid.isascii() or not uid.isdigit():
            raise ValueError(uid)
        return folder.encode("latin-1"), validity.encode("latin-1"), uid.encode()
    except (binascii.Error, ValueError, TypeError, AttributeError) as exc:
        raise MailNotFound("That is not an email id from the mailbox list.") from exc


def _listed(headers: EmailMessage, folder: bytes, validity: bytes, uid: bytes,
            terms: list[list[str]]) -> HeaderMail:
    sender = posting_guard.guard(_header(headers, "From"))[0][:300]
    subject = posting_guard.guard(_header(headers, "Subject"))[0][:500]
    return HeaderMail(
        id=_listed_id(folder, validity, uid),
        message_id=_key(headers, folder, validity, uid)[:300], sender=sender,
        subject=subject, received_on=mail_signals.received_on(_header(headers, "Date")),
        folder=_folder_name(folder), picked_up=wanted(sender, subject, terms),
    )


def list_headers(
    account: MailAccount, password: str, *, since: date, before: date | None = None,
    q: str = "", companies: Iterable[str] = (), block: Iterable[str] = (), limit: int = 100,
) -> HeaderList:
    """Every message received from ``since`` up to ``before``, newest first, by its
    headers only: also the ones `fetch` passes over. ``q`` matches sender or subject.

    Raises:
        MailError: The mailbox could not be read.
    """
    terms, block, q = company_terms(companies), list(block), q.strip().casefold()
    found: dict[str, HeaderMail] = {}
    hidden: set[str] = set()
    box = _open(account, password)
    try:
        for folder in readable_folders(box.folders()):
            validity = box.examine(folder)
            for batch in _batches(box.search_since(since, before)):
                for uid, raw in box.fetch(batch, _HEADERS):
                    mail = _listed(_headers(raw), folder, validity, uid, terms)
                    if blocked(mail.sender, block):
                        hidden.add(mail.message_id)
                    elif q in f"{mail.sender}\n{mail.subject}".casefold():
                        found.setdefault(mail.message_id, mail)
    except (OSError, imaplib.IMAP4.error) as exc:
        raise MailConnectError(f"The connection to {account.host} dropped.") from exc
    finally:
        box.logout()
    ordered = sorted(found.values(), key=lambda m: m.received_on or "", reverse=True)
    return HeaderList(messages=ordered[:limit], total=len(ordered), blocked=len(hidden))


def read_one(account: MailAccount, password: str, listed_id: str, *,
             companies: Iterable[str] = (), block: Iterable[str] = ()) -> OpenedMail:
    """One message from `list_headers`, with its guarded text. Not marked read, not saved.

    Raises:
        MailNotFound: It moved or was deleted, or its sender is blocked.
        MailError: The mailbox could not be read.
    """
    folder, validity, uid = _place(listed_id)
    gone = MailNotFound("That email is no longer there. List the mailbox again.")
    box = _open(account, password)
    try:
        if folder not in readable_folders(box.folders()) or box.examine(folder) != validity:
            raise gone
        head = box.fetch([uid], _HEADERS)
        if not head:
            raise gone
        headers = _headers(head[0][1])
        if blocked(_header(headers, "From"), block):
            raise MailNotFound("The student blocked that sender.")
        full = box.fetch([uid], _BODY)
    except (OSError, imaplib.IMAP4.error) as exc:
        raise MailConnectError(f"The connection to {account.host} dropped.") from exc
    finally:
        box.logout()
    if not full:
        raise gone
    listed = _listed(headers, folder, validity, uid, company_terms(companies))
    return OpenedMail(**listed.model_dump(), date=_header(headers, "Date")[:100],
                      body=_text(_headers(full[0][1]))[:READ_CHARS])
