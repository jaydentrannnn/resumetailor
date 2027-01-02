# web/ — HTTP API + job queue (front door, not a second pipeline)

The SPA, the MCP server (`mcp_server/`, a thin httpx client over this API) and the browser
extension all go through here. Decision log: `docs/notes/web-ui-and-mcp.md` (grep it);
workspaces: `docs/REFERENCE.md` §2.

This file is mirrored byte-for-byte by `AGENTS.md` beside it: edit both together with the
same text (`tests/tooling/test_agent_docs.py` enforces it).

## Rules specific to this package

- **Single process is a hard requirement.** Workspaces rebind `config` module globals. Jobs
  run concurrently (up to `max_concurrent_jobs`), each inside its own `config.RunContext`;
  per-run state lives there, never in a module global (`bullet_tags` annotation included).
  Code outside a job that reads match tags passes the cached inference explicitly
  (`skill_refresh.cached_inference`) instead of reading whatever a job last installed.
- **`config._ACTIVE` is populated only by `job_tailor_run.py`'s runner.** A route calling an LLM
  outside a job uses `job_routing.pinned_role("light")` for app tools or `"heavy"` for
  application answers. This uses saved app-wide selections without repointing a running job.
  Regenerated cover letters/expansion pin the saved run's connection snapshots instead.
  `style.activate()` sits beside `config.resolve()` in the runner.
- **Mutating workspace routes hold `get_queue().busy()` then `template_ops.LOCK`**, in that
  order.
- **Vocabulary edits never touch resume data**: additions/hides/approvals write the
  app-wide `libraries/vocabulary.json` only. Every master-resume save schedules
  `skill_refresh` (background `tag_infer`, under the saving profile + Tailor routing); a
  reader of the inferred cache must pin that routing too (`skill_refresh.pinned_tailor`).
- Client-side SPA routes rely on `_SPAStaticFiles`' 404 fallback (excludes `/api/*`).
- **A run ID from a request becomes a path only through `runs.run_dir`** (`pipeline/runs.py`),
  which refuses anything but one plain folder name. Never build `OUTPUT_DIR / "jobs" / job_id`
  in a route.
- **Startup carries on unfinished work** (`app._restore_tailoring`, `app._resume_prepare`):
  tailoring jobs, then Prepare. Fill, submit and corrections never restart by themselves.
  Only the process holding `infra/server_lock.py` does this.
- `security.py` gates every request (Host check, cross-site writes, optional token); the
  extension lane (`/api/extension/*`) authenticates with `X-RT-Extension` instead. It is the
  only place that reads or compares the session token, and on a home server the only place
  a request gets its person (`accounts.acting_as`). A server listens on two ports
  (`serve.py`): on the public one every request needs Cloudflare's signed note (`access.py`),
  and `/api/admin` answers only an admin's browser on the private one.
- **On a home server (`config.is_server()`)** the browser routes answer 409
  (`applications._require_laptop`), a Workday password is refused, and local model servers
  are not offered. `security._NOT_ON_SERVER` lists the routes that do not exist there.
- **On a laptop connected to a server**, `forward.py` answers some routes with the server's
  answer. `forward_rules.py` lists them; a route that is not listed is this computer's. A new
  route about the resume, template, answers, runs, models or mailbox needs a rule, and a
  password or key of this computer must never be in what a rule passes on.
- **One job queue serves everyone on a server.** A `Job` carries its `person`; every lookup in
  `jobs.py` answers for the current one only.
- **A route never trusts an id or a path to be the caller's**: look it up in the current
  person's store, and open a path read from saved data only if `config.own_path` allows it
  (a model field that holds one is a `per_person.StoredPath`). A new route needs a case in
  `tests/accounts/person_cases.py`, or `test_every_route_as_the_wrong_person` fails.
- **Admin routes** (`routes/admin.py`, `admin_server.py`, `admin_work.py`; shapes in
  `admin_schemas.py`): each change and each opening of someone's work is an `admin_log` line,
  and no answer holds a key, a password or email text. An address from someone's data is a
  link only when it is http(s).
- **The MCP server picks one of two apps per request** (`mcp_server/client.py`):
  `RESUME_TAILOR_API`, else the linked home server, else the app on this computer.
  `_LAPTOP_ROUTES` is the one list of routes that stay on the laptop when linked; a new
  laptop-only route goes there.

