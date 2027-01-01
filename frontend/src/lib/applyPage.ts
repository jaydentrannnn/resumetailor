import type {
  ApplicationRow,
  ApplyOperation,
  ApplySettings,
  AttentionItem,
  InFlightItem,
  JobStatus,
  WaitingItem,
} from "../api";
import { runProgress } from "./runProgress";
import { canFillAfterReview } from "./applicationRows";
import { runSteps } from "./runSteps";

/** Where the job sources are managed (per profile); opened from Apply settings and Find jobs. */
export const SOURCES_PATH = "/applications/sources";

/** The Apply page's tabs, in the URL as `?tab=`. */
export type ApplyTab = "needs" | "progress" | "done";

export const REVIEW_STATUSES = new Set([
  "awaiting_review",
  "awaiting_otp",
  "submit_unconfirmed",
  "fill_failed",
]);
export const TERMINAL_STATUSES = new Set([
  "submitted",
  "interview",
  "rejected",
  "ghosted",
  "skipped",
]);
/** Statuses where a tailor or fill is in flight, or a submit may have gone through:
 * tailoring again there would race the run or replace files already sent. */
const NO_RETAILOR = new Set(["tailoring", "filling", "submit_unconfirmed"]);

/**
 * Whether a row can have its files tailored again: any row with a tailor run that is
 * not finished (submitted, skipped, ...) and has nothing in flight. Files that are
 * already fine are re-made too — the point is to pick up a better tailoring.
 */
export function canRetailor(row: { job_id: string | null; status: string }): boolean {
  return !!row.job_id && !TERMINAL_STATUSES.has(row.status) && !NO_RETAILOR.has(row.status);
}

/**
 * The selection bar splits rows in two. Tailor again: rows with finished files to
 * replace. Tailor files: rows without them yet, a failed tailor included (a retry, not
 * a redo). A row with a run in flight is in neither.
 */
export function hasTailoredFiles(row: { job_id: string | null; status: string }): boolean {
  return canRetailor(row) && row.status !== "tailor_failed";
}

export function canTailorFiles(row: { job_id: string | null; status: string }): boolean {
  return (
    !TERMINAL_STATUSES.has(row.status) && !NO_RETAILOR.has(row.status) && !hasTailoredFiles(row)
  );
}

const PRE_READY = new Set([
  "discovered",
  "jd_fetched",
  "needs_browser",
  "screened_in",
  "screened_out",
  "tailoring",
  "tailor_failed",
]);

/** The tab named in the URL, else "Needs you" when anything is waiting, else "In progress". */
export function resolveApplyTab(param: string | null, needsYou: number | null): ApplyTab {
  if (param === "needs" || param === "progress" || param === "done") return param;
  return needsYou ? "needs" : "progress";
}

export interface ReviewReason {
  /** Primary text for the "Why it needs you" column. */
  why: string;
  /** Short, specific label for the row's action button (fits the action column). */
  action: string;
  /** Profile field to fill in, when a blank profile fact is the blocker. */
  profilePath?: string;
}

const SIGN_IN = /sign[ -]?in|log[ -]?in|password|account|create an account/i;
const CAPTCHA = /captcha|robot|human verification/i;
const ATS_NAMES: Record<string, string> = {
  workday: "Workday",
  greenhouse: "Greenhouse",
  lever: "Lever",
  ashby: "Ashby",
  icims: "iCIMS",
  smartrecruiters: "SmartRecruiters",
  oracle: "Oracle",
  taleo: "Taleo",
  successfactors: "SuccessFactors",
  jobvite: "Jobvite",
  bamboohr: "BambooHR",
  linkedin: "LinkedIn",
  indeed: "Indeed",
  handshake: "Handshake",
};

/**
 * What a "Needs you" row is waiting on, in the applicant's words, with a specific
 * next step. Built from `review_summary` (server, `store.review_summary`) plus the
 * fill's hand-off details.
 */
