import type { ReactNode } from "react";
import { Card, FACT } from "../components/layout";
import { bytes, dayName } from "../format";
import type { Day, Traffic, Usage } from "../types";

interface TotalsProps {
  usage?: Usage;
  all: Record<string, Usage>;
  days: Day[];
}

/** All of the last year in a few numbers. */
export function Totals({ usage = { opened: 0, sent: 0, received: 0 }, all, days }: TotalsProps) {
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
