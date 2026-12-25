import { createContext, use, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { explain, get, isLoggedOut, post } from "./api";
import type { ProxyState } from "./types";

interface Snapshot {
  /** Undefined while nobody is logged in. */
  state?: ProxyState;
  /** Whether an answer has come at all, or failed to. */
  asked: boolean;
  /** Whether the latest one failed to. The state is then the last known one. */
  offline: boolean;
}

export interface Proxy extends Snapshot {
  /** Ask for the state now; return what went wrong, if anything. */
  refresh: () => Promise<unknown>;
  /** Have the proxy do something and show its result; return the error text, or "". */
  act: (path: string, data: object) => Promise<string>;
  /** Show the login page. */
  leave: () => void;
  /** The state now, for work that began before the page was last drawn. */
  latest: () => ProxyState | undefined;
}

const NOTHING_YET: Snapshot = { asked: false, offline: false };

/** Keeps asking the proxy for its state, once a second. */
export function useProxyState(): Proxy {
  const [snapshot, setSnapshot] = useState(NOTHING_YET);
  const current = useRef(snapshot);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const requests = useRef(0);

  const show = useCallback((next: Snapshot) => {
    current.current = next;
    setSnapshot(next);
  }, []);

  const leave = useCallback(() => {
    clearTimeout(timer.current);
    requests.current += 1; // an answer still on its way is from the login that ended
    show({ asked: true, offline: false });
  }, [show]);

  const refresh = useCallback(async () => {
    clearTimeout(timer.current);
    const mine = ++requests.current;
    let answer: ProxyState | undefined;
    let problem: unknown;
    try {
      answer = await get<ProxyState>("state");
    } catch (error) {
      problem = error;
    }
    if (mine !== requests.current) return problem;
    if (isLoggedOut(problem)) {
      leave();
      return problem;
    }
    timer.current = setTimeout(refresh, document.hidden ? 10_000 : 1000);
    const before = current.current.state;
    show({
      state: answer ? keepSame(before, answer) : before,
      asked: true,
      offline: !answer,
    });
    return problem;
  }, [leave, show]);

  const act = useCallback(
    async (path: string, data: object) => {
      try {
        await post(path, data);
      } catch (error) {
        if (isLoggedOut(error)) leave();
        return explain(error);
      }
      await refresh();
      return "";
    },
    [leave, refresh],
  );

  const latest = useCallback(() => current.current.state, []);

  useEffect(() => {
    const comeBack = () => {
      if (!document.hidden && current.current.state) void refresh();
    };
    void refresh();
    document.addEventListener("visibilitychange", comeBack);
    return () => {
      document.removeEventListener("visibilitychange", comeBack);
      clearTimeout(timer.current);
      requests.current += 1;
    };
  }, [refresh]);

  return useMemo(
    () => ({ ...snapshot, refresh, act, leave, latest }),
    [snapshot, refresh, act, leave, latest],
  );
}

/** The new state, but with the old lists where they are equal, so that what shows them
    need not be drawn again every second. */
function keepSame(before: ProxyState | undefined, after: ProxyState): ProxyState {
  if (!before) return after;
  const keep = <K extends keyof ProxyState>(key: K) =>
    JSON.stringify(before[key]) === JSON.stringify(after[key]) ? before[key] : after[key];
  return {
    ...after,
    users: keep("users"),
    events: keep("events"),
    days: keep("days"),
    usage: keep("usage"),
  };
}

export const ProxyContext = createContext<Proxy | null>(null);

/** The proxy as it was when this was last `shown`, so that hidden pages are not drawn. */
export function useProxyWhile(shown: boolean): Proxy {
  const proxy = useProxy();
  const [seen, setSeen] = useState(proxy);
  if (shown && seen !== proxy) setSeen(proxy);
  return shown ? proxy : seen;
}

export function useProxy(): Proxy {
  const proxy = use(ProxyContext);
  if (!proxy) throw new Error("There is no ProxyContext here.");
  return proxy;
}

/** For the pages that only show while somebody is logged in. */
export function useProxyStateNow(): ProxyState {
  const { state } = useProxy();
  if (!state) throw new Error("Nobody is logged in.");
  return state;
}
