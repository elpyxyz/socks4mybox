import type { ChangeEvent } from "react";
import { Card } from "../components/layout";
import { LiveForm } from "./LiveForm";
import { InputSetting } from "./parts";
import type { SettingsNow } from "./useSettings";

const NAMES = ["connections_per_user", "connections_in_total", "wrong_passwords"] as const;

/** How much one can do. */
export function LimitsCard({ settings }: { settings: SettingsNow }) {
  const most = settings.answer?.most_connections;
  return (
    <Card icon="total" title="Limits">
      <LiveForm names={NAMES} settings={settings}>
        {(fields, change) => {
          const number = (name: (typeof NAMES)[number]) => ({
            type: "number",
            required: true,
            value: fields[name],
            onChange: (event: ChangeEvent<HTMLInputElement>) =>
              change({ [name]: event.currentTarget.value }),
          });
          return (
            <>
              <InputSetting
                id="per-user"
                title="Connections per user"
                note="How many one user can have open at once."
                min={1}
                max={most}
                {...number("connections_per_user")}
              />
              <InputSetting
                id="in-total"
                title="Connections in total"
                note={
                  <>
                    For all users together.{" "}
                    {most && `${most} is the most the proxy has memory for.`}
                  </>
                }
                min={1}
                max={most}
                {...number("connections_in_total")}
              />
              <InputSetting
                id="wrong-passwords"
                title="Wrong passwords a minute"
                note="After this many from one address, it has to wait, in the proxy and in this web UI. Long passwords may be tried ten times as often."
                min={3}
                max={100}
                {...number("wrong_passwords")}
              />
            </>
          );
        }}
      </LiveForm>
    </Card>
  );
}
