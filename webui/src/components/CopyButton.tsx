import { useEffect, useRef, useState } from "react";
import { Button } from "./Button";
import { Icon } from "./Icon";

interface Props {
  /** What to copy, read when the button is pressed. */
  text: () => string;
  /** What it says, if not just "Copy". */
  children?: string;
  /** What it copies, for screen readers. */
  label?: string;
}

export function CopyButton({ text, children = "Copy", label }: Props) {
  const [result, setResult] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);

  async function copy(button: HTMLButtonElement) {
    const value = text();
    if (!value) return;
    setResult((await toClipboard(value, button)) ? "Copied" : "Not copied");
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setResult(""), 2000);
  }

  return (
    <Button
      look="quiet"
      size="small"
      aria-label={label}
      onClick={(event) => void copy(event.currentTarget)}
    >
      <Icon name="copy" />
      <span>{result || children}</span>
    </Button>
  );
}

/** Whether it worked. */
async function toClipboard(text: string, button: HTMLButtonElement): Promise<boolean> {
  if (navigator.clipboard) {
    return navigator.clipboard.writeText(text).then(
      () => true,
      () => false,
    );
  }
  // Browsers offer the clipboard only over HTTPS and on localhost. The field goes next to
  // the button, because an open dialog lets nothing else focus.
  const field = document.createElement("textarea");
  field.value = text;
  field.className = "fixed opacity-0";
  button.after(field);
  field.select();
  const copied = document.execCommand("copy");
  field.remove();
  button.focus();
  return copied;
}
