import type { GrantModel, HostTask } from "../api";

export function dollars(value: number) {
  return value.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 4,
  });
}

export function monthlyUsage(used: number, limit: number) {
  return dollars(used) + " of " + dollars(limit);
}

/** Measured average token counts. The grant lists prices per million tokens. */
export function resumeEstimate(limit: number, model: GrantModel) {
  const cost = (35000 * model.input_usd + 49000 * model.output_usd) / 1_000_000;
  if (!cost) return "No charge";
  const count = Math.floor(limit / cost);
  if (!count && limit > 0) return "Less than one resume a month";
  return `About ${count.toLocaleString()} ${count === 1 ? "resume" : "resumes"} a month`;
}

export function hostBusy(task: HostTask | null) {
  return task?.state === "asked" || task?.state === "running";
}

export function when(value: string | null) {
  return value
    ? new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })
    : "Never";
}
