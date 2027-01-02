"""The real server process: two ports, and only the private one has a sign-in link."""

import os
import socket
import subprocess
import sys
import time

import httpx


def _free_ports(count):
    held = [socket.create_server(("127.0.0.1", 0)) for _ in range(count)]
    ports = [one.getsockname()[1] for one in held]
    for one in held:
        one.close()
    return ports


def _env(tmp_path, **extra):
    roots = {f"RESUME_TAILOR_{name}_DIR": str(tmp_path / name.lower())
             for name in ("DATA", "OUTPUT", "TEMPLATES", "CACHE")}
    return os.environ | roots | {
        "RESUME_TAILOR_ROLE": "server", "RESUME_TAILOR_BIND": "127.0.0.1",
        "RESUME_TAILOR_SECRETS_BACKEND": "file", **extra,
    }


def test_the_public_port_needs_what_checks_a_sign_in(tmp_path):
    done = subprocess.run(
        [sys.executable, "-m", "resume_tailor.web.serve"], capture_output=True, text=True,
        env=_env(tmp_path, RESUME_TAILOR_PUBLIC_PORT="8081"), timeout=60, check=False,
    )
    assert done.returncode == 1 and "RESUME_TAILOR_ACCESS_TEAM" in done.stderr


def test_one_process_answers_on_both_ports(tmp_path):
    private, public = _free_ports(2)
    env = _env(tmp_path, RESUME_TAILOR_PORT=str(private), RESUME_TAILOR_PUBLIC_PORT=str(public),
               RESUME_TAILOR_ACCESS_TEAM="friends", RESUME_TAILOR_ACCESS_AUD="this-app")
    link = subprocess.run(
        [sys.executable, "-c",
         "from resume_tailor.accounts import store\n"
         "print(store.issue(store.add_person('Ann', 'admin').id, 'signin'))"],
        capture_output=True, text=True, env=env, timeout=60, check=True,
    ).stdout.strip()
    server = subprocess.Popen(
        [sys.executable, "-m", "resume_tailor.web.serve"], env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        inside, outside = (httpx.Client(base_url=f"http://127.0.0.1:{port}")
                           for port in (private, public))
        for _ in range(300):
            assert server.poll() is None
            try:
                if inside.get("/api/health").status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(0.1)
        assert outside.get(f"/?t={link}").status_code == 403
        assert outside.get("/api/health").status_code == 403
        assert inside.get(f"/?t={link}").status_code == 303
        assert inside.get("/api/admin/people").json()[0]["name"] == "Ann"
        session = inside.cookies["rt_session"]
        refused = outside.get("/api/account", headers={"Cookie": f"rt_session={session}"})
        assert refused.status_code == 403
    finally:
        server.terminate()
        server.wait(timeout=20)
