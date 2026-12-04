---
name: apply-from-queue
description: Fallback for ResumeTailor postings stuck in needs_browser. Opens the posting URL, extracts the job description, runs tailor_application, then send_to_apply so the row is ready to Fill. Never fills or submits ATS forms — the app's own filler does that, and the student submits.
---

# Apply from queue (needs_browser only)

Use when ResumeTailor's Applications tab shows postings with status `needs_browser`
(HTTP + CDP could not extract enough JD text).

## Prerequisites

- uvicorn / `docker compose` is running
- The `resume-tailor` MCP server is connected
- Chrome MCP / DevTools available for opening pages

## Steps

1. `list_applications(status="needs_browser")`
2. For each row:
   - Open `posting_url` in the browser
   - Copy the visible job description text
   - Call `tailor_application(jd_text=..., posting_url=..., company=..., role=...)`
   - When the run succeeds, call `send_to_apply(job_id, posting_url)`: it links the run to
     the tracked row (or adds one) and marks it ready to Fill
3. Do **not** fill form fields or click Submit. Tell the student to open Apply and run
   **Fill**, then review the form and submit it themselves.

## Out of scope

- Workday account login
- Auto-submit
- Editing `applicant_profile.json`
