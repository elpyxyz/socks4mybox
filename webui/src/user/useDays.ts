import { useEffect, useState } from "react";
import { post } from "../api";
import type { Day, Usage } from "../types";

const NO_DAYS: Day[] = [];

/** All days of the last year on which the user had traffic. Asks for them again when
    `usage` has changed. */
export function useDays(name: string, usage: Usage | undefined): Day[] {
  const [days, setDays] = useState(NO_DAYS);
  const totals = JSON.stringify(usage);
  useEffect(() => {
    if (!totals) return;
    let outdated = false;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const answer = await post<{ days: Day[] }>("users/days", { name });
        if (!outdated) setDays(answer.days);
      } catch {
        // If the login has ended, asking for the state says so.
        if (!outdated) timer = setTimeout(load, 1000);
      }
    }
    void load();
    return () => {
      outdated = true;
      clearTimeout(timer);
    };
  }, [name, totals]);
  return days;
}
