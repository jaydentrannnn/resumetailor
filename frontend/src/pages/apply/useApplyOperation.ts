import { useCallback, useEffect, useRef, useState } from "react";
import {
  controlApplyOperation,
  getApplicationsRevision,
  getApplyOperation,
  getBrowserStatus,
  getDailyStatus,
  launchBrowser,
  listApplyOperations,
  runDailyNow,
  type ApplicationsList,
  type ApplyOperation,
  type BrowserId,
  type BrowserStatus,
  type DailyStatus,
} from "../../api";
import { startAdaptivePoll } from "../../lib/adaptivePoll";
import {
  type ApplySnapshot,
  applyNotifications,
  notificationsSupported,
  notifyPreference,
  setNotifyPreference,
} from "../../lib/applyNotify";
import { pollSignature, shouldRefreshTables } from "../../lib/applyPoll";
import { exclusiveTaskRunning, heldIds, waitingIds } from "../../lib/applyPage";
import { browserView } from "../../lib/browserState";
import { useToast } from "../../lib/toast";
import { useServer } from "../../state/serverMode";
import type { OperationControl } from "./OperationBanner";

export const ACTIVE_STATES = ["queued", "running", "paused"];

const byStart = (a: ApplyOperation, b: ApplyOperation) =>
  (a.started_at || a.updated_at).localeCompare(b.started_at || b.updated_at);

/** Whether the poll reaches the server, and when it last did (for "Reconnecting…"). */
export type PollSync = { reconnecting: boolean; updatedAt: number | null };

/**
 * The page's live state: the running Apply tasks (several Prepare and Fill batches may
 * run side by side; else the last one), the nightly run, browser reachability and
 * desktop notifications. One adaptive poll reads the tasks, the nightly run and the
 * registry's revision; it refreshes the tables only when one of them changes, so a row
 * changed while nothing runs here (the extension, a watcher) still shows (audit #17).
 */
