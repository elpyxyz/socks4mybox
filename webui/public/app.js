import { drawCloth, drawMovingCloth } from "./cloth.js";
import { setUpSettings } from "./settings.js";
import { setUpUser } from "./user.js";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => root.querySelectorAll(selector);

class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

const NOT_ANSWERING =
  "The proxy is not answering. Check that its container is running.";

async function api(path, data) {
  const options = data && {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  };
  const response = await fetch(`/api/${path}`, options);
  // Caddy answers without JSON when the proxy is down.
  const answer = await response.json().catch(() => ({}));
  if (!response.ok)
    throw new ApiError(response.status, answer.error ?? NOT_ANSWERING);
  return answer;
}

// Formatting

function bytes(count) {
  const units = ["B", "kB", "MB", "GB", "TB"];
  let unit = 0;
  while (count >= 999.5 && unit < units.length - 1) {
    count /= 1000;
    unit += 1;
  }
  return `${unit && count < 9.95 ? count.toFixed(1).replace(".0", "") : Math.round(count)}\u00a0${units[unit]}`;
}

function duration(seconds) {
  seconds = Math.max(0, Math.round(seconds));
  if (seconds < 1) return "under 1 s";
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours} h ${minutes % 60} min`;
  return `${Math.floor(hours / 24)} days`;
}

/** The time, with the date in front if that was not today. */
function clock(time) {
  const date = new Date(time * 1000);
  const today =
    date.toDateString() === new Date(state.now * 1000).toDateString();
  return today
    ? date.toLocaleTimeString()
    : date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}
const rate = (count) => `${bytes(count)}/s`;
const withoutPort = (address) =>
  address.replace(/:\d+$/, "").replace(/^\[|\]$/g, "");
const address = ({ host, port }) =>
  host.includes(":") ? `[${host}]:${port}` : `${host}:${port}`;
// A UDP relay has many destinations over time, or none yet; this is the latest.
const target = (connection) =>
  connection.udp
    ? `UDP ${connection.host && address(connection)}`
    : address(connection);
const counted = (count, noun) => `${count} ${noun}${count === 1 ? "" : "s"}`;

function element(tag, properties = {}, ...children) {
  const node = Object.assign(document.createElement(tag), properties);
  node.append(...children);
  return node;
}

function setText(node, text) {
  if (node.textContent !== text) node.textContent = text;
}

// Drawing the state

let state;
let pointed = null; // the second under the pointer, counted back from now
let seconds = 1; // how many the cloth shows
let drawnAt = 0; // the proxy's time when the cloth last moved

function showTraffic() {
  const frame = $("#cloth");
  const { clientWidth, clientHeight } = frame;
  const moved = state.now - drawnAt > 0.5;
  if (moved) drawnAt = state.now;
  if (!clientWidth) return; // in the settings, or on a phone, in another view
  const size = [clientWidth, clientHeight, devicePixelRatio];
  ifChanged("cloth", [state.now, ...size], () => {
    const drawn = drawMovingCloth(frame, state.history, moved);
    seconds = drawn.seconds;
    setText(
      $("#scale"),
      `The last ${counted(seconds, "second")}, one stitch is ${bytes(drawn.perStitch)}.`,
    );
  });
  showPointed();
}

/** Apart from showTraffic, because drawing the cloth is slow. */
function showPointed() {
  const back =
    pointed === null ? 0 : Math.min(pointed, state.history.length - 1);
  const [sent, received] = state.history.at(-1 - back);
  const [when, unit] = pointed === null ? ["", "/s"] : [` ${back} s ago`, ""];
  setText($(".received span"), `Received${when}`);
  setText($(".received strong"), bytes(received) + unit);
  setText($(".sent span"), `Sent${when}`);
  setText($(".sent strong"), bytes(sent) + unit);
}

const DAY = 86400e3;
const DAYS = 30; // DAYS_SHOWN in database.py

/** Sets up a picture of the last days; `getDays` returns them, without those that
    had no traffic. Returns the function that draws it. */
function setUpDays(section, getDays) {
  const canvas = $("canvas", section);
  let pointed = null; // an index in the days shown

  function showDays() {
    const some = getDays();
    section.hidden = !some.length;
    if (section.hidden) return;
    const known = new Map(some.map((day) => [day.day, day]));
    const last = Math.max(
      Date.parse(some.at(-1).day),
      Math.floor((state.now * 1000) / DAY) * DAY,
    );
    const days = Array.from({ length: DAYS }, (_, index) => {
      const day = new Date(last - (DAYS - 1 - index) * DAY)
        .toISOString()
        .slice(0, 10);
      return known.get(day) ?? { day, opened: 0, sent: 0, received: 0 };
    });
    if (!canvas.clientWidth) return; // in another view
    const { width, height } = canvas.getBoundingClientRect();
    ifChanged(section.id, [days, width, height, devicePixelRatio], () => {
      const traffic = days.map(({ sent, received }) => [sent, received]);
      // Two stitches a day where there is room, so that they stay square.
      const perStitch = drawCloth(
        canvas,
        canvas.clientWidth < 600
          ? traffic
          : traffic.flatMap((day) => [day, day]),
      );
      setText($(".scale", section), `One stitch is ${bytes(perStitch)}.`);
    });
    const list = pointed === null ? days : [days[pointed]];
    const total = (key) => list.reduce((sum, day) => sum + day[key], 0);
    const when =
      pointed === null
        ? "In all"
        : new Date(list[0].day).toLocaleDateString([], {
            timeZone: "UTC",
            weekday: "short",
            day: "numeric",
            month: "short",
          });
    setText($(".when", section), `${when}:`);
    setText($(".received", section), `${bytes(total("received"))} received`);
    setText($(".sent", section), `${bytes(total("sent"))} sent`);
    setText($(".opened", section), counted(total("opened"), "connection"));
  }

  const point = (day) => {
    pointed = day;
    if (state) showDays();
  };
  onPoint(
    canvas,
    (across) =>
      point(Math.max(0, Math.min(DAYS - 1, Math.floor(across * DAYS)))),
    () => point(null),
  );
  return showDays;
}

// Rows are kept between updates so that a focused button stays focused.
const rows = new Map();

// A connection that used no login. A real user could be called Anonymous too,
// so the placeholder is written in italics and says what it means.
const ANONYMOUS = "Anonymous";
const NO_LOGIN = "No login was used";

// One row for each user, above their connections, and the groups folded away.
const groups = new Map();
const folded = new Set();
// The same, for the users in the recent activity table.
const foldedEvents = new Set();

/** A table cell; `label` stands in for the column's heading in narrow tables. */
function cell(text, { label = "", className = "" } = {}, ...children) {
  const node = element("td", { textContent: text, className }, ...children);
  node.setAttribute("role", "cell");
  if (label) node.dataset.label = label;
  return node;
}

function tableRow(...cells) {
  const row = element("tr", {}, ...cells);
  row.setAttribute("role", "row");
  return row;
}

/** A user's name, which leads to their page. */
function userLink(name) {
  return element("a", {
    className: "user-link",
    href: `#user/${encodeURIComponent(name)}`,
    textContent: name,
  });
}

