import { useLayoutEffect, useRef, useState, type PointerEvent } from "react";
import type { Traffic } from "../types";
import { amountMarks, bytesPerStitch, knit, ROWS, type Mark } from "./cloth";

export interface ChartData {
  /** Oldest first. */
  columns: Traffic[];
  /** Marks below the cloth, the newest first. */
  times: Mark[];
  /** The time of the newest column, if the cloth glides there from one second before
      instead of jumping. Its first column is then a spare one, hidden on the left. */
  glideTo?: number;
}

interface Props {
  /** What to draw on a cloth this many pixels wide. */
  data: (width: number) => ChartData;
  /** How many columns the cloth has the shape of, so that its stitches are square. */
  shape: (width: number) => number;
  /** The words for an amount of bytes. */
  amount: (bytes: number) => string;
  /** Told how far across the pointer is, from 0 to 1, or null when it leaves. */
  onPoint: (across: number | null, width: number) => void;
  minHeight?: number;
  faded?: boolean;
}

/** A knitted chart with its axes. Screen readers skip it, so say the same in words. */
export function Chart({ data, shape, amount, onPoint, minHeight = 0, faded = false }: Props) {
  const frame = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0); // 0 while the chart is in a hidden view
  useLayoutEffect(() => {
    const node = frame.current!;
    const measure = () => setWidth(node.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  const drawn = width ? data(width) : undefined;
  const point = ({ clientX, currentTarget }: PointerEvent) => {
    const { left, width } = currentTarget.getBoundingClientRect();
    onPoint((clientX - left) / width, width);
  };

  return (
    <div
      aria-hidden="true"
      className="grid grid-cols-[4rem_minmax(0,1fr)] gap-x-[0.6rem] gap-y-[0.4rem] text-[0.8125rem] leading-[1.2] text-text-muted"
    >
      <div className="relative">
        {drawn &&
          amountMarks(bytesPerStitch(drawn.columns), amount).map(({ at, text }) => (
            <span
              key={at}
              className="absolute right-0 -translate-y-1/2 whitespace-nowrap"
              style={{ top: `${at * 100}%` }}
            >
              {text}
            </span>
          ))}
      </div>
      <div
        ref={frame}
        className={`relative w-full touch-pan-y overflow-hidden rounded-new-control ${faded ? "opacity-50 grayscale" : ""}`}
        style={{ aspectRatio: `${shape(width)} / ${ROWS}`, minHeight }}
        onPointerDown={point}
        onPointerMove={point}
        onPointerLeave={() => onPoint(null, width)}
      >
        {drawn && <Cloth {...drawn} width={width} />}
      </div>
      <div className="relative col-start-2 h-[1.2em]">
        {drawn?.times.map(({ at, text }, index) => (
          // The newest is at the edge, and stays inside it.
          <span
            key={index}
            className={`absolute whitespace-nowrap ${index ? "-translate-x-1/2" : "right-0"}`}
            style={index ? { left: `${at * 100}%` } : undefined}
          >
            {text}
          </span>
        ))}
      </div>
    </div>
  );
}

function Cloth({ columns, glideTo, width }: ChartData & { width: number }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const last = useRef({ drawing: "", glideTo: 0 });
  const stitch = glideTo === undefined ? 0 : width / (columns.length - 1);

  useLayoutEffect(() => {
    const node = canvas.current!;
    // Drawing is slow, so only if something changed.
    const { height } = node.getBoundingClientRect();
    const drawing = JSON.stringify([columns, glideTo, width, height, devicePixelRatio]);
    if (drawing === last.current.drawing) return;
    knit(node, columns);
    const moved = glideTo !== undefined && glideTo - last.current.glideTo > 0.5;
    last.current = { drawing, glideTo: moved ? glideTo : last.current.glideTo };
    if (moved && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
      for (const glide of node.getAnimations()) glide.cancel();
      node.animate({ translate: [`${stitch}px`, "0px"] }, 1000);
    }
  });

  return (
    <canvas
      ref={canvas}
      className="absolute h-full max-w-none"
      style={{ width: width + stitch, left: -stitch }}
    />
  );
}
