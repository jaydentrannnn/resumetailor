# Web UI, API & MCP — implementation notes

Covers: SPA pages, job runner, Docker, downloads, settings, run history, theme, MCP server.

Entries are in original log order (roughly chronological); later entries supersede
earlier ones. Cross-check any number against the code.

## 2026-07-26 ? Web UI serialises jobs; does not refactor `_ACTIVE`

**What:** The FastAPI job queue runs one tailoring job at a time. Concurrent submissions
queue and the UI shows position.

**Why:** `config._ACTIVE` is process-wide mutable routing state. Threading a context
object through every call site would be a large, risky diff for a single-user tool.

**Tradeoff:** No parallel runs. Documented follow-up if this becomes multi-user:
`contextvars` (or an explicit backend bag) instead of `_ACTIVE`.

**Also:** each job writes to `output/jobs/<job_id>/`; JD/score caches go to
`RESUME_TAILOR_CACHE_DIR` (default `output/`, Docker sets `output/cache`).

## 2026-07-26 ? Docker one-shot

**What:** Multi-stage `Dockerfile` + `docker-compose.yml`. Node builds the SPA; runtime
is `python:3.13-slim` + `libreoffice-writer` + vendored fonts. `docker compose up --build`
serves http://localhost:8000.

**Why:** Word/COM cannot run in Linux; LibreOffice is the measurement engine in the
container (`RESUME_TAILOR_PDF_BACKEND=soffice`). Native Windows CLI still defaults to
`word`.

**Impact:** Image ~1 GB. `data/` and `templates/` are bind-mounted (gitignored). Ollama
on the host is reached via `host.docker.internal`.

**Verified:** 13-bullet current-resume subset renders to 1 page / 49 lines inside the
container with the soffice calibration loaded.

## 2026-07-26 ? Master resume editor: add / remove / reorder

**What:** The SPA master-resume editor can add, remove, and reorder experience entries,
project entries, skill groups, and bullets. New bullets get client-generated ids; new
projects get `proj_<slug>` ids. Per-project GitHub URL + link label fields are editable
(schema already had `Project.link` / `Project.url`).

**Why:** The editor previously only mutated fields on fixed-length arrays. Growing the
store required hand-editing JSON. Experience keys used `${company}-${i}` and skill keys
used `g.label`, which remounted cards on every keystroke ? switched to index keys
because all state is controlled from the parent `resume` object.

**Bullet ids:** Reuse the entry's existing `_bN` prefix (e.g. `aol_b4`) rather than
slugifying the company name. Prefixes in `master_resume.json` are hand abbreviations and
are not name-derivable. Ids stay read-only in the UI; uniqueness is still enforced
server-side by `MasterResume._ids_unique`.

**GitHub links:** Typing a URL into an empty label auto-fills `"Github"`. A label with
no URL warns inline (already true for `proj_zotassistant` / `proj_fuzzy_street`).
Non-http URLs warn but do not block save ? matching the plain `str` schema.

**Impact:** Client completeness check blocks Save/Validate on blank bullet text/tags and
blank entry headers before the Pydantic path; server validation remains authoritative.

## 2026-07-27 ? Export filename = name + position

**What:** Downloads and CLI default output now use `<contact.name> Resume - <JD title>.docx` via `report.export_filename`. Web job dirs still store `tailored.docx` internally; only the `Content-Disposition` filename (and CLI `--out` default) changed.

**Why:** Owner wants application-ready names like `Alex Jordan Doe Resume - Software Engineer Intern`.

**Impact:** Characters illegal on Windows (`<>:"/\|?*`) are replaced with spaces in the stem. Restart the API / Docker container to pick up the download-name change.

## 2026-07-27 ? Tailor UI: full-width accordion, shared model list, tab persistence

**What:** (1) Application experience tile moved below the two-column grid at full container width; entries are an accordion (first open). (2) Rewrite/Expand model fields share one `localStorage`-backed list (`resumeTailor.modelSpecs`) via `useSyncExternalStore`. (3) `RunProvider` / `EditorProvider` sit above the router so JD text, settings, SSE, and editor drafts survive tab switches; JD + settings also survive reload.

**Why:** Narrow stacked entries made the page long; free-text model fields forced retyping; React Router unmounted pages and killed mid-run EventSource.

**Tradeoff:** Editor draft is memory-only across reloads (avoids shadowing disk). Persisted settings merge over `DEFAULT_SETTINGS` so older blobs missing newer fields stay valid.

**Impact:** Rebuild SPA (`npm run build` or `docker compose up --build`) to pick up the UI.

## 2026-08-01 ? PDF download button + auto-download on success

- **Decision:** Added `/api/jobs/{id}/download.pdf` (attachment) beside the existing
  inline `preview.pdf`; UI gets a `.pdf` button and one auto-download per succeeded
  `jobId` via blob fetch (`triggerPdfDownload`).
- **Why:** Jul 28 frontend drop of the preview iframe (plus inline disposition) removed
  the accidental auto-download; user wants both a manual PDF control and the old
  save-on-finish behavior without reintroducing iframe remount downloads.
- **Tradeoff:** Auto-download is silent if LibreOffice never produced a PDF (404).
  SPA is baked in Docker ? rebuild required for the UI half.
- **Follow-up:** Guard must live in `RunProvider`, not `RunPage` (see next entry).

## 2026-08-01 ? Auto-download guard moved to RunProvider

- **Decision:** Moved the `autoDownloadedFor` ref + `triggerPdfDownload` effect from
  `RunPage` into `RunProvider`.
- **Why:** Routes unmount `RunPage` on Tailor ? Master switches, so a page-local ref
  reset to `null` and re-fired the download whenever you came back to a succeeded job.
  Provider sits above the router and survives those remounts.
- **Tradeoff:** None ? same one-download-per-jobId semantics; just the correct lifetime.
- **Impact:** Rebuild Docker (or `npm run build`) for the SPA.

## 2026-08-01 ? Comma-list fields keep a draft while focused

- **Decision:** Replaced join/split-on-every-keystroke for skills items, project tech,
  and bullet tags with `CommaListField` (local draft + `parseCommaList` on change/blur).
- **Why:** `value={items.join(", ")}` plus `.split(",").filter(Boolean)` drops the
  empty trailing segment, so typing a comma immediately rewrites the field without it ?
  you could not add another skill/tag/tech item by typing.
- **Tradeoff:** Parent still gets a cleaned array on each keystroke; only the displayed
  string is drafty. Blur normalizes spacing (`a,b` ? `a, b`).
- **Impact:** Rebuild Docker for the Master resume editor.

## 2026-08-02 ? Settings regrouped + fill_target

- **Decision:** Run settings split into Output / Models / Rewriting quality / Advanced
  (collapsed). Added `fill_target` (0.80?0.95) through CLI `--fill-target`, web
  `JobSettings`, and `fit.fit(fill_target=?)`, defaulting to `UNDERFLOW_THRESHOLD`.
- **Why:** Flat checkbox list was hard to scan; fill target is the one fit constant with
  a documented running cost worth exposing.
- **Tradeoff:** Did not expose `SEMANTIC_WEIGHT` or calibration constants ? those are
  correctness levers, not preferences.

## 2026-08-25 � UI polish pass (dark mode, confirms, run history)

- **Decision:** Ship a broad SPA ergonomics pass without reflowing the Tailor page's settings-first layout: dark mode via `prefers-color-scheme` token overrides + `--color-on-accent`, shared `Modal` / promise-based `confirm`+`choice` dialogs, sticky master-resume action bar, section reordering in the editor, bullet length counters from server `bullet_char_*`, disk-backed run history (`run.json` + `GET /api/jobs` + `_resolve_run`), ReportCard grouped into Coverage gaps / Run warnings, Vocabulary route rename with `/settings` redirect.
- **Why:** Critique items 1/3�7 plus smaller a11y/theme fixes; Tailor settings stay on top at every width (user preference � dropped `order-first`).
- **Tradeoff:** Dark mode has no manual toggle; history is per active workspace via `Job.workspace_id`; section reorder invalidates the score cache once (surfaced as a hint). Download/preview routes now fall back to disk so history survives restart.
- **Follow-up:** Manual check dark mode OS preference across tabs; keyboard-only confirm dialogs; section reorder Save/reload.

## 2026-08-25 � In-app theme toggle

- **Decision:** Add System / Light / Dark preference (cycle button in the header), persisted as `resume-tailor-theme` in localStorage; resolve to `data-theme` on `<html>`. Dark CSS tokens key off `:root[data-theme="dark"]` only (no longer raw `prefers-color-scheme`). FOUC script in `index.html` applies the stored override before paint.
- **Why:** Users with a dark OS preference need Light without changing Windows settings; the polish pass had deferred a manual control.
- **Tradeoff:** Three-state cycle vs a dedicated picker � one control, no extra chrome. `System` still tracks OS changes live.

## 2026-08-29 — Delete selected runs from history

- **Decision:** `POST /api/jobs/history/delete` removes finished runs' `output/.../jobs/<id>/` directories and drops them from the in-memory queue; the Recent runs panel gets per-row checkboxes, Select all (deletable runs only), and Delete selected with a confirm dialog. Queued/running jobs are skipped (`still active`).
- **Why:** Users need to clear old runs without hunting files on disk; `DELETE /api/jobs/{id}` remains cancel-only and 409s on terminal jobs.
- **Tradeoff:** Deleting the run currently on screen clears the results tiles when not busy; active runs cannot be bulk-deleted (use Cancel instead).

## 2026-09-19 — MCP server over HTTP (Claude Desktop front door)

- **Decision:** Add `src/resume_tailor/mcp_server/` as a thin stdio MCP client of the existing
  FastAPI app, not an in-process mount. Package named `mcp_server` (not `mcp`) to avoid
  shadowing the third-party SDK. Pin `mcp>=1.2,<2` because mcp 2.x renamed FastMCP.
- **Why:** Keeps a single owner of `config._ACTIVE` / path rebinding / the job queue. An
  in-process `/mcp` mount would need a remote bridge for Claude Desktop and would expose a
  second unauthenticated PII surface — against the deliberate no-CORS choice in `web/app.py`.
- **Tradeoff:** uvicorn must already be running; the MCP process probes `/api/config` on
  startup and never spawns the backend itself.
- **Scope (read plus starting runs):** list/activate profiles, start/wait on runs, read
  artifacts and application answers, regenerate cover letter, resume facts, verify claim.
  **Not wrapped:** `PUT /api/master-resume`, merge/import writes, `/api/template/*`,
  `/api/libraries/*`, `DELETE /api/workspaces/{id}`, history delete.
- **Follow-up:** Copy `docs/claude_desktop_config.example.json` into
  `%APPDATA%\Claude\claude_desktop_config.json`, restart Claude Desktop, run one real JD
  via `tailor_application`, confirm the run appears in the Tailor tab, then `verify_claim`
  on a fabricated sentence.

## 2026-09-21 — MCP: binary artifacts return paths only, never base64

- **Decision:** Removed the `base64` branch (and `_MAX_INLINE_BYTES = 200_000`) from
  `mcp_server/tools.read_artifact`. `.docx` / `.pdf` now always return
  `disk_path` + `download_url` with `inline: False`; the three `.md` kinds still
  inline `text` and now set `inline: True` for symmetry.
- **Why:** The 200KB cap was sized against Claude Desktop's 1MB hard limit, not against
  token cost. Every `tailored.pdf` in `output/jobs` (46/46, median 47KB) fell *under* it,
  so every `read_artifact(kind="resume_pdf")` inlined ~64k base64 chars ≈ 20k tokens.
  A base64 zip/PDF is also unreadable to the model, and FastMCP serializes the returned
  dict as JSON text — not an MCP blob — so the host can't render it as a file either.
  The payload was pure cost with no consumer (nothing in the repo read the field).
- **Tradeoff:** No way to hand a small binary to a host that can't see the filesystem.
  `_artifact_disk_path` already returns `None` off-filesystem, leaving `download_url`
  as the only pointer. If a real need appears, return a proper MCP blob content type
  rather than reinstating the dict key.
- **Spec delta:** Extends the existing "prefer paths for large files" intent to *all*
  binaries. Tool docstrings in `server.py` and the `get_artifact_paths` hint no longer
  warn about the 1MB limit, since `read_artifact` can no longer trip it.
- **Note:** `read_artifact` still GETs the full bytes to populate `size_bytes` and to
  reuse the client's 404/409 error translation. `get_artifact_paths` likewise still
  downloads all seven artifacts (~1.5MB) purely as an existence check — costs latency,
  not tokens; deliberately left alone.

## 2026-09-24 — Two SPA gotchas found in the UI fix pass
- react-router 7's `setSearchParams` is memoised over the current params, so it changes
  identity on every URL change. An effect that lists it as a dependency re-runs on each
  navigation: RunPage's "reset result_tab on a new job" effect deleted the tab the user
  had just clicked. Key such effects on the real trigger (a ref holding the last jobId).
- `index.css`'s unlayered `button { font: inherit }` beats Tailwind's layered `text-*`
  utilities on `<button>` but not `<a>`, so mixed button/link rows rendered at different
  sizes. Put the font size on the container, and use `.rt-control` to give links the
  same 36px/44px min-height buttons get. (Moving the reset into `@layer base` would fix
  it globally but resize every button that has a `text-*` class — not done yet.)

## Request gate (B8, 2026-09)

- `web/security.py` `RequestGateMiddleware`, outermost. It always refuses a Host that is not loopback or listed in `RESUME_TAILOR_ALLOWED_HOSTS` (400, blocks DNS rebinding). It also refuses a non-GET whose Origin is foreign or `null`, or that the browser marks `Sec-Fetch-Site: cross-site` (403).
- The session token is opt-in (`RESUME_TAILOR_TOKEN`: a value, or `auto`), not always on as the plan said. On a local-first install any process that could steal a token can already read `data/`. Docker publishes on 127.0.0.1 only, and the tunnel sits behind Cloudflare Access, so a mandatory token would mostly add a sign-in step. The desktop shell (DK2) will set it.
- When the token is on, `/?t=<token>` sets an HttpOnly SameSite=Strict cookie. `/api/*` needs the cookie or `X-RT-Token`, except `/api/health`. The token is written to `<DATA_ROOT>/.session_token` (0600) for the MCP client, and `logs.redact` strips `?t=` values.
- Breaking for tunnel users: the public hostname has to go in `RESUME_TAILOR_ALLOWED_HOSTS`, as the README step now says. The 400 body names the variable.
- Not done: running the Docker image as a non-root user. With Linux bind mounts owned by the host uid, a fixed container uid cannot write `data/`, so it needs a uid-mapping decision first.

