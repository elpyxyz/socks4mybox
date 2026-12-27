import { memo } from "react";
import { buttonClasses } from "../components/Button";
import { Card } from "../components/layout";
import { Note } from "../components/text";
import { clock } from "../format";
import type { ProxyEvent } from "../types";
import { problems } from "./words";

const MOST = 4;

interface Props {
  events: ProxyEvent[];
  users: string[];
  /** Any time today, so that it need not be drawn again every second. */
  today: number;
}

/** What did not work lately, the newest first. */
export const Problems = memo(function Problems({ events, users, today }: Props) {
  const all = problems(events, users);
  return (
    <Card icon="warning" title="What went wrong lately">
      {all.length === 0 ? (
        <Note>Nothing. Sites out of reach and refused logins would show up here.</Note>
      ) : (
        <ul>
          {all.slice(0, MOST).map(({ text, refused, times, last }) => (
            <li key={text} className="border-t border-border py-3">
              <p className={`wrap-anywhere ${refused ? "text-bad" : "text-warn"}`}>{text}</p>
              <Note className="text-new-small">
                {times > 1 && `${times} times, the last one: `}
                {clock(last, today)}
              </Note>
            </li>
          ))}
        </ul>
      )}
      <a
        className={`${buttonClasses({ look: "quiet", size: "small" })} mt-4 self-start`}
        href="#connections"
      >
        See all recent activity
      </a>
    </Card>
  );
});
