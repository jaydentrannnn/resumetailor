"""Settings › AI agents: how to connect an AI agent to this app, and the agent kit.

The setup text comes from `mcp_server/agent_config.py` (also behind ``python -m
resume_tailor.mcp_server --print-config``). Nothing here starts a server or writes a
client's config file: the student copies the text into their agent themselves.
"""

from __future__ import annotations

import os
from dataclasses import asdict

from fastapi import APIRouter, Response
from pydantic import BaseModel

from resume_tailor import config
from resume_tailor.link import settings as link_settings
from resume_tailor.mcp_server import agent_config

router = APIRouter()


class AgentClient(BaseModel):
    id: str
    label: str
    file: str
    format: str
    text: str
    steps: list[str]


class AgentConnect(BaseModel):
    tools_use: str
    clients: list[AgentClient]
    #: What the agent kit holds, by path (the zip has these under one folder).
    kit_files: list[str]


@router.get("/api/agent/connect", response_model=AgentConnect)
def connect_info() -> AgentConnect:
    spec = agent_config.launch()
    tools_use = "Tools use this server." if config.is_server() else "Tools use this app."
    if os.environ.get("RESUME_TAILOR_API", "").strip():
        tools_use = "Tools use the server set by RESUME_TAILOR_API."
    elif home := link_settings.active():
        tools_use = (f"Tools use your home server at {home.url}. "
                     "Open the laptop app for your applicant profile and saved answers.")
    return AgentConnect(
        tools_use=tools_use,
        clients=[AgentClient(**asdict(agent_config.render(c, spec))) for c in agent_config.CLIENTS],
        kit_files=sorted(agent_config.kit_files(spec)),
    )


@router.get("/api/agent/kit.zip")
def kit_zip() -> Response:
    return Response(
        agent_config.kit_zip(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="resume-tailor-agent.zip"'},
    )
