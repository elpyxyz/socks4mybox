import type { ReactNode } from "react";
import { Icon, type IconName } from "./Icon";
import { Note } from "./text";

const CARD = "rounded-new-panel bg-surface-1 p-6";

/** Everything but dialogs loses its card on a phone, which has no room for the padding. */
export const PAGE_CARD = `${CARD} max-sm:rounded-none max-sm:bg-transparent max-sm:p-0 motion-safe:animate-appear`;
export const DIALOG_CARD = CARD;

export function Heading({ icon, children }: { icon: IconName; children: ReactNode }) {
  return (
    <h2 className="flex items-center gap-3 text-new-heading">
      <Icon name={icon} className="size-9 rounded-xl bg-surface-2 p-2 text-accent" />
      <span>{children}</span>
    </h2>
  );
}

interface CardProps {
  icon: IconName;
  title: ReactNode;
  /** A button beside the heading. */
  action?: ReactNode;
  /** What the card is about, below the heading. */
  note?: ReactNode;
  /** Whether what is in it changes its layout by the card's width, as tables do. */
  measured?: boolean;
  /** Whether a phone, which shows one part of the dashboard at a time, shows this one. */
  onPhone?: boolean;
  children: ReactNode;
}

/** A container of the page. The last one of a column takes what is left of its height. */
export function Card({
  icon,
  title,
  action,
  note,
  measured,
  onPhone = true,
  children,
}: CardProps) {
  return (
    <section
      className={`flex min-w-0 flex-col last:grow ${PAGE_CARD} ${measured ? "@container" : ""} ${onPhone ? "" : "max-sm:hidden"}`}
    >
      {action ? (
        <div className="flex flex-wrap items-center justify-between gap-4">
          <Heading icon={icon}>{title}</Heading>
          {action}
        </div>
      ) : (
        <Heading icon={icon}>{title}</Heading>
      )}
      {note && <Note className="mt-1">{note}</Note>}
      <div className="mt-4 flex min-w-0 grow flex-col">{children}</div>
    </section>
  );
}

interface TrayProps {
  className?: string;
  onPhone?: boolean;
  children: ReactNode;
}

/** A column of cards. They lie on it, and its corners follow theirs. */
export function Tray({ className = "flex flex-col", onPhone = true, children }: TrayProps) {
  return (
    <div
      className={`min-w-0 gap-10 sm:gap-2 sm:rounded-new-tray sm:bg-surface-2 sm:p-2 ${className} ${onPhone ? "" : "max-sm:hidden"}`}
    >
      {children}
    </div>
  );
}

/** The narrower column on the right, which goes below the other where there is no room. */
export const SIDE =
  "grid grid-cols-[repeat(auto-fit,minmax(min(19rem,100%),1fr))] lg:flex lg:flex-col";

/** The columns of a page. They fill the screen, and so do their cards. */
export function Columns({
  className = "gap-8 lg:grid-cols-[minmax(0,1fr)_clamp(21rem,27vw,25rem)]",
  children,
}: {
  className?: string;
  children: ReactNode;
}) {
  return (
    <div
      className={`grid grow grid-cols-[minmax(0,1fr)] px-(--edge) pb-16 max-sm:pt-2 max-sm:pb-10 ${className}`}
    >
      {children}
    </div>
  );
}

/** A row of a list of facts, as in <dl>. */
export const FACT =
  "flex min-h-[calc(var(--control)+0.6rem)] items-center gap-3 border-t border-border";
