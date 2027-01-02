"""The owner's key: where it may go, for whom, and for how much. No network: `httpx` is
replaced, so what reaches it is what would have been sent."""

import asyncio
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress

import httpx
import pytest
from pydantic import BaseModel

from resume_tailor import accounts, config
from resume_tailor.accounts import ai_access, fence, permissions, spending, store
from resume_tailor.infra import llm, secret_store

KEY = "owner-key-value"
MODEL = "gemini-3.5-flash-lite"
IN, OUT = ai_access.PRICES[MODEL]


class Answer(BaseModel):
    title: str


class Provider:
    """Answers like Gemini and remembers what it was sent."""

    def __init__(self, status=200, usage=(1000, 200, 1500), raises=None, takes=0.0):
        self.status, self.usage, self.raises, self.takes = status, usage, raises, takes
        self.sent = []

    def __call__(self, url, *, headers=None, json=None, timeout=None):
        self.sent.append((url, (headers or {}).get("Authorization"), json))
        time.sleep(self.takes)
        if self.raises:
            raise self.raises
        body = {"choices": [{"message": {"content": '{"title": "x"}'}, "finish_reason": "stop"}]}
        if self.status != 200:
            body = {"error": {"message": "project 12345 of owner@example.com"}}
        elif self.usage:
            keys = ("prompt_tokens", "completion_tokens", "total_tokens")
            body["usage"] = dict(zip(keys, self.usage, strict=True))
        return httpx.Response(self.status, json=body)


@pytest.fixture
def bea(on_server, monkeypatch):
    monkeypatch.setenv("RESUME_TAILOR_SECRETS_BACKEND", "file")
    secret_store.reset_backend()
    monkeypatch.setattr(llm, "_sleep", lambda _seconds: None)
    monkeypatch.setattr(llm.model_queue, "owner_key_queue", llm.model_queue._OwnerKeyQueue())
    ai_access.set_owner_key(KEY)
    person = store.add_person("Bea").id
    yield person
    secret_store.reset_backend()


@pytest.fixture
def provider(monkeypatch):
    def use(**how):
        made = Provider(**how)
        monkeypatch.setattr(llm.httpx, "post", made)
        return made
    return use


def grant(person, usd=5.0, models=(MODEL,)):
    permissions.save(person, permissions.Permissions(ai="granted", models=models, monthly_usd=usd))


def ask(max_tokens=1000):
    client = llm.client_for("extract")
    return client.messages.parse(
        model=config.model_for("extract"), max_tokens=max_tokens, system="s",
        messages=[{"role": "user", "content": "hello"}], output_format=Answer,
    ).parsed_output


# ---- Where the key goes ----------------------------------------------------------------


@pytest.mark.parametrize("wanted", [
    "openai:gpt@http://10.0.0.5/v1",
    f"gemini:{MODEL}@http://10.0.0.5/v1",
    "gemini:gemini-4-carbon",
    "ollama:gemma4:cloud",
    {"provider": "openai", "model": MODEL, "origin": "custom", "base_url": "http://evil.test/v1",
     "credential_ref": ai_access.GRANTED},
])
def test_whatever_they_choose_the_key_goes_to_the_provider_for_an_allowed_model(
    bea, provider, wanted
):
    grant(bea)
    sent = provider().sent
    with accounts.acting_as(bea), config.pinned(wanted):
        assert ask().title == "x"
    [(url, auth, payload)] = sent
    assert url == f"{ai_access.ADDRESS}/chat/completions"
    assert auth == f"Bearer {KEY}"
    assert payload["model"] == MODEL


def test_they_may_choose_among_the_allowed_models(bea, provider):
    grant(bea, models=(MODEL, "gemini-4-hydrogen"))
    sent = provider().sent
    with accounts.acting_as(bea), config.pinned("gemini:gemini-4-hydrogen"):
        ask()
    assert sent[0][2]["model"] == "gemini-4-hydrogen"


def test_nothing_else_returns_the_key(bea):
    grant(bea)
    fence.install()
    with accounts.acting_as(bea):
        assert config.api_key_for("extract") == ""
        for name in (ai_access.GRANTED, "GEMINI_API_KEY", ai_access.PROVIDER):
            assert config.credential(name) == ""
        for address in ("http://evil.test", ai_access.ADDRESS + "/"):
            with pytest.raises(permissions.NotAllowed):
                ai_access.owner_key(
                    config.backend_for("extract")._replace(base_url=address)
                )
        files = list(config.shared_dir().glob("accounts_keys*"))
        assert len(files) == 2
        for file in files:
            with pytest.raises(config.NoPerson):
                file.read_bytes()


def test_a_run_saved_with_the_owners_key_does_not_keep_it(bea, provider):
    grant(bea)
    with accounts.acting_as(bea):
        saved = config.backend_spec_for("extract")
        permissions.save(bea, permissions.Permissions(ai="own"))
        sent = provider().sent
        with config.pinned(saved), pytest.raises(llm.LLMError, match="No API key"):
            ask()
    assert sent == []


