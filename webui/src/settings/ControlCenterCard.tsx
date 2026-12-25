import { Input, LITERAL } from "../components/fields";
import { Card } from "../components/layout";
import { LiveForm } from "./LiveForm";
import { Setting } from "./parts";
import type { SettingsNow } from "./useSettings";

const NAMES = ["control_center_host", "control_center_port"] as const;

/** Where the website that watches many proxies is. */
export function ControlCenterCard({ settings }: { settings: SettingsNow }) {
  return (
    <Card
      icon="connect"
      title="Control center"
      note="The separate website that watches all your proxies. Once a minute, this one sends it what you see here: users, who connects to what, traffic and settings, but no passwords. The first time it needs a join code in .env."
      measured
    >
      <LiveForm names={NAMES} settings={settings}>
        {(fields, change) => (
          <>
            <Setting
              id="control-center-host"
              title="IP address or domain"
              note="Without https:// and the port. Leave it empty for none."
            >
              <Input
                id="control-center-host"
                aria-describedby="control-center-host-note"
                placeholder="none"
                maxLength={254}
                inputMode="url"
                value={fields.control_center_host}
                onChange={(event) =>
                  change({ control_center_host: event.currentTarget.value })
                }
                {...LITERAL}
              />
            </Setting>
            <Setting
              id="control-center-port"
              title="Port"
              note="443 is the usual one for HTTPS."
            >
              <Input
                id="control-center-port"
                type="number"
                min={1}
                max={65535}
                required
                aria-describedby="control-center-port-note"
                value={fields.control_center_port}
                onChange={(event) =>
                  change({ control_center_port: event.currentTarget.value })
                }
              />
            </Setting>
          </>
        )}
      </LiveForm>
    </Card>
  );
}
