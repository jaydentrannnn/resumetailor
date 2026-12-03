"""Hermetic tests for ATS identity helpers."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import get_args

import httpx
import pytest

from resume_tailor import config
from resume_tailor.apply.discovery import fetch_jd, identity
from resume_tailor.apply.funnel import store_models


@pytest.fixture
def resolve_cache(tmp_path, monkeypatch):
    """Isolate the permanent URL resolve cache under a temp applications dir."""
    monkeypatch.setattr(config, "APPLICATIONS_OUTPUT_DIR", tmp_path / "applications")
    return tmp_path / "applications"


def test_canonical_key_greenhouse_boards():
    key = identity.canonical_key(
        "https://boards.greenhouse.io/figma/jobs/6143238004?gh_jid=6143238004"
    )
    assert key == "greenhouse:figma:6143238004"


def test_canonical_key_greenhouse_job_boards():
    key = identity.canonical_key(
        "https://job-boards.greenhouse.io/doordashusa/jobs/8171041"
    )
    assert key == "greenhouse:doordashusa:8171041"


def test_canonical_key_greenhouse_via_gh_jid_on_careerpuck():
    key = identity.canonical_key(
        "https://app.careerpuck.com/job-board/lyft/job/8767726002?gh_jid=8767726002"
    )
    assert key == "greenhouse:lyft:8767726002"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://cai.wd5.myworkdayjobs.com/computer_aid/job/"
            "PA-CLIENT-STATE/Data-Analyst-Intern_R8551",
            "workday:cai:R8551",
        ),
        (
            "https://amfam.wd1.myworkdayjobs.com/AmFamGroupInternCareers/job/"
            "WI-Madison/Consumer-Research-and-Insights-Intern-2027_R39474",
            "workday:amfam:R39474",
        ),
        (
            "https://mfs.wd1.myworkdayjobs.com/en-US/MFS-Careers/job/Boston/"
            "Global-Institutional-Strategic-Accounts-Co-op-Spring-2027"
            "--January---June-_MFS-231931",
            "workday:mfs:MFS-231931",
        ),
        (
            "https://gehc.wd5.myworkdayjobs.com/GEHC_ExternalSite/job/"
            "Salt-Lake-City/Software-Engineering-Summer-Intern-2027_R4046481-1",
            "workday:gehc:R4046481-1",
        ),
        (
            "https://fmr.wd1.myworkdayjobs.com/fidelitycareers/job/"
            "One-Destiny-Way-Westlake-TX/"
            "Summer-2027-Undergraduate-Internship---Software_2134524",
            "workday:fmr:2134524",
        ),
        (
            "https://nebraskamed.wd5.myworkdayjobs.com/nm/job/Omaha-NE/"
            "Intern---Forward-Deployed-AI-Engineer_REQ-38924",
            "workday:nebraskamed:REQ-38924",
        ),
        (
            "https://generalmotors.wd5.myworkdayjobs.com/en-CA/Careers_GM/job/"
            "Warren-Michigan-United-States-of-America/"
            "XMLNAME-2027-Summer-Intern---Digital-Product"
            "--Software-Engineering_JR-202620546",
            "workday:generalmotors:JR-202620546",
        ),
    ],
)
def test_canonical_key_workday_uses_final_path_segment_id(url, expected):
    """The requisition id is the text after the URL's last ``_``, not the first
    letters-plus-year match anywhere in the path (the pre-fix behavior, which
    turned ``…Intern-2027_R39474`` into ``ERN-2027``)."""
    assert identity.canonical_key(url) == expected


def test_canonical_key_workday_falls_back_without_underscore_suffix():
    key = identity.canonical_key(
        "https://acme.wd1.myworkdayjobs.com/External/job/Remote/R12345"
    )
    assert key == "workday:acme:R12345"


def test_canonical_key_other_fallback():
    key = identity.canonical_key(
        "https://apply.careers.microsoft.com/careers/job/1970393556982258"
    )
    assert key.startswith("other:apply.careers.microsoft.com:")


def test_group_key_collapses_locations():
    a = identity.group_key(
        "Northrop Grumman",
        "2027 Embedded Software Engineer Intern - Baltimore MD",
    )
    b = identity.group_key(
        "Northrop Grumman",
        "2027 Embedded Software Engineer Intern - Camarillo CA",
    )
    assert a == b


def test_group_key_strips_year_season_and_parens():
    a = identity.group_key(
        "ICF", "2027 Summer Intern, Software Developer (Reston, VA)"
    )
    b = identity.group_key("ICF", "Summer Intern, Software Developer")
    assert a == b


def _redirects(monkeypatch, hops: dict[str, str]) -> list[str]:
    """Patch `httpx.head`: a URL in ``hops`` answers 302 to its value, any other 200.
    Returns the requested URLs."""
    calls: list[str] = []

    def head(url, **kwargs):
        assert kwargs.get("follow_redirects") is False
        calls.append(url)
        request = httpx.Request("HEAD", url)
        if url in hops:
            return httpx.Response(302, headers={"location": hops[url]}, request=request)
        return httpx.Response(200, request=request)

    monkeypatch.setattr(identity.httpx, "head", head)
    return calls


@pytest.mark.parametrize("wrapper", ["https://simplify.jobs/p/abc",
                                     "https://freehire.me/api/v1/go/abc?src=web"])
def test_resolve_final_url_caches_and_skips_second_http(resolve_cache, monkeypatch, wrapper):
    """First call hits HTTP and writes the cache; second call is a cache hit."""
    calls = _redirects(monkeypatch, {
        wrapper: "https://boards.greenhouse.io/acme/jobs/99?utm_source=x&gh_jid=99",
    })
    first = identity.resolve_final_url(wrapper)
    assert first == "https://boards.greenhouse.io/acme/jobs/99?gh_jid=99"
    assert len(calls) == 2
    cache_path = config.APPLICATIONS_OUTPUT_DIR / "url_resolve_cache.json"
    assert cache_path.is_file()
    raw = json.loads(cache_path.read_text(encoding="utf-8"))
    assert raw[wrapper] == first

    second = identity.resolve_final_url(wrapper)
    assert second == first
    assert len(calls) == 2


def test_concurrent_redirects_preserve_both_jobs(resolve_cache, monkeypatch):
    barrier = threading.Barrier(2)
    links = ["https://freehire.me/api/v1/go/one", "https://freehire.me/api/v1/go/two"]

    def follow(url, *, timeout):
        barrier.wait(timeout=5)
        return "https://employer.example/jobs/" + url.rsplit("/", 1)[1]

    monkeypatch.setattr(identity, "_follow", follow)
    with ThreadPoolExecutor(2) as pool:
        targets = list(pool.map(identity.resolve_final_url, links))
    assert identity._load_cache() == dict(zip(links, targets, strict=True))


def test_resolve_final_url_passthrough_for_direct_ats():
    url = "https://boards.greenhouse.io/figma/jobs/1"
    assert identity.resolve_final_url(url) == url


def test_a_wrapper_that_lands_on_its_own_site_keeps_the_link(resolve_cache, monkeypatch):
    """An expired zapply link redirects to zapply's job list: every such link would share
    that page's key, so the link itself is kept, uncached."""
    link = "https://zapply.jobs/l/d/workday-nvidia-nvidiaexternalcareersite-JR2026958"
    _redirects(monkeypatch, {
        link: link + "/",
        link + "/": "https://zapply.jobs/jobs",
        "https://zapply.jobs/jobs": "/jobs/",
    })
    assert identity.resolve_final_url(link) == link
    assert not (resolve_cache / "url_resolve_cache.json").exists()


