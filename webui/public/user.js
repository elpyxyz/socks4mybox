import {
  arrange,
  cell,
  showOrder,
  sortable,
  sorted,
  tableRow,
} from "./table.js";

/** The page of one user; `tools` are the functions of app.js it uses. */
export function setUpUser(tools) {
  const { $, api, element, setText, ifChanged, showSection } = tools;
  const { bytes, duration, clock, counted, withoutPort, target } = tools;
  const page = $("#user");
  const rows = new Map(); // by connection, so that a focused button stays focused
  let name = null; // whose page is open
  let days = []; // all days of the last year on which they had traffic
  let loaded; // the totals when `days` was asked for
  let latest = 0; // counts the requests for it

  const showDays = tools.setUpDays($("#user-days"), () => days);

  /** How this page's two tables can be sorted, and how they are now. */
  const CONNECTION_ORDERS = {
    time: { name: "Connection time", of: (c) => c.started },
    to: { name: "To", text: (c) => c.host || c.ip },
    from: { name: "From", text: (c) => c.client },
    down: { name: "Down", of: (c) => c.received },
    up: { name: "Up", of: (c) => c.sent },
  };
  const EVENT_ORDERS = {
    time: { name: "Time", of: (e) => e.time },
    what: { name: "What happened", text: (e) => tools.describe(e).textContent },
    from: { name: "From", text: (e) => e.client },
    received: { name: "Received", of: (e) => e.received ?? 0 },
    sent: { name: "Sent", of: (e) => e.sent ?? 0 },
  };
  // The newest first in both, as they came before they could be sorted.
  const connectionOrder = { by: "time", up: false };
  const eventOrder = { by: "time", up: false };
  sortable($("#user-connections"), CONNECTION_ORDERS, connectionOrder, () =>
    show(),
  );
  sortable($("#user-activity"), EVENT_ORDERS, eventOrder, () => show());

  function forget() {
    latest += 1;
    days = [];
    loaded = undefined;
    for (const row of rows.values()) row.remove();
    rows.clear();
  }

  /** Get the user's days, if their traffic has changed since the last time. */
  async function load(usage) {
    const totals = JSON.stringify(usage);
    if (totals === loaded) return;
    loaded = totals;
    const mine = ++latest;
    try {
      const answer = await api("users/days", { name });
      if (mine !== latest) return;
      days = answer.days;
    } catch {
      // Ask again with the next state. If the login has ended, that says so.
      if (mine === latest) loaded = undefined;
      return;
    }
    show();
  }

  function showConnections(connections, now) {
    const section = $("#user-connections");
    showSection(section, connections.length > 0);
    setText(
      $("h2 span", section),
      `${connections.length ? counted(connections.length, "connection") : "No connections"} open`,
    );
    const open = new Set(connections.map(({ id }) => id));
    for (const [id, row] of rows) {
      if (!open.has(id)) {
        row.remove();
        rows.delete(id);
      }
    }
    for (const connection of connections) {
      let row = rows.get(connection.id);
      if (!row) {
        const number = (label) => cell("", { label, kind: "number" });
        row = tableRow(
          cell(
            "",
            { label: "To", kind: "main" },
            element("span"),
            element("small"),
          ),
          cell(withoutPort(connection.client), { label: "From", kind: "text" }),
          number("Connection time"),
          number("Down"),
          number("Up"),
          cell("", { kind: "tools" }, tools.disconnectButton(connection)),
        );
        rows.set(connection.id, row);
      }
      const { host, ip, sent, received, started } = connection;
      const [to, , time, down, up] = row.cells;
      setText(to.firstChild, target(connection));
      setText(to.lastChild, ip === host ? "" : ip);
      setText(time, duration(now - started));
      setText(down, bytes(received));
      setText(up, bytes(sent));
    }
    showOrder(section, connectionOrder);
    arrange(
      $("tbody", section),
      sorted(connections, CONNECTION_ORDERS, connectionOrder).map(({ id }) =>
        rows.get(id),
      ),
    );
  }

  function showTotals(usage, all) {
    const sum = ({ sent, received }) => sent + received;
    const total = Object.values(all).reduce((so, each) => so + sum(each), 0);
    const share = total ? (100 * sum(usage)) / total : 0;
    const first = days[0]?.day;
    const facts = {
      Received: bytes(usage.received),
      Sent: bytes(usage.sent),
      Connections: usage.opened,
      "Share of all traffic":
        share > 0 && share < 1 ? "under 1%" : `${Math.round(share)}%`,
      "Days with traffic": days.length,
      "First used": first
        ? new Date(first).toLocaleDateString([], {
            timeZone: "UTC",
            dateStyle: "medium",
          })
        : "Not yet",
    };
    ifChanged("user-totals", facts, () =>
      $("#user-totals dl").replaceChildren(
        ...Object.entries(facts).map(([fact, value]) =>
          element(
            "div",
            {},
            element("dt", { textContent: fact }),
            element("dd", { textContent: value }),
          ),
        ),
      ),
    );
  }

  /** Where the user's programs are, those that are connected now first. */
  function showAddresses(connections, events) {
    const seen = new Map();
    const at = (client) => {
      const address = withoutPort(client);
      if (!seen.has(address))
        seen.set(address, { address, open: 0, last: 0, refused: true });
      return seen.get(address);
    };
    for (const { client } of connections) at(client).open += 1;
    for (const { client, time, kind } of events) {
      const place = at(client);
      place.last = Math.max(place.last, time);
      if (kind !== "login") place.refused = false;
    }
    const places = [...seen.values()].sort(
      (a, b) => b.open - a.open || b.last - a.last,
    );
    ifChanged("user-addresses", places, () => {
      showSection($("#user-addresses"), places.length > 0);
      $("#user-addresses ul").replaceChildren(
        ...places.map(({ address, open, last, refused }) => {
          const only = !open && refused;
          const text = open
            ? `${counted(open, "connection")} open`
            : `${only ? "Only refused logins, last" : "Last seen"} ${clock(last)}`;
          return element(
            "li",
            {},
            element("strong", { textContent: address }),
            element("span", {
              textContent: text,
              className: only ? "bad" : "muted",
            }),
          );
        }),
      );
    });
  }

  function show() {
    const state = tools.getState();
    if (name === null || !state) return;
    const listed = state.users.includes(name);
    // Someone who was removed, or logs in with Kerberos, is not in the list.
    const usage = Object.hasOwn(state.usage, name)
      ? state.usage[name]
      : undefined;
    const connections = state.connections.filter(({ user }) => user === name);
    const known = listed || usage !== undefined || connections.length > 0;

    setText($("#user-name"), name);
    setText($(".monogram", page), tools.monogram(name));
    setText(
      $(".who .muted", page),
      known
        ? `${tools.use(name)}${listed ? "" : ", not in the list of users"}`
        : "There is no user with this name.",
    );
    $(".who .actions", page).hidden = !listed;
    $(".work", page).hidden = !known;
    if (!known) return;

    const events = state.events.filter(({ user }) => user === name);
    if (usage) load(usage);
    showConnections(connections, state.now);
    showDays();
    const section = $("#user-activity");
    ifChanged("user-events", [events, eventOrder.by, eventOrder.up], () => {
      showSection(section, events.length > 0);
      showOrder(section, eventOrder);
      $("tbody", section).replaceChildren(
        ...sorted(events, EVENT_ORDERS, eventOrder).map((event) =>
          tools.eventRow(event, { withUser: false }),
        ),
      );
    });
    showTotals(usage ?? { opened: 0, sent: 0, received: 0 }, state.usage);
    showAddresses(connections, events);
  }

  $("#user-change").addEventListener("click", () => tools.changePassword(name));
  $("#user-remove").addEventListener("click", () => tools.remove(name));

  return {
    show,
    /** Show this user from now on, or nobody if it is null. */
    open(user) {
      if (user === name) return;
      forget();
      name = user;
    },
    /** Forget what the proxy said, when nobody is logged in any more. */
    clear: forget,
  };
}