export function reviewReason(row: ApplicationRow): ReviewReason {
  const fill = row.fill ?? null;
  const handoff = fill?.handoff_reason ?? "";
  const summary = row.review_summary ?? "";
  if (row.status === "awaiting_otp")
    return {
      why: row.otp_prompt || "Enter the code the site emailed you",
      action: "Enter code",
    };
  if (row.status === "submit_unconfirmed")
    return { why: "Check whether the application went through", action: "Confirm" };
  if (CAPTCHA.test(handoff)) return { why: "Solve the CAPTCHA in the tab", action: "CAPTCHA" };
  if (summary === "Sign-in needed" || SIGN_IN.test(handoff)) {
    const site = ATS_NAMES[row.ats] ?? "the job site";
    return { why: `Sign in to ${site}`, action: "Sign in" };
  }
  const blankProfile = (fill?.missing_profile ?? []).filter((field) => !field.answered);
  if (blankProfile.length > 0)
    return {
      why:
        blankProfile.length === 1
          ? `Add "${blankProfile[0].field_label}" to your profile`
          : `Add ${blankProfile.length} answers to your profile`,
      action: "Profile",
      profilePath: blankProfile[0].path,
    };
  if (row.status === "fill_failed")
    return { why: row.error || fill?.error || "The fill stopped with an error", action: "Details" };
  if (summary === "Ready to submit")
    return { why: "Final check before submitting", action: "Final check" };
  if (summary && summary !== "Check the form" && summary !== "Fill failed") {
    const more = summary.match(/^(.*) \+(\d+)$/);
    const count = more ? Number(more[2]) + 1 : 1;
    return {
      why:
        count === 1
          ? `Answer "${summary}"`
          : `${count} questions left blank, starting with "${more![1]}"`,
      action: count === 1 ? "Answer" : `Answer ${count}`,
    };
  }
  return { why: "Check the form before it is submitted", action: "Review" };
}

const RESUME_BLOCKS = new Set(["resume_quality_unverified", "missing_resume"]);

/**
 * The attention label for a ready row the server will not fill (`canFillAfterReview`
 * false), from its `preparation_reasons`: the resume ("Check resume") or any other file
 * problem. Null when the row can be filled.
 */
export function readyBlockLabel(
  row: Pick<ApplicationRow, "status" | "preparation_eligible" | "preparation_reasons">,
): string | null {
  if (row.status !== "ready" || canFillAfterReview(row)) return null;
  const reasons = row.preparation_reasons ?? [];
  if (reasons.some((reason) => RESUME_BLOCKS.has(reason))) return "Check resume";
  return "Check files";
}

/** Why some selected rows can't be filled, e.g. "2 selected can't be filled yet: not tailored". */
export function fillBlockers(rows: ApplicationRow[]): string | null {
  const reasons = new Map<string, number>();
  const add = (reason: string) => reasons.set(reason, (reasons.get(reason) ?? 0) + 1);
  for (const row of rows) {
    if (row.status === "ready" && canFillAfterReview(row)) continue;
    if (TERMINAL_STATUSES.has(row.status)) add("already finished");
    else if (row.status === "ready") add("files are out of date");
    else if (row.status === "filling") add("being filled now");
    else if (PRE_READY.has(row.status)) add("not tailored");
    else add("waiting on you");
  }
  const blocked = [...reasons.values()].reduce((a, b) => a + b, 0);
  if (blocked === 0) return null;
  const detail = [...reasons.entries()]
    .map(([reason, n]) => (reasons.size > 1 ? `${n} ${reason}` : reason))
    .join(", ");
  return `${blocked} selected can't be filled yet: ${detail}`;
}

/** The submission-cap field's meaning; 0 must never read as "unlimited". */
export function autoSubmitCapLabel(cap: number): string {
  if (!cap || cap <= 0) return "No auto-submits";
  return `At most ${cap} per Fill`;
}