## Settings page (Phase 2H)
- `/settings` replaces the old redirect to `/vocabulary`. It has five tabs (AI model, Documents, Data, Advanced, About), picked with `?tab=`. Vocabulary left the top nav; Settings → Advanced links to it, and the `/vocabulary` route still exists.
- The model and key checks (`POST /api/models/test`, `GET /api/models/local`, `POST /api/pdf/test`) live in `web/routes/system.py`. They are live probes and never write settings.
- Export (`data_transfer.export_zip`) snapshots `app.db` with SQLite's online backup and skips `secrets.enc`, `.secret_key` and `.session_token`, so keys never travel with a zip. Import always creates a NEW profile and never overwrites the active one: "import" can't destroy data, and a user who wants a replacement deletes the old profile themselves. Import rejects unsafe member paths and enforces 2 GB / 50k-file caps.
- Reset (`POST /api/data/reset {confirm:"DELETE"}`) moves the profile's folders to `DATA_ROOT/.trash/<id>-<stamp>/` rather than deleting them. It then re-seeds defaults, so the profile is usable straight away.
- `storage/db.connect` forgets the "schema initialised" flag when the DB file is missing, so a DB recreated after a reset gets its schema again.
- Resume history restore calls `editorState.syncFromDisk`, because the server has already written the file; `loadDraft` would make the restore look like an unsaved draft.

## First-run onboarding (Phase 2B)
- `/welcome` is a six-step wizard: field, AI model (the Settings `ModelsSection`, embedded), resume (the Template page's `TemplateImportWizard`, with calibration on by default), review, application basics, done. Progress is `kv('onboarding')` in the profile's app.db, so it is per profile and resumes after the app closes.
- Page fit has no step of its own: the import wizard already calibrates on install ("Calibrate too" defaults on), and the review step reports whether fit was measured. A separate step would only repeat that.
- The field choice is applied on the client, through `libraryState.setEnabled` and `runState.setSettings`. Doing it on the server would let the SPA's cached, autosaving settings overwrite the new sources on its next save. The field owns only `core-tech` and `finance-consulting` and the three built-in sources; packs and sources the user added are left alone. Re-choosing the same field changes nothing, so tuning done since survives.
- The Simplify category names are copied from the live README headings (checked 2026-09); `sources.parse_readme` silently skips a category it cannot find, so a typo would mean "no jobs found", not an error.
- The redirect (`OnboardingGate` in `App.tsx`) runs once per page load and never from `/settings`, so a student can leave the wizard for the editor and come back through the setup checklist's "Open guided setup". Skipping records `skipped` and stops the redirect for good.
- A profile with an installed template or at least one resume entry and no onboarding row predates onboarding. It is recorded as complete the first time it is read, so an upgrade never sends an existing user through setup.

## Tailor page split and job-description input (Phase 2C, T1–T3)
- `pages/RunPage.tsx` became `pages/run/{RunPage,JobInput,RunOptions,ProgressPanel,ReportCard}.tsx`. Behaviour is unchanged apart from the items below.
- T1: `POST /api/jd/fetch {url}` and `POST /api/jd/extract-file` (`jd_input.py`) only fill the text box. The student sees and can edit the text before a run, so a bad extraction is visible instead of silently tailored against. LinkedIn and Handshake are refused up front, without a network call: they need a signed-in session, which only the browser extension (Phase 4) has. A 404/410 reads as "posting closed". Text under 200 characters is an error. Text over 50k characters is cut with a warning, never silently; the cap matches `JobCreateRequest.jd_text`.
- T2: the model choice left the Tailor page; the Options card names it and links to Settings → AI model. "Reset options to defaults" keeps the model, effort and apply settings, since those are set elsewhere. Whether "More options" is open is remembered per profile in localStorage (a convenience only).
- T3: `lib/runSteps.ts` groups pipeline stages into six plain steps. As with `runProgress`, the furthest step reached wins, because the fit loop repeats rewrite/render/measure. The time estimate is the median of the last five successful runs in history, and nothing is shown with fewer than two.

## Bullet review and AI-free re-render (Phase 2C, T4)
- Each run now saves `render_snapshot.json` and `template.docx` beside `bullets.json` (`rerender.save_snapshot`). The snapshot holds the resume the final render actually used (after exclusions and facet truncation), the layout, contact fields, target pages and merges. A re-render replays `render.render` with those inputs, so it uses the run's own template even if the live template has changed since. Runs from before this change return 409 with "Tailor again to edit bullets".
- A request states the full set of changes relative to the AI version (edits / reverted / removed), not relative to the last save. That makes it idempotent, and "Reset to AI version" is just an empty request. The AI's files are copied to `*.v1.*` the first time an edit is saved.
- Typed text goes through `rewrite._check_fabrication` for warnings only; it is the student's own claim. Each flagged bullet must be confirmed ("This is accurate") before anything renders, and the confirmation is recorded in `review.json`. "Use original" on a merged bullet restores every source bullet it absorbed, which may overflow.
- A result over the page target is never saved, and the response gives the lines over. That is the fit loop's never-truncate rule applied to manual edits. Without a PDF engine the page count is an estimate, reported as one.
- After a save, `packet.json` (when present) is rebuilt, because the packet records each file's sha256 and the next fill must upload the edited resume.
- The route holds `template_ops.LOCK` like a profile switch does, because the render reads config's per-profile fit constants.

## Tailor page T5–T6: plain-language report and run history search (2C)

- `ReportCard` leads with one headline (`lib/reportSummary.reportHeadline`: "Matched 8 of
  10 required skills · 1 page") and four tiles named from `lib/glossary.ts`; the page
  count lives in the headline, not a tile. Model, ranking, PDF engine, page-fit source
  and fit passes sit under "Technical details".
- Coverage gaps are three checklists from `gapGroups`: missing (`no_evidence` plus
  `missing_must_haves`, deduped: never added for the student, link to the editor),
  untagged (`untagged_evidence`, the evidence snippets reworded by `describeEvidence`),
  and named differently (`near_miss`, link to Vocabulary). The planned one-click "add tag
  X to bullet Y" was not built: gap evidence names a skills line, project tech or
  coursework, never a specific bullet, so there is no bullet to tag without guessing.
- Run history: `RunHistoryEntryOut.company` comes from the run's posting metadata ("" when
  the JD was pasted); search matches every word against role + company client-side.
  "View" is now "Open". "Compare selected" (exactly two finished runs) fetches both
  runs' `/bullets` and diffs the bullets each final document shows (`current_text`),
  keyed by master bullet id (`lib/runHistory.compareRuns`). Runs made before the render
  snapshot existed cannot be compared; the dialog shows the 409 text.

## Apply page 2D (A1–A8)

- `pages/ApplicationsDashboard.tsx` became `pages/apply/{ApplyPage, ApplicationsTable,
  ApplySettingsDrawer, OperationBanner, BrowserConnection, useApplicationTable}`; pure
  logic is in `lib/applyPage.ts` and `lib/applyNotify.ts`. `ProfileGapsNotice` moved to
  `components/`. `ApplicationProgress` was replaced by `OperationBanner`.
- Tabs (`?tab=needs|progress|done`) map to the existing list groups: review, working,
  archived. With no `tab` param the page waits for the review count (skeleton) and then
  opens Needs you if anything waits, so it never flips tabs after first paint. Done =
  archived. To make "Done" hold what students expect, `store.set_status` now archives on
  the transition to **skipped** as well as submitted (a restore still sticks).
- "Why it needs you" (`reviewReason`) is built client-side from the server's
  `review_summary` plus fill hand-off details, so no second copy of the store logic.
  The row's primary button names the step ("Sign in", "Answer 3", "Enter code",
  "Final check"); a blank profile fact links straight to its field. Continue/Reopen keep
  priority when the fill's tab state allows them. There is no in-app OTP entry: the code
  goes into the browser tab, then Continue.
- Settings drawer = `Modal placement="right"`. Modal now reads `onClose` through a ref
  (a parent re-render no longer re-runs the focus effect and steals focus mid-typing),
  and only the topmost open dialog handles Escape/Tab (a confirm over the drawer).
  Auto-submit asks for confirmation when turned on and exposes `auto_submit_ats`, which
  `fill.decide_submit_action` already required but no UI set, so enabling auto-submit
  used to do nothing. A warning shows when no platform is ticked. A cap of 0 reads "No
  auto-submits".
- Pause: `operations.control("pause")` sets `_PAUSE`; the worker checks it only at the
  top of the per-application loop (stage `paused_by_user`), so it never interrupts a
  form. `find` can't be paused. For a user pause, Skip is hidden: the server's skip at
  the top of the loop would just resume.
- "Run now" = `POST /api/applications/daily-run` → `scheduler.run_now` with app.py's own
  `_apply_busy`/`_start_daily_run`. It counts as today's scheduled run only when today's
  time has already passed, so a midday run never cancels tonight's.
- Desktop notifications use the browser Notification API (opt-in, per-browser
  localStorage `rt.apply.notify`). They come from `applyNotifications(prev, next)`
  diffs, and the first poll never notifies. Tauri native notifications replace this in
  Phase 5.
- Detail page tabs: Overview, Job description, Files (with the T4 bullet editor; the
  rerender route already rebuilds the packet), Answers (the fill's `long_text_answers` +
  packet), Form review, Timeline, Notes (`PUT /api/applications/{id}/notes`, via
  `store.patch`). Old `?tab=documents|content` links are aliased. Editing prepared
  answers is deferred to P3-A (answer memory). No screenshots exist yet
  (`FillResult.screenshot_path` is never written), so the Timeline shows status history
  only until SS5.

## Profile 2E: one save bar, student fields, validation (2026-09)

- `pages/profile/ProfilePage.tsx` owns a single sticky save bar across all three
  sub-tabs. The change count is `changedKeys(saved, draft)` plus one when the resume
  draft is dirty. Save runs `validateProfile` first. When a field is invalid, nothing is
  saved: the bar lists the problems and jumps to the first one (on the current tab when
  there is one), opening its tab and group. Otherwise it saves the resume and then the
  profile, and names the part that failed. `EditorPage embedded` hides the editor's own
  Save button and "Unsaved changes" pill.
- Groups are keyed by the backend section name (`packet.PROFILE_FIELDS`), so a gap chip
  opens the group that holds the field. Every group starts open, and the groups a
  student collapses are remembered in localStorage (`rt.profile.closedGroups`).
- New profile fields:
  - `visa_status`: the sponsorship defaults come from `sponsorship_from_visa`, and the
    UI mirrors that as "Auto from visa" hints, which also suppress the blank-gap note.
  - `graduation_date`, `class_year` (blank means it is derived by `class_year_for`),
    `gpa_display`, `school_email`, `security_clearance`, `drivers_license` and
    `hours_per_week_available`.
  - `transcript_path` is server-owned. Only `POST/DELETE /api/applicant-profile/transcript`
    set it (PDF only, 10 MB maximum); the PUT keeps the stored value. The upload response
    is adopted with the student's unsaved edits re-applied on top.
- `packet.profile_path(section, key)` sends `class_year` and `school_email` gaps to the
  application tab. Other education gaps still go to the resume.
- Inline errors appear after a field is blurred, or on every field after a Save attempt.
  A blank value is never an error.

## Resume editor 2F: split, presets, bullet coach, tag chips, history (2026-09)

- `pages/EditorPage.tsx` is now split into `pages/editor/*`, one component per file.
  `suggestMissingTags` moved to `lib/bulletLint.ts`.
- "Add section" offers familiar headings: Research, Leadership, Activities and
  Volunteering are experience-kind; Certifications, Awards, Publications and Languages
  are list-kind. There is also "Something else…" with a free title and a layout kind.
  No new section kinds were added.
- `lintBullet` gives non-blocking tips in the browser:
  - weak opener;
  - an opening verb repeated within the entry;
  - no number (hidden when "has metric" is ticked);
  - more than 2 lines at the calibrated `chars_per_line` (hidden when the character
    counter already warns);
  - no tags.
- Tag chips: vocabulary hits found locally show as "+ tag" buttons at once. "Suggest
  tags" calls `POST /api/master-resume/suggest-tags`, which is pure matching in
  `tag_suggest.py` over the draft vocabulary plus `config.TAG_ALIASES` (the active
  packs). The longest phrase wins, and names of 1–2 letters only match in capitals.
  Nothing is added without a click, because tags are the fabrication guard's whitelist.
- History: the editor has a History drawer (the shared `ResumeHistoryList`, also used by
  Settings → Advanced) with "Undo last save", which restores the previous version. A
  restore is itself a new version.

## Template page 2G: gallery, plain-language issues, page fit (2026-09)

- The saved-template list is now a card gallery. Each card shows page one of that
  entry's `original_export.docx`, served by
  `GET /api/template/library/{id}/thumb.png`. `thumbnails.py` converts the docx with the
  configured PDF engine, then rasterises page one with pdfium (new dependency
  `pypdfium2`, Apache/BSD). It writes the PNG with a small encoder, so Pillow isn't
  needed. The image is cached as `thumb.png` in the entry folder and re-rendered when the
  baseline is newer. With no PDF engine the route returns 503 and the card shows a
  placeholder. The thumbnail shows the design only: no tags, no resume content.
- `lib/templateIssues.ts` explains every analyzer issue code (title, why, steps in Word
  or Google Docs, or a fix in the app). `scripts/export_issue_codes.py` writes
  `lib/templateIssueCodes.json` from `template_analyze.py`. `tests/document/test_issue_codes.py`
  fails when that file is out of date, and a vitest fails when a code has no
  explanation. The raw analyzer message stays under "Details".
- The "Page fit tuning" card calls `POST /api/template/calibrate`
  (`template_ops.calibrate_now`, which returns 409 while a job runs). A failure comes
  back as `ok=False` with the reason and the old constants stay in effect.
  `CalibrationInfo.calibrated_at` is the calibration file's mtime. The stale/missing
  messages now point at this button instead of re-uploading.
- The "use a default template instead" action (`IssueHelp.useDefault`) is recorded in
  the data but not rendered until the P3-T default templates exist.

