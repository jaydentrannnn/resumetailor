"""Offline SDK metadata, model-ID normalization and explicit Vertex endpoints."""

from __future__ import annotations

import importlib.metadata
import importlib.util
import logging
import os
import re
import sys
import threading
from contextlib import contextmanager
from functools import lru_cache

# Managed text models from the owner's Model Garden list, checked 2026-10-13.
# IDs: Google's model pages and models/maas/zaiorg; self-deployed, image,
# robotics, computer-use-only and embedding models need different integrations.
MODELS = (
    ("gemini-4-argon", "Gemini 4 Argon", "Google"),
    ("gemini-3.8-flash", "Gemini 3.8 Flash", "Google"),
    ("gemini-3.7-flash", "Gemini 3.7 Flash", "Google"),
    ("gemini-3.5-flash-lite", "Gemini 3.5 Flash Lite", "Google"),
    ("gemini-3.6-flash", "Gemini 3.6 Flash", "Google"),
    ("gemini-3.5-flash", "Gemini 3.5 Flash", "Google"),
    ("gemini-3.1-flash-lite", "Gemini 3.1 Flash Lite", "Google"),
    ("gemini-3.1-pro-preview", "Gemini 3.1 Pro Preview", "Google"),
    ("gemini-3-flash-preview", "Gemini 3 Flash Preview", "Google"),
    ("gemini-3-pro-preview", "Gemini 3 Pro Preview", "Google"),
    ("gemini-2.5-flash-lite", "Gemini 2.5 Flash-Lite", "Google"),
    ("gemini-2.5-pro", "Gemini 2.5 Pro", "Google"),
    ("gemini-2.5-flash", "Gemini 2.5 Flash", "Google"),
    ("claude-haiku-5-5", "Claude Haiku 5.5", "Anthropic"),
    ("claude-sonnet-5-5", "Claude Sonnet 5.5", "Anthropic"),
    ("claude-opus-5-5", "Claude Opus 5.5", "Anthropic"),
    ("claude-fable-5-1", "Claude Fable 5.1", "Anthropic"),
    ("claude-opus-5", "Claude Opus 5", "Anthropic"),
    ("claude-sonnet-5", "Claude Sonnet 5", "Anthropic"),
    ("claude-fable-5", "Claude Fable 5", "Anthropic"),
    ("claude-opus-4-8", "Claude Opus 4.8", "Anthropic"),
    ("zai-org/glm-5.2-maas", "GLM 5.2 API Service", "Zai-org"),
)

# Google model pages, checked 2026-10-13. These models are newer than the
# pinned SDK's region catalog; absent metadata must not suggest every region.
# https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/partner-models/claude/haiku-5-5
# https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/partner-models/claude/sonnet-5-5
_LOCATION_OVERRIDES = {
    "claude-haiku-5-5": ("global", "us", "eu"),
    "claude-sonnet-5-5": ("global", "us", "eu"),
}


def normalize_model(model: str) -> str:
    return model.strip().removeprefix("vertex_ai/")


def endpoint(project: str, location: str) -> str:
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,61}[a-z0-9]", project):
        raise ValueError("Enter a Google Cloud project ID, not its display name.")
    if not re.fullmatch(r"global|us|eu|[a-z]+-[a-z]+[0-9]+", location):
        raise ValueError("Choose a Vertex location, such as global or us-central1.")
    host = f"aiplatform.{location}.rep.googleapis.com" if location in {"us", "eu"} else (
        "aiplatform.googleapis.com"
        if location == "global"
        else f"{location}-aiplatform.googleapis.com"
    )
    return f"https://{host}/v1/projects/{project}/locations/{location}"


class NotAdded(RuntimeError):
    """The Google libraries are a download of their own (`components.vertex`)."""

    def __init__(self) -> None:
        super().__init__("Add Google Cloud support first, in Settings > AI model.")


def added() -> bool:
    return "litellm" in sys.modules or importlib.util.find_spec("litellm") is not None


def require() -> None:
    """Raise `NotAdded` unless the libraries are on this computer."""
    if not added():
        raise NotAdded


def sdk_version() -> str:
    require()
    return importlib.metadata.version("litellm")


_SDK_LOCK = threading.Lock()


