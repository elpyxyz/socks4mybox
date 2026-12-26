import { useMemo, useRef, useState, type ReactNode } from "react";
import { Button } from "./components/Button";
import { CopyButton } from "./components/CopyButton";
import { Dialog, dialogKey } from "./components/Dialog";
import { LITERAL, TextField } from "./components/fields";
import { Note } from "./components/text";
import { useToast } from "./components/Toast";
import { useProxy, useProxyStateNow } from "./useProxy";

export interface UserDialogs {
  add: () => void;
  changePassword: (name: string) => void;
  remove: (name: string) => void;
}

type Open = { what: "add" } | { what: "change" | "remove"; name: string };

/** The dialogs about users: what opens them, and the one that is open. `onRemoved` is
    told when a user is gone. */
export function useUserDialogs(onRemoved: (name: string) => void): [UserDialogs, ReactNode] {
  const [open, setOpen] = useState<(Open & { key: number }) | null>(null);
  const dialogs = useMemo(
    () => ({
      add: () => setOpen({ key: dialogKey(), what: "add" }),
      changePassword: (name: string) => setOpen({ key: dialogKey(), what: "change", name }),
      remove: (name: string) => setOpen({ key: dialogKey(), what: "remove", name }),
    }),
    [],
  );
  if (!open) return [dialogs, null];
  const close = () => setOpen((now) => (now === open ? null : now));
  return [
    dialogs,
    open.what === "remove" ? (
      <RemoveDialog key={open.key} name={open.name} onRemoved={onRemoved} onClosed={close} />
    ) : (
      <SaveDialog
        key={open.key}
        name={open.what === "change" ? open.name : null}
        onClosed={close}
      />
    ),
  ];
}

/** Adds a user, or changes the password of `name`. */
function SaveDialog({ name, onClosed }: { name: string | null; onClosed: () => void }) {
  const { act } = useProxy();
  const toast = useToast();
  const password = useRef<HTMLInputElement>(null);
  const adding = name === null;
  const title = adding ? "Add user" : "Change password";

  async function save(fields: HTMLFormControlsCollection) {
    const user = name ?? (fields.namedItem("name") as HTMLInputElement).value;
    const error = await act("users/save", {
      name: user,
      password: password.current!.value,
      replace: !adding,
    });
    if (!error) toast(adding ? `Added ${user}` : `Changed the password of ${user}`);
    return error;
  }

  return (
    <Dialog title={title} submitLabel={title} onSubmit={save} onClosed={onClosed}>
      <TextField
        label="Username"
        name="name"
        defaultValue={name ?? ""}
        readOnly={!adding}
        maxLength={255}
        required
        {...LITERAL}
      />
      <TextField
        label="Password"
        name="password"
        ref={password}
        minLength={12}
        maxLength={255}
        required
        {...LITERAL}
      />
      <div className="flex flex-wrap gap-2">
        <Button size="small" onClick={() => (password.current!.value = newPassword())}>
          Generate password
        </Button>
        <CopyButton text={() => password.current?.value ?? ""}>Copy password</CopyButton>
      </div>
      <Note>
        At least 12 characters. Copy the password before you save.{" "}
        {adding ? "It is not shown again." : "This user’s open connections end."}
      </Note>
    </Dialog>
  );
}

/** 120 random bits, as letters and digits only, so that it can be pasted into any program
    or address. */
function newPassword(): string {
  const random = crypto.getRandomValues(new Uint8Array(15));
  return btoa(String.fromCharCode(...random))
    .replace(/\+/g, "x")
    .replace(/\//g, "y");
}

interface RemoveProps {
  name: string;
  onRemoved: (name: string) => void;
  onClosed: () => void;
}

function RemoveDialog({ name, onRemoved, onClosed }: RemoveProps) {
  const { act } = useProxy();
  const { needs_login, users } = useProxyStateNow();
  const toast = useToast();
  // As it was when the dialog opened, or this would change while it closes.
  const [last] = useState(needs_login && users.length === 1);

  async function remove() {
    const error = await act("users/remove", { name });
    if (!error) {
      toast(`Removed ${name}`);
      onRemoved(name);
    }
    return error;
  }

  return (
    <Dialog
      title={`Remove ${name}?`}
      submitLabel="Remove user"
      onSubmit={remove}
      onClosed={onClosed}
    >
      <p>Their login stops working and their open connections end now.</p>
      {last && <p>This is the last user. Without one, nobody can use the proxy.</p>}
    </Dialog>
  );
}
