"use client";

import { useEffect, useRef } from "react";
import type { DelhiSeriesPoint } from "@/lib/delhi";
import { number, stamp } from "@/lib/format";

const lime = "#d3f871";
const teal = "#66c9b4";
const amber = "#e5ae74";

type Point = { date: number; forecast: number | null; actual: number | null; reference: number | null };
type ChartProps =
  | { kind: "forecast"; points: DelhiSeriesPoint[] }
  | { kind: "volume"; buckets: number[]; start: string };

export function Chart(props: ChartProps) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const detail = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const element = canvas.current;
    if (!element) return;
    const canvasElement = element;
    const context = canvasElement.getContext("2d");
    if (!context) return;
    const ctx = context;
    const points: Point[] = props.kind === "forecast" ? props.points.map((p) => ({
      date: Date.parse(p.target_at), forecast: p.forecast, actual: p.actual, reference: p.reference ?? null,
    })) : [];
    const data = props.kind === "volume" ? props.buckets : points.flatMap((p) => [p.forecast ?? 0, p.actual ?? 0, p.reference ?? 0]);
    const max = Math.max(1, ...data);
    const unit = 10 ** Math.floor(Math.log10(max));
    const scale = max <= 4 ? 4 : Math.ceil(max / unit) * unit;
    const origin = props.kind === "volume" ? Date.parse(props.start) : points[0]?.date;
    const end = props.kind === "volume"
      ? origin + props.buckets.length * 3600000 : points.at(-1)?.date ?? origin;
    let xAt: (index: number) => number = () => 0;
    let width = 0;
    let left = 38;
    const right = 12;

    function draw(highlight?: number) {
      width = canvasElement.clientWidth;
      const height = canvasElement.clientHeight;
      if (width === 0 || height === 0) return;
      const dpi = window.devicePixelRatio || 1;
      canvasElement.width = Math.round(width * dpi);
      canvasElement.height = Math.round(height * dpi);
      ctx.scale(dpi, dpi);
      const top = 10;
      const bottom = height - 24;
      left = scale > 999 ? 43 : 34;
      const usable = width - left - right;
      const y = (value: number) => bottom - value * (bottom - top) / scale;
      const count = props.kind === "volume" ? props.buckets.length : points.length;
      const position = (time: number) => origin === end ? left + usable / 2 : left + (time - origin) / (end - origin) * usable;
      xAt = (index) => props.kind === "volume" ? left + (index + 0.5) * usable / count : position(points[index].date);
      ctx.font = "10px system-ui";
      ctx.fillStyle = "#a5b3a6";
      ctx.textAlign = "right";
      for (let step = 0; step <= 4; step++) {
        const value = scale * step / 4;
        ctx.strokeStyle = "#2d392e";
        ctx.beginPath(); ctx.moveTo(left, y(value)); ctx.lineTo(width - right, y(value)); ctx.stroke();
        ctx.fillText(number(value, 1), left - 6, y(value) + 3);
      }
      if (Number.isFinite(origin)) {
        const ticks = origin === end ? 1 : width < 420 ? 3 : 5;
        for (let i = 0; i < ticks; i++) {
          const fraction = ticks === 1 ? .5 : i / (ticks - 1);
          const time = origin + fraction * (end - origin);
          const iso = new Date(time).toISOString();
          ctx.textAlign = i === 0 ? "left" : i === ticks - 1 ? "right" : "center";
          ctx.fillText(
            end - origin < 86400000 ? iso.slice(11, 16) : `${iso.slice(5, 10)} ${iso.slice(11, 16)}`,
            left + fraction * usable, height - 6,
          );
        }
      }
      if (props.kind === "volume") {
        const barWidth = Math.max(2, usable / count * 0.66);
        props.buckets.forEach((value, index) => {
          ctx.fillStyle = highlight === index ? "#ecffb7" : "#a8d45f";
          ctx.fillRect(xAt(index) - barWidth / 2, y(value), barWidth, bottom - y(value));
        });
      } else {
        for (const series of ["reference", "forecast", "actual"] as const) {
          const color = { forecast: lime, actual: teal, reference: amber }[series];
          ctx.strokeStyle = color;
          ctx.lineWidth = 2;
          ctx.beginPath();
          let open = false;
          points.forEach((point, index) => {
            const value = point[series];
            if (index > 0 && point.date - points[index - 1].date > 3_600_000) open = false;
            if (value === null) { open = false; return; }
            if (!open) { ctx.moveTo(xAt(index), y(value)); open = true; }
            else ctx.lineTo(xAt(index), y(value));
          });
          ctx.stroke();
          ctx.fillStyle = color;
          points.forEach((point, index) => {
            const value = point[series];
            if (value === null) return;
            ctx.beginPath(); ctx.arc(xAt(index), y(value), index === highlight ? 4 : 2, 0, Math.PI * 2); ctx.fill();
          });
        }
      }
      if (highlight !== undefined) {
        ctx.setLineDash([3, 3]);
        ctx.strokeStyle = "#899887";
        ctx.beginPath(); ctx.moveTo(xAt(highlight), top); ctx.lineTo(xAt(highlight), bottom); ctx.stroke();
        ctx.setLineDash([]);
      }
    }
    const resize = new ResizeObserver(() => draw());
    resize.observe(canvasElement);
    function hover(event: PointerEvent) {
      const x = event.clientX - canvasElement.getBoundingClientRect().left;
      if (x < left || x > width - right) return clear();
      const count = props.kind === "volume" ? props.buckets.length : points.length;
      if (!count) return;
      let best = 0;
      for (let index = 1; index < count; index++) {
        if (Math.abs(xAt(index) - x) < Math.abs(xAt(best) - x)) best = index;
      }
      draw(best);
      if (detail.current) {
        detail.current.hidden = false;
        detail.current.textContent = props.kind === "volume"
          ? `${stamp(new Date(origin + best * 3600000).toISOString())} · ${number(props.buckets[best])} forecasts`
          : `${stamp(new Date(points[best].date).toISOString())} · Forecast ${number(points[best].forecast, 1)} · Actual ${number(points[best].actual, 1)} µg/m³${points[best].reference == null ? "" : ` · Persistence ${number(points[best].reference, 1)}`}`;
      }
    }
    function clear() {
      if (detail.current) detail.current.hidden = true;
      draw();
    }
    canvasElement.addEventListener("pointermove", hover);
    canvasElement.addEventListener("pointerleave", clear);
    draw();
    return () => {
      resize.disconnect();
      canvasElement.removeEventListener("pointermove", hover);
      canvasElement.removeEventListener("pointerleave", clear);
    };
  }, [props]);

  return <div className="relative">
    <canvas ref={canvas} className="chart" role="img" aria-label={props.kind === "volume" ? "Forecast counts by hour" : "Measured and forecast PM2.5 by target time"} />
    <div ref={detail} hidden className="pointer-events-none absolute left-10 top-2 rounded-md border border-line bg-panel px-2 py-1 text-xs" />
  </div>;
}

export function ForecastLegend({ comparison = false }: { comparison?: boolean }) {
  return <div className="legend"><span className="legend-item"><span className="legend-line" style={{ background: lime }} />{comparison ? "Selected estimate" : "Forecast"}</span>
    <span className="legend-item"><span className="legend-line" style={{ background: teal }} />Observed</span>{comparison && <span className="legend-item"><span className="legend-line" style={{ background: amber }} />Persistence</span>}</div>;
}
