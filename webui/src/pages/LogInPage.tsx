import { useState, type FormEvent } from "react";
import { NOT_ANSWERING } from "../api";
import { Button } from "../components/Button";
import { TextField } from "../components/fields";
import { Header } from "../components/Header";
import { PAGE_CARD } from "../components/layout";
import { ErrorText } from "../components/text";
import { useBusy } from "../useBusy";
import { loginProblem, useProxy } from "../useProxy";

export function LogInPage() {
  const proxy = useProxy();
  const [error, setError] = useState("");
  const [busy, run] = useBusy();
  const problem = loginProblem(proxy);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    // Read from the field when needed, so that the password is not kept anywhere else.
    const field = event.currentTarget.elements.namedItem("password") as HTMLInputElement;
    void run(async () => {
      let error = await proxy.act("login", { password: field.value });
      if (!error) {
        if (proxy.latest()) return; // which shows the dashboard
        error = NOT_ANSWERING; // the password was right, but then the proxy stopped
      }
      setError(error);
      field.select();
    });
  }

  return (
    <>
      <Header offline={!!problem} status={problem ? "Not answering" : "Running"} />
      <main
        className={`mx-auto mt-[clamp(1.5rem,9vh,5rem)] mb-8 w-[min(26rem,100%-2*var(--edge))] [--control:3rem] ${PAGE_CARD}`}
      >
        <form className="grid gap-5" onSubmit={submit}>
          <h2 className="text-[1.75rem] leading-tight font-bold">Log in</h2>
          <TextField
            label="Password"
            name="password"
            type="password"
            autoComplete="current-password"
            required
            autoFocus
          />
          <ErrorText>{problem || error}</ErrorText>
          <Button type="submit" busy={busy}>
            Log in
          </Button>
        </form>
      </main>
    </>
  );
}
