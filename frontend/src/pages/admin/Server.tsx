import { useState } from "react";
import {
  askHost,
  getServerHealth,
  saveServerSettings,
  type HostAction,
  type HostTask,
  type ServerHealth,
} from "../../api";
import { Button, DataList, SettingRow, StatusChip, Tile } from "../../components/ui";
import { dollars, hostBusy, when } from "../../lib/admin";
import { ApiError } from "../../lib/errors";
import { useConfirm } from "../../state/confirmState";
import { Pending, ReadList } from "./ReadList";
import { useAction, useAdminData } from "./useAdmin";

const active = (server: ServerHealth) => hostBusy(server.host.task) || server.jobs.length > 0;
const actions = {
  backup: {
    label: "Back up now",
    name: "Backup",
    message: "The server will make a new backup of everyone’s work and settings.",
  },
  update: {
    label: "Update",
    name: "Update",
    message: "Everyone will be interrupted for about a minute. Work continues afterward.",
  },
  rollback: {
    label: "Roll back",
    name: "Roll back",
    message:
      "Going back to the previous version may require restoring the backup. Work saved since that backup could be lost.",
  },
};

function TaskStatus({ task }: { task: HostTask }) {
  const running = hostBusy(task);
  const state = { asked: "requested", running: "in progress", failed: "failed", done: "finished" }[
    task.state
  ];
  return (
    <div role="status" className="mt-4 space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <StatusChip tone={running ? "live" : task.state === "done" ? "done" : "failed"}>
          {actions[task.action].name} {state}
        </StatusChip>
        <span className="font-mono text-xs text-ink-muted">
          {when(task.finished_at ?? task.asked_at)}
        </span>
      </div>
      {running && task.action !== "backup" && (
        <p>The server may be away for about a minute. This page will reconnect on its own.</p>
      )}
      {task.message && <p>{task.message}</p>}
    </div>
  );
}

export function Server() {
  const { busy, run } = useAction();
  const { confirm } = useConfirm();
  const { data: server, setData, error, retry } = useAdminData(getServerHealth, active, busy);
  const [uncertain, setUncertain] = useState<HostAction>();
  if (!server)
    return (
      <Pending
        error={error}
        retry={retry}
        waiting="Checking the server. This can take a few seconds."
      />
    );
  const { host, jobs, settings } = server;
  const disabled = busy || !!error || hostBusy(host.task);
  async function ask(action: HostAction) {
    const { label, message } = actions[action];
    if (
      !(await confirm({
        title: label + "?",
        message,
        confirmLabel: label,
        tone: action === "rollback" ? "danger" : "default",
      }))
    )
      return;
    await run(async () => {
      setUncertain(undefined);
      try {
        setData(await askHost({ action }));
      } catch (err) {
        if (err instanceof ApiError && err.status < 500) throw err;
        setUncertain(action);
      }
    });
  }
  return (
    <>
      {error && (
        <p role="status" className="text-ink-2">
          Reconnecting to the server. This can take about a minute during an update. Showing the
          last update for now.
        </p>
      )}
      <Tile
        title="Server"
        meta={server.version}
        actions={
          <StatusChip tone={!server.pdf_ok ? "failed" : "done"}>
            {server.pdf_ok ? "PDFs available" : "Can’t make PDFs"}
          </StatusChip>
        }
      >
        <DataList
          mono
          items={[
            { label: "Started", value: when(server.started_at) },
            {
              label: "Memory",
              value:
                server.memory_mb == null
                  ? "Unknown"
                  : `${server.memory_mb}${server.memory_limit_mb == null ? "" : " of " + server.memory_limit_mb} MB`,
            },
            { label: "Stored data", value: server.data_mb.toLocaleString() + " MB" },
            { label: "AI this month", value: dollars(server.used_usd) },
          ]}
        />
      </Tile>
      <Tile
        title="Jobs"
        meta={`${jobs.filter((j) => j.status === "running").length} running · ${jobs.filter((j) => j.status === "queued").length} waiting`}
      >
        <SettingRow label="Jobs at once" description="Across all accounts">
          <select
            aria-label="Jobs at once"
            className="field w-20"
            disabled={disabled}
            value={settings.jobs_at_once}
            onChange={(e) => {
              const jobs_at_once = Number(e.target.value);
              void run(
                async () => setData(await saveServerSettings({ jobs_at_once })),
                "Server limit saved",
              );
            }}
          >
            {Array.from({ length: 8 }, (_, i) => (
              <option key={i}>{i + 1}</option>
            ))}
          </select>
        </SettingRow>
        <ReadList
          rows={jobs}
          id={(j) => String(jobs.indexOf(j))}
          empty="No jobs running or waiting."
          columns={[
            { id: "person", heading: "Person", cell: (j) => j.person },
            {
              id: "position",
              heading: "Position",
              cell: (j) => (
                <>
                  {j.role}
                  <p className="text-xs text-ink-muted">{j.company}</p>
                </>
              ),
            },
            {
              id: "state",
              heading: "Status",
              cell: (j) => (
                <StatusChip tone={j.status === "running" ? "live" : "neutral"}>
                  {j.status === "running" ? "Running" : "Waiting"}
                  {j.nightly ? " · Nightly" : ""}
                </StatusChip>
              ),
            },
            {
              id: "since",
              heading: "Since",
              cell: (j) => (
                <span className="font-mono text-xs">{j.since ? when(j.since) : "Unknown"}</span>
              ),
            },
          ]}
        />
      </Tile>
      <Tile
        title="Backups and updates"
        meta={
          host.reported_at ? "Checked " + when(host.reported_at) : "Waiting for the first check"
        }
      >
        <DataList
          mono
          items={[
            {
              label: "Free disk space",
              value:
                host.disk_free_gb == null
                  ? "Unknown"
                  : `${host.disk_free_gb}${host.disk_total_gb == null ? "" : " of " + host.disk_total_gb} GB`,
            },
            {
              label: "Free backup space",
              value: host.backup_free_gb == null ? "Unknown" : host.backup_free_gb + " GB",
            },
            {
              label: "Last backup",
              value: host.last_backup_at ? when(host.last_backup_at) : "None reported",
            },
          ]}
        />
        {host.backup_error && (
          <p className="mt-3 text-danger" role="alert">
            {host.backup_error}
          </p>
        )}
        <div className="mt-5 flex flex-wrap gap-2">
          {(["backup", "update", "rollback"] as const).map((action) => (
            <Button
              key={action}
              variant={action === "rollback" ? "danger" : "plain"}
              disabled={disabled || (action === "rollback" && !host.can_roll_back)}
              onClick={() => ask(action)}
            >
              {actions[action].label}
            </Button>
          ))}
        </div>
        {uncertain && host.task?.action !== uncertain && (
          <p className="mt-3" role="status">
            The connection closed before the server confirmed your request. Check the status before
            trying again.
          </p>
        )}
        {host.task && <TaskStatus task={host.task} />}
      </Tile>
    </>
  );
}
