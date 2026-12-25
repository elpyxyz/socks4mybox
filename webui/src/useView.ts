import { useCallback, useEffect, useLayoutEffect, useMemo, useState } from "react";

const PAGES = ["now", "activity", "users", "connect", "settings", "sitemap"] as const;

/** On a wide screen, the first four are parts of one page, the dashboard. */
export type Page = (typeof PAGES)[number] | "user";

export interface View {
  page: Page;
  /** Whose page it is, if it is a user's. */
  user: string | null;
  /** Whether a link led here, rather than a tab, a button or opening the web UI. */
  followed: boolean;
  /** Go to a page. With `replace`, the browser's Back button skips the one left. */
  open: (page: Page, options?: { replace?: boolean }) => void;
}

export const userAddress = (name: string) => `#user/${encodeURIComponent(name)}`;

function read(hash: string): { page: Page; user: string | null } {
  const [, name] = hash.match(/^#user\/(.+)$/) ?? [];
  if (name) {
    try {
      return { page: "user", user: decodeURIComponent(name) };
    } catch {
      // typed by hand, and wrong
    }
  }
  return { page: PAGES.find((page) => hash === `#${page}`) ?? "now", user: null };
}

/** The page that the part of the address after # asks for. */
export function useView(): View {
  const [view, setView] = useState(() => ({ ...read(location.hash), followed: false }));

  const open = useCallback((page: Page, { replace = false } = {}) => {
    // Not by following a link, which would scroll to the section.
    if (replace) history.replaceState(null, "", `#${page}`);
    else history.pushState(null, "", `#${page}`);
    setView({ page, user: null, followed: false });
  }, []);

  useEffect(() => {
    const follow = () => setView({ ...read(location.hash), followed: true });
    addEventListener("hashchange", follow);
    return () => removeEventListener("hashchange", follow);
  }, []);

  useLayoutEffect(() => {
    scrollTo(0, 0); // in braces, as newer browsers return a promise, which is no clean-up
  }, [view]);

  return useMemo(() => ({ ...view, open }), [view, open]);
}
