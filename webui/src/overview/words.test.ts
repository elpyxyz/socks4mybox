import { expect, test } from "vitest";
import type { Connection, ProxyEvent, ProxyState } from "../types";
import { problems, sites, whoIsOn } from "./words";

const connection = (user: string | null, client = "10.0.0.1:5000", host = "a.example") =>
  ({ user, client, host }) as Connection;

const who = (connections: Connection[], more: Partial<ProxyState> = {}) =>
  whoIsOn({ connections, needs_login: false, users: [], ...more } as ProxyState);

test("who is using the proxy, in one sentence", () => {
  expect(who([])).toBe("Nobody is using the proxy right now");
  expect(who([], { needs_login: true })).toBe("Nobody can use the proxy yet");
  expect(who([connection("bob"), connection("bob")])).toBe("bob is using the proxy");
  expect(who([connection("bob"), connection("alice")])).toBe(
    "alice and bob are using the proxy",
  );
  expect(who([connection(null), connection("bob"), connection("alice")])).toBe(
    "alice, bob, and 1 computer without a login are using the proxy",
  );
  expect(who(["a", "b", "c"].map((name) => connection(name)))).toBe(
    "3 users are using the proxy",
  );
  expect(who([connection("x".repeat(200))])).toBe("1 user is using the proxy");
  expect(who([connection(null), connection(null, "10.0.0.2:1")])).toBe(
    "2 computers without a login are using the proxy",
  );
});

test("the sites somebody is connected to, each counted once", () => {
  const to = (...hosts: string[]) => sites(hosts.map((host) => connection("a", "", host)));
  expect(to("one", "one", "two", "three")).toBe("is connected to one and 2 other sites");
  expect(to("", "one")).toBe("is connected to one");
  expect(to("")).toBe("has not asked for a site yet");
});

const event = (some: Partial<ProxyEvent>): ProxyEvent => ({
  kind: "login",
  client: "10.0.0.9:5000",
  user: null,
  target: "",
  detail: "wrong login",
  seconds: 0,
  time: 100,
  sent: 0,
  received: 0,
  ...some,
});

test("the same problem is told once, with how often and when it was last", () => {
  const events = [
    event({ user: "alice", time: 300 }),
    event({ kind: "closed", time: 250 }),
    event({ user: "alice", time: 200, client: "10.0.0.9:6000" }),
    event({ kind: "failed", user: "bob", target: "a.example:25", detail: "timed out" }),
  ];
  expect(problems(events, ["alice", "bob"])).toEqual([
    {
      text: "Someone at 10.0.0.9 gave a wrong password for alice",
      refused: true,
      times: 2,
      last: 300,
    },
    {
      text: "bob could not reach a.example:25: timed out",
      refused: false,
      times: 1,
      last: 100,
    },
  ]);
});

test("a name that no user has is not repeated, as it can be a password", () => {
  for (const detail of ["wrong login", "too many wrong logins", "GSSAPI login refused"]) {
    const [problem] = problems([event({ user: "hunter2", detail })], ["alice"]);
    expect(problem!.text).not.toContain("hunter2");
  }
});
