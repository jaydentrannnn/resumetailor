"""Settings › AI agents (`routes/agent_connect.py`) and `mcp_server/agent_config.py`."""

from __future__ import annotations

import io
import json
import tomllib
import zipfile

from resume_tailor.mcp_server import agent_config

SPEC = agent_config.Launch(
    command=r"C:\Program Files\ResumeTailor\server\resumetailor-server.exe",
    args=["--mcp"],
    env={"RESUME_TAILOR_DATA_DIR": r"C:\Users\s\AppData\Local\ResumeTailorData\data"},
)


def test_each_client_gets_config_it_can_parse():
    desktop = json.loads(agent_config.render("claude-desktop", SPEC).text)
    entry = desktop["mcpServers"]["resume-tailor"]
    assert entry == {"command": SPEC.command, "args": ["--mcp"], "env": SPEC.env}
    assert json.loads(agent_config.render("cursor", SPEC).text) == desktop
    codex = tomllib.loads(agent_config.render("codex", SPEC).text)
    assert codex["mcp_servers"]["resume-tailor"]["command"] == SPEC.command
    assert codex["mcp_servers"]["resume-tailor"]["env"] == SPEC.env
    shell = agent_config.render("claude-code", SPEC).text
    assert shell.startswith("claude mcp add --scope user --env RESUME_TAILOR_DATA_DIR=")
    assert f'resume-tailor -- "{SPEC.command}" --mcp' in shell


def test_windows_desktop_config_path_follows_the_packaged_build(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_config.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    plain = tmp_path / "Roaming" / "Claude" / "claude_desktop_config.json"
    assert agent_config._desktop_config_file() == str(plain)
    package = tmp_path / "Local" / "Packages" / "Claude_abc123" / "LocalCache" / "Roaming"
    (package / "Claude").mkdir(parents=True)
    expected = package / "Claude" / "claude_desktop_config.json"
    assert agent_config._desktop_config_file() == str(expected)
    moved = tmp_path / "Local" / "Claude-Data" / "claude_abc123"  # newer builds
    moved.mkdir(parents=True)
    assert agent_config._desktop_config_file() == str(moved / "claude_desktop_config.json")


def test_the_kit_holds_the_prompt_twice_identically_and_the_skills():
    files = agent_config.kit_files(SPEC)
    assert files["CLAUDE.md"] == files["AGENTS.md"] == files["INSTRUCTIONS.md"]
    assert "Never submit an application" in files["INSTRUCTIONS.md"]
    skills = {path for path in files if path.startswith(".claude/skills/")}
    assert skills == {f".claude/skills/{name}/SKILL.md"
                      for name in ("apply-from-queue", "daily-job-review", "email-outcomes")}
    assert json.loads(files[".mcp.json"])["mcpServers"]["resume-tailor"]["args"] == ["--mcp"]


def test_routes_list_clients_and_serve_the_kit(client):
    c, _q = client
    info = c.get("/api/agent/connect").json()
    assert [entry["id"] for entry in info["clients"]] == list(agent_config.CLIENTS)
    assert "INSTRUCTIONS.md" in info["kit_files"]
    response = c.get("/api/agent/kit.zip")
    assert response.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(response.content)).namelist()
    assert "resume-tailor-agent/AGENTS.md" in names
