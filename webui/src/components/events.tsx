// What the tables of recent activity on the dashboard and on a user's page share.

import { bytes, clock, duration } from "../format";
import type { Column } from "../sorting";
import type { ProxyEvent } from "../types";
import { Cell } from "./Table";

const REFUSED: Record<string, string> = {
  "wrong login": "Wrong username or password",
  "too many wrong logins": "Too many wrong passwords, blocked for a minute",
  "GSSAPI login refused": "Kerberos login refused",
};

function describe({ kind, target, detail, seconds }: ProxyEvent): string {
  if (kind === "login") return REFUSED[detail] ?? "Did not offer a login";
  if (kind === "failed") return target ? `${target}: ${detail}` : `Bad request: ${detail}`;
  return `${target}, open for ${duration(seconds)}`;
}

const COLORS = { login: "text-bad", failed: "text-warn", closed: "" };

const column = (column: Column<ProxyEvent>) => column;
export const WHAT = column({ name: "What happened", kind: "main", order: { text: describe } });
export const FROM = column({ name: "From", kind: "text", order: { text: (e) => e.client } });
export const RECEIVED = column({
  name: "Received",
  kind: "number",
  order: { number: (e) => e.received },
});
export const SENT = column({ name: "Sent", kind: "number", order: { number: (e) => e.sent } });
export const TIME = column({ name: "Time", kind: "number", order: { number: (e) => e.time } });

export function WhatCell({ event }: { event: ProxyEvent }) {
  return (
    <Cell kind="main" label="What happened" className={COLORS[event.kind]}>
      {describe(event)}
    </Cell>
  );
}

/** How much one or more events moved, which only those of connections did, and when. */
export function FigureCells({ events, now }: { events: ProxyEvent[]; now: number }) {
  const moved = events.filter(({ kind }) => kind === "closed");
  const total = (key: "sent" | "received") =>
    moved.length > 0 && bytes(moved.reduce((sum, event) => sum + event[key], 0));
  const latest = Math.max(...events.map(({ time }) => time));
  return (
    <>
      <Cell kind="number" label="Received">
        {total("received")}
      </Cell>
      <Cell kind="number" label="Sent">
        {total("sent")}
      </Cell>
      <Cell kind="number" label="Time">
        {clock(latest, now)}
      </Cell>
    </>
  );
}