/** A small button in a list; `label` also says what it is for. */
function smallButton(text, label, click, quiet) {
  let quietStr = "quiet";
  if (quiet !== true) {
    quietStr = "";
  }
  const button = element("button", {
    className: "small " + quietStr,
    textContent: text,
  });
  button.setAttribute("aria-label", label);
  button.addEventListener("click", () => click(button));
  return button;
}

function showSection(section, filled) {
  $(".empty", section).hidden = filled;
  $("table, ul", section).hidden = !filled;
}

/** How a connection can be sorted on. Text sorts up, numbers down. */
const ORDERS = {
  time: { name: "Connection time", of: (c) => state.now - c.started },
  from: { name: "From", text: (c) => c.client },
  to: { name: "To", text: (c) => c.host || c.ip },
  down: { name: "Down", of: (c) => c.received },
  up: { name: "Up", of: (c) => c.sent },
  speed: {
    name: "Avg. speed",
    // Under a second, an average says little and jumps about.
    of: (c) => (c.received + c.sent) / Math.max(1, state.now - c.started),
  },
};
// The newest connection has been open for the least time, so this order puts
// it first, as the table did before it could be sorted.
let sortBy = "time";
let sortUp = true;

/** Compares two connections the way the operator asked for. */
function comparing() {
  const order = ORDERS[sortBy];
  const compare = order.text
    ? (a, b) =>
        order.text(a).localeCompare(order.text(b), undefined, { numeric: true })
    : (a, b) => order.of(a) - order.of(b);
  return (a, b) => (sortUp ? 1 : -1) * compare(a, b);
}

/** The connections, in the order the operator asked for. */
function sorted(connections) {
  return [...connections].sort(comparing());
}

/** The group a connection belongs to: its user, or the program's address. */
function groupOf(connection) {
  return connection.user ?? `\u0000${withoutPort(connection.client)}`;
}

