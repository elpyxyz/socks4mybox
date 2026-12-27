import type { Page, View } from "../useView";
import { Icon, type IconName } from "./Icon";

const TABS: { page: Page; icon: IconName; name: string }[] = [
  { page: "now", icon: "now", name: "Now" },
  { page: "activity", icon: "activity", name: "Activity" },
  { page: "users", icon: "users", name: "Users" },
  { page: "connect", icon: "connect", name: "Connect" },
  { page: "settings", icon: "settings", name: "Settings" },
];

/** On a phone: one view at a time, with tabs in reach of the thumb. */
export function Tabs({ view }: { view: View }) {
  // These two are reached from another one.
  const within: Partial<Record<Page, Page>> = { user: "users", logs: "activity" };
  const current = within[view.page] ?? view.page;
  return (
    <nav
      aria-label="Views"
      className="sticky bottom-0 hidden grid-cols-5 border-t border-border bg-surface-1 pb-[env(safe-area-inset-bottom)] max-sm:grid"
    >
      {TABS.map(({ page, icon, name }) => {
        const here = page === current;
        return (
          <a
            key={page}
            href={`#${page}`}
            aria-current={here ? "page" : undefined}
            className={`grid min-h-(--tabs) place-content-center justify-items-center gap-[0.15rem] border-t-3 text-[0.8125rem] focus-visible:-outline-offset-4 ${here ? "border-accent font-semibold text-text" : "border-transparent text-text-muted"}`}
            onClick={(event) => {
              event.preventDefault();
              view.open(page, { replace: true });
            }}
          >
            <Icon name={icon} className={`size-6 ${here ? "text-accent" : ""}`} />
            {name}
          </a>
        );
      })}
    </nav>
  );
}
