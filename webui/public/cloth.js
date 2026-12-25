// Traffic drawn as knitting: one column of stitches per second, the newest on
// the right. Received data grows up from the middle seam, sent data down.

const STITCH = 10; // the smallest width of one, in CSS pixels
const ROWS_ABOVE = 11;
const ROWS = 17; // style.css sizes the cloth by this, so that stitches stay square

const LINES = [10, 5, 0, -5]; // the rows on the axis, counted from the seam

const PLAIN = "--surface-2";
const ABOVE = "--accent";
const BELOW = "--accent-hover";

/** The next 1, 2 or 5 times a power of ten, so the scale reads well. */
function roundUp(value) {
  const power = 10 ** Math.floor(Math.log10(value));
  return power * [1, 2, 5, 10].find((step) => step * power >= value * 0.999);
}

/** Draw as many seconds of `history` as fit in a frame, which hides one more on
    the left. If `moved`, there is a new second, and the cloth glides there
    instead of jumping. */
export function drawMovingCloth(frame, history, moved) {
  const [canvas] = frame.children;
  const room = Math.floor(frame.clientWidth / STITCH);
  const seconds = Math.max(1, Math.min(history.length - 1, room));
  const stitch = frame.clientWidth / seconds;
  canvas.style.width = `${frame.clientWidth + stitch}px`;
  canvas.style.marginLeft = `${-stitch}px`;
  const perStitch = drawCloth(canvas, history.slice(-seconds - 1));
  if (moved && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    for (const glide of canvas.getAnimations()) glide.cancel();
    canvas.animate({ translate: [`${stitch}px`, "0px"] }, 1000);
  }
  return { perStitch, seconds };
}

/** Draw each of `visible`, a list of [sent, received] bytes, as a column; return
    how many bytes a stitch is. */
export function drawCloth(canvas, visible) {
  const perRow = visible.map(([sent, received]) => Math.max(received / ROWS_ABOVE, sent / (ROWS - ROWS_ABOVE)));
  const perStitch = roundUp(Math.max(100, ...perRow));
  knit(canvas, visible.length, (column, row) => {
    const [sent, received] = visible[column];
    if (row < ROWS_ABOVE) return ROWS_ABOVE - row <= Math.ceil(received / perStitch) ? ABOVE : PLAIN;
    return row - ROWS_ABOVE < Math.ceil(sent / perStitch) ? BELOW : PLAIN;
  });
  return perStitch;
}

/** Write the axes of a chart: what the rows of its cloth mean, in the words of
    `amount`, and `times`, a list of [how far across from 0 to 1, text]. */
export function showAxes(chart, perStitch, amount, times) {
  const amounts = LINES.map((stitches) => [
    (ROWS_ABOVE - stitches) / ROWS,
    stitches ? amount(Math.abs(stitches) * perStitch) : "0",
  ]);
  for (const [axis, marks] of [[".amounts", amounts], [".times", times]]) {
    chart.querySelector(axis).replaceChildren(
      ...marks.map(([at, text]) => {
        const mark = document.createElement("span");
        mark.textContent = text;
        mark.style.setProperty("--at", at);
        return mark;
      }),
    );
  }
}

/** Fill the canvas with stitches; `yarn` names the color of each. */
function knit(canvas, columns, yarn) {
  const { width, height } = canvas.getBoundingClientRect();
  const ratio = devicePixelRatio || 1;
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const context = canvas.getContext("2d");
  const x = canvas.width / columns;
  const y = canvas.height / ROWS;
  const style = getComputedStyle(canvas);
  const color = (name) => style.getPropertyValue(name).trim();
  context.fillStyle = color("--surface-1");
  context.fillRect(0, 0, canvas.width, canvas.height);

  // One path per yarn: all its stitches are filled together.
  const yarns = { [PLAIN]: new Path2D(), [ABOVE]: new Path2D(), [BELOW]: new Path2D() };
  for (let column = 0; column < columns; column += 1) {
    for (let row = 0; row < ROWS; row += 1) addStitch(yarns[yarn(column, row)], column * x, row * y, x, y);
  }
  for (const [name, path] of Object.entries(yarns)) {
    context.fillStyle = color(name);
    context.fill(path);
  }

  for (const stitches of LINES) {
    context.fillStyle = color(stitches ? "--border" : "--text-muted");
    context.fillRect(0, Math.round((ROWS_ABOVE - stitches) * y), canvas.width, Math.ceil(ratio));
  }
}

/** A knit stitch: two slanted legs that meet at the bottom in a V. */
function addStitch(path, left, top, width, height) {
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
