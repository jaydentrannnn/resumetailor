"""When to start the nightly Apply pass (`daily.run_daily`) on its own.

The server wakes every `TICK_SECONDS` and calls `tick()`. A run is due once per local
day, at or after ``ApplySettings.schedule_time``. The old check fired only when a wake
landed inside the scheduled minute exactly, so drift or a busy minute skipped a whole
day, and a machine that was asleep or off at 02:00 never ran at all.

- **Catch-up.** A run that is due but hasn't happened today starts on the next tick,
  including the first tick after startup, however late. The nightly pass finds and
  tailors but never fills or submits, so starting it mid-day is harmless, and the
  automation pause (which guards submits) does not hold it back.
- **Persistence.** The last run date is stored per profile in
  ``<DATA_DIR>/apply_scheduler.json``, so a restart the same day does not run twice.
- **Cut short.** A run the app stopped under is tried once more that day, at the next
  start. `finished` marks its end; a run that ended in an error counts as ended. Postings
  the first try reached are known by then, so the second only takes the rest.

Only the active profile is scheduled: running another profile's pass means rebinding
the process-wide config paths under the user (see CLAUDE.md, single process), which
waits for the per-request workspace context planned for the hosted version.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from time import monotonic
from typing import Any, Literal

from resume_tailor import accounts, config
from resume_tailor.accounts import permissions, store
from resume_tailor.link import settings as link_settings

TICK_SECONDS = 30.0
STATE_FILENAME = "apply_scheduler.json"

Decision = Literal["run", "wait", "done", "invalid"]

_STATE_LOCK = threading.Lock()
_TURN = threading.Lock()
wake = threading.Event()
TURN_SECONDS = 2 * 60 * 60
#: How soon a running turn notices that its person was paused or removed.
LOOK_SECONDS = 2.0


#: The nightly pass starts at most this often a day, the first try included.
MAX_ATTEMPTS = 2
#: This process. A run some other process started and never finished was cut short.
_PROCESS = uuid.uuid4().hex


def parse_schedule_time(value: str) -> time | None:
    """``"HH:MM"`` as a `time`, or None when it is not a valid 24-hour time."""
    try:
        hour_str, minute_str = value.strip().split(":", 1)
        return time(int(hour_str), int(minute_str))
    except (ValueError, AttributeError):
        return None


def decide(now: datetime, schedule_time: str, last_run_date: date | None) -> Decision:
    """What the scheduler should do at local wall-clock ``now``.

    DST needs no special case: ``due`` is today's wall-clock time and the comparison
    is on dates, so a 23- or 25-hour day still runs exactly once.
    """
    at = parse_schedule_time(schedule_time)
    if at is None:
        return "invalid"
    today = now.date()
    if last_run_date is not None and last_run_date >= today:
        return "done"
    due = datetime.combine(today, at)
    if now < due:
        return "wait"
    return "run"


def next_due(now: datetime, schedule_time: str, last_run_date: date | None) -> datetime | None:
    """The next wall-clock time a run can start, for display."""
    at = parse_schedule_time(schedule_time)
    if at is None:
        return None
    today_due = datetime.combine(now.date(), at)
    if decide(now, schedule_time, last_run_date) in {"wait", "run"}:
        return today_due
    return today_due + timedelta(days=1)


def _state_path() -> Path:
    return config.DATA_DIR / STATE_FILENAME


def load_state() -> dict[str, Any]:
    """The active profile's scheduler record; empty when it never ran."""
    path = _state_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _save_state(**fields: Any) -> None:
    with _STATE_LOCK:
        state = load_state()
        state.update(fields)
        path = _state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)


def _parse_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _allowed() -> bool:
    access = permissions.current()
    return access is None or (access.job_search and access.nightly)


def turns() -> list[str]:
    """Finish an interrupted turn, then serve whoever last started longest ago."""
    waiting = []

    def collect() -> None:
        state = load_state()
        waiting.append((not _cut_short(state, date.today()), state.get("last_started_at") or "",
                        config.current_person()))

    accounts.each_person(collect, "read nightly schedule")
    return [item[2] for item in sorted(waiting, key=lambda item: item[:2])]


def _launch(start: Callable[[], None], **fields: Any) -> bool:
    """Reserve the server before recording a start, including a concurrent Run now."""
    server = config.is_server()
    if server and not _TURN.acquire(blocking=False):
        return False
    try:
        _save_state(**fields)
        start()
    except Exception as exc:
        if server:
            try:
                _save_state(last_error=str(exc), running_in=None)
            finally:
                _TURN.release()
        raise
    return True


def status(*, enabled: bool, schedule_time: str, now: datetime | None = None) -> dict[str, Any]:
    """Scheduler facts for the Apply page: last run, next run, error."""
    now = now or datetime.now()
    state = load_state()
    last_run = _parse_date(state.get("last_run_date"))
    enabled = enabled and _allowed()
    upcoming = next_due(now, schedule_time, last_run) if enabled else None
    return {
        "enabled": enabled,
        "schedule_time": schedule_time,
        "last_run_date": last_run.isoformat() if last_run else None,
        "last_started_at": state.get("last_started_at"),
        "next_run_at": upcoming.isoformat(timespec="minutes") if upcoming else None,
        "last_error": state.get("last_error"),
    }


