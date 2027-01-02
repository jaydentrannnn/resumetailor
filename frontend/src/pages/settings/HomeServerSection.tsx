import { useState } from "react";
import { disconnectHomeServer, syncHomeServer, type HomeServer } from "../../api";
import { ConnectServer } from "../../components/ConnectServer";
import { Button, SettingRow, Skeleton, StatusChip, Tile } from "../../components/ui";
import { emitAppEvent } from "../../lib/appEvents";
import { addPdfMakerIfMissing } from "../../lib/components";
import { describe } from "../../lib/errors";
import { useHomeServer } from "../../lib/useHomeServer";
import { UNSAVED_EDITS, useUnsavedEdits } from "../../lib/useUnsavedEdits";
import { useConfirm } from "../../state/confirmState";

/** Settings › Where it runs: on this computer, or connected to a server. */
export function HomeServerSection() {
  const { server, setServer, error } = useHomeServer();
  if (!server)
    return (
      <Tile title="Where it runs">
        {error ? <p role="alert">{error}</p> : <Skeleton className="h-10" />}
      </Tile>
    );
  if (server.linked) return <Connected server={server} onChange={setServer} />;
  return (
    <Tile
      title="Where it runs"
      description="ResumeTailor works on this computer, while the app is open."
      actions={<StatusChip tone="done">This computer</StatusChip>}
    >
      <SettingRow
        label="Connect to a server"
        description="Tailoring, the job search and email checks then go on while this computer is off. You need a connection code from whoever runs the server. Keep it private."
      >
        <ConnectServer />
      </SettingRow>
    </Tile>
  );
}

function Connected({
  server,
  onChange,
}: {
  server: HomeServer;
  onChange: (next: HomeServer) => void;
}) {
  const { confirm } = useConfirm();
  const unsaved = useUnsavedEdits();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  async function run(action: string, call: () => Promise<void>) {
    setBusy(action);
    setError("");
    try {
      await call();
    } catch (err) {
      setError(describe(err).detail);
    } finally {
      setBusy("");
    }
  }

  async function runHere() {
    const sure = await confirm({
      title: "Run on this computer?",
      message:
        "Your resume, template, answers and applications stay on this computer, as they are now on the server. New searches and resumes are then made here, with your own AI model. What is on the server stays there.",
      confirmLabel: "Run here",
    });
    if (!sure) return;
    await run("disconnect", async () => {
      await disconnectHomeServer();
      await addPdfMakerIfMissing();
      emitAppEvent("rt:home-server-changed");
    });
  }

  const changes = server.pending_changes;
  return (
    <Tile
      title="Where it runs"
      description="Your server makes resumes, finds jobs and checks your email, also while this computer is off. You fill and review forms here."
      actions={<StatusChip tone="done">Server</StatusChip>}
    >
      {server.backup && (
        <p role="status" className="mb-2 text-sm">
          The other copy is saved {server.backup_on === "server" ? "on the server" : "here"} as the
          profile “{server.backup}”.
        </p>
      )}
      <SettingRow
        label="Address"
        layout="action"
        description={<span className="break-all">{server.address}</span>}
      >
        <a className="rt-link text-sm" href={server.address} target="_blank" rel="noreferrer">
          Open server page
        </a>
      </SettingRow>
      {server.server_profile && (
        <SettingRow label="Server profile">
          <span className="text-sm">{server.server_profile}</span>
        </SettingRow>
      )}
      {server.other_version && (
        <SettingRow label="Version">
          <span className="text-sm">
            The server runs version {server.other_version}. Update the older one of the two.
          </span>
        </SettingRow>
      )}
      <SettingRow
        label="Last sync"
        layout="action"
        description={
          <>
            <span className="font-mono">
              {server.last_sync ? new Date(server.last_sync).toLocaleString() : "Not yet"}
            </span>
            <div>
              {server.applications} linked · {server.waiting} ready to download · {changes}{" "}
              {changes === 1 ? "change" : "changes"} to send
            </div>
          </>
        }
      >
        <Button
          disabled={!!busy}
          loading={busy === "sync"}
          onClick={() => void run("sync", async () => onChange(await syncHomeServer()))}
        >
          Sync now
        </Button>
      </SettingRow>
      <SettingRow
        label="Run on this computer"
        layout="action"
        description={
          unsaved ? UNSAVED_EDITS : "Takes the latest copy first. You can connect again later."
        }
      >
        <Button
          variant="plain"
          disabled={!!busy || unsaved}
          loading={busy === "disconnect"}
          onClick={() => void runHere()}
        >
          Run on this computer
        </Button>
      </SettingRow>
      {(error || server.message) && (
        <p role="alert" className="mt-3 text-sm text-danger">
          {error || server.message}
        </p>
      )}
    </Tile>
  );
}
