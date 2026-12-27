import { memo, useState } from "react";
import { EVENTS, FigureCells, WhatCell } from "../components/events";
import { Card } from "../components/layout";
import { Cell, Row, Table } from "../components/Table";
import { Note } from "../components/text";
import { comparing } from "../sorting";
import type { ProxyEvent } from "../types";

/** The latest events of the user. */
export const Activity = memo(function Activity({
  events,
  today,
}: {
  events: ProxyEvent[];
  today: number;
}) {
  const [sorting, setSorting] = useState({ by: "time", up: false });
  return (
    <Card icon="activity" title="Recent activity" measured>
      {events.length === 0 ? (
        <Note>Nothing of this user is among the latest events the proxy keeps.</Note>
      ) : (
        <Table columns={EVENTS} sorting={sorting} onSort={setSorting}>
          {events.toSorted(comparing(EVENTS, sorting)).map((event, index) => (
            <Row key={index}>
              <WhatCell event={event} />
              <Cell kind="text" label="From">
                {event.client}
              </Cell>
              <FigureCells events={[event]} now={today} />
            </Row>
          ))}
        </Table>
      )}
    </Card>
  );
});
