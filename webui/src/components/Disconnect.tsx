import { target } from "../format";
import type { Connection } from "../types";
import { useBusy } from "../useBusy";
import { useProxy } from "../useProxy";
import { Button } from "./Button";
import { useToast } from "./Toast";

export function Disconnect({
  connection,
  className,
}: {
  connection: Connection;
  className?: string;
}) {
  const { act, latest } = useProxy();
  const toast = useToast();
  const [busy, run] = useBusy();
  const where = target(connection);

  const disconnect = () =>
    run(async () => {
      const error = await act("connections/close", { id: connection.id });
      if (!error || latest()) toast(error || `Disconnected ${where}`);
    });

  return (
    <Button
      size="small"
      className={className}
      busy={busy}
      aria-label={`Disconnect ${where}`}
      onClick={() => void disconnect()}
    >
      Disconnect
    </Button>
  );
}
