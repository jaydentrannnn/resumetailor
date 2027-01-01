"""Two accounts on a disposable server. IDs and file names are safe to echo.
The private marker appears only in content, never in Bob's requests.
"""

import io
import logging
import os
import socket
import traceback
import zipfile
from contextlib import nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

import anyio
import pytest
from fastapi.testclient import TestClient

from resume_tailor import accounts, app_settings, config, workspace
from resume_tailor.accounts import acting, fence
from resume_tailor.accounts import store as people
from resume_tailor.apply.answers import answer_memory, hybrid_resolver, profile
from resume_tailor.apply.forms import submit_guard
from resume_tailor.apply.funnel import (
    mail_imap,
    mail_inbox,
    mail_store,
    mail_sync,
    operations,
    outcomes,
    packet,
    store,
    store_models,
)
from resume_tailor.content import evidence_store, libraries, library_models, resume_versions
from resume_tailor.document import (
    cover_settings,
    render,
    template_adjust,
    template_analyze,
    template_build,
    template_profile,
    thumbnails,
)
from resume_tailor.infra import appearance, llm, logs, model_queue, secret_store
from resume_tailor.pipeline import jd, resume_quality
from resume_tailor.pipeline.events import ProgressEvent
from resume_tailor.research import company_store, pay_import
from resume_tailor.web import (
    adjust_preview,
    job_outputs,
    job_store,
    job_types,
    jobs,
    schemas,
    skill_refresh,
    template_library_store,
    template_preview,
    template_uploads,
)
from resume_tailor.web.app import app
from resume_tailor.web.routes import applications, mail_messages, resume
from tests.fixtures import _docx_bytes, _full_featured_resume, synthetic_resume

# Capture before tests/conftest.py's desktop fixtures redirect these to *shared* paths.
_REAL = [
    (module, name, getattr(module, name))
    for module, name in (
        (workspace, "bootstrap"),
        (app_settings, "path"),
        (libraries, "store_root"),
        (hybrid_resolver, "_choices_path"),
        (submit_guard, "pause_path"),
        (model_queue, "queue"),
        (model_queue, "settings_path"),
        (job_store, "folder"),
        (pay_import, "datasets_dir"),
        (company_store, "research_dir"),
        (evidence_store, "path"),
    )
]
REAL_REFRESH = skill_refresh.schedule
PRIVATE = "ZinniaQuartz"
ACCENT = "#ab19e7"
STAMP = "submit-20261201T120000Z"
KEY = "GEMINI_API_KEY"


@dataclass
class Person:
    id: str
    headers: dict[str, str]
    mark: str
    app: str
    sent: str
    run: str
    folder: Path
    posting: Path


def _run(person, document):
    folder = person.folder
    folder.mkdir(parents=True)
    job = job_types.Job(
        job_id=person.run,
        workspace_id=config.active_workspace_id(),
        status="succeeded",
        jd_text=person.mark,
        settings=schemas.JobSettings(),
        out_dir=folder,
        metadata=schemas.RunMetadata(company=person.mark, source_job_id=person.app),
        report=schemas.RunReportOut(
            title=person.mark + "Role",
            seniority="entry",
            coverage_matched=0,
            coverage_total=0,
            missing_must_haves=[],
            unmatched_canonicals=[],
            model="stub",
            semantic_used=False,
            bullets_selected=0,
            bullets_total=0,
            experience=[],
            projects=[],
            dropped=[],
            pages=1,
            pages_are_estimated=True,
            iterations=1,
            widows_repaired=0,
            widows_remaining=0,
            verbs_diversified=0,
            verb_collisions_remaining=0,
            warnings=[],
            out_path=str(folder / "tailored.docx"),
            pdf_backend="soffice",
            calibration_source="fallback",
        ),
    )
    job_outputs._persist_run_record(job)
    for stem in ("tailored", "cover"):
        (folder / f"{stem}.pdf").write_bytes(f"%PDF-1.4 {person.mark}{stem}".encode())
        (folder / f"{stem}.docx").write_bytes(document)
    for name in ("jd.txt", "cover.md", "skills.md", "expansion.md"):
        (folder / name).write_text(person.mark + name)
    resume_quality.save(folder, resume_quality.ResumeQuality(fill_ratio=0.9, fill_target=0.9))
    packet.write_packet(person.run)


