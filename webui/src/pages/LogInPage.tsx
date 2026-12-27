import { useState, type FormEvent } from "react";
import { NOT_ANSWERING } from "../api";
import { Button } from "../components/Button";
import { Brand } from "../components/Brand";
import { TextField } from "../components/fields";
import { PAGE_CARD, Tray } from "../components/layout";
import { ErrorText, Note } from "../components/text";
import { useBusy } from "../useBusy";
import { useProxy } from "../useProxy";

export function LogInPage() {
  const proxy = useProxy();
  const [error, setError] = useState("");
  const [busy, run] = useBusy();
  const { offline } = proxy;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    // Read from the field when needed, so that the password is not kept anywhere else.
    const field = event.currentTarget.elements.namedItem("password") as HTMLInputElement;
    void run(async () => {
      let error = await proxy.act("login", { password: field.value });
      if (!error) {
        if (proxy.latest()) return; // which opens the web UI
        error = NOT_ANSWERING; // the password was right, but then the proxy stopped
      }
      setError(error);
      field.select();
    });
  }

  return (
    <main className="mx-auto flex min-h-dvh w-[min(28rem,100%-2*var(--edge))] flex-col justify-center gap-6 pt-6 pb-[12vh] [--control:3rem]">
      <Brand offline={offline} status={offline ? "Not answering" : "Running"} />
      <Tray grows={false}>
        <section className={PAGE_CARD}>
          <form className="grid gap-5" onSubmit={submit}>
            <div>
              <h1 className="text-[1.75rem] leading-tight font-bold">Log in</h1>
              <Note className="mt-1">
                With the web UI’s own password, not that of a user of the proxy. It is
                UI_PASSWORD in the .env file, or the one you last set in the web UI.
              </Note>
            </div>
            <TextField
              label="Password"
              name="password"
              type="password"
              autoComplete="current-password"
              required
              autoFocus
            />
            <ErrorText>{offline ? NOT_ANSWERING : error}</ErrorText>
            <Button type="submit" busy={busy}>
              Log in
            </Button>
          </form>
        </section>
      </Tray>
    </main>
  );
}
