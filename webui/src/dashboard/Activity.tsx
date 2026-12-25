import { Fragment, memo, useState } from "react";
import { FigureCells, FROM, RECEIVED, SENT, TIME, WHAT, WhatCell } from "../components/events";
import { Card } from "../components/layout";
import { Anonymous, ANONYMOUS, ownerOf, OwnerRow } from "../components/people";
import { Cell, Row, Table } from "../components/Table";
import { Note } from "../components/text";
import { counted } from "../format";
import { comparing, grouped, useSwitched, type Columns } from "../sorting";
import type { ProxyEvent } from "../types";

const COLUMNS: Columns<ProxyEvent> = {
  what: WHAT,
  user: { name: "User", kind: "text", order: { text: (e) => e.user ?? ANONYMOUS } },
  from: FROM,
  received: RECEIVED,
  sent: SENT,
  time: TIME,
};

interface Props {
  events: ProxyEvent[];
  users: string[];
  /** Any time today, so that it need not be drawn again every second. */
  today: number;
  onPhone: boolean;
}

/** What the proxy did lately, by user. */
export const Activity = memo(function Activity({ events, users, today, onPhone }: Props) {
  const [sorting, setSorting] = useState({ by: "time", up: false });
  const groups = grouped(events, ownerOf, comparing(COLUMNS, sorting));
  const [folded, fold] = useSwitched(groups.map(({ key }) => key));

  return (
    <Card icon="activity" title="Recent activity" measured onPhone={onPhone}>
      {events.length === 0 ? (
        <Note className="max-w-136">
          Finished connections, failed requests and wrong logins show up here.
        </Note>
      ) : (
        <Table columns={COLUMNS} sorting={sorting} onSort={setSorting} tools>
          {groups.map(({ key, items }) => (
            <Fragment key={key}>
              <OwnerRow
                first={items[0]!}
                noun="activity"
                count={counted(items.length, "event")}
                // Not everyone who tried to log in is a user.
                name={users.includes(key) ? undefined : key}
                folded={folded.has(key)}
                onFold={() => fold(key)}
              >
                <Cell kind="text" />
                <Cell kind="text" />
                <FigureCells events={items} now={today} />
              </OwnerRow>
              {!folded.has(key) &&
                items.map((event, index) => (
                  <Row key={index}>
                    <WhatCell event={event} />
                    <Cell kind="text" label="User">
                      {event.user ?? <Anonymous />}
                    </Cell>
                    <Cell kind="text" label="From">
                      {event.client}
                    </Cell>
                    <FigureCells events={[event]} now={today} />
                    <Cell kind="tools" />
                  </Row>
                ))}
            </Fragment>
          ))}
        </Table>
      )}
    </Card>
  );
});
