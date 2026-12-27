import { memo, useLayoutEffect, useRef, useState } from "react";
import { Button } from "../components/Button";
import { ExportButton } from "../components/ExportButton";
import { Icon, type IconName } from "../components/Icon";
import { Card, Columns as PageColumns, Tray } from "../components/layout";
import { Cell, Row, Table } from "../components/Table";
import { ErrorText, Note } from "../components/text";
import { dateTime } from "../format";
import { comparing, useSwitched, type Columns } from "../sorting";
import type { LogEntry } from "../types";
import { useLogs } from "../useLogs";

/** How many rows there are at first, and how many more each time. */
const ROWS = 100;

const SEVERITIES: Record<
  LogEntry["severity"],
  { name: string; icon: IconName; color: string; rank: number }
> = {
  info: { name: "Info", icon: "info", color: "text-text-muted", rank: 0 },
  warning: { name: "Warning", icon: "warning", color: "text-warn", rank: 1 },
  error: { name: "Error", icon: "error", color: "text-bad", rank: 2 },
};

const COLUMNS: Columns<LogEntry> = {
  severity: {
    name: "Severity",
    kind: "word",
    order: { number: (e) => SEVERITIES[e.severity].rank },
  },
  event: { name: "Event", kind: "word", order: { text: (e) => e.event } },
  user: { name: "User", kind: "word", order: { text: (e) => e.user ?? "" } },
  time: { name: "Date and time", kind: "word", order: { number: (e) => e.time } },
  what: { name: "What happened", kind: "line", order: { text: (e) => e.message } },
};

/** What the proxy has written to its log. */
export function LogsPage() {
  const { logs, problem } = useLogs();
  const [exportError, setExportError] = useState("");
  return (
    <PageColumns className="">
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
    </PageColumns>
  );
}

const LogsTable = memo(function LogsTable({ logs }: { logs: LogEntry[] }) {
  const [sorting, setSorting] = useState({ by: "time", up: false });
  const [most, setMost] = useState(ROWS);
  const [expanded, expand] = useSwitched(logs.map(({ id }) => id));
  if (logs.length === 0) return <Note>Nothing has been logged yet.</Note>;
  // Entries of the same severity or event stay in the order they came in, newest first.
  const rows = logs.toSorted(comparing(COLUMNS, sorting)).slice(0, most);
  return (
    <>
      <Table columns={COLUMNS} sorting={sorting} onSort={setSorting} tools>
        {rows.map((entry) => (
          <LogRow
            key={entry.id}
            entry={entry}
            expanded={expanded.has(entry.id)}
            onExpand={() => expand(entry.id)}
          />
        ))}
      </Table>
      {logs.length > most && (
        <Button look="quiet" className="mt-5 self-center" onClick={() => setMost(most + ROWS)}>
          Show more
        </Button>
      )}
    </>
  );
});

interface RowProps {
  entry: LogEntry;
  expanded: boolean;
  onExpand: () => void;
}

/** One line. If what happened does not fit on it, a button shows the rest. */
function LogRow({ entry, expanded, onExpand }: RowProps) {
  const { severity, event, user, time, message } = entry;
  const missing = message.trim() === "";
  const { name, icon, color } = SEVERITIES[severity];
  const text = useRef<HTMLSpanElement>(null);
  const cut = useCut(text, !expanded);
  return (
    <Row className={missing ? "missing" : ""}>
      <Cell kind="word">
        <span title={name} className={color}>
          <Icon name={icon} className="inline size-[1.35em] align-[-0.3em]" />
          <span className="sr-only">{name}</span>
        </span>
      </Cell>
      <Cell kind="word" className="title">
        {event}
      </Cell>
      <Cell kind="word" className="own-line">
        {user && (
          <span title={user} className="block max-w-40 truncate">
            {user}
          </span>
        )}
      </Cell>
      <Cell kind="word" className="own-line">
        {dateTime(time)}
      </Cell>
      <Cell kind="line">
        <span
          ref={text}
          className={`block ${expanded ? "wrap-anywhere whitespace-normal" : "truncate"}`}
        >
          {missing ? "No message" : message}
        </span>
      </Cell>
      <Cell kind="tools">
        {(cut || expanded) && (
          <Button
            look="quiet"
            size="small"
            className="min-w-23"
            aria-label={`${expanded ? "Collapse" : "Expand"}: ${event}, ${dateTime(time)}`}
            aria-expanded={expanded}
            onClick={onExpand}
          >
            {expanded ? "Collapse" : "Expand"}
          </Button>
        )}
      </Cell>
    </Row>
  );
}

/** Whether a text on one line is longer than the room it has, as last seen when it was
    on `oneLine`. */
function useCut(text: React.RefObject<HTMLElement | null>, oneLine: boolean) {
  const [cut, setCut] = useState(false);
  useLayoutEffect(() => {
    const element = text.current;
    if (!element || !oneLine) return;
    const measure = () => setCut(element.scrollWidth > element.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [text, oneLine]);
  return cut;
}
