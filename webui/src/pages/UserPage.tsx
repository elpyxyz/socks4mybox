import { useEffect, useMemo, useRef } from "react";
import { Button } from "../components/Button";
import { DaysChart } from "../components/DaysChart";
import { Beside, Column, PageHead, Tray } from "../components/layout";
import { Monogram } from "../components/text";
import { minuteOf } from "../format";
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
      <PageHead
        mark={
          <Monogram
            name={name}
            className="size-16 rounded-[1.25rem] text-[1.375rem] max-sm:size-14"
          />
        }
        title={name}
        titleRef={heading}
        note={
          known
            ? `${inUse(state, name)}${listed ? "" : ", not in the list of users"}`
            : "There is no user with this name."
        }
        actions={
          listed && (
            <>
              <Button onClick={() => dialogs.changePassword(name)}>Change password</Button>
              <Button look="quiet" onClick={() => dialogs.remove(name)}>
                Remove
              </Button>
            </>
          )
        }
      />
      {known && (
        <Tray>
          <Beside aside>
            <Column>
              <Connections connections={connections} now={now} />
              <DaysChart days={days} now={now} />
              <Activity events={events} today={minuteOf(now)} />
            </Column>
            <Column>
              <Totals usage={usage} all={state.usage} days={days} problem={problem} />
              <Addresses connections={connections} events={events} now={now} />
            </Column>
          </Beside>
        </Tray>
      )}
    </>
  );
}
