"""Shared fixtures across the test suite.

`_no_workspace_bootstrap` exists because `web/app.py`'s FastAPI lifespan calls
`workspace.bootstrap()` on startup, and `TestClient(app)` used as a context manager
(the pattern every `tests/web/` test uses) runs that lifespan. Without this stub,
`bootstrap()` would fire after each test's own `monkeypatch.setattr(config, ...)`
calls and clobber them — and on a developer's machine, with no other path
monkeypatched yet, it would migrate the real `data/` and `templates/` trees the very
first time any test imports `web.app`. Every existing test monkeypatches `config`'s
path globals directly and expects them to stick, which only holds as long as
`set_active_workspace` (bootstrap's only way of changing them) is never actually
called during collection or a bare test run.

`_isolated_libraries` exists for the same class of reason. `libraries.store_root()`
resolves under `config.DATA_ROOT`, which most tests never monkeypatch — without the
redirect, a bare test run on a developer machine would read *that developer's own*
approved packs and make `test_config.py::test_alias_hit` fail for a reason invisible
in the diff. It also resets `config.TAG_ALIASES` / `config.VERB_FAMILIES` (rebindable
module globals that `libraries` can reassign) so no test leaks its own library state
into the next one.

`_pinned_calibration` is the same reasoning again, applied to fit constants: without
it, a test asserting on rendered/estimated line counts would pass or fail depending on
whether *this* machine's `data/calibration/<backend>.json` happens to exist and what it
measured — invisible in the diff, and the exact failure mode a real corrupted
calibration file (`chars_per_line: 20`, see `docs/notes/fit-and-calibration.md`) produced before
anyone noticed. Pinned to the built-in fallback pair specifically, so the numbers a
test sees match what a fresh checkout with no calibration file at all would compute.

`built_template` (below) exists so tests needing a real, renderable tagged template
never depend on `config.DEFAULT_TEMPLATE_PATH` — a developer's own upload, which may
not exist at all on a clean checkout or in CI, and previously forced several tests in
`tests/document/test_render.py` into a conditional `pytest.skip`. `tests/fixtures.py` holds the
synthetic DOCX/`MasterResume` builders this fixture and the tests that use it share.

`_isolated_template_paths` closes a gap the same shape as `_isolated_libraries`, found
while building `built_template`: `render.build_context`/`template_profile.active_layout`
read `config.TEMPLATE_PROFILE_PATH` from disk whenever a caller does not pass an
explicit `layout=`, and on a developer machine that path is real — on this one, a stale
pre-workspace `templates/template_profile.json` with `enabled.projects: False`, which
made a synthetic project fixture render as empty for a reason invisible in the diff.
`DEFAULT_TEMPLATE_PATH`/`BASELINE_TEMPLATE_PATH` are redirected alongside it for the
same reason, even though every test migrated in this pass passes `template=` (or
`built_template`) explicitly: the failure mode this fixture prevents is a *future* test
that forgets to, silently reading whatever a developer's own `templates/` happens to
hold instead of failing closed.
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path

# Before any `resume_tailor` import: `config`'s root folders are resolved at import time. A
# worker thread that outlives its test runs after that test's `monkeypatch` of the paths is
# undone, and would otherwise write into the checkout's real `output/` or `data/` (one
# created a whole `default` profile there). Overridden, not setdefault: a developer's own
# RESUME_TAILOR_*_DIR must never receive test artifacts either.
_TEST_ROOT = Path(tempfile.mkdtemp(prefix="rt-test-"))
atexit.register(shutil.rmtree, _TEST_ROOT, ignore_errors=True)
for _name in ("data", "templates", "output"):
    (_TEST_ROOT / _name).mkdir()
    os.environ[f"RESUME_TAILOR_{_name.upper()}_DIR"] = str(_TEST_ROOT / _name)
os.environ.pop("RESUME_TAILOR_CACHE_DIR", None)
# The app log is on by default; the suite must never write one either.
os.environ.setdefault("RESUME_TAILOR_LOG_DIR", "off")
# Never the developer's keychain or data/secrets.enc: an in-memory store per test.
os.environ["RESUME_TAILOR_SECRETS_BACKEND"] = "memory"
# TestClient sends `Host: testserver` (the MCP tests `test`); the session token is off unless a test sets it.
os.environ["RESUME_TAILOR_ALLOWED_HOSTS"] = "testserver,test"
os.environ.pop("RESUME_TAILOR_TOKEN", None)
# Never start a real browser from a test that finds the debug port closed.
os.environ["RESUME_TAILOR_BROWSER_LAUNCH"] = "off"

import pytest  # noqa: E402

from resume_tailor import accounts, app_settings, config, workspace  # noqa: E402
from resume_tailor.accounts import acting  # noqa: E402
from resume_tailor.accounts import store as account_store  # noqa: E402
from resume_tailor.apply.forms import form_guards, submit_guard  # noqa: E402
from resume_tailor.apply.funnel import scheduler  # noqa: E402
from resume_tailor.content import bullet_tags, libraries, style  # noqa: E402
from resume_tailor.document import template_analyze, template_build  # noqa: E402
from resume_tailor.infra import secret_store  # noqa: E402
from resume_tailor.pipeline import tag_infer  # noqa: E402
from resume_tailor.web import extension as web_extension  # noqa: E402
from resume_tailor.web import skill_refresh  # noqa: E402
from resume_tailor.web.app import app as web_app  # noqa: E402
from tests.fixtures import _docx_bytes, _full_featured_resume  # noqa: E402

#: The real one, for a test that needs whole profiles on a throwaway folder.
REAL_BOOTSTRAP = workspace.bootstrap
#: The process's context before any test.
_FIRST_CONTEXT = config._DEFAULT

_real_lifespan = web_app.router.lifespan_context


@asynccontextmanager
async def _lifespan_to_its_end(app):
    """The app's own start and stop, then wait for the threads it only tells to stop: a late
    one would load a person with the next test's paths, and on a desktop make that the
    profile of every later test."""
    async with _real_lifespan(app) as state:
        yield state
    for thread in threading.enumerate():
        if thread.name in ("housekeeping", "apply-scheduler", "mail-sync"):
            thread.join(timeout=30)


web_app.router.lifespan_context = _lifespan_to_its_end


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup():
    """Every test starts from that first context, whatever the one before it left behind."""
    config._DEFAULT = _FIRST_CONTEXT


@pytest.fixture(autouse=True)
def _no_workspace_bootstrap(monkeypatch):
    monkeypatch.setattr(workspace, "bootstrap", lambda **kwargs: None)


@pytest.fixture(autouse=True)
def _no_skill_inference(monkeypatch):
    """No model call for inferred bullet skills, and no background refresh thread after a
    save. `tests/pipeline/test_tag_infer.py` restores the real `infer` behind a fake client."""
    monkeypatch.setattr(tag_infer, "infer", lambda texts, preferred=(): {})
    monkeypatch.setattr(skill_refresh, "schedule", lambda resume: None)


@pytest.fixture(autouse=True)
def _isolated_libraries(tmp_path, monkeypatch):
    """Redirect every store `libraries.py` reads from, and reset the resolved tables.

    `store_root()` (the central pack store) is monkeypatched directly rather than via
    `config.DATA_ROOT`, since that is how `libraries.py` itself resolves it.
    `config.LIBRARIES_PATH` is redirected the same way every other test monkeypatches
    `config.SETTINGS_PATH` / `config.MASTER_RESUME_PATH` — a dedicated global, not
    derived from `DATA_DIR`, so this cannot affect tests that rely on the real master
    resume at its own separately-set path.
    """
    monkeypatch.setattr(libraries, "store_root", lambda: tmp_path / "libraries")
    bullet_tags.clear()
    paths = {
        **config._DEFAULT.paths,
        "LIBRARIES_PATH": tmp_path / "workspace_data" / "libraries.json",
        "SETTINGS_PATH": tmp_path / "workspace_data" / "settings.json",
    }
    monkeypatch.setattr(config, "_DEFAULT", replace(config._DEFAULT, paths=paths, guidance=None))
    libraries.reset()
    yield
    libraries.reset()


@pytest.fixture(autouse=True)
def _isolated_server_link(tmp_path, monkeypatch):
    """No test reads (or overwrites) this machine's real home-server connection."""
    from resume_tailor.link import settings as link_settings

    monkeypatch.delenv("RESUME_TAILOR_ROLE", raising=False)
    monkeypatch.setattr(link_settings, "_path", lambda: tmp_path / link_settings.FILENAME)


