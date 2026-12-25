import type { ReactNode } from "react";

interface Props {
  /** Whether the proxy is not answering. */
  offline: boolean;
  status: string;
  /** Where the internet sees this machine, or "". */
  publicAddress?: string;
  /** Buttons at the right-hand end. */
  children?: ReactNode;
}

export const HEADER =
  "flex items-center gap-[clamp(0.75rem,2vw,1.25rem)] px-(--edge) pt-[clamp(1rem,3vw,2.5rem)] pb-[clamp(1rem,2.5vw,2rem)]";
/** The logo, and the letters of a user on their page. */
export const LOGO = "size-[clamp(3rem,14vw,4.5rem)] flex-none";

/** As large as fits beside the logo, down to 320 pixels, and beside buttons a bit less. */
const titleSize = (buttons: boolean) =>
  buttons
    ? "text-[clamp(1rem,9vw-0.75rem,2.25rem)]"
    : "text-[clamp(1.25rem,11vw-0.75rem,2.25rem)]";

export function Header({ offline, status, publicAddress, children }: Props) {
  return (
    <header className={HEADER}>
      <img className={LOGO} src="/icon.svg" alt="" />
      <div className="min-w-0 grow">
        <h1 className={`leading-[1.15] font-bold tracking-[-0.01em] ${titleSize(!!children)}`}>
          SOCKS4MyBOX
        </h1>
        <div className="text-[clamp(1rem,2.5vw,1.125rem)] leading-[1.35] text-text-muted">
          <p>
            <span
              className={`mr-[0.45em] inline-block size-[0.55em] rounded-full ${offline ? "bg-warn" : "bg-good"}`}
            />
            {status}
          </p>
          {publicAddress && (
            <p className="pl-[1em] wrap-anywhere" title="Where the internet sees this machine">
              {publicAddress}
            </p>
          )}
        </div>
      </div>
      {children && <div className="flex flex-none items-center gap-1">{children}</div>}
    </header>
  );
}
