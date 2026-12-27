import { Card } from "../components/layout";
import { Note } from "../components/text";
import { clock, counted, withoutPort } from "../format";
import type { Connection, ProxyEvent } from "../types";

interface AddressesProps {
  connections: Connection[];
  events: ProxyEvent[];
  now: number;
}

/** Where the user's programs are, those that are connected now first. */
export function Addresses({ connections, events, now }: AddressesProps) {
  const places = new Map<string, { open: number; last: number; refused: boolean }>();
  const at = (client: string) => {
    const address = withoutPort(client);
    const place = places.get(address) ?? { open: 0, last: 0, refused: true };
    places.set(address, place);
    return place;
  };
  for (const { client } of connections) at(client).open += 1;
  for (const { client, time, kind } of events) {
    const place = at(client);
    place.last = Math.max(place.last, time);
    if (kind !== "login") place.refused = false;
  }
  const sorted = [...places].sort(([, a], [, b]) => b.open - a.open || b.last - a.last);

  return (
    <Card
      icon="connect"
      title="Used from"
      note="The addresses in the open connections and the recent activity."
    >
      {sorted.length === 0 ? (
        <Note>None yet.</Note>
      ) : (
        <ul>
          {sorted.map(([address, { open, last, refused }]) => {
            const only = !open && refused;
            return (
              <li
                key={address}
                className="border-t border-border py-3 wrap-anywhere last:pb-0"
              >
                <strong className="block font-semibold">{address}</strong>
                <span className={only ? "text-bad" : "text-text-muted"}>
                  {open
                    ? `${counted(open, "connection")} open`
                    : `${only ? "Only refused logins, last" : "Last seen"} ${clock(last, now)}`}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}
