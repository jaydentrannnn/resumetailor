"""MCP tools for the applicant profile and the Answer book (saved application answers).

No ``mcp`` import (see `tools.py`). Writes are reversible edits the student can see and
change in Profile; the Workday password and uploaded documents are never read or set
here, and the agent must ask the student before changing sponsorship or work
authorization answers (the tool docstrings say so; the agent kit repeats it).
"""

from __future__ import annotations

from typing import Any

from resume_tailor.mcp_server.client import BackendClient

#: Never read or written through MCP: a secret, and paths only the upload route sets.
_PRIVATE = frozenset({"workday_password", "transcript_path", "portfolio_path"})
#: Answers the student owns outright: changed only when they said so in this chat.
ASK_FIRST = frozenset({
    "requires_sponsorship_now", "requires_sponsorship_future", "work_authorization",
    "authorized_to_work", "authorization_country", "authorization_countries", "visa_status",
})


async def get_applicant_profile(client: BackendClient) -> dict[str, Any]:
    """The profile forms are filled from, plus the fields forms ask for that it leaves blank."""
    result = await client.request("GET", "/api/applicant-profile")
    profile = {k: v for k, v in (result.get("profile") or {}).items() if k not in _PRIVATE}
    return {"profile": profile, "gaps": result.get("gaps") or [],
            "ask_before_changing": sorted(ASK_FIRST)}


async def update_applicant_profile(client: BackendClient, fields: dict[str, Any], *,
                                   student_confirmed: bool = False) -> dict[str, Any]:
    """Change some profile fields, keeping the rest (read, merge, write)."""
    blocked = sorted(set(fields) & _PRIVATE)
    if blocked:
        raise ValueError(f"These fields can't be changed from an agent: {', '.join(blocked)}")
    sensitive = sorted(set(fields) & ASK_FIRST)
    if sensitive and not student_confirmed:
        raise ValueError(
            f"Ask the student before changing {', '.join(sensitive)}; then call again with "
            "student_confirmed=true."
        )
    current = (await client.request("GET", "/api/applicant-profile")).get("profile") or {}
    unknown = sorted(set(fields) - set(current))
    if unknown:
        raise ValueError(f"No such profile fields: {', '.join(unknown)}")
    merged = {**current, **fields}
    saved = await client.request("PUT", "/api/applicant-profile", json={"profile": merged})
    profile = {k: v for k, v in (saved.get("profile") or {}).items() if k not in _PRIVATE}
    return {"changed": sorted(fields), "profile": profile}


async def list_saved_answers(client: BackendClient, *, q: str = "",
                             limit: int = 50) -> dict[str, Any]:
    """Saved answers to application questions, optionally only those whose question or
    answer contains ``q``."""
    answers = (await client.request("GET", "/api/answer-memory")).get("answers") or []
    needle = q.strip().lower()
    if needle:
        answers = [a for a in answers
                   if needle in (a.get("label") or "").lower()
                   or needle in (a.get("answer") or "").lower()]
    return {"total": len(answers), "answers": answers[: max(1, min(limit, 200))]}


async def update_saved_answer(client: BackendClient, answer_id: int,
                              answer: str) -> dict[str, Any]:
    """Change one saved answer's text (the student sees it in Profile > Answer book)."""
    return await client.request("PUT", f"/api/answer-memory/{answer_id}",
                                json={"answer": answer})
