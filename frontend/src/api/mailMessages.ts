import { request } from "./core";
import type { MailSignal } from "./mailUpdates";

/** A job email kept on this computer (`apply/funnel/mail_store.StoredMail`). */
export type StoredMail = {
  id: string;
  message_id: string;
  received_on: string | null;
  sender: string;
  from_domain: string;
  subject: string;
  /** Guarded plain text; a search result carries a short preview only. */
  body: string;
  signal: MailSignal | null;
  app_id: string | null;
  company: string;
  role: string;
  saved_at: string;
};

/** An assessment or interview invite waiting on the student (`mail_actions.ActionItem`). */
export type ActionItem = {
  id: string;
  kind: "assessment" | "interview";
  state: "open" | "overdue" | "expired" | "done";
  company: string;
  role: string;
  app_id: string | null;
  subject: string;
  from_domain: string;
  received_on: string;
  due_on: string;
  /** True when an email stated the deadline; false when it is the default guess. */
  due_stated: boolean;
  days_left: number;
  mail_ids: string[];
};

/** Assessments and interview invites waiting on the student, soonest due first. */
export function getActionItems(): Promise<{ items: ActionItem[] }> {
  return request("/api/mail/action-items");
}

const itemPath = (id: string, action: string) =>
  `/api/mail/action-items/${encodeURIComponent(id)}/${action}`;

/** Mark an action item done (the step was taken); returns the open items. */
export function markActionDone(id: string): Promise<{ items: ActionItem[] }> {
  return request(itemPath(id, "done"), { method: "POST" });
}

/** Take back a done mark; returns the open items. */
export function reopenAction(id: string): Promise<{ items: ActionItem[] }> {
  return request(itemPath(id, "reopen"), { method: "POST" });
}

/** One stored job email with its full guarded text. */
export function getStoredMail(id: string): Promise<StoredMail> {
  return request(`/api/mail/messages/${encodeURIComponent(id)}`);
}
