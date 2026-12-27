// Sorting, grouping and folding, the same for every table.

import { useEffect, useState } from "react";

/** How a column sorts: words by `text`, figures by `number`. */
export type Order<T> =
  | { text: (item: T) => string; number?: never }
  | { number: (item: T) => number; text?: never };

export interface Column<T> {
  name: string;
  /** How it is laid out, see styles/table.css. */
  kind: "main" | "text" | "number" | "word" | "line";
  order: Order<T>;
}

export type Columns<T> = Record<string, Column<T>>;

export interface Sorting {
  by: string;
  up: boolean;
}

type Compare<T> = (a: T, b: T) => number;

const words = new Intl.Collator(undefined, { numeric: true });

export function comparing<T>(columns: Columns<T>, { by, up }: Sorting): Compare<T> {
  const order = columns[by]!.order;
  const compare: Compare<T> = order.text
    ? (a, b) => words.compare(order.text(a), order.text(b))
    : (a, b) => order.number(a) - order.number(b);
  return (a, b) => (up ? 1 : -1) * compare(a, b);
}

/** The order after choosing the column `by`: a column of figures starts at its largest,
    a column of words at A. Choosing it again turns it round. */
export const choose = <T>(
  columns: Columns<T>,
  { by, up }: Sorting,
  chosen: string,
): Sorting => ({
  by: chosen,
  up: chosen === by ? !up : !!columns[chosen]!.order.text,
});

export interface Group<T> {
  key: string;
  items: T[];
}

/** The items by the group each one belongs to, all in order. A group comes where its
    first item would have come on its own. */
export function grouped<T>(items: T[], keyOf: (item: T) => string, compare: Compare<T>) {
  const groups = new Map<string, Group<T>>();
  for (const item of items.toSorted(compare)) {
    const key = keyOf(item);
    const group = groups.get(key);
    if (group) group.items.push(item);
    else groups.set(key, { key, items: [item] });
  }
  return [...groups.values()];
}

/** Which of the rows in `present` are switched to their other look, such as folded away.
    One that goes away and comes back starts over. */
export function useSwitched<K>(present: K[]) {
  const [switched, setSwitched] = useState<ReadonlySet<K>>(new Set());
  useEffect(() => {
    setSwitched((before) => {
      const after = new Set(present.filter((key) => before.has(key)));
      return after.size === before.size ? before : after;
    });
  }, [present]);
  const flip = (key: K) =>
    setSwitched((before) => {
      const after = new Set(before);
      if (!after.delete(key)) after.add(key);
      return after;
    });
  return [switched, flip] as const;
}
