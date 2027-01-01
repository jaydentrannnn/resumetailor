import {
  acknowledgeApplicationResume,
  getApplication,
  type ApplicationRow,
  type ApplySettings,
  type startApplyOperation,
} from "../api";
import {
  canContinueFill,
  canFillAfterReview,
  canReopenFill,
  isTabClosed,
  retryShortLabel,
  type OpenTabs,
} from "./applicationRows";
import { REVIEW_STATUSES, TERMINAL_STATUSES, canTailorFiles, readyBlockLabel } from "./applyPage";
import { applicationStatusLabel } from "./applicationStatus";
import type { ToastApi } from "./toast";

/**
 * What can be done to an application row, shared by the Apply table, its selection bar
 * and the application's detail header, so the three always offer the same next step.
 * "prepare" is a found posting with no tailored files yet: Simple view has no selection
 * bar, so the row's own button is the only way from Find jobs to Fill there.
 */
export type NextAction = "continue" | "reopen" | "review" | "prepare" | "fill" | "retry" | "view";

/** The server's hand-off follows the run, so a fresh Prepare is offered again. */
export function laptopStep(row: ApplicationRow): string | null {
  if (row.link?.taken_at && row.link.run_id === row.job_id) {
    return row.link.other_status
      ? `On your laptop · ${applicationStatusLabel(row.link.other_status)}`
      : "On your laptop";
  }
  return row.status === "ready" && !readyBlockLabel(row) ? "Fill it in your laptop app" : null;
}

/** The short Retry label when retrying is the row's next step, else null. */
export function retryAction(row: ApplicationRow, archived = !!row.archived_at): string | null {
  return !archived &&
    !TERMINAL_STATUSES.has(row.status) &&
    !REVIEW_STATUSES.has(row.status) &&
    row.retry_kind
    ? retryShortLabel(row.retry_kind, row.status)
    : null;
}

/** The row's next step. A ready row the server won't fill ("Check resume") is a Review. */
export function nextAction(
  row: ApplicationRow,
  openTabs: OpenTabs,
  archived = !!row.archived_at,
  server = false,
): NextAction {
  if (server && (laptopStep(row) || REVIEW_STATUSES.has(row.status))) return "view";
  if (archived || TERMINAL_STATUSES.has(row.status)) return "view";
  if (REVIEW_STATUSES.has(row.status)) {
    if (canContinueFill(row, openTabs)) return "continue";
    return isTabClosed(row, openTabs) && canReopenFill(row) ? "reopen" : "review";
  }
  if (row.status === "ready" && canFillAfterReview(row)) return "fill";
  if (readyBlockLabel(row)) return "review";
  if (retryAction(row, archived)) return "retry";
  return canTailorFiles(row) ? "prepare" : "view";
}

/** Mark submitted and Skip apply to every unfinished row, a filling one included: the
 * server stops the task working on it first (audit #2). */
export function canMark(row: ApplicationRow): boolean {
  return !row.archived_at && !TERMINAL_STATUSES.has(row.status);
}

/** The checked rows a bulk Mark submitted or Skip acts on: unfinished rows no running
 * task holds (one row at a time, from its menu, can still take over a held row). */
export function bulkMarkable(rows: ApplicationRow[], held: Set<string>): ApplicationRow[] {
  return rows.filter((row) => canMark(row) && !held.has(row.source_job_id));
}

/** The checked rows a bulk Archive or Restore acts on: those no running task holds (the
 * server edits only idle rows, `operations.rows_idle`); tasks on others go on. */
export function bulkMovable(rows: ApplicationRow[], held: Set<string>): ApplicationRow[] {
  return rows.filter((row) => !held.has(row.source_job_id));
}

type Confirm = (options: {
  title: string;
  message: string;
  confirmLabel?: string;
}) => Promise<boolean>;

/**
 * Before a Fill: false (with a toast) when a flagged resume could not be verified, or when
 * its warnings were shown and not accepted; accepted warnings are acknowledged.
 */
export async function resumeWarningsAccepted(
  ids: string[],
  confirm: Confirm,
  toast: ToastApi,
): Promise<boolean> {
  const current = await Promise.all(ids.map((id) => getApplication(id)));
  const flagged = current.filter((item) => item.application.resume_review?.required);
  if (flagged.some((item) => !item.application.resume_review?.quality.verified)) {
    toast.error(
      "Prepare these resumes again",
      "Resume quality could not be verified. Open the application details to review.",
    );
    return false;
  }
  if (!flagged.length) return true;
  const accepted = await confirm({
    title: "Review resume warnings before Fill",
    message: flagged
      .map(
        ({ application: app }) =>
          `${app.company} — ${app.role}:\n${app.resume_review!.warnings.join("\n")}`,
      )
      .join("\n\n"),
    confirmLabel: "Use these resumes anyway",
  });
  if (!accepted) return false;
  await Promise.all(
    flagged.map(({ application: app }) =>
      acknowledgeApplicationResume(app.source_job_id, app.resume_review!.revision),
    ),
  );
  return true;
}

/** The start request for Prepare or Fill on `ids`, with the saved Fill settings. */
export function operationRequest(
  apply: ApplySettings,
  action: "find" | "prepare" | "fill",
  ids: string[],
  mode: "initial" | "continue" | "reopen" = "initial",
  force = false,
): Parameters<typeof startApplyOperation>[0] {
  return {
    action,
    application_ids: ids,
    fill_mode: mode,
    force_prepare: force,
    auto_submit: action === "fill" && apply.auto_submit_enabled,
    blocker_mode: "continue",
    model_provider: apply.model_provider,
    model_name: apply.model_name || "default",
    model_selection: apply.model_selection,
  };
}
