// What the forms on the settings page are made of.

import type { ComponentProps, FormEvent, ReactNode } from "react";
import { Button } from "../components/Button";
import { Input } from "../components/fields";
import { ErrorText, Note } from "../components/text";
import { useBusy } from "../useBusy";

const ROW =
  "grid grid-cols-[minmax(0,1fr)_minmax(10rem,40%)] items-start gap-x-6 gap-y-3 border-t border-border py-4 @max-[25rem]:grid-cols-[minmax(0,1fr)]";

interface SettingProps {
  /** The id of its field. The one of the note is this and "-note". */
  id: string;
  title: string;
  note: ReactNode;
  /** The field. */
  children: ReactNode;
}

/** A setting and what it does. */
export function Setting({ id, title, note, children }: SettingProps) {
  return (
    <div className={`${ROW} grow`}>
      <div>
        <h3 className="leading-[1.4] font-semibold">
          <label htmlFor={id}>{title}</label>
        </h3>
        <Note id={`${id}-note`}>{note}</Note>
      </div>
      <Waiting>{children}</Waiting>
    </div>
  );
}

type InputSettingProps = Omit<SettingProps, "children"> &
  Omit<ComponentProps<"input">, keyof SettingProps>;

/** A setting with a field of one line. */
export const InputSetting = ({ id, title, note, ...rest }: InputSettingProps) => (
  <Setting id={id} title={title} note={note}>
    <Input id={id} aria-describedby={`${id}-note`} {...rest} />
  </Setting>
);

interface ChoiceProps<Value extends string> extends Omit<SettingProps, "children"> {
  name: string;
  value: string;
  onChange: (value: Value) => void;
  options: Record<Value, string>;
}

/** A setting with a few possible values, all in view. */
export function Choice<Value extends string>({
  id,
  title,
  note,
  name,
  value,
  onChange,
  options,
}: ChoiceProps<Value>) {
  return (
    <div
      role="radiogroup"
      aria-labelledby={id}
      aria-describedby={`${id}-note`}
      className={ROW}
    >
      <div>
        <h3 id={id} className="leading-[1.4] font-semibold">
          {title}
        </h3>
        <Note id={`${id}-note`}>{note}</Note>
      </div>
      <Waiting>
        {(Object.entries(options) as [Value, string][]).map(([option, text]) => (
          <label
            key={option}
            className="flex min-h-8 cursor-pointer items-center gap-3 max-sm:min-h-(--control) pointer-coarse:min-h-(--control)"
          >
            <input
              type="radio"
              className="size-5 flex-none accent-accent"
              name={name}
              value={option}
              checked={value === option}
              onChange={() => onChange(option)}
            />
            {text}
          </label>
        ))}
      </Waiting>
    </div>
  );
}

/** Pulses until the settings have loaded, while its form is inert. */
const Waiting = ({ children }: { children: ReactNode }) => (
  <div className="in-inert:animate-pulse">{children}</div>
);

interface FormProps {
  /** Until the settings have loaded, nothing can be changed. */
  ready: boolean;
  submitLabel?: string;
  error: string;
  /** Does it, and has the form show that this takes a while. */
  onSubmit: () => Promise<void>;
  /** Another button, before the one that submits. */
  extra?: ReactNode;
  children: ReactNode;
}

export function SettingsForm({
  ready,
  submitLabel = "Save",
  error,
  onSubmit,
  extra,
  children,
}: FormProps) {
  const [busy, run] = useBusy();
  function submit(event: FormEvent) {
    event.preventDefault();
    void run(onSubmit);
  }
  return (
    <form className="flex grow flex-col" inert={!ready} onSubmit={submit}>
      {children}
      <ErrorText className="pb-4">{error}</ErrorText>
      <div className="flex flex-wrap justify-end gap-2 border-t border-border pt-5 max-sm:*:grow">
        {extra}
        <Button type="submit" busy={busy}>
          {submitLabel}
        </Button>
      </div>
    </form>
  );
}
