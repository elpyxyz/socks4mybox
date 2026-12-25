import type { ButtonHTMLAttributes } from "react";

const LOOKS = {
  accent:
    "border-accent bg-accent font-semibold [--ink:var(--color-accent-ink)] hover:border-accent-hover hover:bg-accent-hover",
  quiet:
    "border-border font-normal [--ink:var(--color-text)] hover:border-text-muted hover:bg-surface-2",
};
const SIZES = {
  normal: "min-h-(--control) px-[1.1rem]",
  small: "min-h-(--control-small) px-[0.8rem] text-new-button-small",
};

interface Look {
  look?: keyof typeof LOOKS;
  size?: keyof typeof SIZES;
}

/** For a link that looks like a button. */
export const buttonClasses = ({ look = "accent", size = "normal" }: Look = {}) =>
  `inline-flex cursor-pointer touch-manipulation items-center justify-center gap-2 rounded-new-control border py-1 whitespace-nowrap text-(--ink) transition-colors duration-[0.12s] active:translate-y-px aria-disabled:cursor-default ${LOOKS[look]} ${SIZES[size]}`;

interface Props extends Look, ButtonHTMLAttributes<HTMLButtonElement> {
  /** Its work is going on, so it cannot be pressed again yet; see useBusy. */
  busy?: boolean;
}

export function Button({ look, size, busy = false, className = "", ...rest }: Props) {
  return (
    <button
      type="button"
      // Not `disabled`, which would take the keyboard focus away.
      aria-disabled={busy || undefined}
      aria-busy={busy || undefined}
      className={`${buttonClasses({ look, size })} ${className}`}
      {...rest}
    />
  );
}
