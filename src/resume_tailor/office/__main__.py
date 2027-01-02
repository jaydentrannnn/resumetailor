"""Run the socket service, or exercise Writer with a tiny document."""

import sys

from . import protocol
from .service import serve

if sys.argv[1:] == ["health"]:
    protocol.request(protocol.SOCKET, protocol.RTF, rb"{\rtf1\ansi Health check}")
else:
    serve()
