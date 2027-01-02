"""Request and response models for the web API.

Kept separate from the FastAPI routes so the same shapes can be asserted in tests without
standing up an ASGI client for every check.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, PrivateAttr, field_validator, model_validator

from .. import config
from ..apply.answers.profile import ApplicantProfile
from ..apply.funnel.attention import AttentionItem
from ..apply.funnel.eligibility import EligibilitySettings
from ..apply.funnel.followup_due import FollowUpState
from ..apply.funnel.outcomes import HiringProgress
from ..apply.funnel.screen import ScreenResult, ScreenSettings
from ..apply.funnel.store_models import (
    ApplicationStatus,
    AtsKind,
    FillResult,
    LinkState,
    OutcomeEvent,
    OutcomeType,
    StatusChange,
    SubmissionAttempt,
)
from ..content import industries
from ..document.cover_settings import CoverSettings
from ..document.template_adjust import CurrentLayout
from ..model_selection import AiModels, ModelProvider, ModelSelection
from ..pipeline.include import IncludeOptions
from ..pipeline.posting_guard import GuardFindings

EffortLevel = Literal["low", "medium", "high"]
#: Keys of `config.EFFORT_STEPS`.
EffortStep = Literal["analysis", "rewrite", "expand", "cover", "answer"]

#: Every `source_sha256` request field below is interpolated straight into a filesystem
#: path in `web/template_ops.py` (`_upload_cache_dir() / f"{sha}.docx"`, etc.). Since
#: these arrive in a JSON body rather than a path param, nothing else stops a value
#: like `"../../../etc/passwd"` from reaching `pathlib`, which does not normalise `..`.
#: A real sha256 hex digest can never contain `/`; enforcing the shape here rejects a
#: traversal attempt at the schema boundary, before any path is built.
_SHA256_HEX_PATTERN = r"^[0-9a-f]{64}$"

#: Heading kinds the template wizard's remap step may force — `template_analyze`'s
#: alias targets plus `"list"`. Mirrors the SPA's `TemplateHeadingKind`.
HeadingKind = Literal["experience", "education", "projects", "skills", "list"]


class CoverAnglesIn(BaseModel):
    """Optional per-application cover-letter angle inputs.

    Nested on `JobSettings` with defaults so an existing `settings.json` loads
    unchanged. Separate from regeneration `instruction` — see `coverletter_models.CoverAngles`.
    """

    why_company: str = Field(default="", max_length=1000)
    problem: str = Field(default="", max_length=1000)
    approach: str = Field(default="", max_length=1000)
    tone: Literal["", "formal", "direct", "conversational", "mirror"] = ""


#: Job fields a catalog entry is tagged with and a profile picks at onboarding
#: (`apply/source_catalog.py`); mirrors the SPA's `SourceField`.
SourceField = Literal[
    "swe", "data", "quant", "finance", "consulting", "product", "business", "hardware",
    "government",
]

#: How early-career a catalog list is. Kept apart from `SourceField` and stored as plain
#: strings on the entry: an app build that predates a new value must still validate (and
#: ignore) the remote catalog, instead of rejecting the whole file.
SOURCE_LEVELS = ("intern", "new_grad", "off_cycle", "program")
#: Finer focus inside a field ("banking" and "accounting" are both `finance`). Same
#: forward-compatibility rule as `SOURCE_LEVELS`; mirrors the SPA's `SourceTrack`.
SOURCE_TRACKS = (
    "banking", "markets", "accounting", "corp_finance", "strategy", "marketing", "operations",
)


class BoardConfig(BaseModel):
    """One company job board on a watchlist source (`apply/boards.py`)."""

    ats: Literal["greenhouse", "lever", "ashby", "smartrecruiters", "workday"]
    slug: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
    #: The name shown in the UI and used for postings; the slug when empty.
    company: str = ""

    @model_validator(mode="after")
    def check_slug(self) -> BoardConfig:
        from ..apply.discovery import boards

        if not boards.valid_slug(self.slug, self.ats):
            raise ValueError("Invalid job board slug")
        return self


class SourceConfig(BaseModel):
    """One discovery source for the daily apply funnel.

    ``simplify_html`` and ``pipe_table`` read a README at ``url`` and keep the rows under
    ``categories``. ``ats_board`` (plan P4-D2) reads each board in ``boards`` and keeps
    the postings whose title matches ``include`` (any word, or everything when empty)
    and none of ``exclude``, and whose location matches ``locations`` (any, or
    everywhere when empty). ``max_age_days`` widens the funnel-wide age limit for this
    source (the longer of the two wins); watchlists default to 7 days, since finance
    recruiting opens months ahead and a board posting stays relevant for longer than a
    README row. ``company_link_table`` reads a README of per-company ``|Role|Links|``
    tables (northwesternfintech-style). ``job_search``'s ``query`` holds one or more
    comma-separated phrases, each searched separately. ``catalog_id``/``catalog_version``
    record which source-catalog entry (``apply/source_catalog.py``) this was added from.
    """

    id: str
    kind: Literal["simplify_html", "pipe_table", "company_link_table", "ats_board", "job_search"]
    #: Display name; the UI falls back to ``id`` when empty.
    name: str = ""
    catalog_id: str | None = None
    catalog_version: str | None = None
    url: str = ""
    categories: list[str] = Field(default_factory=list)
    enabled: bool = True
    boards: list[BoardConfig] = Field(default_factory=list)
    include: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    #: Skip the global keep words (`ApplySettings.source_filters.include`) for this source.
    ignore_global_include: bool = False
    #: Keep a remote posting that names no country (`posting_location`).
    keep_unknown_remote: bool = True
    max_age_days: int | None = Field(default=None, ge=0, le=365)
    provider: Literal["adzuna", "usajobs", "freehire"] | None = None
    query: str = ""
    location: str = ""
    country: str = "us"

    @model_validator(mode="after")
    def _check_kind(self) -> SourceConfig:
        if self.kind == "job_search":
            if not self.provider:
                raise ValueError(f"source {self.id!r} needs a provider")
            if not self.query.strip():
                raise ValueError(f"source {self.id!r} needs a query")
            if self.max_age_days is None:
                self.max_age_days = 14
        elif self.kind == "ats_board":
            if self.provider == "freehire":
                from ..apply.discovery.boards import valid_slug

                # Older desktops preserve provider/categories and skip indexed employers.
                if any(not valid_slug(slug, "freehire") for slug in self.categories):
                    raise ValueError("Invalid FreeHire employer slug")
                self.categories = list(dict.fromkeys(self.categories))
            if self.max_age_days is None:
                self.max_age_days = 7
        else:
            if not self.url.strip():
                raise ValueError(f"source {self.id!r} needs a url")
        return self


#: Catalog ids of the built-in sources a new profile starts with.
DEFAULT_SOURCE_IDS = ("simplify-internships", "simplify-newgrad", "speedyapply")


def _default_apply_sources() -> list[SourceConfig]:
    """Built-in sources: Simplify internships, Simplify new-grad, and speedyapply.

    Built from the bundled source catalog (never the network), so each default carries
    its ``catalog_id``/``catalog_version`` and can be offered catalog updates.
    """
    from ..apply.discovery import source_catalog

    return [source_catalog.bundled_template(entry_id) for entry_id in DEFAULT_SOURCE_IDS]


class WorkTypes(BaseModel):
    """Which ways of working Find keeps (`apply.discovery.posting_location`)."""

    onsite: bool = True
    hybrid: bool = True
    remote: bool = True


class SourceFilters(BaseModel):
    """Filters for every source: added to each source's own words before it is fetched
    (`apply.discovery.source_filters.with_global_filters`). ``work_types``,
    ``countries`` and ``other_countries`` are the location policy
    (`apply.discovery.posting_location`), applied to every source's rows."""

    include: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    work_types: WorkTypes = Field(default_factory=WorkTypes)
    #: Countries to keep; empty = the profile's authorized countries.
    countries: list[str] = Field(default_factory=list)
    #: Also keep postings in other countries (answered as needing sponsorship).
    other_countries: bool = True


#: A day for a banner's custom date range, ``YYYY-MM-DD`` in the applicant's time zone.
_BannerDay = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
_PipelineStage = Literal["found", "screened_in", "tailored", "autofilled", "sent"]


class GoalBannerOptions(BaseModel):
    """The weekly-goal banner: what counts toward the goal and which parts show."""

    counts: Literal["sent", "autofilled", "tailored"] = "sent"
    week_start: Literal["monday", "sunday"] = "monday"
    show_days: bool = True
    show_nudge: bool = True
    show_actions: bool = True
    compact: bool = False


