"""The home server's half of the link, through its real routes (`web/routes/link.py`)."""

from __future__ import annotations

import hashlib
import io
import json
import threading
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from resume_tailor import config, workspace
from resume_tailor.apply.forms.submit_guard import AUTO_NOTE
from resume_tailor.apply.funnel import attempts, operations, store, store_models
from resume_tailor.link import models, server_side
from resume_tailor.pipeline.resume_quality import ResumeQuality, save
from resume_tailor.web.app import app

URL = "https://job-boards.greenhouse.io/acme/jobs/4242"
KEY = "greenhouse:acme:4242"
JD = "Backend engineer at Acme. You will build APIs in Python and SQL. " * 12


@pytest.fixture
def client(on_server, monkeypatch):
    entry = workspace.WorkspaceEntry(id="mine", label="My profile", created_at="")
    monkeypatch.setattr(config, "active_workspace_id", lambda: "mine")
    monkeypatch.setattr(workspace, "resolve", lambda _id: entry)
    return TestClient(app, headers=on_server.headers)


@pytest.fixture
def prepared(monkeypatch):
    """Every Prepare the routes start: (ids, force). None really runs."""
    started: list[tuple[list[str], bool]] = []
    monkeypatch.setattr(
        operations, "start",
        lambda request, **_: started.append((request.application_ids, request.force_prepare)),
    )
    return started


def _run(job_id: str, warnings: bool = False) -> None:
    folder = config.OUTPUT_DIR / "jobs" / job_id
    folder.mkdir(parents=True)
    (folder / "tailored.pdf").write_bytes(f"%PDF {job_id}".encode())
    (folder / "packet.json").write_text('{"fields": {"phone": "555-0100"}}', encoding="utf-8")
    (folder / "run.json").write_text(json.dumps({
        "job_id": job_id, "status": "succeeded",
        "report": {"out_path": r"C:\Users\me\out\tailored.docx", "calibration_source": "/data/c.json"},
    }), encoding="utf-8")
    quality = ResumeQuality(fill_ratio=0.5 if warnings else 0.9, fill_target=0.9)
    assert bool(quality.warnings) is warnings
    save(folder, quality)


def _row(name: str = "a", status: str = "ready", job_id: str | None = "run1", **extra):
    jd = config.application_output_dir(name) / "jd.txt"
    jd.parent.mkdir(parents=True, exist_ok=True)
    jd.write_text(JD, encoding="utf-8")
    row = store_models.Application(
        source="t", source_job_id=name, company="Acme", role="Engineer", job_id=job_id,
        canonical_key=f"greenhouse:acme:{name}", jd_text_path=str(jd), notes="private note", **extra,
    )
    store.set_status(row, status)
    return store.upsert(row)


def _ready(client) -> list[str]:
    return [item["server_id"] for item in client.get("/api/link/ready").json()["applications"]]


def _send(client, *changes, server_id="a", run_id="run1", first=0):
    """Send status changes as a laptop does: ``(status, note)`` or ``(status, note, at)``."""
    body = [
        {
            "change_id": models.change_id(first + index, status, at),
            "status": status, "at": at, "note": note,
        }
        for index, (status, note, at) in enumerate((*c, "2026-12-20T10:00:00+00:00")[:3] for c in changes)
    ]
    answer = client.post("/api/link/results", json={
        "results": [{"server_id": server_id, "run_id": run_id, "changes": body}]
    })
    assert answer.status_code == 200, answer.text
    return answer.json()["rows"][0]


# --- Only on a server --------------------------------------------------------------------


def test_an_ordinary_app_has_no_link_routes(client, monkeypatch):
    monkeypatch.delenv("RESUME_TAILOR_ROLE")
    assert client.get("/api/link/status").status_code == 404
    assert client.get("/api/link/ready").status_code == 404
    assert client.post("/api/link/check", json={"server_ids": []}).status_code == 404


def test_status_names_the_profile_and_reads_it_only_when_asked(client, monkeypatch):
    full = models.LinkStatus.model_validate(client.get("/api/link/status?content=true").json())
    assert full.content == models.Content()  # nothing in it yet, which is not "not asked"
    monkeypatch.setattr(server_side.copies, "read_all", lambda: pytest.fail("read it all"))
    monkeypatch.setattr(server_side, "ready", lambda: pytest.fail("looked at every run"))
    body = models.LinkStatus.model_validate(client.get("/api/link/status").json())
    assert (body.link_version, body.workspace_id, body.workspace_label, body.content) == (
        models.LINK_VERSION, "mine", "My profile", None
    )


