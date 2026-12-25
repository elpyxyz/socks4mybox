import type { HTMLAttributes, ReactNode } from "react";

/** Text that explains something, in a quieter color. */
export function Note({ className = "", ...rest }: HTMLAttributes<HTMLParagraphElement>) {
  return <p className={`text-pretty text-text-muted ${className}`} {...rest} />;
}

/** What went wrong. Always there, so that screen readers notice when it fills. */
export function ErrorText({
  className = "",
  children,
}: {
  className?: string;
  children?: ReactNode;
}) {
  return (
    <p className={`wrap-anywhere text-bad empty:hidden ${className}`} role="alert">
      {children}
    </p>
  );
}

/** Two letters that stand for a user. */
export function Monogram({
  letters,
  className = "size-11 rounded-new-control",
}: {
  letters: string;
  className?: string;
}) {
  return (
    <span
      aria-hidden="true"
      className={`grid flex-none place-items-center bg-surface-2 font-bold text-accent ${className}`}
    >
      {letters}
    </span>
  );
}