class ActivityBannerOptions(BaseModel):
    """The activity heatmap: its dates, what each day counts, and which parts show."""

    range: Literal["4w", "13w", "26w", "52w", "custom"] = "13w"
    start: _BannerDay | None = None
    end: _BannerDay | None = None
    counts: Literal["sent", "autofilled", "tailored", "found"] = "sent"
    #: Unused: the heatmap always draws in the app accent. Kept so saved settings validate.
    color: Literal["green", "blue", "orange", "purple"] = "green"
    show_stats: bool = True
    show_waiting: bool = True
    show_actions: bool = True
    compact: bool = False


class TableTabPrefs(BaseModel):
    """Remembered columns and status filter for one Apply table tab."""

    columns: list[str] = Field(default_factory=list)
    status: str = ""


class TablePrefs(BaseModel):
    """Per-tab Apply list preferences (columns and status filter), per profile."""

    queue: TableTabPrefs = Field(default_factory=TableTabPrefs)
    review: TableTabPrefs = Field(default_factory=TableTabPrefs)
    archive: TableTabPrefs = Field(default_factory=TableTabPrefs)


class RailLayout(BaseModel):
    """Which rail pages show and in what order (app-wide). Empty = shipped defaults."""

    order: list[str] = Field(default_factory=list)
    hidden: list[str] = Field(default_factory=list)


class PipelineBannerOptions(BaseModel):
    """The pipeline: postings found in which dates, which stages, style and parts."""

    range: Literal["all", "week", "month", "30d", "custom"] = "all"
    start: _BannerDay | None = None
    end: _BannerDay | None = None
    stages: list[_PipelineStage] = Field(
        default_factory=lambda: ["found", "screened_in", "tailored", "autofilled", "sent"],
        min_length=2,
        max_length=5,
    )
    style: Literal["cards", "funnel", "compact"] = "cards"
    show_percent: bool = True
    show_drop: bool = True
    show_actions: bool = True
    #: Most-asked must-haves the resume lacks (`apply/funnel/skill_gaps.py`).
    show_gaps: bool = True


class ApplySettings(BaseModel):
    """Daily apply-funnel knobs nested on ``JobSettings`` so they persist with settings."""

    enabled: bool = False
    _job_defaults: Any = PrivateAttr(default=None)
    #: The app-wide effort for application answers, set by `JobSettings` (`answer_effort`).
    _answer_effort: str | None = PrivateAttr(default=None)
    schedule_time: str = "02:00"
    #: Legacy single-source fields — kept so existing settings.json still loads.
    #: They are no longer read: a missing ``sources`` key gets the built-in defaults, and
    #: an explicitly empty list stays empty (the user removed every source).
    readme_url: str = (
        "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/README.md"
    )
    categories: list[str] = Field(
        default_factory=lambda: [
            "Software Engineering Internship Roles",
            "Data Science, AI & Machine Learning Internship Roles",
        ]
    )
    sources: list[SourceConfig] = Field(default_factory=_default_apply_sources)
    source_filters: SourceFilters = Field(default_factory=SourceFilters)
    max_age_days: int = 1
    #: The job fields this profile searches for (onboarding's picker, the Sources tab's
    #: "Recommended for your fields"); empty until the user picks some.
    fields: list[SourceField] = Field(default_factory=list)
    exclude_advanced_degree: bool = True
    exclude_citizenship_required: bool = True
    exclude_no_sponsorship: bool = False
    max_new_per_day: int = 40
    screen: ScreenSettings = Field(default_factory=ScreenSettings)
    eligibility: EligibilitySettings = Field(default_factory=EligibilitySettings)
    auto_submit_ats: list[str] = Field(default_factory=list)
    #: Cap on how many `ready` applications the unattended batch-submit stage
    #: (`daily_batch._run_batch_submit`) will fill+submit per `run_daily` invocation. `0`
    #: (default) disables the stage entirely — existing workspaces see no behavior
    #: change until this is explicitly raised. Only ever considers ATSes already
    #: listed in `auto_submit_ats`; Workday is excluded in code regardless (see
    #: `fill_buttons.decide_submit_action`).
    auto_submit_max_per_run: int = Field(default=0, ge=0)
    max_parallel_fills: int = Field(default=2, ge=1, le=4)
    auto_submit_enabled: bool = False
    #: Rolling 24-hour limits on automatic submits (`apply.submit_guard`). A form that
    #: would go over is left for review with the note "Daily cap reached". `0` means no
    #: automatic submits, never "no limit".
    auto_submit_max_per_day: int = Field(default=25, ge=0)
    auto_submit_max_per_company_per_day: int = Field(default=2, ge=0)
    blocker_mode: Literal["pause", "continue"] = "continue"
    #: A fill stuck on questions moves to the back of its batch and comes back as a
    #: Continue fill once the applicant has answered, or after `come_back_after_min`
    #: minutes (`apply.funnel.come_back`). Off: it is left in Needs you at once.
    come_back_stuck: bool = True
    come_back_after_min: int = Field(default=3, ge=1, le=30)
    reuse_threshold: float = 0.72
    #: When Apply writes a cover letter (`apply.funnel.cover_on_demand.plan`): ``off``
    #: never (a required field is left for review); ``required`` during Fill, only for a
    #: required cover-letter field; ``optional`` during Fill, for any cover-letter field;
    #: ``every`` during Prepare, for every application. Replaces the old ``cover_letter``
    #: switch (true -> ``required``, false -> ``off``; `_legacy_cover_switch`).
    cover_letter_mode: Literal["off", "required", "optional", "every"] = "required"
    #: Provider + model for Fill's own LLM calls only — written-answer drafting and
    #: choice/blocker resolution (the "Autofill model" on the Apply page). Prepare's
    #: tailoring and its screening JD extraction use the Tailor tab's routing instead
    #: (`JobSettings.model` & co., via `web.job_routing.model_routing`), so they run exactly like
    #: a Tailor-tab run. Fill's calls run outside the job queue, so without this explicit
    #: pin they would fall through to `config.backend_for`'s hardcoded Claude default
    #: whenever `_ACTIVE` is empty (e.g. right after a fresh restart) — see CLAUDE.md.
    model_provider: ModelProvider = "ollama"
    model_name: str = "nemotron-3-super:cloud"
    model_selection: ModelSelection | None = None
    #: The Light task model, mirrored like Heavy: Fill answers with it once Heavy is at
    #: its limit (`apply.answers.model_fallback`). None = no fallback.
    fallback_selection: ModelSelection | None = None
    #: Browser the app starts for Fill and JD fetch (`apply.driver.browser_launch`);
    #: ``None`` picks the first installed one, Edge first.
    browser: Literal["edge", "chrome", "comet"] | None = None
    #: The banner over the Apply list (`frontend/src/pages/apply/progress/`): a weekly
    #: goal, a sent-per-day heatmap, the stage pipeline, or none. Display only.
    progress_banner: Literal["goal", "activity", "pipeline", "off"] = "goal"
    #: Applications to send each week, for the "goal" banner.
    weekly_goal: int = Field(default=10, ge=1, le=500)
    #: Each banner's own options (Settings › Appearance › Progress banner). Display only.
    goal_banner: GoalBannerOptions = Field(default_factory=GoalBannerOptions)
    activity_banner: ActivityBannerOptions = Field(default_factory=ActivityBannerOptions)
    pipeline_banner: PipelineBannerOptions = Field(default_factory=PipelineBannerOptions)
    #: Remembered columns and status filter per Apply tab (Needs you / In progress / Done).
    table_prefs: TablePrefs = Field(default_factory=TablePrefs)

    @property
    def model_spec(self) -> config.ModelSpec:
        """``provider:model`` spec for `config.pinned`, covering Fill's autofill calls.

        ``ollama-cloud`` is not a provider word `config.parse_spec` knows: it is Ollama
        pinned to Ollama Cloud's API, so it becomes ``ollama:<tag>@<cloud URL>``.
        """
        if self.model_selection is not None:
            return self.model_selection.spec("heavy")
        if self.model_provider == "ollama-cloud":
            return f"ollama:{self.model_name}@{config.OLLAMA_CLOUD_BASE_URL}"
        return f"{self.model_provider}:{self.model_name}"

    @property
    def fallback_model_spec(self) -> config.ModelSpec | None:
        """Light's spec for Fill's fallback; None without one or when it cannot run."""
        if self.fallback_selection is None:
            return None
        try:
            return self.fallback_selection.spec("light")
        except ValueError:
            return None

    @property
    def answer_effort(self) -> str | None:
        """Effort for Fill's own calls, pinned beside `model_spec`; None = recommended."""
        return self._answer_effort

    @model_validator(mode="before")
    @classmethod
    def _legacy_cover_switch(cls, data: Any) -> Any:
        """Settings saved with the on/off ``cover_letter`` switch keep their meaning."""
        if isinstance(data, dict) and "cover_letter" in data:
            data = dict(data)
            legacy = data.pop("cover_letter")
            data.setdefault("cover_letter_mode", "required" if legacy else "off")
        return data

    @model_validator(mode="before")
    @classmethod
    def _hoist_shared_filters(cls, data: Any) -> Any:
        """Settings saved before global filters: move words every source shares into them."""
        from ..apply.discovery import source_filters

        return source_filters.hoist_shared(data) if isinstance(data, dict) else data

    @model_validator(mode="after")
    def _link_catalog_sources(self) -> ApplySettings:
        """Link sources saved before the catalog existed to their bundled catalog entry.

        A source with no ``catalog_id`` whose id and url both match a bundled entry is
        that entry (the old built-in defaults, as the SPA and older versions saved them),
        so it gets the entry's id, version and display name — without which it would show
        its raw id and never be offered catalog updates. Anything else is left alone.
        """
        from ..apply.discovery import source_catalog

        entries = {entry.id: entry for entry in source_catalog.bundled().entries}
        for index, src in enumerate(self.sources):
            entry = entries.get(src.id)
            if src.catalog_id or entry is None or entry.template.url != src.url:
                continue
            self.sources[index] = src.model_copy(
                update={
                    "catalog_id": entry.id,
                    "catalog_version": entry.version,
                    "name": src.name or entry.template.name,
                }
            )
        return self