def test_rows_the_server_never_had_cost_one_look_at_the_list(client, monkeypatch):
    _row("a", status="submitted")
    store.update("a", lambda app: store.add_source_ref(
        app, store_models.SourceRef(source="laptop", source_job_id="ext-a")))
    real, built = store.build_index, []
    monkeypatch.setattr(store, "build_index", lambda *a: built.append(1) or real(*a))
    asked = ["a", "ext-a", "greenhouse:acme:a", *(f"new-{n}" for n in range(50))]
    rows = client.post("/api/link/check", json={"server_ids": asked}).json()["rows"]
    assert [row["server_id"] for row in rows] == asked
    assert [row["status"] for row in rows if row["known"]] == ["submitted"] * 3
    assert len(built) == 1


def test_a_batch_makes_again_what_the_laptop_has(client, monkeypatch):
    """Through the real `operations.start`, which leaves such rows out of other batches."""
    asked = []

    def prepare(key, **_):
        asked.append(key)
        return store.get(key)

    monkeypatch.setattr(operations.daily, "prepare_application", prepare)
    monkeypatch.setattr(workspace, "load_settings", lambda *_a: {"defaults": {}})
    for name, run in (("a", "run1"), ("b", "run2")):
        _run(run)
        _row(name, job_id=run)
        server_side.take(name, run)
    _post(client, *(
        _posting(f"ext-{name}", row={"canonical_key": f"greenhouse:acme:{name}"},
                 prepare=True, force=True) for name in "ab"
    ))
    for thread in threading.enumerate():
        if thread.name.startswith("apply-prepare-"):
            thread.join(10)
    assert sorted(asked) == ["a", "b"]


# --- Ready applications ------------------------------------------------------------------


def test_an_application_is_offered_until_taken_and_again_with_a_newer_run(client):
    _run("run1")
    _row()
    offered = client.get("/api/link/ready").json()["applications"][0]
    taken = {"run_id": offered["run_id"], "revision": offered["revision"]}
    assert client.post("/api/link/applications/a/taken", json=taken).status_code == 200
    assert _ready(client) == []
    assert store.get("a").status == "ready" and store.get("a").link.taken_at

    # Edited after the laptop took it.
    (config.OUTPUT_DIR / "jobs" / "run1" / "tailored.pdf").write_bytes(b"%PDF with other words")
    assert _ready(client) == ["a"]

    _run("run2")
    store.patch("a", job_id="run2")
    assert _ready(client) == ["a"]


def test_only_finished_open_applications_are_offered(client):
    _run("run1")
    _run("flagged", warnings=True)
    _row("flagged", job_id="flagged")  # its warnings are read on the laptop
    _row("archived", archived_at="2026-12-01T00:00:00+00:00")
    _row("sent", status="submitted")
    _row("no-files", job_id="gone")
    _row("captured", status="jd_fetched", job_id=None)
    assert _ready(client) == ["flagged"]


def test_one_answer_is_limited_and_says_there_is_more(client, monkeypatch):
    monkeypatch.setattr(models, "MAX_ROWS", 2)
    _run("run1")
    for name in "abc":
        _row(name)
    body = client.get("/api/link/ready").json()
    assert len(body["applications"]) == 2 and body["more"] is True


def test_taking_an_unknown_application_is_refused(client):
    assert client.post("/api/link/applications/x/taken", json={"run_id": "r"}).status_code == 404


# --- The bundle --------------------------------------------------------------------------


def test_a_bundle_holds_the_run_without_private_details_or_paths(client):
    _run("run1")
    _row(fill={"filled": ["phone 555-0100"]}, error="private error")
    answer = client.get("/api/link/applications/a/bundle.zip")
    assert answer.status_code == 200
    with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    manifest = models.BundleManifest.model_validate_json(files.pop(models.BUNDLE_MANIFEST))
    assert manifest.files == {n: hashlib.sha256(c).hexdigest() for n, c in files.items()}
    assert set(files) == {"jd.txt", "run/tailored.pdf", "run/run.json", "run/quality.json"}
    assert files["jd.txt"].decode() == JD
    assert set(manifest.row) == set(models.ROW_FIELDS)
    report = json.loads(files["run/run.json"])["report"]
    assert report == {"out_path": "tailored.docx", "calibration_source": "c.json"}
    whole = b"".join(files.values()) + manifest.model_dump_json().encode()
    for private in (b"555-0100", b"private", b"Users", str(config.OUTPUT_DIR).encode()):
        assert private not in whole


