import { Input, LITERAL } from "../components/fields";
import { Card } from "../components/layout";
import { LiveForm } from "./LiveForm";
import { Choice, Setting } from "./parts";
import type { SettingsNow } from "./useSettings";

const NAMES = ["control_center_host", "control_center_port", "control_center_report"] as const;

/** Where the website that watches many proxies is. */
export function ControlCenterCard({ settings }: { settings: SettingsNow }) {
  return (
    <Card
      icon="connect"
      title="Control center"
      note="The separate website that watches all your proxies. This one reports to it once a minute. The first time it needs a join code in .env."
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
            <Choice
              id="control-center-report"
              name="control_center_report"
              title="What to send"
              note="Everything is what you see here: users, who connects to what, traffic and settings, but no passwords. Totals are numbers for the whole proxy, without names, addresses or sites."
              value={fields.control_center_report}
              onChange={(control_center_report) => change({ control_center_report })}
              options={{ all: "Everything", totals: "Only totals" }}
            />
          </>
        )}
      </LiveForm>
    </Card>
  );
}