def seed_account(person_id, headers, mark):
    short = person_id[:10]
    run = "ab" + short
    person = Person(
        person_id,
        headers,
        mark,
        "ready-" + short,
        "sent-" + short,
        run,
        config.OUTPUT_DIR / "jobs" / run,
        config.application_output_dir("ready-" + short) / "jd.txt",
    )
    master = synthetic_resume()
    master.contact.name = mark + "Resume"
    master.experience[0].company = mark + "Employer"
    resume._write_master_resume(master, mark + "Version")
    transcript = applications._document_file("transcript")
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_bytes(f"%PDF {mark}Transcript".encode())
    profile.save_profile(
        profile.ApplicantProfile(first_name=mark + "Applicant", transcript_path=str(transcript))
    )
    _run(person, _docx_bytes(lambda d: d.add_paragraph(mark + "Document")))
    for key in (person.app, person.sent):
        posting = config.application_output_dir(key) / "jd.txt"
        posting.parent.mkdir(parents=True, exist_ok=True)
        posting.write_text(mark + "Posting")
        row = store_models.Application(
            source="test",
            source_job_id=key,
            company=mark + "Company",
            role="Engineer",
            canonical_key="test:" + key,
            job_id=run,
            notes=mark + "Notes",
            jd_text_path=str(posting),
            posting_url=f"https://example.invalid/{key}",
        )
        store.set_status(row, "ready")
        if key == person.sent:
            row.fill = store_models.FillResult(
                review_snapshot_id=short,
                long_text_answers={"Why?": mark + "Answer"},
                diagnostics={"corrections": [{"label": mark + "Correction", "key": "role"}]},
                confirmation=mark + "Confirmation",
            )
            (posting.parent / "fill.json").write_text(row.fill.model_dump_json())
            (posting.parent / STAMP).mkdir()
            (posting.parent / STAMP / "after.json").write_text(row.fill.model_dump_json())
            store.set_status(row, "submitted")
            outcomes.add_event(row, "assessment", note=mark + "Event")
            assert row.attempts[0].files
        store.upsert(row)
    return person


def _mail(ann):
    account = mail_imap.MailAccount(host="imap.example.invalid", username=PRIVATE + "Mailbox")
    mail_sync.update(lambda settings: setattr(settings, "imap", account))
    mail_sync.set_password(PRIVATE + "Password")
    message = mail_inbox.IncomingMail(
        message_id=ann.sent,
        date=date.today().isoformat(),
        sender="jobs@example.invalid",
        subject=f"Interview invitation at {PRIVATE}Company",
        body=f"We would like to invite you to an interview. {PRIVATE}Mail",
    )
    rows = [store.get(ann.sent)]
    mail_store.save([message], rows)
    mail_inbox.ingest([message], rows)
    return dict(
        listed_id=mail_imap._listed_id(b"INBOX", b"123", b"42"),
        mail_id=mail_store.mail_id(message.message_id),
        proposal_id=mail_inbox.pending()[0].id,
        item_id=mail_messages._items(False)[0].id,
    )


def _templates():
    def build(doc):
        _full_featured_resume(doc)
        doc.core_properties.title = PRIVATE + "Template"

    raw = _docx_bytes(build)
    baseline = config.BASELINE_TEMPLATE_PATH
    baseline.parent.mkdir(parents=True, exist_ok=True)
    baseline.write_bytes(raw)
    mapping = template_analyze.analyze_docx(raw=raw).suggested_profile
    template_profile.save_profile(mapping)
    template_build.build_from_profile(baseline, config.DEFAULT_TEMPLATE_PATH, mapping)
    entry = template_library_store._snapshot_live_to_library(
        label=PRIVATE + "Library", source_filename="resume.docx"
    )
    template_library_store._write_library_index(active_id=entry["id"])
    template_preview.library_thumbnail(entry["id"])
    revision = template_preview.preview_revision()
    template_preview.ensure_preview(revision)
    key = adjust_preview._key(template_adjust.Adjustments())
    folder = adjust_preview._directory() / key
    folder.mkdir(parents=True)
    (folder / "1.png").write_bytes((PRIVATE + "Adjusted").encode())
    return dict(
        entry_id=entry["id"],
        sha=template_uploads.cache_prepared(raw),
        revision=revision,
        key=key,
        page=1,
    )