def test_a_bundle_leaves_no_file_behind(client, monkeypatch, tmp_path):
    made = tmp_path / "temp"
    made.mkdir()
    monkeypatch.setattr(server_side.tempfile, "tempdir", str(made))
    _run("run1")
    _row()
    assert client.get("/api/link/applications/a/bundle.zip").status_code == 200
    assert list(made.iterdir()) == []


def test_an_unfinished_or_oversized_run_is_not_sent(client, monkeypatch):
    _row("b", job_id="gone")
    assert client.get("/api/link/applications/b/bundle.zip").status_code == 409
    assert client.get("/api/link/applications/nope/bundle.zip").status_code == 404
    _run("run1")
    _row()
    monkeypatch.setattr(models, "MAX_BUNDLE_FILES", 2)
    assert client.get("/api/link/applications/a/bundle.zip").status_code == 409


def test_an_id_with_a_slash_works(client):
    _run("run1")
    _row("acme/42")
    assert client.get("/api/link/applications/acme%2F42/bundle.zip").status_code == 200


# --- Results from the laptop -------------------------------------------------------------


def test_a_submission_is_recorded_with_its_time_and_how_it_was_sent(client):
    _run("run1")
    _row()
    row = _send(client, ("filling", ""), ("awaiting_review", ""), ("submitted", AUTO_NOTE))
    assert row["status"] == "submitted"
    app = store.get("a")
    assert app.archived_at and app.link.other_status == "submitted"
    assert [change.status for change in app.status_history] == ["ready", "submitted"]
    (attempt,) = app.attempts
    assert (attempt.method, attempt.confirmed) == ("auto", True)
    assert attempt.submitted_at == app.status_history[-1].at == "2026-12-20T10:00:00+00:00"
    assert "tailored.pdf" in attempt.files


def test_the_same_results_twice_change_nothing(client):
    _run("run1")
    _row()
    _send(client, ("submitted", "sent"))
    before = store.get("a")
    _send(client, ("submitted", "sent"))
    assert store.get("a") == before


def test_working_statuses_are_only_shown(client):
    _row()
    _send(client, ("filling", ""), ("fill_failed", "no network"))
    app = store.get("a")
    assert app.status == "ready" and app.link.other_status == "fill_failed"


def test_an_undone_submission_opens_the_row_again(client):
    _run("run1")
    _row()
    _send(client, ("submitted", "sent"))
    row = _send(client, ("ready", "undone"), first=1)
    app = store.get("a")
    assert row["status"] == app.status == "ready"
    assert app.archived_at is None and app.attempts[0].voided_at
    _send(client, ("submitted", "sent now"), first=2)
    assert store.get("a").status == "submitted" and len(store.get("a").attempts) == 2


def test_a_submission_undone_to_maybe_sent_is_followed(client):
    _run("run1")
    _row()
    _send(client, ("submit_unconfirmed", ""), ("submitted", "sent"))
    assert _send(client, ("submit_unconfirmed", "undone"), first=2)["status"] == "submit_unconfirmed"


def test_a_wrong_mark_is_corrected(client):
    _run("run1")
    _row()
    assert _send(client, ("rejected", ""))["status"] == "rejected"
    assert _send(client, ("ready", "my mistake"), first=1)["status"] == "ready"
    assert _send(client, ("rejected", ""), ("submitted", ""), first=2)["status"] == "submitted"


@pytest.mark.parametrize(("server", "laptop", "kept"), [
    ("skipped", "submitted", "submitted"),
    ("skipped", "submit_unconfirmed", "submit_unconfirmed"),
    ("submitted", "skipped", "submitted"),
    ("submitted", "interview", "interview"),
    ("rejected", "submitted", "rejected"),
    ("interview", "skipped", "interview"),
    ("interview", "ready", "interview"),
    ("skipped", "ready", "skipped"),
])
def test_when_both_sides_closed_the_row(client, server, laptop, kept):
    _run("run1")
    _row()
    store.update("a", lambda row: store.set_status(row, server, note="here"))
    assert _send(client, (laptop, "there"))["status"] == kept


