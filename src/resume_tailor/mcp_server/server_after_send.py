"""MCP registrations for after sending (`tools_after_send.py`)."""

from __future__ import annotations

from typing import Any, Literal

from resume_tailor.mcp_server import tools_after_send
from resume_tailor.mcp_server.server_core import call, mcp


@mcp.tool()
async def list_follow_ups() -> dict[str, Any]:
    """Follow-ups, thank-you notes and "no reply" marks due now across sent applications."""
    return await call(tools_after_send.list_follow_ups)


@mcp.tool()
async def draft_follow_up(
    source_job_id: str,
    kind: Literal["follow_up", "thank_you"] = "follow_up",
    channel: Literal["email", "linkedin", "portal"] = "email",
    recipient: str = "",
) -> dict[str, Any]:
    """Draft a follow-up or thank-you note from what was sent (no invented facts). A
    draft only: the student edits and sends it; never send it or message anyone."""
    return await call(tools_after_send.draft_follow_up, source_job_id, kind=kind,
                      channel=channel, recipient=recipient)


@mcp.tool()
async def interview_prep(
    source_job_id: str,
    stage: Literal["recruiter_screen", "technical", "behavioral", "final"] | None = None,
    generate: bool = False,
) -> dict[str, Any]:
    """Interview prep saved for a sent application. generate=true drafts one round
    (stage) with the app's AI and saves it, replacing that round's."""
    return await call(tools_after_send.interview_prep, source_job_id, stage=stage,
                      generate=generate)


@mcp.tool()
async def company_research(source_job_id: str, refresh: bool = False) -> dict[str, Any]:
    """Saved facts about the posting's company (with sources); refresh=true reads its
    sources again. Facts are about the company, never claims about the student."""
    return await call(tools_after_send.company_research, source_job_id, refresh=refresh)
