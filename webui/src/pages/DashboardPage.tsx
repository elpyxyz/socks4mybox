import { memo } from "react";
import { DaysChart } from "../components/DaysChart";
import { Columns, SIDE, Tray } from "../components/layout";
import { Activity } from "../dashboard/Activity";
import { Connect } from "../dashboard/Connect";
import { Connections } from "../dashboard/Connections";
import { Traffic } from "../dashboard/Traffic";
import { Users } from "../dashboard/Users";
import { useProxyStateNow } from "../useProxy";
import type { UserDialogs } from "../useUserDialogs";
import type { Page } from "../useView";

const MINUTE = 60;

/** The whole proxy. A wide screen shows all of it, and a phone the part that is `page`. */
export const DashboardPage = memo(function DashboardPage({
  page,
  dialogs,
}: {
  page: Page;
  dialogs: UserDialogs;
}) {
  const { events, users, days, now } = useProxyStateNow();
  const inLists = page === "now" || page === "activity";
  return (
    <Columns>
      <Tray className="col-span-full" onPhone={page === "now"}>
        <Traffic onPhone />
      </Tray>
      <Tray onPhone={inLists}>
        <Connections onPhone={page === "now"} />
        <DaysChart days={days} now={now} onPhone={page === "activity"} />
        <Activity
          events={events}
          users={users}
          today={Math.floor(now / MINUTE) * MINUTE}
          onPhone={page === "activity"}
        />
      </Tray>
      <Tray className={SIDE} onPhone={!inLists}>
        <Users dialogs={dialogs} onPhone={page === "users"} />
        <Connect onPhone={page === "connect"} />
      </Tray>
    </Columns>
  );
});
