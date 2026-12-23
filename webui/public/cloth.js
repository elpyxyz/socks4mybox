// Traffic drawn as knitting: one column of stitches per second, the newest on
// the right. Received data grows up from the middle seam, sent data down.

const STITCH_WIDTH = 10;
const STITCH_HEIGHT = 10;
const ROWS_ABOVE = 11;
const ROWS_BELOW = 6;

/** The next 1, 2 or 5 times a power of ten, so the scale reads well. */
function roundUp(value) {
  const power = 10 ** Math.floor(Math.log10(value));
  return power * [1, 2, 5, 10].find((step) => step * power >= value * 0.999);
}

/** Draw `history`, a list of [sent, received] bytes; return the scale used. */
export function drawCloth(canvas, history) {
  const { width, height } = canvas.getBoundingClientRect();
  const seconds = Math.max(1, Math.min(history.length, Math.floor(width / STITCH_WIDTH)));
  const visible = history.slice(-seconds);
  const perRow = visible.map(([sent, received]) => Math.max(received / ROWS_ABOVE, sent / ROWS_BELOW));
  const perStitch = roundUp(Math.max(100, ...perRow));

  const ratio = devicePixelRatio || 1;
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const context = canvas.getContext("2d");
  const rows = ROWS_ABOVE + ROWS_BELOW;
  const x = canvas.width / seconds;
  const y = canvas.height / rows;
  const style = getComputedStyle(canvas);
  const color = (name) => style.getPropertyValue(name).trim();
  context.fillStyle = color("--surface-1");
  context.fillRect(0, 0, canvas.width, canvas.height);

  // One path per yarn: all its stitches are filled together.
  const yarns = { "--surface-2": new Path2D(), "--accent": new Path2D(), "--accent-hover": new Path2D() };
  visible.forEach(([sent, received], column) => {
    const up = Math.min(ROWS_ABOVE, Math.ceil(received / perStitch));
    const down = Math.min(ROWS_BELOW, Math.ceil(sent / perStitch));
    for (let row = 0; row < rows; row += 1) {
      const fromSeam = ROWS_ABOVE - row; // 1 and up above the seam, 0 and down below it
      let yarn = "--surface-2";
      if (fromSeam > 0 && fromSeam <= up) yarn = "--accent";
      if (fromSeam <= 0 && -fromSeam < down) yarn = "--accent-hover";
      addStitch(yarns[yarn], column * x, row * y, x, y);
    }
  });
  for (const [name, path] of Object.entries(yarns)) {
    context.fillStyle = color(name);
    context.fill(path);
  }
  return { perStitch, seconds };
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
