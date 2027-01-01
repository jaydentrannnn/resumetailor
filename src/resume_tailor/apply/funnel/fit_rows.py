"""Fit (`fit.py`) for stored application rows: reads the inputs and caches the result.

Fit is worked out when a row is read, not stored, so a settings or profile edit changes
every tier at once and old rows get one too. The posting text is read from the row's
``jd_text_path``; the student's graduation month, sponsorship answers and authorized
countries from the applicant profile file (without touching the secret store) and the
master resume. Results are cached per row revision and inputs digest, so the Apply
list's frequent polls cost a dictionary lookup.
"""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

from resume_tailor import config, workspace

from . import fit, store_models
from .screen import ScreenSettings

#: Characters of posting text read (the requirements sit near the top).
_JD_CHARS = 20000
_MAX_CACHE = 20000

_lock = threading.Lock()
_cache: dict[tuple, fit.FitResult] = {}
_context_cache: dict[tuple, tuple[fit.FitSettings, dict, str]] = {}


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _grad_month_from_resume(path: Path) -> str:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    ends: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            if node.get("kind") == "education" or "school" in node:
                end = str(node.get("end") or "")
                if len(end) >= 7 and end[:4].isdigit():
                    ends.append(end[:7])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk(raw)
    return max(ends) if ends else ""


def _profile_facts(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _needs_sponsorship(profile: dict) -> bool | None:
    values = [profile.get("requires_sponsorship_now"), profile.get("requires_sponsorship_future")]
    parsed = []
    for value in values:
        if isinstance(value, bool):
            parsed.append(value)
        elif isinstance(value, str) and value.strip().lower() in {"yes", "no"}:
            parsed.append(value.strip().lower() == "yes")
    if not parsed:
        return None
    return any(parsed)


def context() -> tuple[fit.FitSettings, dict, str]:
    """``(settings, applicant facts, digest)`` for the active workspace, cached by file times."""
    settings_path = Path(workspace.settings_path())
    profile_path = Path(config.APPLICANT_PROFILE_PATH)
    resume_path = Path(config.MASTER_RESUME_PATH)
    key = (str(settings_path), _mtime(settings_path), str(profile_path), _mtime(profile_path),
           str(resume_path), _mtime(resume_path))
    with _lock:
        if key in _context_cache:
            return _context_cache[key]
    try:
        raw = workspace.load_settings()["defaults"]["apply"]["screen"]
        screen = ScreenSettings.model_validate(raw)
    except Exception:  # Missing or older settings: the defaults.
        screen = ScreenSettings()
    settings = fit.FitSettings(
        tier_a_coverage=screen.tier_a_coverage, max_years=screen.max_years,
        lanes=list(screen.lanes), masters_admitted=screen.masters_admitted,
        allowed_seniority=list(screen.allowed_seniority),
    )
    profile = _profile_facts(profile_path)
    facts = {
        "grad_month": str(profile.get("graduation_date") or "")[:7]
        or _grad_month_from_resume(resume_path),
        "needs_sponsorship": _needs_sponsorship(profile),
        "authorized_countries": [c for c in profile.get("authorization_countries") or [] if c],
    }
    digest = hashlib.sha1(json.dumps([settings.__dict__, facts], sort_keys=True,
                                     default=str).encode(), usedforsecurity=False).hexdigest()
    with _lock:
        _context_cache.clear()
        _context_cache[key] = (settings, facts, digest)
    return settings, facts, digest


def _jd_text(app: store_models.Application) -> str:
    if not app.jd_text_path:
        return ""
    try:
        return Path(app.jd_text_path).read_text(encoding="utf-8")[:_JD_CHARS]
    except OSError:
        return ""


def for_row(app: store_models.Application,
            ctx: tuple[fit.FitSettings, dict, str] | None = None) -> fit.FitResult:
    settings, facts, digest = ctx or context()
    screen = app.screen
    matched = 0
    total = 0
    if screen is not None and screen.coverage_total > 0:
        total = screen.coverage_total
        matched = (screen.coverage_matched if screen.page_coverage_matched is None
                   else screen.page_coverage_matched)
    # The person too: on a server the same job is a row of several people.
    key = (config.person_or_none(), app.source_job_id, getattr(app, "revision", 0),
           app.jd_text_path, matched, total, screen.seniority if screen else "", digest)
    with _lock:
        if (hit := _cache.get(key)) is not None:
            return hit
    inputs = fit.FitInputs(
        role=app.role or "", jd_text=_jd_text(app), location=app.location or "",
        coverage_matched=matched, coverage_total=total,
        seniority=screen.seniority if screen else "",
        screen_flags=list(screen.flags) if screen else [],
        screen_reasons=list(screen.reasons) if screen else [],
        sponsorship_ok=app.sponsorship_ok or "Unknown",
        citizenship_required=app.citizenship_required or "Unknown",
        grad_month=facts["grad_month"], needs_sponsorship=facts["needs_sponsorship"],
        authorized_countries=facts["authorized_countries"],
    )
    result = fit.assess(inputs, settings)
    with _lock:
        if len(_cache) >= _MAX_CACHE:
            _cache.clear()
        _cache[key] = result
    return result


_TIER_RANK = {"A": 3, "B": 2, "C": 1}


def sort_value(app: store_models.Application,
               ctx: tuple[fit.FitSettings, dict, str]) -> float:
    """Tier first, then coverage: A rows with the most coverage sort highest."""
    result = for_row(app, ctx)
    return _TIER_RANK[result.tier] + (result.coverage or 0.0) * 0.99
