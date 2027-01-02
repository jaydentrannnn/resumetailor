"""A connected laptop's AI requests are the server's (`link/server_ai.py`,
`infra/home_server_llm.py`): its key, its model, its monthly limit."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from pydantic import BaseModel

from resume_tailor import config
from resume_tailor.accounts import ai_access, permissions, spending
from resume_tailor.accounts import store as account_store
from resume_tailor.infra import llm, secret_store
from resume_tailor.link import client_side as laptop
from resume_tailor.link import server_ai, settings

KEY = "owner-key-value"
MODEL = "gemini-3.5-flash-lite"


class Answer(BaseModel):
    title: str


@pytest.fixture
def ai(both, monkeypatch):
    """The laptop of Bea, who may use the owner's key; `sent` is what reached a provider."""
    sent: list[tuple[str, str]] = []

    def post(url, *, headers=None, json=None, timeout=None):
        request = httpx.Request("POST", url, headers=headers, json=json)
        if request.url.host == "home.example":
            return both.crossing(request)
        sent.append((request.url.host, request.headers.get("authorization", "")))
        return httpx.Response(200, request=request, json={
            "choices": [{"message": {"content": '{"title": "x"}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 200, "total_tokens": 1200},
        })

    monkeypatch.setattr(llm.httpx, "post", post)
    monkeypatch.setattr(llm, "_sleep", lambda _seconds: None)

    def add():
        ai_access.set_owner_key(KEY)
        both.person = account_store.add_person("Bea").id
        account_store.accept_notice(both.person)
        return account_store.issue(both.person, "laptop")

    both.be("server")
    token = add()
    both.be("laptop")
    both.code = settings.make_code(settings.Connection("https://home.example", token))
    both.providers = sent
    return both


def _grant(ai, usd=5.0):
    ai.be("server")
    permissions.save(ai.person, permissions.Permissions(
        ai="granted", models=(MODEL,), monthly_usd=usd,
    ))
    ai.be("laptop")


def _ask(purpose="answer"):
    return llm.client_for(purpose).messages.parse(
        model=config.model_for(purpose), max_tokens=1000, system="s",
        messages=[{"role": "user", "content": "hello"}], output_format=Answer,
    ).parsed_output.title


def test_the_owners_key_answers_on_the_server_and_counts(ai):
    _grant(ai)
    view = laptop.connect(ai.code)
    assert view.ai_model == MODEL
    assert _ask() == "x"
    assert ai.providers == [("generativelanguage.googleapis.com", f"Bearer {KEY}")]
    assert ai.sent[-1] == ("POST", "/api/link/ai/heavy/chat/completions")
    assert _ask("rewrite") == "x" and "light" in ai.sent[-1][1]
    ai.be("server")
    assert spending.usage(ai.person).usd > 0
    ai.be("laptop")
    for path in ai.roots["laptop"]["DATA_ROOT"].rglob("*"):
        assert not path.is_file() or KEY.encode() not in path.read_bytes()


def test_the_monthly_limit_is_said_in_its_own_words(ai):
    _grant(ai, usd=0.000001)
    laptop.connect(ai.code)
    with pytest.raises(llm.LLMError, match="limit"):
        _ask()
    assert not ai.providers


def test_without_ai_on_the_server_the_laptop_uses_its_own_key(ai, monkeypatch):
    laptop.connect(ai.code)
    assert server_ai.route("answer") is None
    monkeypatch.setenv("GEMINI_API_KEY", "mine")
    with config.pinned("gemini:gemini-own"):
        assert _ask() == "x"
    assert ai.providers == [("generativelanguage.googleapis.com", "Bearer mine")]


def test_while_the_server_is_away_the_laptops_own_key_answers(ai, monkeypatch):
    _grant(ai)
    laptop.connect(ai.code)
    monkeypatch.setenv("GEMINI_API_KEY", "mine")
    ai.away = True
    with config.pinned("gemini:gemini-own"):
        assert _ask() == "x"
        assert ai.providers == [("generativelanguage.googleapis.com", "Bearer mine")]
        asked = len(ai.sent)
        assert _ask() == "x" and len(ai.sent) == asked  # not asked again for a minute


def test_away_without_a_key_of_its_own_says_so(ai, monkeypatch):
    _grant(ai)
    laptop.connect(ai.code)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    ai.away = True
    with config.pinned("gemini:gemini-own"), pytest.raises(llm.LLMError, match="home server"):
        _ask()


def test_form_answers_use_the_same_way(ai, monkeypatch):
    """Fill asks through the async client."""
    _grant(ai)
    laptop.connect(ai.code)

    async def ask():
        async with llm.async_client_for("answer") as client:
            return (await client.messages.parse(
                model=config.model_for("answer"), max_tokens=1000, system="s",
                messages=[{"role": "user", "content": "hello"}], output_format=Answer,
            )).parsed_output.title

    assert asyncio.run(ask()) == "x"
    assert [host for host, _key in ai.providers] == ["generativelanguage.googleapis.com"]


def test_a_member_without_ai_is_refused_on_the_server(ai):
    laptop.connect(ai.code)
    answer = httpx.Client().post(
        "https://home.example/api/link/ai/heavy/chat/completions",
        json={"messages": [{"role": "user", "content": "x"}], "max_tokens": 10},
        headers=settings.active().headers(),
    )
    assert answer.status_code == 424 and not ai.providers


def teardown_module():
    secret_store.reset_backend()
