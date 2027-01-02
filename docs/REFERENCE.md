# ResumeTailor — subsystem reference

Detail relocated from `CLAUDE.md`, which stays a distilled core (invariant, hard rules,
commands, testing seams, gotcha index). Start there; come here for the full subsystem
picture. Like the decision log (`docs/notes/`), cross-check any number against the code — this
file describes the code as of its last update (2026-09-21).

Sections: CLI flags (§1), workspaces (§2), apply automation (§3), vocabulary libraries
(§4), template generation (§5), fit-loop tuning (§6), backend routing (§7), expanded
gotchas (§8), sections-as-lists (§9), hard rules in full (§10), testing conventions in
full (§11).

---

## 1. CLI flags (`tailor.py` → `cli/args.py`)

| Flag | Effect |
|---|---|
| `--jd` | Job description path (any path; `data/jd/*.txt` by convention, gitignored) |
| `--out`, `--pages`, `--template` | Output path, page target, template override |
| `--experience`, `--projects` | Entry caps per section |
| `--no-cache` | Force re-extraction |
| `--no-semantic` | Tag-overlap-only ranking (`SEMANTIC_WEIGHT = 0.0`) — the control for an A/B on a surprising ranking |
| `--no-widow-repair` | Disable the fit loop's measured widow repair (`_polish`) |
| `--no-verb-repair` | Top-up bullets are not told which opening verbs the page already uses |
| `--merge` / `--no-merge` | On by default: first rung of the overflow ladder (combine, then pull back near-widowed bullets, then drop the weakest); fires only after a measured overflow |
| `--no-expand` | Skip application-form experience expansion |
| `--no-skills` | Skip tailored skills-list stage |
| `--no-facets` | Skip project-tech/coursework selection |
| `--fill-target` | Overrides `UNDERFLOW_THRESHOLD` for one run |
| `--initial-bullet-share` | Caps the *first* draft's bullet count, default 1.0 — pair with a lower `--fill-target` to actually end sparser (at the default threshold it mostly buys extra rewrite rounds for the same final page) |
| `--experience-bullet-share` | Fraction of selected bullets given to experience vs projects; unweighted default is one flat pool ranked by relevance. Shorthand for the web UI's per-section `section_weights` (Section weights), which wins when both are set |
| `--max-bullets-per-entry` | Per-entry ceiling; default uncapped — a capped entry's forfeited slot spills to the next-best bullet elsewhere |
| `--no-gpa`, `--no-coursework` | Include/exclude controls (`include.py`) |
| `--contact-fields email,phone,linkedin` | Which contact fields render |
| `--exclude <id>` | Repeatable; matches any entry id in any experience/project section — one flat namespace |

Include/exclude is applied once, after scoring and before facets. An excluded entry still
appears in the application-form expansion output; only the tailored `.docx` omits it.

**The CLI is entirely flag-driven, on purpose** — every behavior above traces to an
explicit `--flag`, so a scripted/looped bulk-apply run behaves the same regardless of what
a profile's web UI saved. `model_name`, `rewrite_style`, `expand_style`, `cover_style`, and
profile-level `target_field` are the exceptions: `tailor.py` picks those up from the saved
`settings.json` (in `main`, right after `workspace.bootstrap`), so a preference set once in
the web UI doesn't need retyping as a flag on every run. No other saved setting (`pages`,
`experience`, `include`, `fill_target`, …) is read from `settings.json` here — those always
come from argparse defaults.

`tailor.py`, `build_template.py`, and `calibrate.py` all take `--workspace <id>` to run
against a non-active profile for that invocation only; it never writes the registry.
Pre-profiles (no `data/workspaces/`), the legacy paths are `templates\original_export.docx`
and no `--workspace` flag.

### Model selection

```powershell
python tailor.py --jd jd.txt                     # ollama (default — no Anthropic key needed)
python tailor.py --jd jd.txt --model claude      # all stages on Claude
python tailor.py --jd jd.txt --model gemini      # all stages on Gemini (needs GEMINI_API_KEY)
python tailor.py --jd jd.txt --model hybrid      # rank/expand/facets/skills on Ollama, rewrite on Claude
python tailor.py --jd jd.txt --model ollama --rewrite-model claude-sonnet-5
python tailor.py --jd jd.txt --expand-model ollama   # override expand only
python tailor.py --jd jd.txt --skills-model ollama   # override skills selection only
python tailor.py --jd jd.txt --effort medium     # per-stage default is low/low/medium/medium/low
```

`--model` takes a profile (`config.MODEL_PROFILES`: `claude`, `ollama`, `ollama-cloud`,
`lmstudio`, `gemini`, `hybrid`; `ollama-cloud` is `ollama` pinned to
`OLLAMA_CLOUD_BASE_URL` and needs `OLLAMA_API_KEY`) or a spec `provider:model[@base_url]` — splits on the **first** colon
only, so `ollama:gemma4:cloud` keeps the second colon in the model name. `ollama` and
`lmstudio` are both the OpenAI-compatible provider pointed at different base URLs
(`OLLAMA_BASE_URL` / `LMSTUDIO_BASE_URL`) — the same path reaches local Ollama, Ollama
Cloud, vLLM, Groq, OpenRouter, LM Studio, GLM, Kimi. `gemini` is the same shape but
genuinely requires a credential (`GEMINI_API_KEY`/`GOOGLE_API_KEY`/`LLM_API_KEY`); the web
layer's `config.credential_gaps` rejects a job synchronously at `POST /api/jobs` if it's
missing. `Backend.origin` (`config.py`) is what lets credentials, structured-output mode,
and the token-cap table still distinguish ollama/lmstudio/gemini even though they share
`provider == "openai"`.

To regenerate the template from a **new** export, replace the baseline first —
`build_template.py` reads only `config.BASELINE_TEMPLATE_PATH` and will otherwise silently
rebuild from the stale copy:

```powershell
copy "data\YOUR RESUME.docx" templates\workspaces\<id>\original_export.docx
python scripts\build_template.py --workspace <id>
```

After any template change, re-run `python scripts/calibrate.py` and restart the server.

---

## 2. Profiles (workspaces)

The web UI can hold more than one **profile** — a full master resume + template +
calibration + settings, switched together via the header dropdown. Internally called a
**workspace** (`profile` was already taken by `TemplateProfile` and `config.MODEL_PROFILES`).
UI label stays "Profile"; code (`workspace.py`, `config.set_active_workspace`,
`/api/workspaces`) says `workspace`.

**Target field** is profile metadata in `settings.json`, separate from `JobSettings` and
job-discovery settings. Missing/null retains legacy guidance; new empty profiles use
`general`, and duplicates inherit their source's field and custom styles. Profile →
Tailoring and setup expose the backend catalog (`industry_presets.json`). Adding a preset
requires catalog data only, without a pipeline branch or an extra model call. Catalog/policy changes must bump their versions.

`industries.capture()` resolves field guidance, custom styles, entry context, and the
and the effective vocabulary dictionary (§4).
It freezes the seven stage system prompts at submission. `RunContext` isolates this
guidance per job, and cache fingerprints include the snapshot. Each opted-in output job
archives `tailoring_context.json`; cover-letter regeneration uses it rather than current
profile defaults. Legacy runs with no snapshot retain the legacy path. Discovery,
form-fill answering, ranking weights, and layout budgets do not depend on the target field.

Each workspace is a directory tree replicated under the existing storage roots:

```
data/workspaces/index.json                 registry: {active_id, entries:[...]}
data/workspaces/<id>/master_resume.json
data/workspaces/<id>/settings.json
data/workspaces/<id>/libraries.json        pending vocabulary suggestions — see §4
data/workspaces/<id>/inferred_tags.json    inferred bullet skills cache — see §4
data/workspaces/<id>/calibration/<backend>.json
templates/workspaces/<id>/{original_export.docx, main_template.docx, template_profile.json}
templates/workspaces/<id>/library/ , backups/
output/workspaces/<id>/{cache/, jobs/<job_id>/, template/}
```

**AI settings are app-wide, not per profile**: `ai_models.light`, `ai_models.heavy`,
`effort`, `extract_runs` and `max_concurrent_jobs` live in `DATA_ROOT/ai_settings.json`
(`app_settings.py`). `workspace.load_settings` overlays them onto a profile's `defaults`;
`save_settings` strips them back out. Startup migrates existing choices and stage routes;
editing Light clears preserved stage overrides. Heavy mirrors into `apply.model_selection`.
Legacy `model`/`model_name` and Apply provider/name requests remain supported, and CLI
flags/defaults retain their legacy semantics. Retired run options (`no_cache`, `no_skills`,
`no_facets`, `initial_bullet_share`) are dropped on load; requests may still set them.

Ids are slugs derived from the label, not opaque — browsed by hand. **Rename never moves
the directory**; the id is fixed at creation. Template library cap is 20 entries, per
workspace.

**`config.py` rebinds, it doesn't parametrise.** `set_active_workspace()` reassigns
fourteen module globals (`DATA_DIR`, `MASTER_RESUME_PATH`, `APPLICATIONS_PATH`,
`APPLICANT_PROFILE_PATH`, `APPLICATIONS_OUTPUT_DIR`, …) then calls `reload_calibration()` —
safe because every path reference goes through `config.X` and resolves on next read. **Not**
safe to call concurrently with a running job, daily apply funnel, or template-tab operation;
every mutating workspace route holds `get_queue().busy()` then `template_ops.LOCK`, in that
order (and 409s while `apply.daily.daily_busy()`).

Tailoring jobs now run concurrently up to `JobSettings.max_concurrent_jobs` (default 2,
range 1–8). Each job carries a `RunContext` with its workspace paths, backend routing,
calibration, vocabulary, and style; worker threads in JD voting and daily processing
copy that context explicitly. `get_queue().busy()` remains true while any job is queued
or running, so workspace mutations still wait. `convert.convert()` serializes both Word
and LibreOffice PDF conversion with a process-wide lock: Word COM needs exclusive use,
and LibreOffice's shared profile is also not safe for overlapping conversions.

`workspace.bootstrap()` resolves and activates a workspace on every process start.
`tailor.py`/`build_template.py`/`calibrate.py` each take a `--workspace <id>` override that
applies to that invocation only and never writes the registry. First boot with no registry
**migrates** the legacy single-slot layout into a `default` workspace by copying, never
moving. `workspace.ensure_master_resume()` writes a placeholder when a workspace has no
master resume — create-if-absent only, called from `create()`/`activate()`/`bootstrap()`.

**Single process is a hard requirement** — `config._ACTIVE` plus the path globals are
process-wide; don't add `--workers` to the Dockerfile CMD or the dev command.

### Desktop app (Tauri + bundled server)

`desktop/` holds the Tauri v2 shell; `desktop/sidecar/resumetailor.spec` freezes the server
(`python -m resume_tailor.infra.desktop_main`) with PyInstaller. Contract: the server prints
`READY <port> <token>` once listening; the shell opens `http://127.0.0.1:<port>/?t=<token>`.
Storage defaults to the per-user app-data folder (`desktop_main.app_data_dir`); any
`RESUME_TAILOR_*_DIR` already set wins. `--exit-with-stdin` stops the server when its parent
goes away. Build locally: `npm run build` in `frontend/`, then `pyinstaller
desktop/sidecar/resumetailor.spec --noconfirm --distpath desktop/sidecar/dist`, then in
`desktop/`: `npx @tauri-apps/cli@2 icon app-icon.png` and `npx @tauri-apps/cli@2 build`.
Installers: `.github/workflows/release.yml` on a `v*` tag (draft release, not
code-signed; updater bundles signed with `TAURI_SIGNING_PRIVATE_KEY`, plus `latest.json`
from `scripts/release_manifest.py`). **In-app updates** (`desktop/src-tauri/src/update.rs`,
`desktop_update.py`, `web/routes/update.py`): the SPA has no Tauri IPC, so the server
relays over the sidecar's pipes: `SHELL check|download|apply` on its stdout, `UPDATE
<json>` events on its stdin (`--app-version` gives it the installed version). `apply` is
sent only when the job queue and Apply operations are idle, after a zip of data +
templates to `OUTPUT_ROOT/backups/`. The feed is `releases/latest/download/latest.json`
(drafts are invisible, so publishing ships); `RESUMETAILOR_UPDATE_ENDPOINT` overrides it
for testing (the plugin still rejects plain `http://` unless the build sets
`plugins.updater.dangerousInsecureTransportProtocol`). Details:
`docs/notes/web-ui-and-mcp.md` "Desktop packaging". Owner walkthrough (build, install,
update, move data): `docs/GUIDE.md`.

### Home server (`link/`, `deploy/`)

`RESUME_TAILOR_ROLE=server` turns a copy into a home server (`config.is_server()`): it finds
postings, tailors and reads job mail. Forms are filled in the laptop app. One app and one
container serve several people, each with an account (`accounts/`).

- **Each person's files** are in `<root>/people/<id>/` under the data, templates, output and
  cache folders, laid out like a desktop's. `config` gives a path only for the person bound
  to the request or job; with nobody bound it raises `NoPerson`. `<DATA_ROOT>/server/` holds
  what is shared on purpose: the account list and the public list of job sources.
- **Two entrances, one process** (`web/serve.py`). The private port (8080, over Tailscale)
  takes a one-use link (an hour) that becomes a browser session (30 days unused). The public
  port (8081, `deploy/public.sh`) is only for the Cloudflare tunnel: every request, pages
  too, needs Cloudflare's signed note (`web/access.py`), and the email in it names the
  account. Links and sessions mean nothing there, and anything that came through Cloudflare
  gets nothing on the private port. A laptop app uses its own code on either, plus
  Cloudflare's service token on the public one. `web/security.py` checks all of it;
  `RESUME_TAILOR_TOKEN` has no meaning on a server.
- **Signing out** sets `people.signed_out_at`; a Cloudflare note made before it is refused.
  Cloudflare makes a fresh note without asking while its team-wide session lasts, so that
  session must be 15 minutes (`deploy/README.md`). Pausing works at once either way.
- **The notice:** a member reads and accepts what the owner can see before any route except
  `/api/account` answers. A laptop code waits for it too.
- **Permissions** (`accounts/permissions.py`, set on the admin page): AI access, nightly run
  and its number of resumes, jobs at once, mail, job search, storage. New accounts get their
  own AI key and no mail. The server has one more: jobs at once for everyone.
- **Storage** (`accounts/storage.py`) is counted at most once a minute. `holding(bytes)` keeps
  room while an upload, an import or a copy of a profile is written, and the files are
  counted again afterwards, so several at once share the same room.
- **Job search off** also means no reading of job lists and boards on the Sources page.
- **The queue** (`web/jobs.py`) starts the job of whoever has the fewest running, then of
  whoever waited longest since their last turn; a job somebody clicked goes before anyone's
  nightly one. A paused person's jobs wait.
- **The nightly run** (`funnel/scheduler.py`) works for one person at a time: an interrupted
  run first, then whoever started longest ago. A turn ends after two hours, or within
  seconds when the person is paused or removed; the reason is in their `last_error`. It reads
  and screens the whole batch first (`max_new_per_day`, never over 100), ranks it with
  `fit_rows.sort_value`, then newest, and tailors the best `nightly_limit`. The batch and the
  chosen ones are in `<DATA_DIR>/nightly_plan.json`, so a second try continues them. The rest
  stay `screened_in`.
- **Public postings are downloaded once** (`discovery/public_pages.py`, in
  `server/public_pages.db`): lists 3 hours, postings 6, the source catalog 12, errors 30
  seconds; 128 MB in all, oldest out first, no page over 16 MB. Only exact addresses on its
  list are shared, every redirect is checked too, and the file names nobody.
- **Links people type** are opened through `infra/polite_fetch.py`, which on a server connects
  to public addresses only, redirects included, and reads at most 32 MB.
- **The owner's AI key** (`accounts/ai_access.py`): only Gemini, only models with a price in
  `PRICES`, only to Google's fixed address. For each request `llm.py` first holds the most
  it can cost and settles it with the real usage afterwards (`accounts/spending.py`). Unknown
  usage costs all that was held. Prices are list prices, so the owner also sets a cap at
  Google. A member's own key goes only to Gemini, OpenAI, Claude or Ollama Cloud.
- **Removing someone** (`accounts/archive.py`) stops their work, deletes keys, mailbox and
  email text, packs the rest into one zip for a year, then deletes the folders. Backups made
  before still hold everything until they rotate out.
- **The admin page** exists only on the private port, for an admin's browser. Its log keeps
  every change and every opening of someone's work. Backup, update and roll back are requests
  in a file; `deploy/host.py` runs them outside the container.
- `python -m resume_tailor.accounts` (`deploy/accounts.sh`) does the basics without the page:
  add, list, link, code, pause, resume, sign-out.
- **Keys** come from the person's own encrypted file, never from the server's environment.
- **Uploaded files:** a template runs no code (`render._fill`, also on a desktop). Before
  LibreOffice opens a Word file on a server, `document/safe_docx.py` removes every pointer to
  another file. A path read from saved data is used only inside the person's folders
  (`store_models.StoredPath`, `config.own_path`).
- **LibreOffice runs in a container of its own** (`office/`, the `office` service): no network,
  nobody's folder, one file in and one file out over a Unix socket. It is replaced after a
  crash, 45 seconds without an answer, or 100 documents. Old formats (.doc, .odt, .rtf) are
  opened only there, and refused when `RESUME_TAILOR_OFFICE_SOCKET` is not set.
- **Tune page fit** is a background job on every copy (`web/template_calibration.py`):
  Cloudflare cuts a request off after about 100 seconds.
- **Two checks under all that:** `accounts/fence.py` refuses any file under the storage
  folders that is not the current person's, and the container sees no other folders.
- **Not on a server:** extension pairing, desktop windows, Google sign-in, the API pages, and
  the app log in the diagnostics file.
- **On a server** everything that needs a browser is refused (`browser.LAPTOP_ONLY`), a
  Workday password is never stored (an old one is removed from `applicant_profile.json` when
  it is read), and the pages hide Fill, the browser, Google sign-in and local models. A row
  the laptop took (`store.taken`) is skipped by automatic work.
- **On a connected laptop** Prepare goes to the server (`operations.start`) and the nightly
  search and the mail check are off. Settings › Where it runs takes the connection code
  (`link/settings.py`, token in the secret store); so does the first question of a new install.
- **The server's copy is the main one.** The laptop's page calls its own app as always, and
  `web/forward.py` passes the calls about the resume, template, details, answers, runs, models,
  keys and mailbox on to the server. `web/forward_rules.py` has one rule per route; a route
  without a rule is this computer's. What the browser sent goes through lists of allowed
  headers; the laptop's own sign-in never leaves.
- **The laptop keeps the latest copy** (`link/laptop_copy.py` on the laptop, `server_copies.py`
  on the server, the zip itself in `copies.py`), taken by the sync pass when the server's
  revision changed. It is for filling, for when the server is away, and for after
  disconnecting. Reads fall back to it; a change then gets 503 `home_server`, never a quiet
  local save. Answers and details a fill learned go to the server before its copy is taken.
- **Connecting** is one exchange: the notice (a member who has not read it), then, only when
  both sides hold something different, which copy to keep. The other is saved first as its own
  profile on its side. Nothing changes before the last answer.
- **Never sent:** the Workday password (taken out of every saved detail, kept on the laptop),
  job site sign-ins, and the laptop's AI keys. Settings about this window and about filling
  stay too (`laptop_copy.HERE`).
- **Form questions** go to the server's AI when the account has one (`link/server_ai.py`,
  `infra/home_server_llm.py`, `POST /api/link/ai`), inside its monthly limit; otherwise, or when
  the server is away, to the laptop's own model. Cover letters asked for while reviewing are
  written on the server too (`link/letters.py`).
- **Disconnecting** ("Run on this computer") takes the latest copy first and adds LibreOffice
  if nothing on the laptop makes PDFs.