def _seed_private_data(ann):
    workspace.rename(config.active_workspace_id(), PRIVATE + "Profile")
    settings = schemas.JobSettings(rewrite_style=PRIVATE + "Style", model_name=PRIVATE + "Model")
    settings.apply.sources = [
        schemas.SourceConfig(
            id=ann.app,
            kind="job_search",
            provider="usajobs",
            name=PRIVATE + "Search",
            query=PRIVATE + "Query",
        )
    ]
    workspace.save_settings(settings.model_dump())
    library = libraries.add_term(libraries.read_user_vocabulary(), PRIVATE + "Word")
    libraries.write_user_vocabulary(library)
    vocabulary = libraries.read_workspace_state()
    vocabulary.proposals.append(
        library_models.LibraryProposal(
            id=ann.sent, kind="tag_alias", alias=PRIVATE + "Alias", canonical="Python"
        )
    )
    libraries.write_workspace_state(vocabulary)
    libraries.reset()
    cover_settings.save(cover_settings.CoverSettings(closing_text=PRIVATE + "Closing"))
    secret_store.set("api_key:" + KEY, PRIVATE + "Secret")
    appearance.save(preference="dark", accent=ACCENT)
    model_queue.queue.save_settings(
        model_queue.QueueSettings(endpoint_limits={f"https://{PRIVATE.lower()}.invalid": 3})
    )
    with model_queue.queue.slot(f"https://{PRIVATE.lower()}.invalid"):
        pass
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    jd._write_cache(
        config.CACHE_DIR / "jd.json", jd.JobRequirements(title=PRIVATE + "Cache", seniority="entry")
    )
    other = workspace.create("Research", copy_from=config.active_workspace_id())
    workspace.rename(other.id, PRIVATE + "Workspace")
    answer = answer_memory.remember("What is your favorite project?", PRIVATE + "Memory")
    sent = store.get(ann.sent)
    submit_guard.set_paused(True)
    operation = operations.ApplyOperation(
        operation_id=ann.id,
        action="correct",
        state="running",
        held_ids=[ann.sent],
        application_ids=[ann.sent],
        message=PRIVATE + "Operation",
    )
    operations._register(operation)
    operations._persist(operation)
    with evidence_store.update() as evidence:
        source = evidence_store.EvidenceSource(
            id=ann.app, kind="other", title=PRIVATE + "Source", text=PRIVATE + "Evidence"
        )
        evidence_store.put_source(evidence, source)
        proposal = evidence_store.Proposal(
            id=ann.sent,
            source_id=source.id,
            kind="skill",
            text=PRIVATE + "Skill",
            excerpt=source.text,
            basis="stated",
        )
        evidence_store.merge_scan(evidence, source.id, [proposal])
    csv = f"role,currency,period,median\n{PRIVATE}Role,USD,year,65000".encode()
    pay = pay_import.save(
        "pay.csv", csv, pay_import.preview("pay.csv", csv).mapping, name=PRIVATE + "Dataset"
    )
    fact = company_store.Fact(
        id=ann.app, text=PRIVATE + "Fact", kind="about", source_id=source.id, excerpt=source.text
    )
    company_store.save(company_store.CompanyResearch(company=sent.company, facts=[fact]))
    job, _ = jobs.get_queue().submit(PRIVATE + "Queued", settings)
    job.emit(ProgressEvent(stage="queued", message=PRIVATE + "Progress", detail={}))
    assert job.queue_file.is_file()
    return dict(
        job_id=ann.run,
        queued=job.job_id,
        source_job_id=ann.sent,
        server_id=ann.app,
        application_id=ann.sent,
        operation_id=operation.operation_id,
        event_id=sent.outcome_events[0].id,
        workspace_id=other.id,
        version=resume_versions.list_versions()[0]["version"],
        answer_id=answer.id,
        dataset_id=pay.id,
        fact_id=fact.id,
        pid=proposal.id,
        source_id=source.id,
        number=sent.attempts[0].number,
        stamp=STAMP,
        **_mail(ann),
        **_templates(),
    )


def unpack(raw):
    yield raw
    if raw.startswith(b"PK") and zipfile.is_zipfile(io.BytesIO(raw)):
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            for entry in archive.infolist():
                yield entry.filename.encode()
                yield from unpack(archive.read(entry))


def response_bytes(response):
    return b"\n".join(
        [
            response.http_version.encode(),
            str(response.status_code).encode(),
            response.reason_phrase.encode(),
            *[b":".join(h) for h in response.headers.raw],
            *unpack(response.content),
        ]
    ).lower()


def private(response):
    policies = response.headers.get("cache-control", "").lower().replace(" ", "").split(",")
    assert {"no-store", "private"}.intersection(policies), (response.request.url, policies)


def check_response(response):
    body = response_bytes(response)
    if response.request.method == "GET" and response.request.url.path.startswith("/api/"):
        # These five gate-generated 404s have their own strict cache-control tests.
        if (
            response.status_code == 404
            and response.content == b'{"detail": "Not available on a home server."}'
        ):
            assert response.request.url.path.startswith(
                ("/api/extension", "/api/desktop/", "/api/vertex/auth/")
            )
        else:
            private(response)
    assert response.status_code != 401, response.request.url
    for marker in (PRIVATE, ACCENT):
        assert marker.lower().encode() not in body, response.request.url
    assert response.status_code < 500, (response.request.url, response.status_code, body[:500])


_scanning = ContextVar("scanning", default=False)


