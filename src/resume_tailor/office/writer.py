"""One private Writer, reachable only over a local UNO pipe."""

import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import uno

from . import protocol as wire

_FILTERS = {
    wire.PDF: "Office Open XML Text",
    wire.DOC: "MS Word 97",
    wire.ODT: "writer8",
    wire.RTF: "Rich Text Format",
}
_SIGNATURES = {
    wire.PDF: b"PK\x03\x04",
    wire.DOC: b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",
    wire.ODT: b"PK\x03\x04",
    wire.RTF: rb"{\rtf",
}


def properties(**values):
    """UNO PropertyValue tuple for the given names."""
    result = []
    for name, value in values.items():
        prop = uno.createUnoStruct("com.sun.star.beans.PropertyValue")
        prop.Name, prop.Value = name, value
        result.append(prop)
    return tuple(result)


def connect():
    """Start one hidden LibreOffice and return its desktop, or fail within 30 seconds."""
    pipe = f"pipe,name=writer{os.getpid()};urp;"
    profile = Path(tempfile.gettempdir()) / "profile"
    proc = subprocess.Popen([
        "soffice", f"-env:UserInstallation={profile.as_uri()}", "--headless",
        "--norestore", "--nodefault", "--nofirststartwizard", f"--accept={pipe}",
    ])
    local = uno.getComponentContext()
    resolver = local.ServiceManager.createInstanceWithContext(
        "com.sun.star.bridge.UnoUrlResolver", local
    )
    deadline = time.monotonic() + 30
    while proc.poll() is None and time.monotonic() < deadline:
        try:
            context = resolver.resolve(f"uno:{pipe}StarOffice.ComponentContext")
        except Exception:
            time.sleep(0.05)
            continue
        return context.ServiceManager.createInstanceWithContext(
            "com.sun.star.frame.Desktop", context
        )
    proc.kill()
    raise RuntimeError("Writer exited during startup.")


def convert(desktop, kind: int, data: bytes) -> bytes:
    """Open `data` hidden and read-only, export it, then delete the work files."""
    if not data.startswith(_SIGNATURES[kind]):
        raise RuntimeError("Unexpected file type.")
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / ("input" + wire.SUFFIXES[kind])
        source.write_bytes(data)
        options = properties(
            Hidden=True, ReadOnly=True, Silent=True, AsTemplate=False,
            FilterName=_FILTERS[kind],
            MacroExecutionMode=uno.getConstantByName(
                "com.sun.star.document.MacroExecMode.NEVER_EXECUTE"
            ),
            UpdateDocMode=uno.getConstantByName("com.sun.star.document.UpdateDocMode.NO_UPDATE"),
        )
        doc = desktop.loadComponentFromURL(source.as_uri(), "_blank", 0, options)
        if doc is None:
            raise RuntimeError("Writer could not open the document.")
        try:
            if not doc.supportsService("com.sun.star.text.TextDocument"):
                raise RuntimeError("Expected a text document.")
            pdf = kind == wire.PDF
            target = Path(folder) / ("output.pdf" if pdf else "output.docx")
            export = properties(FilterName="writer_pdf_Export" if pdf else _FILTERS[wire.PDF])
            doc.storeToURL(target.as_uri(), export)
        finally:
            doc.close(True)
        if not 0 < target.stat().st_size <= wire.MAX_OUTPUT:
            raise RuntimeError("Invalid output size.")
        return target.read_bytes()


def main():
    """Serve conversion requests from the supervisor until the socket closes."""
    with socket.socket(fileno=int(sys.argv[1])) as conn:
        desktop = connect()
        while True:
            conn.settimeout(None)
            if not conn.recv(1, socket.MSG_PEEK):
                return
            kind, data = wire.receive(conn, reply=False, timeout=5)
            try:
                result = convert(desktop, kind, data)
            except Exception:
                # Never send UNO diagnostics, document contents or paths to the caller.
                wire.send(conn, wire.ERROR, b"Writer could not convert the document.")
                return
            wire.send(conn, wire.OK, result)
            del data, result


if __name__ == "__main__":
    main()
