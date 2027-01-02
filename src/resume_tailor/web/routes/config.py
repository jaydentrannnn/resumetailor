"""Config and settings routes."""

from __future__ import annotations

import logging
from contextlib import suppress
from dataclasses import replace

from fastapi import APIRouter
from pydantic import BaseModel

from resume_tailor import app_settings, config, workspace
from resume_tailor.content import bullet_tags, data, industries, onboarding, style
from resume_tailor.infra import appearance, model_queue
from resume_tailor.link import settings as link_settings
from resume_tailor.model_selection import migrated_models
from resume_tailor.pipeline import coverletter, expand, fit_types, rewrite_prompts
from resume_tailor.pipeline.events import ProgressEvent
from resume_tailor.web import skill_refresh, template_calibration
from resume_tailor.web import state as web_state
from resume_tailor.web.schemas import (
    ConfigResponse,
    JobSettings,
    ProgressEventOut,
    SettingsResponse,
    SettingsUpdateRequest,
    TargetFieldRequest,
    WorkspaceEntryOut,
)

router = APIRouter()
_log = logging.getLogger(__name__)


class ThemeUpdate(BaseModel):
    preference: appearance.ThemePreference


class AppearanceUpdate(BaseModel):
    """Partial update for accent and/or UI scale (theme preference uses PUT /api/theme).

    Omit a field to leave it unchanged; send ``accent: null`` to clear a custom color.
    """

    accent: str | None = None
    scale: float | None = None


@router.put("/api/theme")
def put_theme(body: ThemeUpdate) -> dict:
    appearance.save_theme(body.preference)
    return {"preference": body.preference}


@router.get("/api/appearance")
def get_appearance() -> dict:
    """Current theme preference, accent hex (or null), and UI scale."""
    return {
        "preference": appearance.load_theme(),
        "accent": appearance.load_accent(),
        "scale": appearance.load_scale(),
    }


