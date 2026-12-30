"""Fit checks and tiers for a posting (`fit.py`) and for stored rows (`fit_rows.py`)."""

from __future__ import annotations

import json

import pytest

from resume_tailor import config
from resume_tailor.apply.funnel import fit, fit_rows, store_models
from resume_tailor.apply.funnel.screen import ScreenResult


def _inputs(**over):
    base = dict(role="Software Engineer Intern", jd_text="Build APIs in Python.",
                coverage_matched=8, coverage_total=10, seniority="intern",
                grad_month="2027-06", needs_sponsorship=False)
    base.update(over)
    return fit.FitInputs(**base)


def _verdict(result, name):
    return next(c.verdict for c in result.checks if c.name == name)


def test_a_strong_unrestricted_posting_is_tier_a():
    result = fit.assess(_inputs())
    assert result.tier == "A" and result.coverage == 0.8
    assert _verdict(result, "grad_window") == "unknown"


def test_low_coverage_is_tier_b_never_hidden():
    assert fit.assess(_inputs(coverage_matched=2)).tier == "B"
    assert fit.assess(_inputs(coverage_total=0)).tier == "B"  # not read yet


@pytest.mark.parametrize(
    ("text", "role", "verdict"),
    [
        ("Candidates graduating between December 2027 and June 2028.", "SWE Intern", "fail"),
        ("Expected graduation: Dec 2026 - Aug 2027.", "SWE New Grad", "ok"),
        ("You must be returning to school after the internship.", "SWE Intern - Summer 2027",
         "fail"),
        ("Open to students returning to school.", "SWE Intern", "warn"),
        ("Class of 2027 graduates welcome.", "Software Engineer I", "ok"),
        ("We hire interns year-round.", "SWE Intern", "unknown"),
        # The year matches but the month does not.
        ("BS in Computer Science, graduating December 2027 or later.", "SWE Intern", "fail"),
        ("A graduation date expected in or after December 2027.", "SWE Intern", "fail"),
        ("Graduating in December of 2027 or May/June of 2028.", "SWE Intern", "fail"),
        ("Graduating May 2027 or later.", "SWE New Grad", "ok"),
        ("Graduating in the 2028 calendar year.", "SWE Intern", "fail"),
        ("Expected graduation date by Summer 2028.", "SWE Intern", "warn"),
        ("Preferably graduating in Spring 2028.", "SWE Intern", "warn"),
        ("Rising seniors enrolled in a CS degree.", "SWE Intern", "fail"),
        ("Rising seniors and graduate students.", "SWE Intern", "warn"),
        # A quarter-system June graduate just misses "by May".
        ("Graduating between December 2026 and May 2027.", "SWE New Grad", "warn"),
        ("Graduating between May 2026 and December 2026.", "SWE New Grad", "fail"),
        # A travel policy is not a class-year rule.
        ("Reimbursed for travel and returning to school/home.", "SWE Intern", "unknown"),
    ],
)
def test_the_graduation_window_is_read_from_the_posting(text, role, verdict):
    got, _detail = fit.grad_window(text, role, "2027-06", masters_admitted=False)
    assert got == verdict


def test_an_admitted_masters_counts_as_returning_to_school():
    text = "You must be returning to school after the internship."
    assert fit.grad_window(text, "Intern - Summer 2027", "2027-06", True)[0] == "unknown"


@pytest.mark.parametrize(
    ("text", "flag", "needs", "verdict"),
    [
        ("We are unable to sponsor visas for this role.", "Unknown", True, "fail"),
        ("We are unable to sponsor visas for this role.", "Unknown", False, "ok"),
        ("Must be authorized to work without sponsorship.", "Unknown", None, "warn"),
        ("Python role.", "No", True, "fail"),
        ("H-1B sponsorship is available.", "Unknown", True, "ok"),
        ("Python role.", "Unknown", True, "unknown"),
    ],
)
def test_sponsorship_conflicts_only_when_the_student_needs_it(text, flag, needs, verdict):
    assert fit.sponsorship(text, flag, needs)[0] == verdict


def test_hard_fails_make_tier_c_and_experience_warns():
    assert fit.assess(_inputs(jd_text="Requires 5+ years of experience in Java.")).tier == "C"
    two = fit.assess(_inputs(jd_text="Requires 2 years of experience in Java."))
    assert (two.tier, _verdict(two, "experience")) == ("B", "warn")
    cleared = fit.assess(_inputs(screen_reasons=["clearance_required"]))
    assert cleared.tier == "C" and _verdict(cleared, "work_authorization") == "fail"
    senior = fit.assess(_inputs(role="Senior Software Engineer", seniority="senior"))
    assert senior.tier == "C"


def test_lanes_only_count_when_picked():
    settings = fit.FitSettings(lanes=["backend_swe", "ml"])
    assert fit.assess(_inputs(role="Machine Learning Engineer Intern"), settings).tier == "A"
    off = fit.assess(_inputs(role="People Analytics Intern"), settings)
    assert (off.tier, _verdict(off, "lane")) == ("B", "warn")
    assert all(c.name != "lane" for c in fit.assess(_inputs(role="People Analytics Intern")).checks)


def test_location_outside_authorized_countries_warns():
    result = fit.assess(_inputs(location="Toronto, Ontario, Canada",
                                authorized_countries=["United States"]))
    assert _verdict(result, "location") == "warn"


def test_rows_read_profile_and_jd_and_cache(tmp_path, monkeypatch):
    jd = tmp_path / "jd.txt"
    jd.write_text("We are unable to sponsor. Graduating between Dec 2027 and Jun 2028.",
                  encoding="utf-8")
    profile = tmp_path / "applicant_profile.json"
    profile.write_text(json.dumps({"requires_sponsorship_now": False,
                                   "requires_sponsorship_future": "No",
                                   "graduation_date": "2027-06"}), encoding="utf-8")
    monkeypatch.setattr(config, "APPLICANT_PROFILE_PATH", profile)
    app = store_models.Application(
        source="t", source_job_id="r1", company="Acme", role="SWE Intern", status="ready",
        jd_text_path=str(jd), screen=ScreenResult(passed=True, coverage_matched=7,
                                                  coverage_total=10, seniority="intern"))
    result = fit_rows.for_row(app)
    assert result.tier == "C"  # graduation window
    assert _verdict(result, "sponsorship") == "ok"
    jd.write_text("Nothing here.", encoding="utf-8")
    assert fit_rows.for_row(app).tier == "C"  # cached for the same revision and inputs
