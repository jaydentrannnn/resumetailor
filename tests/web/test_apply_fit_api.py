"""Fit tiers over HTTP: on list rows, the tier filter, the fit sort, Tracker cards."""

from __future__ import annotations

import json
from pathlib import Path

from resume_tailor import config
from resume_tailor.apply.funnel import store as apply_store
from resume_tailor.apply.funnel import store_models
from resume_tailor.apply.funnel.screen import ScreenResult


def _row(tmp_path: Path, key: str, jd: str, matched: int, **over) -> store_models.Application:
    path = tmp_path / f"{key}.txt"
    path.write_text(jd, encoding="utf-8")
    fields = dict(
        source="t",
        source_job_id=key,
        company=key.title(),
        role="Software Engineer Intern",
        status="ready",
        jd_text_path=str(path),
        screen=ScreenResult(
            passed=True, coverage_matched=matched, coverage_total=10, seniority="intern"
        ),
    )
    fields.update(over)
    return store_models.Application(**fields)


def _seed(tmp_path: Path) -> None:
    Path(config.APPLICANT_PROFILE_PATH).write_text(
        json.dumps(
            {
                "graduation_date": "2027-06",
                "requires_sponsorship_now": False,
                "requires_sponsorship_future": False,
            }
        ),
        encoding="utf-8",
    )
    sent = [store_models.StatusChange(status="submitted", at="2026-11-20T12:00:00+00:00")]
    apply_store.save_all(
        {
            "strong": _row(tmp_path, "strong", "Build APIs in Python.", 9),
            "maybe": _row(tmp_path, "maybe", "Build APIs in Python.", 4),
            "late": _row(tmp_path, "late", "Graduating between December 2027 and June 2028.", 9),
            "done": _row(
                tmp_path,
                "done",
                "Build APIs in Python.",
                9,
                status="submitted",
                status_history=sent,
                archived_at="2026-11-20T12:00:00+00:00",
            ),
        }
    )


def test_list_rows_carry_fit_and_filter_and_sort_by_tier(client, tmp_path):
    c, _q = client
    _seed(tmp_path)
    rows = c.get("/api/applications", params={"limit": 50, "archive": "active"}).json()[
        "applications"
    ]
    tiers = {row["source_job_id"]: row["fit"]["tier"] for row in rows}
    assert tiers == {"strong": "A", "maybe": "B", "late": "C"}
    late = next(row for row in rows if row["source_job_id"] == "late")
    grad = next(c for c in late["fit"]["checks"] if c["name"] == "grad_window")
    assert grad["verdict"] == "fail" and "2027-06" in grad["detail"]

    only_c = c.get("/api/applications", params={"tier": "C", "archive": "active"}).json()
    assert [row["source_job_id"] for row in only_c["applications"]] == ["late"]
    assert only_c["total"] == 1

    ranked = c.get(
        "/api/applications", params={"sort": "fit", "direction": "desc", "archive": "active"}
    ).json()
    assert [row["source_job_id"] for row in ranked["applications"]] == ["strong", "maybe", "late"]


def test_tracker_cards_carry_the_fit_tier(client, tmp_path):
    c, _q = client
    _seed(tmp_path)
    cards = {card["id"]: card for card in c.get("/api/tracker").json()["cards"]}
    assert cards["done"]["fit_tier"] == "A"
