import { useCallback, useEffect, useRef, useState } from "react";
import { get, isLoggedOut } from "../api";
import type { SettingsAnswer } from "../types";
import { useProxy } from "../useProxy";

export interface SettingsNow {
  /** Undefined until the proxy has answered. */
  answer: SettingsAnswer | undefined;
  /** Why there is none yet, or "". */
  problem: string;
  /** Ask for them now. */
  load: () => Promise<void>;
}

/** The proxy's settings. Asks for them when their page is `shown` and when the proxy is
    back, and goes on asking while it waits for a restart. */
export function useSettings(shown: boolean): SettingsNow {
  const { offline, latest } = useProxy();
  const [answer, setAnswer] = useState<SettingsAnswer>();
  const [problem, setProblem] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const requests = useRef(0);

  const load = useCallback(async () => {
    if (!latest()) return; // the login has ended
    clearTimeout(timer.current);
    const mine = ++requests.current;
    try {
      const next = await get<SettingsAnswer>("settings");
      if (mine !== requests.current) return;
      setAnswer(next);
      setProblem("");
      if (next.restart?.request) timer.current = setTimeout(load, 2000);
    } catch (error) {
      // If the login has ended, the next state says so.
      if (mine !== requests.current || isLoggedOut(error)) return;
      setProblem("Could not load the settings. Trying again.");
      timer.current = setTimeout(load, 3000);
    }
  }, [latest]);

  useEffect(() => {
    if (shown && !offline) void load();
  }, [shown, offline, load]);
  useEffect(
    () => () => {
      clearTimeout(timer.current);
      requests.current += 1;
    },
    [],
  );

  return { answer, problem, load };
}
