"""One request and reply per connection. Neither side accepts a path or an option."""

import socket
import struct
from pathlib import Path
from time import monotonic, sleep

SOCKET = "/run/office/convert.sock"
TIMEOUT = 45
_CONNECT = 5
#: How long a caller waits for one document: the service tries it twice.
_WAIT = 2 * TIMEOUT + 10
#: How long a caller waits for a service that Docker is starting again.
RESTART = 20
MAX_INPUT = 16 << 20
MAX_OUTPUT = 32 << 20
MAX_ERROR = 512
PDF, DOC, ODT, RTF = range(4)
SUFFIXES = {PDF: ".docx", DOC: ".doc", ODT: ".odt", RTF: ".rtf"}
OK, ERROR = range(2)
_HEADER = struct.Struct("!BI")


def send(conn: socket.socket, code: int, data: bytes) -> None:
    """Write one header and payload. `code` is a kind or a reply status."""
    conn.sendall(_HEADER.pack(code, len(data)))
    conn.sendall(data)


def receive(conn: socket.socket, *, reply: bool, timeout: float) -> tuple[int, bytes]:
    """Read one bounded message. Refuses a bad code or length before the body."""
    deadline = monotonic() + timeout

    def read(count: int) -> bytes:
        """Read exactly `count` bytes or raise when the deadline or peer ends."""
        data = bytearray()
        while len(data) < count:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError
            conn.settimeout(remaining)
            block = conn.recv(count - len(data))
            if not block:
                raise ConnectionError("Office connection closed before the file arrived.")
            data.extend(block)
        return bytes(data)

    code, length = _HEADER.unpack(read(_HEADER.size))
    if reply:
        limit = {OK: MAX_OUTPUT, ERROR: MAX_ERROR}.get(code)
    else:
        limit = MAX_INPUT if code in SUFFIXES else None
    if limit is None or not 0 < length <= limit:
        raise RuntimeError("Invalid office message or file too large.")
    return code, read(length)


def request(address: str, kind: int, data: bytes) -> bytes:
    """Send one document to the office socket and return the converted bytes."""
    if not 0 < len(data) <= MAX_INPUT or kind not in SUFFIXES:
        raise RuntimeError("Unsupported or empty office file, or larger than 16 MiB.")
    if not hasattr(socket, "AF_UNIX"):
        raise RuntimeError("LibreOffice service unavailable. Unix sockets are required.")
    until = monotonic() + RESTART
    while True:
        try:
            with socket.socket(socket.AF_UNIX) as conn:
                conn.settimeout(_CONNECT)
                conn.connect(address)
                # The service reads a document only after the one before it is finished.
                conn.settimeout(_WAIT)
                send(conn, kind, data)
                code, result = receive(conn, reply=True, timeout=_WAIT)
            break
        except OSError as exc:
            gone = isinstance(exc, (ConnectionError, FileNotFoundError))
            if not gone or monotonic() >= until:
                raise RuntimeError(f"LibreOffice service unavailable ({exc}).") from exc
            sleep(0.5)
    if code == ERROR:
        raise RuntimeError(result.decode("utf-8", "replace"))
    if not result.startswith(b"%PDF-" if kind == PDF else b"PK\x03\x04"):
        raise RuntimeError("LibreOffice returned an invalid document.")
    return result


def convert(address: str, source: Path, target: Path) -> None:
    """Convert `source` through the office socket and write the result to `target`."""
    kind = next((k for k, ext in SUFFIXES.items() if ext == source.suffix.lower()), None)
    if kind is None:
        raise RuntimeError("Unsupported office file type.")
    try:
        with source.open("rb") as stream:
            result = request(address, kind, stream.read(MAX_INPUT + 1))
        target.write_bytes(result)
    except OSError as exc:
        raise RuntimeError(f"Could not read or write the office document ({exc}).") from exc