## Module map

- `app.py` — FastAPI app, router inclusion order, static serving.
- `jobs.py` — the bounded job queue (`JobQueue`, `get_queue`); the tailoring run is
  `job_tailor_run.py`, with `job_types`, `job_routing`, `job_outputs`, `job_followups`.
  `job_store.py` keeps each unfinished job as a file (`<DATA_DIR>/tailor_queue/`), and
  `JobQueue.restore` carries on with them at startup; a job passes `priority="background"`
  when nobody is waiting for it (the nightly run).
- `template_ops.py` — the Template tab's shared `LOCK`, limits and errors; the ops live in
  `template_info`, `template_library_store`, `template_library`, `template_preview`,
  `template_uploads`, `template_install`, `template_defaults`; `template_migration` (startup
  switch of fixed templates to generic, with backup/revert) and `section_title_sync`
  (template headings → resume section titles).
- `pdf_engine.py` — Word or LibreOffice, switched only while nothing is tailored, then page fit
  is measured again; `routes/components.py` adds and removes LibreOffice (not on a server).
- `schemas.py` — request/response models (keep in sync with `frontend/src/api/`).
- `routes/` — one router module per area; `routes/run_lookup.py` is the shared run/artifact
  lookup (helpers, no router) used by `jobs` and `applications`. Routers: `jobs`,
  `applications`, `outcomes` (what happened after sending; works on archived rows),
  `after_send` (interview prep, follow-up notes, "no reply" marks, the offline report;
  registered before `applications`), `mail_updates` (job emails Claude Desktop or the
  mailbox check read, as proposals the student accepts; undo of an automatic close),
  `mail_account` (the IMAP account the app checks: write-only password, test, check now),
  `mail_messages` (saved job email: search and read; the live mailbox list; action items with done/reopen),
  `home_server` (laptop connection and sync controls, with `link/client_side` owning the timer),
  `link` (what a linked laptop calls; 404 unless `config.is_server()`),
  `agent_connect` (Settings › AI agents: MCP config per client, the agent kit zip),
  `tracker` (the Tracker board: moves and undo on Done rows), `pay` (an application's posted pay and pay for similar
  roles; imported pay data), `company_research` (facts quoted from pages about an
  application's company; started by hand), `evidence` (GitHub repositories and
  documents as resume evidence; items added only on the student's accept),
  `send_to_apply` (a finished Tailor run tracked on Apply, ready to Fill), `extension`, `resume`,
  `template`, `libraries`, `config`, `workspaces`, `system`, `setup`, `answers`,
  `automation`, `discovery`, `jd`, `onboarding`, `secrets`, `diagnostics`, `update`, `reference`
  (static Profile-page option lists), `desktop` (desktop app only, 404 elsewhere: Save as
  via the shell's native dialog, Show in folder / Open for a run's files, window title).
- `run_inputs.py` — what a run was made from (resume, template, style, guidance, config
  fingerprints), checked before a run is reused or sent to Apply.
- `extension.py` — pairing codes → tokens; `security.py` — request gate; `state.py` —
  process-wide flags shared by the lifespan and routers.

## Tests

`tests/web/test_web_*.py` + `conftest.py`/`helpers.py` (job path stubs the same LLM seams as the CLI; per-test stubs override
the `client` fixture defaults), `test_apply_api.py`, `test_extension*.py`, `test_mcp.py`.

## Template and model request consistency

- `template_state.snapshot()` returns metadata, library badges, starter badges and a preview revision together under `template_ops.LOCK`. The SPA commits this snapshot together.
- Revision previews render under the template lock, then convert their immutable document outside it. Gallery conversions also run outside this lock.
- Quick-adjustment previews (`adjust_preview.py`) build under `template_ops.LOCK` and convert outside it on `document/convert_warm`'s one thread, which keeps Word warm (quit after 90s idle); a newer request supersedes an older one before it converts.
- Ordinary template activation never calibrates automatically. `calibration_cache` restores measurements only when template, profile and PDF backend digests match (never the resume: a content edit keeps them, and switching back to a tuned template restores its numbers); otherwise use Tune page fit.
- `infra/model_queue.py` admits each physical model request (including retries), shared across threads, async callers and profiles in this process. Settings are app-wide at `DATA_ROOT/model_queue.json`; `/api/model-queue` exposes limits and status.
