import { useState, type FormEvent } from "react";
import { Button } from "../components/Button";
import { TextField } from "../components/fields";
import { Card } from "../components/layout";
import { ErrorText, Note } from "../components/text";
import { useToast } from "../components/Toast";
import { useBusy } from "../useBusy";
import { useProxy } from "../useProxy";

/** Changes the password of the web UI. */
export function PasswordCard() {
  const { act } = useProxy();
  const toast = useToast();
  const [error, setError] = useState("");
  const [busy, run] = useBusy();

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    // Read when needed, so that the passwords are not kept anywhere else.
    const field = (name: string) => form.elements.namedItem(name) as HTMLInputElement;
    void run(async () => {
      if (field("new").value !== field("again").value) {
        field("again").select();
        setError("The two new passwords are not the same.");
        return;
      }
      const error = await act("password", {
        current: field("current").value,
        new: field("new").value,
      });
      setError(error);
      if (error) return;
      form.reset();
      toast("Changed the web UI’s password");
    });
  }

  return (
    <Card icon="lock" title="Web UI password">
      <form className="grid gap-4" onSubmit={submit}>
        <TextField
          label="Current password"
          name="current"
          type="password"
          autoComplete="current-password"
          required
        />
        <TextField
          label="New password"
          name="new"
          type="password"
          autoComplete="new-password"
          minLength={12}
          maxLength={1000}
          required
        />
        <TextField
          label="New password again"
          name="again"
          type="password"
          autoComplete="new-password"
          required
        />
        <Note>
          At least 12 characters. Other browsers are logged out. If you forget it, set a
          different UI_PASSWORD in the .env file.
        </Note>
        <ErrorText>{error}</ErrorText>
        <Button type="submit" busy={busy} className="sm:justify-self-start">
          Change password
        </Button>
      </form>
    </Card>
  );
}