/** Make `wanted` the rows of a table's body. */
function arrange(body, wanted) {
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

/** Puts the groups and their rows in order, and says so on the headings. */
function sortTable(section, byGroup) {
  for (const heading of $$("th[data-sort]", section)) {
    const sorted = heading.dataset.sort === sortBy;
    heading.setAttribute(
      "aria-sort",
      sorted ? (sortUp ? "ascending" : "descending") : "none",
    );
    $("button", heading).dataset.arrow = sorted ? (sortUp ? "↑" : "↓") : "";
  }
  const body = $("tbody", section);
  // A group comes where its first connection would have come on its own.
  const compare = comparing();
  const wanted = [];
  for (const [key, list] of [...byGroup].sort(([, a], [, b]) =>
    compare(sorted(a)[0], sorted(b)[0]),
  )) {
    wanted.push(groups.get(key));
    if (folded.has(key)) continue;
    for (const { id } of sorted(list)) {
      const row = rows.get(id);
      wanted.push(row, row.details);
    }
  }
  arrange(body, wanted);
}

function showConnections() {
  const { connections, now } = state;
  const section = $("#connections");
  showSection(section, connections.length > 0);
  setText(
    $("h2 span", section),
    `${connections.length ? counted(connections.length, "connection") : "No connections"} open`,
  );
  const open = new Set(connections.map(({ id }) => id));
  for (const [id, row] of rows) {
    if (!open.has(id)) {
      row.details.remove();
      row.remove();
      rows.delete(id);
    }
  }
  for (const connection of connections) {
    let row = rows.get(connection.id);
    if (!row) {
      row = connectionRow(connection);
      rows.set(connection.id, row);
      $("tbody", section).append(row, row.details);
    }
    const { host, ip, port, udp, sent, received } = connection;
    // Under a second, an average says little and jumps about.
    const open = Math.max(1, now - connection.started);
    const [, to, time, down, up, speed] = row.cells;
    setText(to.firstChild, host || "Nothing yet");
    setText(to.lastChild, ip === host ? "" : ip);
    setText(time, duration(now - connection.started));
    setText(down, bytes(received));
    setText(up, bytes(sent));
    setText(speed, rate((received + sent) / open));

    const values = row.details.querySelectorAll("dd");
    const texts = [
      connection.client,
      connection.user ?? `${ANONYMOUS} (${NO_LOGIN.toLowerCase()})`,
      clock(connection.started),
      ip === host ? "Not sent by the program" : host,
      ip || "Not known yet",
      port ? `${port}, ${udp ? "UDP" : "TCP"}` : "UDP",
      rate(received / open),
      rate(sent / open),
    ];
    texts.forEach((text, index) => setText(values[index], text));
  }

  const byGroup = new Map();
  for (const connection of connections) {
    const key = groupOf(connection);
    byGroup.set(key, [...(byGroup.get(key) ?? []), connection]);
  }
  for (const [key, row] of groups) {
    if (!byGroup.has(key)) {
      row.remove();
      groups.delete(key);
      folded.delete(key);
    }
  }
  for (const [key, list] of byGroup) {
    let row = groups.get(key);
    if (!row) {
      row = groupRow(key, list[0]);
      groups.set(key, row);
    }
    const add = (of) => list.reduce((sum, c) => sum + of(c), 0);
    const [first, , time, down, up, speed] = row.cells;
    const oldest = Math.max(...list.map((c) => now - c.started));
    setText(first.lastChild, counted(list.length, "connection"));
    setText(time, duration(oldest));
    setText(down, bytes(add((c) => c.received)));
    setText(up, bytes(add((c) => c.sent)));
    setText(speed, rate(add((c) => c.received + c.sent) / Math.max(1, oldest)));
    row.fold.textContent = folded.has(key) ? "Show" : "Hide";
    row.fold.setAttribute("aria-expanded", !folded.has(key));
  }
  sortTable(section, byGroup);
}

/** The row above a user's connections, which folds them away. */
function groupRow(key, connection) {
  const anonymous = connection.user == null;
  const name = element("span", {}, anonymous ? ANONYMOUS : userLink(key));
  if (anonymous) {
    name.className = "anonymous";
    name.title = `${NO_LOGIN}, by ${withoutPort(connection.client)}`;
  }
  const whose = anonymous
    ? `${ANONYMOUS.toLowerCase()} connections of ${withoutPort(connection.client)}`
    : `the connections of ${key}`;
  const fold = smallButton(
    "Hide",
    `Hide ${whose}`,
    () => {
      if (folded.has(key)) folded.delete(key);
      else folded.add(key);
      fold.setAttribute(
        "aria-label",
        `${folded.has(key) ? "Show" : "Hide"} ${whose}`,
      );
      showConnections();
    },
    true,
  );
  const number = (label) => cell("", { label, className: "number" });
  const row = tableRow(
    cell("", { label: "User" }, name, element("small")),
    cell(""),
    number("Connection time"),
    number("Down"),
    number("Up"),
    number("Avg. speed"),
    cell("", {}, fold),
  );
  row.className = "group";
  row.fold = fold;
  return row;
}

/** The headings and, where they are hidden, the Sort by controls. */
function setUpSorting() {
  const section = $("#connections");
  for (const heading of $$("th[data-sort]", section)) {
    const { sort } = heading.dataset;
    const button = element("button", {
      className: "sort",
      textContent: heading.textContent.trim(),
    });
    button.addEventListener("click", () => {
      sortUp = sort === sortBy ? !sortUp : !ORDERS[sort].of;
      sortBy = sort;
      $("#sort-by").value = sortBy;
      showConnections();
    });
    heading.replaceChildren(button);
  }
  const select = $("#sort-by");
  select.replaceChildren(
    ...Object.entries(ORDERS).map(([key, { name }]) =>
      element("option", { value: key, textContent: name }),
    ),
  );
  select.value = sortBy;
  select.addEventListener("change", () => {
    sortBy = select.value;
    sortUp = !ORDERS[sortBy].of;
    showConnections();
  });
  $("#sort-other-way").addEventListener("click", () => {
    sortUp = !sortUp;
    showConnections();
  });
}
setUpSorting();

const DETAILS = [
  "Program’s address",
  "User",
  "Opened",
  "Domain name",
  "IP address",
  "Port and protocol",
  "Avg. speed down",
  "Avg. speed up",
];

function disconnectButton(connection) {
  return smallButton(
    "Disconnect",
    `Disconnect ${target(connection)}`,
    async (button) => {
      const error = await whileBusy(button, () =>
        act("connections/close", { id: connection.id }),
      );
      toast(error || `Disconnected ${target(connection)}`);
    },
    false,
  );
}

/** The row of a connection; its `details` are a second row, to go below it. */
function connectionRow(connection) {
  const disconnect = disconnectButton(connection);
  const list = element(
    "dl",
    {},
    ...DETAILS.map((name) =>
      element("div", {}, element("dt", { textContent: name }), element("dd")),
    ),
  );
  const details = tableRow(
    cell("", {}, element("div", { className: "box" }, list, disconnect)),
  );
  details.className = "details";
  details.id = `connection-${connection.id}`;
  details.cells[0].colSpan = 7;
  details.hidden = true;

  const toggle = smallButton(
    "Details",
    `Details of ${target(connection)}`,
    () => {
      details.hidden = !details.hidden;
      toggle.setAttribute("aria-expanded", !details.hidden);
    },
    false,
  );
  toggle.setAttribute("aria-expanded", "false");
  toggle.setAttribute("aria-controls", details.id);
  const lines = (first = "", second = "", { anonymous = false } = {}) => {
    const below = element("small", { textContent: second });
    if (anonymous) {
      below.className = "anonymous";
      below.title = NO_LOGIN;
    }
    return [element("span", { textContent: first }), below];
  };
  const number = (label) => cell("", { label, className: "number" });
  const row = tableRow(
    cell(
      "",
      { label: "From" },
      ...lines(withoutPort(connection.client), connection.user ?? ANONYMOUS, {
        anonymous: connection.user == null,
      }),
    ),
    cell("", {}, ...lines()),
    number("Connection time"),
    number("Down"),
    number("Up"),
    number("Avg. speed"),
    cell("", {}, toggle),
  );
  row.details = details;
  return row;
}

function describe(event) {
  if (event.kind === "login") {
    const text =
      {
        "wrong login": "Wrong username or password",
        "too many wrong logins":
          "Too many wrong passwords, blocked for a minute",
        "GSSAPI login refused": "Kerberos login refused",
      }[event.detail] ?? "Did not offer a login";
    return cell(text, { className: "bad" });
  }
  if (event.kind === "failed") {
    const text = event.target
      ? `${event.target}: ${event.detail}`
      : `Bad request: ${event.detail}`;
    return cell(text, { className: "warn" });
  }
  return cell(`${event.target}, open for ${duration(event.seconds)}`);
}

/** The user of an event, or Anonymous where nobody logged in. */
function anonymously(user) {
  if (user != null) return cell(user);
  const node = cell(ANONYMOUS, { className: "anonymous" });
  node.title = NO_LOGIN;
  return node;
}

/** The row of an event; a user's page has neither whose it is nor groups. */
function eventRow(event, { withUser = true } = {}) {
  const moved = event.kind === "closed";
  return tableRow(
    describe(event),
    ...(withUser ? [anonymously(event.user)] : []),
    cell(event.client),
    cell(moved ? bytes(event.received) : "", {
      label: "Received",
      className: "number",
    }),
    cell(moved ? bytes(event.sent) : "", {
      label: "Sent",
      className: "number",
    }),
    cell(clock(event.time), { className: "number" }),
    ...(withUser ? [cell("")] : []), // below the button that folds
  );
}

/** The row above one user's events, which folds them away. */
function eventGroupRow(key, list) {
  const { user, client } = list[0];
  // Not everyone who tried to log in is a user.
  const name = element(
    "span",
    {},
    state.users.includes(user) ? userLink(user) : (user ?? ANONYMOUS),
  );
  if (user == null) {
    name.className = "anonymous";
    name.title = `${NO_LOGIN}, by ${withoutPort(client)}`;
  }
  const whose =
    user == null
      ? `${ANONYMOUS.toLowerCase()} activity of ${withoutPort(client)}`
      : `the activity of ${user}`;
  const away = foldedEvents.has(key);
  const fold = smallButton(
    away ? "Show" : "Hide",
    `${away ? "Show" : "Hide"} ${whose}`,
    () => {
      if (away) foldedEvents.delete(key);
      else foldedEvents.add(key);
      showEvents();
    },
    true,
  );
  const moved = list.filter(({ kind }) => kind === "closed");
  const add = (of) => moved.reduce((sum, event) => sum + of(event), 0);
  const row = tableRow(
    cell(
      "",
      { label: "User" },
      name,
      element("small", {
        textContent: counted(list.length, "event"),
      }),
    ),
    cell(""),
    cell(""),
    cell(moved.length ? bytes(add(({ received }) => received)) : "", {
      label: "Received",
      className: "number",
    }),
    cell(moved.length ? bytes(add(({ sent }) => sent)) : "", {
      label: "Sent",
      className: "number",
    }),
    cell(clock(list[0].time), { className: "number" }),
    cell("", {}, fold),
  );
  row.className = "group";
  row.key = key;
  return row;
}

function showEvents() {
  const section = $("#activity");
  showSection(section, state.events.length > 0);
  const byGroup = new Map();
  for (const event of state.events) {
    const key = groupOf(event);
    byGroup.set(key, [...(byGroup.get(key) ?? []), event]);
  }
  for (const key of foldedEvents) {
    if (!byGroup.has(key)) foldedEvents.delete(key);
  }
  const shown = [];
  for (const [key, list] of byGroup) {
    shown.push(eventGroupRow(key, list));
    if (!foldedEvents.has(key)) {
      shown.push(...list.map((event) => eventRow(event)));
    }
  }
  const body = $("tbody", section);
  // The rows are new, so the focus has to go to the same place in the new ones.
  const focused = document.activeElement;
  const key = body.contains(focused) ? focused.closest("tr").key : undefined;
  body.replaceChildren(...shown);
  const row = key !== undefined && shown.find((each) => each.key === key);
  if (row) $(focused.localName, row)?.focus({ preventScroll: true });
}

/** Two letters that stand for a user, like S4 for this program. */
function monogram(name) {
  const [first = "", second] = name.split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  const [a = "?", b = ""] = first;
  return (
    a.toUpperCase() + (second ? [...second][0].toUpperCase() : b.toLowerCase())
  );
}

function showUsers() {
  const section = $("#users");
  showSection(section, state.users.length > 0);
  setText(
    $(".empty", section),
    state.open_without_users
      ? "Programs on the proxy’s machine can use it without a login. Once you add a user, every program has to log in."
      : "Nobody can use the proxy yet. Add a user to let the first program in.",
  );
  const open = state.open_without_users && !state.users.length;
  $("#asks").hidden = open;
  $("ul", section).replaceChildren(
    ...state.users.map((name) => {
      const change = smallButton(
        "Change password",
        `Change password of ${name}`,
        () => openUserDialog(name),
        false,
      );
      const remove = smallButton(
        "Remove",
        `Remove ${name}`,
        () => openRemoveDialog(name),
        false,
      );
      return element(
        "li",
        {},
        element(
          "div",
          { className: "user" },
          element("span", {
            className: "monogram",
            textContent: monogram(name),
            ariaHidden: "true",
          }),
          element(
            "div",
            {},
            element("div", { className: "name" }, userLink(name)),
            element("div", { className: "muted" }),
          ),
        ),
        element("div", { className: "actions" }, change, remove),
      );
    }),
  );
  const host = location.hostname;
  const user = /^[\w.-]+$/.test(state.users[0] ?? "")
    ? state.users[0]
    : "USERNAME";
  setText($("#server"), host.replace(/^\[|\]$/g, ""));
  setText($("#port"), String(state.port));
  // On one line, so that it works in any shell; it breaks between the arguments.
  const command = [
    "curl",
    "--proxy",
    `socks5h://${host}:${state.port}`,
    ...(open ? [] : ["--proxy-user", user]),
    "https://example.com",
  ];
  $("#command").replaceChildren(
    ...command.flatMap((argument, index) => [
      index ? " " : "",
      element("span", { textContent: argument }),
    ]),
  );
}

/** The address others reach this machine at; only looked up when asked. */
let publicProblem = "";
async function findPublicAddress(button) {
  const answer = await whileBusy(button, () =>
    api("public-address", { again: true }).then(
      (found) => found,
      (error) => ({
        status: error.status,
        error:
          error instanceof ApiError
            ? error.message
            : "Could not reach the web UI. Try again.",
      }),
    ),
  );
  if (answer.status === 401) showLogin();
  publicProblem = answer.error ?? "";
  if (answer.address) state.public_address = answer.address;
  showPublicAddress();
}

/** The address, under the status and in Connect a program. */
function showPublicAddress() {
  const found = state.public_address;
  setText($("#public-ip"), found);
  const field = $("#public-address");
  const problem =
    publicProblem || (state.public_address_failed ? "Not found" : "");
  field.classList.toggle("bad", !found && problem !== "");
  setText(field, found || problem || "Looking it up…");
}
$("#find-public-address").addEventListener("click", (event) =>
  findPublicAddress(event.currentTarget),
);

/** What a user has open now. */
function use(name) {
  const open = state.connections.filter(({ user }) => user === name);
  const live = open.reduce(
    (sum, { sent, received }) => sum + sent + received,
    0,
  );
  return open.length
    ? `${counted(open.length, "connection")} open, ${bytes(live)} so far`
    : "Not connected";
}

/** Apart from showUsers, so that a focused button stays focused. */
function showUse() {
  state.users.forEach((name, index) => {
    const total = Object.hasOwn(state.usage, name) && state.usage[name];
    const past = total
      ? `, ${bytes(total.sent + total.received)} in the last year`
      : "";
    setText(
      $("#users ul").children[index].querySelector(".muted"),
      use(name) + past,
    );
  });
}

const shown = {};
function ifChanged(key, value, show) {
  const text = JSON.stringify(value);
  if (shown[key] !== text) {
    shown[key] = text;
    show();
  }
}

function show() {
  const { now, started, opened, sent, received } = state;
  const offline = $("#app").classList.contains("offline");
  setText(
    $("#app .status"),
    offline ? "Not answering" : `Running for ${duration(now - started)}`,
  );
  setText(
    $("#total"),
    `${bytes(sent + received)} in ${counted(opened, "connection")} since the start.`,
  );
  showTraffic();
  showConnections();
  ifChanged("events", [state.events, state.users], showEvents);
  ifChanged("users", [state.users, state.open_without_users], showUsers);
  showUse();
  showPublicAddress();
  showDays();
  userPage.show();
}

// The views: settings, a user's page, and those of the dashboard, which only a phone shows one at a time

function showView() {
  const views = [...document.querySelectorAll("nav a")];
  const user = userInHash();
  const hash = user === null ? location.hash : "#users";
  const current = views.find((link) => link.hash === hash) ?? views[0];
  for (const link of views) link.removeAttribute("aria-current");
  current.setAttribute("aria-current", "page");
  $("#app").dataset.view = user === null ? current.hash.slice(1) : "user";
  userPage.open(user);
  const away = inSettings() || user !== null;
  $("#switch span").textContent = away ? "Dashboard" : "Settings";
  $("#switch use").setAttribute(
    "href",
    `icons.svg#${away ? "dashboard" : "settings"}`,
  );
  scrollTo(0, 0);
  if (state) {
    show();
    if (inSettings()) settings.load();
  }
}
const inSettings = () => $("#app").dataset.view === "settings";
/** Whose page the address asks for, as in #user/alice, or null. */
function userInHash() {
  const [, name] = location.hash.match(/^#user\/(.+)$/) ?? [];
  try {
    return name ? decodeURIComponent(name) : null;
  } catch {
    return null; // typed by hand, and wrong
  }
}
// On a phone, where this button is hidden, the tabs do the same.
$("#switch").addEventListener("click", () => {
  const away = inSettings() || userInHash() !== null;
  history.pushState(null, "", away ? "#now" : "#settings");
  showView();
});
$("nav").addEventListener("click", (event) => {
  const link = event.target.closest("a");
  if (!link) return;
  // Not by following the link, which would scroll to the section.
  event.preventDefault();
  history.replaceState(null, "", link.hash);
  showView();
});
addEventListener("hashchange", () => {
  showView();
  // The link that led here is gone, so go on from the page's heading.
  if (state && userInHash() !== null) $("#user-name").focus();
});

let toastTimer;
function toast(text) {
  clearTimeout(toastTimer);
  $("#toast").textContent = text;
  toastTimer = setTimeout(() => ($("#toast").textContent = ""), 4000);
}

async function copy(button) {
  const source = document.getElementById(button.dataset.copy);
  const text = source.value ?? source.textContent;
  if (!text) return;
  let copied;
  if (navigator.clipboard) {
    copied = await navigator.clipboard.writeText(text).then(
      () => true,
      () => false,
    );
  } else {
    // Browsers offer the clipboard only over HTTPS and on localhost. The field
    // goes next to the button, because an open dialog lets nothing else focus.
    const field = element("textarea", { value: text, className: "clipboard" });
    button.after(field);
    field.select();
    copied = document.execCommand("copy");
    field.remove();
    button.focus();
  }
  const words = $("span", button);
  const label = button.dataset.text ?? words.textContent;
  button.dataset.text = label;
  words.textContent = copied ? "Copied" : "Not copied";
  setTimeout(() => (words.textContent = label), 2000);
}
for (const button of document.querySelectorAll("[data-copy]"))
  button.addEventListener("click", () => copy(button));

// Talking to the proxy

/** Show one of the page's three screens. */
function showScreen(shown) {
  for (const name of ["loading", "login", "app"])
    $(`#${name}`).hidden = name !== shown;
}

/** Nobody is logged in; `problem` says why that cannot change now. */
function showLogin(problem = "") {
  clearTimeout(timer);
  latest += 1; // an answer still on its way is from the login that ended
  state = undefined;
  // Connection ids start over when the proxy restarts, which also ends our login.
  for (const row of rows.values()) {
    row.details.remove();
    row.remove();
  }
  rows.clear();
  userPage.clear();
  for (const dialog of document.querySelectorAll("dialog[open]"))
    dialog.close();
  settings.clear();
  const returned = $("#login").hidden;
  showScreen("login");
  $("#login").classList.toggle("offline", problem !== "");
  setText($("#login .status"), problem ? "Not answering" : "Running");
  setText($("#login .error"), problem);
  if (returned) $("#login input").focus();
}

function showOffline(offline) {
  $("#offline").hidden = !offline;
  $("#app").classList.toggle("offline", offline);
}

let timer;
let latest = 0;
async function refresh() {
  clearTimeout(timer);
  const mine = ++latest;
  try {
    const answer = await api("state");
    if (mine !== latest) return;
    state = answer;
    const returned =
      $("#app").hidden || $("#app").classList.contains("offline");
    showScreen("app");
    showOffline(false);
    if (returned && inSettings()) settings.load();
    show();
  } catch (error) {
    if (mine !== latest) return;
    if (error.status === 401) return showLogin();
    if (state) {
      showOffline(true);
      show();
    } else {
      showLogin(NOT_ANSWERING);
    }
  }
  timer = setTimeout(refresh, document.hidden ? 10_000 : 1000);
}
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !$("#app").hidden) refresh();
});

