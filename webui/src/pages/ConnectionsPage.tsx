import { memo } from "react";
import { openCount } from "../components/connections";
import { PageHead, Tray } from "../components/layout";
import { Activity } from "../connections/Activity";
import { Connections } from "../connections/Connections";
import { minuteOf } from "../format";
import { useProxyStateNow } from "../useProxy";

/** What goes through the proxy now, and what did before. */
export const ConnectionsPage = memo(function ConnectionsPage() {
  const { connections, events, users, now } = useProxyStateNow();
  return (
    <>
      <PageHead
        title={openCount(connections.length)}
        note="A connection is one line from a program, through the proxy, to one site. Opening a single web page often makes several."
      />
      <Tray>
        <Connections />
        <Activity events={events} users={users} today={minuteOf(now)} />
      </Tray>
    </>
  );
});
