// Traffic drawn as knitting: one column of stitches per second or day, the newest on the
// right. Received data grows up from the middle seam, sent data down.

import type { Traffic } from "../types";

const ROWS_ABOVE = 11;
export const ROWS = 17;
const LINES = [10, 5, 0, -5]; // the rows on the axis, counted from the seam

const PLAIN = "--color-surface-2";
const ABOVE = "--color-accent";
const BELOW = "--color-accent-hover";

/** The next 1, 2 or 5 times a power of ten, so the scale reads well. */
function roundUp(value: number): number {
  const power = 10 ** Math.floor(Math.log10(value));
  return power * ([1, 2, 5].find((step) => step * power >= value * 0.999) ?? 10);
}

/** How many bytes a stitch is, so that all of `columns` fits. */
export function bytesPerStitch(columns: Traffic[]): number {
  const perRow = columns.map(({ sent, received }) =>
    Math.max(received / ROWS_ABOVE, sent / (ROWS - ROWS_ABOVE)),
  );
  return roundUp(Math.max(100, ...perRow));
}

export interface Mark {
  /** How far across or down it is, from 0 to 1. */
  at: number;
  text: string;
}

/** What the lines of the cloth mean, in the words of `amount`. */
export const amountMarks = (perStitch: number, amount: (bytes: number) => string): Mark[] =>
  LINES.map((stitches) => ({
    at: (ROWS_ABOVE - stitches) / ROWS,
    text: stitches ? amount(Math.abs(stitches) * perStitch) : "0",
  }));

/** Fill the canvas with stitches. */
export function knit(canvas: HTMLCanvasElement, columns: Traffic[]): void {
  const perStitch = bytesPerStitch(columns);
  const { width, height } = canvas.getBoundingClientRect();
  const ratio = devicePixelRatio || 1;
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const context = canvas.getContext("2d");
  if (!context) return;
  const x = canvas.width / columns.length;
  const y = canvas.height / ROWS;
  const style = getComputedStyle(canvas);
  const color = (name: string) => style.getPropertyValue(name).trim();
  context.fillStyle = color("--color-surface-1");
  context.fillRect(0, 0, canvas.width, canvas.height);

  // One path per yarn: all its stitches are filled together.
  const yarns = { [PLAIN]: new Path2D(), [ABOVE]: new Path2D(), [BELOW]: new Path2D() };
  columns.forEach(({ sent, received }, column) => {
    const above = Math.ceil(received / perStitch);
    const below = Math.ceil(sent / perStitch);
    for (let row = 0; row < ROWS; row += 1) {
      const up = ROWS_ABOVE - row; // from the seam; 0 and less are below it
      const yarn = up > 0 ? (up <= above ? ABOVE : PLAIN) : -up < below ? BELOW : PLAIN;
      addStitch(yarns[yarn], column * x, row * y, x, y);
    }
  });
  for (const [name, path] of Object.entries(yarns)) {
    context.fillStyle = color(name);
    context.fill(path);
  }

  for (const stitches of LINES) {
    context.fillStyle = color(stitches ? "--color-border" : "--color-text-muted");
    const top = Math.round((ROWS_ABOVE - stitches) * y);
    context.fillRect(0, top, canvas.width, Math.ceil(ratio));
  }
}

/** A knit stitch: two slanted legs that meet at the bottom in a V. */
function addStitch(path: Path2D, left: number, top: number, width: number, height: number) {
  const middle = left + width / 2;
  const thick = height * 0.62;
  const slant = height * 0.42;
  for (const side of [-1, 1]) {
    const outer = middle + side * width * 0.45;
    const inner = middle + side * width * 0.05;
    path.moveTo(outer, top);
    path.lineTo(inner, top + slant);
    path.lineTo(inner, top + slant + thick);
    path.lineTo(outer, top + thick);
    path.closePath();
  }
}
