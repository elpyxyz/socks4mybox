import { useState, type ReactNode } from "react";
import { Dialog, dialogKey } from "../components/Dialog";

export interface Question {
  title: string;
  /** What the button that goes ahead says. */
  button: string;
  /** What to know before that. Without any, there is nothing to ask. */
  consequences: ReactNode[];
  /** Returns the error text to show, or "". */
  action: () => Promise<string>;
}

/** Asks before doing something with consequences; `ask` returns the error text if there
    was nothing to ask. */
export function useConfirm() {
  const [question, setQuestion] = useState<(Question & { key: number }) | null>(null);

  async function ask(next: Question): Promise<string> {
    if (!next.consequences.length) return next.action();
    setQuestion({ ...next, key: dialogKey() });
    return "";
  }

  const dialog = question && (
    <Dialog
      key={question.key}
      title={question.title}
      submitLabel={question.button}
      onSubmit={question.action}
      onClosed={() => setQuestion(null)}
    >
      <ul className="wrap-anywhere">
        {question.consequences.map((text, index) => (
          <li key={index} className="border-t border-border py-[0.9rem]">
            {text}
          </li>
        ))}
      </ul>
    </Dialog>
  );
  return [ask, dialog] as const;
}
