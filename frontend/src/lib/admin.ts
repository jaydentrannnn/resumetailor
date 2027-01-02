import type { GrantModel, HostTask } from "../api";

/** Format a dollar amount for limits and model prices. */
export function dollars(value: number) {
  return value.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 4,
  });
}

/** Show used spend against the monthly grant, including overspend. */
export function monthlyUsage(used: number, limit: number) {
  return dollars(used) + " of " + dollars(limit);
}

/**
 * Rough monthly resume count a grant can pay for.
 * Uses the measured average of 35,000 input and 49,000 output tokens, and the
 * model's list prices per million tokens.
 */
export function resumeEstimate(limit: number, model: GrantModel) {
  const cost = (35000 * model.input_usd + 49000 * model.output_usd) / 1_000_000;
  if (!cost) return "No charge";
  const count = Math.floor(limit / cost);
  if (!count && limit > 0) return "Less than one resume a month";
  return `About ${count.toLocaleString()} ${count === 1 ? "resume" : "resumes"} a month`;
}

/** True while a backup, update or roll back is still in flight. */
export function hostBusy(task: HostTask | null) {
  return task?.state === "asked" || task?.state === "running";
}

/** Local date and time, or Never when the event has not happened. */
export function when(value: string | null) {
  return value
    ? new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })
    : "Never";
}

/** Calendar date for a stored day or timestamp, without a clock time. */
export function day(value: string) {
  // Date-only strings parse as UTC midnight; noon keeps the calendar day in US time zones.
  const date = value.length <= 10 ? new Date(value + "T12:00:00") : new Date(value);
  return date.toLocaleDateString(undefined, { dateStyle: "medium" });
}

/** Turn a stored status or log action into a short sentence-case label. */
export function plainLabel(value: string) {
  const text = value.replaceAll("_", " ").trim();
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : text;
}