def run_now(
    *,
    schedule_time: str,
    busy: Callable[[], bool],
    start: Callable[[], None],
    now: Callable[[], datetime] = datetime.now,
) -> bool:
    """The Apply page's "Run now": start the nightly pass immediately.

    Counts as today's scheduled run only when today's time has already passed, so a
    midday manual run never cancels tonight's. Returns False when another Apply
    workflow is busy (nothing is started).
    """
    permissions.check("job_search")
    if busy():
        return False
    current = now()
    fields: dict[str, Any] = {
        "last_started_at": current.isoformat(timespec="seconds"),
        "last_error": None,
    }
    due = parse_schedule_time(schedule_time)
    if due is not None and current.time() >= due:
        fields |= {
            "last_run_date": current.date().isoformat(), "attempts": 1,
            "first_try_at": _utc_now(), "running_in": _PROCESS,
        }
    return _launch(start, **fields)


def finished() -> None:
    """The started run ended, well or badly: it is not tried again today."""
    _save_state(running_in=None, last_finished_at=datetime.now().isoformat(timespec="seconds"))


def _paused(person: str) -> bool:
    try:
        found = store.get(person)
    except sqlite3.Error:  # a busy account list; asked again in a moment
        return False
    return found is None or not found.active


def _why_stop(worker: threading.Thread, person: str) -> str | None:
    """Wait for ``worker``. The reason it must stop, or None when it ended by itself."""
    until = monotonic() + TURN_SECONDS
    while True:
        worker.join(max(0.0, min(LOOK_SECONDS, until - monotonic())))
        if not worker.is_alive():
            return None
        if _paused(person):
            return "The account was paused, so the nightly search was asked to stop."
        if monotonic() >= until:
            return "Nightly search exceeded its two-hour limit and was asked to stop."


def supervise(run: Callable[..., Any], stop: threading.Event) -> None:
    """Only the supervisor settles a turn. A late worker cannot erase a timeout."""
    person = config.current_person()
    cancel = threading.Event()
    error = None

    def work() -> None:
        nonlocal error
        try:
            result = run(first_try_at=first_try_at(), should_cancel=cancel.is_set)
            if result and result.errors:
                error = result.errors[0]
        except Exception as exc:  # noqa: BLE001 - this person's error, visible in daily-status
            error = str(exc) or type(exc).__name__

    try:
        worker = threading.Thread(target=config.carry_person(work), daemon=True,
                                  name="nightly-search")
        worker.start()
        reason = _why_stop(worker, person) or error
        # Written before the run is asked to stop: removing someone deletes their folder as
        # soon as their run has ended.
        if not stop.is_set() and store.get(person) is not None:
            if reason:
                _save_state(last_error=reason)
            finished()
    finally:
        cancel.set()
        _TURN.release()
        wake.set()


def first_try_at() -> str | None:
    """When the run started last is a second try: the UTC time the first one started."""
    state = load_state()
    return state.get("first_try_at") if state.get("attempts", 0) > 1 else None


def _utc_now() -> str:
    """The format of `store_models.Application.discovered_at`, so the two compare."""
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _cut_short(state: dict[str, Any], today: date) -> bool:
    return (
        _parse_date(state.get("last_run_date")) == today
        and state.get("running_in") not in (None, _PROCESS)
        and state.get("attempts", 0) < MAX_ATTEMPTS
    )


def tick(
    *,
    enabled: bool,
    schedule_time: str,
    busy: Callable[[], bool],
    start: Callable[[], None],
    now: Callable[[], datetime] = datetime.now,
) -> Decision | Literal["busy", "disabled"]:
    """One scheduler wake: start the day's run when it is due and nothing else runs.

    ``busy`` reports whether another Apply workflow owns the browser (retried next
    tick, not skipped), ``start`` launches the run. Returns what happened, for tests.
    """
    if not enabled or not _allowed() or link_settings.linked():
        return "disabled"
    current = now()
    state = load_state()
    last_run = _parse_date(state.get("last_run_date"))
    decision = decide(current, schedule_time, last_run)
    if decision == "invalid":
        message = f"Schedule time {schedule_time!r} is not a valid HH:MM time"
        if state.get("last_error") != message:
            _save_state(last_error=message)
        return decision
    again = decision == "done" and _cut_short(state, current.date())
    if decision != "run" and not again:
        return decision
    if busy():
        return "busy"
    # Recorded before starting: a crash mid-run must not restart it on every boot.
    launched = _launch(
        start, last_run_date=current.date().isoformat(),
        last_started_at=current.isoformat(timespec="seconds"),
        last_error=None,
        attempts=state["attempts"] + 1 if again else 1,
        first_try_at=state.get("first_try_at") if again else _utc_now(),
        running_in=_PROCESS,
    )
    return "run" if launched else "busy"
