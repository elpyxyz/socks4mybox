import type { ReactNode } from "react";
import { Brand } from "./components/Brand";
import { Menu } from "./components/Menu";
import { Toasts } from "./components/Toast";
import { duration } from "./format";
import { ConnectionsPage } from "./pages/ConnectionsPage";
import { ConnectPage } from "./pages/ConnectPage";
import { LogInPage } from "./pages/LogInPage";
import { LogsPage } from "./pages/LogsPage";
import { OverviewPage } from "./pages/OverviewPage";
import { SettingsPage } from "./pages/SettingsPage";
import { SiteMapPage } from "./pages/SiteMapPage";
import { UserPage } from "./pages/UserPage";
import { UsersPage } from "./pages/UsersPage";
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
  const { now, started, public_address, connections, users } = useProxyStateNow();
  const { page, user, followed, replaceWith } = view;
  const [dialogs, dialog] = useUserDialogs((name) => {
    if (name === user) replaceWith("users");
  });

  return (
    <div className="mx-auto flex max-w-[104rem] max-sm:flex-col">
      <Menu page={page} counts={{ connections: connections.length, users: users.length }}>
        <Brand
          offline={offline}
          status={offline ? "Not answering" : `Running for ${duration(now - started)}`}
          publicAddress={public_address}
          shrinks
        />
      </Menu>
      <div className="flex min-h-dvh min-w-0 grow flex-col px-(--edge) pt-10 pb-10 max-sm:min-h-0 max-sm:pt-4 max-sm:pb-[calc(2.5rem+var(--tabs)+env(safe-area-inset-bottom))] sm:pl-4">
        {offline && (
          <p
            role="alert"
            className="mb-6 rounded-new-control bg-surface-2 px-[0.9rem] py-[0.6rem] text-warn"
          >
            The proxy is not answering. These are the last known numbers; still trying.
          </p>
        )}
        {/* These two stay, so that what was typed, sorted or folded in them does too. */}
        <Kept shown={page === "connections"}>
          <ConnectionsPage />
        </Kept>
        <Kept shown={page === "settings"}>
          <SettingsPage shown={page === "settings"} />
        </Kept>
        {page === "overview" && (
          <Main>
            <OverviewPage />
          </Main>
        )}
        {page === "users" && (
          <Main>
            <UsersPage dialogs={dialogs} />
          </Main>
        )}
        {page === "connect" && (
          <Main>
            <ConnectPage />
          </Main>
        )}
        {page === "logs" && (
          <Main>
            <LogsPage />
          </Main>
        )}
        {user !== null && (
          <Main>
            <UserPage key={user} name={user} followed={followed} dialogs={dialogs} />
          </Main>
        )}
      </div>
      {dialog}
    </div>
  );
}

function Main({ shown = true, children }: { shown?: boolean; children: ReactNode }) {
  return (
    <main hidden={!shown} className="flex grow flex-col">
      {children}
    </main>
  );
}

function Kept({ shown, children }: { shown: boolean; children: ReactNode }) {
  return (
    <Main shown={shown}>
      <ProxyContext value={useProxyWhile(shown)}>{children}</ProxyContext>
    </Main>
  );
}