def snapshot():
    """Include file additions and removals, queue membership, cancellation and memory-only state."""
    token = _scanning.set(True)
    try:
        files = {}
        for root in config._ROOT_NAMES:
            for folder, _, names in os.walk(getattr(config, root)):
                for name in names:
                    path = os.path.join(folder, name)
                    with open(path, "rb", buffering=0) as file:
                        files[path] = file.read()
    finally:
        _scanning.reset(token)
    queue = jobs.get_queue()
    live = [
        (
            job_store._to_dict(job),
            job.status,
            job.cancel_requested.is_set(),
            tuple(map(repr, job.events)),
            job.error,
            job.out_dir,
        )
        for job in queue.iter_jobs()
    ]
    return (
        files,
        live,
        [key for key in queue._order if queue.get(key)],
        config.active_workspace_id(),
        dict(config.TAG_ALIASES),
        skill_refresh.status(),
        appearance.load(),
        mail_sync.password(),
        config.credential(KEY),
        model_queue.queue.status(),
        [op.model_dump() for op in operations._ACTIVE.values()],
        {key: repr(control) for key, control in operations._CONTROLS.items()},
        submit_guard.is_paused(),
    )


@dataclass
class Server:
    ann: Person
    bob: Person
    ids: dict
    client: TestClient
    refusals: list

    def request(self, method, path, **kwargs):
        return self.client.request(method, "/api/" + path, headers=self.bob.headers, **kwargs)


@pytest.fixture
def isolated_server(on_server, monkeypatch):
    """Restore the real bootstrap *after* on_server has redirected all four roots."""
    for module, name, original in _REAL:
        monkeypatch.setattr(module, name, original)
    fence.install()
    refused = []
    check = fence._check
    # The test repeatedly reads the same files as Ann. Memoize only its own read
    # checks, never file contents or any check made during a request or in a worker.
    snapshot_check = lru_cache(maxsize=512)(check)

    def observe(path, event, mode):
        try:
            if _scanning.get() and config.person_or_none() == on_server.id:
                snapshot_check(path, event, mode)
            else:
                check(path, event, mode)
        except fence.Refused:
            refused.append(
                (
                    config.person_or_none(),
                    event,
                    str(path),
                    "".join(traceback.format_stack(limit=16)),
                )
            )
            raise

    monkeypatch.setattr(fence, "_check", observe)
    acting.forget(on_server.id)
    acting.prepare(on_server.id)
    bob = people.add_person("Bob")
    headers = {"X-RT-Token": people.issue(bob.id, "laptop")}
    with accounts.acting_as(bob.id):
        assert config.DATA_ROOT.is_dir()
    queue = jobs.JobQueue()
    monkeypatch.setattr(queue, "_ensure_worker", lambda: None)
    monkeypatch.setattr(jobs, "queue_singleton", queue)

    def offline(*args, **kwargs):
        raise AssertionError("Unexpected external call")

    monkeypatch.setattr(socket, "getaddrinfo", offline)
    monkeypatch.setattr(llm, "client_for", offline)
    try:
        yield on_server, bob.id, headers, refused
    finally:
        acting.forget(bob.id)
        assert not refused, "\n".join(map(str, refused))


@pytest.fixture
def two_runs(isolated_server, monkeypatch):
    account, bob_id, headers, refused = isolated_server

    def fake_convert(source, target, **kwargs):
        target.write_bytes(source.read_bytes())
        return target

    monkeypatch.setattr(render, "to_pdf", fake_convert)
    monkeypatch.setattr(
        thumbnails, "docx_thumbnail", lambda src, out: out.write_bytes(src.read_bytes())
    )
    log_dir = config.base_root("OUTPUT_ROOT") / "logs"
    monkeypatch.setattr(logs, "_configured_dir", log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / logs.LOG_FILENAME).open("a") as log:
        log.write(logs.JsonLinesFormatter().format(logging.makeLogRecord({"msg": PRIVATE + "Log"})))
    with accounts.acting_as(account.id):
        ann = seed_account(account.id, account.headers, PRIVATE)
    with accounts.acting_as(bob_id):
        bob = seed_account(bob_id, headers, "BlueDahlia")
    # No lifespan: the scheduler, startup recovery and cleanup have their own bounded tests.
    monkeypatch.setattr(app.router, "lifespan_context", lambda _: nullcontext())

    async def bounded(scope, receive, send):
        if scope["type"] == "http":
            with anyio.fail_after(2 if scope["path"].endswith("/events") else 15):
                await app(scope, receive, send)
        else:
            await app(scope, receive, send)

    with TestClient(bounded, raise_server_exceptions=False, follow_redirects=False) as client:
        yield Server(ann, bob, {}, client, refused)


@pytest.fixture
def server(two_runs):
    with accounts.acting_as(two_runs.ann.id):
        two_runs.ids = _seed_private_data(two_runs.ann)
        try:
            yield two_runs
        finally:
            operations._unregister(operations._ACTIVE[two_runs.ids["operation_id"]])