class AdvancedSettings(BaseModel):
    effort: EffortLevel | dict[EffortStep, EffortLevel] | None = None
    extract_runs: int = Field(default=0, ge=0, le=10)
    max_concurrent_jobs: int = Field(default=2, ge=1, le=8)


class JobSettings(BaseModel):
    """Per-run knobs, mirroring the CLI flags in `tailor.py`."""

    pages: int = Field(default=1, ge=1, le=5)
    max_concurrent_jobs: int = Field(default=2, ge=1, le=8)
    experience: int | None = Field(default=None, ge=1, le=10)
    projects: int | None = Field(default=None, ge=1, le=10)
    #: Defaults to `ollama` rather than `claude` so a fresh install runs without an
    #: Anthropic key — the Ollama free tier is what makes bulk applying affordable.
    model: str = "ollama"
    ai_models: AiModels | None = None
    # Older callers retain their active tuning; fresh UI sessions explicitly use False.
    ai_advanced_enabled: bool = True
    advanced_settings: AdvancedSettings | None = None
    #: The desktop app's Ctrl+1…5 hints beside the side bar's pages (app-wide).
    show_shortcut_hints: bool = True
    #: Page to open on launch (app-wide); ``"/"`` is Tailor.
    start_page: str = "/"
    #: Side bar page order and hidden pages (app-wide); empty = shipped defaults.
    rail_layout: RailLayout = Field(default_factory=RailLayout)
    #: Simple shows a new student only what they act on; Full shows every control
    #: (app-wide). Never saved yet → decided once on first read (`routes/config.py`).
    ui_mode: Literal["simple", "full"] = "full"
    custom_effort: EffortLevel | dict[EffortStep, EffortLevel] | None = None
    #: Ollama tag for *every* Ollama-routed stage of the chosen profile, overriding the
    #: `OLLAMA_MODEL` env default without an edit-and-restart. Under `hybrid` this leaves
    #: the Anthropic rewrite stage alone (see `config.ollama_stages`). The two per-stage
    #: overrides below still win where they are set.
    ollama_model: str | None = None
    #: Same idea, for the `gemini` profile's stages (`config.provider_stages(model,
    #: "gemini")`). A separate field rather than reusing `ollama_model` under a generic
    #: name — a `hybrid`-style profile mixing Ollama and Gemini stages needs both tags
    #: distinguishable, and this is additive so existing `settings.json` files keep loading.
    gemini_model: str | None = None
    rewrite_model: str | None = None
    expand_model: str | None = None
    skills_model: str | None = None
    cover_model: str | None = None
    #: Override for the opt-in hiring-manager review stage (`--review` / CLI only today).
    review_model: str | None = None
    #: Override for application-form free-text answers (`apply.answer`).
    answer_model: str | None = None
    #: Reasoning effort: ``None`` uses each stage's recommended effort; one level applies
    #: to every stage (the older single setting, still accepted from MCP and scripts); a
    #: per-step dict (Settings → Advanced, Custom) sets `config.EFFORT_STEPS` steps and
    #: leaves the rest recommended. The ``answer`` step reaches Fill via `ApplySettings`.
    effort: EffortLevel | dict[EffortStep, EffortLevel] | None = None
    no_semantic: bool = False
    no_widow_repair: bool = False
    no_verb_repair: bool = False
    merge: bool = True
    no_cache: bool = False
    #: How many independent JD extractions to vote over (`jd.extract_consensus`);
    #: 0 = automatic (`config.extract_runs`: 1 on Anthropic/Gemini, 3 on local models).
    extract_runs: int = Field(default=0, ge=0, le=10)
    #: Skips the application-form experience expansion. Defaults on (skipped): only
    #: Apply uses it, and Apply's Prepare turns it back on for its own runs
    #: (`daily_rows._job_settings`); any other run can generate it later on demand
    #: (`POST /api/jobs/{id}/expansion`) instead of paying a model call every run.
    no_expand: bool = True
    #: Skips the tailored skills-list stage. Defaults off (the stage runs): unlike
    #: `suggest_vocabulary`, this is read-only advisory output and is the point of the
    #: feature, not a workspace mutation the user must opt into.
    no_skills: bool = False
    #: Opt-in: draft and render a cover letter after the tailored resume succeeds.
    cover_letter: bool = False
    no_cover_letter: bool = False
    no_facets: bool = False
    no_project_links: bool = False
    #: Fraction of page capacity below which the fit loop grows (0.80–0.98). Not 1.0: a
    #: measured page almost never reaches exactly full, so every run would spend all its
    #: grow attempts and end on an under-fill warning.
    fill_target: float | None = Field(default=None, ge=0.8, le=0.98)
    #: Fraction of the chosen entries' bullets the first selection may claim (0.30–1.00).
    #: Bounds only the first draft — see `fit.fit`'s docstring for the `fill_target` pairing.
    #: Request-only (MCP/scripts): the web UI no longer offers it and a saved value is
    #: dropped on load (`workspace._RETIRED_KEYS`).
    initial_bullet_share: float | None = Field(default=None, ge=0.3, le=1.0)
    #: Fraction of the *overall* selected bullets given to experience, budgeted separately
    #: from projects (0.00–1.00). `None` is one flat pool ranked by relevance, which lets a
    #: keyword-dense project out-rank every job for the shared discretionary budget.
    #: Legacy two-group shorthand (CLI/MCP, old saved settings); `section_weights` wins.
    experience_bullet_share: float | None = Field(default=None, ge=0.0, le=1.0)
    #: Section balance: {section id: relative weight} over experience/project sections,
    #: normalised per run over the sections that have chosen entries. `None` = off (one
    #: flat pool). Ids of deleted sections are ignored.
    section_weights: dict[str, float] | None = Field(default=None, max_length=50)
    #: Ceiling on how many bullets any single job or project may take. `None` is uncapped.
    max_bullets_per_entry: int | None = Field(default=None, ge=1, le=10)
    #: What to leave out — contact fields/order, GPA, coursework, whole entries. See
    #: `include.py`. Nested rather than flattened so the "what to include" tile's state
    #: has one field to read/write, and an old settings.json without this key just gets
    #: `IncludeOptions()` defaults.
    include: IncludeOptions = Field(default_factory=IncludeOptions)
    #: Opt-in: after a successful run, opportunistically draft vocabulary-library
    #: proposals from this run's near-miss keyword gaps and unclassified opening verbs
    #: (`propose.py`). Defaults off — an always-on extra call would silently add a call
    #: to every run's budget for a feature most runs have no use for, and would break
    #: every test whose fake LLM client is queued with a fixed number of replies.
    suggest_vocabulary: bool = False
    #: Editable style block for resume bullet rewriting; ``None`` uses the shipped default.
    rewrite_style: str | None = Field(default=None, max_length=4000)
    #: Editable style block for application-form experience expansion; ``None`` uses default.
    expand_style: str | None = Field(default=None, max_length=4000)
    #: Editable style block for cover-letter drafting; ``None`` uses default.
    cover_style: str | None = Field(default=None, max_length=4000)
    #: Optional cover-letter angle inputs (why this company, problem, approach, tone).
    cover_angles: CoverAnglesIn = Field(default_factory=CoverAnglesIn)
    #: One blanket model override applied to every stage of the selected profile.
    model_name: str | None = None
    #: Daily discover/screen/fill funnel settings (persisted with profile defaults).
    apply: ApplySettings = Field(default_factory=ApplySettings)

    @model_validator(mode="before")
    @classmethod
    def _advanced_defaults(cls, values: Any) -> Any:
        if isinstance(values, dict) and values.get("ai_advanced_enabled") is False:
            values = dict(values)
            if values.get("advanced_settings") is None:
                values["advanced_settings"] = {
                    key: values[key]
                    for key in ("effort", "extract_runs", "max_concurrent_jobs")
                    if key in values
                }
            values.update(effort=None, extract_runs=0, max_concurrent_jobs=2)
        return values

    @model_validator(mode="after")
    def _shared_heavy_model(self) -> JobSettings:
        if self.ai_models is not None:
            self.apply.model_selection = self.ai_models.heavy.model_copy(deep=True)
            self.apply.fallback_selection = self.ai_models.light.model_copy(deep=True)
            self.apply.model_provider = self.ai_models.heavy.provider
            self.apply.model_name = self.ai_models.heavy.model_name
        self.apply._answer_effort = config._stage_effort(self.effort, "answer")  # noqa: SLF001
        return self

    @field_validator("section_weights")
    @classmethod
    def _non_negative_weights(cls, value: dict[str, float] | None) -> dict[str, float] | None:
        if value is not None and any(w < 0 for w in value.values()):
            raise ValueError("section weights must be non-negative")
        return value


