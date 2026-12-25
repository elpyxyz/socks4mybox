import { memo, useState } from "react";
import { bytes, counted, dayName } from "../format";
import type { Day } from "../types";
import { Chart } from "./Chart";
import type { Mark } from "./cloth";
import { Card } from "./layout";
import { Note } from "./text";

const DAY = 86400e3;
const DAYS = 30; // DAYS_SHOWN in socks4mybox/database.py

/** The last days, also those without traffic. */
export function lastDays(some: Day[], now: number): Day[] {
  const known = new Map(some.map((day) => [day.day, day]));
  const today = Math.floor((now * 1000) / DAY) * DAY;
  const last = Math.max(Date.parse(some.at(-1)?.day ?? "") || 0, today);
  return Array.from({ length: DAYS }, (_, index) => {
    const day = new Date(last - (DAYS - 1 - index) * DAY).toISOString().slice(0, 10);
    return known.get(day) ?? { day, opened: 0, sent: 0, received: 0 };
  });
}

/** Two stitches a day where there is room. */
const perDay = (width: number) => (width > 525 ? 2 : 1);

interface Props {
  /** Those that had traffic, oldest first. Without any there is no chart. */
  days: Day[];
  now: number;
  onPhone?: boolean;
}

export function DaysChart({ days, now, onPhone }: Props) {
  if (!days.length) return null;
  // Not `now`, which would draw it again every second.
  return <Days days={days} today={Math.floor((now * 1000) / DAY)} onPhone={onPhone} />;
}

const Days = memo(function Days({
  days: some,
  today,
  onPhone,
}: {
  days: Day[];
  today: number;
  onPhone?: boolean;
}) {
  const [pointed, setPointed] = useState<number | null>(null);
  const days = lastDays(some, (today * DAY) / 1000);
  const day = pointed === null ? undefined : days[pointed];
  const list = day ? [day] : days;
  const total = (key: "opened" | "sent" | "received") =>
    list.reduce((sum, each) => sum + each[key], 0);

  const weekly: Mark[] = [];
  for (let index = DAYS - 1; index >= 0; index -= 7) {
    const text = dayName(days[index]!.day, { day: "numeric", month: "short" });
    weekly.push({ at: (index + 0.5) / DAYS, text });
  }

  return (
    <Card icon="days" title="The last 30 days" onPhone={onPhone}>
      <Chart
        data={(width) => ({
          columns: days.flatMap((each) => Array<Day>(perDay(width)).fill(each)),
          times: weekly,
        })}
        shape={(width) => DAYS * perDay(width)}
        amount={bytes}
        onPoint={(across) =>
          setPointed(
            across === null
              ? null
              : Math.max(0, Math.min(DAYS - 1, Math.floor(across * DAYS))),
          )
        }
      />
      <Note className="mt-3 flex flex-wrap gap-x-[0.6rem]">
        <span>
          {day
            ? dayName(day.day, { weekday: "short", day: "numeric", month: "short" })
            : "In all"}
          :
        </span>
        <span>
          <Key of="received" />
          {bytes(total("received"))} received
        </span>
        <span>
          <Key of="sent" />
          {bytes(total("sent"))} sent
        </span>
        <span>{counted(total("opened"), "connection")}</span>
      </Note>
    </Card>
  );
});

/** A piece of the yarn that the cloth shows this with. */
export function Key({ of }: { of: "sent" | "received" }) {
  return (
    <span
      className={`mr-[0.4em] inline-block size-[0.65em] rounded-[2px] ${of === "sent" ? "bg-accent-hover" : "bg-accent"}`}
    />
  );
}
