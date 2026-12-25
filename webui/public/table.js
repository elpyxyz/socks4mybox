// One way of doing tables. Every table in the web UI is built from here, so
// they all sort, group and fold the same way and share the same columns.

const one = (selector, root = document) => root.querySelector(selector);
const all = (selector, root = document) => root.querySelectorAll(selector);

function element(tag, properties = {}, ...children) {
  const node = Object.assign(document.createElement(tag), properties);
  node.append(...children);
  return node;
}

/**
 * A cell. `label` names its column where the rows become blocks, and `kind`
 * is how it is laid out: "main" for the first and widest column, "text" for
 * one that may hold a long address, "number" for figures, "tools" for a
 * button.
 */
export function cell(
  text,
  { label = "", kind = "", className = "" } = {},
  ...children
) {
  const node = element(
    "td",
    {
      textContent: text,
      className: [kind, className].filter(Boolean).join(" "),
    },
    ...children,
  );
  node.setAttribute("role", "cell");
  if (label) node.dataset.label = label;
  return node;
}

export function tableRow(...cells) {
  const row = element("tr", {}, ...cells);
  row.setAttribute("role", "row");
  return row;
}

/** Compares two rows' values the way the operator asked for. */
export function comparing(orders, { by, up }) {
  const order = orders[by];
  const compare = order.text
    ? (a, b) =>
        order.text(a).localeCompare(order.text(b), undefined, { numeric: true })
    : (a, b) => order.of(a) - order.of(b);
  return (a, b) => (up ? 1 : -1) * compare(a, b);
}

/** The items in the order the operator asked for. */
export function sorted(items, orders, sorting) {
  return [...items].sort(comparing(orders, sorting));
}

/**
 * Lets the operator sort a table: its headings become buttons, and a Sort by
 * row appears above it where the headings are hidden. `sorting` holds what
 * was chosen, and `redraw` draws the table again.
 */
export function sortable(section, orders, sorting, redraw) {
  const select = element(
    "select",
    {},
    ...Object.entries(orders).map(([key, { name }]) =>
      element("option", { value: key, textContent: name }),
    ),
  );
  for (const heading of all("th[data-sort]", section)) {
    const { sort } = heading.dataset;
    const button = element("button", {
      className: "sort",
      textContent: heading.textContent.trim(),
    });
    button.addEventListener("click", () => {
      // A column of numbers starts at its largest, a column of words at A.
      sorting.up = sort === sorting.by ? !sorting.up : !orders[sort].of;
      sorting.by = sort;
      select.value = sorting.by;
      redraw();
    });
    heading.replaceChildren(button);
  }
  select.value = sorting.by;
  select.addEventListener("change", () => {
    sorting.by = select.value;
    sorting.up = !orders[sorting.by].of;
    redraw();
  });
  const reverse = element("button", {
    className: "small quiet",
    type: "button",
    textContent: "Reverse",
  });
  reverse.setAttribute("aria-label", "Sort the other way round");
  reverse.addEventListener("click", () => {
    sorting.up = !sorting.up;
    redraw();
  });
  const label = element("label", { textContent: "Sort by" }, select);
  one("table", section).before(
    element("div", { className: "sorter" }, label, reverse),
  );
}

/** Says on the headings which column the table is sorted by, and which way. */
export function showOrder(section, { by, up }) {
  for (const heading of all("th[data-sort]", section)) {
    const is = heading.dataset.sort === by;
    heading.setAttribute(
      "aria-sort",
      is ? (up ? "ascending" : "descending") : "none",
    );
    one("button", heading).dataset.arrow = is ? (up ? "↑" : "↓") : "";
  }
}

/** Keeps the rows of a table's body, in this order, and nothing else. */
export function arrange(body, wanted) {
  const focused = document.activeElement;
  const kept = new Set(wanted);
  for (const row of [...body.children]) if (!kept.has(row)) row.remove();
  wanted.forEach((row, index) => {
    const there = body.children[index];
    if (there !== row) body.insertBefore(row, there ?? null);
  });
  // Moving a row takes the focus off its buttons.
  if (body.contains(focused) && document.activeElement !== focused)
    focused.focus({ preventScroll: true });
}

/** The items of a table, by the group each one belongs to. */
export function byGroup(items, keyOf) {
  const groups = new Map();
  for (const item of items) {
    const key = keyOf(item);
    groups.set(key, [...(groups.get(key) ?? []), item]);
  }
  return groups;
}

/**
 * The rows of a grouped table, in order: each group's row, then the rows of
 * its items unless the group is folded. A group comes where its first item
 * would have come on its own.
 */
export function groupedRows(
  groups,
  { orders, sorting, folded, rowsOf, groupRow },
) {
  const compare = comparing(orders, sorting);
  const order = (list) => sorted(list, orders, sorting);
  const wanted = [];
  for (const [key, list] of [...groups].sort(([, a], [, b]) =>
    compare(order(a)[0], order(b)[0]),
  )) {
    wanted.push(groupRow(key, list));
    if (folded.has(key)) continue;
    for (const item of order(list)) wanted.push(...rowsOf(item));
  }
  return wanted;
}
