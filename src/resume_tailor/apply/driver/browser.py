"""CDP connection to the user's host browser for JD fetch and form fill.

Every connection first goes through `browser_launch.ensure_browser`, which starts the
browser chosen in Apply settings when nothing answers on the debug port.

The legacy filler uses synchronous Playwright from a worker thread. The gated
verified engine and review actions use the async CDP connection below.

Chromium's DevTools HTTP endpoint rejects a ``Host`` header that is neither an IP
nor ``localhost``. From Docker, ``CHROME_CDP_URL`` is typically
``http://host.docker.internal:9222``, which fails that check — so we resolve
the hostname to an IP before probing or connecting.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlparse, urlunparse

import httpx

from resume_tailor import config

LAPTOP_ONLY = "Forms are filled in the laptop app."


@dataclass
class BrowserStatus:
    """Reachability of the configured host browser's CDP endpoint."""

    reachable: bool
    browser: str = ""
    user_agent: str = ""
    error: str = ""
    cdp_url: str = ""


#: Close reason the extension relay (`cdp_relay.py`) gives a connection asking for a tab
#: another task drives: the relay and the tab are fine, just in use.
RELAY_BUSY = "Relay busy: another task is using this tab"
TAB_GONE = "Tab was closed or DevTools opened"
UPLOAD_LOCK = threading.Lock()
#: One task at a time per relay tab, in this process (the relay enforces it across all).
_TAB_LEASES: dict[str, threading.Lock] = {}
_TAB_LEASES_GUARD = threading.Lock()


def _tab_lease(target_id: str) -> threading.Lock | None:
    """The lease on one relay tab; None outside extension mode or without a tab, where
    connections share nothing (a connection without a tab sees only tabs it opens)."""
    if not target_id or not extension_mode():
        return None
    with _TAB_LEASES_GUARD:
        return _TAB_LEASES.setdefault(target_id, threading.Lock())


@contextmanager
def relay_slot(target_id: str = "") -> Iterator[None]:
    """Foreground work on a relay tab waits for a bounded observation of it to finish."""
    lease = _tab_lease(target_id)
    if lease is not None and not lease.acquire(timeout=25):
        raise RuntimeError(RELAY_BUSY)
    try:
        yield
    finally:
        if lease is not None:
            lease.release()


@asynccontextmanager
async def async_relay_slot(*, background: bool = False, target_id: str = ""):
    """A monitor skips a busy tab; foreground work waits without blocking its loop."""
    lease = _tab_lease(target_id)
    if lease is not None:
        deadline = time.monotonic() + 25
        while not lease.acquire(blocking=False):
            if background or time.monotonic() >= deadline:
                raise RuntimeError(RELAY_BUSY)
            await asyncio.sleep(0.05)
    try:
        yield
    finally:
        if lease is not None:
            lease.release()


@asynccontextmanager
async def upload_slot():
    """Share the upload slot with synchronous fills without blocking the event loop."""
    while not UPLOAD_LOCK.acquire(blocking=False):
        await asyncio.sleep(0.05)
    try:
        yield
    finally:
        UPLOAD_LOCK.release()


def extension_mode() -> bool:
    """True when Fill and JD fetch drive tabs the extension opens, through the relay."""
    return os.environ.get("BROWSER_MODE", "cdp").lower() == "extension"


def _relay_endpoint(target_id: str = "", conn: str = "") -> str:
    """The relay URL for one connection: scoped to ``target_id`` (else to the tabs it
    opens), named ``conn`` so `_tab_gone` can ask about it afterwards."""
    endpoint = effective_cdp_url()
    if target_id:
        endpoint += f"/tab/{quote(target_id, safe='')}"
    return f"{endpoint}?conn={conn}" if conn else endpoint


