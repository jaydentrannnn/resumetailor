import { useState } from "react";
import { changeSharedKey, getSharedKeys, type KeyValue } from "../../api";
import { Button, Field, Modal, SettingRow, StatusChip, Tile } from "../../components/ui";
import { useConfirm } from "../../state/confirmState";
import { Pending } from "./ReadList";
import { useAction, useAdminData } from "./useAdmin";

export function SharedKeys() {
  const keys = useAdminData(getSharedKeys);
  if (!keys.data) return <Pending {...keys} />;
  return (
    <Tile title="My keys" description="Choose who can use these keys under People.">
      <div>
        {keys.data.map((key) => (
          <KeyRow
            key={key.provider}
            {...key}
            shared
            save={async (value) => keys.setData(await changeSharedKey(key.provider, value))}
          />
        ))}
      </div>
    </Tile>
  );
}

export function KeyRow({
  label,
  set,
  shared,
  save,
}: {
  label: string;
  set: boolean;
  shared?: boolean;
  save: (value: KeyValue | null) => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState("");
  const { busy, run } = useAction();
  const { confirm } = useConfirm();
  function close() {
    setValue("");
    setEditing(false);
  }
  async function remove() {
    if (
      await confirm({
        title: `Remove the ${label} key?`,
        message: shared
          ? "Everyone using this key will lose access to its models until you add another key."
          : "This key will stop working here. You’ll need to enter it again to use it.",
        tone: "danger",
        confirmLabel: "Remove key",
      })
    )
      await run(() => save(null), "Key removed");
  }
  return (
    <SettingRow layout="action" label={label}>
      <StatusChip tone={set ? "done" : "muted"}>{set ? "Set" : "Not set"}</StatusChip>
      <Button
        variant="plain"
        disabled={busy}
        aria-label={`${set ? "Replace" : "Set"} ${label} key`}
        onClick={() => setEditing(true)}
      >
        {set ? "Replace" : "Set key"}
      </Button>
      {set && (
        <Button
          variant="danger"
          disabled={busy}
          aria-label={`Remove ${label} key`}
          onClick={remove}
        >
          Remove
        </Button>
      )}
      {editing && (
        <Modal title={`${set ? "Replace" : "Set"} ${label} key`} onClose={close}>
          <form
            className="mt-4 space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              void run(async () => {
                await save({ value: value.trim() });
                close();
              }, "Key saved");
            }}
          >
            <Field label="New key">
              <input
                className="field w-full"
                type="password"
                autoComplete="new-password"
                required
                maxLength={4096}
                value={value}
                onChange={(e) => setValue(e.target.value)}
              />
            </Field>
            {set && (
              <p className="text-sm">
                Saving replaces the key here immediately. You can’t recover the old key from this
                page.
              </p>
            )}
            <div className="flex justify-end gap-2">
              <Button variant="plain" onClick={close}>
                Cancel
              </Button>
              <Button type="submit" loading={busy} disabled={!value.trim()}>
                {set ? "Replace key" : "Save key"}
              </Button>
            </div>
          </form>
        </Modal>
      )}
    </SettingRow>
  );
}