@pytest.fixture(autouse=True)
def _isolated_app_settings(tmp_path, monkeypatch):
    """App-wide AI settings live under `config.DATA_ROOT`; never the developer's own."""
    monkeypatch.setattr(app_settings, "path", lambda: tmp_path / "ai_settings.json")


@pytest.fixture(autouse=True)
def _fresh_secret_store():
    """A new, empty in-memory secret store for every test."""
    secret_store.reset_backend()
    yield
    secret_store.reset_backend()


@pytest.fixture(autouse=True)
def _reset_style():
    """Clear per-run style overrides so one test cannot leak into the next."""
    style.activate(rewrite=None, expand=None)
    yield
    style.activate(rewrite=None, expand=None)


@pytest.fixture(autouse=True)
def _pinned_calibration(monkeypatch):
    """Pin fit-constant globals to the built-in fallback pair for every test."""
    calibration = (config._FALLBACK_CHARS_PER_LINE, config._FALLBACK_LINES_PER_PAGE, "fallback", None)
    monkeypatch.setattr(config, "_DEFAULT", replace(config._DEFAULT, calibration=calibration))


@pytest.fixture(autouse=True)
def _isolated_apply_paths(tmp_path, monkeypatch):
    """Redirect apply-funnel paths so tests never touch a developer's applications.json
    or the per-source run status a daily run records."""
    apply_dir = tmp_path / "apply_workspace"
    apply_dir.mkdir(exist_ok=True)
    paths = {**config._DEFAULT.paths,
             "APPLICATIONS_PATH": apply_dir / "applications.json",
             "APPLICANT_PROFILE_PATH": apply_dir / "applicant_profile.json",
             "APPLICATIONS_OUTPUT_DIR": apply_dir / "applications_out",
             "SOURCE_STATUS_PATH": apply_dir / "source_status.json"}
    monkeypatch.setattr(config, "_DEFAULT", replace(config._DEFAULT, paths=paths))