class RunMetadata(BaseModel):
    """Optional posting provenance attached to a tailor job for the apply funnel."""

    posting_url: str = ""
    company: str = ""
    role: str = ""
    source: str = ""
    source_job_id: str = ""
    ats: str = "unknown"


class WorkspaceSettings(BaseModel):
    """The on-disk shape of one profile's `settings.json`.

    Wraps `JobSettings` rather than forking its fields, so the run-knob list has one
    definition — adding a knob to `JobSettings` is the only edit needed for it to be
    persistable. `schema_version` exists because this file is user data that outlives
    a release.
    """

    schema_version: int = 1
    defaults: JobSettings = Field(default_factory=JobSettings)
    target_field: str | None = None

    _validate_target = field_validator("target_field")(industries.validate_target)


class SettingsResponse(BaseModel):
    """Response for `GET /api/settings` and `PUT /api/settings`."""

    workspace_id: str | None = None
    settings: JobSettings
    #: True when settings.json did not exist and JobSettings() defaults were served.
    seeded: bool = False
    target_field: str | None = None


class SettingsUpdateRequest(BaseModel):
    """Body for `PUT /api/settings`."""

    settings: JobSettings
    target_field: str | None = None

    _validate_target = field_validator("target_field")(industries.validate_target)


class TargetFieldRequest(BaseModel):
    target_field: str | None

    _validate_target = field_validator("target_field")(industries.validate_target)


class CreateJobRequest(BaseModel):
    """Start a tailoring run from a pasted or uploaded job description.

    `settings` is optional: when omitted, the run falls back to the active profile's
    saved defaults (`GET /api/settings`) rather than `JobSettings()` — this is what
    lets a bare `POST /api/jobs {"jd_text": "..."}` behave like the UI, whose settings
    panel always shows and sends the profile's current defaults explicitly.
    """

    # 50,000 chars comfortably covers any real posting (a few KB at most, even a
    # verbose one with full benefits/legal boilerplate) while bounding what reaches
    # `jd.extract_consensus` — which sends this text to the model up to 3 times.
    jd_text: str = Field(min_length=1, max_length=50_000)
    settings: JobSettings | None = None
    metadata: RunMetadata | None = None


class CreateJobResponse(BaseModel):
    """Handle returned immediately; the run itself is asynchronous."""

    job_id: str
    queue_position: int


class ProgressEventOut(BaseModel):
    """One stage event as the browser receives it over SSE."""

    stage: str
    message: str
    detail: dict[str, Any] = Field(default_factory=dict)


class SectionSummaryOut(BaseModel):
    """How much of one experience/project entry survived into the final document."""

    label: str
    kept: int
    total: int
    rewritten: int


class KeywordGapOut(BaseModel):
    """Why one unmatched must-have missed — see `report.KeywordGap`."""

    canonical: str
    phrase: str
    importance: str
    reason: Literal["no_evidence", "untagged_evidence", "near_miss"]
    evidence: list[str]
    #: Score-neutral posting weight; defaulted so a run.json written before this
    #: field existed still validates.
    band: str = "meaningful"
    #: Where the band came from (`jd.Keyword.evidence`). Named `evidence_tier` to
    #: avoid colliding with the diagnostic `evidence` list above.
    evidence_tier: str = "inferred"


class KeywordCoverageOut(BaseModel):
    """One must-have's path from master resume to page (`pipeline/coverage.py`)."""

    canonical: str
    phrase: str
    resume: Literal["stated", "tagged", "inferred"] | None = None
    page: Literal[
        "expressed", "demonstrated", "tag_only", "inferred_only", "not_selected"
    ] | None = None


class CoverageFunnelOut(BaseModel):
    total: int
    in_resume: int
    on_page: int
    #: Must-haves the master resume's own text names; None on an older run.
    in_resume_text: int | None = None
    keywords: list[KeywordCoverageOut] = Field(default_factory=list)
    #: `[bullet id, canonical skill]` pairs a final bullet names beyond its source.
    unsupported_additions: list[list[str]] = Field(default_factory=list)


class RunReportOut(BaseModel):
    """Structured end-of-run summary for the results panel."""

    title: str
    seniority: str
    coverage_matched: int
    coverage_total: int
    missing_must_haves: list[str]
    unmatched_canonicals: list[list[str]]
    #: Defaulted so a job payload cached before this field existed still validates.
    gaps: list[KeywordGapOut] = Field(default_factory=list)
    #: Why coverage is unmeasurable; None when the ratio is real. See `jd.extraction_diagnosis`.
    extraction_diagnosis: str | None = None
    model: str
    semantic_used: bool
    bullets_selected: int
    bullets_total: int
    experience: list[SectionSummaryOut]
    projects: list[SectionSummaryOut]
    dropped: list[str]
    pages: int
    pages_are_estimated: bool
    iterations: int
    widows_repaired: int
    widows_remaining: int
    verbs_diversified: int
    verb_collisions_remaining: int
    warnings: list[str]
    out_path: str
    pdf_backend: str
    calibration_source: str
    #: See `report.RunReport.calibration_rejection` — non-None only when a calibration
    #: file existed but was rejected as implausible, not simply absent.
    calibration_rejection: str | None = None
    #: See `report.RunReport.topped_up` / `fit_trace`. Defaulted so a run saved before
    #: these existed still validates; the SPA does not read them.
    topped_up: list[str] = Field(default_factory=list)
    fit_trace: list[dict] = Field(default_factory=list)
    quality: dict | None = None
    #: Must-haves the rendered page names; None for runs saved before it existed.
    page_coverage_matched: int | None = None
    coverage_funnel: CoverageFunnelOut | None = None


class ExpandedEntryOut(BaseModel):
    """One experience entry for the application-form copy-paste tile."""

    entry_key: str
    title: str
    company: str
    location: str
    start: str
    end: str
    bullets: list[str] = Field(default_factory=list)
    char_count: int = 0
    warnings: list[str] = Field(default_factory=list)
    on_resume: bool = False


class ExpansionOut(BaseModel):
    """Expanded experience descriptions for application-form paste fields.

    Independent of `RunReportOut`: expansion can succeed, fail, or be skipped without
    changing the tailored resume outcome.
    """

    entries: list[ExpandedEntryOut] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    model: str = ""
    char_limit: int = 0


class SkillSuggestionOut(BaseModel):
    """One skill to enter, for the "Skills to list" copy-paste tile."""

    skill: str = ""
    pool_label: str = ""
    tier: Literal["required", "preferred", "additional"] = "additional"
    jd_phrase: str = ""
    sources: list[str] = Field(default_factory=list)
    reason: str = ""


class SkillsPlanOut(BaseModel):
    """Tailored skills-list artifact for one tailoring run.

    Independent of `RunReportOut` and `ExpansionOut`: skills selection can succeed, fail,
    or be skipped without changing the tailored resume outcome. Carries no gaps field —
    the "you can't claim this" half of the tile reads `RunReportOut.gaps`, already computed
    once by `report.diagnose_gaps`.
    """

    skills: list[SkillSuggestionOut] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    model: str = ""
    pool_size: int = 0


class CoverLetterOut(BaseModel):
    """Cover-letter artifact for one tailoring run."""

    company: str = ""
    company_location: str = ""
    addressee: str = ""
    paragraphs: list[str] = Field(default_factory=list)
    salutation: str = ""
    closing: str = ""
    signature: str = ""
    inside_address: list[str] = Field(default_factory=list)
    date: str = ""
    warnings: list[str] = Field(default_factory=list)
    model: str = ""
    word_count: int = 0
    has_docx: bool = False
    has_pdf: bool = False


class CoverLetterRegenerateRequest(BaseModel):
    """Optional one-off instruction and angles for cover-letter regeneration."""

    instruction: str = ""
    cover_angles: CoverAnglesIn | None = None


class VerifyClaimRequest(BaseModel):
    """Body for `POST /api/verify-claim`: check free-text against a finished run."""

    job_id: str | None = Field(default=None, max_length=64)
    #: Application-answer or similar prose. Bounded so a runaway paste cannot flood
    #: the fabrication tokeniser; 10k covers any real form field.
    text: str = Field(min_length=1, max_length=10_000)