def test_a_redirect_to_linkedin_is_not_followed(resolve_cache, monkeypatch):
    wrapper = "https://lnkd.in/abc"
    target = "https://www.linkedin.com/jobs/view/4481121442"
    calls = _redirects(monkeypatch, {wrapper: target})
    assert identity.resolve_final_url(wrapper) == target
    assert calls == [wrapper]


@pytest.mark.parametrize(
    ("url", "key", "ats"),
    [
        (
            "https://jpmc.taleo.net/careersection/2/jobdetail.ftl?job=240012345&lang=en",
            "taleo:jpmc:240012345",
            "taleo",
        ),
        (
            "https://career4.successfactors.com/sfcareer/jobreqcareer"
            "?jobId=1&company=AcmeCorp&career_job_req_id=98765",
            "successfactors:acmecorp:98765",
            "successfactors",
        ),
        (
            "https://ejaa.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/"
            "CX_1/job/12345/?utm_medium=jobshare",
            "oracle:ejaa:12345",
            "oracle",
        ),
        (
            "https://jobs.jobvite.com/acme/job/oAbC123x?nl=0",
            "jobvite:acme:oAbC123x",
            "jobvite",
        ),
        ("https://acme.bamboohr.com/careers/42", "bamboohr:acme:42", "bamboohr"),
        ("https://acme.bamboohr.com/jobs/view.php?id=77", "bamboohr:acme:77", "bamboohr"),
        (
            "https://www.linkedin.com/jobs/view/summer-analyst-at-acme-4012345678/",
            "linkedin:jobs:4012345678",
            "linkedin",
        ),
        (
            "https://www.linkedin.com/jobs/collections/recommended/?currentJobId=4012345678",
            "linkedin:jobs:4012345678",
            "linkedin",
        ),
        ("https://www.indeed.com/viewjob?jk=AB12cd34ef56&from=serp", "indeed:jobs:ab12cd34ef56", "indeed"),
        # Search panes name the open job by query parameter: Indeed `vjk`, LinkedIn
        # `currentJobId` (search and collections pages alike).
        (
            "https://www.indeed.com/jobs?q=analyst&l=Remote&vjk=AB12cd34ef56",
            "indeed:jobs:ab12cd34ef56",
            "indeed",
        ),
        ("https://ca.indeed.com/jobs?q=analyst&vjk=ff00aa", "indeed:jobs:ff00aa", "indeed"),
        (
            "https://www.linkedin.com/jobs/search/?currentJobId=4012345678&keywords=analyst",
            "linkedin:jobs:4012345678",
            "linkedin",
        ),
        (
            "https://www.linkedin.com/jobs/collections/similar-jobs/?currentJobId=4012345678&referenceJobId=1",
            "linkedin:jobs:4012345678",
            "linkedin",
        ),
        ("https://app.joinhandshake.com/stu/jobs/9876543", "handshake:jobs:9876543", "handshake"),
        ("https://uci.joinhandshake.com/jobs/9876543", "handshake:jobs:9876543", "handshake"),
    ],
)
def test_canonical_key_and_ats_for_more_platforms(url, key, ats):
    assert identity.canonical_key(url) == key
    assert fetch_jd.detect_ats(url) == ats


