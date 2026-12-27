import { readFileSync } from "node:fs";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { App } from "./App";
import type { Connection, LogEntry, ProxyState } from "./types";

// Stands in for the proxy, with one password and a login that is on or off.
let loggedIn: boolean;
let usage: ProxyState["usage"];
let daysError: string;
let down: boolean;
let users: string[];
let connections: Connection[];
let logs: LogEntry[];
let posted: { path: string; type: string | null; body: unknown }[];

const SITE_MAP = readFileSync("public/sitemap.xml", "utf8");
const NOW = Date.UTC(2026, 11, 25, 17) / 1000;

const state = (): ProxyState => ({
  now: NOW,
  started: NOW - 90,
  public_address: "198.51.100.7",
  public_address_failed: false,
  port: 1080,
  opened: 3,
  sent: 0,
  received: 0,
  history: Array.from({ length: 120 }, () => [0, 0]),
  needs_login: false,
  local: true,
  users,
  connections,
  events: [],
  days: [],
  usage,
});

const settings = {
  private_network: "block",
  block_networks: [],
  udp_address: "127.0.0.1",
  connections_per_user: 500,
  connections_in_total: 750,
  wrong_passwords: 10,
  anonymous: "local",
  control_center_host: "",
  control_center_port: 443,
  control_center_report: "all",
  control_center_orders: "refuse",
};

const docker = {
  SOCKS_BIND: "127.0.0.1",
  SOCKS_PORT: "1080",
  UDP_PORTS: "20000-20099",
  UI_BIND: "127.0.0.1",
  UI_PORT: "8088",
  UI_DOMAIN: "",
  PROXY_MEMORY: "512",
};

function connection(id: number, user: string | null, received: number): Connection {
  const client = `10.0.0.${id}:5000`;
  const host = `host${id}.example`;
  return { id, user, client, host, ip: "192.0.2.1", port: 443, started: NOW - 9, sent: 0, received, udp: false }; // prettier-ignore
}

const answer = (status: number, body: object) =>
  new Response(JSON.stringify(body), { status });

async function fakeProxy(address: string, options: RequestInit = {}) {
  if (address === "/sitemap.xml") return new Response(SITE_MAP);
  if (down) return new Response("", { status: 502 }); // as Caddy does
  const path = address.replace("/api/", "");
  const body = options.body ? JSON.parse(String(options.body)) : undefined;
  if (options.method === "POST")
    posted.push({ path, type: new Headers(options.headers).get("content-type"), body });
  if (path === "login") {
    if (body.password !== "right")
      return answer(403, { error: "That password is not right." });
    loggedIn = true;
    return answer(200, {});
  }
  if (!loggedIn) return answer(401, { error: "Log in first." });
  switch (path) {
    case "state":
      return answer(200, state());
    case "settings":
      return answer(200, {
        settings,
        defaults: settings,
        most_connections: 750,
        docker,
        local: true,
        restart: { request: null, watched: true, error: "" },
      });
    case "logs":
      return answer(200, { logs });
    case "logout":
      loggedIn = false;
      return answer(200, {});
    case "users/save":
      if (users.includes(body.name)) return answer(409, { error: "There is one already." });
      users = [...users, body.name];
      return answer(200, {});
    case "users/remove":
      users = users.filter((name) => name !== body.name);
      return answer(200, {});
    case "users/days":
      return daysError ? answer(500, { error: daysError }) : answer(200, { days: [] });
    default:
      return answer(200, {});
  }
}