@pytest.fixture(autouse=True)
def _isolated_resolver_choices(tmp_path, monkeypatch):
    """Per-test store of the resolver's remembered choices: one test's model answer must
    not be replayed into another (`CACHE_DIR` is shared by the whole session)."""
    from resume_tailor.apply.answers import hybrid_resolver

    monkeypatch.setattr(hybrid_resolver, "_choices_path", lambda: tmp_path / "resolver-choices.json")


@pytest.fixture(autouse=True)
def _no_answer_harvest(monkeypatch):
    """Never read a real browser tab or start the background pass: a thread outliving
    its test would see the developer's own store and browser."""
    from resume_tailor.apply.funnel import answer_harvest

    monkeypatch.setattr(answer_harvest, "collect", lambda _application_id: 0)
    monkeypatch.setattr(answer_harvest, "watch", lambda _application_id: None)


@pytest.fixture(autouse=True)
def _no_tab_closing(monkeypatch):
    """Never close a real tab: the developer's own fill browser listens on the default
    debugging port. `test_browser_cdp.py` tests the real function with a faked httpx."""
    from resume_tailor.apply.driver import browser

    monkeypatch.setattr(browser, "close_target", lambda _target_id: False)


@pytest.fixture(autouse=True)
def _isolated_submit_guard(tmp_path, monkeypatch):
    """Keep the pause switch, blocked hosts and extension pairings per test; never sleep."""
    monkeypatch.setattr(submit_guard, "pause_path", lambda: tmp_path / "automation.json")
    monkeypatch.setattr(submit_guard, "_sleep", lambda _seconds: None)
    submit_guard.reset()
    form_guards.reset_hosts()
    monkeypatch.setattr(web_extension, "store_path", lambda: tmp_path / "extensions.json")
    web_extension.reset()
    yield
    submit_guard.reset()
    form_guards.reset_hosts()
    web_extension.reset()


@pytest.fixture(autouse=True)
def _isolated_template_paths(tmp_path, monkeypatch):
    """Redirect the template path globals to nonexistent temp paths by default.

    A test that genuinely needs a specific value still monkeypatches these itself
    (`tests/web/`/`test_workspace.py` already do) — those patches win, since they run
    after this one.
    """
    paths = {**config._DEFAULT.paths,
             "TEMPLATE_PROFILE_PATH": tmp_path / "no-such-profile.json",
             "DEFAULT_TEMPLATE_PATH": tmp_path / "no-such-template.docx",
             "BASELINE_TEMPLATE_PATH": tmp_path / "no-such-baseline.docx",
             "COVER_TEMPLATE_PATH": tmp_path / "no-such-cover-template.docx",
             "COVER_TEMPLATE_META_PATH": tmp_path / "no-such-cover-meta.json",
             "COVER_SETTINGS_PATH": tmp_path / "no-such-cover-settings.json",
             "COVER_OWN_PATH": tmp_path / "no-such-cover-own.docx"}
    paths["CALIBRATION_DIR"] = tmp_path / "calibration"
    monkeypatch.setattr(config, "_DEFAULT", replace(config._DEFAULT, paths=paths))