def test_platform_pages_without_a_job_id_fall_back_to_the_path_digest():
    assert identity.canonical_key("https://jpmc.taleo.net/careersection/2/moresearch.ftl").startswith(
        "other:jpmc.taleo.net:"
    )
    assert identity.canonical_key("https://www.linkedin.com/jobs/").startswith("other:")
    # A search page with no job open in its pane is not a posting either.
    assert identity.canonical_key("https://www.indeed.com/jobs?q=analyst").startswith("other:")
    assert identity.canonical_key(
        "https://www.linkedin.com/jobs/search/?keywords=analyst"
    ).startswith("other:")
    # An Oracle Cloud page that is not the candidate site is not an Oracle posting.
    assert fetch_jd.detect_ats("https://docs.oraclecloud.com/en/cloud/") != "oracle"


def test_ats_kinds_agree():
    """`fetch_jd.detect_ats` may only return kinds the store accepts."""
    assert get_args(fetch_jd.AtsName) == get_args(store_models.AtsKind)


WORKDAY_POSTING = (
    "https://acme.wd5.myworkdayjobs.com/en-US/careers/job/Austin-TX/Analyst_JR104025-3"
)


@pytest.mark.parametrize(
    ("page_url", "known", "expected"),
    [
        # Workday's apply steps hide the id behind /apply/<step>; the -3 variant still matches.
        (WORKDAY_POSTING + "/apply/applyManually", [WORKDAY_POSTING], "same"),
        (WORKDAY_POSTING + "/apply", [WORKDAY_POSTING], "same"),
        (WORKDAY_POSTING.replace("JR104025-3", "JR104025-1") + "/apply", [WORKDAY_POSTING],
         "different"),
        ("https://acme.wd5.myworkdayjobs.com/en-US/careers/login", [WORKDAY_POSTING], "unknown"),
        # Workday ids are per employer: the same id at another tenant is another job.
        (WORKDAY_POSTING.replace("acme.wd5", "globex.wd1") + "/apply", [WORKDAY_POSTING],
         "different"),
        # A company page embedding Greenhouse names the job, not its board.
        ("https://job-boards.greenhouse.io/acme/jobs/4012345",
         ["https://careers.acme.com/open-roles?gh_jid=4012345"], "same"),
        ("https://job-boards.greenhouse.io/acme/jobs/4012399",
         ["https://careers.acme.com/open-roles?gh_jid=4012345"], "different"),
        # A company careers page that handed over to its ATS: no key of that ATS to compare.
        ("https://careers-acme.icims.com/jobs/45689/analyst/job", ["https://jobs.acme.com/x"],
         "unknown"),
        ("https://jobs.acme.com/other-page", ["https://careers.acme.com/job/1"], "unknown"),
        ("https://mail.google.com/mail/u/0/", ["https://careers.acme.com/job/1"], "different"),
        ("about:blank", ["https://careers.acme.com/job/1"], "different"),
    ],
)
def test_retained_tab_tells_this_application_from_another_page(page_url, known, expected):
    assert identity.retained_tab(page_url, ["", *known]) == expected


