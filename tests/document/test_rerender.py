"""Bullet review and re-render (`rerender.py`, `/api/jobs/{id}/bullets|rerender`).

Real docx renders through the session's `built_template`; PDF measurement is stubbed
at `render.measure_detail`, as elsewhere in the suite.
"""

from __future__ import annotations

import json
import shutil
import zipfile

import pytest
from fastapi.testclient import TestClient

from resume_tailor import config
from resume_tailor.content.data import Bullet
from resume_tailor.document import render, rerender
from resume_tailor.document.template_profile import active_layout
from resume_tailor.pipeline.merge import MergeGroup
from resume_tailor.web.app import app
from tests.fixtures import synthetic_resume


def _resume_with_second_bullet():
    resume = synthetic_resume()
    entry = resume.entry_sections[0].entries[0]
    entry.bullets.append(Bullet(id="exp_b2", text="Cut deploy time by 40% with caching.", tags=["ci"]))
    return resume


@pytest.fixture
def measure(monkeypatch):
    """Stub measurement: writes the PDF a real conversion would, returns set numbers."""
    result = {"value": (1, 40)}
    calls: list = []

    def _measure(docx_path, keep_active=False):
        calls.append(docx_path)
        docx_path.with_suffix(".pdf").write_bytes(b"%PDF-stub")
        return result["value"]

    monkeypatch.setattr(render, "measure_detail", _measure)
    return result, calls


@pytest.fixture
def run_dir(tmp_path, built_template):
    out = tmp_path / "jobs" / "job-1"
    out.mkdir(parents=True)
    resume = _resume_with_second_bullet()
    ai = {"exp_b1": "Raised service throughput 2x.", "proj_b1": "Indexed notes with embeddings."}
    (out / "bullets.json").write_text(json.dumps(ai))
    render.render(resume, bullets=ai, template=built_template, out=out / "tailored.docx")
    (out / "tailored.pdf").write_bytes(b"%PDF-original")
    rerender.save_snapshot(
        out,
        resume,
        target_pages=1,
        include_project_links=True,
        contact_fields=None,
        layout=active_layout(),
        merges=[],
        template=built_template,
    )
    return out


def _docx_text(path) -> str:
    with zipfile.ZipFile(path) as z:
        return z.read("word/document.xml").decode("utf-8")


def test_edit_reassesses_missing_sections_using_saved_page_capacity(run_dir, measure):
    from resume_tailor.pipeline import resume_quality

    snapshot_path = run_dir / "render_snapshot.json"
    snapshot = json.loads(snapshot_path.read_text("utf-8"))
    snapshot.update(fill_target=0.95, lines_per_page=60)
    snapshot_path.write_text(json.dumps(snapshot), "utf-8")
    result = rerender.rerender(
        run_dir, edits={}, reverted=[], removed=["proj_b1"], confirmed=[],
    )
    assert result["status"] == "saved"
    quality = resume_quality.read(run_dir)
    assert quality.verified
    assert quality.fill_ratio == pytest.approx(40 / 60)
    assert quality.fill_target == 0.95
    assert [section.title for section in quality.missing_sections] == ["PROJECTS"]


def test_rows_pair_each_rendered_bullet_with_its_source(run_dir):
    rows = rerender.bullet_rows(run_dir)
    assert [r["bullet_id"] for r in rows] == ["exp_b1", "proj_b1"]  # exp_b2 was not rendered
    first = rows[0]
    assert first["source_text"].startswith("Improved reliability")
    assert first["ai_text"] == first["current_text"] == "Raised service throughput 2x."
    assert first["entry_label"] == "Software Engineer · Example Corp"


