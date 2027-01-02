"""The server scripts load one compose file that also carries the host integration."""

import re
from pathlib import Path

import yaml

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def test_only_public_port_between_peers():
    raw = (DEPLOY / "compose.yaml").read_text()
    assert "compose.override.yaml" not in (DEPLOY / "common.sh").read_text()
    assert not (DEPLOY / "compose.override.yaml").exists()
    services = yaml.safe_load(raw)["services"]
    app = services["app"]
    assert app["command"] == ["python", "-m", "resume_tailor.web.serve"]
    requests, reports = [v for v in app["volumes"] if isinstance(v, dict)]
    assert requests["target"] == "/app/requests"
    assert reports["target"] == "/app/host" and reports["read_only"]
    assert all("/app/" not in mount["source"] for mount in (requests, reports))
    tunnel = services["cloudflared"]
    assert tunnel["profiles"] == ["public"]
    assert re.fullmatch(r"cloudflare/cloudflared:\d+\.\d+\.\d+", tunnel["image"])
    assert tunnel["read_only"] and tunnel["cap_drop"] == ["ALL"]
    assert tunnel["user"] == "65532:65532"
    assert "no-new-privileges:true" in tunnel["security_opt"]
    assert not {"ports", "volumes", "privileged"} & tunnel.keys()
    assert tunnel["env_file"][0]["path"] == "/srv/resumetailor/app/tunnel"
    assert tunnel["networks"] == ["private"]
    rules = (DEPLOY / "firewall.nft").read_text()
    assert "table bridge resumetailor" in rules
    assert 'meta ibrname "rt-server" counter drop' in rules
    assert 'oifname "rt-server" tcp dport 8081 accept' in rules
    assert 'meta ibrname "rt-server" ether type ip tcp dport 8081 accept' in rules
    assert "8080" not in rules
