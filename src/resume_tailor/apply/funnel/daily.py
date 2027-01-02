"""Daily discover → screen → tailor orchestration for the apply funnel (never submits)."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from contextlib import contextmanager

from resume_tailor import config, workspace
from resume_tailor.accounts import permissions
from resume_tailor.apply.discovery import source_rows
from resume_tailor.apply.funnel import store, store_models, store_views
from resume_tailor.content import bullet_tags, data, evidence_store
from resume_tailor.content.data import MasterResume
from resume_tailor.pipeline import tag_infer
from resume_tailor.web import skill_refresh
from resume_tailor.web.job_routing import model_routing
from resume_tailor.web.jobs import get_queue
from resume_tailor.web.schemas import ApplySettings, JobSettings

from . import daily_batch, daily_progress, daily_retry, daily_row_run, daily_rows, scheduler


@contextmanager
def registry_edit_idle():
    """Hold the daily-run gate while changing application archive state."""
    if not daily_progress._DAILY_LOCK.acquire(blocking=False):
        raise RuntimeError("Another Apply workflow is running")
    try:
        yield
    finally:
        daily_progress._DAILY_LOCK.release()


def recover_orphaned_tailoring() -> int:
    """Mark ``tailoring`` rows whose tailor job no longer exists as ``tailor_failed``.

    The job queue brings its own jobs back first (`JobQueue.restore`), and their rows are
    left alone. A row without one (stopped before its job was queued) would otherwise show
    "tailoring" forever. Returns the count.
    """
    queue = get_queue()
    recovered = 0
    for app in store_views.list_applications(status="tailoring", limit=None):
        if store.taken(app) or (app.job_id and queue.get(app.job_id) is not None):
            continue
        note = "Tailoring was interrupted by a server restart; prepare again"
        store.set_status(app, "tailor_failed", note=note)
        app.error = note
        store.upsert(app)
        recovered += 1
    return recovered


#: Statuses whose retained browser tab and fill report survive a Prepare again.
RETAINED_TAB_STATUSES = frozenset({"awaiting_review", "awaiting_otp"})


def sync_run_coverage() -> int:
    """Copy each tailored row's run-report coverage onto the row; returns rows changed.

    Covers rows tailored before finished runs updated their row (`adopt_run_coverage`).
    Idempotent and cheap: one small file read per row with a run.
    """
    changed = 0
    for app in store.load_all().values():
        if store.taken(app):
            continue
        if app.job_id and daily_rows.adopt_run_coverage(app, daily_rows.run_coverage(app.job_id)):
            store.upsert(app)
            changed += 1
    return changed


def _heal_missing_expansion(app, settings: ApplySettings):
    """Write the one artifact a finished run lacks instead of re-tailoring it.

    Runs made outside Apply skip expansion by default; re-tailoring the whole run for
    it would cost every pipeline call again, where this costs one expand call. Any
    failure falls through to the normal full Prepare.
    """
    from resume_tailor.apply.funnel import preparation
    from resume_tailor.web import job_followups

    # Any failure leaves the run as it was; the full Prepare below still recovers it.
    with contextlib.suppress(Exception):
        job_followups.generate_expansion(app.job_id)
    return preparation.check(
        app, require_acknowledgement=False,
    )


def _resume_skills(resume: MasterResume, job_defaults: JobSettings) -> list[str]:
    """The resume's skills as a tailor job computes them, inferred skills included.

    Screening extracts the JD with this list as `known_tags`, which is part of the
    extraction's cache key. A list without inferred skills missed the tailor job's cache,
    so the posting was read twice and the Apply row and run report could count different
    must-haves. Inference runs under the Light routing a tailor job uses (its cache is
    per model), after any refresh a resume save started. The inferred skills are passed
    explicitly, never installed, because tailor jobs run beside the screen threads.
    """
    skill_refresh.wait_idle(config.active_workspace_id(), timeout=skill_refresh.JOIN_TIMEOUT_S)
    profile, overrides, effort = model_routing(job_defaults)
    with config.pinned(profile, overrides=overrides, effort=effort):
        inference = tag_infer.ensure(resume, preferred=bullet_tags.known_terms(resume, {}))
    return bullet_tags.known_terms(resume, evidence_store.with_matching(resume, inference.skills))


def prepare_application(
    source_job_id: str,
    *,
    settings: ApplySettings,
    on_progress: Callable[[str], None] | None = None,
    force_prepare: bool = False,
    on_job: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> store_models.Application:
    """Prepare one selected application through the existing fetch/screen/tailor path.

    ``on_job`` is called with the tailor job's id as soon as it is queued, so the Apply
    page can show that job's own progress inside the current item. ``should_stop``
    (Pause/Cancel) ends the attempt early: the row is put back exactly as it was and
    `daily_row_run.PrepareInterrupted` propagates.
    """
    app = store.get(source_job_id)
    if app is None:
        raise KeyError(f"unknown application {source_job_id!r}")
    if app.archived_at:
        raise RuntimeError("cannot prepare an archived application")
    if app.status in store_models.TERMINAL_STATUSES:
        raise RuntimeError(f"cannot prepare terminal application {app.status!r}")
    if app.capture_stub:
        # LinkedIn/Indeed are never fetched server-side; the description arrives when
        # the user opens the job with the browser extension installed.
        raise RuntimeError(
            "This job has no description yet. Open it on the job board with the "
            "ResumeTailor extension installed to capture it."
        )
    from resume_tailor.apply.funnel import preparation

    force_prepare = force_prepare or store.taken(app)
    existing_preparation = preparation.check(
        app, require_acknowledgement=False,
    )
    if existing_preparation.reasons == ["missing_expansion"] and not force_prepare:
        existing_preparation = _heal_missing_expansion(app, settings)
    if app.status == "ready" and existing_preparation.eligible and not force_prepare:
        return app
    previous = app.model_copy(deep=True)
    refresh_artifacts = force_prepare or not existing_preparation.eligible

    raw = workspace.load_settings()
    job_defaults = settings._job_defaults or JobSettings.model_validate(raw["defaults"])
    resume = data.load()
    known_tags = _resume_skills(resume, job_defaults)
    row = source_rows.SourceRow(
        company=app.company,
        role=app.role,
        location=app.location,
        application_link=app.posting_url or app.final_url or None,
        source_id=app.source,
        job_id=app.source_job_id,
        age=f"{app.age_days}d" if app.age_days is not None else "0d",
        salary=app.salary,
        flags=list(app.eligibility_flags),
    )
    if app.status != "discovered":
        store.set_status(app, "discovered", note="prepare selected")
        store.upsert(app)
    summary = daily_progress.DailySummary(date=daily_rows._today())
    log_path = daily_rows._log_path(daily_rows._today())
    log = on_progress or (lambda _message: None)
    try:
        daily_row_run._process_one(
            row,
            settings=settings,
            job_defaults=job_defaults,
            resume=resume,
            known_tags=known_tags,
            allow_browser=True,
            dry_run=False,
            log_path=log_path,
            log=log,
            summary=summary,
            index=store.build_index(),
            force_tailor=refresh_artifacts,
            on_job=on_job,
            should_stop=should_stop,
        )
    except daily_row_run.PrepareInterrupted:
        store.restore(previous)
        raise
    except Exception as exc:
        daily_rows._settle_failed_prepare(previous, source_job_id, error=str(exc))
        raise
    # A link that now resolves to a requisition another row holds leaves this one behind.
    store.fold_stranded()
    prepared = store.get(source_job_id)
    assert prepared is not None
    if refresh_artifacts and prepared.status != "ready":
        daily_rows._settle_failed_prepare(previous, source_job_id)
        raise RuntimeError(f"Prepare again failed: {prepared.error or prepared.status}")
    # Only a live hand-off (a tab the user may be working in) survives a refresh. An old
    # ``fill_failed`` describes the previous packet, so the fresh one starts ``ready``.
    if previous.fill and previous.status in RETAINED_TAB_STATUSES:
        prepared.fill = previous.fill
        store.set_status(
            prepared, previous.status, note="Prepared artifacts refreshed; review tab retained"
        )
        store.upsert(prepared)
    return prepared


def run_daily(
    *,
    settings: ApplySettings | None = None,
    limit: int | None = None,
    dry_run: bool = False,
    allow_browser: bool = True,
    fetch_only: bool = False,
    log: Callable[[str], None] = print,
    on_progress: daily_progress.ProgressCallback | None = None,
    should_cancel: Callable[[], bool] = lambda: False,
    first_try_at: str | None = None,
) -> daily_progress.DailySummary:
    """Execute one discover → fetch → screen → tailor pass over this run's new postings.

    Never fills or submits: autofill and auto-submit happen only from Fill. Applications
    already known (e.g. found by an earlier Find jobs) are left for the user to Prepare.
    ``fetch_only`` (Find jobs) stops each row after the JD fetch and no-LLM prefilter.
    ``should_cancel`` is checked before each source and each posting (audit #24): what
    finished stays, the rest is left for the next pass, and ``reason`` says "cancelled".
    ``first_try_at`` is set when a restart cut today's run short and this is its second
    try: the postings added since then count towards the daily limit.
    Idempotent on known ids."""
    permissions.check("job_search")
    access = permissions.current()
    if not daily_progress._DAILY_LOCK.acquire(blocking=False):
        return daily_progress.DailySummary(
            already_running=True, date=daily_rows._today(), reason="already running"
        )

    date = daily_rows._today()
    summary = daily_progress.DailySummary(date=date)
    log_file = daily_rows._log_path(date)
    summary.log_path = str(log_file)
    daily_progress._progress_set(
        running=True,
        phase="discovering",
        source_id="",
        current="",
        processed=0,
        total=0,
        dry_run=dry_run,
        fetch_only=fetch_only,
        started_at=daily_rows._now_iso(),
        finished_at="",
        date=date,
        summary=summary,
    )

    try:
        raw = workspace.load_settings()
        job_defaults = (
            settings._job_defaults if settings is not None and settings._job_defaults is not None
            else JobSettings.model_validate(raw["defaults"])
        )
        apply_settings = settings if settings is not None else job_defaults.apply

        if settings is None and not apply_settings.enabled:
            summary.skipped = True
            summary.reason = "apply disabled"
            daily_rows._append_log(log_file, "skipped: apply disabled in settings", log)
            return summary
        settings = apply_settings

        resume = data.load()
        known_tags = _resume_skills(resume, job_defaults)

        try:
            from resume_tailor.apply.discovery import ats_api

            ats_api.clear_ashby_cache()
        except Exception:  # noqa: BLE001
            pass

        daily_rows._append_log(log_file, f"=== daily run {date} ===", log)
        ranked = access is not None and not fetch_only and not dry_run
        plan = daily_rows.NightlyPlan.resume(first_try_at) if ranked else None
        if plan is None:
            all_new = daily_batch._discover_new_rows(
                settings, summary=summary, log_file=log_file, log=log,
                on_progress=on_progress, should_cancel=should_cancel,
            )
            cap = limit if limit is not None else settings.max_new_per_day
            if ranked:
                # The default is 40, four candidates per usual place. Even a very
                # large personal setting must not cost the server more than 100 reads.
                cap = max(0, min(cap, 100))
            elif first_try_at:
                cap = max(0, cap - daily_rows.added_since(first_try_at))
            to_process = daily_batch._rows_to_process(all_new, cap=cap)
            if ranked:
                plan = daily_rows.NightlyPlan(
                    started_at=first_try_at or scheduler.load_state().get("first_try_at")
                    or daily_rows._now_iso(), rows=to_process,
                )
                plan.save()
        else:
            to_process = plan.rows
            summary.new_rows = len(to_process)

        daily_progress._progress_set(
            phase="processing", source_id="", current="", processed=0, total=len(to_process),
        )
        if plan is not None:
            daily_batch.best_fits(
                plan, limit=access.nightly_limit, settings=settings, job_defaults=job_defaults,
                resume=resume, known_tags=known_tags, log_file=log_file, log=log,
                summary=summary, should_cancel=should_cancel,
            )
        else:
            daily_batch._process_rows(
                to_process, settings=settings, job_defaults=job_defaults, resume=resume,
                known_tags=known_tags, allow_browser=allow_browser, dry_run=dry_run,
                fetch_only=fetch_only, log_file=log_file, log=log, summary=summary,
                index=store.build_index(), on_progress=on_progress, should_cancel=should_cancel,
            )
        daily_progress._progress_set(processed=len(to_process), current="")
        if not dry_run and not should_cancel():
            daily_progress._progress_set(current="Re-reading postings that needed the browser")
            moved = daily_retry.refetch_stuck(
                should_cancel=should_cancel,
                log=lambda line: daily_rows._append_log(log_file, line, log),
            )
            daily_progress._progress_set(current="")
            daily_rows._append_log(log_file, f"refetch moved={moved}", log)
        if should_cancel():
            summary.reason = "cancelled"
        if not dry_run:
            store.fold_stranded()

        daily_rows._append_log(
            log_file,
            f"done processed={summary.processed} ready={summary.ready} reused={summary.reused}",
            log,
        )
        return summary
    finally:
        daily_progress._progress_set(
            running=False,
            phase="done",
            source_id="",
            current="",
            finished_at=daily_rows._now_iso(),
            summary=summary,
        )
        daily_progress._DAILY_LOCK.release()
