import type { ReactNode } from "react";
import { useBusy } from "../useBusy";
import { useProxy } from "../useProxy";
import type { Page } from "../useView";
import { Icon, type IconName } from "./Icon";
import { useToast } from "./Toast";

interface Item {
  page: Page;
  icon: IconName;
  name: string;
  /** The rest of the name, where there is room for it. */
  more?: string;
  /** Whether it is left out on a phone, where another page leads there. */
  wideOnly?: boolean;
}

const ITEMS: Item[] = [
  { page: "overview", icon: "total", name: "Overview" },
  { page: "connections", icon: "now", name: "Connections" },
  { page: "users", icon: "users", name: "Users" },
  { page: "connect", icon: "connect", name: "Connect", more: " a program" },
  { page: "logs", icon: "logs", name: "Logs", wideOnly: true },
  { page: "settings", icon: "settings", name: "Settings" },
];

/** The item that stands for a page without one of its own, where there is one. */
const WITHIN: Partial<Record<Page, Page>> = { user: "users" };

const ITEM =
  "flex min-h-12 items-center gap-x-3 rounded-new-control px-4 transition-colors duration-[0.12s] sm:max-lg:flex-col sm:max-lg:justify-center sm:max-lg:gap-y-1 sm:max-lg:px-1 sm:max-lg:py-2 sm:max-lg:text-[0.8125rem] sm:max-lg:leading-tight";

interface Props {
  page: Page;
  /** The numbers beside the names. */
  counts: Partial<Record<Page, number>>;
  /** The logo and what belongs to it. */
  children: ReactNode;
}

/** What leads to every page: a column at the side, with only small names where the screen is
    not wide. On a phone it is a bar in reach of the thumb, and the rest is above the page. */
export function Menu({ page, counts, children }: Props) {
  const current = WITHIN[page] ?? page;
  return (
    <div className="top-0 flex flex-none flex-col gap-8 px-5 py-8 max-sm:flex-row max-sm:items-center max-sm:justify-between max-sm:gap-2 max-sm:px-(--edge) max-sm:pt-4 max-sm:pb-2 sm:sticky sm:h-dvh sm:w-29 sm:overflow-y-auto sm:max-lg:items-center sm:max-lg:px-2 lg:w-70">
      {children}
      <nav
        aria-label="Pages"
        className="flex flex-col gap-1 self-stretch max-sm:fixed max-sm:inset-x-0 max-sm:bottom-0 max-sm:z-1 max-sm:grid max-sm:grid-cols-5 max-sm:gap-0 max-sm:border-t max-sm:border-border max-sm:bg-surface-1 max-sm:pb-[env(safe-area-inset-bottom)]"
      >
        {ITEMS.map(({ page, icon, name, more, wideOnly }) => {
          const here = page === current;
          const count = counts[page];
          return (
            <a
              key={page}
              href={`#${page}`}
              aria-current={here ? "page" : undefined}
              className={`${ITEM} max-sm:min-h-(--tabs) max-sm:flex-col max-sm:justify-center max-sm:gap-y-[0.15rem] max-sm:rounded-none max-sm:border-t-3 max-sm:px-0 max-sm:text-[0.75rem] max-sm:focus-visible:-outline-offset-4 ${here ? "font-semibold max-sm:border-accent sm:bg-surface-2" : "max-sm:border-transparent max-sm:text-text-muted sm:hover:bg-surface-1"} ${wideOnly ? "max-sm:hidden" : ""}`}
            >
              <Icon
                name={icon}
                className={`size-6 flex-none ${here ? "text-accent" : "text-text-muted"}`}
              />
              <span>
                {name}
                {more && <span className="max-lg:sr-only">{more}</span>}
              </span>
              {!!count && (
                <span className="ml-auto font-normal text-text-muted max-lg:hidden">
                  {count}
                </span>
              )}
            </a>
          );
        })}
      </nav>
      <div className="flex flex-col gap-1 self-stretch text-text-muted max-sm:flex-row max-sm:self-center">
        <a href="#sitemap" className={QUIET}>
          <Icon name="dashboard" className="size-6 flex-none" />
          <span className="max-sm:sr-only">Site map</span>
        </a>
        <LogOut />
      </div>
    </div>
  );
}

const QUIET = `${ITEM} [--ink:var(--color-text)] max-sm:min-w-11 max-sm:justify-center max-sm:px-0 hover:bg-surface-1 hover:text-text`;

function LogOut() {
  const { act, leave, latest } = useProxy();
  const toast = useToast();
  const [busy, run] = useBusy();
  const logOut = () =>
    run(async () => {
      const error = await act("logout", {});
      if (!error) leave();
      else if (latest()) toast(`Still logged in. ${error}`);
    });
  return (
    <button
      type="button"
      className={`${QUIET} cursor-pointer aria-busy:justify-center`}
      aria-disabled={busy || undefined}
      aria-busy={busy || undefined}
      onClick={() => void logOut()}
    >
      <Icon name="leave" className="size-6 flex-none" />
      <span className="max-sm:sr-only">Log out</span>
    </button>
  );
}
