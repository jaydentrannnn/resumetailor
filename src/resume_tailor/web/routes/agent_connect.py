"""Settings › AI agents: how to connect an AI agent to this app, and the agent kit.

The setup text comes from `mcp_server/agent_config.py` (also behind ``python -m
resume_tailor.mcp_server --print-config``). Nothing here starts a server or writes a
client's config file: the student copies the text into their agent themselves.
"""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Response
from pydantic import BaseModel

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
    clients: list[AgentClient]
    #: What the agent kit holds, by path (the zip has these under one folder).
    kit_files: list[str]


@router.get("/api/agent/connect", response_model=AgentConnect)
def connect_info() -> AgentConnect:
    spec = agent_config.launch()
    return AgentConnect(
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
