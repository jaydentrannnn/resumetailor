"""Every response in these tests comes from a generated, local job board."""

import threading
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from types import SimpleNamespace

import httpx
import pytest

from resume_tailor import accounts, config
from resume_tailor.accounts import store
from resume_tailor.apply.discovery import (
    ats_api,
    boards,
    fetch_jd,
    job_apis,
    public_pages,
    sources,
)
from resume_tailor.infra import polite_fetch
from resume_tailor.web.schemas import SourceConfig

README = "https://raw.githubusercontent.com/example/jobs/main/README.md"
BOARD = "https://boards-api.greenhouse.io/v1/boards/example/jobs"
POSTING = BOARD + "/55?content=true"
WORKDAY = "https://example.wd1.myworkdayjobs.com/wday/cxs/example/Jobs/jobs"
SEARCH = {"limit": 20, "offset": 0, "searchText": "", "appliedFacets": {}}


def answer(monkeypatch, send):
    monkeypatch.setattr(polite_fetch, "request", lambda method, url, **kw: send(url, **kw))


@pytest.fixture
def network(monkeypatch):
    calls = []

    def send(url, **kwargs):
        request = httpx.Request("POST" if "json" in kwargs else "GET", url,
                                params=kwargs.get("params"), headers=kwargs.get("headers"),
                                json=kwargs.get("json"))
        calls.append(request)
        if url.endswith("/README.md"):
            return httpx.Response(200, text="Public list", request=request)
        return httpx.Response(200, json={"jobs": [{"id": i, "title": "Engineer"}
                                                   for i in range(1, 9)],
                                         "content": "Posted opportunity " * 50,
                                         "jobPostings": [], "data": []}, request=request)

    answer(monkeypatch, send)
    return calls


def get(url=README, **kwargs):
    return public_pages.get(url, follow_redirects=True, **kwargs)


def test_generated_sources_for_six_people(on_server, network, monkeypatch):
    people = [on_server.id] + [store.add_person(f"Reader {i}").id for i in range(5)]

    def run():
        for person in people:
            with accounts.acting_as(person):
                assert sources.fetch_readme(README) == "Public list"
                jobs = boards.list_board("greenhouse", "example")
                assert len(jobs) == 8
                for job in jobs:
                    key = "greenhouse:example:" + job.id
                    assert fetch_jd.fetch_jd(job.url, canonical_key=key).method == "api"
                assert boards.list_board("workday", "example.wd1/example/Jobs") == []

    with monkeypatch.context() as patch:
        patch.setattr(public_pages, "get", partial(polite_fetch.request, "GET"))
        patch.setattr(public_pages, "post", partial(polite_fetch.request, "POST"))
        run()
    assert len(network) == 66
    network.clear()
    run()
    assert len(network) == 11
    contents = (config.shared_dir() / "public_pages.db").read_bytes()
    assert all(person.encode() not in contents for person in people)


@pytest.mark.parametrize("url", [
    "https://unlisted.example/jobs",
    README + "?key=private", README + "?anything=private", README + "#private",
    README.replace("https:", "http:"), README.replace("https://", "https://me:pw@"),
    README.replace(".com/", ".com:444/"), README.replace(".com/", ".com.evil.invalid/"),
    README.replace(".com/", ".com./"), README.replace(".com/", ".com@evil.invalid/"),
    README.replace(".com/", ".com%2fevil.invalid/"), README.replace("/main/", "/x/../main/"),
    BOARD + "?app_key=private", POSTING + "&id=person",
    "https://example.myworkdayjobs.com.evil.invalid/site/job/42",
    "https://example.myworkdayjobs.com/site/job/42?candidate=me",
    "https://boards.greenhouse.io/embed/job_app?token=secret",
])
def test_unknown_or_ambiguous_url_not_shared(on_server, network, url):
    get(url)
    get(url)
    assert len(network) == 2
    assert not (config.shared_dir() / "public_pages.db").exists()


@pytest.mark.parametrize("kwargs", [
    {"headers": {"Host": "other.invalid"}}, {"headers": {"Cookie": "private"}},
    {"headers": {"Authorization": "Bearer private"}}, {"headers": {"X-API-Key": "private"}},
    {"headers": {"User-Agent": "me"}}, {"headers": {"X-Forwarded-Host": "other.invalid"}},
    {"headers": {"Accept": "application/json", "X-Secret": "secret"}},
    {"cookies": {"key": "private"}}, {"auth": ("me", "secret")}, {"params": {"user": "me"}},
])
def test_personal_requests_cannot_seed_or_read_public_copy(on_server, network, kwargs):
    get(**kwargs)
    get()
    get(**kwargs)
    get()
    assert len(network) == 3


def test_redirect_chain_and_cookie_checked_before_publishing(on_server, monkeypatch):
    private = "https://not-public.invalid/page"
    token = "https://boards.greenhouse.io/embed/job_app?token=123"
    landed = "https://boards.greenhouse.io/embed/job_app?for=example&token=123"
    hops = [
        (private, []),
        (landed, [httpx.Request("GET", private)]),
        (landed, [httpx.Request("GET", token, headers={"Cookie": "secret"})]),
        (landed + "&user=secret", []),
        (landed, []),
    ]

    def send(url, **kwargs):
        final, history = hops.pop(0)
        return httpx.Response(
            200, text="unsafe" if hops else "safe", request=httpx.Request("GET", final),
            history=[httpx.Response(302, request=r) for r in history],
            headers={"Set-Cookie": "session=secret"},
        )

    answer(monkeypatch, send)
    for _ in range(4):
        assert get(token).text == "unsafe"
    assert get(token).text == "safe"
    assert str(get(token).url) == landed
    assert "set-cookie" not in get(token).headers
    data = (config.shared_dir() / "public_pages.db").read_bytes()
    assert b"secret" not in data and b"unsafe" not in data


