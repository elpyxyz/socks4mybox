import { useEffect, useRef, useState, type ReactNode } from "react";
import { post } from "../api";
import { Button } from "../components/Button";
import { DaysChart } from "../components/DaysChart";
import { Disconnect } from "../components/Disconnect";
import { FigureCells, FROM, RECEIVED, SENT, TIME, WHAT, WhatCell } from "../components/events";
import { LOGO } from "../components/Header";
import { Card, Columns, FACT, SIDE, Tray } from "../components/layout";
import { Cell, Row, Table } from "../components/Table";
import { Monogram, Note } from "../components/text";
import { inUse, usageOf } from "../dashboard/Users";
import {
  bytes,
  clock,
  counted,
  dayName,
  duration,
  monogram,
  target,
  withoutPort,
} from "../format";
import { comparing, type Columns as TableColumns } from "../sorting";
import type { Connection, Day, ProxyEvent, Traffic, Usage } from "../types";
import { useProxyStateNow } from "../useProxy";
import type { UserDialogs } from "../useUserDialogs";

interface Props {
  name: string;
  /** Whether a link led here, which is gone now. */
  followed: boolean;
  dialogs: UserDialogs;
}

/** Everything about one user. */
export function UserPage({ name, followed, dialogs }: Props) {
  const state = useProxyStateNow();
  const { now } = state;
  const listed = state.users.includes(name);
  // Someone who was removed, or logs in with Kerberos, is not in the list.
  const usage = usageOf(state, name);
  const connections = state.connections.filter(({ user }) => user === name);
  const events = state.events.filter(({ user }) => user === name);
  const known = listed || !!usage || connections.length > 0;
  const days = useDays(name, usage);

  // Go on from the page's heading, not from where the link was.
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (followed) heading.current!.focus();
  }, [followed]);

  return (
    <>
      <div className="flex flex-wrap items-center gap-x-[clamp(0.75rem,2vw,1.25rem)] gap-y-4 px-(--edge) pb-[clamp(1.25rem,2.5vw,1.75rem)] max-sm:pt-2">
        <Monogram
          letters={monogram(name)}
          className={`${LOGO} rounded-[clamp(1rem,4vw,1.5rem)] text-[clamp(1.125rem,5vw,1.5rem)]`}
        />
        <div className="min-w-0 flex-[1_1_12rem]">
          <h2
            ref={heading}
            tabIndex={-1}
            className="text-[clamp(1.625rem,5vw,2.25rem)] leading-[1.15] font-bold wrap-anywhere whitespace-pre-wrap outline-none"
          >
            {name}
          </h2>
          <Note className="text-[clamp(1rem,2.5vw,1.125rem)] leading-[1.35]">
            {known
              ? `${inUse(state, name)}${listed ? "" : ", not in the list of users"}`
              : "There is no user with this name."}
          </Note>
        </div>
        {listed && (
          <div className="flex flex-wrap gap-2 max-sm:flex-[1_0_100%]">
            <Button className="max-sm:grow" onClick={() => dialogs.changePassword(name)}>
              Change password
            </Button>
            <Button look="quiet" onClick={() => dialogs.remove(name)}>
              Remove
            </Button>
          </div>
        )}
      </div>
      {known && (
        <Columns>
          <Tray>
            <Connections connections={connections} now={now} />
            <DaysChart days={days} now={now} />
            <Activity events={events} now={now} />
          </Tray>
          <Tray className={SIDE}>
            <Totals usage={usage} all={state.usage} days={days} />
            <Addresses connections={connections} events={events} now={now} />
          </Tray>
        </Columns>
      )}
    </>
  );
}

const NO_DAYS: Day[] = [];

/** All days of the last year on which the user had traffic. Asks for them again when
    `usage` has changed. */
function useDays(name: string, usage: Usage | undefined): Day[] {
  const [days, setDays] = useState(NO_DAYS);
  const totals = JSON.stringify(usage);
  useEffect(() => {
    if (!totals) return;
    let outdated = false;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const answer = await post<{ days: Day[] }>("users/days", { name });
        if (!outdated) setDays(answer.days);
      } catch {
        // If the login has ended, asking for the state says so.
        if (!outdated) timer = setTimeout(load, 1000);
      }
    }
    void load();
    return () => {
      outdated = true;
      clearTimeout(timer);
    };
  }, [name, totals]);
  return days;
}

