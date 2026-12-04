import { useEffect, useRef, useState } from "react";
import {
  type ActionItem,
  type StoredMail,
  getActionItems,
  getStoredMail,
  markActionDone,
  reopenAction,
} from "../api";
import {
  actionKindLabel,
  actionTone,
  actionWho,
  dueLabel,
  newActionNotifications,
} from "../lib/actionItems";
import { startAdaptivePoll } from "../lib/adaptivePoll";
import { notifyIfAllowed } from "../lib/applyNotify";
import { describe } from "../lib/errors";
import { useToast } from "../lib/toast";
import { Modal } from "./Modal";
import { Button, StatusChip } from "./ui";

/**
 * Assessments and interview invites read from job email, each with its due date, at the
 * top of Apply and the Tracker. Hidden when there is nothing to do. A new item raises a
 * desktop notification when the student turned them on (Apply settings).
 */
export function ActionNeeded() {
  const [items, setItems] = useState<ActionItem[]>([]);
  const [open, setOpen] = useState<StoredMail | null>(null);
  const seen = useRef<string[] | null>(null);
  const toast = useToast();

  useEffect(() => {
    const poll = startAdaptivePoll(async () => {
      try {
        const next = (await getActionItems()).items;
        for (const message of newActionNotifications(seen.current, next)) notifyIfAllowed(message);
        seen.current = next.map((item) => item.id);
        setItems(next);
      } catch {
        /* the strip is a helper: a failed poll keeps what it showed */
      }
      return false;
    });
    return poll.stop;
  }, []);

  if (items.length === 0) return null;

  const done = async (item: ActionItem) => {
    try {
      setItems((await markActionDone(item.id)).items);
      toast.success(`${actionKindLabel(item)} marked done`, undefined, {
        label: "Undo",
        onClick: () => void reopenAction(item.id).then((r) => setItems(r.items)),
      });
    } catch (error) {
      toast.error("Could not mark it done", describe(error).detail);
    }
  };
  const read = async (item: ActionItem) => {
    try {
      setOpen(await getStoredMail(item.mail_ids[item.mail_ids.length - 1]));
    } catch (error) {
      toast.error("Could not open the email", describe(error).detail);
    }
  };

  return (
    <section aria-label="Action needed" className="rounded-sm border border-line bg-panel p-3">
      <h2 className="mb-2 text-xs font-semibold text-ink-2">
        Action needed <span className="font-mono font-normal text-ink-muted">{items.length}</span>
      </h2>
      <ul className="space-y-1.5">
        {items.map((item) => (
          <li key={item.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
            <StatusChip tone={actionTone(item)}>{dueLabel(item)}</StatusChip>
            <span className="min-w-0 flex-1 truncate">
              <span className="font-medium text-ink">
                {actionKindLabel(item)} · {actionWho(item)}
              </span>
              <span className="text-ink-muted">
                {item.role ? ` · ${item.role}` : ""} · {item.subject || "(no subject)"}
              </span>
            </span>
            <Button size="sm" variant="plain" onClick={() => void read(item)}>
              Open email
            </Button>
            <Button size="sm" variant="secondary" onClick={() => void done(item)}>
              Done
            </Button>
          </li>
        ))}
      </ul>
      {open && (
        <Modal title={open.subject || "(no subject)"} onClose={() => setOpen(null)} size="lg">
          <p className="mb-3 text-xs text-ink-muted">
            {open.sender} · {open.received_on}
          </p>
          <p className="whitespace-pre-wrap text-sm text-ink">{open.body}</p>
          <p className="mt-3 text-xs text-ink-muted">
            The link to take the step is in the original email in your mailbox.
          </p>
        </Modal>
      )}
    </section>
  );
}
