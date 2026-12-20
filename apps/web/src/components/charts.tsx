/**
 * Charts.
 *
 * uPlot (Canvas 2D) rather than an SVG charting library: a telemetry panel can
 * receive thousands of points, and SVG creates one node per point. uPlot draws
 * 166k points in ~25ms and uses a fraction of the memory.
 */
import { useEffect, useMemo, useRef } from "react";
import uPlot from "uplot";
import "uplot/dist/uPlot.min.css";

export interface SeriesDef {
  key: string;
  label: string;
  color: string;
  scale?: "y" | "y2";
  fill?: boolean;
  dash?: number[];
}

interface Props {
  data: Array<Record<string, number | null | string>>;
  xKey: string;
  series: SeriesDef[];
  height?: number;
  yFormat?: (value: number) => string;
  showLegend?: boolean;
}

function css(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#888";
}

export function TimeSeries({ data, xKey, series, height = 160, yFormat, showLegend = true }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const chart = useRef<uPlot | null>(null);

  const { plotData, options } = useMemo(() => {
    // x is an index, and the tick labels come from the data itself. This keeps
    // the axis honest regardless of timezone or how the backend formats times.
    const labels = data.map((row) => String(row[xKey] ?? ""));
    const rows = data.map(
      (row, index) =>
        [index, ...series.map((s) => (row[s.key] === null || row[s.key] === undefined ? null : Number(row[s.key])))] as number[],
    ) as uPlot.AlignedData;

    const fmtLabel = (index: number): string => {
      const iso = labels[index];
      if (!iso) return "";
      const date = new Date(iso);
      if (Number.isNaN(date.getTime())) return iso;
      const needsDay = data.length > 0 && (Date.parse(labels[labels.length - 1]) - Date.parse(labels[0])) > 86_400_000;
      return needsDay
        ? date.toLocaleString(undefined, { month: "short", day: "2-digit", hour: "2-digit" })
        : date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
    };

    const nonNull = rows.filter((row) => row.slice(1).some((value) => value !== null)).length;
    const sparse = nonNull <= 12;
    const hasSecond = series.some((s) => s.scale === "y2");
    const opts: uPlot.Options = {
      width: 100,
      height,
      padding: [10, 12, 0, 8],
      cursor: {
        sync: { key: "pulse" },
        drag: { x: true, y: false, setScale: false },
        points: { size: 5 },
      },
      legend: { show: showLegend, live: true },
      scales: { x: { time: false }, y: { auto: true }, ...(hasSecond ? { y2: { auto: true } } : {}) },
      axes: [
        {
          stroke: css("--color-ink-3"),
          grid: { stroke: css("--color-line"), width: 1 },
          ticks: { stroke: css("--color-line"), width: 1, size: 4 },
          font: `10px ${css("--font-mono") || "monospace"}`,
          space: 70,
          size: 26,
          splits: (_u, _axis, _min, _max, incr) => {
            const step = Math.max(1, Math.round(incr));
            const out: number[] = [];
            for (let i = 0; i < labels.length; i += step) out.push(i);
            return out;
          },
          values: (_u, splits) => splits.map((value) => fmtLabel(Math.round(value))),
        },
        {
          stroke: css("--color-ink-3"),
          grid: { stroke: css("--color-line"), width: 1 },
          ticks: { stroke: css("--color-line"), width: 1, size: 4 },
          font: `10px ${css("--font-mono") || "monospace"}`,
          size: 52,
          values: (_u, splits) => splits.map((value) => (yFormat ? yFormat(value) : String(value))),
        },
      ],
      series: [
        {
          label: "time",
          value: (_u: uPlot, raw: number | null) => {
            if (raw === null || raw === undefined) return "--";
            return fmtLabel(Math.round(raw)) || "--";
          },
        },
        ...series.map((s) => ({
          label: s.label,
          stroke: s.color,
          fill: s.fill ? `${s.color}22` : undefined,
          width: 1.5,
          dash: s.dash,
          points: { show: sparse, size: 4, width: 1.5 },
          scale: s.scale,
          value: (_u: uPlot, v: number | null) => (v === null ? "—" : yFormat ? yFormat(v) : String(v)),
        })),
      ],
    };
    return { plotData: rows, options: opts };
  }, [data, xKey, series, height, yFormat, showLegend]);

  useEffect(() => {
    if (!host.current) return;
    const element = host.current;
    const instance = new uPlot({ ...options, width: Math.max(120, element.clientWidth) }, plotData, element);
    chart.current = instance;
    const last = plotData[0].length - 1;
    if (last > 0) instance.setCursor({ idx: last, left: 0, top: 0 } as never);

    const observer = new ResizeObserver(() => {
      instance.setSize({ width: Math.max(120, element.clientWidth), height });
    });
    observer.observe(element);
    return () => {
      observer.disconnect();
      instance.destroy();
      chart.current = null;
    };
  }, [options, plotData, height]);

  return <div ref={host} className="w-full" />;
}

export function Sparkline({
  values,
  color = "var(--color-signal)",
  height = 22,
  width = 72,
}: {
  values: number[];
  color?: string;
  height?: number;
  width?: number;
}) {
  if (!values.length) return <div style={{ height }} />;
  const max = Math.max(...values, 1);
  const min = Math.min(...values, 0);
  const span = max - min || 1;
  const step = width / Math.max(1, values.length - 1);
  const points = values
    .map((value, index) => `${(index * step).toFixed(1)},${(height - ((value - min) / span) * (height - 2) - 1).toFixed(1)}`)
    .join(" ");
  return (
    <svg width={width} height={height} aria-hidden="true" className="overflow-visible">
      <polyline points={points} fill="none" stroke={color} strokeWidth="1.25" strokeLinejoin="round" />
    </svg>
  );
}

/** Horizontal share bar, used for cost Pareto and breakdowns. */
export function ShareBar({ value, color = "var(--color-signal)" }: { value: number; color?: string }) {
  return (
    <div className="h-[5px] w-full overflow-hidden rounded-full bg-[var(--color-surface-3)]">
      <div
        className="h-full rounded-full"
        style={{ width: `${Math.min(100, Math.max(0, value))}%`, background: color }}
      />
    </div>
  );
}
