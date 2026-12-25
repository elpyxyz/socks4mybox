import { useCallback, useRef, useState } from "react";

/** `run` does some work, unless the last one is still going on, and `busy` tells the
    button so meanwhile. */
export function useBusy() {
  const [busy, setBusy] = useState(false);
  const working = useRef(false);
  const run = useCallback(async (work: () => Promise<void>) => {
    if (working.current) return;
    working.current = true;
    setBusy(true);
    try {
      await work();
    } finally {
      working.current = false;
      setBusy(false);
    }
  }, []);
  return [busy, run] as const;
}
