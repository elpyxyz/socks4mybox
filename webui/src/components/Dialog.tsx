import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useBusy } from "../useBusy";
import { useProxy } from "../useProxy";
import { Button } from "./Button";
import { DIALOG_CARD } from "./layout";
import { ErrorText } from "./text";
import { useToast } from "./Toast";

const CLOSING = 200; // milliseconds to fade out in, see styles/motion.css

let opened = 0;

/** A key for each opening of a dialog. Without a new one, a dialog that is opened again
    while it fades out would stay closed. */
export const dialogKey = () => ++opened;

interface Props {
  title: string;
  submitLabel: string;
  cancelLabel?: string;
  /** Returns the error text to show, or "" to close the dialog. */
  onSubmit: (fields: HTMLFormControlsCollection) => Promise<string>;
  /** It has closed; take it off the page. */
  onClosed: () => void;
  /** An error to show from the start. */
  firstError?: string;
  /** Closes it when this becomes true. */
  done?: boolean;
  /** Whether the error comes before the rest. */
  errorFirst?: boolean;
  children?: ReactNode;
}

/** A dialog with a form. It is open for as long as it is on the page. */
export function Dialog({
  title,
  submitLabel,
  cancelLabel = "Cancel",
  onSubmit,
  onClosed,
  firstError = "",
  done = false,
  errorFirst = false,
  children,
}: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const closed = useRef(false);
  const [error, setError] = useState(firstError);
  const [busy, run] = useBusy();
  const proxy = useProxy();
  const toast = useToast();
  const titleId = useId();

  useEffect(() => {
    const node = dialog.current!;
    if (node.open) return;
    node.showModal();
    // Not a field that cannot be changed, which the browser would pick.
    node.querySelector<HTMLInputElement>("input:not([readonly])")?.focus();
  }, []);
  useEffect(() => {
    if (done) dialog.current!.close();
  }, [done]);

  // Also when it closes by itself, on Escape.
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  function whenClosed() {
    closed.current = true;
    timer.current = setTimeout(onClosed, CLOSING);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = event.currentTarget.elements;
    void run(async () => {
      const problem = await onSubmit(fields);
      if (!closed.current) {
        setError(problem);
        if (!problem) dialog.current?.close();
      } else if (problem && proxy.latest()) {
        toast(problem); // it was closed while waiting
      }
    });
  }

  const errorText = <ErrorText>{error}</ErrorText>;
  return (
    <dialog
      ref={dialog}
      aria-labelledby={titleId}
      onClose={whenClosed}
      // Near the top on a phone, where the keyboard does not cover it.
      className={`m-auto max-h-[calc(100dvh-2rem)] w-[min(27rem,100%-2rem)] overflow-auto text-text max-sm:mt-4 ${DIALOG_CARD}`}
    >
      <form className="grid gap-4" onSubmit={submit}>
        <h2 id={titleId} className="text-new-heading wrap-anywhere">
          {title}
        </h2>
        {errorFirst && errorText}
        {children}
        {!errorFirst && errorText}
        <div className="flex flex-wrap justify-end gap-2 max-sm:*:grow">
          <Button look="quiet" onClick={() => dialog.current?.close()}>
            {cancelLabel}
          </Button>
          <Button type="submit" busy={busy}>
            {submitLabel}
          </Button>
        </div>
      </form>
    </dialog>
  );
}
