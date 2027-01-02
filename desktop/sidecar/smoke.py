"""Smoke-test a built sidecar: startup, UI, adding the optional parts, exit with stdin.

    python desktop/sidecar/smoke.py desktop/sidecar/dist/resumetailor-server/resumetailor-server \\
        desktop/sidecar/dist/vertex

LibreOffice comes from its own site, as on a new computer without Word (about 370 MB).
Standard library only, so it runs before anything else is installed. Storage goes to a
throwaway folder, never the runner's real app-data folder.
"""

from __future__ import annotations

import functools
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path


def _call(port: str, token: str, path: str, method: str = "GET") -> dict:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/{path}", method=method, headers={"X-RT-Token": token}
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.loads(response.read())


def _add(port: str, token: str, name: str, seconds: int) -> str:
    """Add one part the way a person does, and wait for it; what is wrong, or ""."""
    _call(port, token, f"components/{name}", "POST")
    for _ in range(seconds):
        part = {p["id"]: p for p in _call(port, token, "components")["parts"]}[name]
        if part["error"]:
            return f"adding {name} failed: {part['error']}"
        if part["installed"] and part["state"] == "idle":
            return ""
        time.sleep(1)
    return f"adding {name} took too long"


def _add_libreoffice(port: str, token: str) -> str:
    if problem := _add(port, token, "libreoffice", 900):
        return problem
    made = _call(port, token, "pdf/test", "POST")
    return "" if made["ok"] and made["backend"] == "soffice" else f"no PDF: {made}"


def _add_vertex(port: str, token: str) -> str:
    """Add the libraries the way a person does; what is wrong, or "".

    The program tests them itself in a second process with the network blocked: LiteLLM
    loads its tokenizer late, which an import alone would not show."""
    try:
        _call(port, token, "vertex/models")
        return "the installer still contains the Vertex libraries"
    except urllib.error.HTTPError as exc:
        if exc.code != 409:
            return f"/api/vertex/models returned {exc.code} without the libraries"
    if problem := _add(port, token, "vertex", 300):
        return problem
    _call(port, token, "vertex/connection")
    if not _call(port, token, "vertex/models").get("models"):
        return "the Vertex model catalog is missing"
    return ""


def main(program: str, packs: str) -> int:
    pack = next(Path(packs).glob("ResumeTailor-vertex-*.zip"))
    files = functools.partial(http.server.SimpleHTTPRequestHandler, directory=packs)
    mirror = http.server.ThreadingHTTPServer(("127.0.0.1", 0), files)
    threading.Thread(target=mirror.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "RESUME_TAILOR_LOG_DIR": "off"}
        env["RESUME_TAILOR_PDF_BACKEND"] = "soffice"  # also where Word is installed
        env["RESUME_TAILOR_VERTEX_URL"] = f"http://127.0.0.1:{mirror.server_port}/{pack.name}"
        env["LOCALAPPDATA"] = tmp  # no `.env` of an app installed on this computer
        for var in ("DATA", "TEMPLATES", "OUTPUT", "CACHE", "COMPONENTS"):
            env[f"RESUME_TAILOR_{var}_DIR"] = str(Path(tmp) / var.lower())
        proc = subprocess.Popen(
            [program, "--exit-with-stdin"],
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        # A frozen build that never gets going must fail the job, not hang it.
        timer = threading.Timer(1500, proc.kill)
        timer.start()
        try:
            assert proc.stdout is not None and proc.stdin is not None
            ready = next((line for line in proc.stdout if line.startswith("READY ")), "")
            if not ready:
                print("the sidecar exited without a READY line", file=sys.stderr)
                return 1
            _, port, _token = ready.split()
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=10) as r:
                if r.status != 200:
                    print(f"/api/health returned {r.status}", file=sys.stderr)
                    return 1
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10) as r:
                if b'<div id="root"' not in r.read():
                    print("the web UI is not bundled", file=sys.stderr)
                    return 1
            if problem := _add_vertex(port, _token) or _add_libreoffice(port, _token):
                print(problem, file=sys.stderr)
                return 1
            proc.stdin.close()
            code = proc.wait(timeout=30)
            print(f"sidecar OK on port {port}; exited {code} after stdin closed")
            return code
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2]))
