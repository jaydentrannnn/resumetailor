"""Prove the persistent LibreOffice service matches one-shot conversion.

Build the image first: `docker build -t rt-office-test .`
Then: `python scripts/prove_office.py`

Every container and volume this script creates is named `rt-office-*` and removed
at the end. Other Docker objects are left alone.
"""

from __future__ import annotations

import os
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

IMAGE = "rt-office-test"
TARGET_DOCS = 200


def docker(*args: str, capture: bool = False) -> str | None:
    """Run one docker command. Raises if it fails. Returns stdout when asked."""
    result = subprocess.run(["docker", *args], check=True, text=True, capture_output=capture)
    return result.stdout.strip() if capture else None


def wait_healthy(office: str) -> None:
    """Block until the office container converts the health-check document."""
    deadline = time.time() + 90
    last = ""
    while time.time() < deadline:
        try:
            docker("exec", office, "/usr/bin/python3", "-m", "resume_tailor.office", "health")
            return
        except subprocess.CalledProcessError as exc:
            last = (exc.stderr or exc.stdout or str(exc)).strip()
            time.sleep(1)
    raise RuntimeError(f"Office container did not become healthy: {last}")


def prove() -> None:
    """Build nothing: use image `rt-office-test`, compare layouts, then soak 200 documents."""
    prefix = f"rt-office-{uuid.uuid4().hex[:10]}"
    volume = prefix + "-socket"
    common = [
        "--network=none",
        "--read-only",
        "--tmpfs=/tmp:rw,nosuid,nodev,size=512m,mode=1777",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--no-healthcheck",
    ]
    docker("volume", "create", volume)
    try:
        office = docker(
            "run",
            "-d",
            "--init",
            "--name",
            prefix + "-writer",
            *common,
            "--memory=1g",
            "-v",
            volume + ":/run/office",
            "-e",
            "PYTHONPATH=/app/src",
            IMAGE,
            "/usr/bin/python3",
            "-m",
            "resume_tailor.office",
            capture=True,
        )
        try:
            wait_healthy(office)
            docker(
                "run",
                "--rm",
                "--name",
                prefix + "-measure",
                *common,
                "-v",
                volume + ":/run/office:ro",
                IMAGE,
                "python",
                "scripts/prove_office.py",
                "measure",
            )
            usage = docker(
                "stats", "--no-stream", "--format", "{{.Name}} {{.MemUsage}}",
                office, capture=True,
            )
            print(usage)
        except Exception:
            docker("logs", "--tail", "40", office)
            raise
        finally:
            docker("rm", "-f", office)
    finally:
        docker("volume", "rm", volume)


def samples(folder: Path):
    """Yield cleaned copies of every bundled template and four synthetic resumes."""
    import docx

    from resume_tailor.document import default_templates, safe_docx

    for name in default_templates.names():
        path = folder / (name + ".docx")
        path.write_bytes(default_templates.build(name))
        yield safe_docx.alone(path, folder / ("sample-" + path.name))
    for size in (2, 6, 35, 80):
        doc = docx.Document()
        doc.add_heading("Experience", level=1)
        for i in range(size):
            doc.add_paragraph(
                f"Project {i + 1}. Built an inventory report and checked weekly deliveries "
                "against the warehouse records. " * (1 + i % 3),
                style="List Bullet",
            )
        path = folder / f"resume-{size}.docx"
        doc.save(path)
        yield safe_docx.alone(path, folder / ("sample-" + path.name))


def measure(folder: Path) -> None:
    """Compare one-shot and service layouts, then convert until 200 service documents."""
    from resume_tailor.document import render
    from resume_tailor.office import protocol

    documents = list(samples(folder))
    clock = time.perf_counter
    baseline, service = [], []
    key = "RESUME_TAILOR_OFFICE_SOCKET"
    converted = 0
    for path in documents:
        os.environ.pop(key, None)
        start = clock()
        expected = render.measure_detail(path)
        baseline.append(clock() - start)
        path.with_suffix(".pdf").unlink()
        os.environ[key] = protocol.SOCKET
        start = clock()
        actual = render.measure_detail(path)
        service.append(clock() - start)
        converted += 1
        print(path.stem, expected, actual, f"{baseline[-1]:.3f}s {service[-1]:.3f}s")
        if actual != expected:
            raise RuntimeError(f"Layout changed for {path.stem}")
    for label, times in [("one-shot", baseline), ("service", service)]:
        later = statistics.median(times[1:]) if len(times) > 1 else times[0]
        print(label, f"first {times[0]:.3f}s, later median {later:.3f}s")
    while converted < TARGET_DOCS - 3:
        render.to_pdf(documents[converted % len(documents)])
        converted += 1
    check_imports(documents[0], folder)
    converted += 3
    print(
        f"{converted} documents converted through the service "
        f"({TARGET_DOCS - 3} PDFs and 3 imports)"
    )


def check_imports(source: Path, folder: Path) -> None:
    """Turn one sample into .doc/.odt/.rtf and convert each back through the service."""
    import docx

    from resume_tailor.document import convert

    for ext in ("doc", "odt", "rtf"):
        made = convert._run_soffice(source, folder, convert._shared_profile(), target=ext)
        old = source.with_suffix("." + ext)
        if not old.exists():
            raise RuntimeError(made.stderr)
        converted = convert.to_docx(old, folder / "imports")
        if not any(p.text for p in docx.Document(converted).paragraphs):
            raise RuntimeError(f"Empty import from {ext}")
        print(ext, "import OK")


if __name__ == "__main__":
    if sys.argv[1:] == ["measure"]:
        with tempfile.TemporaryDirectory() as tmp:
            measure(Path(tmp))
    else:
        prove()
