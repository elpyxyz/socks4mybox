import { useEffect, useMemo, useRef } from "react";
import { Button } from "../components/Button";
import { DaysChart } from "../components/DaysChart";
import { LOGO } from "../components/Header";
import { Columns, SIDE, Tray } from "../components/layout";
import { Monogram, Note } from "../components/text";
import { inUse, usageOf } from "../usage";
import { useProxyStateNow } from "../useProxy";
import { Activity } from "../user/Activity";
import { Addresses } from "../user/Addresses";
import { Connections } from "../user/Connections";
import { Totals } from "../user/Totals";
import { useDays } from "../user/useDays";
import type { UserDialogs } from "../useUserDialogs";

interface Props {
  name: string;
  /** Whether a link led here, which is gone now. */
  followed: boolean;
  dialogs: UserDialogs;
}

/** Everything about one user. */
export function UserPage({ name, followed, dialogs }: Props) {
  const state = useProxyStateNow();
  const { now } = state;
  const listed = state.users.includes(name);
  // Someone who was removed, or logs in with Kerberos, is not in the list.
  const usage = usageOf(state, name);
  const connections = state.connections.filter(({ user }) => user === name);
  const events = useMemo(
    () => state.events.filter(({ user }) => user === name),
    [state.events, name],
  );
  const known = listed || !!usage || connections.length > 0;
  const { days, problem } = useDays(name, usage);

  // Go on from the page's heading, not from where the link was.
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (followed) heading.current!.focus();
  }, [followed]);

  return (
    <>
      <div className="flex flex-wrap items-center gap-x-[clamp(0.75rem,2vw,1.25rem)] gap-y-4 px-(--edge) pb-[clamp(1.25rem,2.5vw,1.75rem)] max-sm:pt-2">
        <Monogram
          name={name}
          className={`${LOGO} rounded-[clamp(1rem,4vw,1.5rem)] text-[clamp(1.125rem,5vw,1.5rem)]`}
        />
        <div className="min-w-0 flex-[1_1_12rem]">
          <h2
            ref={heading}
            tabIndex={-1}
            className="text-[clamp(1.625rem,5vw,2.25rem)] leading-[1.15] font-bold wrap-anywhere whitespace-pre-wrap outline-none"
          >
            {name}
          </h2>
          <Note className="text-[clamp(1rem,2.5vw,1.125rem)] leading-[1.35]">
            {known
              ? `${inUse(state, name)}${listed ? "" : ", not in the list of users"}`
              : "There is no user with this name."}
          </Note>
        </div>
        {listed && (
          <div className="flex flex-wrap gap-2 max-sm:flex-[1_0_100%]">
            <Button className="max-sm:grow" onClick={() => dialogs.changePassword(name)}>
              Change password
            </Button>
            <Button look="quiet" onClick={() => dialogs.remove(name)}>
              Remove
            </Button>
          </div>
        )}
      </div>
      {known && (
        <Columns>
          <Tray>
            <Connections connections={connections} now={now} />
            <DaysChart days={days} now={now} />
            <Activity events={events} today={Math.floor(now / 60) * 60} />
          </Tray>
          <Tray className={SIDE}>
            <Totals usage={usage} all={state.usage} days={days} problem={problem} />
            <Addresses connections={connections} events={events} now={now} />
          </Tray>
        </Columns>
      )}
    </>
  );
}
