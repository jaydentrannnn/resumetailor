"""The home server screens a bounded batch first and keeps the same winners on restart."""

import pytest

from resume_tailor.accounts import permissions
from resume_tailor.apply.discovery import fetch_jd
from resume_tailor.apply.funnel import (
    daily,
    daily_batch,
    daily_row_run,
    daily_rows,
    scheduler,
    store,
)
from resume_tailor.apply.funnel.screen import ScreenResult
from resume_tailor.pipeline import jd
from resume_tailor.web.schemas import ApplySettings
from tests.apply.funnel.test_apply_daily import (
    _sample_row,
    apply_paths,  # noqa: F401
    stub_pipeline,  # noqa: F401
)

SETTINGS = ApplySettings(enabled=True)


class Restart(BaseException):
    pass


@pytest.fixture
def batch(stub_pipeline, monkeypatch):  # noqa: F811
    calls = []
    rows = [
        _sample_row(company=f"Company {i}", job_id=str(i), posted_at=f"2026-11-0{i}",
                    application_link=f"https://boards.greenhouse.io/company/jobs/{i}")
        for i in range(1, 7)
    ]
    monkeypatch.setattr(daily_batch, "_discover_new_rows", lambda *a, **kw: rows)
    monkeypatch.setattr(daily_batch, "_ROW_POOL_SIZE", 1)
    monkeypatch.setattr(permissions, "current", lambda: permissions.Permissions(nightly_limit=2))

    def fetch(url, **kw):
        key = url.split("/")[-1]
        calls.append("fetch" + key)
        text = key + " Software engineering internships. " * 20
        return fetch_jd.FetchResult(final_url=url, ats="greenhouse", text=text, method="http")

    def extract(text, **kw):
        calls.append("read" + text[0])
        return jd.JobRequirements(title="Intern", seniority="intern")

    def screen(text, *a, **kw):
        matched = [0, 3, 9, 9, 9, 10, 8][int(text[0])]
        return ScreenResult(passed=True, coverage_matched=matched, coverage_total=10,
                            seniority="intern", flags=["seniority_mismatch"] if text[0] == "5" else [])

    def tailor(self, app, text):
        calls.append("tailor" + text[0])
        assert not self.include_known
        app.job_id = "tailored-" + text[0]
        app.screen.page_coverage_matched = 1
        store.set_status(app, "ready")
        store.upsert(app)

    monkeypatch.setattr(fetch_jd, "fetch_jd", fetch)
    monkeypatch.setattr(jd, "extract_consensus", extract)
    monkeypatch.setattr(daily_row_run, "screen", screen)
    monkeypatch.setattr(daily_row_run._RowRun, "_tailor", tailor)
    return calls


def test_tier_then_coverage_then_newest(on_server, batch):
    daily.run_daily(settings=SETTINGS)
    assert batch == [item + str(i) for i in range(1, 7) for item in ("fetch", "read")] + [
        "tailor4", "tailor3",
    ]
    assert store.get("1").status == "screened_in"
    assert store.get("2").screen.coverage_matched == 9


def test_desktop_keeps_the_interleaved_order(batch, monkeypatch):
    monkeypatch.setattr(permissions, "current", lambda: None)
    daily.run_daily(settings=SETTINGS, limit=3)
    assert batch == [item + str(i) for i in range(1, 4) for item in ("fetch", "read", "tailor")]


@pytest.mark.parametrize("after", ["fetch2", "read3", "tailor4"])
def test_restart_pays_once_and_keeps_the_original_winners(on_server, batch, after, monkeypatch):
    scheduler._save_state(first_try_at="start")

    def restart():
        if batch and batch[-1] == after:
            raise Restart()
        return False

    with pytest.raises(Restart):
        daily.run_daily(settings=SETTINGS, should_cancel=restart)
    monkeypatch.setattr(daily_batch, "_discover_new_rows", lambda *a, **kw: pytest.fail("new batch"))
    daily.run_daily(settings=SETTINGS, first_try_at="start")
    assert batch == [item + str(i) for i in range(1, 7) for item in ("fetch", "read")] + [
        "tailor4", "tailor3",
    ]


def test_cancel_keeps_finished_and_leaves_the_rest(on_server, batch):
    result = daily.run_daily(settings=SETTINGS, should_cancel=lambda: "tailor4" in batch)
    assert result.reason == "cancelled"
    assert batch[-1] == "tailor4"
    assert store.get("4").status == "ready"
    assert store.get("3").status == "screened_in"


def test_full_storage_leaves_the_best_fits_waiting(on_server, batch, monkeypatch):
    def refuse(self, app, text):
        store.set_status(app, "tailoring")
        store.upsert(app)
        raise permissions.NotAllowed("Your storage is full.")

    monkeypatch.setattr(daily_row_run._RowRun, "_tailor", refuse)
    result = daily.run_daily(settings=SETTINGS)
    assert "storage is full" in result.errors[0]
    assert store.get("4").status == store.get("3").status == "screened_in"


def test_zero_and_prefilter_cost_no_tailoring(on_server, batch, monkeypatch):
    monkeypatch.setattr(permissions, "current", lambda: permissions.Permissions(nightly_limit=0))
    monkeypatch.setattr(daily_rows, "prefilter_screen",
                        lambda text, *a: ScreenResult(passed=text[0] != "1"))
    daily.run_daily(settings=SETTINGS, limit=2)
    assert batch == ["fetch1", "fetch2", "read2"]
    assert store.get("1").status == "screened_out"
    assert store.get("2").status == "screened_in"