/** Do something and show its result; return the error text, if any. */
async function act(path, data) {
  try {
    await api(path, data);
  } catch (error) {
    if (error.status === 401) showLogin();
    return error instanceof ApiError
      ? error.message
      : "Could not reach the web UI. Try again.";
  }
  await refresh();
  return "";
}

/** Show on the button that `work` is going on. */
async function whileBusy(button, work) {
  const focused = document.activeElement === button;
  button.disabled = true;
  button.ariaBusy = "true";
  const result = await work();
  button.disabled = false;
  button.ariaBusy = null;
  // Disabling it took the focus away.
  if (focused && document.activeElement === document.body) button.focus();
  return result;
}

/** `submit` gets the form's fields and returns the error text to show, if any. */
function onSubmit(form, submit) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const error = await whileBusy($("[data-submit]", form), () =>
      submit(form.elements),
    );
    // If the login ended meanwhile, the form is gone and starts over next time.
    $(".error", form).textContent = form.closest("[hidden]") ? "" : error;
  });
}

onSubmit($("#login"), async ({ password }) => {
  let error = await act("login", { password: password.value });
  // The password was right, but then the proxy stopped answering.
  if (!error && !state) error = $("#login .error").textContent;
  if (error) password.select();
  else password.form.reset();
  return error;
});

