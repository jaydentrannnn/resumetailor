import { useEffect, useState } from "react";
import {
  connectHomeServer,
  disconnectHomeServer,
  getHomeServer,
  syncHomeServer,
  type HomeServer,
} from "../../api";
import { Button, SettingRow, Skeleton, StatusChip, Tile } from "../../components/ui";
import { startAdaptivePoll } from "../../lib/adaptivePoll";
import { emitAppEvent } from "../../lib/appEvents";
import { describe } from "../../lib/errors";
import { useConfirm } from "../../state/confirmState";

export function HomeServerSection() {
  const { confirm } = useConfirm();
  const [server, setServer] = useState<HomeServer>();
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    if (busy) return;
    let live = true;
    const poll = startAdaptivePoll(async () => {
      try {
        const next = await getHomeServer();
        if (live) setServer(next);
      } catch (err) {
        if (live) setError(describe(err).detail);
      }
      return false;
    });
    return () => {
      live = false;
      poll.stop();
    };
  }, [busy]);

  async function run(action: string, call: () => Promise<HomeServer>) {
    setBusy(action);
    setError("");
    try {
      setServer(await call());
      if (action !== "sync") emitAppEvent("rt:home-server-changed");
      setCode("");
    } catch (err) {
      setError(describe(err).detail);
    } finally {
      setBusy("");
    }
  }

  async function disconnect() {
    if (
      await confirm({
        title: "Disconnect your home server?",
        message:
          "Applications already here stay on this computer. Future searches and preparation will run here.",
        confirmLabel: "Disconnect",
        tone: "danger",
      })
    )
      await run("disconnect", disconnectHomeServer);
  }

  return (
    <Tile
      title="Home server"
      description="Your server finds jobs, prepares applications and checks your email. You fill and review forms on this computer."
      actions={server?.linked && <StatusChip tone="done">Connected</StatusChip>}
    >
      {!server ? (
        <Skeleton className="h-10" />
      ) : !server.linked ? (
        <SettingRow
          label="Connection code"
          description="Paste the code from your server setup. Keep it private."
        >
          <form
            className="flex w-full flex-wrap gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              void run("connect", () => connectHomeServer(code.trim()));
            }}
          >
            <input
              type="password"
              aria-label="Connection code"
              className="field min-w-0 flex-1"
              placeholder="Paste your code"
              autoComplete="off"
              value={code}
              disabled={!!busy}
              onChange={(event) => setCode(event.target.value)}
            />
            <Button type="submit" disabled={!!busy || !code.trim()} loading={busy === "connect"}>
              Connect
            </Button>
          </form>
        </SettingRow>
      ) : (
        <>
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
          <SettingRow
            label="Last sync"
            layout="action"
            description={
              <>
                <span className="font-mono">
                  {server.last_sync ? new Date(server.last_sync).toLocaleString() : "Not yet"}
                </span>
                <div>
                  {server.applications} linked · {server.waiting} ready to download ·{" "}
                  {server.pending_changes} {server.pending_changes === 1 ? "change" : "changes"} to
                  send
                </div>
              </>
            }
          >
            <Button
              disabled={!!busy}
              loading={busy === "sync"}
              onClick={() => void run("sync", syncHomeServer)}
            >
              Sync now
            </Button>
          </SettingRow>
          <SettingRow
            label="Disconnect"
            layout="action"
            description="Applications already here stay on this computer."
          >
            <Button
              variant="plain"
              disabled={!!busy}
              loading={busy === "disconnect"}
              onClick={() => void disconnect()}
            >
              Disconnect
            </Button>
          </SettingRow>
        </>
      )}
      {(error || server?.message) && (
        <p role="alert" className="mt-3 text-sm text-danger">
          {error || server?.message}
        </p>
      )}
    </Tile>
  );
}
