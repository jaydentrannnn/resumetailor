"""The public port: nobody comes in without Cloudflare's signed note (`web/access.py`)."""

import time
from datetime import datetime, timedelta

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from resume_tailor.accounts import store
from resume_tailor.web import access, serve
from resume_tailor.web import app as web_app

PRIVATE, PUBLIC = "http://private.test", "https://public.test"
ISSUER = "https://friends.cloudflareaccess.com"
KEY, OTHER_KEY = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in "ab")


class _Client(TestClient):
    """Arrives at the port given, whatever address the request names."""

    def __init__(self, port, **kwargs):
        async def app(scope, receive, send):
            if scope["type"] == "http":
                scope = {**scope, "server": ("10.0.0.2", port)}
            await web_app.app(scope, receive, send)
        super().__init__(app, **kwargs)


@pytest.fixture
def cloudflare(on_server, monkeypatch):
    """Cloudflare's key page. `asked` counts how often it was read."""
    for name, value in {
        "PUBLIC_PORT": "8081", "ACCESS_TEAM": "friends", "ACCESS_AUD": "this-app",
        "ALLOWED_HOSTS": "private.test,public.test",
    }.items():
        monkeypatch.setenv(f"RESUME_TAILOR_{name}", value)
    monkeypatch.setattr(access, "_keys", access._Keys())

    class Page:
        asked, down = 0, False

        def __call__(self, url, **_kwargs):
            assert url == f"{ISSUER}/cdn-cgi/access/certs"
            self.asked += 1
            if self.down:
                raise httpx.ConnectError("no route")
            key = jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True)
            return httpx.Response(200, json={"keys": [{**key, "kid": "k1"}]},
                                  request=httpx.Request("GET", url))
    page = Page()
    monkeypatch.setattr(access.httpx, "get", page)
    return page


@pytest.fixture
def bea(cloudflare):
    person = store.add_person("Bea", email="bea@example.com")
    store.accept_notice(person.id)
    return person


@pytest.fixture
def public():
    return _Client(8081, base_url=PUBLIC)


@pytest.fixture
def private():
    return _Client(8080, base_url=PRIVATE)


def note(email="bea@example.com", key=KEY, kid="k1", algorithm="RS256", **said):
    now = int(time.time())
    claims = {"iss": ISSUER, "aud": ["this-app"], "iat": now, "exp": now + 3600, "type": "app",
              "sub": "u1"} | ({"email": email} if email else {}) | said
    claims = {name: value for name, value in claims.items() if value is not None}
    return {access.HEADER: jwt.encode(claims, key, algorithm=algorithm, headers={"kid": kid})}


def test_a_checked_email_is_that_persons_account(public, bea):
    answer = public.get("/api/account", headers=note("Bea@Example.com"))
    assert (answer.status_code, answer.json()["name"]) == (200, "Bea")
    assert public.get("/api/jobs", headers=note()).status_code == 200
    assert store.last_seen(bea.id) is not None


HOUR = 3600


@pytest.mark.parametrize("headers", [
    {},
    {access.HEADER: "x.y.z"},
    note(key=OTHER_KEY),
    note(kid="unknown"),
    note(iss="https://strangers.cloudflareaccess.com"),
    note(aud=["another-app"]),
    note(exp=int(time.time()) - HOUR, iat=int(time.time()) - 2 * HOUR),
    note(iat=int(time.time()) + HOUR),
    note(type="org"),
    note(exp=None), note(iat=None), note(aud=None), note(email=None),
    note(key="a-shared-secret-of-at-least-32-bytes", algorithm="HS256"),
    note(key="", algorithm="none"),
], ids=["nothing", "garbage", "other key", "unknown key", "other team", "other app", "old",
        "from the future", "team session", "no end", "no start", "no app", "nobody", "HMAC",
        "unsigned"])
def test_nothing_else_is_believed(public, private, bea, headers):
    """Not even with a browser session or a link that would work on the private port."""
    session = {"Cookie": f"rt_session={store.issue(bea.id, 'browser')}"}
    laptop = {"X-RT-Token": store.issue(bea.id, "laptop")}
    for path in ("/api/jobs", "/api/account", "/api/health", "/", "/assets/x.js"):
        for more in ({}, session, laptop):
            answer = public.get(path, headers={**headers, **more}, follow_redirects=False)
            assert answer.status_code == 403, (path, more)
    assert private.get("/api/jobs", headers=session).status_code == 200


