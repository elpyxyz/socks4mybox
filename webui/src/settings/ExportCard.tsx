import { useState } from "react";
import { explain, getFile, isLoggedOut } from "../api";
import { Button } from "../components/Button";
import { Icon } from "../components/Icon";
import { Card } from "../components/layout";
import { ErrorText, Note } from "../components/text";
import { useBusy } from "../useBusy";
import { useProxy } from "../useProxy";

const EXPORTS = [
  {
    what: "database",
    file: "db",
    title: "Database",
    note: "A backup in one SQLite file: users with scrambled passwords, settings, activity and traffic. The web UI’s password is left out.",
  },
  {
    what: "activity",
    file: "csv",
    title: "Recent activity",
    note: "The latest 100 connections, failures and logins, as a CSV table.",
  },
  {
    what: "traffic",
    file: "csv",
    title: "Traffic",
    note: "By day and user for up to one year, as a CSV table.",
  },
];

/** Have the browser save what the proxy exports. */
async function download(what: string, file: string) {
  const url = URL.createObjectURL(await getFile(`export/${what}`));
  const day = new Date().toLocaleDateString("sv"); // as in 2026-12-24
  const link = document.createElement("a");
  link.href = url;
  link.download = `socks4mybox-${what}-${day}.${file}`;
  link.click();
  // Not at once, as some browsers only start reading it later.
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export function ExportCard() {
  const [error, setError] = useState("");
  return (
    <Card icon="export" title="Export">
      <ul>
        {EXPORTS.map(({ what, file, title, note }) => (
          <li
            key={what}
            className="flex flex-wrap items-center gap-x-4 gap-y-3 border-t border-border py-4 first:border-t-0 first:pt-0 last:pb-0"
          >
            <div className="flex-[1_1_12rem]">
              <h3 className="leading-[1.4] font-semibold">{title}</h3>
              <Note>{note}</Note>
            </div>
            <ExportButton what={what} file={file} title={title} onError={setError} />
          </li>
        ))}
      </ul>
      <ErrorText>{error}</ErrorText>
    </Card>
  );
}

interface ButtonProps {
  what: string;
  file: string;
  title: string;
  onError: (error: string) => void;
}

function ExportButton({ what, file, title, onError }: ButtonProps) {
  const { leave } = useProxy();
  const [busy, run] = useBusy();
  const start = () =>
    run(async () => {
      onError("");
      try {
        await download(what, file);
      } catch (error) {
        if (isLoggedOut(error)) leave();
        else onError(explain(error));
      }
    });
  return (
    <Button
      look="quiet"
      size="small"
      busy={busy}
      aria-label={`Export: ${title}`}
      onClick={() => void start()}
    >
      <Icon name="export" />
      Export
    </Button>
  );
}
