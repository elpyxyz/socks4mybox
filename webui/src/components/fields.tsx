import type { ComponentProps } from "react";

const FIELD =
  "w-full rounded-new-control border border-border bg-surface-2 px-3 py-1 text-new-body text-text read-only:bg-transparent";

/** For what is not a word: names, passwords, addresses. */
export const LITERAL = {
  autoComplete: "off",
  autoCapitalize: "none",
  spellCheck: false,
} as const;

export function Input(props: ComponentProps<"input">) {
  return <input className={`min-h-(--control) ${FIELD}`} {...props} />;
}

export function TextArea(props: ComponentProps<"textarea">) {
  return <textarea className={`block min-h-24 ${FIELD} py-2`} {...props} />;
}

/** A field with its label above it. */
export function TextField({ label, ...rest }: ComponentProps<"input"> & { label: string }) {
  return (
    <label className="grid gap-[0.3rem]">
      {label}
      <Input {...rest} />
    </label>
  );
}
