// Traffic drawn as knitting: one column of stitches per second, the newest on
// the right. Received data grows up from the middle seam, sent data down.

const STITCH = 10; // the smallest width of one, in CSS pixels
const ROWS_ABOVE = 11;
const ROWS = 17; // style.css sizes the cloth by this, so that stitches stay square

const PLAIN = "--surface-2";
const ABOVE = "--accent";
const BELOW = "--accent-hover";

/** The next 1, 2 or 5 times a power of ten, so the scale reads well. */
function roundUp(value) {
  const power = 10 ** Math.floor(Math.log10(value));
  return power * [1, 2, 5, 10].find((step) => step * power >= value * 0.999);
}

/** Draw `history`, a list of [sent, received] bytes; return the scale used. */
export function drawCloth(canvas, history) {
  const seconds = fitting(canvas.clientWidth, history.length);
  return { perStitch: draw(canvas, history.slice(-seconds)), seconds };
}

/** Like drawCloth, in a frame that hides one more second on the left. If `moved`,
    there is a new second, and the cloth glides there instead of jumping. */
export function drawMovingCloth(frame, history, moved) {
  const [canvas] = frame.children;
  const seconds = fitting(frame.clientWidth, history.length - 1);
  const stitch = frame.clientWidth / seconds;
  canvas.style.width = `${frame.clientWidth + stitch}px`;
  canvas.style.marginLeft = `${-stitch}px`;
  const perStitch = draw(canvas, history.slice(-seconds - 1));
  if (moved && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    for (const glide of canvas.getAnimations()) glide.cancel();
    canvas.animate({ translate: [`${stitch}px`, "0px"] }, 1000);
  }
  return { perStitch, seconds };
}

const fitting = (width, available) => Math.max(1, Math.min(available, Math.floor(width / STITCH)));

/** Draw each of `visible` as a column; return how many bytes a stitch is. */
function draw(canvas, visible) {
  const perRow = visible.map(([sent, received]) => Math.max(received / ROWS_ABOVE, sent / (ROWS - ROWS_ABOVE)));
  const perStitch = roundUp(Math.max(100, ...perRow));
  knit(canvas, visible.length, (column, row) => {
    const [sent, received] = visible[column];
    if (row < ROWS_ABOVE) return ROWS_ABOVE - row <= Math.ceil(received / perStitch) ? ABOVE : PLAIN;
    return row - ROWS_ABOVE < Math.ceil(sent / perStitch) ? BELOW : PLAIN;
  });
  return perStitch;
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
