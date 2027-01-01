"""Run IDs in requests: one that points outside the jobs folder is unknown, and nothing
outside is read, rewritten or deleted."""

from __future__ import annotations

import json
from urllib.parse import quote

import pytest

from resume_tailor import config

BAD_IDS = ["..", ".", "..\\..", "..\\..\\victim", "../../victim", "", " "]


@pytest.fixture
def victim(client, tmp_path):
    """A folder beside the output tree that looks like a finished run."""
    (config.OUTPUT_DIR / "jobs").mkdir()
    for folder in (tmp_path / "victim", config.OUTPUT_DIR):
        folder.mkdir(exist_ok=True)
        (folder / "run.json").write_text(
            json.dumps({"job_id": "x", "status": "succeeded", "created_at": "2026-01-01T00:00:00"}),
            encoding="utf-8",
        )
        for name in ("tailored.pdf", "tailored.docx", "packet.json", "jd.txt"):
            (folder / name).write_text("{}", encoding="utf-8")
    return tmp_path / "victim"


def _files(tmp_path):
    return {
        path.relative_to(tmp_path).as_posix(): path.read_bytes()
        for folder in ("victim", "output") for path in (tmp_path / folder).rglob("*")
        if path.is_file()
    }


@pytest.mark.parametrize("job_id", BAD_IDS)
def test_delete_leaves_everything_outside_a_run_alone(client, victim, tmp_path, job_id):
    c, q = client
    before = _files(tmp_path)
    res = c.post("/api/jobs/history/delete", json={"job_ids": [job_id]})
    assert res.status_code in (200, 404, 422)
    assert job_id not in (res.json().get("deleted") or [])
    assert q.remove_from_history(job_id) == "not found"
    absolute = str(victim)
    assert q.remove_from_history(absolute) == "not found"
    assert _files(tmp_path) == before


@pytest.mark.parametrize("job_id", ["..\\..\\victim", "..", "..\\..\\output"])
@pytest.mark.parametrize(("method", "suffix"), [
    ("get", ""), ("get", "/packet.json"), ("get", "/download.pdf"), ("get", "/download.docx"),
    ("get", "/preview.pdf"), ("post", "/packet/rebuild"), ("post", "/answer"),
    ("post", "/send-to-apply"), ("post", "/cover-letter"), ("post", "/expansion"),
])
def test_reading_routes_do_not_find_a_folder_outside(client, victim, tmp_path, method, suffix, job_id):
    c, _q = client
    before = _files(tmp_path)
    url = f"/api/jobs/{quote(job_id, safe='').replace('..', '%2E%2E')}{suffix}"
    body = {"question": "Why us?", "posting_url": "https://example.com/job/1", "company": "Acme"}
    res = c.get(url) if method == "get" else c.post(url, json=body)
    assert res.status_code in (404, 405), res.text[:200]
    assert _files(tmp_path) == before


def test_claim_check_for_an_outside_id_is_not_found(client, victim):
    c, _q = client
    res = c.post("/api/verify-claim", json={"job_id": "..\\..\\victim", "text": "Built an API"})
    assert res.status_code == 404