class VerifyClaimResponse(BaseModel):
    """Whether ``text`` is supported by the run's tailored bullets and JD numbers."""

    ok: bool
    unsupported_terms: list[str] = Field(default_factory=list)
    unsupported_numbers: list[str] = Field(default_factory=list)


class JobStatusResponse(BaseModel):
    """Current state of one queued or finished run."""

    job_id: str
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    queue_position: int | None = None
    error: str | None = None
    report: RunReportOut | None = None
    expansion: ExpansionOut | None = None
    skills: SkillsPlanOut | None = None
    cover_letter: CoverLetterOut | None = None
    events: list[ProgressEventOut] = Field(default_factory=list)
    #: ISO timestamp when the run was submitted — present for disk-backed history rows.
    created_at: str | None = None
    #: Short title for history list rows (report title, or JD first line).
    title: str | None = None
    #: Optional posting provenance for the apply funnel.
    metadata: RunMetadata | None = None


class RunHistoryEntryOut(BaseModel):
    """One row in the Tailor tab's recent-runs list."""

    job_id: str
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    created_at: str
    finished_at: str | None = None
    title: str
    #: From the run's posting metadata (apply funnel, JD fetched from a link); "" if unknown.
    company: str = ""
    error: str | None = None
    pages: int | None = None
    coverage_matched: int | None = None
    coverage_total: int | None = None
    page_coverage_matched: int | None = None
    #: Must-haves the master resume's own wording names (`CoverageFunnel.in_resume_text`).
    in_resume_text: int | None = None
    has_pdf: bool = False
    has_docx: bool = False


class RunHistoryResponse(BaseModel):
    """Newest-first recent runs for the active profile."""

    runs: list[RunHistoryEntryOut] = Field(default_factory=list)


class DeleteRunHistoryRequest(BaseModel):
    """Remove one or more finished runs from disk-backed history."""

    job_ids: list[str] = Field(min_length=1)


class DeleteRunHistoryResponse(BaseModel):
    """Per-id outcome of a history delete request."""

    deleted: list[str] = Field(default_factory=list)
    #: Runs an application still uses (its files are what Fill uploads and what was
    #: sent): hidden from history and kept, never deleted.
    hidden: list[str] = Field(default_factory=list)
    errors: dict[str, str] = Field(default_factory=dict)


class ConfigResponse(BaseModel):
    """Defaults and vocabulary the UI needs before a run starts."""

    pages: int
    experience: int
    projects: int
    model_profiles: list[str]
    #: The `OLLAMA_MODEL` / `OLLAMA_BASE_URL` env defaults, so the settings panel can show
    #: what an `ollama`/`hybrid` profile actually resolves to instead of leaving it
    #: invisible in `.env`.
    ollama_model: str = ""
    ollama_base_url: str = ""
    model_defaults: dict[str, str] = Field(default_factory=dict)
    model_base_urls: dict[str, str] = Field(default_factory=dict)
    #: Profiles with at least one Ollama-routed stage, so the UI knows when the tag field
    #: applies without hardcoding `["ollama", "hybrid"]` against `config.MODEL_PROFILES`.
    ollama_profiles: list[str] = Field(default_factory=list)
    #: The `GEMINI_MODEL` / `GEMINI_BASE_URL` env defaults, mirroring the Ollama pair above.
    gemini_model: str = ""
    gemini_base_url: str = ""
    #: Profiles with at least one Gemini-routed stage — mirrors `ollama_profiles`.
    gemini_profiles: list[str] = Field(default_factory=list)
    #: Whether a credential is present for each origin that requires one
    #: (`config.PROVIDERS_REQUIRING_KEY`), so the settings panel can warn the moment a
    #: profile is picked rather than only after a run fails deep in the job queue. Booleans
    #: only — never the key value itself.
    provider_keys: dict[str, bool] = Field(default_factory=dict)
    effort_options: list[str]
    #: Recommended effort per Advanced step (`config.EFFORT_STEPS`) and provider:
    #: ``anthropic``, ``openai``, ``gemini`` or ``other``.
    recommended_effort: dict[str, dict[str, str]] = Field(default_factory=dict)
    pdf_backend: str
    calibration_source: str
    #: See `report.RunReport.calibration_rejection`.
    calibration_rejection: str | None = None
    chars_per_line: int
    lines_per_page: int
    #: Soft min / hard max character band the rewrite prompt advertises for a two-line
    #: bullet — same numbers `rewrite_prompts.length_band(fit_types.default_bullet_char_budget())`
    #: returns. Surfaced so the master-resume editor can warn before a bullet is past
    #: the cliff the fit loop will later fight.
    bullet_char_soft_min: int = 0
    bullet_char_max: int = 0
    tag_vocabulary: list[str]
    contact_name: str | None = None
    #: Default page-fill target (UNDERFLOW_THRESHOLD) for the settings slider.
    fill_target: float = 0.93
    #: Default experience-vs-projects share (EXPERIENCE_BULLET_SHARE); `None` means
    #: unweighted, matching the config default.
    experience_bullet_share: float | None = None
    #: Default per-entry bullet cap (MAX_BULLETS_PER_ENTRY); `None` means uncapped.
    max_bullets_per_entry: int | None = None
    #: Shipped default style blocks for the Tailor tab's prompt editors.
    rewrite_style_default: str = ""
    expand_style_default: str = ""
    cover_style_default: str = ""
    #: Locked safety rules shown read-only beside each style editor.
    rewrite_core_rules: str = ""
    expand_core_rules: str = ""
    cover_core_rules: str = ""
    target_field: str | None = None
    target_field_summary: str = ""
    target_fields: list[dict[str, Any]] = Field(default_factory=list)
    active_workspace_id: str | None = None
    active_workspace_label: str | None = None
    #: True on the first response after the legacy single-slot layout was migrated
    #: into a "Default" profile. The UI shows a one-time banner and never sets it again.
    migrated_from_legacy: bool = False
    #: Running as the desktop app on the person's own machine (`state.desktop`): the UI
    #: offers actions that open local files, such as Edit layout in Word.
    desktop: bool = False
    #: This copy runs on a home server (`config.is_server`): forms are filled elsewhere.
    server: bool = False
    #: The home server this profile is linked to (`link.settings`), "" when it is not.
    home_server: str = ""


class ResumeOutlineEntryOut(BaseModel):
    """One entry as the include tile lists it: an experience/project entry, an education
    entry (id = `include.education_key`) or a skill group (id = its label)."""

    id: str
    label: str
    bullets: int
    #: Secondary text for entries without bullets — education dates, a skill group's
    #: first few items. Empty for experience/project entries.
    detail: str = ""


class ResumeOutlineSectionOut(BaseModel):
    """One resume section as the include tile lists it — any kind, any count, in
    resume order. The general form of the flattened `experience`/`projects` fields
    below, which stay for callers that only ever assumed exactly two sections."""

    id: str
    title: str
    kind: str
    entries: list[ResumeOutlineEntryOut] = Field(default_factory=list)


class ResumeOutlineResponse(BaseModel):
    """Master-resume shape the include tile needs: what exists, so it knows what to offer.

    Served from its own endpoint (not folded into `ConfigResponse`) because `RunProvider`
    fetches config once and holds it for the life of a profile mount, while this needs to
    be fresh every time the Tailor tab is visited — the master resume may have changed on
    the Editor tab in between.
    """

    #: Which of location/email/phone/linkedin/github are non-empty in the master resume.
    available_contact_fields: list[str] = Field(default_factory=list)
    #: The active template profile's order, used when `include.contact_fields` is null.
    default_contact_order: list[str] = Field(default_factory=list)
    has_gpa: bool = False
    #: Whether `Education.show_gpa` is currently on for any entry — lets a profile
    #: upgrading to this feature seed the tile from its existing behaviour instead of
    #: silently flipping GPA visibility on the next run.
    gpa_currently_shown: bool = False
    has_coursework: bool = False
    experience: list[ResumeOutlineEntryOut] = Field(default_factory=list)
    projects: list[ResumeOutlineEntryOut] = Field(default_factory=list)
    #: Every entry section (any kind, any count), in resume order — lets the include
    #: tile show which section an entry belongs to instead of merging same-kind
    #: sections into one flat list.
    sections: list[ResumeOutlineSectionOut] = Field(default_factory=list)
    #: From `template_profile.active_layout()["enabled"]` — a template with no Projects
    #: section should not offer project checkboxes or the link toggle.
    sections_enabled: dict[str, bool] = Field(default_factory=dict)
    #: From `template_profile.active_layout()["section_mode"]` — `"fixed"` templates bake
    #: section order into the tagged XML, so reordering `include.section_order` has no
    #: visible effect until the template is rebuilt in generic mode. The include tile uses
    #: this to disable/annotate its section-order control rather than silently no-op.
    section_mode: str = "fixed"