def _relay_call(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """One CDP browser-level command to the relay on its own short connection.

    It holds no tab, so it never waits for (or blocks) a task working in one."""
    from websockets.sync.client import connect

    with connect(effective_cdp_url(), open_timeout=2, close_timeout=1) as connection:
        connection.send(json.dumps({"id": 1, "method": method, "params": params or {}}))
        reply = json.loads(connection.recv(timeout=5))
    if reply.get("error"):
        raise RuntimeError(reply["error"].get("message", "Relay rejected connection"))
    return reply["result"]


def _relay_busy(exc: BaseException) -> bool:
    if isinstance(exc, RuntimeError) and str(exc) == RELAY_BUSY:
        return True
    received = getattr(exc, "rcvd", None)
    return getattr(received, "reason", "") == RELAY_BUSY


def effective_cdp_url(cdp_url: str | None = None) -> str:
    """Return a CDP base URL Chrome will accept from this process.

    Resolves ``host.docker.internal`` (and similar gateway names) to an IP so
    the HTTP ``Host`` header is an address Chrome allows. Leaves ``localhost`` /
    literal IPs unchanged.
    """
    if extension_mode():
        endpoint = os.environ.get("EXTENSION_CDP_URL", "").strip()
        if not endpoint.startswith("ws://127.0.0.1:"):
            raise RuntimeError("Set EXTENSION_CDP_URL to the loopback relay WebSocket endpoint")
        return endpoint
    raw = (cdp_url or config.CHROME_CDP_URL).rstrip("/")
    parsed = urlparse(raw)
    host = parsed.hostname or ""
    if not host or host.lower() in {"localhost", "127.0.0.1", "::1"}:
        return raw
    # Already an IPv4/IPv6 literal — Chrome accepts these as Host.
    try:
        socket.inet_pton(socket.AF_INET, host)
        return raw
    except OSError:
        pass
    try:
        socket.inet_pton(socket.AF_INET6, host.strip("[]"))
        return raw
    except OSError:
        pass
    try:
        ip = socket.gethostbyname(host)
    except OSError:
        return raw
    netloc = ip
    if parsed.port:
        netloc = f"{ip}:{parsed.port}"
    return urlunparse(parsed._replace(netloc=netloc)).rstrip("/")


def browser_status() -> BrowserStatus:
    """Probe ``CHROME_CDP_URL/json/version`` with a short timeout."""
    if config.is_server():
        return BrowserStatus(reachable=False, error=LAPTOP_ONLY)
    if extension_mode():
        endpoint = os.environ.get("EXTENSION_CDP_URL", "")
        try:
            product = _relay_call("Browser.getVersion")["product"]
            return BrowserStatus(reachable=True, browser=product, cdp_url=endpoint)
        except Exception as exc:  # noqa: BLE001 - a stopped relay is normal
            if _relay_busy(exc):
                return BrowserStatus(
                    reachable=True, browser="Extension relay (in use)", cdp_url=endpoint
                )
            return BrowserStatus(reachable=False, error=str(exc), cdp_url=endpoint)
    configured = config.CHROME_CDP_URL.rstrip("/")
    cdp = effective_cdp_url(configured)
    try:
        # CDP HTTP is plain JSON on /json/version — not the Playwright WebSocket.
        resp = httpx.get(f"{cdp}/json/version", timeout=1.0)
        resp.raise_for_status()
        data = resp.json()
        return BrowserStatus(
            reachable=True,
            browser=str(data.get("Browser") or ""),
            user_agent=str(data.get("User-Agent") or ""),
            cdp_url=configured,
        )
    except Exception as exc:  # noqa: BLE001 - surface any connection failure cleanly
        return BrowserStatus(reachable=False, error=str(exc), cdp_url=configured)


def open_target_ids() -> set[str] | None:
    """Target ids of the browser's open tabs, or ``None`` when it is unreachable.

    ``/json/list`` ids are the same targetIds ``target_id`` records, so this tells
    whether a retained application tab still exists — one HTTP call, no Playwright,
    safe while a fill owns the browser. ``None`` means unknown, not "no tabs".
    """
    targets = open_targets()
    return None if targets is None else set(targets)


def open_targets() -> dict[str, str] | None:
    """Open tabs as ``{target id: url}``, or ``None`` when the browser is unreachable.

    In extension mode these are every tab the app opened through the relay (audit #39),
    whichever task holds them."""
    if config.is_server():
        return None
    if extension_mode():
        try:
            infos = _relay_call("Target.getTargets")["targetInfos"]
        except Exception:  # noqa: BLE001 - unknown (or busy) is safer than an empty list
            return None
        return {
            str(row["targetId"]): str(row.get("url") or "")
            for row in infos if row.get("type") == "page"
        }
    try:
        resp = httpx.get(f"{effective_cdp_url()}/json/list", timeout=1.0)
        resp.raise_for_status()
        targets = resp.json()
    except Exception:  # noqa: BLE001 - unreachable browser is an expected state
        return None
    if not isinstance(targets, list):
        return None
    return {
        str(target["id"]): str(target.get("url") or "") for target in targets
        if isinstance(target, dict) and target.get("type") == "page" and target.get("id")
    }


def close_target(target_id: str) -> bool:
    """Close one tab by target id; False when it was not closed (never raises).

    Retained application tabs pile up otherwise: each holds a full ATS page in memory,
    and a batch of handed-over Workday tabs ran the fill browser past 8 GB (2026-10).
    In extension mode the relay closes only a tab the app opened."""
    if config.is_server() or not target_id:
        return False
    if extension_mode():
        try:
            return _relay_call("Target.closeTarget", {"targetId": target_id}).get("success") is True
        except Exception:  # noqa: BLE001 - a stopped relay is an expected state
            return False
    try:
        resp = httpx.get(f"{effective_cdp_url()}/json/close/{target_id}", timeout=2.0)
    except Exception:  # noqa: BLE001 - unreachable browser is an expected state
        return False
    return resp.status_code == 200


def _tab_gone(conn: str) -> bool:
    """After an error in relay mode: did connection ``conn`` lose its tab?

    The relay remembers a connection whose tab closed (or opened DevTools) under it and
    answers on a connection of its own, so the probe works while the task is still
    connected. A relay that no longer answers (the extension left) reads as gone too.
    """
    if not extension_mode():
        return False
    try:
        return bool(_relay_call("Relay.tabGone", {"conn": conn}).get("gone"))
    except Exception:  # noqa: BLE001 - unreachable: the tab is gone with it
        return True


def _ensure() -> BrowserStatus:
    """Probe the browser, starting the chosen one first when the app may (`browser_launch`)."""
    from resume_tailor.apply.driver import browser_launch

    return browser_launch.ensure_browser()


def _require_browser(status: BrowserStatus) -> None:
    """Raise a clear ``RuntimeError`` when the browser is still unreachable."""
    if status.reachable:
        return
    if extension_mode():
        raise RuntimeError(
            f"Extension relay unavailable at {status.cdp_url}: {status.error}. "
            "Start the relay and choose Connect Fill relay in the extension."
        )
    raise RuntimeError(
        f"Browser CDP unreachable at {status.cdp_url}: {status.error}. "
        "Start a Chromium browser on the host with --remote-debugging-port=9222 "
        "and a dedicated --user-data-dir (see README Automation)."
    )


@contextmanager
def cdp_browser(target_id: str = "") -> Iterator[Any]:
    """A browser connection. In extension mode it sees the one existing tab
    ``target_id`` (holding its lease) beside any tab it opens; CDP mode sees every tab."""
    with relay_slot(target_id), _cdp_browser(target_id) as connected:
        yield connected


@contextmanager
def _cdp_browser(target_id: str = "") -> Iterator[Any]:
    """Connect to the host browser over CDP; yield a Playwright ``Browser``.

    Each caller owns a separate sync Playwright connection in its own thread. Browser
    objects cannot be shared across worker threads. Raises ``RuntimeError`` with a clear
    message when the endpoint is unreachable.
    """
    _require_browser(_ensure())
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "playwright is not installed. pip install playwright "
            "(Chromium download is not required for CDP)."
        ) from exc

    # sync_playwright must not run on a thread that already has an asyncio loop.
    conn = uuid.uuid4().hex
    connect_url = (
        _relay_endpoint(target_id, conn) if extension_mode()
        else effective_cdp_url(config.CHROME_CDP_URL)
    )
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(connect_url)
        try:
            yield browser
        except Exception as exc:
            if _tab_gone(conn):
                raise RuntimeError(TAB_GONE) from exc
            raise
        finally:
            browser.close()