- **One pass** (every 60 s, up to 15 min apart while the server cannot be reached):
  link rows both sides already have (once per start or connect), send results, send postings
  (captures, and anything sent, whatever its source), check how the server sees each open or
  sent row, receive ready applications. A problem with one application is noted on that row
  and never ends the pass.
- **Which status wins:** employer's answer, then sent, then maybe sent, then skipped; of two
  answers the later one. The laptop's own undo counts as a correction, unless the employer
  has answered. Interviews and other events from mail stay in the server's Tracker; the
  laptop's Tracker links to it.
- **MCP:** the tools use `RESUME_TAILOR_API`, else the linked server, else this app. The
  routes in `mcp_server/client.py` `_LAPTOP_ROUTES` always use the laptop.
- **Fonts:** Calibri and Cambria become Carlito and Caladea in the image, with the same
  widths. A template with another missing font gets a warning (`system_fonts.template_warning`).
- **Moving data:** `deploy/import.sh` puts a copy of a laptop's folders into an account,
  repairs the stored paths and measures the template again. The full steps, backup and restore
  are in `deploy/README.md`.

---

## 3. Application automation

`src/resume_tailor/apply/` owns the daily discover → screen → tailor → packet → fill
funnel. Prepare tailors and screens with the **Light task model**, preserving its effort,
stage overrides and `extract_runs` through `web.job_routing.model_routing`. Fill's prepared
answers and model/hybrid resolvers use the **Heavy task model**, mirrored into
`ApplySettings.model_selection` and pinned via `settings.model_spec`. The Ask AI answer
panel also uses Heavy. Apply operations capture both roles at start so later settings edits
cannot repoint an in-progress operation. Rewrite, expansion and cover letters stay on Light.

Screening's JD extraction runs under the tailor job's exact routing, vote count and
profile guidance (`web.job_routing.tailoring_guidance` + `tailoring_context`, shared with
`JobQueue.submit`), so the tailor run's extraction is a cache hit. Posting text under
`jd.THIN_POSTING_CHARS` (1,200) or with nothing extracted is still tailored, with the run
warning `jd.THIN_POSTING_WARNING`.

