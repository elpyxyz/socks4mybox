import { Input } from "../components/fields";
import { Card } from "../components/layout";
import { LiveForm } from "./LiveForm";
import { Setting } from "./parts";
import type { SettingsNow } from "./useSettings";

const NAMES = ["connections_per_user", "connections_in_total", "wrong_passwords"] as const;

/** How much one can do. */
export function LimitsCard({ settings }: { settings: SettingsNow }) {
  const most = settings.answer?.most_connections;
  return (
    <Card icon="total" title="Limits">
      <LiveForm names={NAMES} settings={settings}>
        {(fields, change) => {
          const number = (
            id: string,
            name: (typeof NAMES)[number],
            min: number,
            max?: number,
          ) => (
            <Input
              id={id}
              type="number"
              min={min}
              max={max}
              required
              aria-describedby={`${id}-note`}
              value={fields[name]}
              onChange={(event) => change({ [name]: event.currentTarget.value })}
            />
          );
          return (
            <>
              <Setting
                id="per-user"
                title="Connections per user"
                note="How many one user can have open at once."
              >
                {number("per-user", "connections_per_user", 1, most)}
              </Setting>
              <Setting
                id="in-total"
                title="Connections in total"
                note={
                  <>
                    For all users together.{" "}
                    {most && `${most} is the most the proxy has memory for.`}
                  </>
                }
              >
                {number("in-total", "connections_in_total", 1, most)}
              </Setting>
              <Setting
                id="wrong-passwords"
                title="Wrong passwords a minute"
                note="After this many from one address, it has to wait, in the proxy and in this web UI. Long passwords may be tried ten times as often."
              >
                {number("wrong-passwords", "wrong_passwords", 3, 100)}
              </Setting>
            </>
          );
        }}
      </LiveForm>
    </Card>
  );
}
