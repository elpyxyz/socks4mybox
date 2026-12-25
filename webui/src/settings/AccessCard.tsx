import { LITERAL, TextArea } from "../components/fields";
import { Card } from "../components/layout";
import { LiveForm } from "./LiveForm";
import { Choice, InputSetting, Setting } from "./parts";
import type { SettingsNow } from "./useSettings";

const NAMES = ["anonymous", "private_network", "block_networks", "udp_address"] as const;

/** Who can use the proxy, and what they can reach through it. */
export function AccessCard({ settings }: { settings: SettingsNow }) {
  const { answer } = settings;
  return (
    <Card
      icon="shield"
      title="Access"
      note="Applies as soon as you save, to connections opened from then on."
      measured
    >
      <LiveForm
        names={NAMES}
        settings={settings}
        confirm={({ anonymous }, { settings, local }) => {
          if (anonymous !== "anyone" || settings.anonymous === "anyone") return undefined;
          const warning = local
            ? "Only this machine can reach the proxy now. If you open it to others later, they need no login either."
            : "Other machines can reach the proxy, so anyone who finds it can use your internet connection. What they do looks like it comes from you.";
          return {
            title: "Let anyone in without a login?",
            button: "Let anyone in",
            consequences: [warning],
          };
        }}
      >
        {(fields, change) => (
          <>
            <Choice
              id="anonymous"
              name="anonymous"
              title="Use without a login"
              note={
                <>
                  Users can always log in as well.{" "}
                  {answer?.local === false &&
                    "Other machines can reach the proxy now, so “this machine only” lets nobody in without a login."}
                </>
              }
              value={fields.anonymous}
              onChange={(anonymous) => change({ anonymous })}
              options={{
                local: "On this machine only",
                anyone: "From any machine",
                never: "Never, always log in",
              }}
            />
            <Choice
              id="private-network"
              name="private_network"
              title="Your own network"
              note="Whether programs can also reach this machine, your router and other computers on its network."
              value={fields.private_network}
              onChange={(private_network) => change({ private_network })}
              options={{ block: "Blocked, internet only", allow: "Allowed" }}
            />
            <Setting
              id="block-networks"
              title="Blocked addresses"
              note="Programs never reach these, one address or network per line. If this machine or your router has a public IP address, add it here."
            >
              <TextArea
                id="block-networks"
                rows={3}
                aria-describedby="block-networks-note"
                value={fields.block_networks}
                onChange={(event) => change({ block_networks: event.currentTarget.value })}
                {...LITERAL}
              />
            </Setting>
            <InputSetting
              id="udp-address"
              title="Address for UDP"
              note="The IP address programs reach this machine at. Change it only if TCP works from another machine but UDP does not."
              value={fields.udp_address}
              onChange={(event) => change({ udp_address: event.currentTarget.value })}
              {...LITERAL}
            />
          </>
        )}
      </LiveForm>
    </Card>
  );
}
