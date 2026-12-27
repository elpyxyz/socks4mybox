// Numbers, times and addresses in words.

import type { Connection } from "./types";

export function bytes(count: number): string {
  const units = ["B", "kB", "MB", "GB", "TB"];
  let unit = 0;
  while (count >= 999.5 && unit < units.length - 1) {
    count /= 1000;
    unit += 1;
  }
  const number = unit && count < 9.95 ? count.toFixed(1).replace(".0", "") : Math.round(count);
  return `${number}\u00a0${units[unit]}`;
}

export const rate = (count: number) => `${bytes(count)}/s`;

export function duration(seconds: number): string {
  seconds = Math.max(0, Math.round(seconds));
  if (seconds < 1) return "under 1 s";
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours} h ${minutes % 60} min`;
  return `${Math.floor(hours / 24)} days`;
}

/** The time, with the date in front if that was not today. */
export function clock(time: number, now: number): string {
  const date = new Date(time * 1000);
  return date.toDateString() === new Date(now * 1000).toDateString()
    ? date.toLocaleTimeString()
    : date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}

/** The date and the time to the second. */
export const dateTime = (time: number) =>
  new Date(time * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "medium" });

/** A day of the proxy's, which counts them in UTC. */
export const dayName = (day: string, more: Intl.DateTimeFormatOptions) =>
  new Date(day).toLocaleDateString([], { timeZone: "UTC", ...more });

export const counted = (count: number, noun: string) =>
  `${count} ${noun}${count === 1 ? "" : "s"}`;

export const withoutPort = (address: string) =>
  address.replace(/:\d+$/, "").replace(/^\[|\]$/g, "");

/** Where a connection goes. A UDP relay has many destinations over time, or none yet;
    this is the latest. */
export function target({ host, port, udp }: Connection): string {
  const address = host.includes(":") ? `[${host}]:${port}` : `${host}:${port}`;
  return udp ? `UDP ${host && address}` : address;
}

/** Two letters that stand for a user, like S4 for this program. */
export function monogram(name: string): string {
  const [first = "", second = ""] = name.split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  const [a = "?", b = ""] = first;
  const [c = ""] = second;
  return a.toUpperCase() + (c ? c.toUpperCase() : b.toLowerCase());
}

/** The start of the minute, for parts of a page that only need to know which day it is, so
    that they are not drawn again every second. */
export const minuteOf = (seconds: number) => Math.floor(seconds / 60) * 60;
