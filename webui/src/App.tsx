import type { ReactNode } from "react";
import { Button, buttonClasses } from "./components/Button";
import { Header } from "./components/Header";
import { Icon, type IconName } from "./components/Icon";
import { Tabs } from "./components/Tabs";
import { Toasts, useToast } from "./components/Toast";
import { duration } from "./format";
import { DashboardPage } from "./pages/DashboardPage";
import { LogInPage } from "./pages/LogInPage";
import { LogsPage } from "./pages/LogsPage";
import { SettingsPage } from "./pages/SettingsPage";
import { SiteMapPage } from "./pages/SiteMapPage";
import { UserPage } from "./pages/UserPage";
import { useBusy } from "./useBusy";
import {
  ProxyContext,
  useProxy,
  useProxyState,
  useProxyStateNow,
  useProxyWhile,
} from "./useProxy";
import { useUserDialogs } from "./useUserDialogs";
import { useView, type View } from "./useView";

export function App() {
  const proxy = useProxyState();
  const view = useView();
  // Until the first answer, index.html shows that the page is loading.
  if (!proxy.asked && view.page !== "sitemap") return null;
  return (
    <ProxyContext value={proxy}>
      <Toasts>
        <Screen view={view} />
      </Toasts>
    </ProxyContext>
  );
}

function Screen({ view }: { view: View }) {
  const { state } = useProxy();
  if (view.page === "sitemap") return <SiteMapPage />;
  return state ? <Pages view={view} /> : <LogInPage />;
}

/** What somebody who is logged in sees. */
function Pages({ view }: { view: View }) {
  const { offline } = useProxy();
  const { now, started, public_address } = useProxyStateNow();
  const { page, user, open } = view;
  const [dialogs, dialog] = useUserDialogs((name) => {
    if (name === user) open("users", { replace: true });
  });
  const away = page === "settings" || page === "logs" || user !== null;

  return (
    <div className="flex min-h-dvh flex-col">
      <Header
        offline={offline}
        status={offline ? "Not answering" : `Running for ${duration(now - started)}`}
        publicAddress={public_address}
      >
        <a className={`${buttonClasses({ look: "quiet" })} ${NARROW}`} href="#sitemap">
          <Label icon="dashboard">Site map</Label>
        </a>
        {/* On a phone, Logs is with the recent activity, and the tabs do the rest. */}
        {page !== "logs" && (
          <Button
            look="quiet"
            className={`${NARROW} max-sm:hidden`}
            onClick={() => open("logs")}
          >
            <Label icon="logs">Logs</Label>
          </Button>
        )}
        <Button
          look="quiet"
          className={`${NARROW} max-sm:hidden`}
          onClick={() => open(away ? "now" : "settings")}
        >
          {away ? (
            <Label icon="dashboard">Dashboard</Label>
          ) : (
            <Label icon="settings">Settings</Label>
          )}
        </Button>
        <LogOut />
      </Header>
      {offline && (
        <p
          role="alert"
          className="mx-(--edge) mb-4 rounded-new-control bg-surface-2 px-[0.9rem] py-[0.6rem] text-warn"
        >
          The proxy is not answering. These are the last known numbers; still trying.
        </p>
      )}
      {/* These two stay, so that what was typed, sorted or folded in them does too. */}
      <Kept shown={!away}>
        <DashboardPage page={page} dialogs={dialogs} />
      </Kept>
      <Kept shown={page === "settings"}>
        <SettingsPage shown={page === "settings"} />
      </Kept>
      {page === "logs" && (
        <main className="flex grow flex-col">
          <LogsPage />
        </main>
      )}
      {user !== null && (
        <main className="flex grow flex-col">
          <UserPage key={user} name={user} followed={view.followed} dialogs={dialogs} />
        </main>
      )}
      <Tabs view={view} />
      {dialog}
    </div>
  );
}

function Kept({ shown, children }: { shown: boolean; children: ReactNode }) {
  return (
    <main hidden={!shown} className="flex grow flex-col">
      <ProxyContext value={useProxyWhile(shown)}>{children}</ProxyContext>
    </main>
  );
}

function LogOut() {
  const { act, leave, latest } = useProxy();
  const toast = useToast();
  const [busy, run] = useBusy();
  const logOut = () =>
    run(async () => {
      const error = await act("logout", {});
      if (!error) leave();
      else if (latest()) toast(`Still logged in. ${error}`);
    });
  return (
    <Button look="quiet" className={NARROW} busy={busy} onClick={() => void logOut()}>
      <Label icon="leave">Log out</Label>
    </Button>
  );
}

/** A button of the header, which keeps only its icon where there is no room for words. */
const NARROW = "max-[960px]:w-(--control) max-[960px]:px-0";

function Label({ icon, children }: { icon: IconName; children: string }) {
  return (
    <>
      <Icon name={icon} />
      <span className="max-[960px]:sr-only">{children}</span>
    </>
  );
}
