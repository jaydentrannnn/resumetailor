import { useEffect, useRef, useState } from "react";
import { getComponents, type ComponentsInfo } from "../api";
import { startAdaptivePoll } from "./adaptivePoll";
import { emitAppEvent } from "./appEvents";
import { isBusy } from "./components";
import { describe } from "./errors";

/** The parts this computer can add, kept up to date while one is on its way. */
export function useComponents() {
  const [info, setInfo] = useState<ComponentsInfo>();
  const [error, setError] = useState("");
  const [acting, setActing] = useState(false);
  const poll = useRef<ReturnType<typeof startAdaptivePoll> | null>(null);
  const engine = useRef("");

  useEffect(() => {
    poll.current = startAdaptivePoll(async () => {
      const next = await getComponents();
      setInfo(next);
      const now = `${next.pdf.engine} ${next.pdf.ready}`;
      if (engine.current && engine.current !== now) {
        emitAppEvent("rt:setup-changed");
        emitAppEvent("rt:template-changed");
      }
      engine.current = now;
      return next.parts.some(isBusy);
    });
    return () => poll.current?.stop();
  }, []);

  async function act(call: () => Promise<unknown>) {
    setActing(true);
    setError("");
    try {
      await call();
      poll.current?.wake();
    } catch (err) {
      setError(describe(err).detail);
    } finally {
      setActing(false);
    }
  }

  return { info, error, acting, act };
}
