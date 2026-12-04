"""MCP registrations for the applicant profile and Answer book (`tools_profile.py`)."""

from __future__ import annotations

from typing import Any

from resume_tailor.mcp_server import tools_profile
from resume_tailor.mcp_server.server_core import call, mcp


@mcp.tool()
async def get_applicant_profile() -> dict[str, Any]:
    """The profile application forms are filled from (contact, education dates, work
    authorization, preferences) and the fields forms ask for that it leaves blank."""
    return await call(tools_profile.get_applicant_profile)


@mcp.tool()
async def update_applicant_profile(
    fields: dict[str, Any],
    student_confirmed: bool = False,
) -> dict[str, Any]:
    """Change some profile fields, keeping the rest. Sponsorship, work authorization
    and visa fields need the student's explicit yes in this chat first (then pass
    student_confirmed=true). The Workday password and uploaded documents can't be set."""
    return await call(tools_profile.update_applicant_profile, fields,
                      student_confirmed=student_confirmed)


@mcp.tool()
async def list_saved_answers(q: str = "", limit: int = 50) -> dict[str, Any]:
    """Saved answers to application questions (the Answer book), optionally filtered
    by text. Use them to keep answers consistent across applications."""
    return await call(tools_profile.list_saved_answers, q=q, limit=limit)


@mcp.tool()
async def update_saved_answer(answer_id: int, answer: str) -> dict[str, Any]:
    """Change one saved answer's text. Only with the student's agreement; they see it
    in Profile > Answer book."""
    return await call(tools_profile.update_saved_answer, answer_id, answer)
