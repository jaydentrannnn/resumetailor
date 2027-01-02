"""The provider boundary: where the pipeline gets a client from.

`jd.py`, `rewrite.py`, and `expand.py` remain the only modules that *call* a model. This
one decides which model they call, so that pointing a run at Ollama Cloud instead of
Claude is configuration rather than a code change.

The interface is `client.messages.parse(...)` -> object with `.parsed_output` and
`.stop_reason`. That shape is Anthropic's, and it is kept deliberately: it was already the
project's de-facto internal interface (both call sites use it, and every test fake
implements it), so adopting it as *the* interface meant the call bodies in `jd.py` and
`rewrite.py` did not have to change at all. Anthropic implements it natively; everything
else goes through `_OpenAICompatClient`, which translates.

The architectural invariant is untouched. This module moves plain strings and JSON, and
knows nothing about `.docx`, XML, or layout.

## Why OpenAI-compatible rather than one SDK per provider

Ollama (local and Cloud), LM Studio, vLLM, llama.cpp, OpenRouter, Groq, DeepSeek, Moonshot
and Z.ai all expose `/chat/completions` in OpenAI's shape. One adapter reaches all of them,
and `httpx` (already an Anthropic dependency) is enough — the request body is a dict. A
provider-specific SDK would add a dependency to reach a subset of the same endpoints.

## Why the schema goes in the prompt

Measured against `nemotron-3-super:cloud`, the intended target:

- `response_format: {json_schema, strict: true}` -> **HTTP 200 carrying markdown prose.**
  The parameter is accepted and silently unenforced.
- Ollama's own native `format: <schema>` on `/api/chat` -> **also prose.** Cloud models get
  no constrained decoding through either surface.
- `response_format: {json_object}` alone -> valid JSON, but an invented shape.
- **Schema in the system prompt + `json_object`** -> exact schema match, first attempt.

Two things follow, and they shape everything below. Non-compliance arrives as a **200**, not
a 4xx, so escalation keys on parse failure rather than status code. And a speculative
`json_schema` attempt is a round trip that always fails on this backend, which costs quota
rather than costing nothing — hence `config.LLM_STRUCTURED_MODE` defaults to "prompt".

That default is now per-provider, not global (`config.structured_mode_for`). Gemini's
OpenAI-compat shim is a different story from Ollama's: it genuinely constrains decoding, so
it defaults to "schema" instead. An explicit `LLM_STRUCTURED_MODE` still wins everywhere —
this only fills the gap where nothing was configured.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
from typing import Any, TypeVar

import httpx
import httpx2
from pydantic import BaseModel, ValidationError

from .. import config
from ..accounts import ai_access, permissions, spending
from . import fake_llm, llm_telemetry, model_queue, telemetry, vertex_catalog

T = TypeVar("T", bound=BaseModel)


def bound_client_timeout(client: Any, seconds: float) -> Any:
    """Shorten numeric or SDK timeouts without coercing an HTTP timeout object."""
    limit = max(0.001, float(seconds))
    if hasattr(client, "max_retries"):
        client.max_retries = 0
    current = getattr(client, "timeout", None)
    if isinstance(current, (int, float)):
        client.timeout = min(current, limit)
    elif current is not None and all(
        hasattr(current, key) for key in ("connect", "read", "write", "pool")
    ):
        values = {key: min(value, limit) if isinstance(value := getattr(current, key), (int, float))
                  else limit for key in ("connect", "read", "write", "pool")}
        client.timeout = type(current)(**values)
    elif hasattr(client, "with_options"):
        client = client.with_options(timeout=limit)
    return client


class LLMError(RuntimeError):
    """A provider call failed in a way no retry inside this module could repair.

    Subclasses `RuntimeError` so the existing handlers in `tailor.py` catch it without
    needing a new except clause. ``status`` is the provider's HTTP status, when it gave one.
    """

    def __init__(self, message: str = "", *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def unavailable(exc: BaseException) -> int | None:
    """The HTTP status (429 or 5xx) when ``exc`` means the model is at its limit or down:
    an `LLMError` carrying one, or an Anthropic SDK status error; else None."""
    status = getattr(exc, "status", None)
    if status is None:
        status = getattr(exc, "status_code", None)
    if isinstance(status, int) and (status == 429 or 500 <= status < 600):
        return status
    found = re.search(r"\bHTTP (429|5\d\d)\b", str(exc))
    return int(found.group(1)) if found else None


def _exhausted_error(base_url: str, wait: float) -> LLMError:
    return LLMError(
        f"{base_url}: requests paused after HTTP 429; retry in about "
        f"{max(1, round(wait / 60))} min",
        status=429,
    )


_JSON_INSTRUCTION = (
    "Return ONLY a single JSON object conforming to this JSON Schema. "
    "No prose, no explanation, no markdown fences.\n\n{schema}"
)


# --------------------------------------------------------------------------------------
# JSON recovery
# --------------------------------------------------------------------------------------


def _extract_json_object(text: str) -> str:
    """Pull the first complete JSON object out of a model response.

    Models without constrained decoding wrap JSON in ``` fences or introduce it with a
    sentence. Rather than regex the fences off (which breaks the moment a string value
    contains a brace), scan for the first `{` and track depth, skipping string literals
    and their escapes.

    Returns the text unchanged if no balanced object is found, so the caller's Pydantic
    error names the real problem instead of a slicing artefact.
    """
    start = text.find("{")
    if start == -1:
        return text

    depth = 0
    in_string = False
    escaped = False

    for i, ch in enumerate(text[start:], start):
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]

    return text


def _strictify(schema: dict[str, Any]) -> dict[str, Any]:
    """Rewrite a Pydantic schema into the subset OpenAI's `strict` mode accepts.

    Strict mode requires every property listed in `required` and every object to set
    `additionalProperties: false`. Pydantic omits fields that have defaults from `required`
    (`Keyword.kind` is one), which strict mode rejects.

    Forcing them required only affects what the *model* must emit. Loading a cached
    `*.requirements.json` still goes through Pydantic, where the default applies as before,
    so extractions written before a field existed keep working.

    Only used when `config.LLM_STRUCTURED_MODE == "schema"`; the default path puts the
    plain schema in the prompt instead.
    """
    if not isinstance(schema, dict):
        return schema

    out: dict[str, Any] = dict(schema)

    for key in ("$defs", "properties"):
        if isinstance(out.get(key), dict):
            out[key] = {k: _strictify(v) for k, v in out[key].items()}
    if isinstance(out.get("items"), dict):
        out["items"] = _strictify(out["items"])
    for key in ("anyOf", "oneOf", "allOf"):
        if isinstance(out.get(key), list):
            out[key] = [_strictify(s) for s in out[key]]

    if out.get("type") == "object" and isinstance(out.get("properties"), dict):
        out["additionalProperties"] = False
        out["required"] = list(out["properties"])

    return out


def _response_format_ladder(  # noqa: UP047 - shares module-level `T` with 3 sibling functions
    structured_mode: str, output_format: type[T], schema: dict[str, Any]
) -> list[dict[str, Any] | None]:
    """Ordered `response_format` values to try on a 400/422, most-constrained first.

    A rejection walks down this list instead of jumping straight to no constraint at all.
    That distinction matters once `schema` mode is a real default (Gemini): every output
    model in this project is nested (`$defs` + `$ref`), where OpenAI-compat shims commonly
    have gaps, and dropping straight to nothing on a schema rejection would land *below*
    the "prompt" default it started from. "prompt" mode's ladder is `[json_object, None]`,
    which is exactly the one-step drop this replaces — unchanged behaviour by construction.
    """
    json_object = {"type": "json_object"}
    if structured_mode == "schema":
        json_schema = {
            "type": "json_schema",
            "json_schema": {
                "name": output_format.__name__,
                "strict": True,
                "schema": _strictify(schema),
            },
        }
        return [json_schema, json_object, None]
    return [json_object, None]


#: Working `max_tokens` ceiling discovered by escalation, keyed `(base_url, model)` rather
#: than by pipeline stage — verbosity is a property of the model, and several stages
#: (score, rewrite's several sub-calls, expand) can share one within a single run. A
#: rewrite-heavy run makes up to five calls; without this, a verbose model pays a full
#: truncated generation to rediscover the same working ceiling on every one of them.
#:
#: Module-global and never cleared in production — the project requires a single process,
#: and this is strictly a *measurement* of the model, not per-run configuration, so
#: concurrent jobs may share it safely (a race only re-learns the same ceiling).
#: Tests MUST clear this between cases or a call-count assertion becomes flaky for reasons
#: that have nothing to do with the test — see the `client` fixture in tests/infra/test_llm.py.
_LEARNED_CEILING: dict[tuple[str, str], int] = {}
#: `(base_url, model)` pairs that rejected `reasoning_effort` (e.g. OpenAI's non-reasoning
#: models): later requests leave it out instead of paying for the rejection again.
_NO_REASONING_EFFORT: set[tuple[str, str]] = set()
_sleep = time.sleep
_async_sleep = asyncio.sleep
_RETRYABLE_STATUSES = {429, 500, 502, 503, 504}
_RETRY_BACKOFF = (2.0, 5.0, 10.0)


def _retry_delay(response: httpx.Response, retry: int) -> float:
    header = response.headers.get("Retry-After")
    if header is not None:
        try:
            seconds = float(header)
            if math.isfinite(seconds) and seconds >= 0:
                return min(seconds, 15.0)
        except ValueError:
            pass
    if response.status_code == 429:
        # Gemini says how long in the body ("retryDelay": "37s"); the caller still
        # returns instead when the wait does not fit what is left of its budget.
        body = model_queue.parse_rate_limit(response.text).retry_after
        if body is not None:
            return min(body, 60.0)
    return _RETRY_BACKOFF[retry]


# --------------------------------------------------------------------------------------
# OpenAI-compatible adapter
# --------------------------------------------------------------------------------------


class _Response:
    """Mirrors the fields `jd.py` and `rewrite.py` read off an Anthropic response."""

    def __init__(self, parsed: BaseModel | None, stop_reason: str | None):
        self.parsed_output = parsed
        self.stop_reason = stop_reason


class _Messages:
    def __init__(self, client: _OpenAICompatClient):
        self._client = client

    def parse(
        self,
        *,
        model: str,
        max_tokens: int,
        system: str,
        messages: list[dict[str, str]],
        output_format: type[T],
        output_config: dict[str, Any] | None = None,
        **_ignored: Any,
    ) -> _Response:
        """Translate an Anthropic-shaped request into `/chat/completions`.

        `output_config`'s effort becomes `reasoning_effort` only for a client built with
        `send_effort` (official OpenAI and Gemini, `config.forwards_effort`); every other
        server drops it, since their reasoning controls go by incompatible names.
        """
        return self._client.request(
            model=model,
            max_tokens=max_tokens,
            system=system,
            user="\n\n".join(str(m.get("content", "")) for m in messages),
            output_format=output_format,
            effort=_sent_effort(self._client, output_config),
        )


def _completion_payload(
    base_url: str, model: str, ceiling: int, messages: list[dict[str, Any]],
    effort: str | None = None,
) -> dict[str, Any]:
    """Official OpenAI (and Azure OpenAI) support reasoning models; compatible servers
    retain their shape."""
    payload: dict[str, Any] = {"model": model, "messages": messages}
    if config.openai_request_shape(base_url):
        payload["max_completion_tokens"] = ceiling
        # Omit optional sampling controls, which some reasoning models reject.
    else:
        payload["max_tokens"] = ceiling
        if not vertex_catalog.ignores_sampling(model):
            payload["temperature"] = 0
    if effort and (base_url, model) not in _NO_REASONING_EFFORT:
        payload["reasoning_effort"] = effort
    return payload


def _sent_effort(client: Any, output_config: dict[str, Any] | None) -> str | None:
    if not getattr(client, "send_effort", False):
        return None
    return (output_config or {}).get("effort")


def _rejected_effort(base_url: str, payload: dict[str, Any], response: httpx.Response) -> bool:
    """A 400/422 about `reasoning_effort`: remember the model and resend without it."""
    if "reasoning_effort" not in payload or response.status_code not in (400, 422):
        return False
    if "reasoning" not in response.text.lower():
        return False
    _NO_REASONING_EFFORT.add((base_url, payload["model"]))
    telemetry.retry_reason("effort_fallback")
    return True


def _anthropic_connection(backend: config.Backend, key: str) -> dict[str, Any]:
    """Custom auth never inherits unrelated Anthropic environment credentials."""
    options: dict[str, Any] = {"api_key": key}
    if backend.base_url:
        options["base_url"] = backend.base_url
    if backend.origin == "custom":
        import anthropic

        options.update(
            api_key=key or "unused", auth_token=None,
            default_headers={
                "Authorization": anthropic.omit,
                **({"x-api-key": anthropic.omit} if not key else {}),
            },
        )
    return options


class _OpenAICompatClient:
    """Minimal `/chat/completions` client that gets JSON out of unconstrained models."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        timeout: float,
        structured_mode: str,
        max_token_cap: int = 0,
        origin: str = "",
        send_effort: bool = False,
        meter: ai_access.Meter | None = None,
        headers: dict[str, str] | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.origin = origin
        self.send_effort = send_effort
        self.api_key = api_key
        #: Sent with every request (a home server's sign-in).
        self.headers = headers or {}
        #: Set for the key a server's owner pays for: no request goes out without it.
        self.meter = meter
        self.timeout = timeout
        self.structured_mode = structured_mode
        #: 0 disables escalation entirely — a truncated response fails exactly as it did
        #: before this feature existed. `client_for` always supplies the real per-stage
        #: cap; direct construction (every existing test) gets that safe default unless it
        #: opts in.
        self.max_token_cap = max_token_cap
        self.messages = _Messages(self)

    # -- transport ---------------------------------------------------------------------

    def _post(self, payload: dict[str, Any]) -> httpx.Response:
        headers = {"Content-Type": "application/json", **self.headers}
        # Ollama authenticates through the daemon, and some local servers reject a bearer
        # header outright, so send one only when there is a key.
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        # `timeout` bounds the whole call, retries and backoff included: an Apply fill
        # shortens it to what is left of its budget, and a 503 storm must not overrun it.
        spent = 0.0
        queue = _queue(self)
        for retry in range(len(_RETRY_BACKOFF) + 1):
            if wait := queue.exhausted_for(self.base_url):
                raise _exhausted_error(self.base_url, wait)
            attempt_started = time.monotonic()
            try:
                with _hold(self.meter, payload) as held, \
                        telemetry.request(self.origin, payload["model"], retry) as measured, \
                        queue.slot(self.base_url, self.origin):
                    measured.admitted()
                    held.sent()
                    response = httpx.post(
                        f"{self.base_url}/chat/completions",
                        headers=headers,
                        json=payload,
                        timeout=max(1.0, self.timeout - spent),
                    )
                    held.answered(response)
                    measured.response(response)
                    queue.rate_limited(self.base_url, response)
            except httpx.RequestError as exc:
                if config.is_ollama_cloud(self.base_url):
                    raise LLMError("Could not reach Ollama Cloud. Check your internet connection.") from exc
                # base_url is whatever the profile/override resolved — do not assume Ollama.
                # :11434 → Ollama, :1234 → LM Studio; from Docker both use host.docker.internal.
                raise LLMError(
                    f"Could not reach {self.base_url}: {exc}. Check that server is running "
                    f"and reachable from this process (local: localhost; Docker: "
                    f"host.docker.internal). A :11434 URL is Ollama; :1234 is LM Studio. "
                    f"Profile 'lmstudio' uses LM Studio for all stages unless Rewrite/Expand "
                    f"model overrides (or profile hybrid/ollama) point elsewhere."
                ) from exc
            spent += time.monotonic() - attempt_started
            if response.status_code not in _RETRYABLE_STATUSES or retry == len(_RETRY_BACKOFF):
                return response
            if queue.exhausted_for(self.base_url):
                return response
            delay = _retry_delay(response, retry)
            # A retry needs the backoff plus at least a second to answer in.
            if delay + 1.0 >= self.timeout - spent:
                return response
            _sleep(delay)
            spent += delay
        return response

    def _check_status(self, response: httpx.Response, model: str) -> None:
        if response.status_code < 400:
            return
        if self.origin == "vertex_ai":
            from .vertex_llm import check_status

            check_status(response, model)
            return
        if self.origin == "home_server":
            from .home_server_llm import check_status

            check_status(response)
        if self.meter is not None:  # the answer may name the owner's project
            raise LLMError(
                f"The server's AI key got HTTP {response.status_code} for {model!r}. Try again "
                "later, or ask whoever runs the server.",
                status=response.status_code,
            )
        if config.is_ollama_cloud(self.base_url):
            if response.status_code in (401, 403):
                raise LLMError("Check your Ollama Cloud API key in Settings.", status=response.status_code)
            if response.status_code == 404:
                raise LLMError(f"Ollama Cloud could not find {model!r}. Choose another model in Settings.")
        detail = response.text[:400]
        if response.status_code == 404:
            # By far the most common first error: the tag is not available to this
            # account, or was never pulled.
            raise LLMError(
                f"{self.base_url} has no model {model!r}. Pull it with "
                f"`ollama pull {model}`, or run `ollama signin` if it is a :cloud tag."
            )
        raise LLMError(
            f"{self.base_url} returned HTTP {response.status_code} for {model!r}: {detail}",
            status=response.status_code,
        )

    @staticmethod
    def _read(response: httpx.Response, model: str) -> tuple[str, str | None]:
        try:
            choice = response.json()["choices"][0]
        except (KeyError, IndexError, ValueError) as exc:
            raise LLMError(
                f"Unreadable response from {model!r}: {response.text[:400]}"
            ) from exc
        # Reasoning models put their trace in `message.reasoning`; `content` is the answer.
        return choice["message"].get("content") or "", choice.get("finish_reason")

    # -- request -----------------------------------------------------------------------

    def request(
        self,
        *,
        model: str,
        max_tokens: int,
        system: str,
        user: str,
        output_format: type[T],
        effort: str | None = None,
    ) -> _Response:
        schema = output_format.model_json_schema()
        messages = [
            {
                "role": "system",
                "content": system
                + "\n\n"
                + _JSON_INSTRUCTION.format(schema=json.dumps(schema, ensure_ascii=False)),
            },
            {"role": "user", "content": user},
        ]
        ladder = _response_format_ladder(self.structured_mode, output_format, schema)

        # `max_token_cap` of 0 (the direct-construction default) means "no escalation":
        # cap collapses to the starting request, so `ceiling` below can never rise past it.
        cap = max(max_tokens, self.max_token_cap) if self.max_token_cap else max_tokens
        learned = _LEARNED_CEILING.get((self.base_url, model), 0)
        ceiling = min(max(max_tokens, learned), cap)
        escalations = 0

        rung = 0
        while True:
            payload = _completion_payload(self.base_url, model, ceiling, messages, effort)
            response_format = ladder[rung]
            if response_format is not None:
                payload["response_format"] = response_format

            response = self._post(payload)
            if _rejected_effort(self.base_url, payload, response):
                continue

            # Some endpoints reject `response_format` in any form. Walk the ladder toward
            # less structure rather than jumping straight to none.
            #
            # Only on a *parameter* rejection. A 404 means the model does not exist and a
            # 401 means the sign-in lapsed; retrying either just spends another round trip
            # against a metered quota to be told the same thing.
            if response.status_code in (400, 422) and rung < len(ladder) - 1:
                telemetry.retry_reason("structured_fallback")
                rung += 1
                continue

            self._check_status(response, model)
            content, finish = self._read(response, model)

            try:
                parsed = output_format.model_validate_json(_extract_json_object(content))
                if ceiling > max_tokens:
                    _LEARNED_CEILING[(self.base_url, model)] = ceiling
                return _Response(parsed, finish)
            except ValidationError as first_error:
                if finish != "length":
                    return self._repair(payload, content, first_error, model, output_format)

                # Truncated. Escalating only fires on what would otherwise be a hard
                # failure right here, so a run that already succeeds never pays for this —
                # it issues the same requests at the same ceiling it always did.
                if ceiling < cap and escalations < config.MAX_TOKEN_ESCALATIONS:
                    telemetry.retry_reason("token_escalation")
                    ceiling = min(ceiling * 2, cap)
                    escalations += 1
                    continue

                if escalations:
                    raise LLMError(
                        f"{model!r} hit the {ceiling}-token ceiling after escalating "
                        f"from {max_tokens} (cap {cap}) before finishing its JSON. "
                        f"Reasoning tokens count against this budget — set "
                        f"LLM_MAX_TOKENS to raise the cap, or lower the stage's effort."
                    ) from first_error
                raise LLMError(
                    f"{model!r} hit the {ceiling}-token ceiling (cap {cap}) before "
                    f"finishing its JSON. Reasoning tokens count against this budget — "
                    f"set LLM_MAX_TOKENS to raise the cap, or lower the stage's effort."
                ) from first_error

    def _repair(
        self,
        payload: dict[str, Any],
        content: str,
        error: ValidationError,
        model: str,
        output_format: type[T],
    ) -> _Response:
        """One corrective round trip, showing the model its own output and the error.

        One only. A model that cannot produce the schema twice will not on the third go,
        and against a quota-limited free tier each attempt has a real cost.
        """
        retry = dict(payload)
        retry["messages"] = [
            *payload["messages"],
            {"role": "assistant", "content": content},
            {
                "role": "user",
                "content": (
                    "That did not match the required JSON schema:\n"
                    f"{str(error)[:600]}\n\n"
                    "Return ONLY a corrected JSON object. No prose, no markdown fences."
                ),
            },
        ]

        telemetry.retry_reason("json_repair")
        response = self._post(retry)
        self._check_status(response, model)
        repaired, finish = self._read(response, model)

        try:
            parsed = output_format.model_validate_json(_extract_json_object(repaired))
        except ValidationError as exc:
            raise LLMError(
                f"{model!r} did not return JSON matching {output_format.__name__} after a "
                f"repair attempt. This backend may not follow schemas reliably enough for "
                f"this stage — try --model hybrid or --model claude.\n"
                f"Last response: {repaired[:400]}"
            ) from exc

        return _Response(parsed, finish)


def _queue(client: _OpenAICompatClient | _AsyncOpenAICompatClient) -> Any:
    return model_queue.queue if client.meter is None else model_queue.owner_key_queue


def _hold(meter: ai_access.Meter | None, payload: dict[str, Any]) -> ai_access.Hold:
    """Set money aside for one request on the owner's key; any other key needs none."""
    if meter is None:
        return ai_access.Hold()
    try:
        return meter.hold(payload)
    except (spending.LimitReached, permissions.NotAllowed) as exc:
        raise LLMError(str(exc)) from exc


async def _async_hold(
    meter: ai_access.Meter | None, payload: dict[str, Any], deadline: float
) -> ai_access.Hold:
    if meter is None:
        return ai_access.Hold()
    try:
        return await meter.async_hold(payload, deadline)
    except (spending.LimitReached, permissions.NotAllowed) as exc:
        raise LLMError(str(exc)) from exc


# --------------------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------------------


def _backend_for(purpose: str) -> config.Backend:
    """The stage's backend, if this person may use it."""
    backend = config.backend_for(purpose)
    if problem := ai_access.refusal(backend):
        raise LLMError(problem)
    return backend


def _key(backend: config.Backend, purpose: str) -> tuple[str, ai_access.Meter | None]:
    """The key to send, with the meter that goes with one a server's owner pays for."""
    if backend.credential_ref == ai_access.GRANTED:
        return ai_access.owner_key(backend), ai_access.Meter()
    return config.api_key_for(purpose), None


def anthropic_client(backend: config.Backend, purpose: str) -> Any:
    import anthropic

    return anthropic.Anthropic(
        **_anthropic_connection(backend, config.api_key_for(purpose)),
        http_client=httpx2.Client(transport=model_queue.ScheduledTransport()),
    )


def openai_client(backend: config.Backend, purpose: str) -> _OpenAICompatClient:
    """The client for a server that speaks `/chat/completions`, with its key and meter."""
    key, meter = _key(backend, purpose)
    if backend.credential_ref == "OPENAI_API_KEY" and not key:
        raise LLMError("OpenAI needs an API key. Add it in AI model settings.")
    if not backend.base_url:
        raise LLMError(
            f"Provider 'openai' for {purpose!r} needs a base URL. Use "
            f"'openai:model@https://host/v1', 'ollama:model' (defaults to "
            f"{config.OLLAMA_BASE_URL}), 'lmstudio:model' (defaults to "
            f"{config.LMSTUDIO_BASE_URL}), or 'gemini:model' (defaults to "
            f"{config.GEMINI_BASE_URL})."
        )
    if config.requires_key(backend.origin, backend.base_url) and not key:
        env_names = " or ".join(config.api_key_env_for(backend.origin, backend.base_url))
        raise LLMError(
            f"No API key found for the {backend.origin!r} provider ({purpose!r} "
            f"stage). Set {env_names} in .env."
        )
    return _OpenAICompatClient(
        base_url=backend.base_url,
        origin=backend.origin,
        api_key=key,
        meter=meter,
        timeout=config.LLM_TIMEOUT,
        structured_mode=config.structured_mode_for(purpose),
        max_token_cap=config.max_token_cap_for(purpose),
        send_effort=config.forwards_effort(backend),
    )


def client_for(purpose: str) -> Any:
    """Return a client for one pipeline stage: extract, score, rewrite, expand, or facets.

    Per-stage routing is the point. Extraction, scoring, and facets are structured-
    judgement tasks that survive a cheaper model; rewriting carries the fabrication risk
    and the length constraints, and is where model quality actually shows. Pointing the
    cheap stages at a free endpoint and leaving rewriting on Claude is what
    `--model hybrid` does. Expansion follows the profile (Ollama under `hybrid`) and is
    advisory paste text.
    """
    if fake_llm.enabled():  # e2e tests only; see fake_llm.py
        return fake_llm.FakeClient(purpose)
    backend = _backend_for(purpose)

    if backend.origin == "home_server":
        from . import home_server_llm

        return llm_telemetry.wrap(
            home_server_llm.client(backend, purpose), purpose, backend.origin,
        )
    if backend.provider == "vertex_ai":
        from .vertex_llm import VertexClient

        return llm_telemetry.wrap(VertexClient(backend, purpose), purpose, backend.origin)
    if backend.provider == "anthropic":
        return llm_telemetry.wrap(anthropic_client(backend, purpose), purpose, backend.origin)
    if backend.provider == "openai":
        return llm_telemetry.wrap(openai_client(backend, purpose), purpose, backend.origin)

    raise LLMError(
        f"Unknown provider {backend.provider!r} for {purpose!r}. "
        f"Supported: {', '.join(config.PROVIDERS)}."
    )


class _AsyncMessages:
    def __init__(self, client: _AsyncOpenAICompatClient):
        self._client = client

    async def parse(
        self, *, model: str, max_tokens: int, system: str,
        messages: list[dict[str, str]], output_format: type[T],
        deadline: float | None = None, output_config: dict[str, Any] | None = None,
        **_ignored: Any,
    ) -> _Response:
        return await self._client.request(
            model=model, max_tokens=max_tokens, system=system,
            user="\n\n".join(str(m.get("content", "")) for m in messages),
            output_format=output_format, deadline=deadline,
            effort=_sent_effort(self._client, output_config),
        )


class _AsyncOpenAICompatClient:
    """Async Apply transport with a single absolute deadline across all retries."""

    def __init__(
        self, *, base_url: str, api_key: str, structured_mode: str,
        max_token_cap: int = 0, timeout: float = 60,
        origin: str = "", send_effort: bool = False,
        meter: ai_access.Meter | None = None, headers: dict[str, str] | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.origin = origin
        self.send_effort = send_effort
        self.api_key = api_key
        self.meter = meter
        self.headers = headers or {}
        self.structured_mode = structured_mode
        self.max_token_cap = max_token_cap
        self.timeout = timeout
        self.messages = _AsyncMessages(self)
        self._http: httpx.AsyncClient | None = None

    async def __aenter__(self) -> _AsyncOpenAICompatClient:
        self._http = httpx.AsyncClient()
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def _post(self, payload: dict[str, Any], deadline: float) -> httpx.Response:
        headers = {"Content-Type": "application/json", **self.headers}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if self._http is None:
            raise RuntimeError("Async model client must be used as a context manager")
        slept = 0.0
        queue = _queue(self)
        for retry in range(len(_RETRY_BACKOFF) + 1):
            if wait := queue.exhausted_for(self.base_url):
                raise _exhausted_error(self.base_url, wait)
            held = await _async_hold(self.meter, payload, deadline)
            remaining = deadline - time.monotonic()
            try:
                with held, telemetry.request(self.origin, payload["model"], retry) as measured:
                    if remaining <= 0:
                        raise TimeoutError("Apply model stage exceeded its deadline")
                    async with asyncio.timeout(remaining):
                        async with queue.async_slot(
                            self.base_url, self.origin, deadline=deadline,
                        ):
                            measured.admitted()
                            held.sent()
                            remaining = deadline - time.monotonic()
                            response = await self._http.post(
                                f"{self.base_url}/chat/completions", headers=headers,
                                json=payload, timeout=min(self.timeout, remaining),
                            )
                            held.answered(response)
                            measured.response(response)
                            queue.rate_limited(self.base_url, response)
            except httpx.RequestError as exc:
                raise LLMError(f"Could not reach {self.base_url}: {exc}") from exc
            if response.status_code not in _RETRYABLE_STATUSES or retry == len(_RETRY_BACKOFF):
                return response
            if queue.exhausted_for(self.base_url):
                return response
            delay = _retry_delay(response, retry)
            if delay >= min(self.timeout - slept, deadline - time.monotonic()):
                return response
            await _async_sleep(delay)
            slept += delay
        return response

    async def request(
        self, *, model: str, max_tokens: int, system: str, user: str,
        output_format: type[T], deadline: float | None = None, effort: str | None = None,
    ) -> _Response:
        stage_deadline = min(
            deadline if deadline is not None else float("inf"), time.monotonic() + 60,
        )
        schema = output_format.model_json_schema()
        messages = [
            {"role": "system", "content": system + "\n\n" + _JSON_INSTRUCTION.format(
                schema=json.dumps(schema, ensure_ascii=False),
            )},
            {"role": "user", "content": user},
        ]
        ladder = _response_format_ladder(self.structured_mode, output_format, schema)
        cap = max(max_tokens, self.max_token_cap) if self.max_token_cap else max_tokens
        ceiling = min(max(max_tokens, _LEARNED_CEILING.get((self.base_url, model), 0)), cap)
        rung = 0
        escalations = 0
        while True:
            payload = _completion_payload(self.base_url, model, ceiling, messages, effort)
            if ladder[rung] is not None:
                payload["response_format"] = ladder[rung]
            response = await self._post(payload, stage_deadline)
            if _rejected_effort(self.base_url, payload, response):
                continue
            if response.status_code in (400, 422) and rung < len(ladder) - 1:
                telemetry.retry_reason("structured_fallback")
                rung += 1
                continue
            _OpenAICompatClient._check_status(self, response, model)
            content, finish = _OpenAICompatClient._read(response, model)
            try:
                parsed = output_format.model_validate_json(_extract_json_object(content))
                if ceiling > max_tokens:
                    _LEARNED_CEILING[(self.base_url, model)] = ceiling
                return _Response(parsed, finish)
            except ValidationError as error:
                if (finish == "length" and ceiling < cap
                        and escalations < config.MAX_TOKEN_ESCALATIONS):
                    telemetry.retry_reason("token_escalation")
                    ceiling = min(ceiling * 2, cap)
                    escalations += 1
                    continue
                if finish == "length":
                    raise LLMError(
                        f"{model!r} hit its {ceiling}-token ceiling before finishing JSON"
                    ) from error
                repair = dict(payload)
                repair["messages"] = [
                    *messages,
                    {"role": "assistant", "content": content},
                    {"role": "user", "content": (
                        "That did not match the required JSON schema:\n"
                        f"{str(error)[:600]}\n\nReturn ONLY a corrected JSON object."
                    )},
                ]
                telemetry.retry_reason("json_repair")
                repaired_response = await self._post(repair, stage_deadline)
                _OpenAICompatClient._check_status(self, repaired_response, model)
                repaired, repaired_finish = _OpenAICompatClient._read(repaired_response, model)
                try:
                    parsed = output_format.model_validate_json(_extract_json_object(repaired))
                except ValidationError as exc:
                    raise LLMError(
                        f"{model!r} did not return valid {output_format.__name__} JSON"
                    ) from exc
                return _Response(parsed, repaired_finish)


def async_client_for(purpose: str) -> Any:
    """Return an async client for bounded Apply model work; sync Tailor is unchanged."""
    if fake_llm.enabled():  # e2e tests only; see fake_llm.py
        return fake_llm.AsyncFakeClient(purpose)
    backend = _backend_for(purpose)
    if backend.origin == "home_server":
        from . import home_server_llm

        return llm_telemetry.wrap(
            home_server_llm.async_client(backend, purpose), purpose, backend.origin,
            asynchronous=True,
        )
    if backend.provider == "vertex_ai":
        from .vertex_llm import AsyncVertexClient

        return llm_telemetry.wrap(
            AsyncVertexClient(backend, purpose), purpose, backend.origin, asynchronous=True,
        )
    if backend.provider == "anthropic":
        import anthropic

        return llm_telemetry.wrap(anthropic.AsyncAnthropic(
            **_anthropic_connection(backend, config.api_key_for(purpose)),
            max_retries=0,
            timeout=min(config.LLM_TIMEOUT, 60),
            http_client=httpx2.AsyncClient(transport=model_queue.AsyncScheduledTransport()),
        ), purpose, backend.origin, asynchronous=True)
    if backend.provider == "openai":
        key, meter = _key(backend, purpose)
        if backend.credential_ref == "OPENAI_API_KEY" and not key:
            raise LLMError("OpenAI needs an API key. Add it in AI model settings.")
        if not backend.base_url:
            raise LLMError(f"Provider {backend.origin!r} needs a base URL")
        if config.requires_key(backend.origin, backend.base_url) and not key:
            env_names = " or ".join(config.api_key_env_for(backend.origin, backend.base_url))
            raise LLMError(f"No API key found for {backend.origin!r}. Set {env_names}.")
        return llm_telemetry.wrap(_AsyncOpenAICompatClient(
            base_url=backend.base_url, api_key=key, meter=meter,
            origin=backend.origin,
            structured_mode=config.structured_mode_for(purpose),
            max_token_cap=config.max_token_cap_for(purpose),
            timeout=min(config.LLM_TIMEOUT, 60),
            send_effort=config.forwards_effort(backend),
        ), purpose, backend.origin, asynchronous=True)
    raise LLMError(f"Unknown provider {backend.provider!r} for {purpose!r}")