$("#logout").addEventListener("click", async ({ currentTarget }) => {
  const error = await whileBusy(currentTarget, () => act("logout", {}));
  if (!error) showLogin();
  else if (state) toast(`Still logged in. ${error}`);
});

// Dialogs

function setUpDialog(dialog, submit) {
  const form = $("form", dialog);
  let closed = 0; // how many times
  $("[data-cancel]", dialog).addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    closed += 1;
    form.reset();
  });
  onSubmit(form, async (fields) => {
    const before = closed;
    const error = await submit(fields);
    if (closed !== before) {
      // Closed while waiting, and maybe opened again for something else.
      if (error && state) toast(error);
      return "";
    }
    if (!error) dialog.close();
    return error;
  });
}

let editing = null; // the user whose password is being changed, or null for a new one
let removing = null;
const userDialog = $("#user-dialog");
const removeDialog = $("#remove-dialog");

function openUserDialog(name = null) {
  editing = name;
  const { name: nameInput, password } = $("form", userDialog).elements;
  $("h2", userDialog).textContent =
    name === null ? "Add user" : "Change password";
  $("[data-submit]", userDialog).textContent =
    name === null ? "Add user" : "Change password";
  $("#user-note").textContent =
    name === null
      ? "Copy the password before you save. It is not shown again."
      : "Copy the password before you save. This user’s open connections end.";
  $(".error", userDialog).textContent = "";
  nameInput.value = name ?? "";
  nameInput.readOnly = name !== null;
  userDialog.showModal();
  (name === null ? nameInput : password).focus();
}

