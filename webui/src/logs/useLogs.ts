import { useEffect, useState } from "react";
import { get, isLoggedOut } from "../api";
import type { LogEntry } from "../types";
import { useProxy } from "../useProxy";

const EVERY = 5000;

/** The proxy's logs, newest first, asked for again and again while this is in use. */
export function useLogs() {
  const { offline } = useProxy();
  /** Undefined until the proxy has answered. */
  const [logs, setLogs] = useState<LogEntry[]>();
  const [problem, setProblem] = useState("");

  useEffect(() => {
    if (offline) return; // it goes on when the proxy is back
    let ended = false;
    let timer: ReturnType<typeof setTimeout>;
    const load = async () => {
      try {
        const next = (await get<{ logs: LogEntry[] }>("logs")).logs;
        if (ended) return;
        // Entries never change, so with the same newest one it is the same list.
        setLogs((before) => (before && before[0]?.id === next[0]?.id ? before : next));
        setProblem("");
      } catch (error) {
        // If the login has ended, the next state says so.
        if (ended || isLoggedOut(error)) return;
        setProblem("Could not load the logs. Trying again.");
      }
      timer = setTimeout(load, EVERY);
    };
    void load();
    return () => {
      ended = true;
      clearTimeout(timer);
    };
  }, [offline]);

  return { logs, problem };
}