class ValidateResponse(BaseModel):
    """Result of a dry-run master-resume validation."""

    ok: bool
    errors: list[str] = Field(default_factory=list)
    summary: dict[str, Any] | None = None


class BulletSkillsResponse(BaseModel):
    """`GET /api/master-resume/skills`: per saved bullet, the skills it shows beyond its
    Extra skills (detected in the text, then inferred), surface spelling."""

    running: bool = False
    #: Last background inference failure for this profile, if any.
    error: str | None = None
    #: Bullets whose text has not been through inference yet.
    waiting: int = 0
    bullets: dict[str, list[str]] = Field(default_factory=dict)
    #: Skills the student kept for matching only (`evidence_store`), by bullet id —
    #: shown apart, never on the resume.
    evidence: dict[str, list[str]] = Field(default_factory=dict)


class MasterResumeImportResponse(BaseModel):
    """Result of `POST /api/master-resume/import`: a draft the editor loads as unsaved
    state — nothing is written to disk here. The user reviews and saves through the
    existing `PUT /api/master-resume`, the same path a hand edit takes."""

    resume: dict[str, Any]
    warnings: list[str] = Field(default_factory=list)


class MasterResumeMergeResponse(BaseModel):
    """Result of `POST /api/master-resume/merge`: unlike `import`, this one writes —
    `resume` is the merged, saved master resume. `updated`/`added`/`added_sections` are
    entry/section names, not just counts, so the caller can show exactly what changed
    (surfacing a near-miss duplicate immediately rather than burying it in a total)."""

    resume: dict[str, Any]
    updated: list[str] = Field(default_factory=list)
    added: list[str] = Field(default_factory=list)
    added_sections: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    backup: str | None = None


class TemplateFileInfo(BaseModel):
    """Existence and metadata for one template .docx on disk."""

    exists: bool
    path: str
    size_bytes: int | None = None
    modified_at: str | None = None


class CalibrationInfo(BaseModel):
    """Whether fit constants are still valid for the current tagged template."""

    source: str
    chars_per_line: int
    lines_per_page: int
    #: True when main_template.docx is newer than the calibration file (or there is none).
    stale: bool
    message: str | None = None
    #: When this backend's calibration file was written (ISO, UTC); None when there is none.
    calibrated_at: str | None = None


class CalibrateResponse(BaseModel):
    """Result of ``POST /api/template/calibrate`` (the Template tab's "Tune page fit")."""

    ok: bool
    log: str
    warnings: list[str] = Field(default_factory=list)
    calibration: CalibrationInfo


class CalibrationJob(BaseModel):
    id: str | None = None
    state: Literal["idle", "running", "done", "error"] = "idle"
    result: CalibrateResponse | None = None
    error: str | None = None


class TemplateCustomFieldOut(BaseModel):
    """One editable extra line of the active template."""

    key: str
    label: str
    text: str = ""


class TemplateProfileSummary(BaseModel):
    """Active template-profile metadata shown on the Template tab."""

    exists: bool = False
    schema_version: int | None = None
    enabled: dict[str, bool] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    contact_separator: str | None = None
    #: The active template's editable extra lines (`TemplateProfile.custom_fields`),
    #: so the resume editor can list them with the template's own text as default.
    custom_fields: list[TemplateCustomFieldOut] = Field(default_factory=list)


class TemplateInfoResponse(BaseModel):
    """Current baseline + tagged template state for the Template tab."""

    baseline: TemplateFileInfo
    tagged: TemplateFileInfo
    font_warning: str = ""
    experience_entries: int = 0
    project_entries: int = 0
    bullets: int = 0
    calibration: CalibrationInfo
    preview_available: bool = False
    profile: TemplateProfileSummary = Field(default_factory=TemplateProfileSummary)
    #: Active named-library entry, when the live slot was installed/activated from the library.
    active_library_id: str | None = None
    active_label: str | None = None


class TemplateBuildResponse(BaseModel):
    """Outcome of uploading a new baseline and regenerating the tagged template."""

    ok: bool
    log: str = ""
    info: TemplateInfoResponse | None = None
    snapshot: dict | None = None
    calibration_job: CalibrationJob | None = None
    #: `[old, new]` master-resume section titles renamed to the template's headings.
    title_changes: list[list[str]] = Field(default_factory=list)


class TemplateLibraryEntry(BaseModel):
    """One saved template in the named library."""

    id: str
    label: str
    created_at: str
    source_filename: str | None = None
    size_bytes: int | None = None
    has_profile: bool = False
    is_active: bool = False
    #: `"generic"` (movable sections) or `"fixed"`; `None` without a profile.
    section_mode: str | None = None
    #: Switched to movable sections automatically, with the fixed layout kept aside —
    #: "Revert to fixed layout" is offered.
    can_revert_fixed: bool = False


class TemplateLibraryResponse(BaseModel):
    """List of named templates plus which one is currently live."""

    entries: list[TemplateLibraryEntry] = Field(default_factory=list)
    active_id: str | None = None


class DefaultTemplateOut(BaseModel):
    """One built-in starter template (`default_templates`)."""

    name: str
    label: str
    description: str
    #: The design lists Education first; the UI offers to reorder the resume to match.
    education_first: bool = False
    #: The library entry holding this design, when it has been installed before.
    library_id: str | None = None
    is_active: bool = False


class DefaultTemplatesResponse(BaseModel):
    templates: list[DefaultTemplateOut] = Field(default_factory=list)


class TemplateLibraryRenameRequest(BaseModel):
    """Rename a library entry."""

    label: str


class TemplateIssueOut(BaseModel):
    """One analyzer finding (blocking or advisory)."""

    code: str
    message: str
    blocking: bool = False


class TemplateParagraphOut(BaseModel):
    """Paragraph preview for the mapping wizard."""

    id: int
    text: str
    is_bullet: bool = False
    is_heading_candidate: bool = False
    has_tab: bool = False
    has_hyperlink: bool = False
    run_count: int = 0
    preview: str = ""


class TemplateSectionOut(BaseModel):
    """Detected section heading candidate."""

    key: str
    heading_paragraph_id: int
    heading_text: str
    body_start: int
    body_end: int
    entry_count: int = 0
    bullet_count: int = 0
    confidence: float = 0.0
    aliases_matched: str = ""


class TemplateFieldCandidateOut(BaseModel):
    """One suggested character span for a semantic field (company, dates, …), so the
    wizard can show a per-field confidence row instead of just a pass/fail section
    summary."""

    field: str
    paragraph_id: int
    start: int
    end: int
    confidence: float = 0.0
    preview: str = ""
    section_heading_paragraph_id: int | None = None


class TemplateUnmappedLineOut(BaseModel):
    """A line above the first section that maps to no name/contact field — the wizard
    lets the user keep it as an editable field, keep it as-is, or remove it."""

    paragraph_id: int
    text: str
    suggestion: Literal["field", "static"] = "field"
    suggested_key: str = ""
    suggested_label: str = ""


class DesktopSaveResult(BaseModel):
    """Save as… in the desktop app (`routes/desktop.py`)."""

    #: False when the person cancelled the Save dialog.
    saved: bool
    path: str | None = None


class DesktopTitleRequest(BaseModel):
    title: str = Field(max_length=200)


class TemplateEditStatus(BaseModel):
    """The Edit-layout-in-Word session (`web/template_edit.py`)."""

    active: bool
    #: The file was saved since it was written (its size or modification time moved).
    changed: bool = False
    saved_at: str | None = None
    #: A word processor holds the file open (its lock file is present).
    editor_open: bool = False
    #: The editor had the file open this session and has closed it since.
    editor_closed: bool = False
    started_at: str | None = None
    path: str | None = None


class TemplateAdjustPreviewResponse(BaseModel):
    """A rendered Quick adjustments preview: fetch pages 1..`pages` by `key`."""

    key: str
    pages: int


class TemplateFontsResponse(BaseModel):
    """Font families installed where PDFs are made (`document/system_fonts.py`)."""

    families: list[str]
    #: The usual resume fonts among them, offered first.
    common: list[str]


class TemplateAdjustmentsResponse(BaseModel):
    """The Quick adjustments form's starting values (`document/template_adjust.py`)."""

    current: CurrentLayout
    #: A table layout: its fixed-width tables keep their width when margins change.
    table_layout: bool = False


class TemplateAnalyzeResponse(BaseModel):
    """Preflight analysis for an uploaded baseline (no disk writes)."""

    source_sha256: str
    paragraphs: list[TemplateParagraphOut]
    sections: list[TemplateSectionOut]
    field_candidates: list[TemplateFieldCandidateOut] = Field(default_factory=list)
    suggested_profile: dict[str, Any] | None = None
    issues: list[TemplateIssueOut] = Field(default_factory=list)
    unmapped: list[TemplateUnmappedLineOut] = Field(default_factory=list)
    ready: bool = False


