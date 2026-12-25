// What to know before restarting with other settings.

import type { ReactNode } from "react";
import type { DockerSettings, SettingsAnswer } from "../types";

const isLoopback = (host: string) => /^(127\.|\[?::1\]?$)/.test(host);
const isEveryAddress = (host: string) => /^(0\.0\.0\.0|\[?::\]?)$/.test(host);

const link = (url: string) => (
  <a className="underline" href={url}>
    {url}
  </a>
);

/** Whether the web UI is somewhere else with these settings. */
export const moves = (values: DockerSettings, now: DockerSettings) =>
  (["UI_DOMAIN", "UI_BIND", "UI_PORT"] as const).some((name) => values[name] !== now[name]);

/** Where the web UI is with these settings, as text or a link. */
export function address(values: DockerSettings, now: DockerSettings): ReactNode {
  const { UI_DOMAIN, UI_BIND, UI_PORT } = values;
  if (UI_DOMAIN) return link(`https://${UI_DOMAIN}`);
  if (isLoopback(UI_BIND)) return `http://localhost:${UI_PORT} on the proxy’s machine`;
  if (!isEveryAddress(UI_BIND)) return link(`http://${UI_BIND}:${UI_PORT}`);
  // The domain may no longer lead anywhere without its HTTPS.
  if (location.hostname === now.UI_DOMAIN)
    return `http:// and the machine’s address, port ${UI_PORT}`;
  return link(`http://${location.hostname}:${UI_PORT}`);
}

/** One text for each. `users` is how many the proxy has. */
export function consequences(
  values: DockerSettings,
  { docker: now, settings }: SettingsAnswer,
  users: number,
): ReactNode[] {
  const found: ReactNode[] = [];
  const wasLocal = isLoopback(now.SOCKS_BIND);
  const isLocal = isLoopback(values.SOCKS_BIND);
  if (wasLocal && !isLocal) {
    const nobody = users
      ? ""
      : " There is no user yet, so nobody can use it until you add one.";
    const login =
      settings.anonymous === "anyone"
        ? "It needs no login, so anyone who finds it can use it."
        : `Every program needs a login, also on this machine.${nobody}`;
    found.push(`Other machines can reach the proxy. ${login}`);
  } else if (!wasLocal && isLocal) {
    found.push("Programs on other machines can no longer use the proxy.");
  }
  if (values.SOCKS_PORT !== now.SOCKS_PORT)
    found.push(`Programs that use the proxy have to be set to port ${values.SOCKS_PORT}.`);
  if (isLoopback(now.UI_BIND) && !isLoopback(values.UI_BIND))
    found.push(
      "Other machines can open this web UI over plain HTTP, where others on the network can read its password. With a domain it uses HTTPS.",
    );
  if (values.UI_DOMAIN && values.UI_DOMAIN !== now.UI_DOMAIN)
    found.push("Everyone can open the web UI’s login page, so it needs a long password.");
  if (moves(values, now))
    found.push(
      <>
        Log in again at {address(values, now)}. If that does not open, change it back in the
        .env file on the machine and run ./deploy/run.sh there.
      </>,
    );
  return found;
}