/** Which posting-age segment a day count selects; anything but 1 or 7 is a custom window. */
export function ageChoice(days: number): "1" | "7" | "custom" {
  if (days === 1) return "1";
  if (days === 7) return "7";
  return "custom";
}

const ACTION_VERB: Record<string, string> = {
  find: "Finding jobs",
  prepare: "Tailoring",
  fill: "Filling",
  inspect: "Checking",
  correct: "Correcting",
};

const CONTROL_STAGES = new Set(["pause_requested", "paused_by_user", "resumed"]);

/**
 * Pause or Cancel pressed and not in effect yet. Read from the whole event list, not the
 * newest event: progress from the item still running would otherwise hide it at once.
 */
export function pendingControl(op: ApplyOperation): { pausing: boolean; cancelling: boolean } {
  const active = ["queued", "running", "paused"].includes(op.state);
  const control = op.events.findLast((event) => CONTROL_STAGES.has(event.stage ?? ""));
  return {
    pausing: op.state === "running" && control?.stage === "pause_requested",
    cancelling: active && op.events.some((event) => event.stage === "cancel_requested"),
  };
}

/** "Tailoring 3 of 12 · Acme" for the operation banner. */
export function operationHeadline(op: ApplyOperation): string {
  if (op.stage === "home_server") return op.message;
  const verb = ACTION_VERB[op.action] ?? op.action;
  const waiting = op.waiting?.length ?? 0;
  if (op.state === "running" && waiting > 0 && !op.in_flight?.length)
    return `${verb} · ${waiting} waiting on your answers`;
  if ((op.in_flight?.length ?? 0) > 1) {
    return `${op.action === "prepare" ? "Preparing" : "Filling"} ${op.in_flight!.length} at once`;
  }
  if (op.state === "paused") return `Paused · ${verb.toLowerCase()}`;
  if (!["queued", "running"].includes(op.state)) {
    const done = op.state.replaceAll("_", " ");
    return `${verb} ${done}`;
  }
  if (op.action === "find") return verb;
  const position = op.total > 0 ? ` ${Math.min(op.processed + 1, op.total)} of ${op.total}` : "";
  const label = op.current_label ? ` · ${op.current_label}` : "";
  return `${verb}${position}${label}`;
}

/** Remaining time from the average per-item time so far; null until one item is done. */
/**
 * Time left, from the average time per item so far. ``done`` counts the item in flight
 * by its fraction (`itemProgress`), so the estimate appears during the first item.
 */
export function operationEtaSeconds(
  op: ApplyOperation,
  nowMs: number,
  done: number = op.processed,
): number | null {
  if (op.action === "find") return null;
  if (!["running"].includes(op.state) || op.total <= 0 || done <= 0.05) return null;
  const started = Date.parse(op.started_at);
  if (!Number.isFinite(started)) return null;
  const perItem = (nowMs - started) / 1000 / done;
  return Math.max(0, Math.round(perItem * (op.total - done)));
}

/** Sources and postings each account for half the Find jobs bar, not half its time. */
export function findProgress(op: ApplyOperation): { fraction: number; detail: string } | null {
  if (op.action !== "find") return null;
  const progress = op.find_progress;
  const completed = ["completed", "completed_with_issues"].includes(op.state);
  if (!progress) return completed ? { fraction: 1, detail: "Search finished" } : null;
  const ratio = progress.total > 0 ? progress.processed / progress.total : 1;
  const fraction =
    (progress.phase === "processing" ? 0.5 : 0) + 0.5 * Math.max(0, Math.min(1, ratio));
  return {
    fraction: completed ? 1 : Math.min(0.99, fraction),
    detail: `${progress.phase === "discovering" ? "Fetching sources" : "Processing postings"}: ${progress.processed} of ${progress.total}${progress.current ? ` · ${progress.current}` : ""}`,
  };
}