class TemplateRemapRequest(BaseModel):
    """Body for `POST /api/template/analyze/remap`.

    `source_sha256` must match a sha the wizard already analyzed in this process
    lifetime (see `template_uploads._cache_upload`) — the remap step never re-uploads the
    file. `overrides` maps a heading paragraph id to a user-confirmed kind
    (`experience`/`education`/`projects`/`skills`/`list`), or `null` to say "this is
    not a section" regardless of what the heuristics concluded.
    """

    source_sha256: str = Field(pattern=_SHA256_HEX_PATTERN)
    overrides: dict[int, HeadingKind | None] = Field(default_factory=dict)


class TemplatePreviewDraftRequest(BaseModel):
    """Body for `POST /api/template/preview/draft`: build a staged profile into a temp
    tagged template and render the master resume through it, without touching the live
    template slot."""

    source_sha256: str = Field(pattern=_SHA256_HEX_PATTERN)
    profile: dict[str, Any]


class WorkspaceEntryOut(BaseModel):
    """One profile in the switcher's list."""

    id: str
    label: str
    created_at: str
    is_active: bool = False
    has_master_resume: bool = False
    has_template: bool = False


class WorkspaceListResponse(BaseModel):
    """Response for `GET /api/workspaces` and the CRUD mutations that return a list."""

    entries: list[WorkspaceEntryOut] = Field(default_factory=list)
    active_id: str | None = None


class WorkspaceCreateRequest(BaseModel):
    """Body for `POST /api/workspaces`."""

    label: str
    #: When set, the new profile starts as a duplicate of this one's resume, template,
    #: template library, and calibration (never its LLM caches — those regenerate).
    copy_from: str | None = None


class WorkspaceRenameRequest(BaseModel):
    """Body for `PATCH /api/workspaces/{id}`."""

    label: str


class WorkspaceActivateResponse(BaseModel):
    """Everything the SPA needs to re-seed itself after a profile switch, in one call."""

    ok: bool = True
    active_id: str
    entries: list[WorkspaceEntryOut] = Field(default_factory=list)
    config: ConfigResponse
    settings: JobSettings
    template: TemplateInfoResponse


class VocabularyItemOut(BaseModel):
    """One spelling of a term, or one verb of a family."""

    value: str
    builtin: bool
    hidden: bool = False


class VocabularyEntryOut(BaseModel):
    """One dictionary term (with its other spellings) or one verb family."""

    kind: Literal["term", "family"]
    name: str
    builtin: bool
    hidden: bool = False
    items: list[VocabularyItemOut] = Field(default_factory=list)


class LibraryEffectiveOut(BaseModel):
    """Counts and a fingerprint of the composed table."""

    term_count: int = 0
    tag_alias_count: int = 0
    verb_count: int = 0
    fingerprint: str = ""


ProposalKindOut = Literal["tag_alias", "verb_family"]


class LibraryProposalOut(BaseModel):
    """One LLM-drafted addition awaiting approval. `target_exists` tells the UI whether
    approving adds a spelling to an existing term or creates a new term."""

    id: str
    kind: ProposalKindOut
    alias: str | None = None
    canonical: str | None = None
    verb: str | None = None
    family: str | None = None
    rationale: str = ""
    source: Literal["run", "manual"] = "manual"
    created_at: str = ""
    target_exists: bool = True


class LibraryStateResponse(BaseModel):
    """Response for `GET /api/libraries` and every mutating vocabulary route, so the
    Vocabulary page re-renders from what a mutation returns, never a second fetch."""

    entries: list[VocabularyEntryOut] = Field(default_factory=list)
    effective: LibraryEffectiveOut = Field(default_factory=LibraryEffectiveOut)
    #: Notes from composition (a user alias skipped because it would chain).
    diagnostics: list[str] = Field(default_factory=list)
    proposals: list[LibraryProposalOut] = Field(default_factory=list)
    #: Set only by `POST /api/libraries/proposals` when generation partially failed —
    #: that route still returns 200 rather than failing over an advisory feature.
    warning: str | None = None


VocabularyKind = Literal["term", "alias", "verb"]


class VocabularyAddRequest(BaseModel):
    """Body for `POST /api/libraries/additions`: a new term, a new spelling of `target`
    (a term), or a new verb in family `target`."""

    kind: VocabularyKind
    value: str = Field(max_length=120)
    target: str = Field(default="", max_length=120)


class VocabularyRemoveRequest(BaseModel):
    """Body for `POST /api/libraries/additions/remove` — the user's own entries only."""

    kind: VocabularyKind
    value: str


class VocabularyHideRequest(BaseModel):
    """Body for `POST /api/libraries/hidden` — hide or show again one built-in entry."""

    kind: VocabularyKind
    value: str
    hidden: bool = True


class ProposalGenerateRequest(BaseModel):
    """Body for `POST /api/libraries/proposals`. `jd_text` is optional context — the
    request's own gaps (near-miss terms, unclassified opening verbs) drive most of the
    prompt regardless."""

    jd_text: str = Field(default="", max_length=50_000)


class ProposalApproveRequest(BaseModel):
    """Body for `POST /api/libraries/proposals/approve`. `targets` optionally redirects
    an alias proposal (by id) to a different term than the one the model picked."""

    proposal_ids: list[str]
    targets: dict[str, str] = Field(default_factory=dict)


class ProposalRejectRequest(BaseModel):
    """Body for `POST /api/libraries/proposals/reject`. Rejected ids move to the
    workspace's `rejected` list so they are never re-proposed."""

    proposal_ids: list[str]


class ProfileGap(BaseModel):
    """One blank profile field that application forms ask for."""

    key: str
    label: str
    section: str
    path: str
    #: Stored applications whose last fill met this question with the field blank.
    seen_in: int = 0


class ApplicantProfileResponse(BaseModel):
    """Response for ``GET /api/applicant-profile``."""

    workspace_id: str | None = None
    profile: ApplicantProfile
    seeded: bool = False
    workday_password_set: bool = False
    #: Blank profile fields that forms ask for (`packet_profile_fields.profile_gaps`).
    gaps: list[ProfileGap] = Field(default_factory=list)
    #: Harmless answers used when the profile field is blank (`packet_profile_fields.DEFAULTS`).
    defaults: dict[str, str] = Field(default_factory=dict)
    #: What a blank field falls back to from the master resume, by profile attribute
    #: ("graduation_date" -> "June 2027"); the Profile page shows it inside the control.
    fallbacks: dict[str, str] = Field(default_factory=dict)
    #: Custom answers that restate a built-in field: question -> profile attribute.
    custom_answer_duplicates: dict[str, str] = Field(default_factory=dict)
    experience_summaries: dict[str, dict[str, Any]] = Field(default_factory=dict)


class ApplicantProfileUpdateRequest(BaseModel):
    """Body for ``PUT /api/applicant-profile``."""

    profile: ApplicantProfile


class ApplicationOut(BaseModel):
    """API view of one tracked application (``apply.store``)."""

    source: str
    source_job_id: str
    company: str
    role: str
    location: str = ""
    posting_url: str = ""
    final_url: str = ""
    ats: AtsKind = "unknown"
    sponsorship_ok: str = "Unknown"
    citizenship_required: str = "No"
    notes: str = ""
    status: ApplicationStatus = "discovered"
    status_history: list[StatusChange] = Field(default_factory=list)
    status_at: str = ""
    discovered_at: str = ""
    #: When the posting was published (`store_models.posted_date`); when ``posted_known`` is
    #: false this is the date it was found instead.
    posted_at: str = ""
    posted_known: bool = False
    jd_text_path: str | None = None
    screen: ScreenResult | None = None
    job_id: str | None = None
    reused_from_job_id: str | None = None
    fill: FillResult | dict[str, Any] | None = None
    error: str | None = None
    canonical_key: str = ""
    group_key: str = ""
    salary: str = ""
    duplicate_of: str | None = None
    eligibility_flags: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    group_size: int = 1
    otp_prompt: str | None = None
    archived_at: str | None = None
    preparation_eligible: bool = False
    preparation_reasons: list[str] = Field(default_factory=list)
    resume_review: dict | None = None
    #: Which retry `POST .../retry` would run (`daily_retry.retry_kind`), or None when the
    #: row has no retry path — the SPA shows and labels its Retry button from this.
    retry_kind: Literal["fetch", "prefilter", "tailor"] | None = None
    #: Short "why screened out" label for the Status column (`screen.screen_label`).
    screen_label: str | None = None
    #: How well the posting fits the student: tier A/B/C and each check (`apply/funnel/fit`).
    fit: dict | None = None
    #: What a row in the "Needs your review" table is waiting on (`store_views.review_summary`).
    review_summary: str | None = None
    #: LinkedIn/Indeed apply path recorded by the browser extension (`store_models.ApplyKind`).
    apply_kind: Literal["easy_apply", "external", "unknown"] = "unknown"
    #: A search-result card saved without its description (`store_models.Application.capture_stub`).
    capture_stub: bool = False
    #: What the posting guard removed from or flagged in the JD (`posting_guard`).
    posting_guard: GuardFindings | None = None
    #: Its alarms as sentences (`posting_guard.warnings`); empty for a clean posting.
    posting_warnings: list[str] = Field(default_factory=list)
    #: What happened after sending, voided events included (`outcomes`).
    outcome_events: list[OutcomeEvent] = Field(default_factory=list)
    #: What was sent each time (`attempts`), voided ones included.
    attempts: list[SubmissionAttempt] = Field(default_factory=list)
    #: Derived from the events and legacy statuses (`outcomes.hiring_progress`).
    hiring: HiringProgress = Field(default_factory=HiringProgress)
    #: What to send next, if anything (`followup_due.state`); the detail view only.
    follow_up: FollowUpState | None = None
    #: The row's other copy, on the home server or the laptop (`store_models.LinkState`).
    link: LinkState | None = None


