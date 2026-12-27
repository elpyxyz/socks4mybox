import { Button } from "../components/Button";
import { Icon } from "../components/Icon";
import { PAGE_CARD, PageHead, Tray } from "../components/layout";
import { UserLink } from "../components/people";
import { Monogram } from "../components/text";
import { bytes, counted } from "../format";
import type { ProxyState } from "../types";
import { inUse, usageOf } from "../usage";
import { useProxyStateNow } from "../useProxy";
import type { UserDialogs } from "../useUserDialogs";

/** Who may use the proxy. */
export function UsersPage({ dialogs }: { dialogs: UserDialogs }) {
  const state = useProxyStateNow();
  const { users } = state;
  return (
    <>
      <PageHead
        title={
          users.length
            ? `${counted(users.length, "user")} can log in`
            : "There are no users yet"
        }
        note={whoGetsIn(state)}
        actions={
          <Button onClick={dialogs.add}>
            <Icon name="add" />
            Add user
          </Button>
        }
      />
      {users.length > 0 && (
        <Tray>
          <section aria-label="Users" className={`grow ${PAGE_CARD}`}>
            <ul>
              {users.map((name) => (
                <li
                  key={name}
                  className="flex flex-wrap items-center gap-x-4 gap-y-[0.6rem] border-t border-border py-4 first:border-t-0 first:pt-0 last:pb-0"
                >
                  <div className="relative flex min-w-0 flex-[1_1_12rem] items-center gap-3 leading-[1.35]">
                    <Monogram name={name} />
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
          </section>
        </Tray>
      )}
    </>
  );
}

function summary(state: ProxyState, name: string): string {
  const total = usageOf(state, name);
  const past = total ? `, ${bytes(total.sent + total.received)} in the last year` : "";
  return inUse(state, name) + past;
}

/** Who can use the proxy, besides these users. */
function whoGetsIn({ needs_login, local, users }: ProxyState): string {
  if (needs_login) {
    return users.length
      ? "Every program has to log in as one of them. Give each person or device its own, so that you can tell them apart."
      : "Nobody can use the proxy yet. Add a user to let the first program in.";
  }
  const who = local
    ? "Programs on the proxy’s machine"
    : "All programs that can reach the proxy";
  return users.length
    ? `${who} can also use it without a login. You can change that in the settings.`
    : `${who} can use it without a login. Add a user to give a program one of its own.`;
}