/** Pages a Workday fill typically walks; only an estimate (tenants differ). */
const TYPICAL_FILL_PAGES = 9;

export type ItemProgress = {
  /** 0 to just under 1: how far the item in flight is. */
  fraction: number;
  /** "Tailoring, step 4 of 6 (Rewriting bullets)" / "Filling, page 3 (estimate)". */
  detail: string;
  /** The fraction is a guess (a fill's page count is unknown in advance). */
  estimate: boolean;
};

/**
 * Progress inside the application being worked on. Prepare reads the tailor job's own
 * stage events (the Tailor page's six steps); Fill has no known length, so it counts
 * form pages against a typical nine, or elapsed time against the item's deadline,
 * and says it is an estimate. Null when nothing is known.
 */
export function itemProgress(
  op: ApplyOperation,
  job: JobStatus | null,
  nowMs: number,
  inFlight?: InFlightItem,
): ItemProgress | null {
  if (
    !["running", "paused"].includes(op.state) ||
    !(inFlight?.application_id || op.current_application_id)
  )
    return null;
  if (op.action === "prepare") {
    const jobId = inFlight?.job_id ?? op.current_job_id;
    if (!job || !jobId || job.job_id !== jobId) return null;
    const bar = runProgress(job.events, job.status, true);
    const steps = runSteps(job.events, job.status, false);
    const step = Math.min(steps.current, steps.steps.length - 1);
    return {
      fraction: Math.min(0.99, Math.max(0, bar.value)),
      detail: `Tailoring, step ${step + 1} of ${steps.steps.length} (${steps.steps[step].label})`,
      estimate: false,
    };
  }
  if (op.action === "fill") {
    const step = inFlight?.step ?? op.current_step;
    if (step > 0) {
      return {
        fraction: Math.min(step / TYPICAL_FILL_PAGES, 0.9),
        detail: `Filling, page ${step} (estimate)`,
        estimate: true,
      };
    }
    const started = Date.parse(inFlight?.started_at ?? op.application_started_at ?? "");
    const deadline = Date.parse(inFlight?.deadline_at ?? op.application_deadline_at ?? "");
    if (!Number.isFinite(started) || !Number.isFinite(deadline) || deadline <= started) return null;
    return {
      fraction: Math.min(0.9, Math.max(0, (nowMs - started) / (deadline - started))),
      detail: "Filling (estimate)",
      estimate: true,
    };
  }
  return null;
}

/** "about 4 min" / "under a minute". */
export function formatEta(seconds: number): string {
  if (seconds < 60) return "under a minute";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `about ${minutes} min`;
  const hours = Math.floor(minutes / 60);
  return `about ${hours} h ${minutes % 60} min`;
}

type AutoSubmitCaps = Pick<
  ApplySettings,
  | "auto_submit_enabled"
  | "auto_submit_max_per_run"
  | "auto_submit_max_per_day"
  | "auto_submit_max_per_company_per_day"
>;

/**
 * The three auto-submit caps as one sentence. The per-run cap applies to each Fill (the
 * nightly run never submits); the 24-hour caps to every automatic submit.
 */
export function autoSubmitSummary(caps: AutoSubmitCaps): string {
  if (!caps.auto_submit_enabled) return "Auto-submit is off: every application waits for you.";
  if (caps.auto_submit_max_per_day <= 0 || caps.auto_submit_max_per_company_per_day <= 0)
    return "A limit is 0, so nothing is submitted automatically.";
  const perFill =
    caps.auto_submit_max_per_run > 0
      ? `Each Fill: up to ${caps.auto_submit_max_per_run}`
      : "Each Fill: none";
  return `${perFill} · no more than ${caps.auto_submit_max_per_day} a day · no more than ${caps.auto_submit_max_per_company_per_day} per company.`;
}