def test_between_two_answers_the_later_one_wins(client):
    _run("run1")
    _row()
    store.update("a", lambda row: store.set_status(row, "interview"))  # dated now
    assert _send(client, ("rejected", "", "2026-01-01T00:00:00+00:00"))["status"] == "interview"
    assert _send(client, ("rejected", "", "2099-01-01T00:00:00+00:00"), first=1)["status"] == "rejected"
    assert store.get("a").status_history[-1].at < "2099"


def test_a_rejection_read_here_first_still_records_what_was_sent(client):
    _run("run1")
    _row()
    store.update("a", lambda row: store.set_status(row, "rejected", note="mail"))
    _send(client, ("submitted", AUTO_NOTE))
    app = store.get("a")
    assert app.status == "rejected"
    assert [attempt.method for attempt in app.attempts] == ["auto"]


def test_what_was_sent_is_the_laptops_run_not_a_newer_one(client):
    _run("run1")
    _run("run2")
    _row(job_id="run2")
    _send(client, ("submitted", "sent"), run_id="run1")
    app = store.get("a")
    assert app.job_id == "run1"
    sent = attempts.latest(app)
    assert sent.files["tailored.pdf"] == hashlib.sha256(b"%PDF run1").hexdigest()


@pytest.mark.parametrize("run_id", ["", "..", "../../secrets"])
def test_a_run_id_that_is_none_is_ignored(client, run_id):
    _run("run1")
    _row()
    _send(client, ("submitted", "sent"), run_id=run_id)
    assert store.get("a").job_id == "run1" and store.get("a").status == "submitted"


def test_a_sent_run_the_server_lacks_is_never_replaced_by_another(client):
    _run("run1")
    _row()
    _send(client, ("submitted", "sent"), run_id="only-on-the-laptop")
    sent = attempts.latest(store.get("a"))
    assert "tailored.pdf" not in sent.files and "laptop" in sent.error


def test_finishing_a_row_takes_it_from_a_running_prepare(client, monkeypatch):
    revoked = []
    monkeypatch.setattr(operations, "revoke", lambda key, reason: revoked.append(key))
    _row()
    _send(client, ("filling", ""))
    assert revoked == []
    _send(client, ("skipped", ""), first=1)
    assert revoked == ["a"]


def test_one_bad_row_never_holds_up_the_others(client, monkeypatch):
    _run("run1")
    _row("a")
    _row("b")
    real = store.update

    def update(key, mutate):
        if key == "a":
            raise OSError("disk")
        return real(key, mutate)

    monkeypatch.setattr(store, "update", update)
    change = {"change_id": "0", "status": "skipped", "at": "2026-12-20T10:00:00+00:00"}
    rows = client.post("/api/link/results", json={"results": [
        {"server_id": name, "changes": [change]} for name in ("a", "gone", "b")
    ]}).json()["rows"]
    assert [(row["server_id"], row["known"], row["status"]) for row in rows] == [
        ("gone", False, None), ("b", True, "skipped")
    ]


def test_check_says_where_each_row_stands(client):
    _row(error="could not read the page")
    rows = client.post("/api/link/check", json={"server_ids": ["a", "gone"]}).json()["rows"]
    assert rows[0]["status"] == "ready" and rows[0]["error"] == "could not read the page"
    assert rows[1] == models.ServerRow(server_id="gone", known=False).model_dump(mode="json")


# --- Postings from the laptop ------------------------------------------------------------


def _posting(laptop_id="ext-1", **extra):
    row = {
        "source": "extension", "source_job_id": laptop_id, "company": "Acme", "role": "Engineer",
        "posting_url": URL, "final_url": URL, "ats": "greenhouse", "canonical_key": KEY,
    }
    return {"laptop_id": laptop_id, "row": row | extra.pop("row", {}), "jd_text": JD, **extra}


def _post(client, *postings):
    answer = client.post("/api/link/postings", json={"postings": list(postings)})
    assert answer.status_code == 200, answer.text
    return answer.json()["results"]


def test_a_captured_posting_is_tracked_and_prepared(client, prepared):
    (result,) = _post(client, _posting(prepare=True))
    assert (result["server_id"], result["status"], result["error"]) == ("ext-1", "jd_fetched", "")
    app = store.get(KEY)
    assert app.company == "Acme" and "Backend engineer" in Path(app.jd_text_path).read_text("utf-8")
    assert prepared == [(["ext-1"], False)]


