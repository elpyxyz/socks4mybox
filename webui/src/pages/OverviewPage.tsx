import { DaysChart } from "../components/DaysChart";
import { Beside, PageHead, Tray } from "../components/layout";
import { bytes, counted, minuteOf } from "../format";
import { InUse } from "../overview/InUse";
import { Problems } from "../overview/Problems";
import { Traffic } from "../overview/Traffic";
import { whoIsOn } from "../overview/words";
import type { ProxyState } from "../types";
import { useProxy, useProxyStateNow } from "../useProxy";

/** How the proxy is doing, at a glance. */
export function OverviewPage() {
  const { offline } = useProxy();
  const state = useProxyStateNow();
  return (
    <>
      <PageHead
        title={offline ? "What the proxy last reported" : whoIsOn(state)}
        note={moved(state)}
      />
      <Tray>
        <Traffic />
        <Beside>
          <InUse />
          <Problems events={state.events} users={state.users} today={minuteOf(state.now)} />
        </Beside>
        <DaysChart days={state.days} now={state.now} />
      </Tray>
    </>
  );
}

function moved({ sent, received, opened }: ProxyState): string {
  if (!opened) return "Nothing has gone through it since it started.";
  return `${bytes(sent + received)} went through it in ${counted(opened, "connection")} since it started.`;
}
