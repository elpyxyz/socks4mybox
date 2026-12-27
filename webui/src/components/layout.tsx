import type { ReactNode, Ref } from "react";
import { Icon, type IconName } from "./Icon";
import { Note } from "./text";

export const CARD = "rounded-new-panel bg-surface-1 p-6";

/** Everything but dialogs loses its card on a phone, which has no room for the padding. */
export const PAGE_CARD = `${CARD} max-sm:rounded-none max-sm:bg-transparent max-sm:p-0 motion-safe:animate-appear`;

function Heading({ icon, children }: { icon: IconName; children: ReactNode }) {
  return (
    <h2 className="flex items-center gap-3 text-new-heading">
      <Icon name={icon} className="size-9 rounded-xl bg-surface-2 p-2 text-accent" />
      <span>{children}</span>
    </h2>
  );
}

interface PageHeadProps {
  /** What there is to know, in one sentence where that is possible. */
  title: ReactNode;
  titleRef?: Ref<HTMLHeadingElement>;
  /** What to make of it. */
  note?: ReactNode;
  /** Before the title, such as the letters of a user. */
  mark?: ReactNode;
  /** Buttons for the whole page. */
  actions?: ReactNode;
}

/** The top of every page. */
export function PageHead({ title, titleRef, note, mark, actions }: PageHeadProps) {
  return (
    <div className="mb-6 flex flex-wrap items-center gap-x-5 gap-y-4 max-sm:mb-8">
      {mark}
      <div className="min-w-0 flex-[1_1_18rem]">
        <h1
          ref={titleRef}
          tabIndex={titleRef ? -1 : undefined}
          className="text-new-title text-balance wrap-anywhere whitespace-pre-wrap outline-none max-sm:text-new-title-phone"
        >
          {title}
        </h1>
        {note && <Note className="mt-1 max-w-[46rem] text-new-large">{note}</Note>}
      </div>
      {actions && (
        <div className="flex flex-wrap gap-2 max-sm:w-full max-sm:*:grow">{actions}</div>
      )}
    </div>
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
  children: ReactNode;
}

/** A container of the page. The last one of a column takes what is left of its height. */
export function Card({ icon, title, action, note, measured, children }: CardProps) {
  return (
    <section
      className={`flex min-w-0 flex-col last:grow ${PAGE_CARD} ${measured ? "@container" : ""}`}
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

const GAP = "gap-10 sm:gap-2";

/** What the cards of a page lie on. Its corners follow theirs, and it fills the screen
    unless it is told not to. */
export function Tray({ grows = true, children }: { grows?: boolean; children: ReactNode }) {
  return (
    <div
      className={`flex min-w-0 flex-col ${grows ? "grow" : ""} sm:rounded-new-tray sm:bg-surface-2 sm:p-2 ${GAP}`}
    >
      {children}
    </div>
  );
}

/** Cards or columns beside each other, or below each other where there is no room. With
    `aside`, the second is narrower. */
export function Beside({ aside = false, children }: { aside?: boolean; children: ReactNode }) {
  return (
    <div
      className={`grid grid-cols-[minmax(0,1fr)] last:grow ${GAP} ${aside ? "xl:grid-cols-[minmax(0,1fr)_22rem]" : "xl:grid-cols-2"}`}
    >
      {children}
    </div>
  );
}

export function Column({ children }: { children: ReactNode }) {
  return <div className={`flex min-w-0 flex-col ${GAP}`}>{children}</div>;
}

/** A row of a list of facts, as in <dl>. */
export const FACT =
  "flex min-h-[calc(var(--control)+0.6rem)] items-center gap-3 border-t border-border";
