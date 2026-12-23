import { drawCloth } from "./cloth.js";

const $ = (selector, root = document) => root.querySelector(selector);

class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

async function api(path, data) {
  const options = data && {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  };
  const response = await fetch(`/api/${path}`, options);
  // nginx answers with HTML when the proxy is down or it limits login attempts.
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) {
    const fallback =
      response.status === 429
        ? "Too many attempts. Wait a minute, then try again."
        : "The proxy is not answering. Check that its container is running.";
    throw new ApiError(response.status, answer.error ?? fallback);
  }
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
  return `${unit && count < 9.95 ? count.toFixed(1).replace(".0", "") : Math.round(count)} ${units[unit]}`;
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

const clock = (time) => new Date(time * 1000).toLocaleTimeString();
const address = ({ host, port }) => (host.includes(":") ? `[${host}]:${port}` : `${host}:${port}`);
// A UDP relay has many destinations over time, or none yet; this is the latest.
const target = (connection) => (connection.udp ? `UDP ${connection.host && address(connection)}` : address(connection));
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

function showTraffic() {
  const { perStitch, seconds } = drawCloth($("#cloth"), state.history);
  setText($("#scale"), `The last ${counted(seconds, "second")}. One stitch is ${bytes(perStitch)}.`);
  const back = pointed === null ? 0 : Math.min(pointed, state.history.length - 1);
  const [sent, received] = state.history.at(-1 - back);
  const when = pointed === null ? "/s" : ` ${back} s ago`;
  setText($("#received"), `Received ${bytes(received)}${when}`);
  setText($("#sent"), `Sent ${bytes(sent)}${when}`);
}

// Rows are kept between updates so that a focused button stays focused.
const rows = new Map();

function showConnections() {
  const { connections, now } = state;
  $("#no-connections").hidden = connections.length > 0;
  $("#connections").hidden = connections.length === 0;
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
      const button = element("button", { className: "quiet small", textContent: "Disconnect" });
      button.setAttribute("aria-label", `Disconnect ${target(connection)}`);
      button.addEventListener("click", async () => {
        button.disabled = true;
        await act("connections/close", { id: connection.id });
        button.disabled = false;
      });
      row = element(
        "tr",
        {},
        element("td"),
        element("td", { textContent: connection.user ?? "" }),
        element("td", { textContent: connection.client }),
        element("td", { className: "number" }),
        element("td", { className: "number" }),
        element("td", { className: "number" }),
        element("td", { className: "number" }, button),
      );
      rows.set(connection.id, row);
      $("#connections tbody").prepend(row);
    }
    setText(row.cells[0], target(connection));
    setText(row.cells[3], bytes(connection.received));
    setText(row.cells[4], bytes(connection.sent));
    setText(row.cells[5], duration(now - connection.started));
  }
}

function describe(event) {
  if (event.kind === "login") {
    const text =
      { "wrong login": "Wrong username or password", "GSSAPI login refused": "Kerberos login refused" }[event.detail] ??
      "Did not offer a login";
    return element("td", { className: "bad", textContent: text });
  }
  if (event.kind === "failed") {
    const text = event.target ? `${event.target}: ${event.detail}` : `Bad request: ${event.detail}`;
    return element("td", { className: "warn", textContent: text });
  }
  return element("td", { textContent: `${event.target}, open for ${duration(event.seconds)}` });
}

function showEvents() {
  const { events } = state;
  $("#no-events").hidden = events.length > 0;
  $("#events").hidden = events.length === 0;
  $("#events tbody").replaceChildren(
    ...events.map((event) => {
      const moved = event.kind === "closed";
      return element(
        "tr",
        {},
        describe(event),
        element("td", { textContent: event.user ?? "" }),
        element("td", { textContent: event.client }),
        element("td", { className: "number", textContent: moved ? bytes(event.received) : "" }),
        element("td", { className: "number", textContent: moved ? bytes(event.sent) : "" }),
        element("td", { className: "number", textContent: clock(event.time) }),
      );
    }),
  );
}