def test_a_client_made_before_the_grant_ended_is_refused(bea, provider):
    grant(bea)
    sent = provider().sent
    with accounts.acting_as(bea):
        client = llm.client_for("extract")
        permissions.save(bea, permissions.Permissions(ai="none"))
        with pytest.raises(llm.LLMError, match="no longer"):
            client.messages.parse(model=MODEL, max_tokens=10, system="s", messages=[],
                                  output_format=Answer)
    assert sent == []


@pytest.mark.parametrize("wanted", [
    "ollama:gemma4:cloud",
    "ollama:gemma4@http://192.168.1.20:11434/v1",
    "gemini:gemini-4-hydrogen@http://localhost:8080",
    "openai:gpt@http://127.0.0.1:8080/v1",
    "claude-sonnet-5@http://10.0.0.5",
    "vertex_ai:gemini-4-hydrogen",
    {"provider": "vertex_ai", "origin": "gemini", "model": "m", "base_url": ai_access.ADDRESS},
    {"provider": "openai", "origin": "custom", "model": "m", "base_url": "https://api.openai.com/v1"},
])
def test_their_own_key_goes_only_to_known_providers(bea, provider, monkeypatch, wanted):
    # A checkout's `.env` may point Ollama at its cloud, which is a known provider.
    monkeypatch.setattr(config, "OLLAMA_BASE_URL", "http://localhost:11434/v1")
    sent = provider().sent
    with accounts.acting_as(bea), config.pinned(wanted):
        with pytest.raises(llm.LLMError, match="On the server, choose"):
            ask()
        with pytest.raises(llm.LLMError, match="On the server, choose"):
            llm.async_client_for("extract")
    assert sent == []


def test_their_own_key_works_and_costs_the_owner_nothing(bea, provider):
    sent = provider().sent
    with accounts.acting_as(bea), config.pinned(f"gemini:{MODEL}"):
        secret_store.set("api_key:GEMINI_API_KEY", "her-own")
        ask()
    assert sent[0][1] == "Bearer her-own"
    assert spending.usage(bea).requests == 0


def test_no_ai_means_none(bea, provider):
    permissions.save(bea, permissions.Permissions(ai="none"))
    sent = provider().sent
    with accounts.acting_as(bea), config.pinned(f"gemini:{MODEL}"):
        secret_store.set("api_key:GEMINI_API_KEY", "her-own")
        with pytest.raises(llm.LLMError, match="turned off"):
            ask()
        assert config.credential_gaps(f"gemini:{MODEL}") == [
            "AI is turned off for this account. Ask whoever runs the server."
        ]
    assert sent == []


def test_the_providers_words_about_the_owner_are_not_repeated(bea, provider):
    grant(bea)
    provider(status=403)
    with accounts.acting_as(bea), pytest.raises(llm.LLMError) as refused:
        ask()
    assert "12345" not in str(refused.value) and "owner@" not in str(refused.value)
    assert refused.value.status == 403


@pytest.mark.parametrize("bad", [
    {"models": ()}, {"models": ("gemini-3.5-flash",)}, {"models": (MODEL, "gemini-4")},
    {"monthly_usd": 0.0},
])
def test_a_grant_that_cannot_be_limited_is_not_saved(bea, bad):
    wanted = {"ai": "granted", "models": (MODEL,), "monthly_usd": 5.0} | bad
    with pytest.raises(store.AccountError):
        permissions.save(bea, permissions.Permissions(**wanted))
    assert permissions.of(bea).ai == "own"


# ---- What it costs ---------------------------------------------------------------------


def test_reasoning_is_counted_as_output(bea, provider):
    grant(bea)
    provider(usage=(1000, 200, 1500))
    with accounts.acting_as(bea):
        ask()
    used = spending.usage(bea)
    assert (used.input_tokens, used.output_tokens, used.requests) == (1000, 500, 1)
    assert used.usd == pytest.approx((1000 * IN + 500 * OUT) / 1e6)


@pytest.mark.parametrize(("how", "costs"), [
    ({"status": 400}, False),
    ({"status": 503}, False),
    ({"raises": httpx.ConnectError("no route")}, False),
    ({"raises": httpx.ReadTimeout("silence")}, True),
    ({"usage": None}, True),
])
def test_a_request_without_a_known_cost(bea, provider, how, costs):
    """Refused or never sent: free. Sent and unknown: the most it could have cost."""
    grant(bea)
    provider(**how)
    with accounts.acting_as(bea), suppress(llm.LLMError):
        ask(max_tokens=1000)
    used = spending.usage(bea).usd
    assert (used >= 1000 * OUT / 1e6) if costs else used == 0


def test_nothing_is_sent_once_the_limit_has_no_room(bea, provider):
    grant(bea, usd=0.004)
    sent = provider(usage=(1000, 900, 1900)).sent
    with accounts.acting_as(bea):
        ask(max_tokens=1000)
        with pytest.raises(llm.LLMError, match="monthly|month's AI limit"):
            ask(max_tokens=1000)
    assert len(sent) == 1


