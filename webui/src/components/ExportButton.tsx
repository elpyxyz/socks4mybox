import type { ReactNode } from "react";
import { explain, getFile, isLoggedOut } from "../api";
import { useBusy } from "../useBusy";
import { useProxy } from "../useProxy";
import { Button } from "./Button";
import { Icon } from "./Icon";

/** Have the browser save what the proxy exports. */
async function download(what: string, file: string) {
  const url = URL.createObjectURL(await getFile(`export/${what}`));
  const day = new Date().toLocaleDateString("sv"); // as in 2026-12-24
  const link = document.createElement("a");
  link.href = url;
  link.download = `socks4mybox-${what}-${day}.${file}`;
  link.click();
  // Not at once, as some browsers only start reading it later.
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

interface Props {
  /** What to export, by its name in the API. */
  what: string;
  /** The ending of the file's name. */
  file: string;
  /** What it does, if the text on it does not say. */
  label?: string;
  size?: "normal" | "small";
  /** Gets the error text, or "" when it starts. */
  onError: (error: string) => void;
  children: ReactNode;
}

export function ExportButton({ what, file, label, size, onError, children }: Props) {
  const { leave } = useProxy();
  const [busy, run] = useBusy();
  const start = () =>
    run(async () => {
      onError("");
      try {
        await download(what, file);
      } catch (error) {
        if (isLoggedOut(error)) leave();
        else onError(explain(error));
      }
    });
  return (
    <Button
      look="quiet"
      size={size}
      busy={busy}
      aria-label={label}
      onClick={() => void start()}
    >
      <Icon name="export" />
      {children}
    </Button>
  );
}
