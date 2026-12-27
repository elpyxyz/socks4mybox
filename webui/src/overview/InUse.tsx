import { buttonClasses } from "../components/Button";
import { Card } from "../components/layout";
import { Anonymous, UserLink } from "../components/people";
import { Monogram, Note } from "../components/text";
import { bytes, withoutPort } from "../format";
import { useProxyStateNow } from "../useProxy";
import { owners, sites } from "./words";

const MOST = 5;

/** Who has a connection open, and to where. */
export function InUse() {
  const { connections, needs_login, users } = useProxyStateNow();
  const all = owners(connections);
  const locked = needs_login && !users.length;
  return (
    <Card icon="users" title="Who is using it now">
      {all.length === 0 ? (
        <Note>
          {locked
            ? "Every program has to log in, and there is no user yet. Add one to let the first program in."
            : "Programs show up here while they are connected. To get one going, enter the proxy in its settings."}
        </Note>
      ) : (
        <ul>
          {all.slice(0, MOST).map(({ key, items, user }) => (
            <li key={key} className="flex items-center gap-3 border-t border-border py-3">
              <Monogram name={user ?? ""} />
              <div className="min-w-0 grow">
                <div className="font-semibold wrap-anywhere">
                  {user === null ? (
                    <>
                      <Anonymous /> at {withoutPort(items[0]!.client)}
                    </>
                  ) : (
                    <UserLink name={user} />
                  )}
                </div>
                <Note className="wrap-anywhere">{sites(items)}</Note>
              </div>
              <span className="whitespace-nowrap" title="Moved by these connections so far">
                {bytes(items.reduce((sum, { sent, received }) => sum + sent + received, 0))}
              </span>
            </li>
          ))}
        </ul>
      )}
      <a
        className={`${buttonClasses({ look: "quiet", size: "small" })} mt-4 self-start`}
        href={all.length ? "#connections" : locked ? "#users" : "#connect"}
      >
        {all.length > MOST
          ? `See all ${all.length} and their connections`
          : all.length
            ? "See the connections"
            : locked
              ? "Go to users"
              : "Connect a program"}
      </a>
    </Card>
  );
}
