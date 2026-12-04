import type { ActionItem } from "../api";
import type { Tone } from "./tone";

/** "Assessment" / "Interview invite". */
export function actionKindLabel(item: ActionItem): string {
  return item.kind === "assessment" ? "Assessment" : "Interview invite";
}

/** The due line: "Due today", "Due in 2 days (guess)", "Overdue by 3 days", "Expired". */
export function dueLabel(item: ActionItem): string {
  if (item.state === "expired") return "Expired: ask to have it reopened";
  if (item.state === "done") return "Done";
  const guess = item.due_stated ? "" : " (no deadline stated)";
  const n = Math.abs(item.days_left);
  const days = `${n} day${n === 1 ? "" : "s"}`;
  if (item.state === "overdue") return `Overdue by ${days}`;
  if (item.days_left === 0) return `Due today${guess}`;
  if (item.days_left === 1) return `Due tomorrow${guess}`;
  return `Due in ${days}${guess}`;
}

/** Chip tone: due within a day or overdue needs attention now; expired is muted. */
export function actionTone(item: ActionItem): Tone {
  if (item.state === "expired" || item.state === "done") return "muted";
  if (item.state === "overdue" || item.days_left <= 1) return "attention";
  return "ready";
}

/** Who it is from: the company, else the sender's domain. */
export function actionWho(item: ActionItem): string {
  return item.company || item.from_domain || "An employer";
}

/**
 * Notifications for items that were not there on the last poll. The first poll
 * (`prev` null) never notifies: opening the page is not news.
 */
export function newActionNotifications(prev: string[] | null, items: ActionItem[]): string[] {
  if (!prev) return [];
  const seen = new Set(prev);
  return items
    .filter((item) => !seen.has(item.id) && (item.state === "open" || item.state === "overdue"))
    .map(
      (item) => `${actionKindLabel(item)} from ${actionWho(item)}: ${dueLabel(item).toLowerCase()}`,
    );
}
