import { useEffect, useLayoutEffect, useState } from "react";

const PAGES = [
  "overview",
  "connections",
  "users",
  "connect",
  "logs",
  "settings",
  "sitemap",
] as const;

/** Names that pages had before, for bookmarks. */
const OLD_NAMES: Record<string, Page> = { "#now": "overview", "#activity": "connections" };

export type Page = (typeof PAGES)[number] | "user";

export interface View {
  page: Page;
  /** Whose page it is, if it is a user's. */
  user: string | null;
  /** Whether a link led here, rather than opening the web UI. */
  followed: boolean;
  /** Go to a page in place of this one, which the browser's Back button then skips. */
  replaceWith: (page: Page) => void;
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
  const page = PAGES.find((page) => hash === `#${page}`);
  return { page: page ?? OLD_NAMES[hash] ?? "overview", user: null };
}

/** The page that the part of the address after # asks for. */
export function useView(): View {
  const [view, setView] = useState(() => ({ ...read(location.hash), followed: false }));

  const replaceWith = (page: Page) => {
    history.replaceState(null, "", `#${page}`);
    setView({ page, user: null, followed: false });
  };

  useEffect(() => {
    const follow = () => setView({ ...read(location.hash), followed: true });
    addEventListener("hashchange", follow);
    return () => removeEventListener("hashchange", follow);
  }, []);

  useLayoutEffect(() => {
    scrollTo(0, 0); // in braces, as newer browsers return a promise, which is no clean-up
  }, [view]);

  return { ...view, replaceWith };
}
