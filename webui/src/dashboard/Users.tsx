import { Button } from "../components/Button";
import { Icon } from "../components/Icon";
import { Card } from "../components/layout";
import { UserLink } from "../components/people";
import { Monogram, Note } from "../components/text";
import { bytes, counted, monogram } from "../format";
import type { ProxyState } from "../types";
import { useProxyStateNow } from "../useProxy";
import type { UserDialogs } from "../useUserDialogs";

/** What a user has open now. */
export function inUse({ connections }: ProxyState, name: string): string {
  const open = connections.filter(({ user }) => user === name);
  const moved = open.reduce((sum, { sent, received }) => sum + sent + received, 0);
  return open.length
    ? `${counted(open.length, "connection")} open, ${bytes(moved)} so far`
    : "Not connected";
}

export function usageOf({ usage }: ProxyState, name: string) {
  return Object.hasOwn(usage, name) ? usage[name] : undefined; // one may be called "toString"
}

/** Who may use the proxy. */
export function Users({ dialogs, onPhone }: { dialogs: UserDialogs; onPhone: boolean }) {
  const state = useProxyStateNow();
  const { users } = state;
  return (
    <Card
      icon="users"
      title="Users"
      action={
        <Button onClick={dialogs.add}>
          <Icon name="add" />
          Add user
        </Button>
      }
      onPhone={onPhone}
    >
      {users.length === 0 ? (
        <Note>{withoutUsers(state)}</Note>
      ) : (
        <ul>
          {users.map((name) => (
            <li
              key={name}
              className="flex flex-wrap items-center gap-x-4 gap-y-[0.6rem] border-t border-border py-[0.9rem] last:pb-0"
            >
              <div className="relative flex min-w-0 flex-[1_1_12rem] items-center gap-3 leading-[1.35]">
                <Monogram letters={monogram(name)} />
                <div className="min-w-0">
                  <div className="text-[1.125rem] font-semibold wrap-anywhere whitespace-pre-wrap">
                    {/* All of the user is the link. */}
                    <UserLink name={name} className="after:absolute after:inset-0" />
                  </div>
                  <div className="text-pretty text-text-muted">{summary(state, name)}</div>
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button
                  size="small"
                  aria-label={`Change password of ${name}`}
                  onClick={() => dialogs.changePassword(name)}
                >
                  Change password
                </Button>
                <Button
                  size="small"
                  aria-label={`Remove ${name}`}
                  onClick={() => dialogs.remove(name)}
                >
                  Remove
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function summary(state: ProxyState, name: string): string {
  const total = usageOf(state, name);
  const past = total ? `, ${bytes(total.sent + total.received)} in the last year` : "";
  return inUse(state, name) + past;
}

function withoutUsers({ needs_login, local }: ProxyState): string {
  if (needs_login)
    return "Nobody can use the proxy yet. Add a user to let the first program in.";
  const who = local
    ? "Programs on the proxy’s machine"
    : "All programs that can reach the proxy";
  return `${who} can use it without a login. Add a user to give a program one of its own.`;
}