@router.put("/api/appearance")
def put_appearance(body: AppearanceUpdate) -> dict:
    """Merge accent and/or scale into theme.json; apply zoom on the desktop shell."""
    from fastapi import HTTPException

    from resume_tailor.infra import desktop_shell

    kwargs: dict = {}
    if "accent" in body.model_fields_set:
        kwargs["accent"] = body.accent
    if "scale" in body.model_fields_set:
        kwargs["scale"] = body.scale
    try:
        appearance.save(**kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if body.scale is not None and desktop_shell.ENABLED:
        desktop_shell.set_zoom(body.scale)
    return get_appearance()


@router.get("/api/model-queue")
def get_model_queue() -> dict:
    return model_queue.queue.status()


@router.put("/api/model-queue")
def put_model_queue(body: model_queue.QueueSettings) -> dict:
    model_queue.queue.save_settings(body)
    return model_queue.queue.status()


def _event_out(event: ProgressEvent) -> ProgressEventOut:
    """Map an internal progress event onto the wire shape."""
    return ProgressEventOut(stage=event.stage, message=event.message, detail=event.detail)


def _config_response(*, consume_migrated: bool = True) -> ConfigResponse:
    """Build the `GET /api/config` payload; also reused by `activate_workspace`.

    `consume_migrated` clears `web_state.migrated_from_legacy` after reporting it once — the
    banner is a one-time notice, not a persistent status field. Both call sites want
    that (an activation response is exactly as good a place to surface it as a config
    fetch would have been).
    """
    contact_name: str | None = None
    tags: list[str] = []
    try:
        resume = data.load()
        contact_name = resume.contact.name
        # Autocomplete for a bullet's Extra skills: every skill the resume already shows.
        tags = bullet_tags.known_terms(resume, skill_refresh.cached_inference(resume))
    except (FileNotFoundError, ValueError):
        # A missing or malformed master resume still lets the UI load; the editor and
        # the run page will surface the real error when the user tries to use them.
        pass

    active_id = config.active_workspace_id()
    active_label: str | None = None
    if active_id is not None:
        with suppress(workspace.WorkspaceError):
            active_label = workspace.resolve(active_id).label

    migrated = web_state.migrated_from_legacy
    if consume_migrated:
        web_state.migrated_from_legacy = False

    soft_min, hard_max = rewrite_prompts.length_band(fit_types.default_bullet_char_budget())
    saved = workspace.load_settings()
    target_field = saved.get("target_field")
    snapshot = industries.capture(
        target_field, {stage: None for stage in ("rewrite", "expand", "cover")},
        workspace_id=active_id,
    )
    defaults = snapshot.default_styles if snapshot else {
        "rewrite": style.DEFAULT_REWRITE_STYLE, "expand": style.DEFAULT_EXPAND_STYLE,
        "cover": style.DEFAULT_COVER_STYLE,
    }
    with config.use_context(replace(config.default_context(), guidance=snapshot)):
        core_rules = {
            "rewrite": rewrite_prompts.locked_core_rules(), "expand": expand.locked_core_rules(),
            "cover": coverletter.locked_core_rules(),
        }

    return ConfigResponse(
        pages=config.DEFAULT_PAGE_TARGET,
        experience=config.MAX_EXPERIENCE_ENTRIES,
        projects=config.MAX_PROJECT_ENTRIES,
        model_profiles=sorted(config.MODEL_PROFILES),
        model_defaults={
            ("anthropic" if name == "claude" else name): config.parse_spec(specs["rewrite"])[1]
            for name, specs in config.MODEL_PROFILES.items() if name != "hybrid"
        },
        model_base_urls={
            ("anthropic" if name == "claude" else name):
                config._backends_for(name)["rewrite"].base_url or "https://api.anthropic.com"
            for name in config.MODEL_PROFILES if name != "hybrid"
        },
        ollama_model=config.OLLAMA_MODEL,
        ollama_base_url=config.OLLAMA_BASE_URL,
        ollama_profiles=sorted(
            p for p in config.MODEL_PROFILES if config.provider_stages(p, "ollama")
        ),
        gemini_model=config.GEMINI_MODEL,
        gemini_base_url=config.GEMINI_BASE_URL,
        gemini_profiles=sorted(
            p for p in config.MODEL_PROFILES if config.provider_stages(p, "gemini")
        ),
        # Direct env check, not `credential_gaps` — that takes a *profile* name, and an
        # origin word coinciding with one (as "gemini" does today) would be a coincidence
        # to depend on, not a guarantee.
        provider_keys={
            origin: any(config.credential(name) for name in config.api_key_env_for(origin))
            for origin in config.PROVIDERS_REQUIRING_KEY
        },
        effort_options=["low", "medium", "high"],
        recommended_effort={
            step: {
                key: config.default_effort(purposes[0], "custom" if key == "other" else key)
                for key in ("anthropic", "openai", "gemini", "other")
            }
            for step, purposes in config.EFFORT_STEPS.items()
        },
        pdf_backend=config.PDF_BACKEND,
        calibration_source=config.CALIBRATION_SOURCE,
        calibration_rejection=config.CALIBRATION_REJECTION,
        chars_per_line=config.CHARS_PER_LINE,
        lines_per_page=config.LINES_PER_PAGE,
        bullet_char_soft_min=soft_min,
        bullet_char_max=hard_max,
        tag_vocabulary=tags,
        contact_name=contact_name,
        fill_target=config.UNDERFLOW_THRESHOLD,
        experience_bullet_share=config.EXPERIENCE_BULLET_SHARE,
        max_bullets_per_entry=config.MAX_BULLETS_PER_ENTRY,
        rewrite_style_default=defaults["rewrite"].strip(),
        expand_style_default=defaults["expand"].strip(),
        cover_style_default=defaults["cover"].strip(),
        rewrite_core_rules=core_rules["rewrite"],
        expand_core_rules=core_rules["expand"],
        cover_core_rules=core_rules["cover"],
        target_field=target_field,
        target_field_summary=snapshot.summary if snapshot else "Existing profile guidance.",
        target_fields=[
            {key: item[key] for key in ("id", "label", "summary")}
            for item in industries.catalog().values()
        ],
        active_workspace_id=active_id,
        active_workspace_label=active_label,
        migrated_from_legacy=migrated,
        desktop=web_state.desktop,
        server=config.is_server(),
        home_server=home_server.url if (home_server := link_settings.active()) else "",
    )


def _workspace_entry_out(entry: workspace.WorkspaceEntry) -> WorkspaceEntryOut:
    """Map a core `WorkspaceEntry` dataclass onto its wire shape."""
    return WorkspaceEntryOut(
        id=entry.id,
        label=entry.label,
        created_at=entry.created_at,
        is_active=entry.is_active,
        has_master_resume=entry.has_master_resume,
        has_template=entry.has_template,
    )


@router.get("/api/config", response_model=ConfigResponse)
def get_config() -> ConfigResponse:
    """Defaults and vocabulary the UI needs before a run starts."""
    return _config_response()


def _seed_include_gpa_if_missing(defaults: dict, settings: JobSettings) -> None:
    """A settings.json predating `include` has no saved opinion on GPA visibility.

    Pydantic fills the missing key with `IncludeOptions()`'s default (`gpa=True`)
    regardless of what the resume's `Education.show_gpa` actually says — for a profile
    that had deliberately hidden its GPA, that would silently reveal it on the very
    next run. Falling back to the resume's current `show_gpa` instead means upgrading
    to this feature changes nothing about a run's output until the user explicitly
    touches the new tile. A no-op once `include` has ever been saved once (`"include"
    in defaults`), since a value the user actually set must never be overridden.
    """
    if "include" in defaults:
        return
    try:
        resume = data.load()
    except (FileNotFoundError, ValueError):
        return
    settings.include.gpa = any(edu.show_gpa and edu.gpa.strip() for edu in resume.education)


def _first_ui_mode() -> str:
    """Simple for a new install, Full for one already set up; saved so it is decided once.

    Read before anything was saved, so finishing setup later never flips the view: a
    student stays in Simple until they switch, and the owner's existing install (setup
    long finished) keeps every control it had.
    """
    try:
        mode = "full" if onboarding.load().completed else "simple"
    except Exception:  # noqa: BLE001 - an unreadable setup row must not break settings
        return "full"
    app_settings.save({**app_settings.load(), "ui_mode": mode})
    return mode


@router.get("/api/settings", response_model=SettingsResponse)
def get_settings() -> SettingsResponse:
    """The active profile's saved run defaults, seeded from `JobSettings()` if unset."""
    raw = workspace.load_settings()
    settings = JobSettings.model_validate(raw["defaults"])
    if "ai_advanced_enabled" not in raw["defaults"]:
        # Migrate the old hide-only switch by preserving tuning that was actually active.
        speed = model_queue.queue.settings()
        settings.ai_advanced_enabled = (
            settings.effort is not None or settings.extract_runs != 0
            or settings.max_concurrent_jobs != 2
            or speed.local_concurrency != 1 or speed.cloud_concurrency != 3
            or bool(speed.endpoint_limits)
        )
    if settings.ai_models is None:
        try:
            settings.ai_models = migrated_models(settings.model_dump())
            settings = JobSettings.model_validate(settings.model_dump())
        except ValueError:
            pass  # Keep invalid legacy choices editable.
    _seed_include_gpa_if_missing(raw["defaults"], settings)
    if "ui_mode" not in raw["defaults"]:
        settings.ui_mode = _first_ui_mode()
    return SettingsResponse(
        workspace_id=config.active_workspace_id(),
        settings=settings,
        seeded=raw["empty"],
        target_field=raw.get("target_field"),
    )


@router.put("/api/settings", response_model=SettingsResponse)
def put_settings(body: SettingsUpdateRequest) -> SettingsResponse:
    """Persist new run defaults for the active profile.

    Held under the template lock: `workspace.save_settings(None)` resolves
    `config.SETTINGS_PATH` at call time, which `activate_workspace` rebinds under the
    same lock — without it, a save racing a profile switch can land in the *new*
    workspace's settings file.
    """
    with template_calibration.saving():
        if "target_field" in body.model_fields_set:
            workspace.save_settings(body.settings.model_dump(), target_field=body.target_field)
        else:
            workspace.save_settings(body.settings.model_dump())
    return SettingsResponse(
        workspace_id=config.active_workspace_id(),
        settings=body.settings,
        seeded=False,
        target_field=workspace.load_settings().get("target_field"),
    )


@router.put("/api/settings/target-field", response_model=ConfigResponse)
def put_target_field(body: TargetFieldRequest) -> ConfigResponse:
    """Update profile guidance without overwriting pending run-setting edits."""
    with template_calibration.saving():
        raw = workspace.load_settings()
        workspace.save_settings(raw["defaults"], target_field=body.target_field)
        return _config_response(consume_migrated=False)
