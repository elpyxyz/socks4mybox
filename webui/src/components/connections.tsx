// What the tables of open connections on the connections page and on a user's page share.

import { bytes, counted, duration } from "../format";
import type { Columns } from "../sorting";
import type { Connection, Traffic } from "../types";
import { Cell } from "./Table";

export const openCount = (count: number) =>
  `${count ? counted(count, "connection") : "No connections"} open`;

export const FIGURES = {
  time: { name: "Connection time", kind: "number", order: { number: (c) => -c.started } },
  down: { name: "Down", kind: "number", order: { number: (c) => c.received } },
  up: { name: "Up", kind: "number", order: { number: (c) => c.sent } },
} satisfies Columns<Connection>;

/** The cells of those columns. */
export function Figures({ time, received, sent }: Traffic & { time: number }) {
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
    </>
  );
}
