"""Run a home server: ``python -m resume_tailor.web.serve``.

One process, because the app keeps its work in memory (`web/jobs.py`), and up to two
ports: ``RESUME_TAILOR_PORT`` (8080) is the private one, with the admin page, and
``RESUME_TAILOR_PUBLIC_PORT``, if set, is the one for the Cloudflare tunnel, where
`web/access.py` checks every request. Which port a request arrived at is how
`web/security.py` tells them apart.
"""

from __future__ import annotations

import os
import socket
import sys

import uvicorn

from resume_tailor.web import access


def _listen(port: int) -> socket.socket:
    listening = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform != "win32":  # there it would let another program take the port too
        listening.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listening.bind((os.environ.get("RESUME_TAILOR_BIND", "0.0.0.0"), port))  # noqa: S104
    return listening


def main() -> int:
    try:
        access.check_settings()
    except access.Misconfigured as exc:
        print(exc, file=sys.stderr)
        return 1
    ports = [int(os.environ.get("RESUME_TAILOR_PORT", "8080")), access.public_port()]
    # A sign-in link carries its token in the address, so requests are not logged.
    server = uvicorn.Server(uvicorn.Config(
        "resume_tailor.web.app:app", access_log=False, proxy_headers=False,
    ))
    server.run(sockets=[_listen(port) for port in ports if port is not None])
    return 0 if server.started else 1


if __name__ == "__main__":
    raise SystemExit(main())
