import { useState } from "react";
import { ExportButton } from "../components/ExportButton";
import { Card, Columns, Tray } from "../components/layout";
import { ErrorText } from "../components/text";
import { LogsTable } from "../logs/LogsTable";
import { useLogs } from "../logs/useLogs";

/** What the proxy has written to its log. */
export function LogsPage() {
  const { logs, problem } = useLogs();
  const [exportError, setExportError] = useState("");
  return (
    <Columns className="">
      <Tray>
        <Card
          icon="logs"
          title="Logs"
          note="The latest 100 entries of each kind of event."
          action={
            <ExportButton
              what="logs"
              file="csv"
              label="Download the logs"
              onError={setExportError}
            >
              Download
            </ExportButton>
          }
          measured
        >
          <ErrorText className="mb-4">{exportError || problem}</ErrorText>
          {logs && <LogsTable logs={logs} />}
        </Card>
      </Tray>
    </Columns>
  );
}
