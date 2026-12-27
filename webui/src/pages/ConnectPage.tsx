import { useState, type ReactNode } from "react";
import { Button } from "../components/Button";
import { Command } from "../components/Command";
import { CopyButton } from "../components/CopyButton";
import { Icon } from "../components/Icon";
import { Beside, Card, FACT, PageHead, Tray } from "../components/layout";
import { Note } from "../components/text";
import { useBusy } from "../useBusy";
import { useProxy, useProxyStateNow } from "../useProxy";

const LINK =
  "underline decoration-border underline-offset-[0.2em] hover:text-accent hover:decoration-current";

/** What to type into a program so that it uses the proxy. */
export function ConnectPage() {
  const { port, users, needs_login, local } = useProxyStateNow();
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
    <>
      <PageHead
        title="Connect a program"
        note="Look for “proxy” in the settings of the program or of the whole device, choose SOCKS5, and enter what is below."
      />
      <Tray>
        <Beside>
          <Card icon="connect" title="What to enter">
            <dl className="border-b border-border">
              <Fact name="Type" value="SOCKS5" />
              <Fact name="Server" value={server}>
                <CopyButton label="Copy the server" text={() => server} />
              </Fact>
              <Fact name="Port" value={port}>
                <CopyButton label="Copy the port" text={() => String(port)} />
              </Fact>
              <Fact
                name="Login"
                value={
                  needs_login ? (
                    <>
                      The name and password of one of the{" "}
                      <a className={LINK} href="#users">
                        users
                      </a>
                    </>
                  ) : local ? (
                    "Not needed on the proxy’s machine"
                  ) : (
                    "Not needed"
                  )
                }
              />
            </dl>
          </Card>
          <Card
            icon="now"
            title="Try it"
            note={`Run this in a terminal${needs_login ? ". It asks for the password" : ""}. If the proxy works, you see the code of a small web page.`}
          >
            <Command parts={command} />
          </Card>
        </Beside>
        <Card icon="ports" title="From outside your network">
          <Note id="public-note" className="mb-4 max-w-[46rem]">
            This is where the internet sees the proxy’s machine, asked of a service outside
            while this page is open. Others reach the proxy there only once your router sends
            the port on.
          </Note>
          <dl className="border-b border-border">
            <PublicAddress />
          </dl>
        </Card>
      </Tray>
    </>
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
  const { act } = useProxy();
  const { public_address: found, public_address_failed: failed } = useProxyStateNow();
  const [error, setError] = useState("");
  const [busy, run] = useBusy();
  const problem = error || (failed ? "Not found" : "");

  const lookUp = () =>
    run(async () => {
      setError(await act("public-address", { again: true }));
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
        <Icon name="refresh" />
        Look up again
      </Button>
    </div>
  );
}
