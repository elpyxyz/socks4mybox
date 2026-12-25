import { useState, type ReactNode } from "react";
import { explain, isLoggedOut, post } from "../api";
import { Button } from "../components/Button";
import { Command } from "../components/Command";
import { CopyButton } from "../components/CopyButton";
import { Icon } from "../components/Icon";
import { Card, FACT } from "../components/layout";
import { Note } from "../components/text";
import { useBusy } from "../useBusy";
import { useProxy, useProxyStateNow } from "../useProxy";

/** What to type into a program so that it uses the proxy. */
export function Connect({ onPhone }: { onPhone: boolean }) {
  const { port, users, needs_login } = useProxyStateNow();
  const host = location.hostname;
  const server = host.replace(/^\[|\]$/g, "");
  const [first = ""] = users;
  // A name with other characters would need quotes, which differ between shells.
  const user = /^[\w.-]+$/.test(first) ? first : "USERNAME";
  // On one line, so that it works in any shell.
  const command = [
    "curl",
    "--proxy",
    `socks5h://${host}:${port}`,
    ...(needs_login || users.length ? ["--proxy-user", user] : []),
    "https://example.com",
  ];

  return (
    <Card icon="connect" title="Connect a program" onPhone={onPhone}>
      <dl className="mb-4 border-b border-border">
        <Fact name="Type" value="SOCKS5" />
        <Fact name="Server" value={server}>
          <CopyButton label="Copy the server" text={() => server} />
        </Fact>
        <Fact name="Port" value={port}>
          <CopyButton label="Copy the port" text={() => String(port)} />
        </Fact>
        <PublicAddress />
      </dl>
      <Note id="public-note">
        Where the internet sees this machine, asked of a service outside while this page is
        open. Others reach the proxy there only once your router sends the port on.
      </Note>
      <Note className="mb-[0.6rem]">
        Or try it with curl{needs_login && ", which asks for the password"}:
      </Note>
      <Command parts={command} />
    </Card>
  );
}

interface FactProps {
  name: string;
  value: ReactNode;
  /** A button at the end. */
  children?: ReactNode;
}

function Fact({ name, value, children }: FactProps) {
  return (
    <div className={FACT}>
      <dt className="w-20 flex-none text-text-muted">{name}</dt>
      <dd className="min-w-0 grow wrap-anywhere">{value}</dd>
      {children}
    </div>
  );
}

/** The address others reach this machine at. The proxy looks it up now and then, and at
    once when asked. */
function PublicAddress() {
  const { refresh, leave } = useProxy();
  const { public_address: found, public_address_failed: failed } = useProxyStateNow();
  const [error, setError] = useState("");
  const [busy, run] = useBusy();
  const problem = error || (failed ? "Not found" : "");

  const lookUp = () =>
    run(async () => {
      try {
        await post("public-address", { again: true });
        setError("");
        await refresh();
      } catch (error) {
        if (isLoggedOut(error)) leave();
        setError(explain(error));
      }
    });

  return (
    // The address can be long, so its button drops below where it has to.
    <div className={`${FACT} flex-wrap py-[0.35rem]`}>
      <dt className="w-20 flex-none text-text-muted">Public IP</dt>
      <dd
        className={`min-w-0 flex-[1_1_9rem] wrap-anywhere ${!found && problem ? "text-bad" : ""}`}
      >
        {found || problem || "Looking it up…"}
      </dd>
      <Button
        look="quiet"
        size="small"
        busy={busy}
        aria-label="Look up the public IP address again"
        aria-describedby="public-note"
        onClick={() => void lookUp()}
      >
        <Icon name="connect" />
        Look up again
      </Button>
    </div>
  );
}