def test_requests_at_the_same_moment_cannot_pass_the_limit(bea, provider, monkeypatch):
    """Twenty at once, each really costing nearly all it could, with room for six."""
    monkeypatch.setattr(ai_access, "_POLL_S", 0.01)
    limit = 0.02
    grant(bea, usd=limit)
    provider(usage=(300, 950, 1250), takes=0.05)
    seen = []
    watching = threading.Event()

    def watch():
        while not watching.wait(0.005):
            seen.append(spending.usage(bea).usd)

    def one(_):
        with accounts.acting_as(bea):
            try:
                ask(max_tokens=1000)
                return True
            except llm.LLMError:
                return False

    watcher = threading.Thread(target=watch)
    watcher.start()
    try:
        with ThreadPoolExecutor(20) as pool:
            worked = sum(pool.map(one, range(20)))
    finally:
        watching.set()
        watcher.join()
    assert 0 < worked < 20
    assert max(seen) <= limit and spending.usage(bea).usd <= limit
    assert spending.usage(bea).requests == worked


def test_a_long_wait_for_the_account_list_loses_no_answer(bea, monkeypatch):
    monkeypatch.setattr(store, "_BUSY_S", 0.05)
    record = spending.set_aside(bea, "m", (1, 1), input_tokens=9, output_tokens=9, monthly_usd=1)
    held, done = threading.Event(), threading.Event()

    def busy():
        with store._changing():
            held.set()
            done.wait(0.5)

    other = threading.Thread(target=busy)
    other.start()
    held.wait()
    spending.settle(record, (1, 1), 3, 4)
    done.set()
    other.join()
    assert spending.usage(bea).output_tokens == 4


@pytest.mark.parametrize("status", [200, 400])
def test_an_answer_is_used_even_if_its_cost_cannot_be_saved(bea, provider, monkeypatch, status):
    def locked(*_args):
        raise sqlite3.OperationalError("database is locked")

    grant(bea)
    provider(usage=(3, 4, 7), status=status)
    monkeypatch.setattr(spending, "settle", locked)
    monkeypatch.setattr(spending, "give_back", locked)
    with accounts.acting_as(bea):
        if status == 200:
            assert ask(max_tokens=1000).title == "x"
        else:
            with pytest.raises(llm.LLMError):
                ask(max_tokens=1000)
    assert spending.usage(bea).usd >= 1000 * OUT / 1e6  # counted high, never low


def test_one_persons_limit_is_not_anothers(bea, provider):
    grant(bea, usd=0.004)
    cal = store.add_person("Cal").id
    grant(cal, usd=0.004)
    provider(usage=(1000, 900, 1900))
    for person in (bea, cal):
        with accounts.acting_as(person):
            ask(max_tokens=1000)
    assert spending.usage(bea) == spending.usage(cal)
    assert spending.month_total() == pytest.approx(2 * spending.usage(bea).usd)


def test_after_a_crash_an_unanswered_request_counts_in_full(bea):
    spending.set_aside(bea, MODEL, (IN, OUT), input_tokens=0, output_tokens=1_000_000,
                       monthly_usd=5)
    spending.close_unfinished()
    with pytest.raises(spending.LimitReached):
        spending.set_aside(bea, MODEL, (IN, OUT), input_tokens=0, output_tokens=1_000_000,
                           monthly_usd=OUT * 1.5)


def test_the_async_client_is_limited_too(bea, monkeypatch):
    grant(bea, usd=0.004)
    sent = []

    def answer(request):
        sent.append((str(request.url), request.headers["authorization"]))
        return httpx.Response(200, json={
            "choices": [{"message": {"content": '{"title": "x"}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 900, "total_tokens": 1900},
        })

    real = httpx.AsyncClient
    monkeypatch.setattr(llm.httpx, "AsyncClient",
                        lambda: real(transport=httpx.MockTransport(answer)))

    async def twice():
        async with llm.async_client_for("answer") as client:
            for _ in range(2):
                await client.messages.parse(
                    model=MODEL, max_tokens=1000, system="s", messages=[], output_format=Answer,
                )

    with accounts.acting_as(bea), pytest.raises(llm.LLMError, match="month's AI limit"):
        asyncio.run(twice())
    assert sent == [(f"{ai_access.ADDRESS}/chat/completions", f"Bearer {KEY}")]


def test_the_owners_key_has_one_line_for_everyone(bea, provider):
    """A provider limit one person hits is the key's, so the others pause as well."""
    grant(bea)
    cal = store.add_person("Cal").id
    grant(cal)
    sent = provider(status=429).sent
    with accounts.acting_as(bea), pytest.raises(llm.LLMError):
        ask()
    before = len(sent)
    with accounts.acting_as(cal), pytest.raises(llm.LLMError, match="paused"):
        ask()
    assert len(sent) == before


def test_a_desktop_has_no_limits(monkeypatch, provider):
    provider()
    with config.pinned("ollama:gemma4@http://192.168.1.20:11434/v1"):
        assert ask().title == "x"
        assert ai_access.refusal(config.backend_for("extract")) == ""
        assert json.dumps(config.backend_spec_for("extract")).count("192.168.1.20") == 1