@pytest.fixture(autouse=True)
def _isolated_model_queue(tmp_path, monkeypatch):
    from resume_tailor.infra import model_queue

    monkeypatch.setattr(model_queue, "settings_path", lambda: tmp_path / "model_queue.json")
    monkeypatch.setattr(model_queue, "queue", model_queue.RequestQueue())


@pytest.fixture(autouse=True)
def _isolated_job_files(tmp_path, monkeypatch):
    """Queued tailoring jobs are saved under `config.DATA_DIR`, and startup runs what it
    finds there: never the developer's own, and never left behind in the checkout."""
    from resume_tailor.infra import server_lock
    from resume_tailor.web import job_store

    monkeypatch.setattr(server_lock, "claim", lambda: True)  # no lock file in `data/`
    monkeypatch.setattr(
        job_store, "folder", lambda workspace_id: tmp_path / "tailor_queue" / (workspace_id or "_")
    )


@pytest.fixture(autouse=True)
def _isolated_pay_data(tmp_path, monkeypatch):
    """Imported pay data is app-wide (`DATA_ROOT/pay_data`); keep it per test."""
    from resume_tailor.research import pay_import

    monkeypatch.setattr(pay_import, "datasets_dir", lambda: tmp_path / "pay_data")


@pytest.fixture(autouse=True)
def _isolated_company_research(tmp_path, monkeypatch):
    """Company research is app-wide (`DATA_ROOT/company_research`); keep it per test."""
    from resume_tailor.research import company_store

    monkeypatch.setattr(company_store, "research_dir", lambda: tmp_path / "company_research")


@pytest.fixture(autouse=True)
def _isolated_evidence(tmp_path, monkeypatch):
    """`evidence.json` sits beside the master resume, which some tests leave pointing at
    the checkout's `data/`; keep it per test."""
    from resume_tailor.content import evidence_store

    monkeypatch.setattr(evidence_store, "path", lambda: tmp_path / "evidence.json")


@dataclass(frozen=True)
class Account:
    """One person on the `on_server` home server, and what their laptop app sends."""

    id: str
    headers: dict[str, str]


@pytest.fixture
def on_server(tmp_path, monkeypatch):
    """Run this test on a home server, as one person with an account.

    Ask for it before fixtures that patch `config` paths: patched earlier, they would
    belong to the desktop and not to this person.
    """
    monkeypatch.setattr(config, "_ROOTS", {
        name: tmp_path / "server" / name.split("_")[0].lower() for name in config._ROOT_NAMES
    })
    monkeypatch.setenv("RESUME_TAILOR_ROLE", "server")
    # A test that only pretends to start a nightly run never gives its turn back.
    monkeypatch.setattr(scheduler, "_TURN", threading.Lock())
    person = account_store.add_person("Ann", "admin")
    code = account_store.issue(person.id, "laptop")
    with accounts.acting_as(person.id):
        yield Account(person.id, {"X-RT-Token": code})
    acting.forget(person.id)
    # Before `monkeypatch` puts the patched paths back: they belong to the desktop again.
    os.environ.pop("RESUME_TAILOR_ROLE", None)


@pytest.fixture(scope="session")
def built_template(tmp_path_factory) -> Path:
    """Build the tagged template from `tests.fixtures._full_featured_resume` once for
    the whole session. `analyze_docx`/`build_from_profile` are pure functions of their
    explicit path/bytes arguments — neither touches `config`'s path globals — so the
    result is safe to reuse across every test rather than rebuilding it per test.
    """
    tmp_dir = tmp_path_factory.mktemp("built_template")
    src = tmp_dir / "original_export.docx"
    src.write_bytes(_docx_bytes(_full_featured_resume))
    result = template_analyze.analyze_docx(raw=src.read_bytes())
    assert result.ready, f"synthetic fixture failed to analyze cleanly: {result.issues}"
    dst = tmp_dir / "main_template.docx"
    template_build.build_from_profile(src, dst, result.suggested_profile)
    return dst


@pytest.fixture(autouse=True)
def _pinned_recency_today(monkeypatch):
    """Pin "today" for `selection.entry_recency` so rankings never drift with the calendar."""
    monkeypatch.setattr(config, "RECENCY_TODAY", "2026-09")
