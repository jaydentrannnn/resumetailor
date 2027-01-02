"""AI requests between a connected laptop and its home server.

The laptop's half is `infra.llm`'s own client with the server's address and sign-in
(`client`, `async_client`); `link.server_ai` decides when it is used. When the server does
not answer, the same request goes to this computer's own model, where it has one.

The server's half is `relay`: it sends one request on as the person who signed in, with
their permissions, key, model and monthly limit, and returns the text. The laptop checks
the text against the schema it asked for, as with any other provider.
"""

from __future__ import annotations

from typing import Any

import httpx

from resume_tailor import config
from resume_tailor.link import models, server_ai

from . import fake_llm, llm

#: What the server answers when its own AI refused or failed: nothing to try again here.
AI_FAILED = 424
#: The provider refused the request's format, so the laptop asks for less structure.
BAD_FORMAT = 422


class ServerAway(llm.LLMError):
    """The home server did not answer."""


class FormatRefused(llm.LLMError):
    """The provider does not take this `response_format`."""


def check_status(response: httpx.Response) -> None:
    """Raise what an unsuccessful answer of the server means, in its own words."""
    if response.status_code >= 500:
        raise ServerAway("We couldn’t reach your home server.")
    try:
        detail = response.json()["detail"]
    except (ValueError, KeyError, TypeError):
        detail = ""
    raise llm.LLMError(
        detail if isinstance(detail, str) and detail
        else "Your home server refused this request, so check the connection in Settings."
    )


def _own(purpose: str, away: ServerAway, build: Any) -> Any:
    """This computer's own client, or the server's absence when it has none."""
    server_ai.failed()
    try:
        return build(purpose)
    except (RuntimeError, ValueError):
        raise away from None


class _Messages(llm._Messages):
    def __init__(self, client: _Client, purpose: str):
        super().__init__(client)
        self._purpose = purpose

    def parse(self, **request: Any) -> Any:
        try:
            return super().parse(**request)
        except ServerAway as away:
            own = _own(self._purpose, away, llm.client_for)
            own.timeout = self._client.timeout
            return own.messages.parse(**{**request, "model": config.model_for(self._purpose)})


class _Client(llm._OpenAICompatClient):
    def __init__(self, purpose: str, **options: Any):
        super().__init__(**options)
        self.messages = _Messages(self, purpose)

    def _post(self, payload: dict[str, Any]) -> httpx.Response:
        try:
            return super()._post(payload)
        except llm.LLMError as exc:
            raise _meaning(exc) from None


class _AsyncMessages(llm._AsyncMessages):
    def __init__(self, client: _AsyncClient, purpose: str):
        super().__init__(client)
        self._purpose = purpose

    async def parse(self, **request: Any) -> Any:
        try:
            return await super().parse(**request)
        except ServerAway as away:
            own = _own(self._purpose, away, llm.async_client_for)
            async with own:
                return await own.messages.parse(
                    **{**request, "model": config.model_for(self._purpose)}
                )


class _AsyncClient(llm._AsyncOpenAICompatClient):
    def __init__(self, purpose: str, **options: Any):
        super().__init__(**options)
        self.messages = _AsyncMessages(self, purpose)

    async def _post(self, payload: dict[str, Any], deadline: float) -> httpx.Response:
        try:
            return await super()._post(payload, deadline)
        except llm.LLMError as exc:
            raise _meaning(exc) from None


def _meaning(exc: llm.LLMError) -> llm.LLMError:
    if isinstance(exc.__cause__, httpx.RequestError):
        return ServerAway("We couldn’t reach your home server.")
    return exc


def _options(backend: config.Backend, purpose: str) -> dict[str, Any]:
    return {
        "base_url": backend.base_url, "api_key": "", "origin": backend.origin,
        "headers": server_ai.headers(),
        "structured_mode": config.structured_mode_for(purpose),
        "max_token_cap": config.max_token_cap_for(purpose),
    }


def client(backend: config.Backend, purpose: str) -> Any:
    return _Client(purpose, timeout=config.LLM_TIMEOUT, **_options(backend, purpose))


def async_client(backend: config.Backend, purpose: str) -> Any:
    return _AsyncClient(
        purpose, timeout=min(config.LLM_TIMEOUT, 60), **_options(backend, purpose)
    )


# ---- On the server --------------------------------------------------------------------


def relay(purpose: str, request: models.AiRequest) -> tuple[str, str | None]:
    """Send one laptop request on as the signed-in person: (text, why it stopped)."""
    if fake_llm.enabled():
        return "{}", "stop"
    backend = llm._backend_for(purpose)
    limit = min(request.max_tokens, config.max_token_cap_for(purpose))
    if backend.provider == "anthropic":
        return _from_claude(purpose, backend, request, limit)
    sender = llm.openai_client(backend, purpose)
    wanted = request.response_format
    if wanted and wanted.get("type") == "json_schema" and sender.structured_mode != "schema":
        wanted = {"type": "json_object"}
    effort = backend.effort if sender.send_effort else None
    while True:
        payload = llm._completion_payload(
            sender.base_url, backend.model, limit, request.messages, effort
        )
        if wanted:
            payload["response_format"] = wanted
        response = sender._post(payload)
        if not llm._rejected_effort(sender.base_url, payload, response):
            break
    if response.status_code in (400, 422) and wanted:
        raise FormatRefused("The AI provider does not take this format.")
    sender._check_status(response, backend.model)
    return sender._read(response, backend.model)


def _from_claude(
    purpose: str, backend: config.Backend, request: models.AiRequest, limit: int
) -> tuple[str, str | None]:
    import anthropic

    system = "\n\n".join(m["content"] for m in request.messages if m["role"] == "system")
    try:
        answer = llm.anthropic_client(backend, purpose).messages.create(
            model=backend.model, max_tokens=limit, system=system,
            messages=[m for m in request.messages if m["role"] != "system"],
        )
    except anthropic.APIError as exc:
        raise llm.LLMError(f"Claude did not answer ({type(exc).__name__}).") from exc
    text = "".join(block.text for block in answer.content if block.type == "text")
    return text, "length" if answer.stop_reason == "max_tokens" else "stop"
