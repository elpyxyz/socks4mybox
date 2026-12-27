// What is going on, in sentences.

import { ownerOf } from "../components/people";
import { counted, withoutPort } from "../format";
import type { Connection, ProxyEvent, ProxyState } from "../types";

/** Longer names would make the sentence hard to read, so they are only counted. */
const LONGEST_NAME = 24;

/** Everyone with an open connection, those with a name first and by it. */
export function owners(connections: Connection[]) {
  const all = new Map<string, Connection[]>();
  for (const connection of connections) {
    const key = ownerOf(connection);
    const theirs = all.get(key);
    if (theirs) theirs.push(connection);
    else all.set(key, [connection]);
  }
  return [...all]
    .map(([key, items]) => ({ key, items, user: items[0]!.user }))
    .sort(
      (a, b) =>
        Number(a.user === null) - Number(b.user === null) || a.key.localeCompare(b.key),
    );
}

/** Who is using the proxy, such as "alice and bob are using the proxy". */
export function whoIsOn({ connections, needs_login, users }: ProxyState): string {
  const all = owners(connections);
  if (!all.length) {
    return needs_login && !users.length
      ? "Nobody can use the proxy yet"
      : "Nobody is using the proxy right now";
  }
  const names = all.flatMap(({ user }) => (user === null ? [] : [user]));
  const nameless = all.length - names.length;
  const short = names.length < 3 && names.every((name) => name.length <= LONGEST_NAME);
  const who = names.length ? (short ? names : [counted(names.length, "user")]) : [];
  if (nameless) who.push(`${counted(nameless, "computer")} without a login`);
  const list = new Intl.ListFormat("en").format(who);
  return `${list} ${all.length === 1 ? "is" : "are"} using the proxy`;
}

/** Which sites somebody is connected to. */
export function sites(connections: Connection[]): string {
  const [first, ...others] = new Set(connections.flatMap(({ host }) => host || []));
  if (!first) return "has not asked for a site yet";
  const more = others.length ? ` and ${counted(others.length, "other site")}` : "";
  return `is connected to ${first}${more}`;
}

export interface Problem {
  text: string;
  /** Whether somebody was kept out, rather than a site being out of reach. */
  refused: boolean;
  times: number;
  last: number;
}

/** The failed requests and refused logins, each kind once. `events` has the newest first. */
export function problems(events: ProxyEvent[], users: string[]): Problem[] {
  const all = new Map<string, Problem>();
  for (const event of events) {
    if (event.kind === "closed") continue;
    const text = describe(event, users);
    const known = all.get(text);
    if (known) known.times += 1;
    else all.set(text, { text, refused: event.kind === "login", times: 1, last: event.time });
  }
  return [...all.values()];
}

function describe({ kind, client, user, target, detail }: ProxyEvent, users: string[]) {
  const from = withoutPort(client);
  if (kind === "failed") {
    const who = user ?? `A program at ${from}`;
    return target
      ? `${who} could not reach ${target}: ${detail}`
      : `${who} sent a request that makes no sense: ${detail}`;
  }
  // A name that no user has can be a password typed in the wrong place.
  const whose = user !== null && users.includes(user) ? ` for ${user}` : "";
  switch (detail) {
    case "wrong login":
      return whose
        ? `Someone at ${from} gave a wrong password${whose}`
        : `Someone at ${from} tried to log in as a user who does not exist`;
    case "too many wrong logins":
      return `Someone at ${from} gave too many wrong passwords${whose} and has to wait a minute`;
    case "GSSAPI login refused":
      return `A Kerberos login from ${from} was refused`;
    default:
      return `A program at ${from} did not log in, but has to`;
  }
}
