"""MCP tools for after an application is sent: follow-ups, interview prep, company research.

No ``mcp`` import (see `tools.py`). Every note is a draft the student copies and sends
themselves; nothing here sends a message.
"""

from __future__ import annotations

from typing import Any, Literal

from resume_tailor.mcp_server.client import BackendClient

DRAFT_ONLY = ("A draft for the student to edit and send themselves. Never send it, and "
              "never message anyone on LinkedIn or by email for them.")


async def list_follow_ups(client: BackendClient) -> dict[str, Any]:
    """Follow-ups, thank-you notes and "no reply" marks that are due now."""
    return await client.request("GET", "/api/applications/follow-ups")


async def draft_follow_up(
    client: BackendClient,
    source_job_id: str,
    *,
    kind: Literal["follow_up", "thank_you"] = "follow_up",
    channel: Literal["email", "linkedin", "portal"] = "email",
    recipient: str = "",
) -> dict[str, Any]:
    """Draft a follow-up or thank-you note from what was sent (guarded: no invented facts)."""
    note = await client.request("POST", f"/api/applications/{source_job_id}/follow-up", json={
        "kind": kind, "channel": channel, "recipient": recipient,
    })
    return {"note": DRAFT_ONLY, "draft": note}


async def interview_prep(
    client: BackendClient,
    source_job_id: str,
    *,
    stage: Literal["recruiter_screen", "technical", "behavioral", "final"] | None = None,
    generate: bool = False,
) -> dict[str, Any]:
    """Saved interview prep for a sent application; ``generate`` drafts one round
    (``stage``) with the AI and saves it, replacing that round's."""
    if not generate:
        return await client.request("GET", f"/api/applications/{source_job_id}/interview-prep")
    if not stage:
        raise ValueError("Pass the interview round as stage to generate prep")
    return await client.request("POST", f"/api/applications/{source_job_id}/interview-prep",
                                json={"stage": stage})


async def company_research(client: BackendClient, source_job_id: str, *,
                           refresh: bool = False) -> dict[str, Any]:
    """Saved facts about the posting's company; ``refresh`` reads its sources again."""
    path = f"/api/applications/{source_job_id}/company-research"
    if refresh:
        return await client.request("POST", path, json={"refresh": True})
    return await client.request("GET", path)
