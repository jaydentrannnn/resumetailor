"""Supervise UNO outside its process group. A hung native call cannot stop the timer."""

import os
import signal
import socket
import subprocess
import sys
import tempfile
from contextlib import suppress
from pathlib import Path
from time import monotonic

from . import protocol as wire

RECYCLE = 100


class Worker:
    """One Writer child process and the socket used to talk to it."""

    def __init__(self):
        """Start the Writer process in its own session, with a private temp folder."""
        self.folder = tempfile.TemporaryDirectory()
        self.conn, child = socket.socketpair()
        try:
            with child:
                self.process = subprocess.Popen(
                    [sys.executable, "-m", "resume_tailor.office.writer", str(child.fileno())],
                    start_new_session=True,
                    pass_fds=(child.fileno(),),
                    env={**os.environ, "TMPDIR": self.folder.name, "HOME": self.folder.name},
                )
        except OSError:
            self.conn.close()
            self.folder.cleanup()
            raise

    def convert(self, kind: int, data: bytes) -> bytes:
        """Send one document to Writer and wait up to the conversion time limit."""
        start = monotonic()
        self.conn.settimeout(wire.TIMEOUT)
        wire.send(self.conn, kind, data)
        code, result = wire.receive(
            self.conn, reply=True, timeout=wire.TIMEOUT - (monotonic() - start)
        )
        if code == wire.ERROR:
            raise RuntimeError(result.decode("utf-8", "replace"))
        return result

    def close(self):
        """Kill Writer and its LibreOffice, then delete the work folder."""
        self.conn.close()
        with suppress(ProcessLookupError):
            os.killpg(self.process.pid, signal.SIGKILL)
        self.process.wait()
        self.folder.cleanup()


class Office:
    """The live Writer, recycled after crashes, timeouts, and a fixed document count."""

    def __init__(self):
        """No Writer is started until the first conversion."""
        self.worker = None
        self.count = 0

    def close(self):
        """Stop the current Writer if one is running."""
        if self.worker is not None:
            self.worker.close()
            self.worker = None
            self.count = 0

    def convert(self, kind: int, data: bytes) -> bytes:
        """Convert once, restarting Writer and retrying the same bytes after a failure."""
        if self.count >= RECYCLE:
            self.close()
        for attempt in range(2):
            try:
                if self.worker is None:
                    self.worker = Worker()
                result = self.worker.convert(kind, data)
                self.count += 1
                return result
            except (OSError, RuntimeError) as exc:
                self.close()
                if attempt:
                    reason = "timed out" if isinstance(exc, TimeoutError) else "failed"
                    raise RuntimeError(
                        f"LibreOffice {reason} twice. Check the file and try again."
                    ) from exc


def handle(conn: socket.socket, office: Office) -> None:
    """Read one request, convert it, and write one reply. Drops a broken connection."""
    with conn, suppress(OSError):
        try:
            kind, data = wire.receive(conn, reply=False, timeout=5)
            result = office.convert(kind, data)
        except RuntimeError as exc:
            wire.send(conn, wire.ERROR, str(exc).encode()[:wire.MAX_ERROR])
        else:
            wire.send(conn, wire.OK, result)


def serve():
    """Listen on the shared Unix socket and convert one document at a time."""
    office = Office()
    with socket.socket(socket.AF_UNIX) as listener:
        Path(wire.SOCKET).unlink(missing_ok=True)
        listener.bind(wire.SOCKET)
        os.chmod(wire.SOCKET, 0o600)
        listener.listen(8)
        try:
            while True:
                conn, _ = listener.accept()
                handle(conn, office)
        finally:
            office.close()
