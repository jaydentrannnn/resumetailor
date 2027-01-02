import { useEffect, useState } from "react";
import { getHomeServer, type HomeServer } from "../api";
import { startAdaptivePoll } from "./adaptivePoll";
import { describe } from "./errors";

/** The connection to a server, asked again now and then. `enabled` false never asks. */
export function useHomeServer(enabled = true) {
  const [server, setServer] = useState<HomeServer>();
  const [error, setError] = useState("");

  useEffect(() => {
    if (!enabled) return;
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
  }, [enabled]);

  return { server, setServer, error };
}
