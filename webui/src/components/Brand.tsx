interface Props {
  /** Whether the proxy is not answering. */
  offline: boolean;
  status: string;
  /** Where the internet sees this machine, or "". */
  publicAddress?: string;
  /** Whether it leaves only the logo on a screen that is neither narrow nor wide. */
  shrinks?: boolean;
}

/** The logo and the name, and below them how the proxy is. */
export function Brand({ offline, status, publicAddress, shrinks = false }: Props) {
  return (
    <div className="flex min-w-0 items-center gap-3">
      <img className="size-14 flex-none" src="/icon.svg" alt="" />
      <div className={`min-w-0 ${shrinks ? "sm:max-lg:sr-only" : ""}`}>
        <p className="text-[1.375rem] leading-[1.2] font-bold tracking-[-0.01em]">
          SOCKS4MyBOX
        </p>
        <div className="text-new-small leading-[1.35] text-text-muted">
          <p className="pl-[1em]">
            <span
              className={`mr-[0.45em] -ml-[1em] inline-block size-[0.55em] rounded-full ${offline ? "bg-warn" : "bg-good"}`}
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
    </div>
  );
}
