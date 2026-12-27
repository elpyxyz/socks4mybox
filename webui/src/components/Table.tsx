import type { ReactNode } from "react";
import { choose, type Column, type Columns, type Sorting } from "../sorting";
import { Button } from "./Button";

// Roles are written out because styles/table.css changes how tables are laid out, which
// makes browsers forget that they are tables.

interface TableProps<T> {
  columns: Columns<T>;
  sorting: Sorting;
  onSort: (sorting: Sorting) => void;
  /** Whether there is one more column, for buttons. */
  tools?: boolean;
  /** The rows, in order. */
  children: ReactNode;
}

/** A table that sorts from its headings or, where a narrow card hides those, from the
    row above it. */
export function Table<T>({
  columns,
  sorting,
  onSort,
  tools = false,
  children,
}: TableProps<T>) {
  const { by, up } = sorting;
  return (
    <>
      <div className="mb-[0.9rem] hidden flex-wrap items-center gap-[0.6rem] text-new-small text-text-muted @max-[45rem]:flex">
        <label className="flex flex-wrap items-center gap-[0.6rem] whitespace-nowrap">
          Sort by
          <select
            className="min-h-(--control) rounded-new-control border border-border bg-surface-2 px-3 py-1 text-text"
            value={by}
            onChange={(event) =>
              onSort(choose(columns, { by: "", up }, event.currentTarget.value))
            }
          >
            {Object.entries(columns).map(([key, { name }]) => (
              <option key={key} value={key}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <Button
          look="quiet"
          size="small"
          aria-label="Sort the other way round"
          onClick={() => onSort({ by, up: !up })}
        >
          Reverse
        </Button>
      </div>
      <table role="table" className="data-table">
        <thead role="rowgroup">
          <tr role="row">
            {Object.entries(columns).map(([key, { name, kind }]) => (
              <th
                key={key}
                role="columnheader"
                className={kind}
                aria-sort={key === by ? (up ? "ascending" : "descending") : "none"}
              >
                <button
                  type="button"
                  className="sort"
                  onClick={() => onSort(choose(columns, sorting, key))}
                >
                  {name}
                  {key === by && <span aria-hidden="true">{up ? " ↑" : " ↓"}</span>}
                </button>
              </th>
            ))}
            {tools && <td role="cell" />}
          </tr>
        </thead>
        <tbody role="rowgroup">{children}</tbody>
      </table>
    </>
  );
}

export function Row({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <tr role="row" className={className}>
      {children}
    </tr>
  );
}

interface CellProps {
  /** How it is laid out: "main" for the first and widest column, "text" for one that may
      hold a long address, "number" for figures, "word" for something short, "line" for a long text that takes
      the rest of the width, "tools" for a button. */
  kind: Column<unknown>["kind"] | "tools";
  /** Names its column where the rows become blocks. */
  label?: string;
  className?: string;
  children?: ReactNode;
}

export function Cell({ kind, label, className = "", children }: CellProps) {
  return (
    <td role="cell" className={`${kind} ${className}`} data-label={label}>
      {children}
    </td>
  );
}
