import { useState, type ReactNode } from "react";
import { Button } from "../components/Button";
import { useToast } from "../components/Toast";
import type { LiveSettings, SettingsAnswer } from "../types";
import { useProxy } from "../useProxy";
import { SettingsForm } from "./parts";
import { isChanged, useDraft, type Fields } from "./useDraft";
import { useConfirm, type Question } from "./useConfirm";
import type { SettingsNow } from "./useSettings";

type Name = keyof LiveSettings;

/** The settings called `names` as the text in their fields. */
function toFields<N extends Name>(names: readonly N[], settings?: LiveSettings): Fields<N> {
  const text = (value?: string | number | string[]) =>
    Array.isArray(value) ? value.join("\n") : String(value ?? "");
  return Object.fromEntries(names.map((name) => [name, text(settings?.[name])])) as Fields<N>;
}

/** What is in the fields, in the shape that `settings` has. */
function fromFields<N extends Name>(fields: Fields<N>, settings: LiveSettings) {
  const parse = (text: string, now: string | number | string[]) => {
    if (Array.isArray(now)) return text.split(/[\s,]+/).filter(Boolean);
    return typeof now === "number" ? Number(text) : text.trim();
  };
  return Object.fromEntries(
    Object.entries<string>(fields).map(([name, text]) => [
      name,
      parse(text, settings[name as N]),
    ]),
  );
}

interface Props<N extends Name> {
  names: readonly N[];
  settings: SettingsNow;
  /** What to ask before saving these fields, if anything. */
  confirm?: (
    fields: Fields<N>,
    answer: SettingsAnswer,
  ) => Omit<Question, "action"> | undefined;
  /** The settings in it. `change` changes what is in some fields. */
  children: (fields: Fields<N>, change: (some: Partial<Fields<N>>) => void) => ReactNode;
}

/** A form for settings that apply at once. */
export function LiveForm<N extends Name>({ names, settings, confirm, children }: Props<N>) {
  const { answer, problem, load } = settings;
  const { act } = useProxy();
  const toast = useToast();
  const [error, setError] = useState("");
  const [ask, dialog] = useConfirm();
  const saved = toFields(names, answer?.settings);
  const { fields, change, forget } = useDraft(saved);

  async function save() {
    if (!answer) return;
    const action = async () => {
      const error = await act("settings/save", fromFields(fields, answer.settings));
      if (error) return error;
      await load();
      forget(fields);
      toast("Saved the settings");
      return "";
    };
    const question = confirm?.(fields, answer);
    setError(await (question ? ask({ ...question, action }) : action()));
  }

  function fillInDefaults() {
    const defaults = toFields(names, answer?.defaults);
    change(defaults);
    setError("");
    toast(
      isChanged(defaults, saved)
        ? "Filled in the defaults. Save to use them."
        : "These are the defaults already.",
    );
  }

  return (
    <>
      <SettingsForm
        ready={!!answer}
        error={error || (answer ? "" : problem)}
        onSubmit={save}
        extra={
          <Button look="quiet" onClick={fillInDefaults}>
            Defaults
          </Button>
        }
      >
        {children(fields, change)}
      </SettingsForm>
      {dialog}
    </>
  );
}