/** "2:00 AM" for a stored "02:00" (the viewer's locale); the raw value if unparseable. */
export function scheduleTimeLabel(value: string): string {
  const match = /^(\d{1,2}):(\d{2})$/.exec(value.trim());
  if (!match) return value;
  const date = new Date(2000, 0, 1, Number(match[1]), Number(match[2]));
  return date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}

/** The Apply page header's nightly-run chip text. */
export function nightlyRunLabel(
  settings: Pick<ApplySettings, "enabled" | "schedule_time">,
): string {
  return settings.enabled
    ? `Nightly run: on · ${scheduleTimeLabel(settings.schedule_time)}`
    : "Nightly run: off";
}

/** "Needs attention (3) · 1 error · 1 need review": the caption above the list. */
export function attentionSummary(items: AttentionItem[]): string {
  const counts = items.reduce(
    (result, item) => {
      result[item.kind] = (result[item.kind] ?? 0) + 1;
      return result;
    },
    {} as Partial<Record<AttentionItem["kind"], number>>,
  );
  const breakdown = (["failed", "needs_input", "ready_for_review", "blocked"] as const)
    .filter((kind) => counts[kind])
    .map(
      (kind) =>
        `${counts[kind]} ${kind === "failed" ? (counts[kind] === 1 ? "error" : "errors") : kind === "needs_input" ? "need review" : kind === "ready_for_review" ? "ready for final check" : "blocked"}`,
    )
    .join(" · ");
  return `Needs attention (${items.length})${breakdown ? ` · ${breakdown}` : ""}`;
}

export const ACTIVE_OPERATION_STATES = new Set(["queued", "running", "paused"]);

/** The rows the running Apply tasks still own: pending, in flight or waiting to come
 * back. Another task cannot take them; one a task has finished is free at once. */
export function heldIds(operations: ApplyOperation[]): Set<string> {
  return new Set(
    operations
      .filter((op) => ACTIVE_OPERATION_STATES.has(op.state))
      .flatMap((op) => op.held_ids ?? []),
  );
}

export function isHeld(row: { source_job_id: string }, held: Set<string>): boolean {
  return held.has(row.source_job_id);
}

/** Find jobs and the nightly run still run alone; anything else may start beside a
 * running Prepare or Fill. */
export function exclusiveTaskRunning(operations: ApplyOperation[], dailyRunning: boolean): boolean {
  return (
    dailyRunning ||
    operations.some((op) => op.action === "find" && ACTIVE_OPERATION_STATES.has(op.state))
  );
}

/** "Comes back in 2:31 ...", or "Answered — ..." once every question it left is answered. */
export function waitingLine(item: WaitingItem, nowMs: number): string {
  if (item.answered) return "Answered — continuing once you stop typing";
  const left = Math.max(0, Math.round((Date.parse(item.due_at) - nowMs) / 1000));
  if (!Number.isFinite(left) || left === 0) return "Coming back now";
  const minutes = Math.floor(left / 60);
  const seconds = String(left % 60).padStart(2, "0");
  return `Comes back in ${minutes}:${seconds}, or as soon as you've answered`;
}

/** Why a row's Prepare/Fill action is off while it belongs to a running task, or "". */
export function heldNote(
  row: { source_job_id: string },
  held: Set<string>,
  waiting: Set<string>,
): string {
  if (waiting.has(row.source_job_id))
    return "The running Fill comes back to this by itself; use Retry now on its banner";
  if (held.has(row.source_job_id)) return "A running Apply task has this application";
  return "";
}

/** Shown on workflow actions while Find jobs or the nightly run has Apply to itself. */
export const EXCLUSIVE_NOTE = "Available when Find jobs or the nightly run finishes";

/** Applications waiting to come back in the running Fill tasks. */
export function waitingIds(operations: ApplyOperation[]): Set<string> {
  return new Set(
    operations
      .filter((op) => ACTIVE_OPERATION_STATES.has(op.state))
      .flatMap((op) => (op.waiting ?? []).map((item) => item.application_id)),
  );
}
