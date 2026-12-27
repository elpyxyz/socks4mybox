import { useState } from "react";
import { ExportButton } from "../components/ExportButton";
import { PAGE_CARD, PageHead, Tray } from "../components/layout";
import { ErrorText } from "../components/text";
import { LogsTable } from "../logs/LogsTable";
import { useLogs } from "../logs/useLogs";

/** What the proxy has written to its log. */
export function LogsPage() {
  const { logs, problem } = useLogs();
  const [exportError, setExportError] = useState("");
  return (
    <>
      <PageHead
        title="Logs"
        note="Everything the proxy wrote down, the newest first. It keeps the latest 100 entries of each kind of event."
        actions={
          <ExportButton
            what="logs"
            file="csv"
            label="Download the logs"
            onError={setExportError}
          >
            Download
          </ExportButton>
        }
      />
      <Tray>
        <section aria-label="Entries" className={`@container min-w-0 grow ${PAGE_CARD}`}>
          <ErrorText className="mb-4">{exportError || problem}</ErrorText>
          {logs && <LogsTable logs={logs} />}
        </section>
      </Tray>
    </>
  );
}
