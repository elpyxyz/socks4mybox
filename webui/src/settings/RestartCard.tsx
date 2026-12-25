import { useState, type InputHTMLAttributes, type ReactNode } from "react";
import { Button } from "../components/Button";
import { Command } from "../components/Command";
import { Input, LITERAL } from "../components/fields";
import { Card } from "../components/layout";
import { Note } from "../components/text";
import { useToast } from "../components/Toast";
import type { DockerSettings, Restart, SettingsAnswer } from "../types";
import { useBusy } from "../useBusy";
import { useProxy, useProxyStateNow } from "../useProxy";
import { address, consequences, moves } from "./consequences";
import { SettingsForm } from "./parts";
import { useConfirm } from "./useConfirm";
import { useDraft } from "./useDraft";
import type { SettingsNow } from "./useSettings";

/** The settings that need a restart, or what is happening to the last change. */
export function RestartCard({ settings: { answer, load } }: { settings: SettingsNow }) {
  // It stays here, as the form goes away once the proxy has been asked to restart.
  const [ask, dialog] = useConfirm();
  if (!answer?.restart) return null; // without Docker
  return (
    <Card
      icon="ports"
      title="Addresses and memory"
      note="These need a restart, which ends all connections and logs you out. It takes a few seconds. If the proxy does not start with them, the old ones come back."
    >
      {answer.restart.request ? (
        <Waiting docker={answer.docker} restart={answer.restart} load={load} />
      ) : (
        <RestartForm answer={answer} error={answer.restart.error} load={load} ask={ask} />
      )}
      {dialog}
    </Card>
  );
}

interface RestartFormProps {
  answer: SettingsAnswer;
  /** Why the last restart failed, or "". */
  error: string;
  load: () => Promise<void>;
  ask: ReturnType<typeof useConfirm>[0];
}

function RestartForm({ answer, error: failure, load, ask }: RestartFormProps) {
  const { act, latest } = useProxy();
  const { users } = useProxyStateNow();
  const { fields, unsaved, change } = useDraft<keyof DockerSettings>(answer.docker);
  const [error, setError] = useState<string>();

  async function restart() {
    const values = Object.fromEntries(
      Object.entries(fields).map(([name, text]) => [name, text.trim()]),
    ) as unknown as DockerSettings;
    setError(
      await ask({
        title: "Restart with these changes?",
        button: "Save and restart",
        consequences: consequences(values, answer, users.length),
        action: async () => {
          const error = await act("restart", values);
          if (!error && latest()) await load();
          return error;
        },
      }),
    );
  }

  const field = (id: string, name: keyof DockerSettings) => ({
    id,
    value: fields[name],
    onChange: (value: string) => change({ [name]: value }),
  });
  return (
    <SettingsForm
      ready
      submitLabel={unsaved ? "Save and restart" : "Restart"}
      error={error || failure}
      onSubmit={restart}
    >
      <datalist id="hosts">
        <option value="127.0.0.1">This machine only</option>
        <option value="0.0.0.0">All machines that can reach it</option>
      </datalist>
      <Fields legend="Proxy">
        <Field
          {...field("socks-bind", "SOCKS_BIND")}
          label="Address"
          note="127.0.0.1 is this machine only, 0.0.0.0 lets others in."
          list="hosts"
          required
        />
        <Field
          {...field("socks-port", "SOCKS_PORT")}
          label="Port"
          inputMode="numeric"
          required
        />
        <Field
          {...field("udp-ports", "UDP_PORTS")}
          label="UDP ports"
          note="One for each program using UDP."
          required
        />
        <Field
          {...field("memory", "PROXY_MEMORY")}
          label="Memory in MB"
          note="512 is enough for 750 connections, 1024 for 1710."
          type="number"
          min={256}
          max={4096}
          required
        />
      </Fields>
      <Fields legend="Web UI">
        <Field {...field("ui-bind", "UI_BIND")} label="Address" list="hosts" required />
        <Field {...field("ui-port", "UI_PORT")} label="Port" inputMode="numeric" required />
        <Field
          {...field("domain", "UI_DOMAIN")}
          label="Domain"
          note="Opens the web UI to everyone at https:// and this domain. Its DNS must point to this machine, and ports 80 and 443 must be open."
          className="col-span-full"
          placeholder="none"
          maxLength={254}
          inputMode="url"
        />
      </Fields>
    </SettingsForm>
  );
}

function Fields({ legend, children }: { legend: string; children: ReactNode }) {
  return (
    <fieldset className="mb-5 grid min-w-0 grid-cols-[repeat(auto-fit,minmax(min(11rem,100%),1fr))] gap-4 border-t border-border pt-5">
      {/* As a float it lies inside the border, like the other headings. */}
      <legend className="float-left col-span-full font-semibold">{legend}</legend>
      {children}
    </fieldset>
  );
}

interface FieldProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "onChange"> {
  id: string;
  label: string;
  note?: string;
  onChange: (value: string) => void;
}

function Field({ id, label, note, onChange, className, ...rest }: FieldProps) {
  return (
    <div className={className}>
      <label className="mb-[0.35rem] block" htmlFor={id}>
        {label}
      </label>
      <Input
        id={id}
        aria-describedby={note && `${id}-note`}
        onChange={(event) => onChange(event.currentTarget.value)}
        {...LITERAL}
        {...rest}
      />
      {note && (
        <Note id={`${id}-note`} className="mt-[0.35rem]">
          {note}
        </Note>
      )}
    </div>
  );
}

interface WaitingProps {
  docker: DockerSettings;
  restart: Restart;
  load: () => Promise<void>;
}

/** After the proxy has been asked to restart. */
function Waiting({ docker, restart: { request, watched }, load }: WaitingProps) {
  const { act, latest } = useProxy();
  const toast = useToast();
  const [busy, run] = useBusy();
  const byItself = request?.applying || watched;
  const values = { ...docker, ...request?.values };

  const cancel = () =>
    run(async () => {
      const error = await act("restart/cancel", {});
      if (!latest()) return;
      await load();
      toast(error || "Cancelled the restart");
    });

  return (
    <div className="grid justify-items-start gap-4">
      <p role="status" className="wrap-anywhere">
        {byItself ? "Restarting. " : "Waiting to restart. "}
        {moves(values, docker) ? (
          <>Then log in at {address(values, docker)}. </>
        ) : (
          "Log in again when it is done. "
        )}
        {!byItself &&
          "To start it, run this on the proxy’s machine, in the folder with compose.yaml:"}
      </p>
      {!byItself && (
        <>
          <Command parts={["./deploy/apply-settings.sh"]} />
          <Button look="quiet" busy={busy} onClick={() => void cancel()}>
            Cancel the restart
          </Button>
        </>
      )}
    </div>
  );
}
