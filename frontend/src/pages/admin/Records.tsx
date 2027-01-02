import { useState } from "react";
import { deleteArchive, getAdminLog, getArchives, type Archive } from "../../api";
import { Button, SettingRow, Tile } from "../../components/ui";
import { day, plainLabel, when } from "../../lib/admin";
import { useConfirm } from "../../state/confirmState";
import { Pending, ReadList } from "./ReadList";
import { useAction, useAdminData } from "./useAdmin";

export function Archives() {
  const archives = useAdminData(getArchives);
  const { busy, run } = useAction();
  const { confirm } = useConfirm();
  if (!archives.data) return <Pending {...archives} />;
  async function remove(item: Archive) {
    if (
      await confirm({
        title: `Delete ${item.name}’s work now?`,
        message:
          "This permanently deletes their saved work from the server. Nightly backups may still contain it for about four weeks.",
        tone: "danger",
        confirmLabel: "Delete permanently",
      })
    )
      await run(async () => archives.setData(await deleteArchive(item.id)), "Saved work deleted");
  }
  return (
    <Tile title="Removed people">
      {!archives.data.length ? (
        <p>No saved work from removed accounts.</p>
      ) : (
        <div>
          {archives.data.map((item) => (
            <SettingRow
              key={item.id}
              label={item.name}
              layout="action"
              description={`Removed ${when(item.removed_at)} · ${item.size_mb.toLocaleString()} MB · Scheduled for deletion ${day(item.delete_on)}`}
            >
              <Button variant="danger" disabled={busy} onClick={() => remove(item)}>
                Delete now
              </Button>
            </SettingRow>
          ))}
        </div>
      )}
    </Tile>
  );
}

export function Log() {
  const log = useAdminData(getAdminLog);
  const { busy, run } = useAction();
  const [end, setEnd] = useState(false);
  const entries = log.data;
  if (!entries) return <Pending {...log} />;
  async function more(before: number) {
    const older = await getAdminLog(before);
    log.setData((current) => current?.concat(older));
    setEnd(older.length < 200);
  }
  return (
    <Tile title="Admin log" meta="Newest first">
      <ReadList
        rows={entries}
        id={(row) => String(row.id)}
        empty="No activity yet."
        columns={[
          {
            id: "time",
            heading: "When",
            cell: (row) => <span className="font-mono text-xs">{when(row.at)}</span>,
          },
          { id: "admin", heading: "Admin", cell: (row) => row.admin_name },
          { id: "action", heading: "Action", cell: (row) => plainLabel(row.action) },
          { id: "person", heading: "Person", cell: (row) => row.person_name || "—" },
          { id: "detail", heading: "Details", cell: (row) => row.detail || "—" },
        ]}
      />
      {!end && entries.length >= 200 && (
        <Button
          className="mt-4"
          variant="plain"
          loading={busy}
          onClick={() => run(() => more(entries[entries.length - 1].id))}
        >
          Show older entries
        </Button>
      )}
    </Tile>
  );
}
