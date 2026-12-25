// How the users of the proxy are named in lists and tables.

import { withoutPort } from "../format";
import { userAddress } from "../useView";
import { Cell, Row } from "./Table";
import { Button } from "./Button";
import type { ReactNode } from "react";

// Stands for no login. A real user could be called Anonymous too, so it is written in
// italics and says what it means.
export const ANONYMOUS = "Anonymous";
export const NO_LOGIN = "No login was used";

export function Anonymous({ client }: { client?: string }) {
  return (
    <span
      className="italic"
      title={client ? `${NO_LOGIN}, by ${withoutPort(client)}` : NO_LOGIN}
    >
      {ANONYMOUS}
    </span>
  );
}

/** A user's name, which leads to their page. `className` can make more than the name
    clickable. */
export function UserLink({ name, className = "" }: { name: string; className?: string }) {
  return (
    <a
      className={`underline decoration-border underline-offset-[0.2em] hover:text-accent hover:decoration-current ${className}`}
      href={userAddress(name)}
    >
      {name}
    </a>
  );
}

interface Owned {
  user: string | null;
  client: string;
}

/** The group a connection or an event belongs to: its user, or its address. */
export const ownerOf = ({ user, client }: Owned) => user ?? `\0${withoutPort(client)}`;

interface OwnerRowProps {
  /** One of what is in the group. */
  first: Owned;
  /** What is in it, such as "connections". */
  noun: string;
  /** How many of them there are, in words. */
  count: string;
  /** The user's name, if not as a link. */
  name?: ReactNode;
  folded: boolean;
  onFold: () => void;
  /** The cells between the name and the button. */
  children: ReactNode;
}

/** The row above one user's connections or events, which folds them away. */
export function OwnerRow({
  first,
  noun,
  count,
  name,
  folded,
  onFold,
  children,
}: OwnerRowProps) {
  const { user, client } = first;
  const whose =
    user === null ? `anonymous ${noun} of ${withoutPort(client)}` : `the ${noun} of ${user}`;
  const action = folded ? "Show" : "Hide";
  return (
    <Row className="owner">
      <Cell kind="main" label="User">
        <span>
          {user === null ? <Anonymous client={client} /> : (name ?? <UserLink name={user} />)}
        </span>
        <small>{count}</small>
      </Cell>
      {children}
      <Cell kind="tools">
        <Button
          look="quiet"
          size="small"
          aria-label={`${action} ${whose}`}
          aria-expanded={!folded}
          onClick={onFold}
        >
          {action}
        </Button>
      </Cell>
    </Row>
  );
}