## Tests 2I: browser e2e on a fake model (2026-09)
- `RESUME_TAILOR_FAKE_LLM=1` makes `llm.client_for`/`async_client_for` return `fake_llm.FakeClient`: rewrite echoes each bullet's current text, scoring gives 6/10, extraction keeps the known tags the posting names, everything else gets the smallest valid instance. Replies are read off the prompt, so the fabrication guard stays clean. The server logs a warning at startup when it is on; it is never on by default.
- `scripts/e2e_server.py` runs a throwaway server (temp dirs, in-memory secrets, auth off) and seeds a synthetic resume, one template (via `tests.test_web._resume_upload_with_profile`) and three applications. Playwright's readiness URL is the last seeded application, so tests never start mid-seed.
- `frontend/e2e/app.spec.ts` covers tailor + bullet edit + re-render, profile save/validation, Apply tabs, template gallery, editor coach/preset, and onboarding/settings; `a11y.ts` fails on serious/critical axe violations. Page-fit steps still need LibreOffice, so CI installs it in the `e2e` job.
- Found by the suite: BulletReview fetched while the run was still going, got a 409 and never retried (now waits on `ready`); the light accent failed contrast on `accent-soft` (4.17:1), darkened to #077468.
- `frontend/.gitignore` gained `test-results/` and `playwright-report/` (Playwright output only).

## Desktop packaging, Phase 5 scaffold (2026-09)

- **Shape.** Tauri v2 shell (`desktop/src-tauri/`) + a PyInstaller `--onedir` build of the
  server (`desktop/sidecar/resumetailor.spec`, entry `src/resume_tailor/infra/desktop_main.py`).
  The shell spawns the server, reads stdout for `READY <port> <token>`, and navigates its
  window to `http://127.0.0.1:<port>/?t=<token>` — the existing B8 cookie bootstrap, so the
  web UI needs no desktop-specific code. The window starts on a bundled page
  (`desktop/ui/index.html`, "Starting…"); only that page has Tauri IPC (`log_folder`), the
  127.0.0.1 origin gets none.
- **`desktop_main` sets the environment before importing the app** because `config` reads
  `RESUME_TAILOR_*_DIR` at import. Storage defaults to the per-user app-data folder (own
  `app_data_dir()`, same paths as platformdirs, no new dependency); any variable already set
  wins. The token is always on: blank/`auto`/`off` get a fresh random token, because the
  shell must know the value the server will use. Ports 8000–8010 first (where the extension
  scans), else any; the socket is bound before uvicorn starts and handed over, so no race.
  READY is printed from `Server.startup` after `started`, never before the port listens.
- **`RESUME_TAILOR_FRONTEND_DIST`** (new, `web/app.py`): the frozen build points the SPA mount
  at `_MEIPASS/frontend/dist`; unset keeps `PROJECT_ROOT/frontend/dist`.
- **Orphans.** Killing the shell (not quitting) left the server holding its port. Fix:
  `--exit-with-stdin` — the shell holds a piped stdin it never writes; EOF (any shell exit,
  including SIGKILL) sets `server.should_exit`. Verified under Xvfb: 0 servers after killing
  the shell.
- **Crash restart.** stdout EOF = server exited → restart, at most 3 in a row without a READY
  in between (READY resets the count); then the start page's `#failed` state shows the log
  folder. Quit sets `quitting` first so the reader thread does not restart it.
- **Resources, not `externalBin`.** `externalBin` takes one executable; the onedir build is a
  folder (`_internal/` beside the exe). `bundle.resources` maps it to `server/`; the bundler
  copies the folder's *contents* flat, and `server_program` accepts either layout.
- **Verified here (Linux):** frozen sidecar 263 MB, READY, SPA and API served, token 401/200,
  Playwright driver, watchlists and seeds bundled; `desktop/sidecar/smoke.py` passes against
  it; shell spawn/restart/no-orphan under Xvfb; `cargo test` (READY parsing). Not verified:
  Windows/macOS installers (built only by `release.yml` on a `v*` tag).
- **Deviations from DK1–DK8:** no updater, signing or notarization (owner's decision; the
  release is a draft); macOS ships per-arch dmgs (arm64 + x64) instead of universal; tray is
  Open/Quit only (no Pause automation / Run discovery / autostart); failure screen shows the
  log folder rather than "Copy diagnostics"; not done — DK5 LibreOffice detection UI and font
  registration, DK6 data-folder import, DK8 store publishing; not verified on clean VMs.

### Desktop fixes found while writing the owner guide (2026-09)

- **Template install in the frozen app.** `template_ops._run_build` spawned
  `sys.executable scripts/build_template.py`; frozen, `sys.executable` is the server and
  `scripts/` is not bundled, so the "build" would have started a second server and hung
  the install. Frozen (or no script) now returns non-zero at once and the caller's
  in-process build runs — the same fallback tests already exercise.
