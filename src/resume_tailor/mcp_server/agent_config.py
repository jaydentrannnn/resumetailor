"""Setup text for connecting an AI agent to ResumeTailor, and the agent kit export.

Pure (no ``mcp`` import, no network): `python -m resume_tailor.mcp_server --print-config
<client>` prints one client's config, and Settings › AI agents shows all of them
(`web/routes/agent_connect.py`) with the kit as a zip. The launch command is this very
interpreter: the packaged desktop app runs its own server binary with ``--mcp``
(`infra/desktop_main.py`), a checkout runs ``python -m resume_tailor.mcp_server``.
"""

from __future__ import annotations

import io
import json
import os
import sys
import zipfile
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Literal

from resume_tailor import config

Client = Literal["claude-desktop", "claude-code", "codex", "cursor"]
CLIENTS: tuple[Client, ...] = ("claude-desktop", "claude-code", "codex", "cursor")
SERVER_NAME = "resume-tailor"


@dataclass(frozen=True)
class Launch:
    command: str
    args: list[str]
    env: dict[str, str]


@dataclass(frozen=True)
class ClientConfig:
    id: Client
    label: str
    #: Where the text goes ("" when it is a command to run).
    file: str
    format: Literal["json", "toml", "shell"]
    text: str
    steps: list[str]


def launch() -> Launch:
    """How an agent starts this server: the packaged binary or this interpreter."""
    env = {"RESUME_TAILOR_DATA_DIR": str(Path(config.DATA_ROOT).resolve())}
    if getattr(sys, "frozen", False):
        return Launch(sys.executable, ["--mcp"], env)
    return Launch(sys.executable, ["-m", "resume_tailor.mcp_server"], env)


def _server_entry(spec: Launch) -> dict:
    return {"command": spec.command, "args": spec.args, "env": spec.env}


def _json_config(spec: Launch) -> str:
    return json.dumps({"mcpServers": {SERVER_NAME: _server_entry(spec)}}, indent=2)


def _toml(spec: Launch) -> str:
    # JSON string escapes are valid TOML basic strings (Windows backslashes included).
    args = ", ".join(json.dumps(a) for a in spec.args)
    env = "\n".join(f"{k} = {json.dumps(v)}" for k, v in spec.env.items())
    return (f"[mcp_servers.{SERVER_NAME}]\ncommand = {json.dumps(spec.command)}\n"
            f"args = [{args}]\n\n[mcp_servers.{SERVER_NAME}.env]\n{env}\n")


def _quote(arg: str) -> str:
    return f'"{arg}"' if any(c in arg for c in " \t'\"&()") else arg


def _shell(spec: Launch) -> str:
    env = " ".join(f"--env {k}={_quote(v)}" for k, v in spec.env.items())
    argv = " ".join(_quote(a) for a in [spec.command, *spec.args])
    return f"claude mcp add --scope user {env} {SERVER_NAME} -- {argv}"


def _desktop_config_file() -> str:
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", "~"))
        # The packaged (MSIX) build keeps its files here since late 2026, before that in its
        # own package folder (still there, empty, after the move), never in %APPDATA%.
        for folder in sorted((local / "Claude-Data").glob("claude_*")):
            if folder.is_dir():
                return str(folder / "claude_desktop_config.json")
        packages = local / "Packages"
        for package in sorted(packages.glob("Claude_*")):
            if (folder := package / "LocalCache" / "Roaming" / "Claude").is_dir():
                return str(folder / "claude_desktop_config.json")
        return str(Path(os.environ.get("APPDATA", "~")) / "Claude" / "claude_desktop_config.json")
    if sys.platform == "darwin":
        return "~/Library/Application Support/Claude/claude_desktop_config.json"
    return "~/.config/Claude/claude_desktop_config.json"


def render(client: Client, spec: Launch | None = None) -> ClientConfig:
    """One client's setup: the text, where it goes, and the steps around it."""
    spec = spec or launch()
    if client == "claude-desktop":
        return ClientConfig(client, "Claude Desktop", _desktop_config_file(), "json",
                            _json_config(spec), [
            "In Claude Desktop open Settings › Developer › Edit Config.",
            "Merge this into the file (keep any servers already there), save, restart Claude.",
            "Make a Project and paste INSTRUCTIONS.md from the agent kit as its instructions.",
        ])
    if client == "claude-code":
        return ClientConfig(client, "Claude Code", "", "shell", _shell(spec), [
            "Run this once in a terminal.",
            "Or unzip the agent kit and start Claude Code in that folder: it carries "
            ".mcp.json, CLAUDE.md and the skills.",
        ])
    if client == "codex":
        return ClientConfig(client, "Codex", "~/.codex/config.toml", "toml", _toml(spec), [
            "Add this to ~/.codex/config.toml.",
            "Start Codex in the unzipped agent kit folder: it reads AGENTS.md there.",
        ])
    return ClientConfig(client, "Cursor", "~/.cursor/mcp.json", "json", _json_config(spec), [
        "Add this to ~/.cursor/mcp.json (or the kit's .cursor/mcp.json applies per folder).",
        "Paste INSTRUCTIONS.md into a Cursor rule.",
    ])


def _kit_root():
    return resources.files("resume_tailor") / "agent_kit"


def _readme(spec: Launch) -> str:
    lines = ["# ResumeTailor agent kit", "",
             "Connects an AI agent to the ResumeTailor app on this computer. Keep the app",
             "open while the agent works.", "",
             "- `INSTRUCTIONS.md`: the system prompt (Claude Project instructions, a Cursor",
             "  rule, custom instructions). `CLAUDE.md` and `AGENTS.md` hold the same text",
             "  for Claude Code and Codex started in this folder.",
             "- `.mcp.json` / `.cursor/mcp.json`: this folder's MCP server for Claude Code /",
             "  Cursor.",
             "- `.claude/skills/`: skills Claude Code loads here; upload the same folders in",
             "  Claude Desktop under Settings › Capabilities › Skills.", ""]
    for client in CLIENTS:
        cfg = render(client, spec)
        lines += [f"## {cfg.label}", "", *[f"- {step}" for step in cfg.steps], "",
                  f"```{cfg.format}", cfg.text.rstrip(), "```", ""]
    return "\n".join(lines)


def kit_files(spec: Launch | None = None) -> dict[str, str]:
    """Every file of the exported kit, by path inside the folder."""
    spec = spec or launch()
    root = _kit_root()
    instructions = (root / "INSTRUCTIONS.md").read_text(encoding="utf-8")
    files = {
        "INSTRUCTIONS.md": instructions,
        # Byte-identical, like the repo's own pairs: one prompt, two file names.
        "CLAUDE.md": instructions,
        "AGENTS.md": instructions,
        ".mcp.json": _json_config(spec) + "\n",
        ".cursor/mcp.json": _json_config(spec) + "\n",
        "README.md": _readme(spec),
    }
    for skill in sorted((root / "skills").iterdir(), key=lambda p: p.name):
        text = (skill / "SKILL.md").read_text(encoding="utf-8")
        files[f".claude/skills/{skill.name}/SKILL.md"] = text
    return files


def kit_zip(spec: Launch | None = None) -> bytes:
    """The kit as a zip under one ``resume-tailor-agent/`` folder."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, text in kit_files(spec).items():
            archive.writestr(f"resume-tailor-agent/{path}", text)
    return buffer.getvalue()