export function useApplyOperation({
  workspaceId,
  refresh,
  inFlight,
  review,
  tabsReachable,
  selectedBrowser,
  showError,
}: {
  workspaceId: string;
  refresh: () => void;
  /** Whether any visible row is mid-tailor or mid-fill (keeps the poll fast). */
  inFlight: boolean;
  /** The Needs you table's data, for notifications. */
  review: ApplicationsList | null;
  tabsReachable: boolean | null;
  /** The browser chosen in Apply settings (null = automatic). */
  selectedBrowser: BrowserId | null;
  showError: (title: string, reason: unknown) => void;
}) {
  const toast = useToast();
  // Shown as banners: the running tasks, oldest first, else the last one.
  const [operations, setOperations] = useState<ApplyOperation[]>([]);
  // Every task fetched by the last poll, including ones that just finished (notifications).
  const [seenOperations, setSeenOperations] = useState<ApplyOperation[]>([]);
  const [daily, setDaily] = useState<DailyStatus | null>(null);
  const dailyRunning = daily?.running ?? false;
  const [browserStatus, setBrowserStatus] = useState<BrowserStatus | null>(null);
  const [launching, setLaunching] = useState(false);
  const browser = browserView(browserStatus, selectedBrowser);
  // Ready, or the app will start it when Fill needs it.
  const browserUsable = browser.state !== "unavailable";
  const [notify, setNotify] = useState(notifyPreference);
  const [sync, setSync] = useState<PollSync>({ reconnecting: false, updatedAt: null });
  const active = dailyRunning || operations.some((op) => ACTIVE_STATES.includes(op.state));
  const exclusiveBusy = exclusiveTaskRunning(operations, dailyRunning);
  const held = heldIds(operations);
  const waiting = waitingIds(operations);

  // The poll reads these through refs so it never restarts (and forgets what it saw)
  // when the tab changes or the rows change.
  const refreshRef = useRef(refresh);
  refreshRef.current = refresh;
  const inFlightRef = useRef(false);
  inFlightRef.current = inFlight;
  const wakePollRef = useRef<() => void>(() => {});
  const wake = useCallback(() => wakePollRef.current(), []);

  const server = useServer();
  const checkBrowser = useCallback(() => {
    if (server) return;
    getBrowserStatus()
      .then(setBrowserStatus)
      .catch(() => {});
  }, [server]);
  // The open-tabs poll notices the browser opening or closing; a task starting or ending
  // may have launched it.
  const operationStates = operations.map((op) => op.state).join(",");
  useEffect(checkBrowser, [checkBrowser, workspaceId, tabsReachable, operationStates]);

  async function startBrowser() {
    setLaunching(true);
    try {
      setBrowserStatus(await launchBrowser());
    } catch (reason) {
      showError("Could not start the browser", reason);
    } finally {
      setLaunching(false);
    }
  }

  useEffect(() => {
    let live = true;
    let seen: string | null = null;
    let seenRevision: string | null = null;
    let lastActive = new Set<string>();
    // Resolves to whether anything is in flight, which sets the next poll's delay.
    async function poll(): Promise<boolean> {
      try {
        const busy = await read();
        if (live) setSync({ reconnecting: false, updatedAt: Date.now() });
        return busy;
      } catch (reason) {
        if (live) setSync((current) => ({ ...current, reconnecting: true }));
        throw reason;
      }
    }
    async function read(): Promise<boolean> {
      const [listed, day, registry] = await Promise.all([
        listApplyOperations(),
        getDailyStatus(),
        getApplicationsRevision(),
      ]);
      if (!live) return false;
      const revision = `${registry.workspace_id}:${registry.revision}`;
      const registryMoved = seenRevision !== null && seenRevision !== revision;
      seenRevision = revision;
      setDaily(day);
      const running = listed.filter((op) => ACTIVE_STATES.includes(op.state));
      // Also the ones that were running last time, to see them finish.
      const wanted = listed.filter(
        (op) => ACTIVE_STATES.includes(op.state) || lastActive.has(op.operation_id),
      );
      const fetched = await Promise.all(
        (wanted.length ? wanted : listed.slice(0, 1)).map((op) =>
          getApplyOperation(op.operation_id),
        ),
      );
      if (!live) return false;
      const nowRunning = fetched.filter((op) => ACTIVE_STATES.includes(op.state)).sort(byStart);
      setOperations(nowRunning.length ? nowRunning : fetched.slice(-1));
      setSeenOperations(fetched);
      lastActive = new Set(running.map((op) => op.operation_id));
      const snapshot = {
        operationId: fetched.map((op) => op.operation_id).join(",") || null,
        state: nowRunning.length ? "running" : (fetched[0]?.state ?? null),
        dailyRunning: day.running,
      };
      if (registryMoved || shouldRefreshTables(seen, snapshot, inFlightRef.current))
        refreshRef.current();
      seen = pollSignature(snapshot);
      return nowRunning.length > 0 || day.running || inFlightRef.current;
    }
    const { stop, wake } = startAdaptivePoll(poll);
    wakePollRef.current = wake;
    return () => {
      live = false;
      wakePollRef.current = () => {};
      stop();
    };
  }, []);

  // Desktop notifications for what changed since the last look (A6).
  const lastSnapshot = useRef<ApplySnapshot | null>(null);
  useEffect(() => {
    if (!review || !daily) return;
    const snapshot: ApplySnapshot = {
      needsYou: review.total,
      otp: review.applications
        .filter((row) => row.status === "awaiting_otp")
        .map((row) => `${row.source_job_id}:${row.company}`),
      // A Find jobs runs the same pass with `fetch_only`; it isn't the nightly run.
      dailyRunning: daily.running && !daily.fetch_only,
      dailySummary: daily.summary,
      operations: seenOperations.map((op) => ({
        id: op.operation_id,
        state: op.state,
        action: op.action,
        readyForReview: op.ready_for_review ?? op.completed ?? 0,
      })),
    };
    const messages = applyNotifications(lastSnapshot.current, snapshot);
    lastSnapshot.current = snapshot;
    if (!notify || !notificationsSupported() || Notification.permission !== "granted") return;
    for (const body of messages) new Notification("ResumeTailor", { body, tag: body });
  }, [review, daily, seenOperations, notify]);

  async function changeNotify(on: boolean) {
    if (on && notificationsSupported() && Notification.permission === "default")
      await Notification.requestPermission();
    const granted = notificationsSupported() && Notification.permission === "granted";
    if (on && !granted)
      toast.error(
        "Notifications are blocked",
        "Allow notifications for this site in your browser settings, then try again.",
      );
    setNotify(on && granted);
    setNotifyPreference(on && granted);
  }

  /** A task started or changed here: show it at once, before the next poll. */
  const setOperation = useCallback((next: ApplyOperation) => {
    setOperations((current) => {
      const running = current.filter(
        (op) => op.operation_id !== next.operation_id && ACTIVE_STATES.includes(op.state),
      );
      return [...running, next].sort(byStart);
    });
  }, []);

  function control(operationId: string, action: OperationControl, applicationId = "") {
    void controlApplyOperation(operationId, action, applicationId)
      .then(setOperation)
      .catch((reason) => showError("Could not change the task", reason))
      .finally(wake);
  }

  async function runNow() {
    try {
      setDaily(await runDailyNow());
      toast.info("Nightly run started", "Finding, checking and tailoring new postings.");
    } catch (reason) {
      showError("Could not start the nightly run", reason);
    } finally {
      wake();
    }
  }

  return {
    operations,
    setOperation,
    daily,
    dailyRunning,
    active,
    exclusiveBusy,
    held,
    waiting,
    browser,
    browserStatus,
    browserUsable,
    sync,
    checkBrowser,
    launchBrowser: { run: () => void startBrowser(), busy: launching },
    wake,
    control,
    runNow,
    notify: {
      enabled: notify,
      supported: notificationsSupported(),
      onChange: (on: boolean) => void changeNotify(on),
    },
  };
}