def test_edit_renders_saves_and_keeps_the_ai_version(run_dir, measure):
    result = rerender.rerender(
        run_dir, edits={"proj_b1": "Indexed research notes."}, reverted=["exp_b1"],
        removed=[], confirmed=[],
    )
    assert result["status"] == "saved" and result["pages"] == 1
    text = _docx_text(run_dir / "tailored.docx")
    assert "Indexed research notes." in text and "Improved reliability" in text
    assert "Raised service throughput" not in text
    assert (run_dir / "tailored.pdf").read_bytes() == b"%PDF-stub"
    assert (run_dir / "tailored.v1.pdf").read_bytes() == b"%PDF-original"
    assert json.loads((run_dir / "bullets.v1.json").read_text())["exp_b1"].startswith("Raised")
    rows = {r["bullet_id"]: r for r in rerender.bullet_rows(run_dir)}
    assert rows["proj_b1"]["current_text"] == "Indexed research notes."
    assert rows["proj_b1"]["ai_text"] == "Indexed notes with embeddings."
    assert not list(run_dir.glob("rerender.tmp*"))

    # An empty request is "reset to AI version".
    assert rerender.rerender(run_dir, edits={}, reverted=[], removed=[], confirmed=[])["status"] == "saved"
    assert "Raised service throughput" in _docx_text(run_dir / "tailored.docx")


def test_overflow_is_never_saved(run_dir, measure):
    result, _ = measure
    result["value"] = (2, config.LINES_PER_PAGE + 3)
    before = (run_dir / "tailored.docx").read_bytes()
    out = rerender.rerender(run_dir, edits={}, reverted=["exp_b1"], removed=[], confirmed=[])
    assert out == {"status": "over", "pages": 2, "target_pages": 1, "over_by_lines": 3}
    assert (run_dir / "tailored.docx").read_bytes() == before
    assert not (run_dir / "bullets.v1.json").exists()
    assert not list(run_dir.glob("rerender.tmp*"))


def test_invented_terms_need_confirmation(run_dir, measure):
    _, calls = measure
    edit = {"exp_b1": "Migrated production services to Kubernetes on AWS."}
    out = rerender.rerender(run_dir, edits=edit, reverted=[], removed=[], confirmed=[])
    assert out["status"] == "needs_confirmation" and "exp_b1" in out["flagged"]
    assert calls == []  # nothing rendered before the student confirms
    out = rerender.rerender(run_dir, edits=edit, reverted=[], removed=[], confirmed=["exp_b1"])
    assert out["status"] == "saved" and "exp_b1" in out["flagged"]


def test_remove_and_reject_bad_requests(run_dir, measure):
    out = rerender.rerender(run_dir, edits={}, reverted=[], removed=["proj_b1"], confirmed=[])
    assert out["status"] == "saved"
    assert "proj_b1" not in json.loads((run_dir / "bullets.json").read_text())
    for kwargs, message in (
        ({"removed": ["exp_b1", "proj_b1"]}, "keep at least one"),
        ({"edits": {"nope": "x"}}, "Unknown bullet"),
        ({"edits": {"exp_b1": "   "}}, "empty"),
        ({"edits": {"exp_b1": "x" * 1001}}, "over 1000"),
    ):
        args = {"edits": {}, "reverted": [], "removed": [], "confirmed": []} | kwargs
        with pytest.raises(rerender.RerenderError, match=message):
            rerender.rerender(run_dir, **args)


def test_use_original_on_a_merged_bullet_restores_every_member(run_dir, measure, built_template):
    resume = _resume_with_second_bullet()
    rerender.save_snapshot(
        run_dir, resume, target_pages=1, include_project_links=True, contact_fields=None,
        layout=active_layout(),
        merges=[MergeGroup("exp_b1", ("exp_b1", "exp_b2"), 0.9, "same work")],
        template=built_template,
    )
    row = rerender.bullet_rows(run_dir)[0]
    assert row["merged_from"] == ["exp_b1", "exp_b2"] and " / " in row["source_text"]
    rerender.rerender(run_dir, edits={}, reverted=["exp_b1"], removed=[], confirmed=[])
    saved = json.loads((run_dir / "bullets.json").read_text())
    assert saved["exp_b1"].startswith("Improved") and saved["exp_b2"].startswith("Cut deploy")