def test_a_cookie_or_link_means_nothing_on_the_public_port(public, bea, on_server):
    """The note decides, so nobody can sit on someone else's session."""
    ann = {"Cookie": f"rt_session={store.issue(on_server.id, 'browser')}"}
    assert public.get("/api/account", headers={**note(), **ann}).json()["name"] == "Bea"
    link = store.issue(on_server.id, "signin")
    answer = public.get("/", params={"t": link}, headers=note(), follow_redirects=False)
    assert "set-cookie" not in answer.headers
    assert store.redeem(link) is not None  # still unused


def test_an_email_without_an_account(public, bea):
    answer = public.get("/api/account", headers=note("stranger@example.com"))
    assert (answer.status_code, answer.json()["error"]) == (403, "no_account")
    page = public.get("/", headers={**note("stranger@example.com"), "Accept": "text/html"})
    assert page.status_code == 403 and "no account here" in page.text
    assert "/cdn-cgi/access/logout?returnTo=https%3A%2F%2Fpublic.test%2F" in page.text


def test_signing_someone_out_ends_the_sign_in_cloudflare_still_has(public, bea):
    before = note(iat=int(time.time()) - 60)
    assert public.get("/api/jobs", headers=before).status_code == 200
    store.sign_out(bea.id)
    assert public.get("/api/jobs", headers=before).status_code == 401
    page = public.get("/apply", headers={**before, "Accept": "text/html"}, follow_redirects=False)
    assert page.status_code == 303
    assert page.headers["location"].startswith("/cdn-cgi/access/logout?returnTo=")
    later = datetime.fromisoformat(store.get(bea.id).signed_out_at) + timedelta(seconds=5)
    assert public.get("/api/jobs", headers=note(iat=int(later.timestamp()))).status_code == 200


def test_a_paused_person_is_refused(public, bea):
    store.set_status(bea.id, "paused")
    answer = public.get("/api/jobs", headers=note())
    assert (answer.status_code, answer.json()["error"]) == (403, "paused")


def test_a_laptop_needs_its_own_code_besides_the_service_token(public, bea):
    service = note(email=None, common_name="client-id.access", sub="")
    assert public.get("/api/jobs", headers=service).status_code == 403
    code = {"X-RT-Token": store.issue(bea.id, "laptop")}
    assert public.get("/api/account", headers={**service, **code}).json()["name"] == "Bea"
    store.sign_out(bea.id, "laptop")
    assert public.get("/api/account", headers={**service, **code}).status_code == 401


def test_cloudflare_cannot_reach_the_private_port(private, bea):
    session = {"Cookie": f"rt_session={store.issue(bea.id, 'browser')}"}
    for path in ("/api/jobs", "/"):
        answer = private.get(path, headers={**session, **note(), "CF-Ray": "8f-LAX"})
        assert answer.status_code == 404, path


def test_the_keys_are_kept_while_cloudflare_is_away(public, bea, cloudflare, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(access.time, "monotonic", lambda: clock[0])
    for _ in range(3):
        assert public.get("/api/jobs", headers=note()).status_code == 200
    assert cloudflare.asked == 1
    for _ in range(3):  # made-up keys do not make us ask over and over
        assert public.get("/api/jobs", headers=note(kid="new")).status_code == 403
    assert cloudflare.asked == 1
    clock[0] += 2 * HOUR
    cloudflare.down = True
    assert public.get("/api/jobs", headers=note()).status_code == 200
    assert cloudflare.asked == 2


def test_nobody_comes_in_before_the_keys_are_known(public, bea, cloudflare):
    cloudflare.down = True
    answer = public.get("/api/jobs", headers=note())
    assert (answer.status_code, answer.json()["error"]) == (503, "access")


@pytest.mark.parametrize("missing", ["RESUME_TAILOR_ACCESS_TEAM", "RESUME_TAILOR_ACCESS_AUD"])
def test_a_public_port_that_cannot_check_stays_closed(
    public, bea, monkeypatch, capsys, missing
):
    monkeypatch.delenv(missing)
    assert public.get("/api/jobs", headers=note()).status_code == 503
    monkeypatch.setattr(serve, "_listen", lambda port: pytest.fail("opened a port"))
    assert serve.main() == 1
    assert missing in capsys.readouterr().err


def test_other_sites_may_not_frame_the_app(public, private, bea):
    for answer in (public.get("/api/jobs", headers=note()), private.get("/api/jobs")):
        assert answer.headers["x-frame-options"] == "SAMEORIGIN"
        assert answer.headers["x-content-type-options"] == "nosniff"
