import { memo } from "react";
import { Columns, Tray } from "../components/layout";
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
    <Columns className="gap-2 max-sm:gap-10 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
      <Tray>
        <AccessCard settings={settings} />
        <ControlCenterCard settings={settings} />
        <PasswordCard />
      </Tray>
      <Tray>
        <RestartCard settings={settings} />
        <LimitsCard settings={settings} />
        <ExportCard />
      </Tray>
    </Columns>
  );
});