def test_only_posting_details_are_read_from_the_laptop(client, prepared):
    _post(client, _posting(row={
        "status": "submitted", "jd_text_path": "C:/secrets", "job_id": "x", "notes": "n", "fill": {},
    }))
    app = store.get("ext-1")
    assert (app.status, app.job_id, app.notes, app.fill) == ("jd_fetched", None, "", None)
    assert app.jd_text_path != "C:/secrets"


def test_a_posting_the_server_found_itself_is_the_same_row(client, prepared):
    _row("uuid-from-a-list", status="discovered", job_id=None)
    store.patch("uuid-from-a-list", canonical_key=KEY, jd_text_path=None)
    (result,) = _post(client, _posting(prepare=True))
    assert result["server_id"] == "uuid-from-a-list" and len(store.load_all()) == 1
    assert store.get("ext-1").source_job_id == "uuid-from-a-list"  # known by either id now
    assert store.get(KEY).jd_text_path and prepared == [(["uuid-from-a-list"], False)]


def test_another_sources_job_with_the_same_number_is_a_different_row(client, prepared):
    _row("42", status="discovered")
    (result,) = _post(client, _posting("42"))
    assert store.get(KEY).source == "extension" and len(store.load_all()) == 2
    assert result["status"] == "jd_fetched"


def test_a_closed_row_is_reported_and_left_alone(client, prepared):
    _row("a", status="submitted")
    (result,) = _post(client, _posting(row={"canonical_key": "greenhouse:acme:a"}, prepare=True))
    assert (result["server_id"], result["status"]) == ("a", "submitted") and prepared == []


def test_preparing_undoes_the_servers_own_screen_out(client, prepared):
    _row("a", status="screened_out", job_id=None)
    assert store.get("a").archived_at
    _post(client, _posting(row={"canonical_key": "greenhouse:acme:a"}, prepare=True))
    assert store.get("a").archived_at is None and prepared == [(["a"], False)]


def test_a_finished_resume_is_made_again_only_when_asked(client, prepared):
    _run("run1")
    _row()
    posting = _posting(row={"canonical_key": "greenhouse:acme:a"}, prepare=True)
    _post(client, posting)
    assert prepared == []
    _post(client, posting | {"force": True})
    assert prepared == [(["a"], True)]


def test_a_prepare_asked_while_the_server_is_busy_starts_later(client, monkeypatch):
    def busy(request, **_):
        raise RuntimeError("Another Apply workflow is already running")

    monkeypatch.setattr(operations, "start", busy)
    again, tracked = _post(
        client, _posting(prepare=True, force=True),
        _posting("ext-2", row={"canonical_key": "greenhouse:acme:2"}),
    )
    assert (again["error"], tracked["error"]) == ("", "")

    started = []
    monkeypatch.setattr(
        operations, "start", lambda r, **_: started.append((r.application_ids, r.force_prepare))
    )
    server_side.start_wanted()
    server_side.start_wanted()
    assert started == [(["ext-1"], True)]  # once, and only the one that asked


def test_a_row_finished_on_the_laptop_is_not_prepared_later(client, monkeypatch, prepared):
    monkeypatch.setattr(operations, "row_busy", lambda _id: True)
    _post(client, _posting(prepare=True))
    monkeypatch.setattr(operations, "row_busy", lambda _id: False)
    _send(client, ("skipped", ""), server_id="ext-1")
    server_side.start_wanted()
    assert prepared == [] and store.get("ext-1").link.wanted == ""


@pytest.mark.parametrize("server", [True, False])
def test_only_a_servers_scheduler_starts_them(request, monkeypatch, server):
    import threading

    from resume_tailor.web import app as web_app

    if server:
        request.getfixturevalue("on_server")
    calls = []
    monkeypatch.setattr(server_side, "start_wanted", lambda: calls.append("wanted"))
    monkeypatch.setattr(web_app, "_apply_scheduler_tick", lambda: calls.append("nightly"))
    stop = threading.Event()
    stop.set()
    web_app._apply_scheduler_loop(stop)
    assert calls == (["wanted", "nightly"] if server else ["nightly"])


def test_a_posting_that_makes_no_sense_is_refused_alone(client, prepared):
    bad, short, good = _post(
        client, {"laptop_id": "bad", "row": {"source": 1}},
        _posting("short", row={"canonical_key": "k:1"}) | {"jd_text": "Too short."}, _posting(),
    )
    assert bad["server_id"] == short["server_id"] == "" and bad["error"] and short["error"]
    assert good["server_id"] == "ext-1" and len(store.load_all()) == 1