def test_post_only_workday_search_and_exact_body(on_server, network):
    for _ in range(2):
        for url, body in [
            (WORKDAY, SEARCH), (WORKDAY, SEARCH | {"offset": 20}),
            (WORKDAY, SEARCH | {"person": "me"}), (WORKDAY, SEARCH | {"searchText": "me"}),
            (WORKDAY, SEARCH | {"appliedFacets": {"id": "me"}}), (BOARD, SEARCH),
            (WORKDAY + "?user=me", SEARCH),
        ]:
            public_pages.post(url, follow_redirects=True, json=body)
    assert len(network) == 12
    assert [r.method for r in network] == ["POST"] * 12


def test_private_apis_and_public_search_parameters(on_server, network, monkeypatch):
    monkeypatch.setattr(config, "credential", lambda k: "private-" + k)
    monkeypatch.delenv("RESUME_TAILOR_FREEHIRE_URL", raising=False)
    for _ in range(2):
        for provider in ("adzuna", "usajobs", "freehire"):
            source = SourceConfig(id="search", kind="job_search", provider=provider, query="data")
            job_apis.job_search_rows(source)
    assert len(network) == 5
    source.query = "nurse"
    job_apis.job_search_rows(source)
    assert len(network) == 6
    data = (config.shared_dir() / "public_pages.db").read_bytes()
    assert b"private-" not in data


def test_ashby_board_and_posting_share_the_same_fetch(on_server, network):
    boards.list_board("ashby", "example")
    ats_api.fetch_posting("ashby:example:1")
    ats_api.clear_ashby_cache()
    ats_api.fetch_posting("ashby:example:2")
    assert len(network) == 1


def test_ttl_and_exact_headers(on_server, network, monkeypatch):
    now = 0
    monkeypatch.setattr(public_pages, "time", SimpleNamespace(time=lambda: now))
    for instant in [0, 10, 10801, 21601]:
        now = instant
        get()
        get(POSTING)
        get(POSTING, headers={"Accept": "application/json"})
    assert len(network) == 3 + 2 * 2


def test_error_cannot_stick(on_server, monkeypatch):
    now = 0
    monkeypatch.setattr(public_pages, "time", SimpleNamespace(time=lambda: now))
    codes = iter([503, 200])

    def send(url, **kw):
        return httpx.Response(next(codes), request=httpx.Request("GET", url))

    answer(monkeypatch, send)
    assert get().status_code == get().status_code == 503
    now = 61
    assert get().status_code == 200


def test_empty_answer_cannot_stick(on_server, monkeypatch):
    now = 0
    monkeypatch.setattr(public_pages, "time", SimpleNamespace(time=lambda: now))
    texts = iter(["", "Public list"])
    answer(monkeypatch, lambda url, **kw: httpx.Response(
        200, text=next(texts), request=httpx.Request("GET", url)))
    assert get().text == ""
    now = 61
    assert get().text == "Public list"


def test_one_huge_page_cannot_push_out_the_others(on_server, monkeypatch):
    monkeypatch.setattr(public_pages, "_MAX_BYTES", 4000)
    calls = []

    def send(url, **kw):
        calls.append(url)
        return httpx.Response(200, text="x" * (3500 if "huge" in url else 10),
                              request=httpx.Request("GET", url))

    answer(monkeypatch, send)
    huge = README.replace("example", "huge")
    for url in [README, huge, README, huge]:
        get(url)
    assert calls == [README, huge, huge]


def test_real_client_redirects(on_server, monkeypatch):
    """The chain httpx itself builds, cookies it picked up on the way included."""
    token = "https://boards.greenhouse.io/embed/job_app?token=%d"
    calls = []

    def board(request):
        calls.append(str(request.url))
        if "for=" in str(request.url):
            return httpx.Response(200, text="Posting")
        cookie = {"set-cookie": "visitor=1; Path=/"} if "token=2" in str(request.url) else {}
        landed = str(request.url).replace("?", "?for=example&")
        return httpx.Response(302, headers={"location": landed, **cookie})

    monkeypatch.setattr(polite_fetch, "_transport", lambda: httpx.MockTransport(board))
    assert get(token % 1).text == get(token % 1).text == "Posting"
    assert len(calls) == 2
    get(token % 2)
    get(token % 2)
    assert len(calls) == 6


def test_oldest_evicted_first_and_desktop_bypasses(on_server, network, monkeypatch):
    monkeypatch.setattr(public_pages, "_MAX_BYTES", 400)
    first, second, third = [README.replace("example", x) for x in ["one", "two", "three"]]
    for url in [first, second, first, third, second, third, first]:
        get(url)
    assert [str(r.url) for r in network] == [first, second, third, first]
    monkeypatch.delenv("RESUME_TAILOR_ROLE")
    get(first)
    get(first)
    assert len(network) == 6


def test_two_people_wait_for_one_download(on_server, monkeypatch):
    bob = store.add_person("Bob").id
    entered, release, waiting = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def send(url, **kw):
        calls.append(url)
        entered.set()
        assert release.wait(5)
        return httpx.Response(200, text="shared", request=httpx.Request("GET", url))

    def other():
        with accounts.acting_as(bob):
            waiting.set()
            return get()

    answer(monkeypatch, send)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(config.carry_person(get))
        assert entered.wait(5)
        second = pool.submit(other)
        assert waiting.wait(5) and not second.done()
        release.set()
        assert first.result().text == second.result().text == "shared"
    assert calls == [README]
