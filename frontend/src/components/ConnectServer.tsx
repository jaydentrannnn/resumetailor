import { useState } from "react";
import { connectHomeServer, type HeldContent, type HomeServer, type Side } from "../api";
import { emitAppEvent } from "../lib/appEvents";
import { describe } from "../lib/errors";
import { UNSAVED_EDITS, useUnsavedEdits } from "../lib/useUnsavedEdits";
import { JoinNoticeText } from "./JoinNoticeText";
import { Button } from "./ui";

/**
 * Connects this app to a server: the code, then the server's notice when it was not
 * accepted yet, then which copy to keep when both sides hold a resume. Nothing changes
 * before the last answer. The whole app reloads once it is connected, after `onConnected`.
 */
export function ConnectServer({ onConnected }: { onConnected?: () => Promise<void> }) {
  const unsaved = useUnsavedEdits();
  const [code, setCode] = useState("");
  const [asked, setAsked] = useState<HomeServer>();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  async function connect(action: string, answer?: { keep?: Side; accept_notice?: boolean }) {
    setBusy(action);
    setError("");
    try {
      const next = await connectHomeServer(code.trim(), answer);
      if (next.linked) {
        await onConnected?.();
        emitAppEvent("rt:home-server-changed");
      }
      setAsked(next.linked ? undefined : next);
    } catch (err) {
      setError(describe(err).detail);
    } finally {
      setBusy("");
    }
  }

  const cancel = (
    <Button variant="ghost" disabled={!!busy} onClick={() => setAsked(undefined)}>
      Cancel
    </Button>
  );
  return (
    <div className="w-full space-y-3">
      {asked?.choice ? (
        <div className="space-y-3">
          <p className="text-sm font-semibold">Both have a resume. Which one do you keep?</p>
          <div className="grid gap-3 sm:grid-cols-2">
            <Copy
              title="This computer"
              held={asked.choice.here}
              busy={busy}
              side="here"
              onKeep={(keep) => void connect(keep, { keep })}
            />
            <Copy
              title="The server"
              held={asked.choice.server}
              busy={busy}
              side="server"
              onKeep={(keep) => void connect(keep, { keep })}
            />
          </div>
          <p className="text-xs text-ink-muted">
            The other one is saved as its own profile, so you can open it later.
          </p>
          {cancel}
        </div>
      ) : asked?.notice_needed ? (
        <div className="max-w-xl space-y-4">
          <p className="text-sm font-semibold">Before you join</p>
          <JoinNoticeText />
          <div className="flex gap-2">
            <Button
              loading={busy === "notice"}
              disabled={!!busy}
              onClick={() => void connect("notice", { accept_notice: true })}
            >
              Accept and connect
            </Button>
            {cancel}
          </div>
        </div>
      ) : (
        <form
          className="flex w-full flex-wrap gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            void connect("connect");
          }}
        >
          <input
            type="password"
            aria-label="Connection code"
            className="field min-w-0 flex-1"
            placeholder="Paste your connection code"
            autoComplete="off"
            value={code}
            disabled={!!busy || unsaved}
            onChange={(event) => setCode(event.target.value)}
          />
          <Button
            type="submit"
            disabled={!!busy || unsaved || !code.trim()}
            loading={busy === "connect"}
          >
            Connect
          </Button>
        </form>
      )}
      {unsaved && <p className="text-sm text-ink-2">{UNSAVED_EDITS}</p>}
      {error && (
        <p role="alert" className="text-sm text-danger">
          {error}
        </p>
      )}
    </div>
  );
}

function Copy({
  title,
  held,
  side,
  busy,
  onKeep,
}: {
  title: string;
  held: HeldContent;
  side: Side;
  busy: string;
  onKeep: (side: Side) => void;
}) {
  const facts = [
    held.name,
    `${held.entries} ${held.entries === 1 ? "entry" : "entries"}`,
    held.template ? "with a template" : "no template",
  ].filter(Boolean);
  return (
    <div className="space-y-3 rounded-md border border-line p-4 text-sm">
      <div>
        <p className="font-semibold">{title}</p>
        <p className="text-ink-2">{facts.join(" · ")}</p>
        {held.changed_at && (
          <p className="text-xs text-ink-muted">
            Changed {new Date(held.changed_at).toLocaleString()}
          </p>
        )}
      </div>
      <Button disabled={!!busy} loading={busy === side} onClick={() => onKeep(side)}>
        {side === "here" ? "Keep this computer’s" : "Keep the server’s"}
      </Button>
    </div>
  );
}