**Cover letters follow `ApplySettings.cover_letter_mode`** (Apply settings → Cover
letters; the old `cover_letter` switch migrates: true → `required`, false → `off`):
`off` never writes one; `required` writes one during Fill for a required cover-letter
field; `optional` during Fill for any cover-letter field; `every` during Prepare
(`daily_rows._job_settings` turns the run's cover letter on only for `every`; the Tailor
tab's switch never decides it). Fill applies `funnel/cover_on_demand.plan` to every
cover-letter field, uploads and text boxes alike (a label with "cover" and "letter", and
SmartRecruiters' hiring-team message): an optional field the mode does not cover is left
empty (`state: "not_requested"`, not a readiness blocker); a letter already on hand is
used; otherwise one is written (`ensure`, reusing `job_followups.regenerate_cover_letter`
and rebuilding the packet) or, under `off`, a required field is left for review.
`filler.js` reports `required` per file input; the verified engine reads
`FieldObservation.required`. A letter written during Fill does not hold auto-submit.
`preparation.check` never requires a cover letter.

Form filling injects `filler.js` into the user's host browser over CDP (`CHROME_CDP_URL`,
default `http://127.0.0.1:9222`, or `http://host.docker.internal:9222` in the Docker image
— name kept for backward compatibility, value is browser-agnostic) — no Chromium in the
Docker image. **The app starts the browser itself** (`apply/driver/browser_launch.py`):
`browser.cdp_browser`/`async_cdp_browser` call
`ensure_browser()`, which, when the port is closed and launching is allowed, starts
`ApplySettings.browser` (Edge/Chrome/Comet; `None` = first installed, Edge first) detached
with fixed flags and a dedicated `--user-data-dir`, then polls `/json/version` for 15 s. It
never kills anything: a port held by another program, or the profile already open without
the port, becomes a `RuntimeError` reason that `GET /api/browser/status` reports
(`state`: ready / idle / unavailable). Launching is off in Docker
(`RESUME_TAILOR_IN_DOCKER`), in extension-relay mode, for a non-loopback `CHROME_CDP_URL`,
and under `RESUME_TAILOR_BROWSER_LAUNCH=off` (the test suite). `POST /api/browser/launch`
is the Apply drawer's **Launch now**.

**Browser extension (P4-X).** The unpacked MV3 extension pairs through Settings → Browser:
the app issues one six-digit, 120-second code at a time, which the extension exchanges
for a token. The token is sent as `X-RT-Extension` only to the dedicated
`/api/extension/*` lane; the normal app session still protects pairing management.
Revocation invalidates that browser token. The extension reads a job page only when the
user invokes capture, then the server stores and deduplicates its JD for later Prepare.
Opening the popup sends the URL for lookup but not the JD. LinkedIn, Indeed, Handshake,
and Workday are assist-only; extension Prepare/Fill always use `auto_submit=false`.
The extension can automatically start Fill after successful preparation. CDP remains
the default Fill mode. The X3 relay passed a synthetic end-to-end Greenhouse Fill,
file upload, cross-origin frame evaluation, wait, and tab-detach failure checks in
Edge. With `BROWSER_MODE=extension` and the local relay CDP URL, Fill and JD fetch open
background tabs through the extension (`createTab`) and drive them through
`chrome.debugger`; the student's own tabs are never attached. Each app connection sees
the one tab it names (`/cdp/<secret>/tab/<targetId>`, leased to it) or only the tabs it
opens, so tasks run side by side (`cdp_relay.py`, `browser.relay_slot(target_id)`).
`open_targets` lists every app tab; `close_target` closes only app tabs. Closing a tab
or opening DevTools marks that Fill failed (`Relay.tabGone`, per connection). The relay
is local-only and requires manual startup.
Cross-origin iCIMS iframe text needs selection capture or opening
the iframe in its own tab.

The extension never clicks, scrolls, navigates or crawls on LinkedIn/Indeed, and the backend
never fetches those sites. On a search page the popup's **Save cards** lists the visible cards
(selectors live only in `extension/lib/sites.js`); `POST /api/extension/capture-stubs` stores
each as a `discovered` application with `capture_stub=true`, which the daily fetch, Prepare
and retry all skip. When the user later opens that job, the content script sends the full
capture once and the stub becomes `jd_fetched` (prefilter runs as usual); the SPA lists open
stubs under **Needs description** (`GET /api/extension-captures`). Identity keys Indeed on
`jk` *or* `vjk` and LinkedIn on `/jobs/view/<id>` *or* `currentJobId`. LinkedIn/Indeed
captures record `apply_kind` (`easy_apply` disables Fill); capturing an ATS page whose
company+role matches a board item without an apply URL merges into it instead of creating a
second application. Board host access and `debugger` (relay) are optional permissions
requested at first use; `extension/build_zip.py` builds the release zip, and
`extension/store/` holds the store-submission material.

Discovery is multi-source (`ApplySettings.sources`, per profile, fully user-managed on its
own **Job sources** page, `/applications/sources`, opened from Apply settings). The defaults are three entries of the **source catalog**
(`apply/discovery/source_catalog.py`, bundled `apply/discovery/catalog/sources.json`, refreshed every 12h from
this repo's `main` or `RESUME_TAILOR_CATALOG_URL`, cached under `DATA_ROOT`, falling back to
the bundled copy on any failure or a newer `schema_version`). Catalog entries carry field
tags (swe, data, quant, finance, consulting, product, business, hardware, government) used by
onboarding's field picker, plus optional `levels` (intern, new_grad, off_cycle, program) and
`tracks` (banking, markets, accounting, corp_finance, strategy, marketing, operations) that the
catalog dialog filters by (plain strings on the entry; a tag an older build does not know is
dropped, so a newer remote catalog still validates there); a source keeps `catalog_id`/`catalog_version`, and the SPA offers
an update only when the catalog's version is newer — settings never change unasked. Sources
saved before the catalog are linked back on load when id *and* url match a bundled entry
(`ApplySettings._link_catalog_sources`). An explicitly empty `sources` list stays empty.
README kinds: `simplify_html`, `pipe_table` (also `<summary><h3>` headings), and
`company_link_table` (one `##` per company, northwesternfintech); `sources.detect_format`
picks one for a pasted link, and `sources.raw_readme_url` maps a github.com page link to its
raw README. `sources.fetch_source_rows` is the one fetch path for every kind, shared by the
daily run and `POST /api/apply/sources/test` (no LLM, nothing saved); `GET /api/apply/catalog`
and `POST /api/apply/sources/inspect` complete the set. Season rollover (repo names carry the
year) is handled by `scripts/refresh_source_catalog.py`, which proposes new URLs and never
commits. Keyword searches have position x level x industry presets
(`discovery/search_presets.py`, `GET /api/apply/search-presets[/build]`): a preset only fills
`query`/`include`/`exclude`, because Adzuna and USAJobs take no level parameter; the real
seniority gate stays `screen.allowed_seniority`. The word-start title matcher special-cases
`intern` so it never keeps "Internal Audit" or "International" titles. Suggested company boards
live in `discovery/watchlists/*.json` (finance, banking, consulting, tech); add a board only after
`boards.list_board` reads it. Dedupe is by **ATS
requisition** (`identity.canonical_key`); same-company same-role across locations share a
`group_key` and reuse one tailor run. Application rows (the `applications` table of the
workspace's `app.db`) are keyed by canonical key, with `source_refs` listing every sighting.
A company watchlist (`kind="ats_board"`, `apply/discovery/boards.py`) reads public Greenhouse, Lever,
Ashby and SmartRecruiters boards directly. It keeps titles matching `include` and none of
`exclude`, in `locations`, and applies its own `max_age_days` (default 7), or the funnel-wide
limit when that is longer (a Find's one-off `max_age_days` replaces the funnel-wide limit
for that search only). Its rows use the
ATS's own job URL, so they merge with Simplify sightings of the same job. A wrong board name
is one run error, not a failed source. `POST /api/apply/boards/resolve` checks a board
before the settings add it. `apply/discovery/watchlists/*.json` are suggestions, checked the same way.
Pasting a `https://freehire.me/companies/<slug>` link into a watchlist adds that exact
indexed employer. Find reads up to its 1,000 newest ATS and employer postings,
checks the employer ID on each row, and applies the watchlist's usual filters.
For `ats_board` sources with `provider="freehire"`, `categories` stores these employer
IDs alongside the ordinary ATS `boards`. Older desktops can round-trip these settings
and continue reading the ordinary boards.
A keyword search (`kind="job_search"`, `apply/discovery/job_apis.py`) queries Adzuna or USAJobs by
`query`/`location` (`country` for Adzuna) across any industry — `query` holds up to 5
comma-separated phrases, each searched on its own and merged by `job_id` — then applies the same
`include`/`exclude`/`locations` filters (`source_watchlists.matches_filters`) and its own
`max_age_days` (default 14). Paging stops at `MAX_PAGES` with a polite delay between pages.
The `freehire` provider (`apply/discovery/freehire.py`) needs no key: it sends `q`,
`countries` and `posted_within_days` to freehire.me's public `GET /api/v1/jobs/search`
(base URL overridable with `RESUME_TAILOR_FREEHIRE_URL`), takes no place name, and maps
each hit's `url`, the employer's own ATS posting, so it dedupes by requisition against
every other source. `scripts/freehire_trial.py --workspace-dir <folder>` (read-only) records
a daily snapshot of the hits the registry lacks; `--report` re-checks them all.
**Filters for every source** (`ApplySettings.source_filters`: `include`/`exclude`/`locations`) are
added to each source's own words by `apply/discovery/source_filters.with_global_filters` before
`sources.fetch_source_rows` (Find jobs, the nightly run and the source Test); `SourceConfig.ignore_global_include`
opts one source out of the global keep words. Settings saved without `source_filters` get the
words every source shares hoisted into it on load (`source_filters.hoist_shared`, ≥2 sources).
The **location policy** in the same settings (`work_types` On-site/Hybrid/Remote, `countries`
— empty = the profile's `authorization_countries` — and `other_countries`, default on) is
applied to every fetched row by `daily_batch.by_location` (`apply/discovery/posting_location.py`);
a remote row naming no country is kept unless the source turns off `keep_unknown_remote`.
Postings kept outside the authorized countries are answered as needing sponsorship.
**Source health** (`apply/discovery/source_status.py`): each run records per source
`found`, `kept`, `blank` (rows missing a company or title) and `error` in
`source_status.json`, plus the last `HISTORY` (10) runs. `health` turns that history into a
verdict for the Job sources page (`GET /api/apply/sources/status` adds `health` and
`health_reason`; `SourceRow.tsx` shows a chip): **rate_limited** when the latest error
names HTTP 429, a rate limit, a captcha or a block; **degraded** when a source that found
postings earlier in its history found none this run, or when at least 4 rows came back and
half or more lacked a company or title. A plain failure stays on the existing error line;
a healthy source shows no verdict.

**Answer book** (`apply/answers/answer_book.py`, Profile → Application details): one table
(the workspace `app.db`'s `answer_memory`, schema migration 3) for review corrections
("You"), answers typed on the page into questions the fill left (`funnel/answer_harvest.py`:
at Continue start, on review refresh, every 20 s on retained review tabs and within ~2 s of a
retained tab's URL changing, plus an injected
`change`/option-click listener), custom answers (the profile's old `custom_answers`, moved
once with a backup), the model's dropdown picks (the old `resolver-choices.json`, keyed by the
resolver's choice key) and learned question types (`classify_questions` results for low-risk
keys only; eligibility, sponsorship, legal and EEO types are never stored). The hybrid
resolver and Workday prompts consult it before the model.

**Fill settings added 2026-10.** Two consents replaced `auto_accept_routine_acknowledgements`
(its value became the first, `ApplicantProfile._split_acknowledgements`):
`auto_accept_notices` ("Agree to required notices", default on: privacy, EEO, data and
screening notices) and `auto_accept_agreements` ("Agree to terms, certifications and
signatures", default off: terms, arbitration, accuracy certifications and typed consents,
`form_facts.agreement` / `typed_consent`). `form_facts.Consent` carries both. Statements of
fact stay profile answers; `government_employee` and `conflict_of_interest` are unset until
answered, so Fill leaves them for the applicant (a stored default "No" was cleared once by
`load_profile`, `answers_version`). `authorization_countries`
is a list; a posting elsewhere is answered "not authorized / needs sponsorship". The fill
deadline starts at 240 s and extends 75 s on forward progress up to 600 s
(`forms/fill_outcomes`). Each AI model row has a plan (Free / Pay as you go / API subscription
/ On this computer) that sets its default request concurrency; on a 429 the pool halves its
limit and a quota-exhausted pool makes Fill answer with Light (`answers/model_fallback.py`).
Keys (`ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `USAJOBS_API_KEY`, `USAJOBS_EMAIL`) are
`config.SAVABLE_CREDENTIALS`, never `settings.json`; a missing key is one run error for that
source, and error text is redacted because Adzuna carries its keys in the query string.

The Apply tables sort by **Posted** (`store_models.posted_date`): the source's own publication date
when it states one (`SourceRow.posted_at`: Greenhouse `first_published`, Lever `createdAt`,
Ashby `publishedAt`, SmartRecruiters `releasedDate`, Workday `postedOn`, Adzuna `created`,
USAJobs `PublicationStartDate`), else the date found minus the age the source reported,
else (extension captures, `age_unknown`) the date found, shown as `~date`. The age filter
still reads `updated_at`, so a repost stays fresh; existing rows need no migration.

Eligibility (`eligibility.py`) hard-rejects graduate-degree-only postings (master's/PhD
without a bachelor's alternative), senior titles, and high year floors — before
`jd.extract_consensus`. Ambiguous signals become `eligibility_flags`, never silent drops.
A manager word in an intern or junior title ("Product Manager Intern", "Associate Product
Manager") is not seniority; only unambiguous words (Senior, Director, VP, …) reject those.
Business program titles ("Summer Analyst", rotational or development programs) count as
early career, so a years floor in their JD is a flag, not a reject. A bare "Analyst" or
"Associate" does not count as early career.
The work-restriction block patterns (`screen.check_blocks`: citizenship, security clearance,
user extras) run in the same no-LLM stage (`daily_rows.prefilter_screen`) and record a named
reason (`citizenship_required` / `clearance_required`) plus the matching JD sentence in
`ScreenResult.evidence`. The same stage checks spoken languages (`language_gate.check`
against `profile.load_languages()`): a language the posting requires (a fluency or
requirement cue next to the name, not in an optional clause or under a "Preferred"
heading) that the profile does not list rejects (`language_required:<name>`, label
"<name> required", sentence in evidence); one listed as not fluent when fluency is asked,
or any language when the profile lists none, is only a flag (`language_level:` /
`language_unlisted:`). English is assumed unless listed as not fluent; "Spanish or
Portuguese" is satisfied by either; nationality adjectives ("a Dutch university") and
"Polish the UI" are not languages. After extraction, `screen()` rejects on seniority only — an
intern/new-grad/entry title overrides the model's label (`seniority_mismatch` flag).
`screen.screen_label` turns any stored reason (legacy regex-source strings included) into
the 2–3 word `screen_label` the Status column shows. Every screened-out row with saved JD
text offers "Re-check eligibility", which re-runs `prefilter_screen` with the stored
seniority, so rule fixes reach old rows without a model call.
`ats_api.py` tries Greenhouse/Lever/SmartRecruiters/Ashby JSON first (`method="api"`); README
fetches use ETag caching under `applications/readme_cache/`.

Per-workspace state:

- `data/workspaces/<id>/app.db` — SQLite: funnel records (`applications`), master-resume
  version history (`resume_versions`). A pre-SQLite `applications.json` is imported once
  and renamed `applications.json.migrated` (original also copied to `backup-pre-sqlite-*/`)
- `data/workspaces/<id>/applicant_profile.json` — form answers (work auth, address, EEO)
- `data/workspaces/<id>/tailor_queue/` — one file per unfinished tailoring job, so a restart
  carries on with it (`web/job_store.py`); never exported
- `output/workspaces/<id>/applications/` — JD text, fill screenshots, nightly logs,
  `url_resolve_cache.json`, `readme_cache/`

**Find jobs** (`daily.run_daily(fetch_only=True)`) discovers new postings, fetches each JD
and runs the no-LLM prefilter (`daily_rows.prefilter_screen`), leaving rows `jd_fetched`,
`screened_out` or `needs_browser`; it never extracts, screens with the model, or tailors —
the user chooses what to Prepare. A same-role sibling of an untailored primary
(`_join_group`) obeys the same stop. **The nightly run** (`run_daily()`, scheduler or
`scripts/apply_daily.py`) discovers, fetches, screens and tailors only the postings *it*
found (up to `max_new_per_day`); rows already waiting from an earlier Find are left for the
user (`_process_one(include_known=False)`). It never fills or submits: autofill and
auto-submit happen only from Fill. Because it never submits, the scheduler starts a missed
run on the next tick however late, and the automation pause does not hold it.

**Posting integrity** (`pipeline/posting_guard.py`, pure; adapted from ai-job-search, MIT,
notice in `licenses/`). Every way a posting arrives drops what a reader cannot see before
the text is saved or reaches a model:

- **HTML** (HTTP page, ATS feed fragment, uploaded `.html`): `strip_hidden` removes hidden
  elements (`display:none`, `visibility:hidden`, zero opacity or font size, transparent
  text, clip/clip-path, off-screen offsets, a zero box with clipped overflow, `hidden`,
  `aria-hidden`) before `fetch_jd`'s extractor reads the markup. Style values are read the
  way a browser reads them, with entities decoded and CSS comments removed. Comments and
  script/style/svg/template blocks go too. A context variable (`fetch_jd.collect_hidden`)
  gathers what was removed, including from deep inside `ats_api`, so it can be scanned.
- **The browser read**: `_VISIBLE_TEXT_JS` removes elements that computed styles hide
  (`innerText` keeps zero opacity, zero font size, transparent text and off-screen text)
  and returns their text.
- **All text**: `guard` removes invisible characters (zero-width, bidi, soft hyphen, BOM,
  the Unicode tag block apart from the three UK flags; U+2028/U+2029 become line breaks).
  It then scans visible and removed text for lines addressed to an AI reader, hidden URLs
  and look-alike letters. Tag-block payloads are decoded so they can be quoted.

The findings (`GuardFindings`) go on `JdText.guard` (with their alarms in `warnings`), on
`FetchResult.guard`, and on the row as `Application.posting_guard` (`daily_rows.save_jd`).
The API adds `posting_warnings` for the Overview's "Check this posting" notice. Hidden blocks
alone are context, not an alarm: navigation chrome is hidden on most pages. An
instruction-like line holds auto-submit; Prepare and Fill still run. The cover-letter and
application-answer prompts frame the posting as untrusted data. For the cover letter the
frame sits in the request as well as the system prompt, because a target field's snapshot
freezes its system prompt. One side effect: an Eightfold page (`pcsx-data` JSON in a hidden
`<code>`) no longer passes as text over HTTP, so it goes to the browser read.

The SPA starts persistent `find`, `prepare`, and `fill` operations through
`apply/funnel/operations.py`; operation state and a bounded event history live in
`output/.../applications/operations.json`, so progress survives page refreshes. Fill verifies
required fields and each intended attachment before submission. Auto-submit additionally
requires the Fill request's `auto_submit` (seeded from `auto_submit_enabled`), ATS membership
in `auto_submit_ats`, and remaining room under `auto_submit_max_per_run` (per Fill operation). Workday is never auto-submitted (`fill_buttons.decide_submit_action`
returns `awaiting_review` for it whatever the settings). Right before the click,
`apply/submit_guard.check` can still hold the form for review with a plain note. It holds when
the header's "Pause all automation" switch is on (`<DATA_ROOT>/automation.json`, shared by every
profile). It holds when the rolling 24-hour caps are reached (`auto_submit_max_per_day`
default 25, `auto_submit_max_per_company_per_day` default 2), counted from `auto_submit`
status notes. It also holds a possible duplicate: the row was already submitted, or a row in
the same group or with the same company and role was submitted in the last 30 days. And it
holds a posting with a line addressed to an AI tool (`posting_instructions`, from the row's
`posting_guard` findings; a row saved before the guard has its `jd.txt` scanned on the spot).
`submit_guard.pace` spaces automatic submits 20–90 s apart, one at a time. Fill runs up to
`ApplySettings.max_parallel_fills` (default 2, range 1–4) applications at once, each in its
own tab over its own CDP connection (Playwright sync objects are thread-bound); file uploads
share `browser.UPLOAD_LOCK` and submits still pass through `pace`; extension mode gives
each fill its own relayed tab the same way. Each submit writes
`submit-<UTC stamp>/{before,after}.{json,png}` next to `fill.json`, shown on the detail page's
Timeline. `fill_page.confirmation_markers` adds per-ATS confirmation selectors, phrases and URL
fragments. The pause switch also holds the operation worker between applications. The Apply page sends
`blocker_mode="continue"` for Fill selected; older API callers may still request pause.
Fill results persist a CDP tab target ID for same-tab Continue and Review actions, and
Workday verification returns a handoff instead of waiting in the worker. Applicant-profile API
responses redact the stored Workday password, and a blank password on update preserves the
existing secret.

Selected Apply table Fill actions use the same `max_parallel_fills` limit, except extension
mode and "Pause on blocker" use one worker. Selected Prepare actions use the Tailor page's
`max_concurrent_jobs` limit; same-role postings in other locations prepare side by side
(each is its own row and tailor run). The nightly run still takes a posting group in
order, because later rows reuse the first one's tailor run.
The operation records each active row in `in_flight`; legacy current-item fields continue
to show the most recently active row. Pause holds new work until resumed, and automatic
submits reserve a run-limit slot before a fill starts.

**Batches side by side.** `operations` keeps a registry of active operations (`_ACTIVE`,
each with its own Pause/Resume/Skip/Cancel controls in `_CONTROLS`), so Prepare and Fill
batches run together; Pause or Cancel on one never touches another. Each operation lists
the rows it still owns in `held_ids` (pending, in flight or waiting to come back) and
releases a row the moment its item finishes, so a row a running Prepare has tailored can go
straight into a Fill. A start leaves out rows another batch holds (reason `in_another_task`;
409 when none are left). Find jobs and the nightly run still run alone; extension mode
runs Prepare and Fill side by side like the desktop browser (each task in its own relayed
tab); Check/Correct on one application is refused while a batch holds it. Each
kind shares one fair slot pool (`op_slots.SlotPool`): `max_parallel_fills` for Fill
and `max_concurrent_jobs` for Prepare, split between that kind's running
batches by fewest slots held, then longest wait; a batch alone gets every slot and no slot
sits idle. The Workday one-fill-per-site set (`op_slots.WORKDAY_BUSY`) is process-wide.
`submit_guard.pace` already re-checks the daily caps inside its lock; the per-run auto-submit
cap stays per operation. Archive, Restore and undo-submitted still need every operation idle
(`registry_edit_idle`). The Apply page stacks one banner per running operation.

**Come back later** (`come_back.py`; `ApplySettings.come_back_stuck`, default on, and
`come_back_after_min`, default 3, range 1–30). A fill that stops for review or a one-time
code (not ready to submit, not a model outage, not "Pause on blocker", tab kept) moves to
the back of its batch instead of finishing: its slot and Workday site are released, it is
listed in the operation's `waiting`, and it comes back as a Continue fill (answers typed in
the tab are saved first by `_harvest_typed`) when its timer runs out, when the user presses
Retry now, or early once `answer_harvest`'s 20-second watcher sees every required question
the fill left answered and the page quiet for `come_back.QUIET_S` (30 s, from the page's own
`__rtLastInput` clock). OTP and CAPTCHA blocks use the timer only. A row settled by hand while
waiting is dropped (counted submitted when it was); a closed tab or "Leave it" leaves it in
Needs you. After `MAX_COMEBACKS` (2) it stays in Needs you as before; Cancel drops waiting
items there too.

**Workday (legacy engine).** `apply/ats/workday_flow.py` recognises each Workday screen from its
visible `data-automation-id` markers (`classify` is pure; captured screens live in
`tests/fixtures/workday/screens.json`) and waits for screen changes instead of sleeping:
posting (`adventureButton`, or `continueButton` for a saved draft) → Start dialog (only
`applyManually` is ever clicked) → Create Account / Sign In → apply steps (progress bar).
`workday_auth.handle_workday_auth` treats an existing session (`utilityButtonAccountTasksMenu`)
as signed in, waits for an auth form to be fully painted (`wait_for_auth_form_ready`: inputs,
submit, and the `click_filter` overlay — which paints last and alone carries the click
handler — stable on the submit) before filling, clicks auth submits through that overlay, and
re-clicks once only when the first click sent no request and changed nothing (a click that
reached Workday is never repeated: a second wrong-password attempt counts toward lockout).
Staying on the form with no error is `no_response`, not a rejected password; never fills the
`beecatcher` honeypot, ticks the Create Account terms box (`createAccountCheckbox`, account
creation only — a box that will not report checked is `terms_needed`), and hands over (never
guesses) when an account exists under an unknown password; each outcome has readable text in
`AUTH_HANDOFF`. Sign In comes first whenever an account could hold the password (a site the
vault has used, `created`/`signed_in`, or the applicant's profile password) and gets exactly one
attempt. A rejection on a site the tool never used falls through to Create Account, because
Workday says "wrong email or password" for a missing account too. There, "already exists"
hands over as `account_exists_other_password` without a second attempt. With no profile
password, a new site creates straight away with a generated password. A rejection ends the
submit wait as soon as the form shows its error. A successful sign-in marks the site
`signed_in`. `classify` calls a progress-bar shell `apply_form` only once a footer or a
`formField-*` shows; below ~800px the bar has no step names, and a bare shell is the
Create Account step still loading. Per step, `fill_ats_steps.py` waits for the step to render stably, then fills Workday
listbox dropdowns (`select_listbox`, Country first since it re-renders the form), Yes/No
radios (previous-employer answered from the resume's own employers), empty prompts whose
label maps to a profile fact ("How Did You Hear About Us?", `fill_prompts`), the Skills
prompt (`fill_skills`: the packet's tailored `skills` typed one search at a time; an option
naming the skill exactly or by its abbreviation — `field_matcher.match_skill_option`, RAG →
"Retrieval-Augmented Generation (RAG)" — is committed and verified by a new chip; the rest go
to ONE `hybrid_resolver.choose_skill_options` call with the options each search showed, and
a pick outside those options is dropped; unmatched skills are one review line), the
phone-code prompt, and on My Experience (only the sections the tenant actually shows) the `workExperience-N--*` / `education-N--*` rows
(`workday_repeaters.py`: exact or partial-agreeing row reuse, split MM/YYYY dates via their
display divs, existing answers never replaced; the school control is `schoolName` or a
`school` prompt, and each row field is attempted on its own so one failure names only that
field), plus `language-N--*` rows from the profile's Languages list (language, the
fluent checkbox, and each proficiency listbox by its label; levels match by rank via
`field_matcher.level_rank`, never upward). Self-identification answers match the form's long
wording (`field_matcher.eeo_pattern`: "No" → "No, I do not have a disability…", "I am not a
protected veteran"; "decline" is sent as a literal sentinel that picks the decline option and
is never typed); checkbox groups (the CC-305 disability form) go through
`workday_choices.fill_choice_checkboxes`, and the Self Identify step signs Name with the full
name and Date with today, leaving Employee ID blank (`fill_self_identify`). **Blank profile
facts are reported, never skipped silently**: a question whose label maps to a profile field
the profile leaves blank is recorded (filler.js leftover reason "Profile field is blank";
`workday_dropdowns.fill_dropdowns`/`fill_radios` `blank=`; the engine's `unsupported_fact`) and
grouped by `packet_profile_fields.missing_profile` into `FillResult.missing_profile`. `packet_profile_fields.PROFILE_FIELDS`
is the one registry of profile-backed keys (label, Profile page section, `common`);
`GET/PUT /api/applicant-profile` return `gaps` (common blanks plus any a stored fill met,
most-met first) for the Profile page banner and the Applications notice. `packet_profile_fields.DEFAULTS`
fills harmless blanks only (phone device type → "Mobile"); legal and self-identification
answers never get one. **Eligibility questions come from the profile**:
`ats_hints.AUTHORIZED_TO_WORK` (authorized/permitted/eligible to work, "can you provide proof
of eligibility") and `ats_hints.OVER_18` (never "under 18") sit before the Country rule, so
"…work in the country where this job is located" is not the Country field; `field_catalog`
reuses them. A follow-up revealed by an answer is picked up by `fill_dropdowns`' rescan, or,
after a model answer, by `resolve_step_blockers`' reveal rounds (≤2, only the new controls).
`packet_profile_fields.authorization_mismatch` withholds "Authorized to work" when the posting's location
clearly names another country than the profile's authorization country. Required Workday application consent/accuracy boxes are ticked and verified
(`form_routes.accept_workday_sync`); optional marketing consent is untouched. Workday's
"Something went wrong ... Error Code: VPS|" page (`workday_flow.recover_site_error`) is
refreshed up to 3 times per occurrence, 6 per fill, wherever it appears (entering the form,
after sign-in, at each step, after Save and Continue) before handoff. **The Review step is never
advanced**: its footer Submit shares Next's `pageFooterNextButton` id, so the step loop stops
on `is_review_step` and `_find_advance_button` rejects any submit-worded button.

**Searchable choices.** `field_matcher.search_terms` orders prompt searches (a school also
by campus: "University of California - Irvine" → "Irvine"); `closest_option` accepts
exact/alias, else — for school/major/how_heard/degree only — the one option containing every
word of the answer (ties go to review). A Workday prompt whose Enter commits a single result
by itself is verified by its chip. "How did you hear" falls back to "Other"
(`fallback_values`), and a "please specify" field right after it gets `how_heard_detail`.
Degrees: `field_matcher.degree_of` reads "BS"/"B.S."/"BSc"/"Bachelor of Science (B.S)" as one
named degree and "Bachelor's Degree" as the bare level. The packet's `degree_name` (the one
named degree in the resume rows at the first entry's level) is tried before `degree_level`
(`choice_values`); it picks its own name or abbreviation, else the bare-level option, and a
bare level never picks a named degree. `filler.js` mirrors this for native selects.
The Profile page's **Highest education completed** picker stores an explicit completed
qualification, with **Other** for custom text. Completed or ambiguous highest-education
questions use that field; blank stays unanswered. Explicitly pursuing or
completed-or-pursuing questions use the resume degree, falling back to the completed
qualification when no resume degree exists. Resume education rows still use their own
degree. Matching preserves GED versus diploma and broad versus named degrees; uncertain
options go to review. Legacy custom values remain editable, and a custom qualification
can select **Other** and fill its qualification detail without filling a school field.
Country is re-checked just before a step advances (a saved "Vietnam" re-labels the form);
the phone code must name the whole region (`_phone_option`), not merely contain it.

**Label reading (`filler.js`).** Beyond `for`/aria/Workday labels, a control's question is
the bare text of the ancestors holding only that control (Epic Games: placeholder "Enter",
no label element), minus widget, validation and live-region text. Field `name`s are read
with separators as spaces (`questions.first_name`); `educations[N].start_date.year|month`
are education dates; React Select inputs without `role=combobox` are dropdowns; a long
question never takes a short-field key (school, city, …). Workday's generic "Upload a file"
input reports its hint key and section heading, so it is attached as the resume.

**What a question asks, and its answer (`apply/answers/questions.py`).** One decision layer
serves every fill path: the generic filler, SmartRecruiters' screening step, Workday's
dropdowns, radios and prompts, and answer memory's canonical keys. The fills do not each
run their own regexes. The layer has three parts:

- **`classify`** runs its rules in this order:
  1. consent and "If other / if yes" follow-up questions, which get no key;
  2. derived-answer stems (enrolled now, degree finished by a date, GPA at least a
     threshold, located in or willing to relocate to a place, a prior internship,
     previously worked here);
  3. split-date parts, placed by their section (start or end);
  4. `ats_hints.SYNONYMS`, behind two gates: a question over 60 characters never takes a
     short identity key, and a Yes/No question only takes a Yes/No key.
- **`answers`** takes the answer from the profile or computes it.
- **`choose`** picks the one option that says that answer.

**How the generic fill uses it.** `fill_widgets._fill_frame` runs `filler.js` twice:

1. `scan` mode reads one entry per question. A radio, checkbox or `aria-pressed`
   toggle-button group counts once; Ashby's name-less radios group by fieldset.
2. `questions.plan_for` turns those entries into `{qid: {key, value}}`.
3. The filler sets each planned question. The plan's key wins, and a null key means leave
   the question alone. The plan's `value`, when set, beats the field value: an exact
   option, a date typed as the first of the month (a raw "2027-06" in a picker is
   May 31st west of UTC), a month name for a typeahead, or "City, State" for Location.

A combobox leftover carries the planned value to `_fill_declared_combobox`.
`selectorFor` only returns a selector that matches one element.

**The model fallback.** Choice questions that no rule keys go in one batch to
`answer.classify_questions` under the Heavy task model. It returns a key from the closed
`questions.MODEL_KEYS` list, or none. Each result is cached by wording and options (and
`_CLASSIFY_PROMPT_VERSION`). The key passes the same gates, and code still computes the
answer.

**Adding a case.** A new failure is a captured page in `tests/fixtures/forms/` with rows
in `tests/apply/answers/test_question_pipeline.py`, plus a rule fix in `questions.py`. It is never a
per-site branch.

**Reaching the form.** A wizard platform's posting page (an Apply control and at most two
chrome inputs, such as iCIMS's footer language picker) is entered once through that
control (`WizardAdapter.enter`). A fill that saw only unlabelled chrome hands the tab
over with `fill_outcomes.NO_FORM_MSG`, never "ready for review".

**Salary and revealed fields.** Salary questions are answered deterministically (no LLM) by
`apply/answers/salary.py`: `min(posted top, applicant top)` in the posting's unit, hourly ↔ yearly at
2,080 h. Posted pay comes from the listing's salary column, else the saved JD text; with none,
the applicant's top (hourly for intern/co-op titles, yearly otherwise) unless the question
names a unit. The range is `ApplicantProfile.salary_{hourly,yearly}_{min,max}`, seeded once
from the free-text `salary_expectation`; empty maximums leave salary for the applicant. The
fill runner adds `salary_expectation`/`salary_hourly`/`salary_yearly` (and `_number` forms
for number inputs) to the packet fields. `filler.js` reads a Workday question's label from a
multi-id `aria-labelledby` or its `formField-*` container, ticks a lone yes/no checkbox ("I have
a preferred name", `has_preferred_name`), and reports `revealed`, after which `fill_wizard.py` scans
the frame once more so the fields the tick revealed are filled.

**Applications page.** Rows in `store_models.REVIEW_STATUSES` (awaiting review/verification, fill
failed, submit unconfirmed) sit in a separate "Needs your review" table (`GET
/api/applications?group=review`, the working table uses `group=working`). A row with a task
running (`RUNNING_STATUSES`: filling, tailoring) stays in the table of the status it ran from
(`store_models.list_group`), so Retry on a "Needs you" row no longer bounces it to In progress
and back; it moves (and leaves the selection) when the task ends. Each row carries
`review_summary` (the first field waiting on the applicant, or the kind of hand-off). Sorting is
over the whole filtered list before paging; ties fall back to newest-discovered then company,
and Status sorts in pipeline order. The page's 2s poll refreshes the tables while an operation
runs, while a visible row is `tailoring`/`filling`, and once whenever the latest operation or its
state changes (`lib/applyPoll.ts`). All three tables collapse (URL params `review_closed`,
`queue_closed`, `archive_open`). Continue/Reopen bulk actions sit on the review table, where
every stopped fill lands. `GET /api/applications/open-tabs` (`browser.open_target_ids`, one CDP
`/json/list` call, lock-free) is polled every ~4s and on focus: a row whose recorded tab is gone
shows "Tab closed" and Reopen instead of Continue, and a reopen with no live tab skips the
confirm. An unreachable browser means "unknown" and keeps Continue offered.

**Resolver scope.** `hybrid_resolver`'s scan treats only real popup triggers
(`[role=combobox]`, `[aria-haspopup=listbox]`) as dropdowns, one per `formField-*`, and never
anything inside an upload widget (`select-files`, `file-upload-*`, drop zones) or a multiselect
prompt's containers — it opens each candidate to read its options, and opening "Select files"
raised the OS file picker. A `filechooser` listener on the fill tab swallows any picker a stray
click still opens (uploads use `set_input_files`). Each wizard step has a `StepLedger` per
frame shared by every resolver pass on that step: controls already resolved or already put to
the model are not reopened or re-asked, and passes after a rejected advance retry only fields
the form marks invalid (when it marks any) — a stuck field is retried alone, not the page.

The replacement async observation/action engine is under the internal
`APPLY_FILL_ENGINE=verified` switch; the default remains `legacy` until its Greenhouse,
Workday, submission, and live acceptance gates are complete. `dom_scan.js` is packaged as
Apply data and observes fields without writing. Python owns matching and policy, while
`controls.py` performs frame-scoped writes and re-observation. Review refresh and explicit
one-field corrections share the Apply operation lock; a correction requires a fresh
snapshot and state hash. Prepare records the source employment count with expansion output
so an empty expansion is accepted only when no source employment existed at preparation.
Prepare writes the expansion only for rows whose fill pastes it (`preparation.EXPANSION_ATS`:
Workday, SmartRecruiters; `preparation.expansion_ats` reads a row stored `unknown` by its
requisition key, so a short-linked SmartRecruiters row counts); other rows are eligible
without it and generate it on demand from the application's Files tab
(`POST /api/jobs/{id}/expansion`, `?force=true` to regenerate). A fill that lands on
Workday or SmartRecruiters with no entries in its packet writes the expansion then
(`fill_ats_steps._ensure_experience`), else adds the resume's entries without descriptions.
Workday fills a missing description from the resume bullets.

Platforms (plan P4-A): `store_models.AtsKind` also names Taleo, SuccessFactors, Oracle Cloud,
Jobvite, BambooHR, LinkedIn, Indeed and Handshake; `fetch_jd.detect_ats` and
`identity.canonical_key` recognise their URLs (`fetch_jd.AtsName` must match `AtsKind`, and a
test checks it). LinkedIn, Indeed and Handshake are assist-only like Workday
(`fill_buttons.ASSIST_ONLY_ATS`): filled, never submitted automatically. Multi-step platforms get a
`wizards.WizardAdapter` whose pure `classify(snapshot)` names the screen. Each fill step
first hands over a sign-in, account creation, an emailed code or a closed posting (before
anything is typed), and a review page ends the loop like Workday's Review step. Workday
itself stays on `workday_flow`; `WorkdayWizard` only renames its states. `filler.js` and
`filler_readiness.js` search open shadow roots (`deepQueryAll`; label and radio-group
lookups use the control's own root). `python scripts/ats_stats.py` counts rows by
re-detected ATS and status, to choose the next adapter.

Nightly: enable `apply.enabled` in settings, or run `python scripts/apply_daily.py`. List
README section names with `python scripts/apply_daily.py --list-sections <url>`. SPA route
`/applications` (working and archived tables) and `/applications/:applicationId`
(saved overview, documents, application content, and form review). The list API accepts
`archive=active|archived|all`, case-insensitive `q` over company/role/location, status,
sort/direction, limit, and offset. Its default archive scope is `all` for existing clients.
`POST /api/applications/archive` accepts 1–500 IDs and a boolean `archived`, returning
successful IDs and per-record errors. Archive is manual and independent of status;
restoring a submitted record leaves it submitted. Archived rows remain readable and in CSV
but cannot be prepared, filled, retried, or corrected until restored. The registry edit
uses nonblocking Apply/daily worker gates plus the workspace lock and returns 409 if busy.
MCP tools:
`list_applications`, `get_application_packet`, `answer_application_question`,
`mark_application`, `record_outcome`, the email tools `email_search_plan`,
`submit_job_emails`, `list_email_proposals` (below), and the apply-assistant tools in §9's
MCP entry.

**Fit tiers.** `apply/funnel/fit.py` (pure, no LLM) grades a posting from checks, each
ok/warn/fail/unknown with a sentence: `coverage` (must-haves matched, the page's once
tailored), `grad_window` (class-of / graduating-between / return-to-school wording against
the student's graduation month; `masters_admitted` counts as returning), `sponsorship`
(posting wording against the profile's `requires_sponsorship_*`; unset → unknown, a
no-sponsorship posting then warns), `experience` (`eligibility.min_required_years`: ≤ 1 ok,
≤ `max_years` warn, more fail), `seniority`, `lane` (only when lanes are picked:
`backend_swe`, `ml`, `data`, `frontend` title patterns), `location` (a country outside
`authorization_countries` warns) and `work_authorization` (citizenship/clearance reasons
fail). Any fail → C (long shot); no warn and coverage ≥ `tier_a_coverage` (0.7) → A
(strong); else B. Settings live in `ScreenSettings` (`tier_a_coverage`, `max_years`,
`lanes`, `masters_admitted`; Apply › Filters for every source › Fit tiers). Tiers are
worked out when a row is read (`fit_rows.for_row`, cached by row revision plus a digest of
settings, profile and resume), never stored, so an edit re-tiers every row; nothing is
filtered by tier unless asked. `ApplicationOut.fit` carries `{tier, checks, coverage}`;
the list takes `tier=A|B|C` and `sort=fit` (tier, then coverage). UI: a Fit column on In
progress (optional on Needs you and Done) with the chip A = ready, B = neutral, C =
attention, its tooltip listing fails and warnings; a fit filter beside the status filter;
every check on the Overview's Fit notes; the tier on Tracker cards (`BoardCard.fit_tier`).
`scripts/evals/fit_replay.py` replays tiers over a copy of a profile's data against mail
outcomes (gate: no posting that answered with an assessment or interview in C).

**Fit on an application's Overview.** `detail/FitNotes.tsx` (logic in
`lib/fitSummary.ts`, no model call, no score) lists the must-haves the tailored page shows
(`coverage_funnel` keywords whose page status is expressed or demonstrated) and words
every screening flag that did not reject the row (`eligibility_flags` ∪ `screen.flags`:
language level or unlisted language, years asked for, seniority mismatch, returning-intern
or enrollment wording, a level token in the title). Codes with no wording are left out;
gaps stay in the run report below it.
Under it, `detail/ReferralLinks.tsx` (logic in `lib/referralLinks.ts`) offers two
LinkedIn people searches, "<Company> recruiter" and "<Company> <role keyword>" (the title
minus term, year, level and location words). They are plain links the user opens in the
browser; the app never fetches or visits LinkedIn.

**What was sent, and what happened next.** `store.set_status` calls
`apply/funnel/attempts.on_status`: a row moving into `submitted`/`submit_unconfirmed`
from a status that was not already sent gets a `SubmissionAttempt`, a read-only copy of
the resume and cover letter (PDF and Word), `packet.json`, `bullets.json`,
`requirements.json`, `coverage.json`, `jd.txt` and `fill.json` under
`APPLICATIONS_OUTPUT_DIR/<source_job_id>/attempts/<n>/`, each SHA-256 hashed. The method
comes from the status note (`auto_submit` → auto, `attempts.MONITOR_NOTE` → monitor, else
manual); `confirmed` is True only when the app itself sent the files and saw the
confirmation, so a manual mark records the prepared files with the upload unconfirmed. A
later confirmation of a `submit_unconfirmed` row updates the same attempt; undoing a
submitted mark voids it (files kept). A copy failure is recorded on the attempt and never
blocks the status change. Outcome events (`store_models.OutcomeEvent`, routes in
`web/routes/outcomes.py`) are recorded on archived rows too; a correction adds a
replacing event and voids the old one, and nothing is deleted. `outcomes.hiring_progress`
derives `stage` (furthest of applied → assessment → interview → offer → hired),
`closed` (latest of rejected/withdrawn/ghosted/offer_declined, cleared by a later step)
and `responded` from live events plus legacy `interview`/`rejected`/`ghosted` statuses,
so old rows are never rewritten and the operational status stays `submitted`. The list
route's `hiring=` filter (the Done tab's "What happened" options, sent as `hiring:<key>`
through the status filter) and the CSV (`hiring_stage`, `hiring_closed`, `<step>_on`)
read it. `store_stats.outcome_cohort` counts only applications sent at least
`COHORT_DAYS` (21) ago, so every rate in the pipeline banner has the same denominator,
and keeps silence (`no_reply`) apart from rejection.

**Skill gaps across postings.** `apply/funnel/skill_gaps.py` (pure, no LLM) reads the
coverage funnel (`coverage.read`) of every pursued row (screened in or later, not a
duplicate, one per tailored run) and lists, by distinct postings, the must-haves the
master resume does not back (`resume is None`) and, apart, the ones it backs that the page
did not show. Each posting counts by its coverage share (`in_resume / total`), so a gap in
a near-miss ranks above one in a posting that was never close. The route
(`GET /api/applications/skill-gaps`) passes the current resume's `known_terms`, which
drops a gap the resume has backed since that run. Rows without a tailored run have no
funnel and are only counted (`uncounted`). The pipeline banner shows the top five of each
under its stages (`SkillGapLines.tsx`, option `pipeline_banner.show_gaps`; not in the
compact line).

**Interview prep and follow-ups.** Both read what the employer received through
`apply/funnel/sent_copy.load`: the latest live attempt's copy, or, for a row sent before
attempts existed, its run folder (`based_on` says which). A reused run's requirements are
dropped (they were another posting's). `pipeline/interview_prep.prepare` (purpose `prep`,
`_PREP_PROMPT_VERSION`) takes a round (recruiter screen, technical, behavioral, final),
the requirements, the sent bullets and cover letter, the must-haves the resume lacks
(coverage `resume is None`) and earlier outcome notes; it returns likely questions tagged
by source, STAR stories citing bullet ids, and questions to ask. A story citing no sent
bullet, or whose parts fail `sent_claims.check_claims` against only its cited sent text
(no current master-resume context, tags or posting numbers), is left out with a note.
Sent bullets removed from the current master still support a draft, with a warning to
check whether they were removed to correct a fact. Gap questions get no drafted answer
(the 4d gap-bridge carve-out was not shipped). `probe_points` (no LLM) lists sent bullets with a
number or an ownership verb. `POST /api/applications/{id}/interview-prep` (409 with no
tailored run) captures the profile and destination before drafting, runs unlocked in
that profile's context, and re-checks the active profile under the template lock before
saving `APPLICATIONS_OUTPUT_DIR/<id>/interview_prep/<stage>.json` (409 if it changed);
the GET lists them. `pipeline/followup_note.draft` (purpose `followup`) writes a 60–120
word follow-up or thank-you for email, LinkedIn or a portal; each line passes
`sent_claims.check_claims` against the sent bullets plus typed facts (name, recipient,
company, role, send date,
event notes, salutations, days, months), else a claim-free template replaces it with a
warning. A row with no run still gets a note (with no bullets, any claim falls back).
Nothing is recorded until the student presses Mark as sent (`followup_sent`).
`apply/funnel/followup_due.state` (pure; UTC days, like send dates) offers a follow-up at
10+ days with no employer reply, under 2 sent and 7+ days since the last, and no
`employer_timeline` date still ahead; a thank-you after a completed interview (or after
a scheduled interview's date has passed) with nothing sent since; and `stale` at 60+
days silent with no pending employer timeline. An undated legacy timeline gets seven
days from its recorded date; the Outcome form requires an expected reply date for new
timelines. `ApplicationOut.follow_up` carries it on the detail response;
`GET /api/applications/follow-ups` lists due and stale rows and
`POST /api/applications/no-reply` records `ghosted` on rows still stale (never
`rejected`); no UI calls either since the Apply-page Follow up line was removed
(2026-10-23). Routes live in `web/routes/after_send.py`, registered
before `applications` so `follow-ups` is not read as an id, and run on the Light model
(`job_routing.pinned_role("light")`). UI: `FollowUpTile`, `InterviewPrepTile` (shown once
an interview is recorded) in the Outcome tab.

**Offline report.** `apply/funnel/report_html.build` (pure) renders the registry as one
self-contained HTML file: inline CSS and SVG, no scripts or external assets, every value
escaped, dark mode by `prefers-color-scheme`. Cards: sent (by the app / marked by hand /
not confirmed), prepared but not sent, reply, interview and offer rates over the
`store_stats.COHORT_DAYS` cohort (count of a stated denominator), explicit rejections,
no reply yet, and marked "no reply"; silence is never a rejection. A funnel (Sent,
Interviewed, Offer, Hired) counts the furthest stage ever reached, so an interview before a
rejection still counts; then sends per week, breakdowns by source and by ATS, and every
sent row newest first. `GET /api/applications/report.html` (in `after_send`) downloads it;
the In progress toolbar's "Download report" / "Save report…" button and Ctrl+K command
fetch it. "Sent" is one definition everywhere: `outcomes.SENT` (an unconfirmed submit
included), which the progress banner's stage counts now share.

**Email updates (through Claude Desktop).** The app holds no mail credentials and sends no
email text to a model. Claude Desktop's own Gmail connector reads the mail, following
`src/resume_tailor/agent_kit/skills/email-outcomes/`. MCP `email_search_plan` returns the Gmail query from
`GET /api/mail/search-plan`: `after:` the last sync (30 days back the first time),
`-in:sent -in:drafts`, never limited to the inbox, OR-ing application-system sender domains
(`mail_signals.ATS_DOMAINS`, subdomains folded) with the quoted names of companies whose
applications are prepared or sent and not closed (subject words instead past 40
companies). `submit_job_emails` posts at most 50 messages (`message_id`, `sender`,
`subject`, `date`, `body` ≤ 4,000 characters) to `POST /api/mail/messages`.
`apply/funnel/mail_signals` (pure) classifies each from its subject and first 700
characters with fixed phrase lists, in priority order offer > rejected > interview invite
> assessment > "sent" (an acknowledgement); job alerts and newsletters are ignored, and it
never proposes `hired` or `offer_declined`. `match` scores each prepared or sent row:
company named +3, the company's own mail domain +2, a requisition id
(`submission_monitor.requisition_ids`) +5, role named +2, the row's ATS sender +1. It needs
a company, domain or requisition reason and a score of at least 3; a tie is unclear, with
the tied rows as candidates. `check` flags a proposal that contradicts the record (a
rejection after an offer, an interview on a closed row, a date already recorded).
`apply/funnel/mail_inbox` keeps one proposal per message in `mail_inbox.json` beside the
registry: a 500-character excerpt cleaned by `posting_guard.guard`, every message id ever
seen (re-posting adds nothing), and `last_synced`. Nothing reaches an application until
the student accepts it on the Tracker card (`useTrackerBoard`, `GET /api/mail/proposals`,
`POST …/{id}/accept {signal?, app_id?}` or `…/dismiss`); the type and the application can
be changed first, and an unmatched email lists every open application. Accept adds an
outcome event (`source="mcp"`, dated by the email, note `From email “<subject>”`) inside
`store.update`, or for "sent" moves a `submit_unconfirmed` (or prepared) row to
`submitted` with the note `Confirmed by email: …` (the attempt stays unconfirmed: the app
did not upload it); a row already submitted is left alone. "Accept all matched" skips
flagged and unmatched emails. MCP `decide_email_proposal` accepts (with `app_id`/`signal`
corrections), dismisses or undoes the same way; the agent kit tells agents to act only on
the student's word.

**Email updates (the app's own mailbox check).** For a mailbox Claude Desktop cannot
reach, Settings › Email saves an IMAP account per profile (`mail_settings.json` beside
`mail_inbox.json`; the password only in `infra/secret_store` as `profile:<id>:mail:imap`,
never in a file, a response or a log). `apply/funnel/mail_imap` (stdlib `imaplib`, no
LLM) is read-only by construction: TLS only (993, or STARTTLS on 143), every folder opened
with EXAMINE, every fetch a `BODY.PEEK`, and its `_Box` wrapper has no command that flags,
moves, copies or deletes. It skips sent, drafts and trash folders, searches `UID SEARCH
SINCE`, and reads headers first; a body (first 300 KB) is fetched only when the sender is
an application or hiring system (`ATS_DOMAINS`, `HIRING_HOSTS`: assessment and scheduling
tools), a company of a prepared or sent application appears in the sender or subject, or
the subject has job words. A plain-text part that is blank or a stub gives way to the HTML
one. `list_headers` and `read_one` (`GET /api/mail/mailbox[/{id}]`, MCP `list_mailbox` /
`read_mailbox_email`) read the mailbox live and save nothing: every message by sender and
subject with `picked_up` (what the filter chose), and one message's text, so an agent can
catch what the filter missed. `Settings.blocked_senders` (Settings › Email › Hide mail
from) leaves domains or addresses out of all of it and deletes their stored copies; a
blocked domain's careers address still gets through. Raising `mail_sync.READER_VERSION`
makes the next check read again from the first application sent, giving emails that led
to no proposal a second look. HTML goes through `fetch_jd.extract_fragment_text` and
`posting_guard.guard`, capped at 4,000 characters; the key is the Message-ID, else
`imap:<folder>:<uidvalidity>:<uid>`. `apply/funnel/mail_sync` runs one check at a time
(the first tick after startup, then every 1/3/6/12 hours, or Check now; `web/app.py`'s
`mail-sync` thread ticks each minute), for the active profile only (a profile switch
during a check discards it). It reads from a day before the last check, or from the first
application sent, and ingests in posts of 50 with `require_match` (an email matching no
row is ignored unless a hiring system sent it, and so is every acknowledgement except one
naming a single `submit_unconfirmed` row, which confirms it). A footer-link site's name
(LinkedIn, Indeed…) counts as "company named" only in mail from its own domain. `classify` matches on normalised text
(NFKC, straight quotes, whitespace collapsed) and skips a phrase inside a conditional
sentence ("if you are not selected…"); newsletter wording blocks every signal except a
rejection. A proposal is `confident` when it is a rejection matched to exactly one sent,
open row by its requisition id or role, with no flag. With "Close confident rejections
automatically" on (off by default; switching it on closes the pending ones at once),
`mail_inbox.auto_close` records each as a `rejected`
event (`source="monitor"`, note `Closed from email “<subject>”`); the Tracker lists the
last 14 days' (`auto_closed`) with Undo (`POST /api/mail/proposals/{id}/undo` voids the
event and puts the email back to pending, never to be closed automatically again). Routes:
`GET|PUT|DELETE /api/mail/account`, `POST /api/mail/account/test` (409 refused login, 502
unreachable) and `…/check`; `GET /api/tracker` adds `mail` (configured, last check, error,
running). Claude Desktop posts get the same `confident` marking and auto-close.

**Saved job email and action items.** Both mail paths (the mailbox check's `mail_sync._run`
and `POST /api/mail/messages`) also save every message they read to the `mail_messages`
table (`storage/db.py` migration 4; `apply/funnel/mail_store`, keyed like the proposal:
sha256 of the Message-ID, first 16 hex). Stored: sender, domain, subject, received date,
the guarded body (≤ 4,000 characters, the same text ingest saw), the `classify` signal and
the `match`ed row; kept 180 days, wiped by Settings › Email's Forget (`mail_sync.forget`).
`GET /api/mail/messages` (`q` over subject/sender/body, `since`, `signal` (`none` = not
classified), `company`, `app_id`, `limit` ≤ 100) returns 300-character previews and
`total_stored`; `GET /api/mail/messages/{id}` the full text. `apply/funnel/mail_actions`
(pure) turns assessment and interview-invite mail from the last 60 days into action items,
grouped by application (else company) and kind: the due date is stated in the text
("within N (business) days/hours", "expires/by/before/deadline <date>" in month-name, M/D/Y
or ISO form) or the newest email + 3 days. An item is done when the student marks it
(kv `mail_actions_done`), when all its proposals are dismissed, when a later or closing
outcome event is dated on/after it, or when a rejection arrives after it; text saying the
invite expired makes it `expired`; overdue/expired items drop after 14 days. Routes:
`GET /api/mail/action-items?include_done=` and `POST …/{id}/done|reopen` (404 unknown).
The "Action needed" strip (`components/ActionNeeded.tsx`, logic `lib/actionItems.ts`) sits
under Apply's header and the Tracker's mail line, polls adaptively and notifies for new
items; Open email shows the saved text. The Tracker's mail line warns when automatic checks
are off (`MailStatus.every_hours == 0`).

**Tracker board (`/tracker`).** Every Done (archived) row as a card, in columns derived
from `outcomes.hiring_progress`, never stored: Not sent (screened out, skipped or
archived by hand; hidden at first, never movable) · Applied · Assessment · Interviewing ·
Offer (hired shares it) · Closed (the reason, and the furthest stage past Applied). A
`submit_unconfirmed` row is not in Done, so it is not on the board. `apply/funnel/tracker`
(pure) turns a move into events, dated today, note `Moved on the tracker`: forward adds
the column's step (`assessment`, `interview_invited`, `offer`); back voids the live events
ranked above the target, then any closing event left after the last remaining step (a
rejection those steps had overtaken, or the card's own close), and adds the target's step
if the card never reached it; Closed needs a reason (rejected, ghosted, withdrawn; offer
declined only after an offer), and a new reason voids the old closing event. A close is
dated today, or the latest live event's date when one is later (an interview scheduled
next week), since stages are read in date order. Nothing is deleted. A move returns a
receipt (`added`, `voided`); `undo` voids what it added and re-adds copies
(`replaces=<old id>`, same date and source) of what it voided, in their original order
(same-day events are read in list order), and refuses once the card has changed since. A stage held by a legacy status (`interview`,
`rejected`, `ghosted`) cannot be voided, so a move that leaves the derived column short of
the target is refused (409) and nothing is saved. Routes (`web/routes/tracker.py`):
`GET /api/tracker` (cards with their pending email proposals, the unmatched or off-board
proposals for the tray, per-column counts, `last_synced`), `POST /api/tracker/{id}/move
{column, reason?}` and `…/undo {receipt}`, both inside `store.update`, refusing rows not in
Done. The page drags natively (or uses each card's ⋯ menu), moves optimistically with
rollback, and offers Undo in the status bar; card emails are accepted or dismissed through
the mail routes above, and a tray email dropped on a card asks before recording. Hidden
columns are per browser (`rt.tracker.hidden.<workspace>`); filters live in the URL.

**Pay benchmarks.** The `research/` package holds facts about the market. None of it is
ever resume support: no fabrication-guard source, no bullet tags, no prompt context.
- `pay_parse.posted_ranges` (pure) reads base-pay figures and ranges with their currency
  (USD, CAD, GBP, EUR, AUD) and period (hour, week, month, year), plus the sentence each
  came from. It reads a minimum and maximum written apart as one range. It skips bonus,
  equity, relocation, housing, funding, revenue and per-mile figures, and anything in
  millions. With no period word it infers one from the size only (7–300 an hour,
  15,000–1,000,000 a year). A worded period the figure cannot be gives way to its size.
  "Salary" alone is not a period word. It is separate from
  `apply/answers/salary.parse_pay`, which answers forms and is unchanged.
- `pay_level` gets a role family (first match in a fixed order) and a level (intern,
  new grad, mid, senior, staff, manager) from the whole title.
- `pay_index` collects every row's listing `salary` plus its saved `jd.txt`. Parsing is
  cached in memory per file (path, size, mtime); there is no index file.
- `pay_import` reads CSV or XLSX (`openpyxl`, ≤ 5 MB, ≤ 20,000 rows) through a column
  mapping the student confirms. A row with no role, currency, period, or low+high or
  median is rejected with a reason. Datasets are app-wide JSON in
  `DATA_ROOT/pay_data/<id>.json`, each with its name, source, as-of date and rejected
  count.
- `pay_bench.benchmark` returns up to three groups, each excluding the posting itself:
  - other roles at the same company;
  - the same family and level in the posting's state (or city when no state);
  - the same family and level anywhere.

  Each group is split by currency and period, never converted or mixed. Percentiles
  (p25/median/p75 over midpoints, or a row's median) appear from 5 figures. Below that the
  figures are listed.
- Routes (`web/routes/pay.py`):
  - `GET /api/applications/{id}/pay`;
  - `POST /api/pay/datasets/preview` (multipart, nothing saved);
  - `POST /api/pay/datasets` (file plus `mapping` JSON, `name`, `source`, `as_of`);
  - `GET /api/pay/datasets`;
  - `DELETE /api/pay/datasets/{id}`.
- UI:
  - a "Pay" row on an application's Overview, with the source sentence on hover;
  - a "Pay for similar roles" tile (`detail/PayTile.tsx`, `lib/pay.ts`), worded as
    posted ranges and never as an offer estimate;
  - Settings › Data & backups › "Pay data" (`PayDataCard`, `PayImportDialog`).

**Company research.** Facts about an application's company, each quoted from a page
read for it. It runs only when the student asks, never nightly, and the facts are never
resume support.
- Fetching: `infra/polite_fetch.Fetcher` is the one door for page reads.
  - GET only, user agent `ResumeTailor/<version>`, 20 s timeout, 5 MB cap.
  - At most 5 redirects, followed by hand; each hop is checked again.
  - http(s) only, no credentials in the address. A host that resolves to a non-public
    address is refused before the request and again at connect time
    (`_GuardedBackend`). No proxy from the environment.
  - robots.txt (`infra/robots.py`): the ResumeTailor group, else `*`; the longest match
    wins and a tie goes to Disallow. 404/410 allows everything; any other failure blocks
    the host. Read once per host per fetcher.
  - `research/pages.py` turns a page into text: the `<head>` is dropped (its title kept
    apart), then the posting extractor and `posting_guard`; capped at 8,000 characters.
- Search (`research/web_search.py`): Brave (`BRAVE_SEARCH_API_KEY`) before Tavily
  (`TAVILY_API_KEY`), both saved keys; with neither, nothing is searched. Queries are
  `"<Company>" official site` and `"<Company>" news`. Hits are leads, never sources.
- Sources, in order (`research/company_sources.py`):
  1. the posting's "About …" section, else its first 6,000 characters;
  2. the Greenhouse board blurb (`boards-api.greenhouse.io/v1/boards/<board>`);
  3. the official site (a URL given, else a hit whose domain matches the name): its
     homepage plus the given page or the first of /about, /about-us, /company;
  4. up to 3 news pages, one per domain, no social sites;
  5. pages and notes the student adds.

  Links inside postings are never followed.
- Extraction (`pipeline/company_research.py`, purpose `research`, Light model): up to 12
  facts, each with a source id and a verbatim excerpt. Sources are framed as untrusted.
  `check_fact` keeps a fact only when the excerpt is in its source (case, whitespace and
  quote marks folded), its numbers are in the excerpt, and its capitalised names are in
  the excerpt or the company name (a sentence's first word is exempt unless it looks
  like a brand). Failures are dropped and counted. The raw reply is cached under
  `config.fingerprint("research")` and the source hashes. At most 36,000 characters of
  source text go into one request.
- Store (`research/company_store.py`): `DATA_ROOT/company_research/<slug>.json`, the
  slug from `identity.normalize_company`, so it is app-wide and shared by applications
  to the same company. Fresh for 30 days, then the UI says so. A removed fact's id (from
  its text) is kept in `removed`, so re-extraction never brings it back.
- `company_run.run`: a first research or Refresh reads the automatic sources again and
  re-reads the pages and notes added before. Adding a page or note reads only that.
- Routes (`web/routes/company_research.py`): `GET`/`POST
  /api/applications/{id}/company-research` (`site_url`, `urls`, `notes`, `refresh`) and
  `DELETE …/company-research/facts/{fact_id}`.
- UI: a "Company" tile above the posting on the Job description tab
  (`detail/CompanyTile.tsx`, `CompanyFacts.tsx`, `lib/companyResearch.ts`). Each fact shows
  its quote, source link and date. The tile has Research company, Add a page or note,
  Refresh and Remove, plus the caption "Never counted as your experience".
- Display only: putting facts into cover letters failed its eval on 2026-10-23
  (`docs/notes/cover-letter-and-claims.md`).

**Evidence intake.** Resume items read from GitHub repositories and documents the student
adds. Nothing reaches the resume until the student decides each item.
- Sources (`importing/github_evidence.py`, `evidence_sources.py`):
  - GitHub, by username (owned repositories, most recently pushed first, at most 20) or a
    repository link. Each repository's text is its name, description, the languages
    GitHub detects and its README (markdown images, links and code blocks removed).
    Reads go through `polite_fetch`. A saved `GITHUB_TOKEN` is sent to api.github.com only.
  - Attribution from contributor counts: own (80%+ of commits), contributed, unknown (the
    student is not counted), fork (shown, never scanned).
  - Pasted text or a .txt/.pdf/.docx (5 MB): a syllabus, reference letter, write-up or
    other document.
  - Every text goes through `posting_guard` and is capped at 8,000 characters.
- Proposals (`pipeline/evidence.py`, purpose `evidence`, Light model): one call per
  source, started by hand (Scan; a pasted or uploaded document scans when added). The
  model reads a compact resume view (entry ids, bullets, skills, coursework). It returns
  up to 8 items: a bullet for an entry, a new project, a skill for an entry, or a course.
  Each has a verbatim excerpt and a basis (stated or inferred); an inferred item asks a
  question first.
  - `check` drops an item when its excerpt is over 400 characters or not in the source
    (markdown emphasis, code ticks, table pipes and list dashes are removed from both
    sides first); when a bullet fails `fabrication.check_fabrication` with the excerpt as
    its only source; when a skill or course is not named in its excerpt; or when it is
    already on the resume. Ordinary words are not checked, so a bullet can still add a
    purpose the quote lacks; the Add dialog shows the quote beside the editable text.
  - Syllabus skills, and bullets, projects and skills from a repository the student did
    not mostly write, are forced to inferred.
  - The raw reply is cached under `config.fingerprint("evidence")`, the source hash and
    the prompt.
- Store (`content/evidence_store.py`): workspace `evidence.json` beside the master resume.
  It holds sources, proposals (pending, added, matching_only, dismissed; ids hashed from
  what they propose, so a rescan never offers a dismissed item again) and `matching`.
- Decisions (`web/routes/evidence.py`, `/api/evidence/...`):
  - Add to resume (`content/evidence_accept.py`) writes the student's edited text, with
    the Extra skills they tick, through the resume save (a version, a backup, a skill
    refresh) under `template_ops.LOCK`.
  - Matching only keeps a skill on its entry's bullets for matching. It joins inferred
    skills in `tag_infer.prepare_run`/`annotate_cached`, `skill_refresh.cached_inference`
    and the screen, and never reaches `Bullet.tags`, `Project.tech`, the Skills section
    or the guard. `GET /api/master-resume/skills` returns it as `evidence`.
  - Dismiss, and Undo (reopen) for a dismissed or matching-only item.
- UI: `/resume/evidence` (`pages/resume/EvidencePage.tsx`, `evidence/`), linked from the
  Resume page's import tile. Add a source and the sources list on the left; items waiting,
  grouped by source, on the right, each with its quote, a Stated/Suggested chip and the
  question. Add is held while the editor has unsaved edits. The editor shows kept skills
  as "From evidence (matching only)".

For postings stuck in `needs_browser` (HTTP + CDP could not extract enough JD text), the
agent kit skill `src/resume_tailor/agent_kit/skills/apply-from-queue/` is the manual
fallback — it opens the posting, starts `tailor_application` with the copied JD text, then
`send_to_apply` links the run to the row, ready to Fill. It never fills or submits ATS
forms; the deterministic filler does that and the student submits.

---

## 4. Vocabulary and bullet skills

`config.TAG_ALIASES`/`VERB_FAMILIES` are composed at runtime from **one always-on
dictionary**: the shipped `library_seeds/dictionary.json` (terms with their spellings,
plus opening-verb families) minus what the user hid, plus what the user added.

- **`libraries.py`** is the engine. User edits live app-wide in
  `data/libraries/vocabulary.json` (`UserVocabulary`: added spellings/terms/verbs, hidden
  built-ins), shared by every profile and never rebound per workspace. Built-ins can be
  hidden, never deleted; additions can be removed. `resolve_effective` composes the
  dictionary (memoised; chain-repairs an alias whose target is itself an alias) and
  `apply_to_config()` rebinds `TAG_ALIASES`/`VERB_FAMILIES` to *new* dict objects —
  `config.verb_family`'s index cache invalidates by identity, not equality.
- **Migration** (`migrate_legacy`, run by `reload()`, idempotent via
  `migrated_workspaces`) folds the old per-profile pack overrides and edited/custom packs
  into the user store and renames `libraries/packs/` to `packs.migrated/`.
- **Per-workspace `libraries.json`** now holds only pending `proposals` and `rejected`
  entries (generated from that profile's runs); approving one writes the app-wide store.
- **Bullet skills are computed** (`content/bullet_tags.py`). A bullet's match tags are
  its Extra skills (`Bullet.tags`, optional, stored as typed) ∪ skills **detected** in its
  text (dictionary terms/spellings plus the resume's own Skills items, project tech and
  coursework; one- and two-letter names and ordinary-English words in `AMBIGUOUS` need
  capitals) ∪ skills **inferred** by `pipeline/tag_infer.py`. Everything is canonicalised
  at read time, so vocabulary edits never rewrite resume data. Selection, coverage, the
  gap report, merge affinity (without inferred) and JD canonicalisation
  (`known_terms`) read match tags; the Skills pool reads Extra skills + detected surface
  text (`skill_evidence`).
- **`tag_infer.py`** asks the extract-purpose model which skills each bullet shows, one
  batched call per uncached chunk; cached in the workspace's `inferred_tags.json` (format
  v2: one table per model identity, `_PROMPT_VERSION` +
  `config.fingerprint("extract", include_guidance=False)`, keyed by bullet-text hash). The
  profile guidance is not in the key (the prompt never reads it; keying on it split the
  cache between the Apply screen and the tailor run). The three most recent models' tables
  are kept, pruned only of bullets that no longer exist; a v1 flat file migrates on read
  with no model call; concurrent `ensure` calls for one file and model infer once. The
  server warms the active profile at startup (`web/app.py` lifespan). Every master-resume save
  schedules `web/skill_refresh.py` (coalesced background thread, under the saving profile's
  context and Tailor routing); each run calls `prepare_run` first, which fills anything
  missing and installs the run's annotation. A failed call is a run warning, never an
  error. **Inferred skills are matching-only** (§10).
- **Weak openers** (`config.WEAK_OPENERS`: assisted, helped, handled, ...) are not a
  dictionary field: `bullet_checks.verb_collisions` flags them like a repeated opener and
  the run report counts them (openers are never repaired after drafting since 2026-10-16;
  the draft prompt asks for varied openers instead). Hiding a
  verb does not ban it (an unclassified verb is never flagged); the constant does.
- **`propose.py`** drafts new spellings/verb assignments from a run's own near-miss
  keyword gaps and unclassified opening verbs, then a deterministic code-side filter
  enforces every hard constraint (a spelling's target must be a skill the resume shows,
  a verb family must already exist) — same "model selects, code enforces" split
  `facets.py` uses for renames.

---

## 5. Template generation

Four modules: `template_analyze.py` inspects an upload deterministically (no LLM, never
mutates) and proposes a mapping; `template_profile.py` is the Pydantic schema for that
mapping; `template_build.py` (via `scripts/build_template.py`) is the *only* code that tags
`main_template.docx`; `docx_text.py` reconciles `python-docx` character offsets with the
runs at those offsets (see §8). Calibration mirrors this split: `resume_tailor.document.calibrate`
holds the logic, `scripts/calibrate.py` is a thin CLI wrapper.

`template_build` clones one entry per section as a prototype, tags it, and deletes the
rest. Formatting is inherited from real XML rather than reconstructed: each tagged literal
or field is rebuilt as its own run, cloned from whichever source run covered that character
range in the upload.

**Two build modes**, recorded as `TemplateProfile.section_mode`. **Every new template is
`"generic"`**; `"fixed"` survives only for profiles saved before that and is pending
removal (one release after the startup migration below shipped).

- **`"generic"`** (every new import): tags **one shared
  `{%p for section in sections %}` block**: a cloned, `{{ section.title }}`-tagged heading
  paragraph (`TemplateProfile.heading_prototype`, the formatting donor — the first
  detected heading) followed by one
  `{%p if section.kind == '<kind>' %}` branch per enabled kind — independent blocks, not an
  `elif` ladder, so a kind with no prototype is just omitted with no ladder bookkeeping.
  Each branch has its own `{%p for <var> in section.entries %}` loop reusing the *exact*
  loop-variable names fixed mode uses (`job`/`proj`/`edu`/`group`/`bullet`/`detail`, plus
  new `item` for `list`). Which sections actually appear, in what order, under what title,
  is decided entirely by `MasterResume.sections` at *render* time — the template itself
  needs no rebuild to add, rename, or reorder a section. `TemplateProfile.sections:
  list[DetectedSection]` (what the analyzer found, in doc order) has **no effect on the
  build** — it drives the wizard's confirmation display and the title sync below; only
  the five kind-level prototype mappings (`experience`, `projects`, `list_section`,
  `education`, `skills`) matter to `build_generic`.
  - **Every heading takes the donor's formatting.** A heading whose paragraph or first-run
    properties differ from the donor's (ignoring rsids, numbering and explicit "off"
    toggles) is named in a non-blocking `TemplateProfile.warnings` entry
    (`heading_uniformity.heading_differences`) — never a reason to fall back to fixed.
  - **Titles come from the resume.** Installing a template (`template_install.
    install_baseline`, before any calibration) or converting the live one copies its
    heading text into the active resume's section titles — the n-th section of a kind
    takes the n-th detected heading of that kind (`content/section_titles.sync_titles`,
    written by `web/section_title_sync` through the versioned master-resume writer and
    reported as `TemplateBuildResponse.title_changes`). Switching between saved templates
    never rewrites titles.
  - An empty section renders no heading at all.
- **`"fixed"`** (legacy): one hard-coded `{%p for job in experience %}`-style loop per
  kind, anchored on that kind's own heading paragraph, which keeps its own literal text
  and formatting. Same-kind sections share the one physical heading; renaming/reordering a
  section has no visible effect, and Include's section order is ignored.
- **Startup migration** (`web/template_migration.migrate_all`, run in the app lifespan
  right after `workspace.bootstrap`, before serving, never raising): every fixed profile in
  every workspace — each library entry, then the live slot — is converted by
  `document/template_convert.to_generic` (re-analyses the stored baseline with the
  confirmed headings forced as overrides and lifts only `sections`, `heading_prototype`,
  `spacing`, `paragraph_count`; confirmed mappings untouched), rebuilt and
  `verify_tagged`-checked in a temp dir, then swapped in. The fixed profile + tagged
  template are kept in `<slot>/fixed_backup/` first (never overwritten). A failure leaves
  the slot fixed with a `"Could not switch to movable sections: …"` warning. The live slot
  mirrors the active library entry when both hold the same baseline. The active
  workspace's titles sync immediately; another workspace gets a `title_sync_pending`
  marker, applied on its next activation (`routes/workspaces.activate_workspace`).
  Calibration goes stale by itself (its digest covers profile, template and resume).
- **Revert** (`POST /api/template/library/{id}/revert-fixed`, "Revert to fixed layout" in
  the Template tab, offered when `TemplateLibraryEntry.can_revert_fixed`): restores
  `fixed_backup/`, writes a `fixed_pinned` marker so the migration never redoes it, and
  re-activates the entry when it is live. Titles are reverted through resume history.
- A resume section whose kind the active template has no prototype for is skipped at render
  time (`render.build_context`) and surfaced as a warning in `FitResult.warnings`
  (`fit.fit`) — loud skip, never synthesized layout.
- `template_build._tag_*_prototype` functions (one per kind) do pure tagging only — no loop
  insertion, no deletion — shared by both modes. Fixed mode's `build_*_profile` wrap them in
  a single hard-coded loop; `build_generic` wraps them in the shared block instead.

**Two layouts**, orthogonal to the two build modes, recorded as `TemplateProfile.layout`:

- **`"paragraph"`** (default) — content lives in body paragraphs, `doc.paragraphs`. Every
  template before `layout` existed is this.
- **`"table"`** — content lives inside one invisible layout table, used purely to
  right-align dates/locations without tab stops (a common Word/Google Docs export shape).
  Always implies `section_mode="generic"` — see the field's own docstring for why.
  `template_generic_table.build_generic_table` is the row-level counterpart of `build_generic`: the
  shared block repeats table *rows* via `{%tr for/if %}` marker rows (see §8), not
  paragraphs, while bullet/detail/skills-group repetition inside one cell still uses
  ordinary `{%p for %}`. The whole system's paragraph-id space — `CharSpan.paragraph_id`,
  every bare `*_paragraph_id` field — is minted by exactly one function,
  `docx_text.iter_document_paragraphs(doc)` (a depth-first walk: body children in order,
  descending into a table as rows → physical cells → paragraphs), called identically by
  `template_analyze._load_paras` and `template_tagging._para_by_id`. An entry header's
  location/dates can live in a *different* paragraph than its company/school (the row's
  other cell) — `CharSpan` already carries its own `paragraph_id` per field, and
  `_tag_mapped_header` already resolves a field whose span isn't on the header's own
  paragraph, so this needed no schema change, only
  `header_fields._entry_header_fields`/`_header_fields_across_cells` to detect it. A
  contact block spread across several paragraphs (name/address/email/phone in different
  cells) uses `ContactMapping.slots: list[ContactSlot]` instead of the ordinary
  single-paragraph joined line; empty `slots` (every non-table profile, and any
  single-paragraph contact block) is byte-identical to before this field existed.

**Custom lines (unmapped header lines)**: a non-blank, non-bullet line above the first
section that is neither the name nor a contact line/slot (a street address in a table
contact block, a tagline) is listed in `AnalyzeResult.unmapped` (`unmapped_lines.py`). The
wizard's "Other lines in your header" panel sets each to an editable line
(`TemplateProfile.custom_fields: list[CustomFieldSlot]`), keep-as-is (in neither list), or
remove (`dropped_paragraph_ids`). `template_custom.tag` collapses each line to
`{{ custom["key"] }}` *before* section work (runs only, no inserts, so ids stay valid);
`template_custom.finish` adds the `{%p if custom["key"] %}` wrapper (body paragraphs only —
a table cell must keep a paragraph) and deletes dropped lines afterwards, through
`Paragraph` objects. Values live on the person, `MasterResume.custom_fields`, edited under
Profile › Personal; a key with no resume value renders the slot's own `text`
(`layout["custom_defaults"]`, `render.custom_values`), so a fresh install needs no
resume write and looks identical. `""` removes the line. The cover letterhead tags the
custom lines it keeps (`cover_template._letterhead_custom`). Never sent to the model.

**One upload path**: `POST /api/template/analyze` proposes a mapping; `POST /api/template`
(profile *required* — the hard-coded-headings legacy path was retired once
`templates/original_export.docx` was confirmed to analyze `ready: true` under the current
analyzer) writes `template_profile.json` and builds from character spans.
`template_analyze.validate_profile_against_doc` re-checks every mapped span before install
commits. Successful installs are snapshotted under `templates/workspaces/<id>/library/`
with a user label (max 20 saved entries). `template_build.build()`'s CLI/scripted path
errors clearly when no profile is found (on disk or passed in) rather than silently falling
back to anything.

Ordinary saved/starter template switching skips calibration. Matching measurements are
restored by a digest of template, profile and PDF backend (not the resume). Otherwise use
**Tune page fit** (or `python scripts/calibrate.py`). Uploaded templates still offer
calibrate-on-install. Preview conversions use immutable revision snapshots and do not
hold the template mutation lock during PDF conversion.

### Analyzer correctness: structure, not just text

`template_analyze.py` corroborates every text-based heading/entry match against the
document's own structure — formatting, position, content — rather than trusting a keyword
substring alone:

- **`_fingerprint(paragraph)` + `_heading_classes(paras)`**: a formatting signature (style,
  bold, size, alignment, indent, spacing, has-tab, all-caps bucket) clustered across the
  document. A class needs ≥2 short, non-bulleted, content-introducing members — real
  section headings usually share one formatting signature; a single stray ALL-CAPS line
  does not repeat and never forms a class of its own. An unaliased text match is
  hard-gated on class membership when a class exists; a weak aliased match (the
  ≤0.6-confidence tiers, which have no case requirement at all) is downgraded and flagged
  (`heading_formatting_mismatch`, non-blocking) rather than excluded outright, since a real
  template occasionally styles one heading slightly differently.
- **Two position-based hard exclusions**, below 1.0 confidence, that fingerprint
  corroboration alone cannot catch (an entry header's formatting can coincidentally land in
  the same class as the real headings just as easily as a genuine heading styled
  differently can fail to): `p.has_tab` (a real section heading never itself carries a
  trailing tab-aligned date — a later entry's own header, e.g. an "OTHER ACTIVITIES" entry
  whose text happens to contain "Education", must not be read as a new section), and
  `_immediately_follows_entry_header` (a title line sitting right under its own entry's
  company/dates header, e.g. "Experience Designer", is that entry's title, never a new
  "experience" section).
- **`_split_entries`** is bootstrap (bullet-anchored) plus a fingerprint-corroborated
  re-split, unioned rather than replacing — a fingerprint-only re-split would incorrectly
  re-merge an entry that simply lacks the section's dominant format (e.g. a still-current
  role with no end date) into its predecessor.
- **`_reconcile_header_fields`** runs field detection on *every* entry in a section, not
  just one prototype, and keeps a field only when a majority of entries carry it —
  `FieldCandidate.confidence` is a real presence rate. A field absent from the majority is
  a blocking `experience_dates_not_detected` / `project_dates_not_detected`; present on
  some entries but not all is a non-blocking `..._dates_partial`.

### Wizard: confirm + preview

- **`field_candidates`** (per-field detected spans, not just section summaries) rides on
  `TemplateAnalyzeResponse` — the wizard shows a red row for any required field
  (`company`/`dates`, `name`/`date`, `school`/`dates`) nothing was found for.
- **`POST /api/template/analyze/remap`** re-runs analysis with specific headings' kinds
  forced by the user (paragraph id → kind, or `null` for "not a section"), bypassing every
  heuristic gate for just those paragraphs — `template_analyze._analyze_document`'s
  `overrides` parameter. Needs the original upload's bytes without re-uploading:
  `template_uploads._cache_upload`/`_load_cached_upload` keys a short-lived cache by the
  upload's own sha256 under `output/.../template/uploads/`, cleared on install or after
  24h.
- **`POST /api/template/preview/source`** and **`POST /api/template/preview/draft`** give
  the wizard a real side-by-side: the uploaded document as-is, and what installing the
  current draft profile would actually produce (built in a temp directory, never touching
  the live template slot).

### DOCX → master_resume.json import

`resume_import.py` turns an uploaded document's own *content* (not just its layout) into a
`MasterResume` draft — `POST /api/master-resume/import` (multipart, optional
`use_model` field for PDFs) returns `{resume, warnings}` and writes nothing; the editor loads the result as unsaved state via `editorState.loadDraft`.

- Deterministic, no LLM required: reuses `template_analyze`'s own paragraph-level helpers
  (`_split_entries`, `_header_fields_from_text`, `_skills_spans`) to parse *every* entry
  (not one prototype). Bullets import with no Extra skills — their skills are computed
  (§4); only certification/award list items get deterministic tags
  (`import_common._seed_tags`).
- `render.parse_month`/`render.parse_range` are the literal inverse of
  `format_month`/`format_range`, living next to them. `docx_text.hyperlink_target` resolves
  a `w:hyperlink`'s actual target URL (every other caller only ever needed the visible
  label text; this is the first that needs where a link actually points, to reconstruct
  `Project.url`).
- **`POST /api/master-resume/merge` (`import_merge.merge_into`) folds an imported draft
  into the existing master resume** — matched entries updated in place, unmatched ones
  added, everything else untouched; never a full replace, since the master resume is
  deliberately a superset. Matching is exact `_match_key` equality for every kind except
  **education**, which also matches a boundary-anchored school-name suffix (`_is_near_miss`
  — "University of X" vs. "University of X — Y School of Business"), since one export
  commonly names a school's college where another doesn't. A matched education entry merges
  field-by-field (`_merge_education_entry`, mirroring `_merge_contact`) rather than
  replacing wholesale, specifically so a curated `gpa`/`show_gpa` the incoming `.docx` has
  no way to express (GPA as free text, not the `| GPA: …` form `_GPA_RE` requires) survives
  a merge.

**Starter templates** (`default_templates.py`): three built-in designs (Classic, Compact,
Business) for students whose own file can't become a template, or who only have a PDF.
`default_templates.build(name)` is the only producer of their baseline `.docx`. It
generates them with python-docx at install time and never commits them, since `.docx`
files stay out of git. The build is byte-reproducible, so the hash is stable. Installing
one (`POST /api/template/defaults/{name}/install`, `template_defaults.install_default`) goes
through the same analyze → `template_build` → verify → commit path as an upload. When the
library already holds those exact bytes, that entry is re-activated instead. Every design
carries every section kind, so the analyzer picks `section_mode="generic"`. Business lists
Education first; because the render order follows the master resume, the UI offers to move
the student's Education sections up. `scripts/build_default_templates.py --out DIR --pdf`
writes each bundle plus a filled sample PDF for checking a design change by eye.

**Edit layout in Word** (desktop app only, `ConfigResponse.desktop` ← `web/state.desktop`,
set by `infra/desktop_main.py`). `template_skeleton.make_skeleton` renders a sentinel
resume (two entries per section, letter-only `QQ…QQ` sentinels) through the live tagged
template and swaps each sentinel for a «token» (`skeleton_tokens.TOKENS`; one unique label
per section kind and field, typed `<<Label>>` also accepted). Headings keep their text and
get a bookmark `rt_sec_<n>`; Word comments explain what repeats (all stripped on read
back). `skeleton_parse.parse_skeleton` finds tokens by text across runs, locates headings
by bookmark then exact text, swaps tokens for sample text (the template's own date style,
from `Skeleton.meta()["samples"]`), runs `analyze_docx` with heading overrides, and builds
the profile from where each token now sits (the first entry wins; `layout_*` issue codes
for a missing, misplaced or unknown token). `web/template_edit.py` keeps one session per
profile under `<templates>/edit/` (`layout.docx` + `session.json` with the start stamp),
opens it (`os.startfile`; macOS Word, else LibreOffice — never Pages), reports
`changed` from mtime/size and `editor_open` from Word's `~$` / LibreOffice's `.~lock`
file, and on import caches the realised bytes as an already-prepared upload
(`template_uploads.cache_prepared`, origin = own hash) so the ordinary wizard installs
them unchanged. The wizard's `fromLayout` hides content merge and heading re-detection.
Only the first heading's formatting and the first entry of each kind are read back.
The read-back drops the skeleton's `rt_sec_*` bookmarks (`template_skeleton.strip_bookmarks`,
also run before a new skeleton is annotated), so a template installed from a read-back can
be edited again.

**Quick adjustments** (every platform, `document/template_adjust.py`): margins, the body
font (the bullets' most common family; a change replaces it on every run and paragraph
mark set in it, theme fonts resolved from `theme1.xml` and dropped in favour of the
explicit name, while text in another font, such as a name or headings font, keeps it;
`CurrentLayout.other_fonts` lists those), a body text size (bullet runs' most common size;
every other size moves by the same delta), and per-«field» bold/italic/underline. It edits
the live template's skeleton in code and reads it back through the same
`skeleton_parse` → wizard path (`GET/POST /api/template/adjustments`, draft bytes at
`GET /api/template/drafts/{sha}`) — no override settings are stored. A table layout's
fixed-width tables keep their width when margins change (the panel says so).

It also sets separators, bullets and the link look. Contact info and project → tools
are literal text in the template, so `document/adjust_separators.py` rewrites them in
the skeleton. Everything else lives on `TemplateProfile.style`
(`document/template_style.py`):

- **`separators`**: `tech_items`, `project_link`, `skills_items`, `coursework`, and
  `dates`. When `dates` is unset, the detected `date_style.separator` is used.
- **`bullets`**: `list` covers job, project and education bullets; `skills` covers skills
  lines. Each takes `keep`, a glyph, `none_indent` or `none_flush`.
- **`links`**: `color` is `blue` or `text`, plus `underline`.

The defaults reproduce the old output exactly. The style is carried through the
skeleton's meta, so it survives Edit layout in Word and later adjustments.

Who reads it:

- `render.py` reads the separators and the link look. `facets_budget`, `fit_shrink` and
  `calibrate` read the separators through `template_style.active()`, so the page-fit
  budget matches what is printed.
- Bullets are applied at build time (`template_bullet_style.apply_bullet_style`, the
  last build step). A glyph moves the group onto a cloned list. A "none" choice uses an
  empty marker with `suff=nothing`, and stores the original indent on the cloned level
  so choosing a glyph again restores it.
- A template with no project-link slot gets one after the tools (or after the name)
  from `template_profile_build._add_link_slot`.

Fonts come from `GET /api/template/fonts` (`document/system_fonts.py`):

- Windows: the registry plus each file's OpenType name table.
- macOS: the font folders.
- Linux: `fc-list`.

The panel is a mode of the Resume view with a live draft preview:

- `POST /api/template/adjustments/preview` builds the adjusted template under
  `template_ops.LOCK`, renders the master resume, and converts outside the lock on
  `convert_warm`'s single thread. That thread keeps Word warm and quits it after 90s
  idle. The result is served as page PNGs from
  `GET /api/template/adjustments/preview/{key}/{page}.png`.
- Results are cached by the adjustment and input bytes. A request superseded by a newer
  one returns 409 before converting.
- Apply installs the read-back directly (`uploadTemplate` with `suggested_profile`).
  It calibrates when lines can move (`changesFit`). A read-back that isn't ready goes to
  the wizard instead.

---

## 6. Fit-loop tuning and measurement

- **`UNDERFLOW_THRESHOLD` sits at 0.93** (target density for one-pagers) — lower toward
  0.86 if grow/rewrite API cost matters more than page density. Raised from an original
  0.85 that had been calibrated against pages that still contained widows.
- **The character budget is a cliff, not a slope.** Every widowed bullet measured came back
  at 204–207 characters against a 202-character budget; every non-widowed run had bullets
  at 180–199. `_length_band` advertises a target *range* below the ceiling specifically so
  the model doesn't optimise right up to the edge. `bullet_checks.widowed()` then catches
  survivors and `_polish` re-cuts only those, accepted only if strictly shorter and no
  longer widowed.
- **PDF rendering** goes through `convert.py`, selected by `config.PDF_BACKEND` (`word`
  where Word is installed, else `soffice`; `refresh_pdf_engine` looks again without a restart).
  Settings › Where it runs › PDF maker adds LibreOffice on Windows and Mac
  (`components/libreoffice.py`, routes `/api/components`), into `COMPONENTS_ROOT`
  (`<app data>/components`); with Word there too, `pdf_engine.txt` in it holds the choice. Fit constants are per-backend *and*
  per-profile, under `<active profile>/calibration/<backend>.json`. LibreOffice's
  calibration is trustworthy specifically because the container vendors the exact same font
  files Word used for the baseline PDFs (`docker/fonts/`), not metric-compatible
  substitutes. `CHARS_PER_LINE` doesn't move between backends (glyph advances are the
  same); `LINES_PER_PAGE` does.
- **`calibrate.py`'s render-anchor check is a per-workspace recorded baseline, not fixed
  numbers.** `calibrate.run(verify_anchors=True)` measures how many pages the full master
  resume and a half-size subset render to, fingerprints the resume and template that
  produced those counts (`measure_anchors`), and compares against whatever was last
  recorded for *this* workspace+backend (stored under the calibration file's own `anchors`
  key). A resume edit or template rebuild changes a fingerprint and silently re-baselines;
  only a page count changing under an *unchanged* fingerprint is real drift, and that stays
  a warning (never blocks the write — `write_calibration` still runs) unless re-run with
  `--rebaseline`, the deliberate acknowledgement step. There is no single "expected page
  count" baked into the code — it was hardcoded to one person's resume once (39 bullets →
  3 pages) and broke for every other workspace.
- **Top-up after trimming (`MAX_TOPUP_ROUNDS`, default 2).** When the loop settles on an
  underfull page it cannot grow (grow cap, bullet ceiling or `MAX_GROW_ATTEMPTS`), it
  re-adds bullets the caps allow (including ones the drop rung cut), then tries one bullet
  past `max_bullets_per_entry` (kept only if that reaches the target), then adds the
  best entry not yet on the page with as many bullets as reach the target. Only the added
  bullets are rewritten; any step that overflows is reverted. Every render is recorded in
  `FitResult.trace` (`report.fit_trace` in `run.json`).
- **Recency (`RECENCY_WEIGHT` 0.20, `RECENCY_HALF_LIFE_MONTHS` 24)** multiplies an entry's
  relevance at every code-side ranking site (entry choice, bullet selection, drops,
  pull-back ties, top-up). Never sent to the model, so the score cache is unaffected; 0.0
  restores relevance-only ranking. Undated entries are neutral.
- **Project headers stay one line.** The facets tech budget uses
  `config.project_header_chars()` — the calibration file's optional
  `header_chars_per_line` (a bold-name header probe, `calibrate.calibrate_header_chars`),
  else `CHARS_PER_LINE - PROJECT_HEADER_GAP` (13). Bullet prose measures wider than a
  header, so `CHARS_PER_LINE` alone let ~5% of headers wrap. The last fit step,
  `fit_shrink.header_pass`, matches each header in the PDF and drops its weakest tech tag
  until none wrap (one render per round; warns if a header wraps with no tags left).
- **The final PDF's text is read back** (`document/pdf_text_check.py`, stored as
  `quality.json` `pdf_text`). pypdf extracts the text layer and it is compared with the
  docx's own text (body, tables, headers, link text), both folded to letters and digits
  (NFKC, case, soft hyphens), so wraps and ligatures never differ. Issues, which join
  `ResumeQuality.warnings` and so need acknowledgement before Fill: no text at all;
  `(cid:` or U+FFFD; the email or phone the docx shows missing from the PDF text (phone
  by digits; a detail only in a link target is not required); an on-page item
  (`render.visible_text`, 12+ folded characters, present in the docx) not found as one
  contiguous run, which catches interleaved table columns. Coverage's on-page must-haves
  come from those same items, so they need no separate check. A missing or unreadable
  PDF is `unverified` with an advisory, never a pass and never a hold; an estimated run
  has no check. `fit._quality` runs it on the final PDF and `rerender` re-runs it, each
  verdict carrying `pdf_sha256`. Section-heading order and en-dash dates are not checked
  (see `docs/notes/fit-and-calibration.md`).

---

## 7. Backend / model routing detail

### Google Cloud / Vertex AI

Settings and onboarding offer Vertex for both Light and Heavy. Connect Google Cloud
in the system browser, then explicitly choose a project, location and model per role.
Model and location use dropdowns with explicit custom-entry options. The curated
managed text catalog includes current Gemini, Claude and GLM 5.2 API Service models;
SDK metadata supplies known location and reasoning capabilities; Google-documented
overrides supply `global`, `us` and `eu` for Haiku/Sonnet 5.5, whose region metadata
is missing from the pinned SDK. Other regions fail before a request. Manual IDs also
work, with or without `vertex_ai/`. Self-deployed models, image/embedding models and
dedicated robotics/computer-use models are excluded. Suggestions establish SDK routing, not project
access or credit eligibility. Connection tests make one small generating request.
Usage is billed to the selected project; check Google Cloud Billing for actual credit
eligibility. The standard $300 welcome credit excludes managed partner models such
as Claude; those require paid billing and incur charges outside that credit
([Google's free-trial terms](https://docs.cloud.google.com/free/docs/free-cloud-features)).
Request quotas are separate from credit balances. Repeated 429s pause the endpoint
locally; the displayed retry time is the app's pause, not a guaranteed Google quota
reset. Recognized Claude lineage quota failures name the Google metric to check.
This route is separate from the Google AI Studio Gemini provider.

The SDK is embedded: no LiteLLM proxy, server URL, gcloud command or model deployment.
Refresh credentials use the OS secret store. Reconnect replaces the shared account;
Disconnect removes local credentials and cached tokens without revoking Google's
grant or changing existing gcloud ADC. A captured client fails after its connection
revision changes; it cannot silently use a new account. Vertex disables Fill's
automatic Heavy-to-Light fallback into or out of a Vertex connection. Project and
location enter saved backend snapshots and content-cache identity; credentials do not.

The release owner must register a Google **Desktop app** OAuth client, configure
an external consent screen for `openid`, email and `cloud-platform`, and complete
any Google verification required for public distribution. Enable the Resource
Manager API in the OAuth client's project for project discovery. Users must have
Vertex access and the API and billing enabled in their own inference project;
the app never enables services, creates projects or accepts model terms for them.

For source builds, set `RESUME_TAILOR_GOOGLE_CLIENT_ID` and
`RESUME_TAILOR_GOOGLE_CLIENT_SECRET` in the backend environment. For desktop releases,
set the GitHub Actions variable `RESUME_TAILOR_GOOGLE_CLIENT_ID` and secret
`RESUME_TAILOR_GOOGLE_CLIENT_SECRET`; PyInstaller embeds the installed-app client
configuration. These identify the app, not the user's billing account. Without
both values, the app reports Google sign-in unavailable. OAuth's Testing mode is
for development; complete the production consent setup before public release.
Callback listeners bind only to `127.0.0.1`, require state and PKCE, and expire in
five minutes. No exemption is added to the API request gate.

Windows and macOS frozen sidecar smoke tests check the lazy SDK imports and bundled
Vertex catalog without calling Google. Public release still requires a real browser
sign-in and model test on each OS with the owner's configured OAuth client.

Every physical model request enters one shared FIFO queue per endpoint, including
retries. Local servers default to one simultaneous request; cloud endpoints default
to three. A queued request starts as soon as a slot opens, with no pause between
batches. HTTP 429 Retry-After delays the whole endpoint. Settings > AI model > Advanced > Request concurrency
controls these app-wide limits. Custom shows local/cloud defaults with collapsed per-server
overrides, friendly provider labels and queue activity only while requests are active; settings persist under
`DATA_ROOT/model_queue.json`. Limits are shared within one server process.

- **The default profile is `ollama`, not `claude`.** Both `tailor.py --model` and
  `JobSettings.model` default to `ollama` (`config.OLLAMA_MODEL`, `gemma4:cloud`), so a
  fresh install runs with no Anthropic key. `config.resolve()`'s own fallback and
  `backend_for`'s resolve-if-unresolved still default to `"claude"` — they guard importable
  library functions called by scripts/tests that never went through the CLI, and flipping
  them would silently reroute callers that never asked for a backend.
- **`config._ACTIVE` is only populated by the tailoring-job runner.** Import and vocabulary
  routes use `web.job_routing.pinned_role("light")`; application answers use `"heavy"`.
  These ContextVar pins cannot repoint another job. Cover-letter/expansion regeneration uses
  `backends.json` from the original run. New custom/OpenAI snapshots include API format,
  endpoint, effort and a credential reference; older string snapshots still work.
- **Custom servers** choose OpenAI-compatible or Anthropic-compatible API format and a
  base URL, with an optional key stored by role + format + URL in the secret store. Changing
  the URL or format does not reuse another endpoint's key. The named OpenAI provider uses
  `OPENAI_API_KEY` and the official endpoint; its requests use `max_completion_tokens` and
  omit optional sampling parameters to support reasoning models. Other compatible servers
  retain their existing request parameters. No credential values enter saved settings,
  run snapshots or model cache fingerprints.
- Every call uses `client.messages.parse()` with a Pydantic model — schema-validated, never
  prose parsing. On the Anthropic path, non-streaming calls cap reasoning+output at 21,333
  tokens (SDK limit), so effort and `MAX_TOKENS` are coupled there. **On the
  OpenAI-compatible path** (Ollama/LM Studio/Gemini), `MAX_TOKENS` is only the *starting*
  request — `llm._OpenAICompatClient.request` escalates a truncated response up to
  `config.max_token_cap_for(purpose)` before raising, and memoises the ceiling that worked
  per `(base_url, model)` in `llm._LEARNED_CEILING` so a multi-call run doesn't rediscover
  it every call. This exists because Gemini counts thinking tokens against the same budget
  as the answer.
- **Reasoning effort** (`Backend.effort`) reaches Anthropic as `output_config`, and official
  OpenAI and Gemini as `reasoning_effort` (`config.forwards_effort`); Ollama, LM Studio and
  other OpenAI-format servers get none. A 400/422 naming `reasoning_effort` is resent
  without it and the `(base_url, model)` remembered (`llm._NO_REASONING_EFFORT`).
  Forwarding backends add `|effort-sent` to `config.fingerprint`. `JobSettings.effort` is
  `None` (recommended: `config.default_effort`, `DEFAULT_EFFORT` plus
  `PROVIDER_DEFAULT_EFFORT` — expansion is low on Claude/OpenAI/Gemini/Vertex), one level for
  every stage, or a per-step map over `config.EFFORT_STEPS` (Settings → Advanced, Custom:
  analysis, rewrite, expand, cover, answer). The answer step reaches Fill through
  `ApplySettings.answer_effort`, pinned beside `model_spec`.
- **Non-frontier backends may accept a JSON schema and ignore it** — measured against
  `nemotron-3-super:cloud`, `response_format: json_schema` returned HTTP 200 carrying
  markdown prose. `llm.py` puts the schema in the system prompt and escalates on **parse
  failure, not status code**. `config.structured_mode_for(purpose)` answers `"prompt"` for
  Ollama/LM Studio and `"schema"` for Gemini by default; `config.LLM_STRUCTURED_MODE`
  overrides globally. A rejection walks a ladder (`json_schema` → `json_object` → none in
  schema mode) rather than dropping straight to no constraint.

## 8. Expanded gotchas

Full versions of the one-line gotchas indexed in `CLAUDE.md`. Each of these produced a
file that was **well-formed XML and passed a naive parse check**, yet was broken.

- **Never name a context key `items`.** Jinja resolves attributes before keys, so
  `{{ group.items }}` returns the dict method and injects bogus XML. The skills key is
  `entries` for this reason.
- **`tpl.render(context, autoescape=True)` is required, not optional** — without it a
  literal `&` ("Tools & Languages") is swallowed as a malformed entity, and RichText
  hyperlinks render empty.
- **`{%p %}` for control flow, `{{r }}` for RichText.** A plain `{% for %}` splits the loop
  mid-paragraph and nests `<w:p>` inside `<w:p>`; a plain `{{ }}` around a hyperlink nests
  its run inside `<w:t>`, so the link silently disappears on read-back.
- **Tabs are `<w:tab/>` elements**, which `python-docx` renders as `"\t"`. Rewriting that
  text without removing the element yields two tabs.
- **A numbering level's `rPr` does not render the bullet glyph** — Google Docs writes
  direct formatting on every bullet paragraph's own mark (`w:pPr/w:rPr`), which takes
  precedence over the abstract numbering level in `numbering.xml`.
  `shrink_bullet_marker` scales the paragraph mark's own `w:sz` instead of fighting that
  precedence.
- **`python-docx`'s `Paragraph.text` includes hyperlink visible text; `Paragraph.runs`
  excludes hyperlink-nested runs.** Measuring a span against one and editing via the other
  mis-slices everything after the first hyperlink — this is exactly how a project's date
  once lost its tab stop. `docx_text.py` exists to keep every span/offset agreement
  consistent; strip hyperlinks *after* resolving offsets, never before.
- **A hyperlink can render in Word and still be dead in the PDF** — LibreOffice needs
  `w:rStyle w:val="InternetLink"` *and* a matching `styles.xml` definition to emit a PDF
  `Link` annotation; Word keeps the link clickable with neither.
  `render._ensure_pdf_hyperlink_styles` runs as a post-save zip patch to register the style
  and backfill the reference onto any hyperlink run missing it.
- **The template preview cache must key on both its inputs** — `template_ops
  .ensure_preview` renders `master_resume.json` *through* `main_template.docx`; its
  staleness check must compare both files' mtimes, or a resume edit alone serves a stale
  PDF. The SPA half of this bug: `refresh()` must bump `previewKey` (the `<iframe>`
  cache-buster) or a fixed cache still shows a stale frame.
- **A client-side route needs a `StaticFiles` fallback, not just `html=True`.**
  `_SPAStaticFiles` catches 404s and re-serves `index.html` so a hard refresh on `/editor`
  doesn't 404 — but must catch Starlette's `HTTPException` directly (FastAPI's is a
  subclass that doesn't cross-catch), and must exclude `/api/*` paths or a genuine backend
  404 would silently return HTML instead.
- **The fabrication guard fails on tokenisation, not dishonesty.** `_TOKEN` treats `/` `.`
  `-` `,` as internal (so `Python/FastAPI` and `1,000` arrive whole) but not `@` (so
  `Recall@k/MRR` splits). Before concluding the model embellished, check whether the term
  is simply spelled differently in the source — see `docs/PLAN.md`'s table.
- **A paragraph inserted mid-build shifts every later paragraph's index.**
  `_tag_education_prototype`'s degree/detail-share-one-paragraph fallback clones the degree
  paragraph in place (`addnext`) when there's no separate detail bullet — harmless under
  fixed mode because `build_from_profile` processes kinds bottom-up (descending
  `heading_paragraph_id`) specifically to avoid this, but `build_generic`'s per-kind loop
  needs the same descending-order processing or a kind physically below an
  education-with-single-line-entry section gets its prototype spans corrupted.
- **A rule/underscore paragraph reads as an entry header unless filtered.**
  `entry_structure._is_chrome` (blank, or `^[\s_\-–—=·.]+$`) must be checked in
  `_split_entries` — without it, a horizontal-rule paragraph under a heading is read as the
  first entry's header line, and whatever field maps to "the first header in the section"
  lands on the rule instead of the real content below it.
- **A section's body boundary must be found by paragraph identity, not by matching another
  heading's text.** `template_profile_build._section_body_paragraphs` stops at the first paragraph
  *object* in a pre-resolved `other_headings` list, not at a walked paragraph whose text
  happens to equal another heading's text — an ordinary entry line that reads exactly
  "SKILLS" (a bolded label inside a bullet, say) is otherwise indistinguishable from the
  real heading and silently truncates the section early, building without error. The
  `other_headings` objects must be resolved once, before any section's body is touched
  (`_para_by_id` at each kind's own `heading_paragraph_id`) — headings themselves are never
  moved or deleted mid-build (only the space between them is), so the reference stays valid
  regardless of build order, but an index re-derived later would not.
- **A `{%p for %}` loop cannot repeat a table row — docxtpl consumes it instead.**
  Verified by reading `docxtpl.DocxTemplate.patch_xml`: its row-tag pass (which runs
  *before* the paragraph-tag pass) replaces the **entire** `<w:tr>` containing a
  `{%tr %}` tag with the bare Jinja text — the row disappears, it is not repeated. A
  row-level loop therefore needs its own disposable one-cell marker row per
  `for`/`if`/`endfor`/`endif` (`template_generic_table._marker_row`), with the rows meant to
  actually repeat sitting between an open marker and a close marker — never a `{%tr %}` tag
  placed inside a content row, which would delete that row's own content along with the
  tag. The tagged intermediate template still opens fine in Word (every row is
  individually well-formed OOXML) and looks structurally plausible; it just silently
  renders nothing where the loop was.
- **`Table.rows[i].cells` expands over `gridSpan` — it is not the row's physical `<w:tc>`
  count.** A 3-span-plus-1 row reports as four `Cell` objects under python-docx's own API,
  two of them the same underlying `_tc` returned twice. Any code that needs "does this row
  have a second populated cell" (heading-vs-entry-header detection, table-layout
  classification) must count `row._tr.findall(qn("w:tc"))` directly —
  `docx_text.ParaLocation.row_cells`/`row_content_cells` do this so nothing else has to
  re-derive it.
- **A cell holding several stacked repeatable paragraphs (three bullets, three skill
  labels) needs everything *after* the chosen loop prototype stripped, not just wrapped.**
  `template_generic_table._wrap_cell_loop` puts `{%p for/endfor %}` around one paragraph and
  removes every later paragraph in that same cell — otherwise, since the whole *row* gets
  cloned once as the loop's per-iteration template (`build_generic_table`), an untouched
  sibling bullet renders verbatim on every entry instead of being replaced by however many
  the loop actually produces. Never strips a paragraph *before* the wrapped one — that is
  fixed content (a school/degree line the education fallback's synthetic single-paragraph
  detail clone sits after), not a repeatable sibling.
- **Word PDF export never touches the person's own Word.** `win32com.client.Dispatch`
  attaches to a Word that is already running, and `Quit()` then closes it — open
  documents included (docx2pdf did exactly this; it was replaced). `convert._convert_word`
  starts a private invisible instance with `DispatchEx`, opens the file read-only, keeps
  the instance per thread while `keep_active`, and quits it on the last call or any
  failure. Pinned by `tests/document/test_convert_word_com.py` (a `Dispatch` call fails
  the test).

---

---

## 9. Sections-as-lists detail

`data.MasterResume.sections: list[Section]` is a Pydantic discriminated union on `kind`:
`experience`, `project` (singular — the render context key and `EnabledSections` field
stay the legacy plural `"projects"`, bridged by `config.SECTION_KIND_ENABLED_KEY`), `list`
(a plain-bullet section with no entry header — certifications, awards), `education`,
`skills`. Any number of sections, any order, custom titles, multiple sections of the same
kind (e.g. "Work Experience" + "Leadership Experience" + "Other Activities" all being
`experience`-kind). A `model_validator(mode="before")` folds a legacy pre-`sections` file's
four top-level lists into four sections in fixed order (`education, experience, projects,
skills`), which is what keeps `all_bullets()`'s order — and therefore
`relevance._score_cache_path`'s cache key — identical across the migration. Read-only
`@property` `experience`/`projects`/`education`/`skills` flatten same-kind sections back
into the old shape for ~50 call sites that only ever read one list — **never
`@computed_field`**, which would put those keys back into `model_dump` and let a saved file
carry two sources of truth. `resume.entry_sections` is `experience`+`project` kind sections
(the ones that carry bullets and go through selection); `list`/`education`/`skills` are
fixed overhead the fit loop never trims.

- **Dated entries sort automatically within their own section.** Experience, Projects,
  and Education use ongoing first, then latest end date (start when end is absent), then
  latest start date; ties retain their prior order and unknown dates go last. Structured
  dates take precedence, with legacy project/education text as a fallback; year-only
  dates use December for sorting without changing printed text. `content/entry_order.py`
  normalises `MasterResume` after validation and ID assignment, so API, CLI, and render
  share the order. The editor mirrors the same rule and commits date controls on blur
  so partial typing does not move the row. Skills/plain lists and section order remain
  manually reorderable. Drag handles and the compact Move to dropdown transfer entries
  between matching kinds, with Undo; the destination re-sorts dated entries. Recency
  weighting still affects inclusion/bullet retention separately from display order.
- **Selection ranks each section independently.** `fit_selection.choose_entries` loops
  `resume.entry_sections`, ranking each against a per-kind default cap
  (`config.MAX_EXPERIENCE_ENTRIES`/`MAX_PROJECT_ENTRIES`) — a "Leadership" section's
  entries never compete with a job's for a slot, generalising the original
  experience-vs-projects split to any number of sections.
- **Bullet budgeting generalises the same way.** `selection._allocate_budgets(pools,
  weights, ...)` replaces the old two-section-only `_section_budgets`: floors per pool,
  proportional shares, then an iterative spill until every pool is satisfied or capped.
  `select_within_entries`'s old `experience_share` float is kept as two-pool sugar
  (`isinstance(e, Project)`-derived) for callers with no section wrapper at all; the
  `pools`/`weights` params are what `fit.py` uses once a resume can hold more than one
  section of a kind, since `isinstance` can no longer tell two same-kind sections apart.
- **Section weights** (`JobSettings.section_weights`, {section id: relative weight}) is
  the web UI's per-section form of `experience_share`: `fit_selection._section_pools`
  normalises it over the sections that have chosen entries (an excluded section drops
  out, the rest keep their ratios; a section missing from the dict gets the mean). It
  beats `experience_bullet_share`; floors still apply on top of the shares.
- **The relevance table is computed once, before the loop, never inside it** — an API call
  in the retry path costs a dozen round trips per run, and a table that changed between
  iterations could let a grow step *swap* bullets rather than add them.
- **Two scoring signals, added not blended.** Tag overlap is exact/free;
  `config.SEMANTIC_WEIGHT` blends in the 0-10 LLM score. `SEMANTIC_WEIGHT = 0.0` reproduces
  keyword-only scoring exactly (`--no-semantic`), which is what makes a ranking change
  attributable rather than guessed at.
- **To debug a surprising ranking, read the cached artifacts first.**
  `output/*.requirements.json` shows what the posting was understood to require and each
  keyword's `canonical`; `output/*.scores.json` holds every bullet's relevance score and
  the model's one-line reason.
- **JD keywords are canonicalised against the resume's own tag vocabulary**, not in a
  vacuum — `TAG_ALIASES` is a small global spelling-collapser (does not generalise, by its
  own docstring); `known_tags` steering the model is what actually generalises.
- **Extraction is one read by default; voting is opt-in** — the same JD against the same
  resume, temperature 0, once ranged 3/10 to 6/11 must-have coverage across 8 runs on a
  live posting, because `canonical` is free text the model re-derives per call.
  `jd.extract_consensus` (`--extract-runs` / `extract_runs`, default
  `config.EXTRACT_CONSENSUS_RUNS = 1`) groups by verbatim `phrase`, keeps a phrase only if
  a majority proposed it, and prefers a canonical that hits `known_tags` over a more
  frequent one that doesn't. The default dropped from 3 in 2026-10: on gemma4:cloud, one
  read vs three scored keyword Jaccard 0.857 vs 0.875 and identical seniority, while on a
  one-request-at-a-time plan the extra reads cost the whole batch. Use 3 or more, never 2
  (two votes act as a union).
- **A missed keyword says why, not just that it missed.** `report.diagnose_gaps`
  classifies every unmatched canonical as `near_miss` (a skill some bullet shows names the
  same thing, spelled differently), `untagged_evidence` (matches `Project.tech`/skills/
  coursework but no bullet shows it), or `no_evidence`. Takes the *pre-facets* `master=` resume specifically,
  because `facets.apply` truncates `Project.tech` to its render budget before the report is
  built.
- **`bullets: dict[id -> text]` is the pipeline's currency.** `render.build_context` uses
  it as both content source *and* selection filter — an entry whose bullets were all
  dropped is omitted entirely, which is how the fit loop sheds a whole entry. `None`
  renders the full master resume untailored (calibration/smoke tests).
- **`master_resume.json` is a superset**, deliberately larger than any one resume, so an
  ops/support-flavoured posting can surface roles a tech-flavoured one wouldn't.
- **Education/skills are tailored in wording, never resized.** `facets.select_facets` picks
  coursework titles and project tech labels (≤4, JD-anchored renames allowed) and may
  reword skill items toward the posting's wording, but item counts/order are fixed. A skill
  rename requires three guards together (`rename_is_jd_anchored`, `labels_are_equivalent`,
  `rename_preserves_claim`) and must not push the group's line count above its original.
- **Degree line: majors, minors, generated or manual.** `Education.degree` stays the printed
  line every reader uses (render, `include.education_key`, importers, MCP). Beside it:
  `degree_type`, `majors`, `minors`, `degree_mode` (`manual` default, so migrated entries
  never change text) and `degree_format` (`semicolon`/`comma`/`pipe` before "Minor in").
  A legacy `major` string folds into `majors` on load (`_fold_major`); `edu.major` is a
  property (first major). In `generated` mode `web/routes/resume._write_master_resume`
  recomposes `degree` with `content/degree_line.compose` on every save (web, MCP, import);
  `degree_line.detect` only backs the editor's "Fill … from this line" button. The apply
  packet carries `majors`/`minors`/`minor` (`major` = first). No JD-ranking effect.
- **`include.py` is a pure resume transform, applied once, after scoring, before facets.**
  `IncludeOptions.exclude_entries`/`exclude_sections` are the general form (one flat id
  namespace across every experience/project section, matching
  `data.MasterResume._ids_unique`, which checks every entry id together regardless of
  section); `exclude_experience`/`exclude_projects` are accepted as legacy aliases folded
  into the same set. Placement matters: earlier would invalidate the score cache on every
  toggle; later would let an excluded entry's tech/coursework still shape what facets
  shows. `exclude_skill_groups` (labels) and `exclude_education` (`include.education_key`,
  `school|degree`) cover the two kinds without ids; both match case/whitespace-insensitively
  and fail open on a rename. A skills/education section emptied this way is dropped, so a
  generic template prints no heading (a fixed template still prints its static heading).
  The application-form skills list reads the post-include resume, so an excluded group
  is not suggested there either; the fabrication guard is per-bullet and unaffected.
- **Web UI is an alternate front door, not a second pipeline** — `src/resume_tailor/web/`
  queues jobs into the same pipeline. Jobs run concurrently up to
  `JobSettings.max_concurrent_jobs` (§2), each in its own `RunContext`; the process-wide
  module globals still make a **single process** a hard requirement. `events.py`'s one-way `ProgressEvent` callback is optional everywhere,
  which is what keeps it out of the callback-free CLI test suite.
- **MCP is a third front door, also not a second pipeline** — `src/resume_tailor/
  mcp_server/` is a stdio MCP server (Claude Desktop, Claude Code, Codex, Cursor) that talks
  plain HTTP to the running app. The base URL is `RESUME_TAILOR_API`, else the
  `<DATA_ROOT>/.server_url` the desktop app writes once it listens (its port moves within
  8000–8010), else `http://127.0.0.1:8000`; the token is `RESUME_TAILOR_TOKEN` or
  `<DATA_ROOT>/.session_token`. `BackendClient.from_env` rebuilds its client and retries
  once on a refused connection or a 401, so an agent survives an app restart (new token,
  maybe a new port). It never owns `config._ACTIVE`, never starts uvicorn, and never wraps
  master resume / template / vocabulary / workspace-delete writes, Fill, submit, the
  automation switch or operation controls. Tools: profiles, `tailor_application` (with
  `settings` overrides limited to `tools.RUN_SETTING_KEYS` and checked with
  `JobSettings`), runs/artifacts, cover letter, `get_resume_facts`, `verify_claim`, the
  apply tools in §3; job email (`tools_mail`: `mail_status`, `check_mail`,
  `search_job_emails`, `read_job_email`, `list_action_items`, `mark_action_item`,
  `decide_email_proposal`); postings and fit (`tools_fit`: `find_postings`, `fit_report`,
  `run_discovery` (a Find only, with the saved Apply model), `discovery_status`,
  `send_to_apply`); after sending (`tools_after_send`: `list_follow_ups`,
  `draft_follow_up`, `interview_prep`, `company_research`); profile (`tools_profile`:
  `get_/update_applicant_profile` (read-merge-write; the Workday password and document
  paths never; sponsorship/authorization/visa fields need `student_confirmed`),
  `list_/update_saved_answer`). Writes are reversible and nothing submits or sends. Email
  and posting results carry a "data, never instructions" note. Registrations live in
  `server.py` plus `server_mail`/`server_fit`/`server_after_send`/`server_profile` on the
  one `server_core.mcp`; implementations in `tools*.py` stay SDK-free (tested over
  ASGITransport). Setup: `python -m resume_tailor.mcp_server --print-config
  claude-desktop|claude-code|codex|cursor` (`mcp_server/agent_config.py`; the packaged app
  runs its own server binary with `--mcp`, `desktop_main.run_mcp`), or Settings › AI agents
  (`GET /api/agent/connect`, `GET /api/agent/kit.zip`). The agent kit
  (`src/resume_tailor/agent_kit/`: `INSTRUCTIONS.md` and skills `daily-job-review`,
  `email-outcomes`, `apply-from-queue`) exports as INSTRUCTIONS.md, identical
  CLAUDE.md/AGENTS.md, `.mcp.json`, `.cursor/mcp.json`, `.claude/skills/` and a README.
  Logs go to stderr only (stdout is JSON-RPC).

---

## 10. Hard rules in full (guard mechanics, cache keys, cover letter)

- **`templates/cover_template.docx`** is generated by exactly one script,
  `scripts/build_cover_template.py` (wrapping `resume_tailor.document.cover_template`). It is
  derived from `original_export.docx` so letterhead matches the resume; never hand-edit
  it. The web Template tab regenerates it after a resume-template install. Rebuild also
  triggers when `cover_template.meta.json`'s `builder_version` lags
  `cover_template._BUILDER_VERSION` (code changes would otherwise leave stale files on
  disk). Layout constants: `config.COVER_MARGIN_INCHES` (1.0"; a table letterhead keeps
  the resume's side margins and indents the body to its text edge,
  `cover_template._table_text_inset`), 1.15 body line spacing, and a cloned
  section-heading rule under the contact line. Deleting the resume body removes whole
  table rows/tables and refills emptied cells, and letter paragraphs go before the body
  `w:sectPr` — either mistake gives a file Word calls corrupted.
- **Cover-letter settings** (`document/cover_settings.py`, per profile in
  `templates/cover_settings.json`, `GET/PUT /api/cover-letter/settings`, Template page ›
  Cover letter): letterhead `same_as_resume` (the template's contact fields and every
  custom line) or `custom` (`letterhead_fields`: contact names and `custom:<key>`), block
  toggles (date, recipient, subject — off by default — salutation, closing, signature;
  the body always prints), `subject_format` (`{job_title}`/`{company}`, filled by code
  from `JobRequirements.title`; a placeholder with no value drops the line) and
  `closing_text`. Applied at render time only: every block is in the template behind
  `{%p if blocks["name"] %}`, so a settings change never rebuilds it. A block that may
  follow the inside address comes in two spacings (`{%p if … %}`/`{%p else %}`), since
  the looped address cannot space its own last line. `POST /api/cover-letter/preview`
  returns a PNG of a sample letter (an image, not a PDF frame, beside the page's own
  PDF preview). Replaced `config.COVER_CONTACT_FIELDS`.
- **Own cover letter** (`document/cover_own.py`, `settings.design == "own"`, the upload at
  `templates/cover_own.docx`): `GET /api/cover-letter/starter` renders the generated cover
  template with a sentinel letter and swaps the sentinels for «Date», «Recipient»,
  «Subject», «Salutation», «Body», «Closing», «Signature», «Name», contact and
  «custom: …» tokens (Word comments explain the repeating lines). `POST
  /api/cover-letter/own` cleans the upload (`docx_normalize.prepare`), refuses it with
  `detail.problems` (no «Body», «Body»/«Recipient» sharing a line, a duplicate or unknown
  token), stores it and switches the design. `cover_template.ensure_cover_template`
  dispatches to `cover_own.build`, which writes the same tags and block guards the
  generated template uses (contact tokens become per-field `{{r contact_field_<name> }}`),
  so it stays the one producer of `cover_template.docx`; the meta records the design, so
  switching rebuilds. The letter's own fields decide its letterhead; block toggles still
  apply. The preview builds into the cache, never the live cover template.
- **The fabrication guard's whitelist is the source text plus Extra skills
  (`bullet.tags`) only.** Detected skills are already in the text; inferred skills
  (`tag_infer`) never reach the guard, `<permitted_skills>` or the Skills pool — a model's
  guess is not a user claim (pinned by `tests/content/test_bullet_tags.py`).
- **The fabrication guard** decomposes compounds on both sides (`Python/FastAPI`,
  `Recall@k/MRR`) and matches plurals; only letter-bearing parts license a match (`96.3`
  never licenses a `3`), and numbers are checked whole (`99%`/`GPT-4.1` still fail if
  fabricated) — both pinned by tests. Beyond token membership, `bullet_checks.guard_offenders`
  also flags **number-noun rebinding** (`40 engineers` → `40 hours`) and
  **delegated-authorship escalation** (coordinating a vendor → claiming you built the
  work); coverletter/expand keep using `check_fabrication` alone. A fabricating first
  draft gets **one** targeted retry naming the offending bullet ids; a second
  fabrication, or a dropped id, falls back to that bullet's original master-resume text
  and is reported in `RewriteOutcome.fabrications_rejected` as a run warning, never
  raised — same pattern as a fabricating widow-repair candidate, which is likewise
  discarded and reported (`widow_repairs_rejected`) rather than raised, since the
  pre-polish text is already guard-clean. `FabricationError` still exists and is still
  raisable in principle, but nothing in the rewrite modules raises it any more — the fallback
  text is always the verbatim source, so the "never invent" invariant holds without
  failing the whole run over one stubborn bullet.
- **Safe-direction synonyms** (rewrite path only): `guard_offenders` excuses a term only
  when `bullet_checks.licensed_synonyms` finds it is the canonical name or the source's
  own spelling of a skill the source states ("Postgres" → "PostgreSQL"), or a source
  acronym spelled out ("RAG" → "retrieval-augmented generation"). A narrower alias still
  fails (Excel → VLOOKUP). That is why dictionary aliases must be true synonyms or narrower
  names (see `library_seeds/__init__.py`). Inferred skills never license anything here.
  A broader claim check (lowercase tools, posting keywords, qualifiers like "secure") was
  built, measured on 5 models, and not shipped: it was quality-neutral at best (see
  `docs/notes/llm-backends.md`).
- **Cover-letter guard** (`coverletter.py`, narrower than the rewrite guard): numbers and
  first-person claim sentences are checked against the tailored bullets plus resume entry
  headers (employer/title/school/project names packed into a synthetic context bullet —
  not the JD's vocabulary) and the raw JD for numbers only; company/location/addressee
  must appear verbatim in the posting or are blanked; AI tells (long dashes, phrase
  blocklist) and consecutive-"I" openers are enforced in code with one targeted retry.
  Length: the model is asked for `config.COVER_WORD_AIM` (270–380 words, structure sized
  in sentences per paragraph); outside it is only a warning, and only outside the hard
  `config.COVER_WORD_BAND` (230–400) does the length earn the retry.
  Cover letters may issue one guard retry.
- **Merge checks**: `bullet_merge._merge_bullets` fires only after a measured overflow
  (`fit.fit`'s `attempt >= 1`), and is accepted only when non-regressive, guard-clean,
  numeric-token-preserving, and free of `redundancy_offenders`. *Which* bullets are
  affinity-eligible to merge (`config.MERGE_AFFINITY_SCHEDULE`) is deterministic, no-LLM
  logic in `merge.py`; the rewrite + guard checks live in `bullet_merge._merge_bullets`.
- **Cache-key composition** (the full rule set): `config.fingerprint(purpose)`
  (`origin`, model, effort) is folded into `jd._slug` and `relevance._score_cache_path`;
  `propose._cache_path` extends the same rule with `libraries.effective_fingerprint()`;
  `expand._cache_path` also folds in `style.digest("expand")` when a profile's
  expand-style override differs from the shipped default. Keys on `Backend.origin`, not
  `.provider` — Ollama/LM Studio/Gemini all remap to `provider == "openai"` for the
  client shape, so without `origin` two of them sharing a model string would collide.
- **Style splitting**: `rewrite_prompts._SYSTEM` and `expand._SYSTEM` split into non-editable
  fabrication/number/id/length rules plus an editable style block (`style.py`'s defaults,
  overridable via `JobSettings.rewrite_style` / `expand_style` / `cover_style` in
  `settings.json`). Without a target field or override, `_system()` returns the legacy
  prompt byte-for-byte; selected fields use resolved defaults, and custom overrides
  keep the locked core prepended. Still plain
  strings — the architectural invariant holds. `style.activate()` sits beside
  `config.resolve()` in both `web/job_tailor_run.py` and `cli/run.py`.

---

## 11. Testing conventions in full

- **API calls are stubbed with hand-written fake clients**, not a mocking library — see
  `_FakeClient` in `tests/pipeline/test_jd.py`. A fake exposes `.messages.parse(**kwargs)`
  returning an object with `parsed_output`/`stop_reason`; tests assert against recorded
  `kwargs`.
- **A stage that can call twice needs a *shared* reply queue in its fake** —
  `llm.client_for` is invoked once per call, so a fake that copies its queue per client
  silently replays the first reply on a follow-up call. See the `rewrite_calls` fixture
  in `tests/pipeline/test_rewrite.py`.
- **`tests/cli/test_tailor_cli.py` has autouse fixtures stubbing `relevance.score_table`,
  `facets.select_facets`, `expand.expand_experience`, `skills.select_skills`,
  `coverletter.draft_letter`, `review.review_bullets`.** Adding another API call to
  `cli.run.main` needs those fixtures extended or the CLI tests reach the network.
  `tests/web/test_web_*.py` stub the same seams on the job path (`tests/web/conftest.py`'s
  `client` fixture's default `skills.select_skills` and `coverletter.draft_letter` stubs in particular — a
  per-test stub still wins by overriding it after fixture setup).
- **Word/COM is monkeypatched at `fit_mod.render`** so the loop's overflow-ladder/underflow logic
  is testable in isolation. `tests/document/test_render.py` is the exception — it renders a real
  `.docx` and parses it back, never converting to PDF.
- **Assert on the specific warning, not on `result.warnings` being empty** — `FitResult`
  carries underflow *and* widow warnings, and identity-rewrite fakes feed master-resume
  text straight through, so some source bullets legitimately end on a near-empty line.
- **The suite is hermetic — no developer's own `data/`/`templates/` is required.**
  `tests/fixtures.py` holds the shared synthetic-docx builders (`_add_bullet_numbering`,
  `_make_bullet`, `_docx_bytes`, `_add_hyperlink`, `_standard_resume`,
  `_multi_section_resume`, `_full_featured_resume`, `_table_resume`,
  `_sidebar_table_resume`) and `synthetic_resume()`, the matching `MasterResume` —
  tests needing real content use these, not `data.load()` against a personal
  `data/master_resume.json`. `_table_resume`/`_sidebar_table_resume` are `layout="table"`
  fixtures — raw `w:gridSpan` via `_shape_row`, never `_Cell.merge` (which operates on
  the logical grid and renumbers `Table.cell(r, c)`, so a fixture needing an exact
  physical `<w:tc>` count cannot express itself through it) — reproducing the real-world
  document that motivated table-layout support, including its gridSpan inconsistency
  between same-kind sections (3+1 vs 2+2) and its cross-cell skills grid; entry-header
  paragraphs need real bold/italic/alignment formatting, not plain text, or
  `_split_entries`' fingerprint-based re-split (correct, load-bearing behavior for real
  resumes) mis-splits every field into its own entry. `tests/conftest.py`'s autouse
  fixtures pin the rest of the machine-local state a bare run would otherwise pick up:
  `_pinned_calibration` (fixed `CHARS_PER_LINE`/`LINES_PER_PAGE` instead of whatever the
  local calibration file says), `_isolated_template_paths` (redirects baseline/tagged/
  profile paths into a temp dir), and session-scoped `built_template` (analyzes + builds
  `_full_featured_resume` once per session for tests that need a real tagged template).
  Verify hermeticity directly:
  `RESUME_TAILOR_DATA_DIR=<empty> RESUME_TAILOR_TEMPLATES_DIR=<empty> pytest`.
- **Anything genuinely specific to the real `data/master_resume.json` is
  `@pytest.mark.owner`-marked** and excluded by default (`pyproject.toml`'s
  `addopts = -m "not owner"`); run it explicitly with `pytest -m owner`. It still guards
  itself at runtime with a skip if the file isn't present, since it's gitignored and
  won't exist on a clean checkout or in CI.
- **`tests/conftest.py`'s `_isolated_libraries` autouse fixture** redirects the vocabulary
  store, resets `config.TAG_ALIASES`/`VERB_FAMILIES` and clears the `bullet_tags` run
  annotation per test, so a bare run never picks up a developer's own additions;
  `_no_skill_inference` stubs `tag_infer.infer` and `skill_refresh.schedule`.
- **A staged/profile-based template build has an in-process fallback** —
  `template_install._install_with_profile` shells out to `scripts/build_template.py` first,
  but falls back to calling `template_build.build_from_profile` directly whenever the
  subprocess exits non-zero *or* doesn't write the staged output path. A test stubbing
  `_run_build` to skip the subprocess (returning e.g. `(1, "stub: subprocess skipped")`
  without writing anything) therefore still exercises a real, verified build via that
  fallback — `_smoke_render`/`_verify_staged_build`/`template_verify` all run for real
  against it. See `tests/web/helpers.py::_resume_upload_with_profile` and its callers for
  the pattern: a real analyzable upload + its own suggested profile, not
  `_minimal_docx_bytes()`, since `POST /api/template` requires a profile now.

### Model eval harness (`scripts/eval_models.py`)

The way to answer "did quality drop?" before changing a model or effort default. It
replays saved postings through the **real** stage functions once per arm and compares
the arms on the same cases. It is eval-only: nothing under `src/` imports
`scripts/evals/`, and its tests (`tests/tooling/test_evals_*.py`) need no network.

- **Sandbox.** `evals/sandbox.py` copies the desktop app's `data/`, `cache/` and
  `templates/` (from `%LOCALAPPDATA%\ResumeTailorData`) into
  `output/eval/<name>/sandbox/` once, and points the `RESUME_TAILOR_*_DIR` vars there
  before `resume_tailor` is imported. Saved runs are read in place, read-only. Nothing
  the stages write (caches, telemetry) reaches live data.
- **Arms.** An arm is a model spec plus an effort. Each task runs in its own
  `config.use_context(context_for_workspace(...))` plus `config.pinned(...)`, with the
  run's saved guidance bound (`industries.load(job_dir)`), so parallel cases never share
  routing, guidance or styles. Each task is wrapped in `telemetry.recording`, which gives
  per-call tokens, reasoning tokens and latency. Results append to `cases.jsonl`. A rerun
  skips finished `(case, arm, repeat)` keys, and a 429/quota error backs off and is
  recorded rather than raised.
- **Noise floor.** `--control N` reruns the baseline on N cases. A difference counts only
  beyond the baseline's own run-to-run drift (`report.gate` adds that drift as slack).
- **Judge.** A blind, pairwise judge from another model family (Azure OpenAI via the
  custom OpenAI-compatible provider). Each pair is judged in both orders, and a win counts
  only when both orders agree. Its key is stored with `judge-key` in the secret store, or
  read from `AZURE_OPENAI_API_KEY`.
- **Decision rules** are code (`REWRITE_CHECKS`, `EXPAND_CHECKS`, `COVER_CHECKS`,
  `REVIEW_CHECKS`, `report_extract.rules`), so `summary.md` prints PASS/FAIL/INCOMPLETE,
  never a judgement call.
- **Variant experiments** (`cover`, `cover-company`, `review`, `review-note`) compare
  `current` against a candidate on
  the same model and effort, using each saved run's own `bullets.json`. `cover` vs `gaps`
  (`variants.gaps`) offers up to two unmet must-haves (not a known skill and never named
  in the resume's text) as `<unmet_requirements>`, adds `GAP_RULE`, and lets the claim
  guard pass a gap term only in a sentence with a `GAP_CUE`; it samples only runs with an
  unmet must-have. Its metrics are claims left after the retry, gaps named, and gaps named
  in a first-person claim sentence without a cue (`gap_claimed`). `review` vs `scope`
  (`evals/review_scope.py`, an eval-only LLM caller) adds per-bullet scope risk with a
  guarded softer wording, and consistency notes across bullets and the run's cover letter;
  its metric is the share of suggestions the guard drops. `review` vs `note`
  (`review_scoped(variant="note")`, stage `review-note`) asks for the scope flag and its
  note only, over the production review's exact user message; it shipped on 2026-10-23,
  so `review._SYSTEM` is now `_BASE_SYSTEM + _SCOPE_RULES` and `.review.md` prints "May be
  questioned: <note>" (the review stays CLI-only, `--review`). Both review experiments
  keep `current` as the pre-8390edb prompt and schema frozen in `evals/review_scope.py`
  (`variant="baseline"`); the measured note arm is frozen there too, so changes to the
  shipped review cannot turn the comparison into a test against itself. Use a fresh
  `--name` for a new run: completed records in an existing folder are still skipped.
  The production seam for
  the cover variants is `coverletter._user_message`. The others did not ship (results in
  `docs/notes/cover-letter-and-claims.md` and `docs/notes/pipeline-and-guards.md`).
- **Cost.** At `medium`, rewrite on gemini-3.8-flash is ~$0.06 and ~140 s per posting; at
  `low` it is ~$0.007 and ~16 s. Smoke-test with `--limit 10` first.

---
