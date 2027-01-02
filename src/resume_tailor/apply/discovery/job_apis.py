"""Job search source: keyword-based job search via public APIs (Adzuna, USAJobs, freehire).

Unlike company watchlists which query specific ATS boards for one company, job search
sources query job aggregators across any industry by keyword, location, and recency.
Postings are mapped to `SourceRow`s so screening, dedupe, and tailoring remain shared.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal

import httpx

from resume_tailor import config
from resume_tailor.apply.discovery import freehire, public_pages
from resume_tailor.apply.discovery.source_rows import SourceRow
from resume_tailor.apply.discovery.source_watchlists import (
    _age_days,
    iso_date,
    matches_filters,
    source_keyword_filters,
)

JobProvider = Literal["adzuna", "usajobs", "freehire"]
JOB_PROVIDERS: tuple[JobProvider, ...] = ("adzuna", "usajobs", "freehire")

#: Pause between pages to stay polite to the public APIs.
JOB_SEARCH_DELAY_SECONDS = 1.0
#: Stop after this many pages for any single source.
MAX_PAGES = 5
#: A job_search source's query is split on commas into at most this many phrases.
MAX_PHRASES = 5

_sleep: Callable[[float], None] = time.sleep


def _redact(text: str, *secrets: str | None) -> str:
    """Mask credential values in text that reaches the daily log and run summary.

    Adzuna takes its keys as query parameters, so an HTTP error that echoes the
    request URL would otherwise carry them into `summary.errors`.
    """
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text


class MissingCredentialsError(RuntimeError):
    """Raised when required credentials for a job search provider are not configured."""


class JobSearchError(RuntimeError):
    """Raised when a job search API fails (HTTP error, invalid JSON, etc.)."""


def _format_adzuna_salary(job: dict[str, Any]) -> str:
    s_min = job.get("salary_min")
    s_max = job.get("salary_max")
    if s_min is not None and s_max is not None:
        try:
            min_f = float(s_min)
            max_f = float(s_max)
            if min_f == max_f:
                return f"${min_f:,.0f}"
            return f"${min_f:,.0f} - ${max_f:,.0f}"
        except (ValueError, TypeError):
            return f"${s_min} - ${s_max}"
    if s_min is not None:
        try:
            return f"${float(s_min):,.0f}+"
        except (ValueError, TypeError):
            return f"${s_min}+"
    if s_max is not None:
        try:
            return f"Up to ${float(s_max):,.0f}"
        except (ValueError, TypeError):
            return f"${s_max}"
    return ""


def _format_usajobs_salary(desc: dict[str, Any]) -> str:
    remun = desc.get("PositionRemuneration")
    if not remun or not isinstance(remun, list):
        return ""
    r0 = remun[0]
    if not isinstance(r0, dict):
        return ""
    min_val = r0.get("MinimumRange")
    max_val = r0.get("MaximumRange")
    interval = r0.get("RateIntervalCode") or r0.get("Description") or ""
    if min_val and max_val:
        try:
            min_f = float(min_val)
            max_f = float(max_val)
            salary = f"${min_f:,.0f} - ${max_f:,.0f}"
        except (ValueError, TypeError):
            salary = f"${min_val} - ${max_val}"
    elif min_val:
        try:
            salary = f"${float(min_val):,.0f}"
        except (ValueError, TypeError):
            salary = f"${min_val}"
    elif max_val:
        try:
            salary = f"Up to ${float(max_val):,.0f}"
        except (ValueError, TypeError):
            salary = f"${max_val}"
    else:
        return ""
    if interval:
        salary = f"{salary} / {interval}"
    return salary


def _search_adzuna(
    source: Any,
    *,
    query: str,
    get: Callable[..., Any],
    now: datetime,
) -> tuple[list[SourceRow], list[str]]:
    app_id = config.credential("ADZUNA_APP_ID")
    app_key = config.credential("ADZUNA_APP_KEY")
    missing = []
    if not app_id:
        missing.append("ADZUNA_APP_ID")
    if not app_key:
        missing.append("ADZUNA_APP_KEY")
    if missing:
        raise MissingCredentialsError(
            f"Adzuna requires credentials: {', '.join(missing)}"
        )

    country = (source.country or "us").strip().lower()
    include, exclude, places = source_keyword_filters(source)

    rows: list[SourceRow] = []
    errors: list[str] = []

    for page in range(1, MAX_PAGES + 1):
        if page > 1:
            _sleep(JOB_SEARCH_DELAY_SECONDS)
        url = f"https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
        params: dict[str, Any] = {
            "app_id": app_id,
            "app_key": app_key,
            "results_per_page": 50,
            "content-type": "application/json",
        }
        if query:
            params["what"] = query
        if source.location:
            params["where"] = source.location
        if source.max_age_days is not None:
            params["max_days_old"] = source.max_age_days

        try:
            response = get(url, params=params, follow_redirects=True, timeout=20.0)
        except httpx.HTTPError as exc:
            errors.append(
                _redact(f"could not reach api.adzuna.com: {exc}", app_id, app_key)
            )
            break
        if response.status_code != 200:
            errors.append(f"api.adzuna.com answered {response.status_code}")
            break
        try:
            data = response.json()
        except ValueError as exc:
            errors.append(f"api.adzuna.com sent invalid JSON: {exc}")
            break

        results = data.get("results") if isinstance(data, dict) else None
        if not results:
            break

        for job in results:
            if not isinstance(job, dict) or not job.get("id"):
                continue
            title = str(job.get("title") or "").strip()
            company_info = job.get("company")
            company = (
                str(company_info.get("display_name") or "")
                if isinstance(company_info, dict)
                else ""
            )
            location_info = job.get("location")
            location = (
                str(location_info.get("display_name") or "")
                if isinstance(location_info, dict)
                else ""
            )

            if not matches_filters(
                title, location, include=include, exclude=exclude, locations=places
            ):
                continue

            created = str(job.get("created") or "")
            age = _age_days(created, now) if created else None
            salary = _format_adzuna_salary(job)
            flags = [] if age is not None else ["age_unknown"]

            rows.append(
                SourceRow(
                    company=company or query,
                    role=title,
                    location=location,
                    age=f"{age}d" if age is not None else "",
                    age_days=age if age is not None else 0,
                    posted_at=iso_date(created) if created else "",
                    job_id=f"adzuna:{job['id']}",
                    application_link=str(job.get("redirect_url") or ""),
                    source_id=source.id,
                    salary=salary,
                    flags=flags,
                )
            )

        total_count = data.get("count") if isinstance(data, dict) else None
        if isinstance(total_count, int) and page * 50 >= total_count:
            break
        if len(results) < 50:
            break

    return rows, errors


def _search_usajobs(
    source: Any,
    *,
    query: str,
    get: Callable[..., Any],
    now: datetime,
) -> tuple[list[SourceRow], list[str]]:
    api_key = config.credential("USAJOBS_API_KEY")
    email = config.credential("USAJOBS_EMAIL")
    missing = []
    if not api_key:
        missing.append("USAJOBS_API_KEY")
    if not email:
        missing.append("USAJOBS_EMAIL")
    if missing:
        raise MissingCredentialsError(
            f"USAJobs requires credentials: {', '.join(missing)}"
        )

    headers = {
        "Host": "data.usajobs.gov",
        "User-Agent": email,
        "Authorization-Key": api_key,
    }

    include, exclude, places = source_keyword_filters(source)

    rows: list[SourceRow] = []
    errors: list[str] = []

    for page in range(1, MAX_PAGES + 1):
        if page > 1:
            _sleep(JOB_SEARCH_DELAY_SECONDS)
        url = "https://data.usajobs.gov/api/search"
        params: dict[str, Any] = {
            "ResultsPerPage": 100,
            "Page": page,
        }
        if query:
            params["Keyword"] = query
        if source.location:
            params["LocationName"] = source.location
        if source.max_age_days is not None:
            params["DatePosted"] = min(60, max(0, source.max_age_days))

        try:
            response = get(
                url,
                params=params,
                headers=headers,
                follow_redirects=True,
                timeout=20.0,
            )
        except httpx.HTTPError as exc:
            errors.append(
                _redact(f"could not reach data.usajobs.gov: {exc}", api_key, email)
            )
            break
        if response.status_code != 200:
            errors.append(f"data.usajobs.gov answered {response.status_code}")
            break
        try:
            data = response.json()
        except ValueError as exc:
            errors.append(f"data.usajobs.gov sent invalid JSON: {exc}")
            break

        search_result = data.get("SearchResult") if isinstance(data, dict) else None
        items = (
            search_result.get("SearchResultItems")
            if isinstance(search_result, dict)
            else None
        )
        if not items:
            break

        for item in items:
            if not isinstance(item, dict) or not item.get("MatchedObjectId"):
                continue
            desc = item.get("MatchedObjectDescriptor") or {}
            title = str(desc.get("PositionTitle") or "").strip()
            company = str(
                desc.get("OrganizationName")
                or desc.get("DepartmentName")
                or ""
            ).strip()
            location = str(desc.get("PositionLocationDisplay") or "").strip()
            if not location:
                loc_list = desc.get("PositionLocation") or []
                if isinstance(loc_list, list) and loc_list:
                    location = str(loc_list[0].get("LocationName") or "")

            if not matches_filters(
                title, location, include=include, exclude=exclude, locations=places
            ):
                continue

            apply_uris = desc.get("ApplyURI")
            if isinstance(apply_uris, list) and apply_uris:
                app_link = str(apply_uris[0])
            elif isinstance(apply_uris, str) and apply_uris:
                app_link = apply_uris
            else:
                app_link = str(desc.get("PositionURI") or "")

            pub_date = str(desc.get("PublicationStartDate") or "")
            age = _age_days(pub_date, now) if pub_date else None
            salary = _format_usajobs_salary(desc)
            flags = [] if age is not None else ["age_unknown"]

            rows.append(
                SourceRow(
                    company=company or query,
                    role=title,
                    location=location,
                    age=f"{age}d" if age is not None else "",
                    age_days=age if age is not None else 0,
                    posted_at=iso_date(pub_date) if pub_date else "",
                    job_id=f"usajobs:{item['MatchedObjectId']}",
                    application_link=app_link,
                    source_id=source.id,
                    salary=salary,
                    flags=flags,
                )
            )

        count_all = (
            search_result.get("SearchResultCountAll")
            if isinstance(search_result, dict)
            else None
        )
        if isinstance(count_all, int) and page * 100 >= count_all:
            break
        if len(items) < 100:
            break

    return rows, errors


def _search_freehire(
    source: Any, *, query: str, get: Callable[..., Any], now: datetime
) -> tuple[list[SourceRow], list[str]]:
    """freehire.me needs no key (`discovery/freehire.py`)."""
    return freehire.search(source, query=query, get=get, now=now, max_pages=MAX_PAGES,
                           pause=lambda: _sleep(JOB_SEARCH_DELAY_SECONDS))


def split_phrases(query: str) -> list[str]:
    """The distinct comma-separated phrases in ``query``, at most `MAX_PHRASES`."""
    phrases = [p.strip() for p in (query or "").split(",")]
    return list(dict.fromkeys(p for p in phrases if p))[:MAX_PHRASES]


def job_search_rows(
    source: Any,
    *,
    get: Callable[..., Any] | None = None,
    now: datetime | None = None,
) -> tuple[list[SourceRow], list[str]]:
    """Fetch postings for a kind='job_search' source, returning (rows, errors).

    ``source.query`` holds one or more comma-separated phrases (at most
    `MAX_PHRASES`); each is searched separately, the results are merged and
    deduplicated by ``job_id``, and each error names the phrase it came from.

    Raises:
        MissingCredentialsError: provider API keys are not set.
        ValueError: unsupported provider.
    """
    getter = get or (public_pages.get if config.is_server() else httpx.get)
    current_time = now or datetime.now(UTC)

    provider = source.provider
    if provider == "adzuna":
        search = _search_adzuna
    elif provider == "usajobs":
        search = _search_usajobs
    elif provider == "freehire":
        search = _search_freehire
    else:
        raise ValueError(f"unsupported job search provider {provider!r}")

    rows: list[SourceRow] = []
    errors: list[str] = []
    seen: set[str] = set()
    for position, phrase in enumerate(split_phrases(source.query)):
        if position:
            _sleep(JOB_SEARCH_DELAY_SECONDS)
        phrase_rows, phrase_errors = search(source, query=phrase, get=getter, now=current_time)
        errors.extend(f"{phrase}: {message}" for message in phrase_errors)
        for row in phrase_rows:
            if row.job_id in seen:
                continue
            if row.job_id:
                seen.add(row.job_id)
            rows.append(row)
    return rows, errors
