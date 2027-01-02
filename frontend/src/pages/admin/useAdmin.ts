import { useEffect, useState } from "react";
import { startAdaptivePoll } from "../../lib/adaptivePoll";
import { describe } from "../../lib/errors";
import { useToast } from "../../lib/toast";

export function useAction() {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  async function run(action: () => Promise<void>, success?: string) {
    setBusy(true);
    try {
      await action();
      if (success) toast.success(success);
    } catch (err) {
      const { title, detail } = describe(err);
      toast.error(title, detail);
    } finally {
      setBusy(false);
    }
  }
  return { busy, run };
}

/** Stop reads during a write so a slow response can't undo the new state. */
export function useAdminData<T>(
  load: () => Promise<T>,
  poll?: (value: T) => boolean,
  writing = false,
) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (writing) return;
    let live = true;
    async function read() {
      try {
        const value = await load();
        if (live) {
          setData(value);
          setError("");
        }
        return poll?.(value) ?? false;
      } catch (err) {
        if (live) setError(describe(err).detail);
        return true;
      }
    }
    const loop = poll
      ? startAdaptivePoll(async () => document.visibilityState !== "hidden" && read())
      : null;
    if (!loop) void read();
    return () => {
      live = false;
      loop?.stop();
    };
  }, [load, poll, attempt, writing]);
  return { data, setData, error, retry: () => setAttempt((n) => n + 1) };
}
