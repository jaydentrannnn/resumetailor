"""No UNO or external processes are needed for the office boundary."""

import os
import socket
import struct
import tempfile
import threading
import time
from contextlib import closing

import pytest

from resume_tailor.document import convert
from resume_tailor.office import protocol as wire
from resume_tailor.office import service


@pytest.mark.parametrize("reply, code, size", [
    (False, wire.PDF, 0), (False, wire.RTF, wire.MAX_INPUT + 1), (False, 252, 1),
    (True, wire.OK, wire.MAX_OUTPUT + 1), (True, wire.ERROR, wire.MAX_ERROR + 1),
    (True, 99, 1),
])
def test_bad_header_refused_before_reading_body(reply, code, size):
    sender, receiver = socket.socketpair()
    with sender, receiver:
        sender.sendall(struct.pack("!BI", code, size))
        with pytest.raises(RuntimeError, match="Invalid office message"):
            wire.receive(receiver, reply=reply, timeout=1)


def test_short_read_and_timeout():
    sender, receiver = socket.socketpair()
    with sender, receiver:
        with pytest.raises(TimeoutError):
            wire.receive(receiver, reply=False, timeout=0.01)
        sender.sendall(struct.pack("!BI", wire.PDF, 4) + b"xx")
        sender.close()
        with pytest.raises(ConnectionError):
            wire.receive(receiver, reply=False, timeout=1)


class FakeWriter:
    def __init__(self, outcomes):
        self.outcomes = outcomes
        self.closed = False
        self.calls = []

    def convert(self, kind, data):
        assert not self.closed
        self.calls.append((kind, data))
        value = self.outcomes.pop(0)
        if isinstance(value, Exception):
            raise value
        return value

    def close(self):
        self.closed = True


def fake_processes(monkeypatch, *outcomes):
    processes = []
    results = list(outcomes)

    def start():
        processes.append(FakeWriter(results))
        return processes[-1]

    monkeypatch.setattr(service, "Worker", start)
    return processes


@pytest.mark.parametrize("failure", [TimeoutError(), ConnectionResetError(), RuntimeError()])
def test_crash_or_timeout_retries_identical_bytes_once(monkeypatch, failure):
    processes = fake_processes(monkeypatch, failure, b"%PDF-1.7")
    client, server = socket.socketpair()
    with closing(service.Office()) as office, client:
        wire.send(client, wire.PDF, b"input")
        service.handle(server, office)
        assert wire.receive(client, reply=True, timeout=1) == (wire.OK, b"%PDF-1.7")
        first, second = processes
        assert first.closed and not second.closed
        assert first.calls == second.calls == [(wire.PDF, b"input")]


def test_second_failure_returns_error_and_next_call_gets_new_process(monkeypatch):
    processes = fake_processes(monkeypatch, BrokenPipeError(), TimeoutError(), b"result")
    with closing(service.Office()) as office:
        client, server = socket.socketpair()
        with client:
            wire.send(client, wire.DOC, b"input")
            service.handle(server, office)
            code, message = wire.receive(client, reply=True, timeout=1)
            assert code == wire.ERROR and b"timed out twice" in message
        assert len(processes) == 2 and all(p.closed for p in processes)
        assert office.convert(wire.ODT, b"other") == b"result"
        assert len(processes) == 3


def test_recycle_between_documents(monkeypatch):
    processes = fake_processes(monkeypatch, b"one", b"two", b"three")
    monkeypatch.setattr(service, "RECYCLE", 2)
    with closing(service.Office()) as office:
        assert office.convert(wire.PDF, b"a") == b"one"
        assert office.convert(wire.PDF, b"b") == b"two"
        assert len(processes) == 1
        assert office.convert(wire.PDF, b"c") == b"three"
        assert len(processes) == 2 and processes[0].closed


@pytest.fixture
def address():
    """A socket's path may have about 100 characters, and a Mac's own temp folder is longer."""
    if not hasattr(socket, "AF_UNIX"):
        pytest.skip("Unix sockets")
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        yield f"{folder}/s"


def test_a_service_that_is_starting_again_is_waited_for(address, monkeypatch):
    monkeypatch.setattr(wire, "sleep", lambda _s: None)

    def serve():
        for reply in (None, b"%PDF-1"):
            with socket.socket(socket.AF_UNIX) as listener:
                listener.bind(address)
                listener.listen()
                conn, _ = listener.accept()
                with conn:
                    wire.receive(conn, reply=False, timeout=5)
                    if reply:
                        wire.send(conn, wire.OK, reply)
            os.unlink(address)

    thread = threading.Thread(target=serve)
    thread.start()
    assert wire.request(address, wire.PDF, b"PK") == b"%PDF-1"
    thread.join()


def test_a_large_document_waits_while_the_service_is_busy(address, monkeypatch):
    monkeypatch.setattr(wire, "_CONNECT", 0.1)
    large = b"PK" * (2 << 20)
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(address)
        listener.listen()

        def serve():
            conn, _ = listener.accept()
            time.sleep(0.5)  # the document before it
            with conn:
                assert wire.receive(conn, reply=False, timeout=5) == (wire.PDF, large)
                wire.send(conn, wire.OK, b"%PDF-1")

        thread = threading.Thread(target=serve)
        thread.start()
        assert wire.request(address, wire.PDF, large) == b"%PDF-1"
        thread.join()


def test_dead_service_degrades_instead_of_local_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("RESUME_TAILOR_OFFICE_SOCKET", "missing.sock")
    monkeypatch.setattr(wire, "RESTART", 0)
    source = tmp_path / "in.docx"
    source.write_bytes(b"input")
    with pytest.raises(RuntimeError, match="service unavailable"):
        convert.convert(source, tmp_path / "out.pdf", backend="soffice")


@pytest.mark.parametrize("suffix,kind", [(".doc", wire.DOC), (".odt", wire.ODT), (".rtf", wire.RTF)])
def test_old_formats_only_in_container(on_server, tmp_path, monkeypatch, suffix, kind):
    src = tmp_path / ("input" + suffix)
    src.write_bytes(b"old")
    monkeypatch.delenv("RESUME_TAILOR_OFFICE_SOCKET", raising=False)
    with pytest.raises(RuntimeError, match="Save this file"):
        convert.to_docx(src, tmp_path)
    monkeypatch.setenv("RESUME_TAILOR_OFFICE_SOCKET", "office.sock")

    def request(address, code, data):
        assert (address, code, data) == ("office.sock", kind, b"old")
        return b"converted"

    monkeypatch.setattr(wire, "request", request)
    assert convert.to_docx(src, tmp_path).read_bytes() == b"converted"


def test_pdf_service_gets_clean_copy_under_lock(on_server, tmp_path, monkeypatch):
    monkeypatch.setenv("RESUME_TAILOR_OFFICE_SOCKET", "office.sock")
    source = tmp_path / "input.docx"
    source.write_bytes(b"original")

    def clean(src, target):
        assert src == source
        target.write_bytes(b"clean")
        return target

    def request(address, code, data):
        assert convert._CONVERSION_LOCK.locked()
        assert (address, code, data) == ("office.sock", wire.PDF, b"clean")
        return b"pdf"

    monkeypatch.setattr(convert.safe_docx, "alone", clean)
    monkeypatch.setattr(wire, "request", request)
    target = convert.convert(source, tmp_path / "different.pdf", backend="soffice")
    assert target.read_bytes() == b"pdf"
    assert not convert._CONVERSION_LOCK.locked()