def sdk():
    require()
    # One thread imports LiteLLM at a time: a fill's answer and the cover letter written
    # beside it imported it at once and deadlocked in its circular imports (2026-10-30).
    # Python then drops the half-imported package, and LiteLLM's log filter, already on
    # the root logger, failed on every later record, taking the server's event loop down.
    with _SDK_LOCK:
        return _load_sdk()


@contextmanager
def _filters_on_own_loggers_only():
    """Keep LiteLLM's log filters off other libraries' loggers while it imports.

    LiteLLM attaches redaction filters to asyncio, httpx and uvicorn's loggers part-way
    through its import. A record logged on another thread in that window ran a filter
    that imports LiteLLM internals, so the event loop waited on the import lock; when
    the import failed, Python dropped the half-imported package and every later record
    on those loggers raised KeyError: 'litellm', so the server stopped answering
    (2026-12-03). Filters on LiteLLM's own loggers and handlers stay.
    """
    original = logging.Filterer.addFilter

    def add_filter(self, record_filter):
        foreign = isinstance(self, logging.Logger) and not self.name.lower().startswith("litellm")
        if foreign and type(record_filter).__module__.startswith("litellm"):
            return
        original(self, record_filter)

    logging.Filterer.addFilter = add_filter
    try:
        yield
    finally:
        logging.Filterer.addFilter = original


@lru_cache(maxsize=1)
def _load_sdk():
    # Importing LiteLLM must not download metadata or enable third-party logging.
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    with _filters_on_own_loggers_only():
        import litellm

    litellm.suppress_debug_info = True
    litellm.set_verbose = False
    litellm.turn_off_message_logging = True
    return litellm


def clear_credentials() -> None:
    """Forget the pinned SDK's Vertex credential caches without importing it."""
    module = sys.modules.get("litellm.main")
    if module is None:
        return
    for handler in vars(module).values():
        cache = getattr(handler, "_credentials_project_mapping", None)
        lock = getattr(handler, "_sync_refresh_lock", None)
        if not isinstance(cache, dict) or lock is None:
            continue
        with lock:
            cache.clear()
            handler.access_token = handler.refresh_token = handler._credentials = None
            for task in getattr(handler, "_background_refresh_tasks", {}).values():
                loop = task.get_loop()
                if not loop.is_closed():
                    loop.call_soon_threadsafe(task.cancel)


def suggestions() -> list[dict]:
    return [
        {
            "id": model,
            "name": name,
            "publisher": publisher,
            "reasoning": supports_effort(model),
            "locations": model_locations(model),
        }
        for model, name, publisher in MODELS
    ]


def model_locations(model: str) -> list[str]:
    model = normalize_model(model)
    if model in _LOCATION_OVERRIDES:
        return list(_LOCATION_OVERRIDES[model])
    return list(sdk().model_cost.get(f"vertex_ai/{model}", {}).get("supported_regions") or [])


#: Gemini Flash 3.6 and later (Flash-Lite included): Google documents temperature, top_p
#: and top_k as deprecated and ignored by the backend, to become errors in later models.
#: https://ai.google.dev/gemini-api/docs/latest-model, checked 2026-10-16.
_IGNORES_SAMPLING = re.compile(r"(?:^|/)gemini-(\d+)\.(\d+)-flash(?:-lite)?(?:$|-)")


def ignores_sampling(model: str) -> bool:
    """Whether `model` ignores sampling controls, so a request should not send them."""
    match = _IGNORES_SAMPLING.search(normalize_model(model).lower())
    return bool(match) and (int(match.group(1)), int(match.group(2))) >= (3, 6)


def supports_effort(model: str) -> bool:
    try:
        params = (
            sdk().get_supported_openai_params(model=f"vertex_ai/{normalize_model(model)}") or []
        )
        return "reasoning_effort" in params
    except Exception:  # noqa: BLE001 - unknown models are still usable without optional effort
        return False


def validate_location(model: str, location: str) -> None:
    regions = model_locations(model)
    if regions and location not in regions:
        # LiteLLM otherwise silently switches to its first catalog region.
        raise ValueError(
            f"This model does not support {location}. "
            f"Choose a supported location: {', '.join(regions)}."
        )
