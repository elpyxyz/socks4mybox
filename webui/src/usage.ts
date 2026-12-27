import { bytes, counted } from "./format";
import type { ProxyState } from "./types";

/** What a user has open now. */
export function inUse({ connections }: ProxyState, name: string): string {
  const open = connections.filter(({ user }) => user === name);
  const moved = open.reduce((sum, { sent, received }) => sum + sent + received, 0);
  return open.length
    ? `${counted(open.length, "connection")} open, ${bytes(moved)} so far`
    : "Not connected";
}

export function usageOf({ usage }: ProxyState, name: string) {
  return Object.hasOwn(usage, name) ? usage[name] : undefined; // one may be called "toString"
}