- **`.env` in the frozen app.** `config` loads `PROJECT_ROOT/.env`, which frozen is the
  install folder. `desktop_main` now reads `<app data>/.env` for missing variables (a copy
  of a checkout's `.env` works) and defaults `CHROME_CDP_URL` to `http://127.0.0.1:9222`
  instead of the Docker host name.
- **Windows data folder is `%LOCALAPPDATA%\ResumeTailorData`.** Tauri's per-user NSIS
  installer puts the program in `%LOCALAPPDATA%\<productName>` = `...\ResumeTailor`; data
  must not share a folder with files updates replace (checked in the bundled NSIS
  template: uninstall deletes only its own files, but the overlap is fragile).
- **release.yml**: Windows only by default (macOS minutes cost 10x on a private repo; opt
  in per run or with `RELEASE_MACOS=true`); the macOS x64 job is gone (macos-13 runners
  retired); a tag `vX.Y.Z` sets the installer version so installs upgrade in place.
- Known limit: `transcript_path`/`portfolio_path` and packet artifacts are absolute paths,
  so moving the data folder needs a re-upload of those files (which also re-keys packets).

### In-app updates and the MIT license (2026-09-26)

- **License**: MIT (`LICENSE`); the repo goes public so installed apps can read Releases
  without credentials. `scripts/third_party_notices.py` writes THIRD-PARTY-NOTICES.txt
  (Python from `requirements.lock` for this platform, npm runtime deps, cargo crates;
  identical texts deduplicated) into the installed server folder, with `LICENSE.txt`.
  Attribution matters for docxtpl (LGPL-2.1; PyInstaller onedir keeps it replaceable),
  certifi and tqdm (MPL-2.0).
- **Updater**: tauri-plugin-updater, driven from Rust only. The SPA still gets no Tauri
  IPC; the server relays over the pipes the shell already held (`SHELL check|download|
  apply` on stdout, `UPDATE <json>` on stdin, which used to be read and discarded). The
  alternative, giving the 127.0.0.1 origin IPC, would hand every script on that origin
  the power to install software.
- **Never automatic**: check on start (+30 s) and every 12 h; download only on the
  user's click; `apply` only when `get_queue().busy()`, `daily_busy()` and
  `operations.active()` are all clear, after a zip of data + templates to
  `OUTPUT_ROOT/backups` (newest 3; output/ is never itself backed up and is gitignored in
  a checkout). A failed backup aborts the install.
- **Draft gate**: release.yml keeps releases as drafts and adds `latest.json`; the feed
  is `releases/latest/download/latest.json`, which ignores drafts, so publishing is the
  ship step. The workflow refuses to build while `plugins.updater.pubkey` is the
  placeholder or the signing secret is missing.
- **Shell restart bookkeeping**: `server_exited` now acts only if the child in the mutex
  is still the one whose stdout ended (pid), so a server restarted after a failed
  install is not mistaken for the old one exiting.
- Not verified here: no Rust toolchain on the dev PC, so `update.rs`/`lib.rs` compile
  and `cargo fmt` are first checked by CI's desktop job; the end-to-end install needs
  two signed builds (docs/GUIDE.md §6).

## 2026-09-27 - Per-request run context and mutable-state audit

RunContext now captures workspace paths, calibration, routing, vocabulary, and writing style. JobQueue enters one context per job; the worker remains serial. ContextVar values are copied explicitly by run_in_context/submit_in_context for child threads. A module subclass maps legacy config monkeypatch.setattr calls into the process default context, so test patches remain effective without shadowing context views. The path and fit names have no real module globals; config.__getattr__ serves them. resolve and style.activate update the active context, or the process default when none is active. Existing cache fingerprints and keys are unchanged.

| Module | Mutable state audited | Classification and disposition |
| --- | --- | --- |
| config | _DEFAULT, _RUN_CONTEXT, _ACTIVE, _PINNED | Workspace paths, calibration, backends, vocabulary, and style are per run in RunContext; _DEFAULT and _ACTIVE preserve legacy process defaults; _PINNED remains a ContextVar overlay. |
| config | _VERB_INDEX, _VERB_INDEX_SOURCE, _VERB_INDEX_LOCK | Process cache keyed by vocabulary dict identity; lock and captured local index prevent cross-context races. |
| style | _ACTIVE | Process default only; active run styles live in RunContext. |
| libraries | _ACTIVE_MEMO | Per-workspace memo now keyed by libraries path; writes invalidate all entries. |
| web/jobs | queue_singleton, JobQueue._jobs/_pending/_order/_lock/_worker | Process scheduler and job records, keyed by job id; each execution builds its own workspace context; single worker retained. |
| workspace | _LOCK | Process registry lock; shared by all workspace mutations. |
| convert | _profile_dir, _SOFFICE_LOCK | Process LibreOffice profile and converter lock; output arguments carry workspace paths. |
| desktop_update | _waiter, _state, _out, _lock, _write_lock | One application updater and output stream, intentionally process shared. |
| logs | _configured_dir and run-id ContextVar | Logger configuration is process wide under OUTPUT_ROOT; run id is already context local. |
| llm | _LEARNED_CEILING | Process measurement cache keyed by base URL and model, independent of workspace. |
| secret_store | _backend, _backend_lock | Process credential backend rooted at DATA_ROOT, independent of active workspace. |
| mcp_server/server | _client | Process client to one local web service, independent of workspace. |
| apply/operations | _ACTIVE_ID, _LOCK, _RUN_LOCK, _CANCEL, _RESUME, _SKIP, _PAUSE | One process Apply/browser operation at a time; the lock enforces that ownership. |
| apply/store | _cache, _imported, _LOCK | Snapshot cache includes database path and generation; import set is keyed by database path; lock covers shared access. |
| apply/submit_guard | _last_submit, _PACE_LOCK, _PAUSE_LOCK, _rng, _sleep, _clock | Installation-wide submit pacing and pause state; shared intentionally across profiles. Clock/sleep are test seams. |
| apply/ats_api | _ASHBY_BOARD_CACHE | External company board metadata keyed by company, independent of workspace. |
| apply/form_guards | _blocked, _blocked_lock | Process block list keyed by host, shared across Apply actions. |
| apply/daily, apply/scheduler | _DAILY_LOCK, _PROGRESS_LOCK, _STATE_LOCK | One process Apply scheduler and progress writer, intentionally shared. |
| apply/packet | _WRITE_LOCK | Serializes packet replacement for a job id; packet path resolves within the run context. |
| web/extension | _pending, _seen_written, _LOCK | Installation-wide extension pairing and token throttle; store is under DATA_ROOT. |
| web/security | _auto_token | Installation-wide session token, independent of workspace. |
| web/template_ops | LOCK | Shared template mutation lock; workspace-specific file paths are resolved per call. |
| web/routes/setup | _probe_cache | Connectivity probes keyed by endpoint/model, independent of workspace. |
| web/app | _scheduler_stop | Process scheduler lifecycle event, shared intentionally. |
| storage/db | _local, _initialised, _init_lock | Connections are thread local and keyed by database path; initialized set is path keyed. |
| Static lookup dictionaries across config, apply, render, and web modules | Provider tables, aliases, prices, ATS hints, schema maps, route registries | Process shared read-only reference data; no run mutation or workspace data is stored in them. |

The two legacy tests that assumed process-wide routing/rebound globals were updated to assert the new context contract. No queue parallelism, Apply concurrency, cache-key format, or process model changed.

### Profile .zip import and export size fix (2026-09-27)

- **Per-path request size limit in ASGI middleware**: `_RequestSizeLimitMiddleware` previously rejected every request with `Content-Length > 10 MB` before FastAPI parsing, blocking large profile imports despite `data_transfer.MAX_IMPORT_BYTES = 2 GiB`. The middleware now checks path and method: `POST /api/data/import` allows requests up to `data_transfer.MAX_IMPORT_BYTES` plus a 1 MiB multipart overhead allowance; all other paths retain the existing 10 MB limit (`template_ops._MAX_UPLOAD_BYTES`).
- **Streaming import without memory buffering**: `import_data` in `web/routes/system.py` previously buffered the entire uploaded zip into memory via `await file.read()`. It now inspects the spooled size via `file.file.seek(0, 2)` / `tell()` / `seek(0)` for the 413 check, and passes the underlying spooled file object directly to `data_transfer.import_zip(file.file)` under `template_ops.LOCK`. `data_transfer.import_zip` and `read_manifest` accept binary file-like objects (as well as `bytes` or `Path`), streaming member contents to disk with `shutil.copyfileobj`. All safety checks (`MAX_IMPORT_FILES`, zip-bomb uncompressed size cap, path validation, skipping `workspace.json`) are preserved.
- **Export written to temp file**: `data_transfer.export_zip` now writes the export archive to a temporary file (`tempfile.NamedTemporaryFile`) on disk rather than buffering in `io.BytesIO`. The `/api/data/export.zip` route returns a `FileResponse` holding `template_ops.LOCK` while building, and cleans up the temporary file via `BackgroundTask(path.unlink, missing_ok=True)`. `export_zip_bytes` provides a buffered-bytes wrapper for callers that need bytes.
- **Frontend error clarity and size limit indication**: `frontend/src/lib/errors.ts` maps 413 / oversized payload errors to plain English ("File is too large" / "This file is larger than the 2 GB import limit."). In `DataSection.tsx`, the card description indicates up to 2 GB and `onImport` validates `file.size <= 2 GB` before uploading.
- No deviations from the design specification.

 # #   2 0 2 6 - 0 9 - 2 7   -   B o u n d e d   p a r a l l e l   t a i l o r i n g   p i p e l i n e 
 
 J D   c o n s e n s u s   v o t e s   u s e   a   t h r e e - w o r k e r   p o o l   a n d   c o l l e c t   r e s u l t s   i n   s u b m i s s i o n   o r d e r ;   c a c h e   w r i t e s   p u b l i s h   v i a   t e m p o r a r y   f i l e   r e p l a c e m e n t   u n d e r   a   w r i t e   l o c k .   T h e   w e b   q u e u e   d i s p a t c h e s   u p   t o   e a c h   j o b ' s   ` m a x _ c o n c u r r e n t _ j o b s `   l i m i t   ( d e f a u l t   t w o )   w h i l e   c o n v e r s i o n   h a s   o n e   p r o c e s s   l o c k   f o r   W o r d   a n d   L i b r e O f f i c e .   D a i l y   r o w   w o r k e r s   i n h e r i t   R u n C o n t e x t ,   p r e s e r v e   s a m e - r o l e   g r o u p   o r d e r ,   a n d   g u a r d   s h a r e d   c o u n t e r s ,   i n d e x   r e g i s t r a t i o n ,   p r o g r e s s   s n a p s h o t s ,   a n d   l o g   a p p e n d s .   P D F   c o n v e r s i o n   r e m a i n s   s e r i a l i z e d   b e c a u s e   W o r d   C O M   a n d   t h e   s h a r e d   L i b r e O f f i c e   p r o f i l e   a r e   n o t   s a f e   t o   o v e r l a p . 
 
 
 
 # #   2 0 2 6 - 0 9 - 2 8   -   m a c O S   a d   h o c   s i g n i n g   f o r   A p p l e   S i l i c o n   r e l e a s e 
 
 
 
 * * W h a t : * *   T a u r i   n o w   s i g n s   t h e   m a c O S   a p p   a d   h o c   a n d   t h e   r e l e a s e   w o r k f l o w   v e r i f i e s   t h e   r e s u l t i n g   a p p   s i g n a t u r e   b e f o r e   u p l o a d i n g   t h e   D M G . 
 
 * * W h y : * *   v 0 . 2 . 4   m a c O S   b u n d l e   h a d   n o   T a u r i   s i g n i n g   i d e n t i t y ;   T a u r i   d o c u m e n t s   t h a t   A p p l e   S i l i c o n   d o w n l o a d s   f r o m   G i t H u b   R e l e a s e s   c a n   b e   r e p o r t e d   a s   d a m a g e d   w i t h o u t   a n   a d   h o c   s i g n a t u r e .   T h e   T a u r i   u p d a t e r   a r c h i v e   h a s   a   s e p a r a t e   m i n i s i g n   s i g n a t u r e . 
 
 * * I m p a c t : * *   T h e   a d   h o c   s i g n a t u r e   c h e c k s   b u n d l e   i n t e g r i t y   a n d   a d d r e s s e s   t h a t   G a t e k e e p e r   s y m p t o m ,   b u t   i t   d o e s   n o t   i d e n t i f y   t h e   d e v e l o p e r   o r   n o t a r i z e   t h e   a p p .   m a c O S   m a y   s t i l l   r e q u i r e   a p p r o v a l   i n   S y s t e m   S e t t i n g s   >   P r i v a c y   &   S e c u r i t y .   D e v e l o p e r   I D   s i g n i n g   a n d   n o t a r i z a t i o n   r e q u i r e   A p p l e   c r e d e n t i a l s . 
 
 
## 2026-10-02 — Shared model queue, resume quality review, and template switching

**What:** Limit physical model requests per endpoint (local 1, cloud 3), require version-bound acknowledgement of underfill/missing selected sections before Fill, and restore page-fit measurements only for matching template/profile/resume/PDF-backend inputs.
**Why:** Job and browser concurrency controls do not bound provider traffic. Preview, selection badges and metadata previously refreshed independently; saved-template activation also recalibrated by default.
**Impact:** Limits are process-wide across workspaces, with no fixed batch pause. Older resumes without sufficient saved measurement evidence require Prepare again. Application acknowledgement fields use the existing SQLite JSON column, so old rows acquire empty defaults without a destructive database migration. Previously measured calibrations without input fingerprints are preserved as unverified backups rather than reused across a switch.

### 2026-10-04 — post-fit stages run concurrently; expansion on demand

- `_TailorJobRun._bonus_artifacts`: expansion and skills run on worker threads
  (`config.submit_in_context`) while the cover letter drafts on the job thread (its
  render may drive Word over COM). Each stage already swallowed its own errors and
  wrote its own files; `infra/model_queue.py` still caps in-flight model requests
  (local 1, cloud 3), so local backends just serialise. The CLI stays sequential
  (it prints each artifact).
- `JobSettings.no_expand` now defaults to True: only Apply uses the expansion, and
  every Apply tailor run goes through `daily_rows._job_settings`, which forces it on;
  the MCP `tailor_application` tool forces it on too. Any finished run can make it
  later with `POST /api/jobs/{id}/expansion` (`job_followups.generate_expansion`:
  saved requirements/bullets/backends, unfiltered master resume, cached relevance
  scores, one expand call, packet rebuilt if present). Apply's Prepare calls the same
  function when `preparation.check` reports only `missing_expansion`, instead of
  re-tailoring the whole run. Existing profiles saved `no_expand: false` explicitly,
  so the new default only reaches new profiles until the user flips the run option.

## 2026-10-05 — Apply Find jobs progress and control alignment

**What:** Find jobs exposes optional structured phase/count progress through the existing operation API. Sources and postings each occupy half the bar; completed searches reach 100%, while older active operations show an indeterminate indicator. Activity renders newest first. Settings label rows reserve the help control's height, and header pills share desktop/touch control sizing.
**Why:** Find was previously one 0/1 task regardless of work performed. Logs remain human-readable activity rather than a source of parsed progress; source failures and completed posting futures count as attempted work. The existing unlayered row-action CSS makes help buttons 28px on desktop and 36px on touch.
**Impact:** The percentage reflects equally weighted stages, not time remaining; Find no longer shows the item-based ETA. Existing nightly progress and Prepare/Fill behavior are retained. Model control alignment and pill sizing are verified with browser geometry checks.

## 2026-10-05 — Header pill typography CSS cascade

**What:** Header pills now use a scoped unlayered typography rule in addition to shared control sizing.
**Why:** Browser inspection proved the global unlayered `button { font: inherit }` overrides layered Tailwind typography: Ready/Pause rendered at 16px/400 while the update link rendered at 12px/600 despite matching utility classes.
**Impact:** All three pills now render at 12px/600 with a 16px line height; unrelated button styles remain unchanged. Browser regressions check computed typography as well as geometry.

## Profile form controls: dates, choices, hints (2026-10-07)

- Every Profile date is `DateParts` (month select + year box, day box for `earliest_start`); storage stays `YYYY-MM[-DD]`/`Present`, older free text shows as a chip with "Pick a date instead" rather than being rewritten.
- A blank field's fallback is shown inside the control ("From resume (June 2027)", `Default: …`, "Auto from visa: Yes"); helper lines are reserved for real explanations. Fallbacks come from the server (`fallbacks` on the applicant-profile response).
- `ChoiceOrOther` derives its "Other…" mode from the value, not mount state: option lists load after first render, so a frozen initial guess left "Asian" stuck on Other.
- Notice period is a number + unit; conversion to a form's option or unit is deterministic (`apply/answers/notice.py`), never model-picked.
- Custom answers that restate a built-in field are flagged and merged by `POST /api/applicant-profile/merge-custom-answer` (fills the field only when unset/default, then drops the entry).
- Remembered answers also list the hybrid resolver's AI picks (`/api/answer-memory/ai-choices`) with Forget.

## 2026-10-07 — Resume content collapsible entries and section moves

**What:** All five entry kinds use collapsed headings by default; new entries open automatically. A Move to dropdown transfers whole entries to the end of another section with the same kind, retaining UI expansion and offering the existing draft Undo.
**Why:** Section titles are arbitrary, so compatibility uses kind. List ids can repeat across sections, so list rows now receive stripped client-only keys like education and skills. Editors remain mounted while hidden to retain pending field input when collapsed.
**Impact:** Moves stay unsaved until the existing Save flow; empty source sections remain. No backend schema, template, LLM, or content transformation is required. Expansion is page UI state and resets on leaving the editor or reloading it.

## 2026-10-08 — Black/white redesign (SPA, extension, splash, icons)

**What:** Every page, the extension popup and options page, the content-script chip, the desktop splash and the icons moved to a black/white system:
- white or `#0a0a0a` pages with soft grey (`#f7f7f6`) or `#151515` tiles;
- one racing-green accent (`#1f6b4a`, mint `#6fbf98` in dark);
- Fraunces titles, Geist for UI, Geist Mono for data;
- 4px corners; no gradients or blur; one flat overlay shadow.

The approved visual target is `docs/design/reference.html`, and the rules live in `docs/design.md`.

**Why:**
- The old cream/teal/Plex/rounded-xl look read as generic AI UI.
- Green was rejected as a button fill. The primary button is ink: black in light, white in dark.
- Dark status colours are muted (attention `#8699cb`, danger `#d17875`, success `#6fae90`) at an 8% chip tint, so they don't glow.
- Each status pairs a text label with its own mark shape (check, ring, diamond, spinner, dash or dot), so meaning never depends on hue.
- Dark selected states are a mint outline plus a ~12% wash, not a solid fill.

**Impact:**
- **Tokens:** `chrome`, `sunken`, `field`, `primary`/`on-primary`, `selected*` and `attn*` were added. `warn`, `warning`, `info`, `info-soft` and `bg` were deleted after every page moved off them; use `attn` (needs you) or `ink-muted` (plain note). The Tailwind radius scale is 4px everywhere, and `shadow-2xs`…`md` are none.
- **Base CSS:** the unlayered `font: inherit` rule is gone, because Tailwind preflight already handles it.
- **Fonts:** self-hosted through `@fontsource-variable/*` 5.3.0 in the SPA, and copied woff2 files in `extension/fonts/`. There are no Google Fonts requests, so the desktop app and the MV3 CSP both work offline.
- **Accessibility:** `e2e/a11y.ts` now runs axe in both light and dark on every route that calls `expectAccessible`.
- **New primitives:**
  - `Tile` (with `embedded`), `TileSection`, `StatusMark`/`StatusChip`, `Segmented`, `Meter`, `DataList`, `Stat`, `SelectionBar` (`label`), `ResultFrame`
  - `DataTable` gains `bare` and `selectable={false}`
  - `Stepper` gains `divided` and `meta`
  - `Tabs` gains a `variant` (`underline` or `segmented`) and an `orientation`
  - an `rt-link` utility
- **No behaviour changes:** all selectors the e2e tests rely on were kept. The build ran as parallel Orca worktree workers merged in order onto main.

## 2026-10-08 — Redesign polish: orange attention, one-line rows, uniform buttons

**What:**
- "Needs you" (`attn`) is now orange: `#b0390a` in light mode, `#e0965c` in dark. Red stays for failures, and no status uses blue any more.
- An application that is ready to fill gets a green-dot `ready` tone.
- A ready row the server will not fill (for example `resume_quality_unverified`) shows "Check resume" with a Review action. A fillable row gets a filled primary Fill button.
- `buttonClass` includes `rt-control`, so links and buttons share the 36px floor (44px on touch). `rt-row-action` stays at 28px.
- Descriptive and error text in table cells and notice rows uses `TruncatedText`. It shows one line; when cut off, a click opens a floating box at the click point.
- `SettingRow` gains `layout="stacked"|"action"`. Application details groups start collapsed, opening only until onboarding is done or when the URL has `?setup=1`.
- The Template page has a large preview with a 280px info rail, and its galleries scroll horizontally in a single row.

**Why:**
- The user found blue too calm for urgent states, and wrapped error text made the tables look broken.
- Links styled as buttons were 28px tall next to 36px buttons.
- The first orange, `#c2410c`, failed axe contrast on its own 10% chip tint (3.9–4.5:1), so it was darkened to `#b0390a` (4.6–5.2:1).

**Impact:**
- The e2e profile test now opens the collapsed groups.
- Green is still never a button fill, so positive actions use the ink primary. The user declined both a green Save button and green outlines.

### 2026-10-08 — UI polish round 3 (Apply, headers, galleries, settings)

- Page eyebrows removed everywhere (`PageHeader` keeps the prop). Apply's nightly-run status became a secondary chip-button beside "Apply settings" (accessible name still `/^Nightly run: /`); onboarding relies on its stepper. Ledes widened to `max-w-[110ch]`.
- `review_summary` no longer cuts field labels at 40 chars (`store_views._clean_label` keeps whitespace cleanup only) — the UI truncates to one line via `TruncatedText`, so the popover now shows full text.
- `Modal` right drawers take `size: "md" | "lg"`; Apply settings uses `lg` (~672px). Apply rows are one line per cell (~52px); both attention notices use `rt-row-action` so they match in height.
- Template galleries show the top half of the page (`aspect-[8.5/5.5]`, `object-top`); the thumbnail is a "Zoom …" button opening the full page in a modal. Card actions right-aligned; "Tune page fit" sits in the stats row; "Active: …" moved into the preview tile.
- Settings action rows (test connection, PDF conversion, open template/vocabulary, pair browser, diagnostics) use `SettingRow layout="action"`. Vocabulary tabs share Profile's underline nav classes through one helper. Logo mark offset so it centres on the wordmark caps.

## 2026-10-08 Secondary buttons use the ink fill
Secondary buttons were `bg-field` with a faint `line-hover` border on a `panel` tile (#0f0f0f on #151515 dark, #fff on #f7f7f6 light), so they read as black-on-black / white-on-white. The CSS matched docs/design/reference.html; it was a design flaw, not a token bug. The user chose ink fill for secondary too (same as primary: white in dark, black in light). Changed `lib/buttonClass.ts` plus hand-built buttons in AskAnswerCard, TableControls (Previous/Next), ProfileSwitcher (Manage), CopyButton, and TableFilters (Columns). Inputs, selects, chips and steppers keep `bg-field`.

**2026-10-08 — Quiet `outline` button, `Switch`, nav-style header utilities.** After
secondary became ink-filled, every low-weight action shouted as loud as the page's main
one. `buttonClass("outline")` (ink border/text on `sunken`) now carries pagination,
API-key Save, Copy, Columns, Export CSV and the Apply drawer's Run now / Job sources /
Check connection; key-row Remove is the bordered `danger` variant so the gaps either side
of Save read equal. `ui/Switch` (native checkbox, `role="switch"`, Job sources' track)
replaces checkboxes for immediate on/off settings (`Toggle`, nightly run, auto-submit,
notifications, vocabulary packs, dry run, compare's identical bullets); list picks such as
auto-submit platforms stay checkboxes. Pause automation and the settings trigger lost
their boxes (pause becomes an attention chip only while paused); the profile `<select>`
became a list with an accent bar and the theme `Segmented` uses `variant="underline"`.
`DataTable`'s narrow-screen cards put each heading and value on one line; a heading-less
column (a "…" menu) joins the line above at its end, and `end: true` right-aligns a cell
(Apply's Next step).

**2026-10-08 — Tone-coloured row actions; outline fill is the page colour.** Apply's row
action colour now names the step: `attention` (orange outline) for needs-you steps
(Answer, Review, Continue, Reopen), `success` (green outline) for Fill, `danger` for a
failed retry, plain `outline` for routine steps and View. `outline`'s fill moved from
`sunken` to `field` (white in light, near-black in dark). Set up, Nightly run, profile-gap
buttons, Validate and Import from a .zip use it, so neighbouring buttons alternate ink and
outline. Tailor's failed rows put the error beside the chip on one line, like Apply.
Settings → Advanced selects share one width (`selectWidth.ts`) and centre in their rows.

**2026-10-08 — Button levels (Proposal A): solid, tinted, plain; no outlines.** Outlined
buttons read poorly in dark and black/white everywhere flattened the hierarchy. `outline`
became `plain` (`--color-plain`, grey a step off the tile); `attention` and `danger` are
washes (`--color-attn-tint` / `--color-danger-tint`, stronger than the chips' `*-soft`);
`success` is solid green and only Fill uses it. Bulk bar: Tailor again / Continue / Reopen
orange, Fill green, Prepare and Archive plain, Skip red; the bar itself moved from the green
wash to `sunken`. Archive was suggested green and declined: green is reserved for "ready".

### Settings cleanup (2026-10-09)

**Four tabs: AI, Data & backups, Browser extension, About.** Documents (PDF engine + calibration numbers) and Advanced were removed: the PDF test lives in About → System check, and a failed test also shows on the setup checklist (`setup.py` only reads `system.last_pdf_check()`, never converts on a poll). Calibration already shows on the Template page and setup checklist; characters per line meant nothing to users. Resume history moved to the editor's History drawer, with `content/resume_diff.py` lines ("Acme (Experience): edited 2 bullets") — deterministic, raw-dict based so an unvalidatable old version still diffs.

**AI settings are app-wide** (`app_settings.py`, `DATA_ROOT/ai_settings.json`): one computer, one model; profiles are about content. Split/overlay sits inside `workspace.load_settings`/`save_settings` so the ~15 callers were untouched. `seeded` on `GET /api/settings` now reads `load_settings()["empty"]` (the profile's own keys), since the overlay makes `defaults` non-empty.

**Retired from the UI**: First-draft bullets (default 1.0 = no cap, so web runs are unchanged; the CLI flag stays), Force fresh results (Clear cache covers it), Skip skills list and Skip tech/coursework (facets choose *which* tech/courses show; skipping only truncated in listed order — leaving things out is the Include panel's job). Saved values are dropped on load so a hidden `True` cannot keep skipping a stage. Expansion became a positive "Application-form text" toggle beside Cover letter. Fill target max is 0.98, not 1.0: a measured page almost never reaches exactly full, so 100% would spend every grow attempt and warn on every run.

**Connection tests run automatically** (`useModelCheck`: ~800 ms debounce, results cached per target+provider+model, in-flight calls shared, skipped while a key is missing; a key save clears the cache). Status shows on the model cards and as a chip beside the key. **Usage** (`GET /api/usage`, `infra/usage_spend.py`) prices measured telemetry tokens with `estimate.price_for`; unreported usage and unknown models are never estimated. The price table has no Claude 5 entries yet, so those show "Price unknown". Header: the gear became a profile pill (person icon); theme is its own cycling button — users read the gear as a sun.

### Include tile: one section list, skill groups, education, link labels (2026-10-09)

**One collapsible list replaces "Section order" + the per-section entry lists.** The entry lists followed the resume's order while the arrows above them edited a per-run override, so the tile showed two different orders. Rows now follow `includeSections.orderedSections` (the per-run order under a generic template, the resume's order under a fixed one — the same rule `sectionBalance.activeSections` uses). Rows start collapsed on every mount (not remembered); the header summary ("1 of 2 included", "Left out") keeps switched-off entries visible while collapsed. GPA/coursework moved inside the first Education row.

**Skill groups and education entries are excludable per run.** Neither has an id, so skill groups key by label and education by `school|degree`; both match case/whitespace-insensitively and fail open on a rename (adding ids would migrate every master resume for little gain). An emptied skills/education section is dropped from `sections`. Known gap, deferred to the template-mode work: a fixed template's headings are static text, so an emptied or excluded section still prints its heading there.

**Project links switch moved to the options column** beside "Projects to include": it is one global setting (`no_project_links`), and a resume can have several project sections, so it does not belong inside any one of them. Hidden when the template has no projects section.

**Project link labels come from the URL** (`lib/linkLabel.ts`): known hosts get their brand spelling (GitHub, not the old "Github" default), hosted-app subdomains (`*.vercel.app`, `*.github.io`, …) get "Live demo", anything else the capitalised domain name. The label follows the URL while it is still a default (empty, derived from the old URL, or legacy "Github"); a typed label is kept. Stored labels are not rewritten in bulk. The field is now "Project link"; the contact field stays "GitHub URL" (it is the GitHub profile).
- **Skill detection: quiet failure note, automatic retry, runs join the pass in flight
  (2026-10).** `GET /api/master-resume/skills` reports `error` only while bullets still wait
  (a later successful pass makes a stale failure history). The editor calls
  `POST /api/master-resume/skills/refresh` once per visit when bullets wait with nothing
  running, and shows one muted note, never a button or a blocker. A tailoring run that
  starts while a save's refresh is in flight waits for it (`skill_refresh.wait_idle`,
  polled in 1 s slices so cancel still works, capped at `JOIN_TIMEOUT_S`) rather than
  sending the same bullets to the model twice, then clears the failure on success.

## Template page: one tile, Resume | Cover letter views (2026-10-11)

The preview, Quick adjustments, Edit layout in Word, Page fit and the Cover letter card
were five stacked tiles; the cover letter's settings lived in a drawer with its own small
preview. They are now one tile (`components/template/workspace/TemplateWorkspace.tsx`)
with a segmented view switch kept in the URL (`?view=cover`): the document on the left,
the tools that apply to *that* document on the right. The views deliberately differ —
Resume: look (font/margin summary, Quick adjustments, Word round trip), page fit,
technical details; Cover letter: design (matches resume / own letter) and the letter's
parts in print order. No look controls on the letter: a generated letter inherits the
resume template's look and an own letter's look is its file, so a second set would let
them drift. Quick adjustments still opens the right-hand panel (its per-field table needs
~480px; the column is 320). Only parts with options (Letterhead, Subject, Sign-off)
expand; on/off-only parts are plain switch rows. Cover settings autosave (debounced,
revert on failure — `lib/useCoverAutosave.ts`); "Your own letter" is not saved until a
letter is uploaded. Saved/Starter/Upload stay below the tile: a template switch changes
both documents.

Edit layout in Word now tells "closed without saving" from "not opened yet": `status()`
records `seen_open` in `session.json` the first time the editor's lock file appears, and
returns `editor_closed`; reopening clears it. A lock file left by a crashed Word still
reads as open.

Follow-up (2026-10-11, supersedes the placement above): the view switch sits at the top
of the right column, so the document fills the left column from the tile's top edge to
its bottom (`workspace/workspaceLayout.ts`: switch, document, tools cells; on phones they
stack switch → document → tools). Page fit tuning is back as its own tile under the
Template tile, exactly as before the redesign (`PageFitCard`), and "Lines per page" is
back in the Resume view's summary.

Quick adjustments as an adjust mode (2026-10-11):

- **Layout.** The right-hand drawer is gone. Quick adjustments turns the Resume view into
  an adjust mode:
  - The draft preview (page images, sticky) is on the left.
  - The settings are on the right, in a column widened to 420px (`ADJUST_GRID`), so the
    select rows aren't cramped.
  - The view switch is replaced by Cancel and Apply, so a draft can't be lost by
    switching to the Cover letter view.
- **Cancel** asks first only when something has changed.
- **Apply** installs the result as "<label> (adjusted)" (`adjustedLabel` never stacks the
  suffix) and returns to the normal view. A read-back that needs review opens in the
  import wizard as before.
- **What's shown.**
  - Separator rows appear only for parts the template prints.
  - The Links section appears only when the template prints links.
  - The font box is a searchable combobox over the installed fonts (`FontPicker`,
    `lib/fontSearch.ts`).

Quick adjustments follow-up (2026-10-11, supersedes the notes above where they differ):

- **Collapsible groups.** Font stays open at the top. Margins, Bullet styles, Separators
  and Field emphasis are collapsed groups, and only one is open at a time
  (`adjust/AdjustSettings.tsx`, `AdjustSection.tsx`). Each header shows what the group
  is set to, or "N changed", so a collapsed group still tells you its state.
- **Links row.** The Links section became an "All links" row at the top of Field
  emphasis, with toggles styled like B/I/U: an "A" over a `doc-link` bar for blue, and
  U for underline.
  - The row's U sits in the U column.
  - Link fields (LinkedIn, GitHub, Project link) no longer offer their own U, because
    the links row's underline always wins on a link run.
- **Typeface box.** It shows the same down chevron as the native selects below it, and
  the chevron turns up while the list is open.
- **Re-applying under the same name.** Applying again under the same "(adjusted)" name
  used to fail with "already exists". `POST /api/template` now accepts
  `replace=true`, which overwrites the entry with that label in place: same id, files
  staged and then swapped (`template_library_store._overwrite_library_entry`).
  - Quick adjustments always sends it.
  - The template being adjusted keeps its own name, so it is never overwritten.
  - The note under Apply says whether this saves a new template, updates the active
    one, or replaces an earlier copy.

### Settings → AI: one models tile, one keys list (2026-10-11)

The Light/Heavy split (v1.6.0) gave each role its own card with its own key rows and
hid every other key behind "Manage other keys". Users found keys scattered. Now one
**AI models** tile holds a row per role with only Provider + Model and a status chip;
**API keys** is one combined list again (the chosen providers' keys highlighted, each
with the test result of the model that uses it, a failure on either role winning). A
role on a custom server gets a "Custom server (Light/Heavy)" block at the top of that
list holding API format, server URL and its optional key — the key stays bound to role +
format + URL (unchanged backend), so changing the URL shows Not set. Needed keys are
listed even if `/api/secrets` has no slot for them yet. `useRoleModel` holds each
role's selection, connection and test once per page so the tile and the keys list
never test twice. Onboarding's Tools step uses the same tile with only the needed keys.

### Desktop window lockdown (2026-10-19)

The desktop window no longer behaves like a browser tab. F5 / Ctrl+R reload,
Alt+arrow and mouse-button history navigation, the browser's right-click menu (Back,
Reload, Save as, Print, Inspect), Ctrl+P/S/U/O/F/N/T/W, page zoom, Ctrl/middle-click
opening a second app window, and a file dropped outside a drop zone (which would
replace the app with that file) are all switched off. Reason: a reload mid-run dropped
the live progress stream and Back left the page; none of these has a meaning in an app.
Two layers, because neither covers everything alone: `desktop/src-tauri/src/lockdown.js`
(an initialization script, main frame only, also works on macOS) only calls
`preventDefault()` — never `stopPropagation()` — so the SPA still sees every key for its
own shortcuts; on Windows `webview_settings.rs` turns off WebView2's browser accelerator
keys and default context menus, which also covers the embedded PDF viewer that page
script cannot reach. Debug builds keep DevTools/Inspect. `dragDropEnabled: false` hands
file drops to the page (Tauri's native handler swallowed them before), and drop zones
carry `data-dropzone`. Text gets the app's own Cut/Copy/Paste/Select all menu
(`TextContextMenu`, desktop only via `lib/useDesktop`). The browser build is untouched.
Recovery without F5: Reload on the error screen and Settings › About › Reload window.
The pre-redesign UI is archived on branch `archive/classic-ui` (never merged back).

### Desktop file actions (2026-10-19)

In the desktop app, file buttons are native: **Save PDF… / Save Word…** (and the cover
letter, diagnostics, profile export, starter letter and Apply CSV) open the system Save
dialog; a run's resume and letter also get **Show in folder** and **Open in Word**. The
browser build keeps plain download links (`components/FileActions.tsx` picks by
`useDesktop`). The web UI still has no Tauri IPC: the page fetches the download URL's
bytes and POSTs them to `/api/desktop/save-as?name=`; the server writes
`SHELL save {id,name,ext}` on stdout, the shell (`window_requests.rs`, `rfd` directly —
every tauri-plugin-dialog release that fits needs a newer tauri than the shell pins)
shows the dialog and answers `DIALOG {id,path}` on stdin (`infra/desktop_shell.py`).
The page never chooses a path, so a page script cannot write anywhere the person did not
pick. Show in folder / Open take a run id and a fixed kind, never a path
(`infra/local_files.py`, which also holds the Open-in-Word helper `template_edit` uses).
Window titles use the same relay (`SHELL title`). Every `/api/desktop` route 404s unless
the server runs as the desktop sidecar. The desktop app no longer auto-downloads the PDF
after a run (it filled Downloads with copies); it raises a system notification instead
when the window is in the background and notifications are on. **Ctrl+P** prints the
document on screen (resume, letter, template preview) through an off-screen same-origin
frame (`lib/printTarget.ts`); with no document showing, the browser build keeps its own
Ctrl+P and the desktop app does nothing.

### App shell: rail, command bar, status bar (2026-10-19)

One desktop-first layout for both builds (approved mockup:
https://claude.ai/artifact/497Eg1bPqf2WWRXUkBF4AJ; the pre-redesign UI is on branch
`archive/classic-ui`). The wrapping header is gone: a left rail (`components/shell/AppRail`)
holds Tailor, Apply (with the Needs-you count, polled from `/api/applications?group=review`),
Resume, Template, Profile, then nightly apply, setup health, update, the profile switcher
and Settings; below 900px it shows icons only and the bottom group opens from one button.
Each page's title is a `ui/CommandBar` rendered through a portal into the shell's slot
(`lib/shell.ts`), so it spans the work area whatever width the page column has; intro
copy under titles was deleted. Success and info toasts now go to the status bar
(`StatusBar`, `useStatusLine`), held 8 s, or 30 s when they carry an action such as Undo;
errors stay toasts because they must be read. The document still scrolls (Apply and the
application page restore positions with `window.scrollTo`), so the rail, command bar and
status bar are sticky and sticky page parts offset by `--rt-bar-top` / `--rt-bar-bottom`.
The master resume moved from Profile › Resume content to its own page, `/resume`, with its
own Save and Discard; `/profile/resume`, `/editor` and stored packet links redirect, and the
backend now emits `/resume` for education gaps. Theme moved from a header button to
Settings › Appearance with the notifications switch. Ctrl+1…5 and Ctrl+, open the rail's
pages in both builds (Chrome keeps Ctrl+1…8 for its tabs, so the rail shows the hints only
in the desktop app). The window title is "<page> — ResumeTailor", with "• " while edits
are unsaved, set through the shell relay on desktop. `docs/design/reference.html` still
shows the old header; it is redrawn once the page density pass lands.

### Tailor workspace and the shared document viewer (2026-10-19)

Tailor is two panes: the job description and Options on the left (after a run, tabs
Job | Report | Review bullets | Application content, kept in `?pane=`), and the tailored
documents on the right, sticky and filling the window, or the run's progress while it
works. Tailor resume and History sit in the command bar; History (the Recent runs table)
opens in a right-hand drawer and closes when a run is opened. The old "Last result" tile
and its Documents tab are gone: documents are always beside the report. A job file
dropped on the Job description tile is read like Upload a file. `DocumentViewer`
(`components/viewer/`) replaces the hand-built iframes in `DocumentsCard` (Tailor and an
application's Files) and `TemplatePreview`: document tabs, Fit width / Fit page and zoom
through the PDF URL fragment (`lib/viewer.ts`; the frame remounts on a change because
Chromium's viewer ignores fragment changes), Open in window, and each document's own
actions. Still one PDF frame at a time (Chromium's single PDF plugin on Windows).
`PreviewCompare` keeps its two side-by-side frames: comparing is its point. The cover
letter's text and Regenerate moved to Application content on Tailor; an application's
Files tab still shows them under the viewer. The run history's row menu saves through
the Save dialog in the desktop app.

### Resume editor undo, Ctrl+S and find (2026-10-19)

- The 6-second Undo toast and `UndoBar` are gone. `lib/undoStack.ts` keeps whole-resume
  snapshots (50 steps) of structural edits only; typing stays the field's own undo, so
  Ctrl+Z inside a field never reverts a removed entry. `useResumeUndo` records a change
  when `structureKey` (section/entry/bullet identities in order) moves: labelled by the
  caller's `pushUndo` before a removal, otherwise by `describeChange`. Edits that come
  from outside the editor (import, history restore, Discard) clear the stack, since its
  snapshots would resurrect a different resume. The stack is not cleared on save: undoing
  after a save just makes the draft dirty again.
- Undo is whole-snapshot, so undoing a removal also reverts text typed after it. Accepted:
  the old toast had the same semantics, and per-field diffs were not worth the code.
- Ctrl+S clicks `data-shortcut="save"` on the next tick after blurring the focused field;
  `BufferedField` commits on blur, and clicking first saved the stale draft.
- Ctrl+F is the app's only on desktop (the shell's lockdown blocks WebView2's find bar);
  in the browser build it stays the browser's find. Both builds keep "/" for search.
- The Resume entry filter matches every query word against an entry's text plus its
  section title, ignoring ids and tags; an open entry always shows so a new blank one
  does not vanish while filtering.

### Ctrl+K command list (2026-10-19)

- Components offer commands with `useCommands(build)`; the provider keeps the builder
  in a ref and calls every builder only when the list opens. Registering never
  re-renders, and the list shows each page's state at the moment Ctrl+K was pressed
  (a disabled Save stays out). Commands are not a second implementation: each `run`
  calls the same handler as the page's button.
- Ctrl+K works while typing (it is a modifier chord, like Ctrl+Enter) and stays out of
  first-run setup, like the rail. The list hands focus back to where it was before
  running the command on the next tick, so a command can move focus itself (Filter
  entries).
- Groups rank the open page's actions first, then Go to, Appearance and App. "Reload
  window" is in both builds: the desktop app has no other reload once F5 is locked.

### Density pass (2026-10-19)

- Tiles stay for distinct objects; settings-like pages read as rows. Rather than rewrite
  every card, `Tile` reads a `TileLayout` context: "flat" drops the box and keeps the
  heading and its hairline rows. Settings, Profile, Vocabulary, Job sources and the Apply
  list switch it on, so `ModelsCard` and friends stay boxed inside onboarding.
- Profile moved its save bar into the command bar (state + Discard + Save, Ctrl+S) and
  its tabs into a left section list, matching Settings. Save problems show above the
  content.
- Apply: the nightly run is a one-line strip with its review items folded; table rows
  are `py-2`. The selection bar stays on screen at "0 selected" (selecting must not
  shift rows), contrary to the mockup.
- An application's detail keeps the tailored documents beside every tab from `lg` up,
  as on Tailor; the Files tab becomes Extras there. Template flipped to tools left,
  document right for the same reason.
- `docs/design/reference.html` (v6) redraws the shell: rail, command bars instead of
  page heads with intro copy, status bar, the two-pane Tailor and the Ctrl+K list.

### Layout feedback pass (2026-10-19)

- The main area lost its `max-w-[1920px]`: past 1920px everything sat left with a blank
  right side. Setup pages still centre their own column.
- The document column is sized to one Letter page at the window's height
  (`--rt-viewer-h`, `--rt-doc-w` = height × 0.773 + chrome, capped at 62%); the controls
  get the rest, so widening the window widens them, not the PDF. Zoom and Fit width /
  Fit page were dropped: nobody changes them, and the page always fits now.
- Tailor resume moved under the posting (the user pasted on the left, then had to reach
  right). History left its drawer for a full-width second view; opening a run returns.
- Template went back to document left, tools right (user preference), so it is the one
  exception to controls-left. Its Resume | Cover letter switch is in the command bar.
- Profile: tabs across the top, groups ruled apart (`TileLayout` "ruled"), two-column
  fields; the user found the flat rows hard to scan and wanted some of the old look back.
  The setup wizard reuses "ruled", so `ModelsCard` is no longer boxed there.
- Settings and the wizard copy the mockup: a full-height section/step column, label-left
  rows (`ROW_LABEL_COLUMN`) instead of right-aligned controls.
- Apply: search, tabs and filters on one toolbar row. Job sources: the selection bar sits
  under the filters with Select all in it.
- Found on the way: `applicantProfileState.refreshSummaries` was a new function every
  render, so `ExperienceFields` refetched about 16 times a second since bec21b9.

### Second feedback pass (2026-10-19)

- Template went back to v1.17.0's layout verbatim (one tile, switch and Refresh at the
  top of the tools column, page fit below, centred column); only the slim command bar
  and the shared `DocumentViewer` (sized `aspect-[8.5/11]`) stayed. The user preferred
  it to the full-width, unboxed version.
- One style for Resume and Profile: Profile copies the Resume page (section list down the
  left, boxed tiles), which also brings back v1.17.0's side-by-side contact tiles. The
  "ruled" `TileLayout` was removed; the setup wizard is boxed again.
- Theme is a rail row again (System → Light → Dark), so it is one click away. The
  Appearance tab went with it; notifications live only in Apply settings, as in v1.17.0.
- The rail's bottom keeps only what needs attention: the setup pill hides when ready,
  Pause automation moved to Apply's command bar.
- Tailor and an application's page split 6:4 (`minmax(0,3fr)_minmax(0,2fr)`); the
  one-page-wide document column (`--rt-doc-w`) is gone, because only the controls grew.
- Later the same day the split became 5:5: at 6:4 the user still saw the page as about
  7:3 beside the controls.

### Apply progress banner (2026-10-19)

The user picked three of five mockups (weekly goal, activity heatmap, pipeline) and asked to
choose between them in settings. `ApplySettings.progress_banner` (`goal` default, `activity`,
`pipeline`, `off`) and `weekly_goal` (default 10) live in the per-profile Apply settings, so
an older app reading them back simply ignores the fields (MINOR, not MAJOR). The server only
reports raw facts (`apply/funnel/store_stats.py`: each send's time and company, stage counts
with archived rows left out of the live ones); weeks, streaks and the heatmap are worked out
in the browser (`lib/applyProgress.ts`) so "this week" follows the user's own time zone.
A send's time is the first sent-like status in its history, falling back to `status_at`.
The banner hides until a source has found a posting; its buttons switch Apply tabs rather
than navigate. Heatmap month labels skip a month with under three columns so short months
don't run into the next label.

### Review fixes before v1.18.0 (2026-10-19)

- Resume undo restored the whole snapshot, so undoing a removal also reverted text typed
  after it. A step now restores only the structure: `undoStack.restoreStructure` keeps the
  snapshot's sections, entries and bullets in its order but takes each one's content from
  the live resume, matched by `_key` first (list rows can share ids across sections), then
  id. Applied through a functional update so it reads the newest state.
- Ctrl+K captured each command's closure when the list opened, but opening it blurs the
  focused field, whose buffered value commits only then; Save ran with the old value. The
  palette now lists again after opening and looks the command up again when running it,
  skipping it if it became disabled.
- Desktop Save as… re-uploads the file's bytes, which the 10 MB request-size middleware
  refused for big backups. `/api/desktop/save-as` now gets its own 1 GB cap in the
  middleware, and the profile export uses `POST /api/data/export/save`, which builds the
  zip and moves it to the chosen path on the server, never through the page.
- With the document beside an application's tabs, `coverDetails={false}` hid the cover
  letter's guard warnings; `DocumentsCard` now shows them (`CoverLetterWarnings`) over the
  viewer whenever the letter's details are not shown.

### Third feedback pass (2026-10-20)

- The desktop rail's "Ctrl 2" wrapped under Apply's Needs-you count; hints are now
  `whitespace-nowrap shrink-0` and the label truncates. Settings › About › Keyboard
  shortcuts has "Show shortcut hints" (`JobSettings.show_shortcut_hints`, an
  `app_settings.TOP_KEYS` key, so one choice for every profile; desktop only, since the
  browser build never shows the hints).
- Settings capped its rows at 60rem and left a blank right side on wide windows. The panel
  now fills the window; from `2xl` the shared label column is a third of the row,
  descriptions stop at 80ch, the model pickers at 56rem, and the shortcut list runs in two
  columns from `xl`.
- A Sources row (and any table row) sometimes would not untick: a second click inside the
  double-click interval highlights a word, and the text-highlight guard then ignored the
  click. `isRowSelectClick` skips that guard for `detail > 1`, and
  `preventRowHighlight` stops the word highlight on mousedown.

### Progress banner options (2026-10-20)

Each banner has its own options in Apply settings › Progress banner, saved per profile as
`ApplySettings.goal_banner` / `activity_banner` / `pipeline_banner` (partial objects; the SPA
merges them over the defaults in `lib/progressOptions.ts`, so an older settings file reads as
before). Goal: what counts (sent / autofilled / tailored), week start (Monday / Sunday), day
boxes, nudge line, action buttons, compact. Activity: 4/13/26/52 weeks or a custom from–to
(drawn by whole weeks, days outside blanked), what counts (adds found), color (green / blue /
orange / purple via `color-mix`), best/last day, what's waiting, actions, compact sparkline.
Pipeline: all time / this week / this month / 30 days / custom, 2–5 stages (kept in funnel
order, never fewer than two), cards / funnel / compact, percentages, biggest drop, actions.

`/api/applications/progress` now also returns `postings`: per posting the time it reached each
stage (`PostingTimes`; a later stage implies the earlier ones, `_reached_at`). Ranges and
stage choices are counted in the browser from that list, so changing an option never refetches.
The pipeline over a date range is a cohort by found date (postings found in the range, and how
far they got), not stage events in the range — otherwise a range could show more sent than
found. "Not screened yet" in the biggest-drop line uses the live total, so it shows only for
all time.

### Desktop Save as… / Show in folder fixes (2026-10-20)

Save as… (and the window title, and update checks) failed with a bare 500 in the installed
app: the shell read the server's stdout with Rust `BufRead::lines()`, which ends at the
first line that is not UTF-8. Anything printed in the Windows code page (a library's print,
a "’" in a log line) stopped the reader; its end of the pipe closed while the server kept
running, so every later `desktop_update.write_line` raised OSError. Fixed on both sides:
the shell decodes each line lossily (`read_lines_lossy`) and keeps reading; the server keeps
a private UTF-8 duplicate of stdout for protocol lines (`desktop_main.shell_channel`) and
points fd 1 at stderr (discarded by the shell) for everything else. A closed pipe is now
`desktop_update.ShellGone` → "The app window stopped answering. Quit ResumeTailor and open
it again." instead of a 500.

Show in folder opened Documents: `Popen(["explorer", f"/select,{path}"])` quotes the whole
argument when the path has spaces, and Explorer ignores a quoted `/select,`. It now passes one
command line, `explorer /select,"<path>"`.

## 2026-10-21 — Appearance tab: accent, banner dialog, sidebar, autostart

**What:** Settings › Appearance (theme, accent, UI scale, opening page, sidebar layout, progress-banner live preview, start-with-computer). Banner options stay per-profile; accent/scale/theme live in theme.json (seeded pre-paint). PDF viewer is Letter-aspect capped at window height. Apply table columns/status persist in `table_prefs`.
**Why:** Cosmetic customization without a second Appearance dead-end; desktop port changes invalidate localStorage for durable prefs.
**Impact:** MINOR release. Autostart does not clean up on uninstall. Heatmap "green" = theme accent; custom heatmap hex lifts in dark mode.

## 2026-10-21 — Banner customize dialog width + column options

**What:** Centered Modal gained `size="xl"` (`max-w-5xl`); BannerCustomizeDialog uses it so the live preview matches Apply banner width. Goal/Activity/Pipeline options take `columns` and lay out as a 2–3 column grid under the preview (drawer stays stacked).
**Why:** `size="lg"` was ignored as meaningfully wider for banner previews; stacked controls under a wide preview wasted horizontal space.
**Impact:** Customize popup is ~64rem; Apply settings drawer unchanged (no `columns`).

## 2026-10-21 - Progress banner: accent-only heatmap, option columns, customize link placement

**What:** Heatmap always draws in the app accent; the Activity color picker and the unreleased custom-hex support are gone (`heatFill(level)`). `ActivityBannerOptions.color` stays in the schema (shipped presets only) so saved settings still validate, but nothing reads it. Customize dialog options use `OptionColumns`/`OptionGroup` (three columns, Show always third); long date ranges (Activity Dates, Pipeline Postings found) are dropdowns (`OptionSelect`) since the Segmented wrapped unevenly. "Customize banner" sits at the right end of each full banner's action row; the Goal banner's "Goal: N a week - Change" line was replaced by it. Heatmap cells are fixed tracks (max 14px) packed at the top right instead of stretching.
**Why:** User feedback on the dialog layout and banner balance; one accent setting instead of a second per-banner color.
**Impact:** Compact banner styles still have no Customize link (unchanged). Appearance Theme card shows the picker directly (no "Appearance" row label).

## 2026-10-22 — Referral search links on the Overview

`ReferralLinks.tsx` gives two LinkedIn people-search links (company recruiters; people in
the role at the company). They are plain user-clicked links; nothing in the app or the
extension fetches LinkedIn, which keeps the capture-only rule. The role keyword strips
term, year, level and location words so "Data Analyst Intern (Summer 2026) - NYC"
searches "Data Analyst"; a title with no job words left gets only the recruiter search.

## 2026-11-13 — Setup wizard split into two stages

**What.** The first-run wizard now has two stages. Stage 1 is field, resume, resume
content and AI model: the four things tailoring needs. Leaving its last step forward
(Next or Skip) sets `completed`, parks the wizard at `personal` and opens Tailor. Stage 2
is personal info, application details, job lists & browser (new step `apply_tools`) and
review; it runs with the app open and ends by setting `apply_done`. The job-list picker
moved out of the field step and the browser picker out of the AI step, both into
`apply_tools`. The content step shows the editor's contact block, because the personal
step no longer comes before it and a missing name blocks tailoring.

**Why.** A new student had seven steps between opening the app and a first tailored
resume, three of them needed only by Apply. A Simple/Advanced mode was considered and
rejected: it forks every page, and the delay was in the wizard order, not in the number
of controls on screen. All rail pages stay visible because Apply is a core part of the
pitch.

**Impact.** Steps before the first tailored resume: 7 → 4. Rows written by the one-stage
wizard are mapped on read (`onboarding._upgrade`, keyed on the missing `apply_done`):
finished rows get `apply_done` and `guide_dismissed`, so existing users see nothing new;
a row left at `personal` resumes at `content`; a row left at `application` or `review`
is marked `completed` and resumes there. `save()` forces `step = "done"` only when both
stages are finished and the caller named no step, so editing a finished step never closes
the app. The e2e seed sets all three flags (an established user).

## 2026-11-13 — Getting started guide

**What.** A six-step guide for a new student: finish setup, tailor a first resume, set up
applying, find jobs, fill a first application, send it and track replies. It sits in
Tailor's empty document pane and replaces the rail's setup pill ("Get started · 2/6");
the pill's panel lists the guide instead of the setup checklist while it shows. Apply's
empty state offers "Set up applying" until stage 2 of setup is finished. "Hide guide"
sets `guide_dismissed`; Ctrl+K has a command to show it again.

**Why.** Shortening the wizard got a student to a first resume sooner, but nothing told
them what came next. A written-only guide was rejected as the sole answer (students
rarely read one); a spotlight tour was rejected as more to maintain than a checklist.

**Impact.** No new route: `lib/guide.ts` builds the steps from `/api/setup-status`, run
history, onboarding `apply_done` and `/api/applications/progress`. A step is ticked only
by what the app records, never by clicking the guide. `GuideProvider` re-reads on
navigation, on `rt:setup-changed` and when a run finishes; a hidden guide costs one
onboarding read per navigation. "Finish setup" links to the first required item still
missing, not to the wizard. The panel shows one list at a time because guide plus
checklist together ran off the top of an 800px window.

## Simple | Full view (2026-11-14)

The pages show everything the owner wants; the target student (non-technical, low effort) wants which jobs, one button to apply and what needs them. One app-wide switch, `ui_mode`, decided once on the first settings read: Simple for a new install, Full when onboarding was already completed (the owner keeps every control). Simple trims inside pages only; the sidebar keeps its pages (the user chose this; Appearance › Sidebar already hides pages). The rule that keeps it safe: a control is hidden only at its default, with no problem to report and no `?reveal=` asking for it, so auto-submit or a nightly run that is on can never disappear. Apply in Simple: Match, Company, Job posting, Posted, Status, Next step, search and Find jobs; no row checkboxes or bulk bar. Application details: 13 fields nearly every form asks, plus any with a value or a profile gap. Nightly run and auto-submit stay off and hidden; the Getting started guide offers the nightly run as an optional, uncounted step after the first fill (it only finds and tailors). Auto-submit is never offered in Simple. Known gaps: Settings › Browser extension and imported pay data are hidden in Simple even when used (no cheap "is it used" read); a student who paired the extension reaches it through `?tab=browser` or Full. Import errors were deliberately left for a separate task.

## One-screen first import and student wording (2026-11-16)

A live run with five synthetic resumes showed where students stall: uploading a Word resume installed the design but not the words (the import checkbox was off), the screen was four screens tall, a second upload of the same file failed on a duplicate name, a resume without job dates or with a sidebar had no way forward, and a PDF dropped on the main box was refused. In Simple view a found posting also had no Prepare or Fill button at all.

**Decision.** In Simple view the setup wizard's resume step is one box for Word or PDF, a short list of what was read, and one button. The template name, page-fit tuning and the content import are no longer choices there. With an empty resume the words are saved without the merge-or-draft question. A PDF, or a layout that cannot be a template, gives its words on the first starter template with one click; fixing the file is the second choice. The mapping controls stay one click away ("Something's off"), and Full view and the Template page keep the full wizard. A found posting's next step is "Tailor files" in both views.

**Rejected.** Hiding the mapping controls for good (a wrong section kind still needs them); auto-installing a starter when a Word layout is blocked without the student pressing anything (they may prefer to fix the file); renaming "master resume" everywhere (bullet review and the report use it to tell it apart from the tailored page).

**Impact.** `components/template/SimpleResumeImport.tsx` and `SimpleImportReview.tsx`; `useTemplateContentImport` is now the single import path (the Resume page panel uses it too). A name taken from the filename gets a number when it is taken; a name the user typed still reports a clash. `resumeIsEmpty(null)` is false, so an unloaded resume still gets the question. `import_contact` no longer stores the bare word "LinkedIn" or "GitHub" as an address. The setup resume step no longer blocks Next on a bad contact field (the next step shows and validates it). The job lists step needs one list on when lists are offered. Model roles are shown as "AI for tailoring" and "AI for filling forms"; code and settings keep light and heavy. Not yet seen running: the AI model step on a machine with no key, and a real fill.

## MCP as an apply assistant + agent kit (2026-12-03)

- **Scope widened to reversible writes** (owner decision): mail accept/dismiss/undo, action
  items done/reopen, profile fields and saved answers, `send_to_apply`, and starting a Find.
  Still never exposed: Fill, submit, operation controls, the automation switch, master
  resume / template / vocabulary edits. Sponsorship, authorization and visa profile fields
  need `student_confirmed=true` (the agent must ask in chat first); the Workday password
  and document paths are neither read nor written.
- **Reconnect instead of a fixed URL/token.** The desktop app makes a new token each launch
  and binds the first free port in 8000–8010, so an MCP process started by an agent went
  stale after an app restart. The app now writes `<DATA_ROOT>/.server_url` beside
  `.session_token`; `BackendClient.from_env` re-reads both and retries once on a refused
  connection or a 401. Tests that inject an ASGI client pass no `reconnect`, so a 401 still
  surfaces there.
- **One FastMCP instance in `server_core`**: area modules (`server_mail`, `server_fit`,
  `server_after_send`, `server_profile`) register on it and `server.py` imports them before
  `main`, so running any module as `__main__` cannot create a second instance. New tool
  implementations call the generic `BackendClient.request`; the typed wrappers stay for the
  original tools and their tests.
- **Agent kit lives in the package** (`src/resume_tailor/agent_kit/`), not at the repo root,
  so the installed app can export it (`collect_data_files("resume_tailor")`, package-data
  globs). It holds only `INSTRUCTIONS.md` + skills; the export writes CLAUDE.md and AGENTS.md
  as copies of INSTRUCTIONS.md, so the kit never puts a CLAUDE.md into this repo (it would
  load as an area guide here and trip the pair test). `docs/skills/` moved into it.
- **Packaged MCP**: the sidecar binary takes `--mcp` (`desktop_main.run_mcp`): sets only the
  storage folders, imports the server, never binds a port. The spec adds
  `collect_submodules("mcp")`; the binary is `console=True`, so stdio works.
- Settings › AI agents is link-only in Simple view, like Browser extension.

## Agents check the email matching (2026-12-04)

The daily review (agent kit `daily-job-review` step 3, `INSTRUCTIONS.md` loop step 2) now lists hiring emails matched to no application (`search_job_emails(app_id="none")`, mirroring `signal="none"`) and flags matched ones whose employer differs from the row's `company`, then proposes fixes in one table; nothing changes without the student's yes. `list_applications(q=...)` (the route already searched company/role/location) lets the agent find the right row. A stored email's id is its proposal id, so a pending proposal is re-filed with `decide_email_proposal(id, "accept", app_id=...)`; a decided one is moved on Tracker. Also: Claude Desktop's Windows package (MSIX) build reads its config from `%LOCALAPPDATA%\Packages\Claude_*\LocalCache\Roaming\Claude`, so Settings › AI agents now shows that path when the folder exists. Found on the owner's machine: the mail store only holds mail read since v1.33.1, because a check reads from a day before the last one; older mail was never stored (a backfill is open).

## Work survives a restart; run IDs checked (2027-01-01)

First stage of moving the app to an always-on home server (one container per person). Two things blocked it: a restart lost every queued job, and `POST /api/jobs/history/delete` used its ID as a folder path unchecked.

- **Run IDs.** `runs.run_dir` is the one way from an ID to `<OUTPUT_DIR>/jobs/<id>`. It checks the name only (`ntpath.isreserved` plus dots and separators, on every system). A first version compared `Path.resolve()` results and failed now and then on Windows: resolving a folder another thread is creating at that moment keeps the `\\?\` prefix, so a run just starting was "unknown". `UnknownRun` is a `FileNotFoundError`, so routes that already turn that into a 404 needed nothing.
- **Workday passwords** are never written to `workday_vault.json` in plain text when the secret store refuses them. A *generated* one that cannot be stored stops the fill before Create Account (`password_not_saved`): the account would exist with a password nobody has. One an older version left in the file stays until the store takes it.
- **Jobs on disk** (`web/job_store.py`): one file per job, written before `submit` returns, removed when it ends. Files, not an `app.db` table, because an older app refuses a newer schema. The file holds the resume, guidance and settings as submitted, so an edit made meanwhile stays out of the run as before. Attempts are counted at start; after two cut-short attempts a job is failed, in case the run is what stops the app. Extraction, scores, facets and skills are cached, bullet rewriting is not, so a repeated run pays for that part again.
- **Shutdown.** While Python exits it refuses new threads, so a run in progress fails on its own. `JobQueue.stop` (end of the lifespan) marks that time: such a failure is not recorded and the file stays. Its row may say `tailor_failed` by then; `restore` puts it back to `tailoring`.
- **Rows.** The thread that waited for a job normally finishes its Apply row. A restored job has none, so the queue does it (`daily_rows.finish_tailoring`, shared by all three paths), in the job's own profile.
- **Prepare** restarts for `held_ids` (what it had not finished), at most twice, unless it was paused or cancelled; `_release` now saves at once so a finished posting is not prepared again. Postings whose own job came back are left to that job.
- **Nightly run.** `apply_scheduler.json` records which process is running it. One started by another process and never finished is tried once more that day, within the same `max_new_per_day`. Known gap: the few postings being fetched or screened at the moment of the stop are already known, so the second try skips them; they wait on Apply for Prepare.
- **Second launch.** Uvicorn runs startup before it binds the port, so a second server on the same data would have restarted the first one's jobs. `infra/server_lock.py` (an OS lock, released even on a kill) leaves that work to the first.
- **Priority.** `submit(priority=...)`: jobs a person starts go ahead of the nightly run's. The place in `_order` is the order they run, so `queue_position` needs no second rule.
- Exports leave `tailor_queue/` out and imports ignore it: an import must never start AI runs.

Checked on a real server with a throwaway data folder and the fake model: three jobs, killed during the first, each finished once with its PDF; the same after a normal shutdown; and a Prepare of four postings killed halfway ended with four rows Ready and four runs.

## Home server and linked laptop (2027-01-01)

Replaces the design in "Work survives a restart": the server is **one app**, later with accounts, not one container per person. Reasons: one thing to update, back up and watch, and less memory. The price is that only our own code will keep two people apart, so nobody but the owner gets the token before accounts exist.

- **Two full copies, not a thin client.** The laptop keeps its own data and works alone when the server is off. Rows carry `link` (`LinkState`): `server_id`, `run_id`, how much of the timeline was sent, and on the server `taken_at`, `received`, `followed`, `wanted`.
- **Timeline entries are the message.** Each status change has an id, applied once, so a batch sent again after a lost answer changes nothing. This made every "killed halfway" case the same case.
- **The server is the judge.** A row's own changes go up first; only then does the laptop take the server's status. That is why equal ranks (interview, rejected) may follow the server without a flip-flop.
- **Applications from any source go up once they were sent**, because the server reads the mail and has to know them. Rows that are only ready do not: the server would tailor them again and its run would replace the student's.
- **A Prepare the server cannot start yet is kept** (`link.wanted`) and started by the scheduler, so the laptop may close at once.
- **`store.add`/`store.restore`:** a cancelled Prepare used to put back a copy of the row from before it, which dropped sent copies and mail answers recorded meanwhile. `restore` now keeps them.
- **Bundles are checked twice:** names before unpacking (no paths, no reserved names, no links), hashes after. `run.json` leaves without the server's folder names.
- **First sync of 5,800 rows** took over 3 minutes because each row was one write over the whole table; `store.update_many` makes it one write per batch, about 4 s.
- **Backup:** restic, not age: retention, deduplication and its own check. The container is paused while its files are copied, so the database and its WAL belong together; the copy is opened and checked before it is encrypted.
- **Firewall:** an own nftables table loaded by Docker's service before Docker starts. If the rules do not load, Docker does not start. Without them the app, which opens pages from the internet, could reach the home network.
- **Memory** with the fake model: 90 MB idle, 360 MB with 8 jobs at once; the limit is 2 GB. Real model answers were not measured.
- Old `applicant_profile.*.json` backups can hold a Workday password in plain text (seen in ones from September 2026), so the guide's copy command leaves them out.

Checked with a server in Docker and a separate laptop copy, throwaway data, fake model: 255 routes with four wrong tokens each answer 401 (only the health check and the extension's pairing are open); capture, tailor, receive, fill a local form up to review, mark submitted, undo; the laptop killed right after Prepare and while receiving; the server killed while tailoring; a submit made while the server was off. Nothing was lost or doubled. A backup of a killed server restored into an empty folder and opened with the same rows and PDF.

Not checked: Hyper-V, Ubuntu itself, systemd, Tailscale, a real AI key on the server, the packaged desktop app. Open: a request that works for over 100 s (Tune page fit) would be cut off behind Cloudflare; an import over 512 MB may not fit in the container's `/tmp`.

## Accounts on the home server: everyone's data apart (2027-01-01)

Stage 1 of "one app with accounts". Several people share one process, so the question for every file, lock and cache was whose it is. No new pages yet; the owner adds people from the terminal.

- **The folder is the boundary, and it comes from one place.** `config`'s four roots stopped being constants: on a server `config.DATA_ROOT` is `<root>/people/<id>/` for the person bound now. Every path in the app is built from the roots, so 255 routes became private without being touched one by one. The alternative, a person argument on every function, would have been hundreds of edits with one forgotten one being a leak.
- **Nobody bound is an error, not a default.** A plain thread starts without a person, and about ten places started one. With a fallback to some default person each would have worked and been wrong. `config.carry_person` passes on only the person, never the run or a pinned model.
- **Ids are not enough.** The same posting has the same row id for everyone, and everyone's first profile is `default`. Live state keyed by those (`fit_rows`, `cover_on_demand`, `daily_progress`) is now per person (`infra/per_person.py`).
- **One job queue, not one each,** because Stage 2 has to share out the turns. Lookups answer for the current person, so another person's job does not exist rather than being refused.
- **Sign-ins:** a laptop code works only as the header and a browser session only as the cookie, so neither stands in for the other. The shared `RESUME_TAILOR_TOKEN` and `deploy/connect.html` are gone from the server.
- **Templates ran code.** docxtpl renders a .docx as a Jinja template, and plain Jinja reaches Python from any tag. The sandboxed environment closes that on the desktop too, where a template from a stranger was the same risk.
- **LibreOffice follows links inside a Word file** with the app's own rights, so on a server it gets a copy with only Word's own parts and no pointers outside (`document/safe_docx.py`). .doc, .odt and .rtf cannot be cleaned that way and are refused until LibreOffice has its own container (Stage 2). The bundled templates give pixel-identical PDFs with and without the cleaning.
- **Stored paths:** an imported profile is data somebody else wrote. Paths in it are dropped unless they are inside the person's own folders.
- **`accounts/fence.py`** (a Python audit hook) refuses any other file under the storage folders. It is a net for a mistake nobody has found, not the boundary: C libraries and other programs are not seen by it. Cost: one `realpath` per opened file, on servers only.

Checked on a Linux container with the fake model: three people tailoring at once, the server killed halfway and started again; each job finished for its owner, and nobody's words were in another's folders or in the log. Known limits for later stages: custom model addresses are still allowed, a template with a huge loop can keep one processor busy, and a page-fit measurement over 100 s would be cut off behind Cloudflare.

**The wrong-person tests (2027-01-01).** `tests/accounts/` seeds two people with the same
profile ids and tries all 255 API routes as the wrong one: the other person's ids, paths into
their folders, imported profiles that name their files, background work, the laptop link and
MCP. The route list is the app's own, so a new route without a case fails. Nothing crossed
over. What broke was how a refusal looked: an imported profile could name another person's PDF
as its transcript (refused by the file check, but the page failed), and a bad template tag or
a profile name over 80 characters was a 500. Still open: no outside security review has been
done. Do that before anyone but the owner gets an account.

### Accounts, stages 2 to 4: how people come in, and what the owner pays (2027-01-01)

- **Two ports instead of a header.** The public entrance could have been recognised by
  Cloudflare's header or the host name, but both are only what the sender says. The port is a
  fact. The tunnel reaches 8081 and never 8080, and a request with `cf-ray` on 8080 is
  refused in case the tunnel is ever pointed there.
- **No app session behind Cloudflare.** The signed note is checked on every request and is
  the sign-in. A cookie of our own would be a second sign-in to end, steal or forget.
- **"Sign out everywhere" needs a short team session at Cloudflare.** Its application note
  lasts a month, but while the team-wide session is valid Cloudflare makes a new note without
  asking, with a new time on it, and our check by time cannot tell. Hence 15 minutes.
- **Money is held before, settled after.** Each request holds input size plus the most output
  it may ask for, at list price. A request waits while only the person's own unfinished
  holds are in the way; a limit really reached says so. At startup unfinished holds count in
  full: too much is a complaint, too little is a bill.
- **Measured cost:** about 35,200 input and 48,980 output tokens a resume, so about $0.42 with
  gemini-4-hydrogen at the prices of 2027-01-01. The earlier estimate of $0.20 was wrong.
- **VACUUM before the archive.** Deleting the emails left their text in the free pages of
  `applications.db`, and the zip copied it.
- **The work view reads files as the other person** (`acting_as`) and sends bytes, because
  a file response would open the file later, as the admin, and the fence refuses that.
- **A posting's address is the member's data and the admin clicks it**, so only http(s)
  addresses leave `admin_work.py`; `javascript:` would have run as the admin.

## 2027-01-01 — Tune page fit returns at once

- **What:** `POST /api/template/calibrate` starts measuring and returns. `GET` on the same path reports idle, running, done, or error. Install and activate with `calibrate` write the template in the request and measure after it. The SPA polls until the button can show the result or the error.
- **Why:** Cloudflare cuts a request after about 100 seconds; calibration can take minutes. The desktop page still looks busy, then shows the result.
- **State:** One measurement per person, in memory (`infra/per_person.py`). The thread uses `config.carry_person`. The measuring thread holds `template_ops.LOCK` until it finishes. A restart is idle, never running.

**Admin page screens (2027-01-01).** The join notice, Your account card and Admin screens are frontend-only against `admin_schemas.py`. Resume estimates floor the measured 35,000 input / 49,000 output tokens against each granted model's list prices, and say About. The Admin tab is labelled Removed so five tabs fit at 390 px. Archive deletion days use a calendar date, not an ISO stamp.

### 2027-01-01: an imported database could delete a file

A rollback journal (`app.db-journal`) can name a second file, and SQLite deletes that file
when it opens the database. An imported profile, or an account folder read by the backup
scripts as root, could therefore remove any file the process can reach. Two changes:

- `data_transfer._check_database` deletes every journal, WAL and extra database of an
  import before anything is opened, then runs `quick_check`. A failed import removes the new
  profile. An export skips journals.
- The backup and restore scripts no longer open anyone's database on the host.
  `deploy/check_databases.py` does it in a container without network, as uid 1000, on a
  read-only copy. A damaged database is reported by account name; the backup still runs.

`tests/evil_journal.py` builds the real attack, so the tests fail if the order changes.

### 2027-01-01: one app, connected to a server or not

- **The laptop's page keeps talking to the laptop's app**, which passes calls on
  (`web/forward.py`). Opening the server's own page in the window was simpler, but filling, the
  browser, the Workday password and the file buttons only exist on the laptop, and every page
  mixes both. One list of rules (`forward_rules.py`) says which side answers; no rule means this
  computer, so a forgotten route shows old data rather than sending something it should not.
- **The server's copy is the main one and the laptop's is a copy, never the other way round.** Two
  editable copies need merging, and a resume cannot be merged without somebody reading it. So a
  change while the server is away is refused with a reason instead of being kept here.
- **The copy is the profile's content as one zip with a revision**, taken when the revision
  changed. A per-field sync would need every model's rules twice.
- **Which copy to keep is asked before anything is written**, and the other one is saved as an
  ordinary profile. The backup can be opened, compared and copied from like any other, and needed
  no new screen.
- **The laptop's sign-in and the Workday password:** the forwarder builds new headers from a list
  of allowed ones instead of removing known bad ones, and the details rule takes the password out of
  the body before it is passed on and saves it here.
- **A model request counts as the server's work** (`/api/link/ai`): the laptop builds the prompt as
  always and the server adds the key, checks the model and the monthly limit. The laptop never
  learns which key was used.
- **Connecting or disconnecting remounts every provider** (`App.tsx` keys `WorkspaceProvider`), like
  a profile switch does. Coming back after the server was away does not: that would drop what
  somebody is typing. So unsaved edits block the two buttons, and the status bar says when a page
  shows this computer's copy.

### 2027-01-02: three findings of an outside review

- **A connection is one secret, named by the file** (`link/settings.py`). The token and the
  two Cloudflare keys were saved one by one before the address. A save that stopped halfway
  left the new token beside the old address, and the next start sent it there. Now every save
  makes a new secret and the file names it, so writing the file changes both at once. An old
  copy of the file names a secret that is gone, and reads as not connected. When a change of
  server fails and the old connection cannot be put back, the app is connected to neither:
  staying with the new one would take its copy over this one without asking.
- **Room is held while it is used** (`accounts/storage.py`). The count is kept for a minute, so
  imports one after another each saw the same free room. `holding()` adds the bytes before
  they are written and drops the kept count afterwards. A count that began before a change is
  not kept either. An import holds its unpacked size only, since the zip is a temporary file.
  Copying a profile had no check at all.
- **Job search off** now also covers testing a source, reading a list's format or categories,
  and looking up a board. Only "Find" and the nightly run asked before.

## 2027-01-02: what a Semgrep scan led to

Semgrep 1.190 over the whole repository (security, secrets, OWASP, Python, React, Docker,
GitHub Actions, Rust packs). No secret, injection or unsafe file access. Checked by hand and
left: SHA-1 only names things, every SQL string is built from fixed column names, and lxml 6
does not load files named in a document. Two things changed:

- **The mailbox password goes only to the server it was typed for.** It was saved before the
  address, so a save that failed halfway sent the new password to the old server at the next
  check; and a changed server name with an empty password field sent it the saved one. Now
  `mail_sync.replace_password` takes the old account out first, `credentials` reads both as a
  pair, and another server needs the password again (Test too). Same rule as the connection
  to a home server (`link/settings.py`).
- **Release builds use fixed versions.** Actions are pinned to a commit, `@tauri-apps/cli` and
  `pyinstaller` to a version. They run in the job that holds the updater's signing key, so a
  moved tag could have shipped a signed update to everyone. Raise them by hand.

## 2027-01-02: the cloud review of accounts, sign-in and the admin page

Ten findings on that part of the code, all real, all fixed with a test that fails before the
fix. What to keep in mind:

- **A server never chooses the type of a file the laptop opens** (`forward_rules._open_file`).
  It may name the file, but the ending comes from the kind that was asked for. `resume.bat`
  would have been run by Windows.
- **A browser session and its cookie are extended together** (`store.use`,
  `security._renewing`). Only the database was, so people in daily use were signed out after
  30 days.
- **`template_calibration.changing` waits for a preview or a save and refuses only during a
  measurement**, and asks about jobs again once it has the lock.
- **Jobs:** cancelling one that still waits after a restart settles its Apply row, and a
  normal stop takes the attempt back, so only a run that ends the app counts toward
  `MAX_ATTEMPTS`.
- **Daily clean-up:** one bad day, folder or archive does not stop the rest. An archive's list
  entry is deleted last, because `archive.finish` finds leftover folders through it.
- **Money:** when a cost cannot be saved, the amount set aside stays (high, never low) and the
  answer is used.
- Vertex AI with a used-up quota raises `LLMError` again, and an upload to an open path while
  signed out is an ordinary refusal.

### 2027-01-02: the cloud review of the laptop link, LibreOffice and the server scripts

Part 2 of the same review: eight findings, all real, all fixed.

- **A batch left out what the laptop has.** Prepare skips a resume the laptop took when several
  rows are picked, since nobody meant that row by itself. The laptop's own request went through
  the same rule and was then marked as started, so it was lost. `ApplyOperation.replace_taken`
  now says whether the rows were asked for; it is kept with the operation, so a restart carries
  the request on too.
- **Docker on Linux.** The image runs as uid 1000 and Docker makes a missing folder as root.
  `docker-compose.yml` runs `scripts/own_folders.sh` first: it gives root's files to the app's
  user, touches nobody else's, and names `APP_UID`/`APP_GID` when a folder belongs to another
  user. The app itself never runs as root, so `docker compose exec` makes no root files.
- **Sending to LibreOffice** used the five seconds meant for connecting. The service reads one
  document at a time, so a larger one waited in the socket and failed.
- **A click in Admin while a script runs** is answered with "try again", not kept: an update or
  rollback that starts later could undo what the other script just did. The report now has its
  own short lock, since two processes can write it.
- **The mail limit** was only checked between requests. A timer now closes the connection
  (`mail_imap._Limited`), also during the greeting or an answer that never ends.
- **Each sync** asked for the status twice, which checked every waiting run and hashed the whole
  profile. The profile is read only when connecting (`status?content=true`), and the count of
  waiting applications comes from the list the laptop fetches anyway.
- `link/check` looks at the list once, whatever it is asked about, and the order of closing
  statuses is `link.models.CLOSING_RANK` for both sides.

### 2027-01-02: what only GitHub's computers showed

The first CI run with the accounts work failed on tests, not on the app. Windows and Mac there
have neither Word nor LibreOffice, so the setup checklist rightly listed the PDF maker and two
tests counted one item too many. A Mac's temp folder is too long for a Unix socket's path. The
fresh-start browser test did not know the new first question; it is a separate step
(`E2E_FRESH=1 npx playwright test e2e/onboarding.spec.ts`), so run it after any change to
`pages/onboarding/`.
