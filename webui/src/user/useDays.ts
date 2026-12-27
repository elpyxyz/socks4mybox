import { useEffect, useState } from "react";
import { explain, isLoggedOut, post } from "../api";
import type { Day, Usage } from "../types";

const NO_DAYS: Day[] = [];
const RETRY = 10_000;

/** All days of the last year on which the user had traffic. Asks for them again when
    `usage` has changed. `problem` says why they are missing or old, or is "". */
export function useDays(name: string, usage: Usage | undefined) {
  const [days, setDays] = useState(NO_DAYS);
  const [problem, setProblem] = useState("");
  const totals = JSON.stringify(usage);
  useEffect(() => {
    if (!totals) return;
    let outdated = false;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const answer = await post<{ days: Day[] }>("users/days", { name });
        if (outdated) return;
        setDays(answer.days);
        setProblem("");
      } catch (error) {
        if (outdated) return;
        // If the login has ended, asking for the state says so.
        if (!isLoggedOut(error)) setProblem(explain(error));
        timer = setTimeout(load, RETRY);
      }
    }
    void load();
    return () => {
      outdated = true;
      clearTimeout(timer);
    };
  }, [name, totals]);
  return { days, problem };
}
