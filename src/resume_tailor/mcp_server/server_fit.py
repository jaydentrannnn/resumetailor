"""MCP registrations for finding postings, fit and the hand-off into Apply (`tools_fit.py`)."""

from __future__ import annotations

from typing import Any, Literal

from resume_tailor.mcp_server import tools_fit
from resume_tailor.mcp_server.server_core import call, mcp


@mcp.tool()
async def find_postings(
    tier: Literal["A", "B", "C"] | None = None,
    status: str | None = None,
    q: str = "",
    archive: Literal["active", "archived", "all"] = "active",
    sort: str = "fit",
    limit: int = 20,
) -> dict[str, Any]:
    """Tracked postings with their fit tier, best fit first.

    Tiers: A = nothing in the posting rules the student out and the skill match is
    strong; B = possible (a warning, or a weaker match); C = long shot (a hard
    conflict: graduation window, years asked for, seniority, sponsorship or
    citizenship). Tiers rank, they never hide a posting. status filters by Apply
    status (e.g. screened_in, ready); q searches company and title; archive="archived"
    lists Done rows.
    """
    return await call(tools_fit.find_postings, tier=tier, status=status, q=q,
                      archive=archive, sort=sort, limit=limit)


@mcp.tool()
async def fit_report(source_job_id: str) -> dict[str, Any]:
    """Why a posting sits in its tier: every fit check (ok/warn/fail/unknown with the
    reason), its skill match and the flags screening raised."""
    return await call(tools_fit.fit_report, source_job_id)


@mcp.tool()
async def run_discovery(max_age_days: int | None = None) -> dict[str, Any]:
    """Start a Find over the student's job lists with their saved settings (new
    postings are screened and tiered). Returns the operation; poll discovery_status."""
    return await call(tools_fit.run_discovery, max_age_days=max_age_days)


@mcp.tool()
async def discovery_status(operation_id: str | None = None) -> dict[str, Any]:
    """Progress of a Find (or any Apply operation by id); without an id, the latest Find."""
    return await call(tools_fit.discovery_status, operation_id)


@mcp.tool()
async def send_to_apply(
    job_id: str,
    posting_url: str,
    company: str = "",
    role: str = "",
) -> dict[str, Any]:
    """Queue a finished tailoring run (tailor_application's job_id) as an Apply row
    with its files, ready to Fill. The student fills, reviews and submits it in the
    app; never claim it was submitted."""
    return await call(tools_fit.send_to_apply, job_id, posting_url, company=company, role=role)
