import { memo } from "react";
import { Beside, Column, PageHead, Tray } from "../components/layout";
import { AccessCard } from "../settings/AccessCard";
import { ControlCenterCard } from "../settings/ControlCenterCard";
import { ExportCard } from "../settings/ExportCard";
import { LimitsCard } from "../settings/LimitsCard";
import { PasswordCard } from "../settings/PasswordCard";
import { RestartCard } from "../settings/RestartCard";
import { useSettings } from "../settings/useSettings";

/** What the proxy and the web UI do. */
export const SettingsPage = memo(function SettingsPage({ shown }: { shown: boolean }) {
  const settings = useSettings(shown);
  return (
    <>
      <PageHead
        title="Settings"
        note="What you save applies at once. Only addresses and memory need a restart, and you are asked before that."
      />
      <Tray>
        <Beside>
          <Column>
            <AccessCard settings={settings} />
            <ControlCenterCard settings={settings} />
            <PasswordCard />
          </Column>
          <Column>
            <RestartCard settings={settings} />
            <LimitsCard settings={settings} />
            <ExportCard />
          </Column>
        </Beside>
      </Tray>
    </>
  );
});
