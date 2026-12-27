import { useState } from "react";
import { ExportButton } from "../components/ExportButton";
import { Card } from "../components/layout";
import { ErrorText, Note } from "../components/text";

const EXPORTS = [
  {
    what: "database",
    file: "db",
    title: "Database",
    note: "A backup in one SQLite file: users with scrambled passwords, settings, activity, logs and traffic. The web UI’s password is left out.",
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
            <ExportButton
              what={what}
              file={file}
              label={`Export: ${title}`}
              size="small"
              onError={setError}
            >
              Export
            </ExportButton>
          </li>
        ))}
      </ul>
      <ErrorText>{error}</ErrorText>
    </Card>
  );
}