def test_runs_without_a_snapshot_say_so(tmp_path):
    (tmp_path / "bullets.json").write_text("{}")
    with pytest.raises(rerender.NoSnapshot):
        rerender.bullet_rows(tmp_path)


def test_routes(run_dir, measure, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", run_dir.parent.parent)
    with TestClient(app) as c:
        assert c.get("/api/jobs/job-1/bullets").status_code == 404  # no run.json yet
        (run_dir / "run.json").write_text(json.dumps({"job_id": "job-1", "status": "running"}))
        assert c.get("/api/jobs/job-1/bullets").status_code == 409
        (run_dir / "run.json").write_text(json.dumps({"job_id": "job-1", "status": "succeeded"}))
        rows = c.get("/api/jobs/job-1/bullets").json()["bullets"]
        assert len(rows) == 2
        body = {"edits": {"proj_b1": "Indexed research notes."}}
        assert c.post("/api/jobs/job-1/rerender", json=body).json()["status"] == "saved"
        bad = c.post("/api/jobs/job-1/rerender", json={"edits": {"zzz": "x"}})
        assert bad.status_code == 422
        (run_dir / rerender.SNAPSHOT).unlink()
        assert c.get("/api/jobs/job-1/bullets").status_code == 409


def test_runs_share_one_stored_template(run_dir, built_template):
    second = run_dir.parent / "job-2"
    second.mkdir()
    rerender.save_snapshot(
        second, _resume_with_second_bullet(), target_pages=1, include_project_links=True,
        contact_fields=None, layout=active_layout(), merges=[], template=built_template,
    )
    store = rerender.template_store(run_dir)
    assert [p.name for p in store.iterdir()] == [
        f"{json.loads((run_dir / rerender.SNAPSHOT).read_text())['template_sha']}.docx"
    ]
    assert not (run_dir / rerender.TEMPLATE).exists()


def test_legacy_run_with_its_own_template_still_renders(run_dir, measure, built_template):
    snapshot = json.loads((run_dir / rerender.SNAPSHOT).read_text())
    del snapshot["template_sha"]
    (run_dir / rerender.SNAPSHOT).write_text(json.dumps(snapshot))
    shutil.rmtree(rerender.template_store(run_dir))
    (run_dir / rerender.TEMPLATE).write_bytes(built_template.read_bytes())
    result = rerender.rerender(run_dir, edits={}, reverted=["exp_b1"], removed=[], confirmed=[])
    assert result["status"] == "saved"


def test_missing_stored_template_reads_as_no_snapshot(run_dir):
    shutil.rmtree(rerender.template_store(run_dir))
    with pytest.raises(rerender.NoSnapshot):
        rerender.bullet_rows(run_dir)


def test_an_edit_refreshes_page_coverage(run_dir, measure):
    """Removing the only bullet that names a must-have takes it off the page figure."""
    from resume_tailor.pipeline import coverage
    from resume_tailor.pipeline.jd import JobRequirements, Keyword
    from resume_tailor.web.routes import run_lookup
    from resume_tailor.web.schemas import RunReportOut

    reqs = JobRequirements(title="Engineer", seniority="entry", keywords=[
        Keyword(phrase="embeddings", canonical="embeddings", importance="must_have")])
    (run_dir / "requirements.json").write_text(reqs.model_dump_json(), "utf-8")
    resume = _resume_with_second_bullet()
    ai = json.loads((run_dir / "bullets.json").read_text("utf-8"))
    first = coverage.funnel(reqs, resume, resume, ai,
                            render.visible_text(resume, ai, layout=active_layout()))
    assert first.on_page == 1
    (run_dir / "run.json").write_text(json.dumps(
        {"report": {"page_coverage_matched": 1, "coverage_funnel": coverage.to_dict(first)}}))

    result = rerender.rerender(run_dir, edits={}, reverted=[], removed=["proj_b1"],
                               confirmed=[])
    assert result["status"] == "saved" and result["page_coverage_matched"] == 0
    assert coverage.read(run_dir).on_page == 0
    assert run_lookup._coverage_figures(run_dir, {"page_coverage_matched": 1})[
        "page_coverage_matched"] == 0
    stale = RunReportOut.model_construct(page_coverage_matched=1, coverage_funnel=None)
    fresh = run_lookup._quality_report(stale, run_dir)
    assert fresh.page_coverage_matched == 0
    assert [k.page for k in fresh.coverage_funnel.keywords] == ["not_selected"]


def test_startup_rescores_a_run_scored_under_the_old_rules(run_dir, monkeypatch):
    """No model call: the saved page and requirements score again, once, and every
    reader (history, report, Apply rows) prefers the new figures."""
    from resume_tailor.apply.funnel import daily_rows
    from resume_tailor.content import data
    from resume_tailor.pipeline import coverage
    from resume_tailor.pipeline.jd import JobRequirements, Keyword
    from resume_tailor.web import coverage_rescore, skill_refresh
    from resume_tailor.web.routes import run_lookup
    from resume_tailor.web.schemas import RunReportOut

    reqs = JobRequirements(title="Engineer", seniority="entry", keywords=[
        Keyword(phrase="embeddings", canonical="embeddings", importance="must_have"),
        Keyword(phrase="Kubernetes", canonical="kubernetes", importance="must_have"),
    ])
    (run_dir / "requirements.json").write_text(reqs.model_dump_json(), "utf-8")
    # What an old run saved: no main-resume figure, a page figure from the old rules.
    old = {"total": 3, "in_resume": 3, "on_page": 0, "keywords": [], "unsupported_additions": []}
    report = {"coverage_matched": 3, "coverage_total": 3, "page_coverage_matched": 0,
              "coverage_funnel": old}
    (run_dir / "run.json").write_text(json.dumps({"report": report}), "utf-8")
    monkeypatch.setattr(config, "OUTPUT_DIR", run_dir.parent.parent)
    monkeypatch.setattr(data, "load", _resume_with_second_bullet)
    monkeypatch.setattr(skill_refresh, "cached_inference", lambda resume: {})

    assert coverage_rescore._stale(run_dir)
    assert coverage_rescore.run() == 1
    funnel = coverage.read(run_dir)
    assert (funnel.total, funnel.on_page) == (2, 1)
    assert funnel.in_resume_text is not None
    assert coverage_rescore.run() == 0  # scored under the current rules: left alone

    figures = run_lookup._coverage_figures(run_dir, report)
    assert (figures["page_coverage_matched"], figures["coverage_total"]) == (1, 2)
    fresh = run_lookup._quality_report(RunReportOut.model_construct(**report), run_dir)
    assert (fresh.page_coverage_matched, fresh.coverage_total) == (1, 2)
    assert "Kubernetes" in fresh.missing_must_haves
    assert daily_rows.run_coverage(run_dir.name) == (funnel.in_resume, 2, 1)


def test_a_run_without_a_snapshot_is_not_rescored(run_dir):
    from resume_tailor.web import coverage_rescore

    (run_dir / rerender.SNAPSHOT).unlink()
    assert not coverage_rescore._stale(run_dir)
    assert rerender.rescore_coverage(run_dir, _resume_with_second_bullet()) is None


def test_a_template_name_from_saved_data_is_never_a_path(run_dir):
    (run_dir / "main_template.docx").write_bytes(b"not a template")
    (run_dir / rerender.TEMPLATE).unlink(missing_ok=True)
    store = rerender.template_store(run_dir)
    for name in (f"../{run_dir.name}/main_template", str(run_dir / "main_template"), "", None):
        assert rerender.template_for(run_dir, {"template_sha": name}) is None, name
    sha = rerender.store_template(run_dir, b"template")
    assert rerender.template_for(run_dir, {"template_sha": sha}) == store / f"{sha}.docx"