def cdp_http_origin() -> str:
    """Return the HTTP origin used for ``/json/version`` probes."""
    parsed = urlparse(effective_cdp_url())
    return f"{parsed.scheme}://{parsed.netloc}"


def target_id(context: Any, page: Any) -> str:
    """Read a stable CDP target id for a page without changing browser focus."""
    session = context.new_cdp_session(page)
    try:
        info = session.send("Target.getTargetInfo")
        return str(info.get("targetInfo", {}).get("targetId") or "")
    finally:
        session.detach()


def find_target(context: Any, expected_id: str) -> Any | None:
    """Return the existing tab; URLs are insufficient because postings can repeat."""
    if not expected_id:
        return None
    for page in context.pages:
        if page.is_closed():
            continue
        try:
            if target_id(context, page) == expected_id:
                return page
        except Exception:  # noqa: BLE001
            continue
    return None


def focus_target(expected_id: str) -> str:
    """Focus a recorded application tab and return its current URL."""
    with cdp_browser(expected_id) as connected:
        for context in connected.contexts:
            page = find_target(context, expected_id)
            if page is not None:
                page.bring_to_front()
                return str(page.url)
    raise RuntimeError("The review tab is closed. Continue fill reopens the posting.")


@asynccontextmanager
async def async_cdp_browser(*, background: bool = False, target_id: str = ""):
    """Async twin of `cdp_browser`; ``background`` skips a tab another task holds."""
    async with (
        async_relay_slot(background=background, target_id=target_id),
        _async_cdp_browser(target_id) as connected,
    ):
        yield connected


