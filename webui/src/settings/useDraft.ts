import { useState } from "react";

/** What is in the fields of a form: always text, also for numbers. */
export type Fields<Name extends string> = Record<Name, string>;

/** The fields of a form that shows the `saved` values until somebody changes them. What
    they typed stays when the saved ones change meanwhile. */
export function useDraft<Name extends string>(saved: Fields<Name>) {
  const [typed, setTyped] = useState<Partial<Fields<Name>>>({});
  const fields: Fields<Name> = { ...saved, ...typed };
  return {
    fields,
    unsaved: isChanged(fields, saved),
    /** Change some of the fields. */
    change: (some: Partial<Fields<Name>>) => setTyped((before) => ({ ...before, ...some })),
    /** These were saved, so forget them, but not what was typed since. */
    forget: (sent: Fields<Name>) =>
      setTyped((before) => {
        const left = { ...before };
        for (const name in left) if (left[name] === sent[name]) delete left[name];
        return left;
      }),
  };
}

export const isChanged = <Name extends string>(fields: Fields<Name>, saved: Fields<Name>) =>
  Object.keys(fields).some((name) => fields[name as Name].trim() !== saved[name as Name]);