function showUsers() {
  $("#no-users").hidden = state.users.length > 0;
  $("#users").replaceChildren(
    ...state.users.map((name) => {
      const change = element("button", { className: "quiet small", textContent: "Change password" });
      change.addEventListener("click", () => openUserDialog(name));
      const remove = element("button", { className: "quiet small", textContent: "Remove" });
      remove.setAttribute("aria-label", `Remove ${name}`);
      remove.addEventListener("click", () => openRemoveDialog(name));
      return element(
        "li",
        {},
        element("div", { className: "name", textContent: name }),
        element("div", { className: "actions" }, change, remove),
      );
    }),
  );
  const host = location.hostname;
  const user = /^[\w.-]+$/.test(state.users[0] ?? "") ? state.users[0] : "USERNAME";
  setText($("#server"), host.replace(/^\[|\]$/g, ""));
  setText($("#port"), String(state.port));
  setText(
    $("#command"),
    `curl --proxy socks5h://${host}:${state.port} \\\n  --proxy-user ${user} \\\n  https://example.com`,
  );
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
  const { now, started, connections, opened, sent, received } = state;
  setText(
    $("#summary"),
    `Running for ${duration(now - started)}. ${counted(connections.length, "connection")} open, ` +
      `${opened} in total, ${bytes(sent + received)} carried.`,
  );
  showTraffic();
  showConnections();
  ifChanged("events", state.events, showEvents);
  ifChanged("users", state.users, showUsers);
}

// Talking to the proxy

function showLogin() {
  clearTimeout(timer);
  // Connection ids start over when the proxy restarts, which also ends our login.
  for (const row of rows.values()) row.remove();
  rows.clear();
  for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close();
  $("#app").hidden = true;
  $("#login").hidden = false;
  $("#login input").focus();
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
    $("#login").hidden = true;
    $("#app").hidden = false;
    $("#offline").hidden = true;
    show();
  } catch (error) {
    if (mine !== latest) return;
    if (error.status === 401) return showLogin();
    if (state) {
      $("#offline").hidden = false;
    } else {
      showLogin();
      $("#login .error").textContent = "The proxy is not answering. Check that its container is running.";
    }
  }
  if (state) timer = setTimeout(refresh, document.hidden ? 10_000 : 1000);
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
    return error instanceof ApiError ? error.message : "Could not reach the web UI. Try again.";
  }
  await refresh();
  return "";
}

$("#login").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  $("button", form).disabled = true;
  const error = await act("login", { password: form.elements.password.value });
  $("button", form).disabled = false;
  $(".error", form).textContent = error;
  if (error) form.elements.password.select();
  else form.reset();
});

$("#logout").addEventListener("click", async () => {
  await act("logout", {});
  state = undefined;
});

// Dialogs

function setUpDialog(dialog, submit) {
  const form = $("form", dialog);
  $("[data-cancel]", dialog).addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => form.reset());
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = $("[data-submit]", dialog);
    button.disabled = true;
    const error = await submit(form.elements);
    button.disabled = false;
    $(".error", dialog).textContent = error;
    if (!error) dialog.close();
  });
}

let editing = null; // the user whose password is being changed, or null for a new one
let removing = null;
const userDialog = $("#user-dialog");
const removeDialog = $("#remove-dialog");

function openUserDialog(name = null) {
  editing = name;
  const { name: nameInput, password } = $("form", userDialog).elements;
  $("h2", userDialog).textContent = name === null ? "Add user" : "Change password";
  $("[data-submit]", userDialog).textContent = name === null ? "Add user" : "Change password";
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
  $(".error", removeDialog).textContent = "";
  removeDialog.showModal();
}

$("#add-user").addEventListener("click", () => openUserDialog());
$("#generate").addEventListener("click", () => {
  const random = crypto.getRandomValues(new Uint8Array(15));
  // Letters and digits only, so it can be pasted into any program or URL.
  const text = btoa(String.fromCharCode(...random)).replace(/\+/g, "x").replace(/\//g, "y");
  $("form", userDialog).elements.password.value = text;
});
setUpDialog(userDialog, ({ name, password }) =>
  act("users/save", { name: name.value, password: password.value, replace: editing !== null }),
);
setUpDialog(removeDialog, () => act("users/remove", { name: removing }));

$("#cloth").addEventListener("pointermove", (event) => {
  if (!state) return;
  const { width } = $("#cloth").getBoundingClientRect();
  const { seconds } = drawCloth($("#cloth"), state.history);
  pointed = Math.max(0, seconds - 1 - Math.floor((event.offsetX / width) * seconds));
  showTraffic();
});
$("#cloth").addEventListener("pointerleave", () => {
  pointed = null;
  if (state) showTraffic();
});
addEventListener("resize", () => state && showTraffic());

refresh();