@pytest.mark.parametrize(("posting", "landed", "lost"), [
    ("https://careers.acme.com/job/12345/engineer", "https://careers.acme.com/", True),
    ("https://careers.acme.com/job/12345/engineer", "https://careers.acme.com/en-us/careers/search", True),
    ("https://www.acme.com/careers/job?id=98765", "https://www.acme.com/careers", True),
    # Greenhouse sends a dead job to its board (Batch 3, 2026-10-21).
    ("https://job-boards.greenhouse.io/acme/jobs/8204509",
     "https://job-boards.greenhouse.io/acme?error=true", True),
    # Still on a job, another site, or a posting that never named one.
    ("https://careers.acme.com/job/12345/engineer", "https://careers.acme.com/job/12345/apply", False),
    ("https://careers.acme.com/job/12345", "https://acme.wd5.myworkdayjobs.com/", False),
    ("https://careers.acme.com/engineering", "https://careers.acme.com/", False),
    ("https://careers.acme.com/job/12345", "https://careers.acme.com/apply/form", False),
])
def test_lost_posting(posting, landed, lost):
    assert identity.lost_posting(posting, landed) is lost


def test_vansh_short_links_resolve_to_the_ats(resolve_cache, monkeypatch):
    link = "https://go.vansh.nyc/BW"
    icims = "https://careers-primecontrols.icims.com/jobs/2282/enterprise-automation-developer/job"
    _redirects(monkeypatch, {link: icims})
    assert identity.resolve_final_url(link) == icims
    assert identity.canonical_key(identity.resolve_final_url(link)).startswith("icims:")