function openRemoveDialog(name) {
  removing = name;
  $("h2", removeDialog).textContent = `Remove ${name}?`;
  $("#last-user").hidden = !state.open_without_users || state.users.length > 1;
  $(".error", removeDialog).textContent = "";
  removeDialog.showModal();
}

$("#add-user").addEventListener("click", () => openUserDialog());
$("#generate").addEventListener("click", () => {
  const random = crypto.getRandomValues(new Uint8Array(15));
  // Letters and digits only, so it can be pasted into any program or URL.
  const text = btoa(String.fromCharCode(...random))
    .replace(/\+/g, "x")
    .replace(/\//g, "y");
  $("form", userDialog).elements.password.value = text;
});
setUpDialog(userDialog, async ({ name, password }) => {
  const [user, replace] = [name.value, editing !== null];
  const error = await act("users/save", {
    name: user,
    password: password.value,
    replace,
  });
  if (!error)
    toast(replace ? `Changed the password of ${user}` : `Added ${user}`);
  return error;
});
setUpDialog(removeDialog, async () => {
  const name = removing;
  const error = await act("users/remove", { name });
  if (!error) {
    toast(`Removed ${name}`);
    if (userInHash() === name) {
      history.replaceState(null, "", "#users");
      showView();
    }
  }
  return error;
});

function point(across) {
  if (!state) return;
  pointed = Math.max(0, seconds - 1 - Math.floor(across * seconds));
  showPointed();
}
/** `move` gets how far across the node the pointer is, from 0 to 1. */
function onPoint(node, move, leave) {
  const track = ({ clientX }) => {
    const { left, width } = node.getBoundingClientRect();
    move((clientX - left) / width);
  };
  node.addEventListener("pointerdown", track);
  node.addEventListener("pointermove", track);
  node.addEventListener("pointerleave", leave);
}
const showDays = setUpDays($("#days"), () => state.days);
onPoint($("#cloth"), point, () => {
  pointed = null;
  if (state) showPointed();
});
addEventListener("resize", () => {
  if (!state) return;
  showTraffic();
  showDays();
  userPage.show();
});

const userPage = setUpUser({
  $,
  api,
  element,
  setText,
  ifChanged,
  cell,
  tableRow,
  showSection,
  setUpDays,
  eventRow,
  disconnectButton,
  monogram,
  bytes,
  duration,
  clock,
  counted,
  withoutPort,
  target,
  use,
  getState: () => state,
  changePassword: (name) => openUserDialog(name),
  remove: (name) => openRemoveDialog(name),
});
const settings = setUpSettings({
  $,
  api,
  act,
  toast,
  element,
  onSubmit,
  whileBusy,
});
showView();
refresh();