@asynccontextmanager
async def _async_cdp_browser(target_id: str = ""):
    """Async CDP connection for the deadline-bounded verified Apply engine."""
    _require_browser(await asyncio.to_thread(_ensure))
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise RuntimeError("playwright is not installed") from exc
    conn = uuid.uuid4().hex
    url = _relay_endpoint(target_id, conn) if extension_mode() else effective_cdp_url()
    async with async_playwright() as playwright:
        connected = await playwright.chromium.connect_over_cdp(url)
        try:
            yield connected
        except Exception as exc:
            if await asyncio.to_thread(_tab_gone, conn):
                raise RuntimeError(TAB_GONE) from exc
            raise
        finally:
            await connected.close()


async def async_target_id(context: Any, page: Any) -> str:
    """Read a stable CDP target id without bringing its tab forward."""
    session = await context.new_cdp_session(page)
    try:
        info = await session.send("Target.getTargetInfo")
        return str(info.get("targetInfo", {}).get("targetId") or "")
    finally:
        await session.detach()


async def async_find_target(context: Any, expected_id: str) -> Any | None:
    """Reconnect to an existing tab by target id, never by a repeated URL."""
    if not expected_id:
        return None
    for page in context.pages:
        if page.is_closed():
            continue
        try:
            if await async_target_id(context, page) == expected_id:
                return page
        except Exception:  # noqa: BLE001
            continue
    return None


async def open_background_page(connected: Any, context: Any, *, timeout: float = 10) -> tuple[Any, str]:
    """Create a CDP tab without deliberately activating it over a review tab."""
    session = await connected.new_browser_cdp_session()
    try:
        created = await session.send("Target.createTarget", {"url": "about:blank", "background": True})
        expected_id = str(created.get("targetId") or "")
    finally:
        await session.detach()
    if not expected_id:
        raise RuntimeError("Browser did not return a target id for the new tab")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        page = await async_find_target(context, expected_id)
        if page is not None:
            return page, expected_id
        await asyncio.sleep(0.1)
    raise TimeoutError("New background application tab did not appear")
