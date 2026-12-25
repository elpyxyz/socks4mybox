import { expect, test } from "vitest";
import { lastDays } from "./components/DaysChart";
import { bytes, duration, monogram, target, withoutPort } from "./format";
import { choose, comparing, grouped, type Columns } from "./sorting";
import type { Connection } from "./types";

test("amounts and times are short", () => {
  expect([0, 999, 999.6, 1500, 9_960, 2_000_000].map(bytes)).toEqual(
    ["0 B", "999 B", "1 kB", "1.5 kB", "10 kB", "2 MB"].map((text) =>
      text.replace(" ", "\u00a0"),
    ),
  );
  expect([-1, 59, 60, 3661, 47 * 3600, 48 * 3600].map(duration)).toEqual(
    ["under 1 s", "59 s", "1 min", "1 h 1 min", "47 h 0 min", "2 days"], // prettier-ignore
  );
});

test("addresses, also of IPv6 and of UDP without a destination", () => {
  const to = { host: "2001:db8::1", port: 443, udp: false } as Connection;
  expect(target(to)).toBe("[2001:db8::1]:443");
  expect(target({ ...to, host: "", port: 0, udp: true }).trim()).toBe("UDP");
  expect(withoutPort("[2001:db8::1]:5000")).toBe("2001:db8::1");
  expect(withoutPort("10.0.0.7:5000")).toBe("10.0.0.7");
});

test("a user has letters, whatever the name is", () => {
  expect(["alice", "carol-ann smith", "ž", "--"].map(monogram)).toEqual([
    "Al",
    "CA",
    "Ž",
    "?",
  ]);
});

interface Item {
  who: string;
  size: number;
}
const COLUMNS: Columns<Item> = {
  who: { name: "Who", kind: "text", order: { text: (item) => item.who } },
  size: { name: "Size", kind: "number", order: { number: (item) => item.size } },
};

test("a column of figures starts at its largest, one of words at A", () => {
  const byWho = choose(COLUMNS, { by: "size", up: false }, "who");
  expect(byWho).toEqual({ by: "who", up: true });
  expect(choose(COLUMNS, byWho, "who")).toEqual({ by: "who", up: false });
  expect(choose(COLUMNS, byWho, "size")).toEqual({ by: "size", up: false });
});

test("a group comes where its first item would", () => {
  const items = [
    { who: "a", size: 1 },
    { who: "b", size: 2 },
    { who: "a", size: 3 },
  ];
  const largestFirst = comparing(COLUMNS, { by: "size", up: false });
  const groups = grouped(items, (item) => item.who, largestFirst);
  expect(groups.map(({ key, items }) => [key, items.map(({ size }) => size)])).toEqual([
    ["a", [3, 1]],
    ["b", [2]],
  ]);
});

test("the days chart also has the days without traffic", () => {
  const known = { day: "2026-12-24", opened: 1, sent: 2, received: 3 };
  const days = lastDays([known], Date.UTC(2026, 11, 25, 12) / 1000);
  expect(days).toHaveLength(30);
  expect(days.at(-1)).toEqual({ day: "2026-12-25", opened: 0, sent: 0, received: 0 });
  expect(days.at(-2)).toBe(known);
});
