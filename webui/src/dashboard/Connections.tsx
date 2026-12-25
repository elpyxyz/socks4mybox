import { Fragment, useState } from "react";
import { Button } from "../components/Button";
import { Disconnect } from "../components/Disconnect";
import { Card } from "../components/layout";
import { Anonymous, ANONYMOUS, NO_LOGIN, ownerOf, OwnerRow } from "../components/people";
import { Cell, Row, Table } from "../components/Table";
import { Note } from "../components/text";
import { bytes, clock, counted, duration, rate, target, withoutPort } from "../format";
import { comparing, grouped, useSwitched, type Columns } from "../sorting";
import type { Connection } from "../types";
import { useProxyStateNow } from "../useProxy";

const openCount = (count: number) =>
  `${count ? counted(count, "connection") : "No connections"} open`;

/** The columns; how long a connection has been open depends on the time. */
const columnsAt = (now: number): Columns<Connection> => ({
  from: { name: "From", kind: "main", order: { text: (c) => c.client } },
  to: { name: "To", kind: "text", order: { text: (c) => c.host || c.ip } },
  time: { name: "Connection time", kind: "number", order: { number: (c) => now - c.started } },
  down: { name: "Down", kind: "number", order: { number: (c) => c.received } },
  up: { name: "Up", kind: "number", order: { number: (c) => c.sent } },
  speed: {
    name: "Avg. speed",
    kind: "number",
    order: { number: (c) => (c.received + c.sent) / age(c, now) },
  },
});

/** Under a second, an average says little and jumps about. */
const age = ({ started }: Connection, now: number) => Math.max(1, now - started);

/** The open connections, by user. */
export function Connections({ onPhone }: { onPhone: boolean }) {
  const { connections, now } = useProxyStateNow();
  // The newest has been open for the least time, so this puts it first.
  const [sorting, setSorting] = useState({ by: "time", up: true });
  const columns = columnsAt(now);
  const groups = grouped(connections, ownerOf, comparing(columns, sorting));
  const [folded, fold] = useSwitched(groups.map(({ key }) => key));
  const [detailed, detail] = useSwitched(connections.map(({ id }) => id));

  return (
    <Card icon="now" title={openCount(connections.length)} measured onPhone={onPhone}>
      {connections.length === 0 ? (
        <Note className="max-w-136">
          Programs that use the proxy show up here while they are connected.
        </Note>
      ) : (
        <Table columns={columns} sorting={sorting} onSort={setSorting} tools>
          {groups.map(({ key, items }) => (
            <Fragment key={key}>
              <Owner
                items={items}
                now={now}
                folded={folded.has(key)}
                onFold={() => fold(key)}
              />
              {!folded.has(key) &&
                items.map((connection) => (
                  <ConnectionRows
                    key={connection.id}
                    connection={connection}
                    now={now}
                    detailed={detailed.has(connection.id)}
                    onDetail={() => detail(connection.id)}
                  />
                ))}
            </Fragment>
          ))}
        </Table>
      )}
    </Card>
  );
}

interface OwnerProps {
  items: Connection[];
  now: number;
  folded: boolean;
  onFold: () => void;
}

function Owner({ items, now, folded, onFold }: OwnerProps) {
  const total = (key: "sent" | "received") => items.reduce((sum, c) => sum + c[key], 0);
  const oldest = Math.max(...items.map(({ started }) => now - started));
  return (
    <OwnerRow
      first={items[0]!}
      noun="connections"
      count={counted(items.length, "connection")}
      folded={folded}
      onFold={onFold}
    >
      <Cell kind="text" />
      <Figures time={oldest} received={total("received")} sent={total("sent")} />
    </OwnerRow>
  );
}

function Figures({ time, received, sent }: { time: number; received: number; sent: number }) {
  return (
    <>
      <Cell kind="number" label="Connection time">
        {duration(time)}
      </Cell>
      <Cell kind="number" label="Down">
        {bytes(received)}
      </Cell>
      <Cell kind="number" label="Up">
        {bytes(sent)}
      </Cell>
      <Cell kind="number" label="Avg. speed">
        {rate((received + sent) / Math.max(1, time))}
      </Cell>
    </>
  );
}

interface ConnectionProps {
  connection: Connection;
  now: number;
  detailed: boolean;
  onDetail: () => void;
}

function ConnectionRows({ connection, now, detailed, onDetail }: ConnectionProps) {
  const { id, client, user, host, ip, started, received, sent } = connection;
  const detailsId = `connection-${id}`;
  return (
    <>
      <Row className="motion-safe:animate-appear">
        <Cell kind="main" label="From">
          <span>{withoutPort(client)}</span>
          <small>{user ?? <Anonymous />}</small>
        </Cell>
        <Cell kind="text" label="To">
          <span>{host || "Nothing yet"}</span>
          <small>{ip === host ? "" : ip}</small>
        </Cell>
        <Figures time={now - started} received={received} sent={sent} />
        <Cell kind="tools">
          <Button
            size="small"
            aria-label={`Details of ${target(connection)}`}
            aria-expanded={detailed}
            aria-controls={detailed ? detailsId : undefined}
            onClick={onDetail}
          >
            Details
          </Button>
        </Cell>
      </Row>
      {detailed && <Details id={detailsId} connection={connection} now={now} />}
    </>
  );
}

function Details({
  id,
  connection,
  now,
}: {
  id: string;
  connection: Connection;
  now: number;
}) {
  const { client, user, host, ip, port, udp, started, received, sent } = connection;
  const open = age(connection, now);
  const facts = {
    "Program’s address": client,
    User: user ?? `${ANONYMOUS} (${NO_LOGIN.toLowerCase()})`,
    Opened: clock(started, now),
    "Domain name": ip === host ? "Not sent by the program" : host,
    "IP address": ip || "Not known yet",
    "Port and protocol": port ? `${port}, ${udp ? "UDP" : "TCP"}` : "UDP",
    "Avg. speed down": rate(received / open),
    "Avg. speed up": rate(sent / open),
  };
  return (
    <tr role="row" id={id} className="details motion-safe:animate-appear">
      <td role="cell" colSpan={7}>
        <div className="rounded-new-control bg-bg px-4 pt-[0.4rem] pb-4">
          <dl className="grid grid-cols-3 gap-x-6 @max-[45rem]:grid-cols-1">
            {Object.entries(facts).map(([fact, value]) => (
              <div key={fact} className="pt-2">
                <dt className="text-new-small text-text-muted">{fact}</dt>
                <dd className="wrap-anywhere">{value}</dd>
              </div>
            ))}
          </dl>
          <Disconnect connection={connection} className="mt-[0.7rem]" />
        </div>
      </td>
    </tr>
  );
}
