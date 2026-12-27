import { useState } from "react";
import { FIGURES, Figures, openCount } from "../components/connections";
import { Disconnect } from "../components/Disconnect";
import { Card } from "../components/layout";
import { Cell, Row, Table } from "../components/Table";
import { Note } from "../components/text";
import { target, withoutPort } from "../format";
import { comparing, type Columns } from "../sorting";
import type { Connection } from "../types";

const CONNECTIONS: Columns<Connection> = {
  to: { name: "To", kind: "main", order: { text: (c) => c.host || c.ip } },
  from: { name: "From", kind: "text", order: { text: (c) => c.client } },
  ...FIGURES,
};

/** What the user has open now. */
export function Connections({ connections, now }: { connections: Connection[]; now: number }) {
  const [sorting, setSorting] = useState({ by: "time", up: true }); // the newest first
  return (
    <Card icon="now" title={openCount(connections.length)} measured>
      {connections.length === 0 ? (
        <Note>Programs that use this login show up here while they are connected.</Note>
      ) : (
        <Table columns={CONNECTIONS} sorting={sorting} onSort={setSorting} tools>
          {connections.toSorted(comparing(CONNECTIONS, sorting)).map((connection) => (
            <Row key={connection.id}>
              <Cell kind="main" label="To">
                <span>{target(connection)}</span>
                <small>{connection.ip === connection.host ? "" : connection.ip}</small>
              </Cell>
              <Cell kind="text" label="From">
                {withoutPort(connection.client)}
              </Cell>
              <Figures {...connection} time={now - connection.started} />
              <Cell kind="tools">
                <Disconnect connection={connection} />
              </Cell>
            </Row>
          ))}
        </Table>
      )}
    </Card>
  );
}