beforeEach(() => {
  loggedIn = true;
  usage = {};
  daysError = "";
  down = false;
  users = ["alice"];
  connections = [];
  logs = [];
  posted = [];
  location.hash = "";
  vi.stubGlobal("fetch", vi.fn(fakeProxy));
  // As in newer browsers, where it is not undefined.
  vi.stubGlobal(
    "scrollTo",
    vi.fn(async () => {}),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const button = (name: string | RegExp) => screen.getByRole("button", { name });
const press = (name: string | RegExp) => fireEvent.click(button(name));
const type = (field: HTMLElement, value: string) =>
  fireEvent.change(field, { target: { value } });

/** Go to a page from the menu. */
async function follow(name: string) {
  const menu = within(screen.getByRole("navigation", { name: "Pages" }));
  const link = () => menu.getByRole("link", { name: new RegExp(`^${name}`) });
  fireEvent.click(link());
  await waitFor(() => expect(link().getAttribute("aria-current")).toBe("page"));
}

async function open(page = "") {
  location.hash = page;
  render(<App />);
  await screen.findByText(/^Running for/);
}

test("logging in with a wrong and the right password, and out", async () => {
  loggedIn = false;
  render(<App />);
  type(await screen.findByLabelText("Password"), "wrong");
  press("Log in");
  await screen.findByText("That password is not right.");
  type(screen.getByLabelText("Password"), "right");
  press("Log in");
  await screen.findByText(/^Running for/);
  press("Log out");
  await waitFor(() => expect(button("Log in")).toBeTruthy());
  expect(loggedIn).toBe(false);
  // The proxy refuses other types, as other sites could send those.
  expect(new Set(posted.map((request) => request.type))).toEqual(
    new Set(["application/json"]),
  );
});

test("a login that ends by itself leads to the login page", async () => {
  await open();
  loggedIn = false;
  press("Check connection");
  await waitFor(() => expect(button("Log in")).toBeTruthy());
});

test("the last numbers stay while the proxy is down, until it is back", async () => {
  await open();
  down = true;
  press("Check connection");
  await screen.findByText("Connection check failed");
  screen.getByText(/last known numbers/);
  down = false;
  await screen.findByText(/^Running for/, {}, { timeout: 3000 });
  expect(screen.queryByText(/last known numbers/)).toBeNull();
});

test("adding a user, also right after closing the dialog", async () => {
  await open("#users");
  press("Add user");
  press("Cancel");
  press("Add user"); // while the first one still fades out
  const dialog = within(screen.getByRole("dialog"));
  type(dialog.getByLabelText("Username"), "bob");
  fireEvent.click(dialog.getByRole("button", { name: "Generate password" }));
  const password = dialog.getByLabelText<HTMLInputElement>("Password").value;
  expect(password).toMatch(/^[A-Za-z0-9]{20}$/);
  fireEvent.click(dialog.getByRole("button", { name: "Add user" }));
  await screen.findByText("Added bob");
  expect(posted.at(-1)!.body).toEqual({ name: "bob", password, replace: false });
});

test("removing a user leaves their page, but only after asking", async () => {
  await open("#user/alice");
  press("Remove");
  await screen.findByText("Remove alice?");
  expect(users).toEqual(["alice"]);
  press("Remove user");
  await screen.findByText("Removed alice");
  expect(location.hash).toBe("#users");
});

test("following a link to a user and going elsewhere", async () => {
  await open();
  location.hash = "#user/alice";
  await waitFor(() => expect(document.activeElement?.textContent).toBe("alice"));
  await follow("Overview");
  expect(screen.queryByText("Used from")).toBeNull();
  await follow("Settings");
  await screen.findByLabelText("Connections per user");
});

test("a user's page says so if their days cannot be read", async () => {
  usage = { alice: { opened: 1, sent: 2, received: 3 } };
  daysError = "The database could not be read (disk I/O error).";
  await open("#user/alice");
  await screen.findByText(/days could not be read.*disk I\/O error/);
  expect(screen.getAllByText("Unknown")).toHaveLength(2);
});

test("a name is shown as text, whatever is in it", async () => {
  users = ["<img src=x>"];
  await open("#users");
  screen.getByText("<img src=x>");
  expect(document.querySelector('img[src="x"]')).toBeNull();
});

test("connections are grouped by user, fold away, and end", async () => {
  connections = [
    connection(1, "alice", 10),
    connection(2, "alice", 30),
    connection(3, null, 20),
  ];
  await open("#connections");
  screen.getByText("3 connections open");
  expect(screen.getAllByRole("button", { name: /^Details of/ })).toHaveLength(3);
  press("Hide the connections of alice");
  fireEvent.click(button(/^Details of/));
  press(/^Disconnect/);
  await waitFor(() =>
    expect(posted.at(-1)).toMatchObject({ path: "connections/close", body: { id: 3 } }),
  );
});

test("letting anyone in without a login is saved only after asking", async () => {
  await open("#settings");
  fireEvent.click(await screen.findByLabelText("From any machine"));
  fireEvent.click(screen.getAllByRole("button", { name: "Save" })[0]!);
  await screen.findByText("Let anyone in without a login?");
  expect(posted).toEqual([]);
  fireEvent.submit(screen.getByRole("dialog").querySelector("form")!);
  await screen.findByText("Saved the settings");
  expect(posted[0]).toMatchObject({ path: "settings/save", body: { anonymous: "anyone" } });
});

test("the control center's address is saved, with the port as a number", async () => {
  await open("#settings");
  await waitFor(() =>
    expect(
      screen.getByLabelText<HTMLInputElement>("Port", { selector: "#control-center-port" })
        .value,
    ).toBe("443"),
  );
  const host = screen.getByLabelText("IP address or domain");
  type(host, " control.example.com ");
  fireEvent.click(screen.getByLabelText("Only totals"));
  fireEvent.submit(host.closest("form")!);
  await screen.findByText("Saved the settings");
  expect(posted).toMatchObject([
    {
      path: "settings/save",
      body: {
        control_center_host: "control.example.com",
        control_center_port: 443,
        control_center_report: "totals",
        control_center_orders: "refuse",
      },
    },
  ]);
});

test("letting the control center make changes is saved only after asking", async () => {
  await open("#settings");
  const allow = await screen.findByLabelText("Make changes");
  await waitFor(() =>
    expect(screen.getByLabelText<HTMLInputElement>("Only watch").checked).toBe(true),
  );
  fireEvent.click(allow);
  fireEvent.submit(allow.closest("form")!);
  await screen.findByText("Let the control center make changes?");
  expect(posted).toEqual([]);
  press("Allow changes");
  await screen.findByText("Saved the settings");
  expect(posted[0]).toMatchObject({
    path: "settings/save",
    body: { control_center_orders: "allow" },
  });
});

test("the site map needs no login", async () => {
  loggedIn = false;
  location.hash = "#sitemap";
  render(<App />);
  await screen.findByText("Who may use the proxy.");
});

test("the connections are up to date again after another page was open", async () => {
  connections = [connection(1, "alice", 100)];
  await open("#connections");
  screen.getByText("1 connection open");
  await follow("Settings");
  connections = [];
  history.back();
  await screen.findByText("No connections open");
});

const entry = (id: number, severity: LogEntry["severity"], message: string): LogEntry => ({
  id,
  severity,
  event: `Event ${id}`,
  user: null,
  time: NOW + id,
  message,
});

test("the logs sort by severity, and a text that is cut off expands", async () => {
  // There is no layout here, so every text of more than 20 letters counts as cut off.
  vi.spyOn(Element.prototype, "scrollWidth", "get").mockImplementation(function (
    this: Element,
  ) {
    return this.textContent.length;
  });
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(20);
  const long = "a long text, <b>shown</b> as it is";
  logs = [entry(3, "info", "short"), entry(2, "error", long), entry(1, "info", "first")];
  await open();
  await follow("Logs");
  await screen.findByText("short");
  const events = () => screen.getAllByText(/^Event \d$/).map(({ textContent }) => textContent);
  expect(events()).toEqual(["Event 3", "Event 2", "Event 1"]);
  press("Severity");
  expect(events()).toEqual(["Event 2", "Event 3", "Event 1"]);

  expect(screen.getAllByRole("button", { name: /^Expand/ })).toHaveLength(1);
  press(/^Expand: Event 2/);
  expect(screen.getByText(long).className).not.toContain("truncate");
  press(/^Collapse: Event 2/);
  expect(screen.getByText(long).className).toContain("truncate");
  vi.restoreAllMocks();
});

test("the logs name the user, and mark an entry without a message", async () => {
  logs = [{ ...entry(2, "info", "connected"), user: "alice" }, entry(1, "error", "")];
  await open("#logs");
  const row = (text: string) => screen.getByText(text).closest("tr")!;
  await screen.findByText("connected");
  expect(row("connected").textContent).toContain("alice");
  expect(row("connected").className).not.toContain("missing");
  expect(row("No message").className).toContain("missing");
  press("User");
  expect(screen.getAllByText(/^Event \d$/)[0]?.textContent).toBe("Event 1");
});

test("many logs come in parts", async () => {
  logs = Array.from({ length: 130 }, (_, index) => entry(130 - index, "info", "text"));
  await open("#logs");
  await waitFor(() => expect(screen.getAllByText("text")).toHaveLength(100));
  press("Show more");
  expect(screen.getAllByText("text")).toHaveLength(130);
  expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
});

test("the overview says who is using the proxy, and to reach what", async () => {
  users = ["alice", "bob"];
  connections = [
    { ...connection(1, "bob", 10), host: "one.example" },
    { ...connection(2, "bob", 10), host: "two.example" },
    { ...connection(3, "alice", 10), host: "three.example" },
  ];
  await open();
  screen.getByRole("heading", { level: 1, name: "alice and bob are using the proxy" });
  screen.getByText("is connected to one.example and 1 other site");
  await follow("Users");
  screen.getByRole("heading", { level: 1, name: "2 users can log in" });
});

test("addresses from before the pages were split still lead somewhere", async () => {
  await open("#activity");
  screen.getByRole("heading", { level: 1, name: "No connections open" });
  location.hash = "#now";
  await screen.findByRole("heading", {
    level: 1,
    name: "Nobody is using the proxy right now",
  });
});
