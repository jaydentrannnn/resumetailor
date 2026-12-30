import { useState } from "react";
import { Button, SettingRow } from "../../components/ui";

const lines = (text: string) =>
  text
    .split(/[\s,;]+/)
    .map((entry) => entry.trim())
    .filter(Boolean);

/** Domains and addresses whose mail is never read, saved or shown to an AI agent. */
export function BlockedSenders({
  senders,
  disabled,
  onSave,
}: {
  senders: string[];
  disabled: boolean;
  onSave: (next: string[]) => Promise<void>;
}) {
  const saved = senders.join("\n");
  const [text, setText] = useState(saved);
  const [busy, setBusy] = useState(false);
  const changed = lines(text).join("\n") !== saved;

  async function save() {
    setBusy(true);
    try {
      await onSave(lines(text));
    } finally {
      setBusy(false);
    }
  }

  return (
    <SettingRow
      label="Hide mail from"
      description="One domain or address per line, for example your bank. The app and your AI agent skip this mail, and copies the app saved are deleted. Mail from a company's careers team still gets through."
    >
      <textarea
        aria-label="Hide mail from"
        className="field min-h-24 min-w-0 flex-1"
        spellCheck={false}
        disabled={disabled}
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <Button onClick={() => void save()} disabled={disabled || !changed} loading={busy}>
        Save list
      </Button>
    </SettingRow>
  );
}