const CONNECTIONS: TableColumns<Connection> = {
  to: { name: "To", kind: "main", order: { text: (c) => c.host || c.ip } },
  from: { name: "From", kind: "text", order: { text: (c) => c.client } },
  time: { name: "Connection time", kind: "number", order: { number: (c) => -c.started } },
  down: { name: "Down", kind: "number", order: { number: (c) => c.received } },
  up: { name: "Up", kind: "number", order: { number: (c) => c.sent } },
};

function Connections({ connections, now }: { connections: Connection[]; now: number }) {
  const [sorting, setSorting] = useState({ by: "time", up: true }); // the newest first
  const { length } = connections;
  return (
    <Card
      icon="now"
      title={`${length ? counted(length, "connection") : "No connections"} open`}
      measured
    >
      {length === 0 ? (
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
              <Cell kind="number" label="Connection time">
                {duration(now - connection.started)}
              </Cell>
              <Cell kind="number" label="Down">
                {bytes(connection.received)}
              </Cell>
              <Cell kind="number" label="Up">
                {bytes(connection.sent)}
              </Cell>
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

const EVENTS: TableColumns<ProxyEvent> = {
  what: WHAT,
  from: FROM,
  received: RECEIVED,
  sent: SENT,
  time: TIME,
};

function Activity({ events, now }: { events: ProxyEvent[]; now: number }) {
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
              <FigureCells events={[event]} now={now} />
            </Row>
          ))}
        </Table>
      )}
    </Card>
  );
}

interface TotalsProps {
  usage?: Usage;
  all: Record<string, Usage>;
  days: Day[];
}

function Totals({ usage = { opened: 0, sent: 0, received: 0 }, all, days }: TotalsProps) {
  const sum = ({ sent, received }: Traffic) => sent + received;
  const total = Object.values(all).reduce((so, each) => so + sum(each), 0);
  const share = total ? (100 * sum(usage)) / total : 0;
  const facts: Record<string, ReactNode> = {
    Received: bytes(usage.received),
    Sent: bytes(usage.sent),
    Connections: usage.opened,
    "Share of all traffic": share > 0 && share < 1 ? "under 1%" : `${Math.round(share)}%`,
    "Days with traffic": days.length,
    "First used": days[0] ? dayName(days[0].day, { dateStyle: "medium" }) : "Not yet",
  };
  return (
    <Card icon="total" title="In the last year">
      <dl>
        {Object.entries(facts).map(([fact, value]) => (
          <div key={fact} className={`${FACT} last:min-h-0 last:pt-3`}>
            <dt className="grow text-text-muted">{fact}</dt>
            <dd className="min-w-0 font-semibold wrap-anywhere">{value}</dd>
          </div>
        ))}
      </dl>
    </Card>
  );
}

interface AddressesProps {
  connections: Connection[];
  events: ProxyEvent[];
  now: number;
}

/** Where the user's programs are, those that are connected now first. */
function Addresses({ connections, events, now }: AddressesProps) {
  const places = new Map<string, { open: number; last: number; refused: boolean }>();
  const at = (client: string) => {
    const address = withoutPort(client);
    const place = places.get(address) ?? { open: 0, last: 0, refused: true };
    places.set(address, place);
    return place;
  };
  for (const { client } of connections) at(client).open += 1;
  for (const { client, time, kind } of events) {
    const place = at(client);
    place.last = Math.max(place.last, time);
    if (kind !== "login") place.refused = false;
  }
  const sorted = [...places].sort(([, a], [, b]) => b.open - a.open || b.last - a.last);

  return (
    <Card
      icon="connect"
      title="Used from"
      note="The addresses in the open connections and the recent activity."
    >
      {sorted.length === 0 ? (
        <Note>None yet.</Note>
      ) : (
        <ul>
          {sorted.map(([address, { open, last, refused }]) => {
            const only = !open && refused;
            return (
              <li
                key={address}
                className="border-t border-border py-3 wrap-anywhere last:pb-0"
              >
                <strong className="block font-semibold">{address}</strong>
                <span className={only ? "text-bad" : "text-text-muted"}>
                  {open
                    ? `${counted(open, "connection")} open`
                    : `${only ? "Only refused logins, last" : "Last seen"} ${clock(last, now)}`}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}