class OutcomeRequest(BaseModel):
    """Record what happened after an application went out."""

    type: OutcomeType
    occurred_on: str | None = Field(default=None, max_length=10)
    note: str = Field(default="", max_length=2000)
    #: Who recorded it: the student in the app, or an assistant over MCP.
    source: Literal["manual", "mcp"] = "manual"


class OutcomeCorrection(BaseModel):
    """Correct an event (a replacement is recorded) or remove it (``void``)."""

    type: OutcomeType | None = None
    occurred_on: str | None = Field(default=None, max_length=10)
    note: str | None = Field(default=None, max_length=2000)
    void: bool = False


class ApplicationsListResponse(BaseModel):
    """Newest-first application rows plus per-status counts."""

    applications: list[ApplicationOut] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)
    total: int = 0


class ArchiveApplicationsRequest(BaseModel):
    application_ids: list[str] = Field(min_length=1, max_length=500)
    archived: bool


class ArchiveApplicationsResponse(BaseModel):
    updated: list[str] = Field(default_factory=list)
    errors: dict[str, str] = Field(default_factory=dict)


class ApplicationDetailResponse(BaseModel):
    """One application with optional packet and JD text when available."""

    application: ApplicationOut
    packet: dict[str, Any] | None = None
    jd_text: str | None = None
    #: Whether this row's ATS fill pastes the experience expansion
    #: (`preparation.needs_expansion`); other rows generate it only on request.
    expansion_needed: bool = False


class ApplicationStatusRequest(BaseModel):
    """Body for ``POST /api/applications/{source_job_id}/status``."""

    status: ApplicationStatus
    note: str = ""


class ApplicationNotesRequest(BaseModel):
    """Body for ``PUT /api/applications/{source_job_id}/notes`` (the detail page's Notes tab)."""

    notes: str = Field(default="", max_length=20_000)


class AnswerRequest(BaseModel):
    """Body for ``POST /api/jobs/{job_id}/answer``."""

    question: str = Field(min_length=1, max_length=4000)
    max_chars: int = Field(default=1500, ge=50, le=10_000)
    #: Extra facts the applicant typed; shown to the model and trusted by the claim guard.
    context: str = Field(default="", max_length=4000)
    #: Draw on the whole master resume and safe profile fields, not just this run's bullets.
    full_resume: bool = False
    #: Skip the answer cache and draft afresh.
    regenerate: bool = False


class AnswerResponse(BaseModel):
    """Guarded free-text answer for one ATS question."""

    answer: str
    offenders: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    source: str
    model: str


class BrowserStatusResponse(BaseModel):
    """Reachability of the configured host browser's CDP endpoint."""

    reachable: bool
    browser: str = ""
    user_agent: str = ""
    error: str = ""
    cdp_url: str = ""
    #: ``ready`` = reachable; ``idle`` = the app will start it when needed;
    #: ``unavailable`` = it can't be started (``reason`` says why).
    state: Literal["ready", "idle", "unavailable"] = "unavailable"
    reason: str = ""
    #: Whether the app may start the browser itself (false in Docker / relay mode).
    can_launch: bool = False
    #: True only in the Docker image: the UI shows the manual launch flag there.
    docker: bool = False
    installed: dict[str, bool] = Field(default_factory=dict)
    selected: Literal["edge", "chrome", "comet"] | None = None
    #: The browser the app would start now (the selection, or the automatic pick).
    resolved: Literal["edge", "chrome", "comet"] | None = None


class ApplyOperationRequest(BaseModel):
    """Start one explicit Apply-page stage using a captured settings snapshot."""

    action: Literal["find", "prepare", "fill"]
    fill_mode: Literal["initial", "continue", "reopen"] = "initial"
    force_prepare: bool = False
    application_ids: list[str] = Field(default_factory=list, max_length=500)
    limit: int | None = Field(default=None, ge=1, le=500)
    #: One-off posting-age window for Find; ``None`` uses the saved ``max_age_days``.
    max_age_days: int | None = Field(default=None, ge=0, le=365)
    dry_run: bool = False
    auto_submit: bool = False
    blocker_mode: Literal["pause", "continue"] = "continue"
    model_provider: ModelProvider
    model_name: str = Field(min_length=1, max_length=200)
    model_selection: ModelSelection | None = None


class ApplyOperationControlRequest(BaseModel):
    """Control a running or paused Apply operation. ``retry_now`` and ``leave`` act on
    one application waiting to come back (``application_id``)."""

    action: Literal["pause", "resume", "skip", "cancel", "retry_now", "leave"]
    application_id: str = ""


class ApplyOperationResponse(BaseModel):
    """Persistent progress for one Find, Prepare, or Fill operation."""

    operation_id: str
    action: Literal["find", "prepare", "fill", "inspect", "correct"]
    state: str
    application_ids: list[str] = Field(default_factory=list)
    in_flight: list[dict[str, Any]] = Field(default_factory=list)
    current_application_id: str = ""
    current_job_id: str = ""
    current_label: str = ""
    stage: str = ""
    message: str = ""
    processed: int = 0
    total: int = 0
    #: Measured source/posting phase counts; absent on older operations.
    find_progress: dict[str, Any] | None = None
    completed: int = 0
    blocked: int = 0
    failed: int = 0
    submitted: int = 0
    started_at: str = ""
    updated_at: str = ""
    heartbeat_at: str = ""
    current_step: int = 0
    current_step_id: str = ""
    current_step_number: int = 0
    current_action_id: str = ""
    current_action_label: str = ""
    current_field_label: str = ""
    action_started_at: str = ""
    last_activity_at: str = ""
    application_started_at: str = ""
    application_deadline_at: str = ""
    ready_for_review: int = 0
    needs_input: int = 0
    attention: list[AttentionItem] = Field(default_factory=list)
    finished_at: str = ""
    effective_model: str = ""
    auto_submit: bool = False
    blocker_mode: Literal["pause", "continue"] = "continue"
    events: list[dict[str, Any]] = Field(default_factory=list)
    excluded: dict[str, list[str]] = Field(default_factory=dict)
    #: Applications this operation still owns (pending, in flight or waiting to come
    #: back); another batch cannot take them.
    held_ids: list[str] = Field(default_factory=list)
    #: Stuck fills waiting to come back (`come_back.WaitingItem`).
    waiting: list[dict[str, Any]] = Field(default_factory=list)


class ReviewCorrectionRequest(BaseModel):
    snapshot_id: str
    field_id: str
    expected_state_hash: str
    value: str | None = None
    option_ids: list[str] = Field(default_factory=list)
    idempotency_key: str


class DailyStatusResponse(BaseModel):
    """Progress snapshot for ``GET /api/applications/daily-status``."""

    running: bool = False
    phase: str = "idle"
    source_id: str = ""
    current: str = ""
    processed: int = 0
    total: int = 0
    dry_run: bool = False
    fetch_only: bool = False
    started_at: str = ""
    finished_at: str = ""
    date: str = ""
    summary: dict[str, Any] | None = None
    #: `apply.scheduler.status()`: last/next scheduled run, today's miss, bad time.
    scheduler: dict[str, Any] | None = None


class CoverLetterFieldOut(BaseModel):
    """One line the cover letterhead can show: a contact field or a custom line."""

    id: str
    label: str
    #: False when the resume has no value for it (it would print nothing).
    has_value: bool = True


class CoverLetterSettingsResponse(BaseModel):
    """`GET`/`PUT /api/cover-letter/settings`: the saved settings plus the letterhead
    lines there are to choose from."""

    settings: CoverSettings
    fields: list[CoverLetterFieldOut] = Field(default_factory=list)
    #: An own letter is uploaded (`config.COVER_OWN_PATH`); `settings.design` says whether
    #: it is the one in use.
    own_letter: bool = False
