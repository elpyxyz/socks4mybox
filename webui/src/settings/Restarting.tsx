import { Button } from "../components/Button";
import { Command } from "../components/Command";
import { useToast } from "../components/Toast";
import type { DockerSettings, Restart } from "../types";
import { useBusy } from "../useBusy";
import { useProxy } from "../useProxy";
import { address, moves } from "./consequences";

interface RestartingProps {
  docker: DockerSettings;
  restart: Restart;
  load: () => Promise<void>;
}

/** After the proxy has been asked to restart. */
export function Restarting({ docker, restart: { request, watched }, load }: RestartingProps) {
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
