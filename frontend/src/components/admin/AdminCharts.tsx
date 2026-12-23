"use client";

import { useState } from "react";

import { Pill } from "@/components/ui/Pill";
import { LIST_TILE } from "@/components/ui/form-styles";
import { ACCENT_RAMP, CHART_NEUTRAL, TAPPABLE_HOVER } from "@/components/ui/styles";
import { formatDate } from "@/lib/format";

function isHourlyBucket(raw: string | undefined): boolean {
  return Boolean(raw && raw.includes("T"));
}

function formatBucketAxis(raw: string): string {
  if (!raw.includes("T")) return formatDate(raw);
  const d = new Date(raw);
  if (isNaN(d.getTime())) return raw;
  return `${String(d.getUTCHours()).padStart(2, "0")}:00 UTC`;
}

function formatBucketDetail(raw: string): string {
  if (!raw.includes("T")) return formatDate(raw);
  const d = new Date(raw);
  if (isNaN(d.getTime())) return raw;
  return `${formatDate(raw)}, ${String(d.getUTCHours()).padStart(2, "0")}:00 UTC`;
}

export type TrendSentiment = "good" | "bad" | "neutral";

export interface KpiDelta {
  label: string;
  sentiment: TrendSentiment;
}

/** Compare a current figure against a previous period figure, returning a signed percentage delta. */
export function percentDelta(
  current: number | null | undefined,
  previous: number | null | undefined,
  options?: { lowerIsBetter?: boolean },
): KpiDelta | null {
  if (
    current === null ||
    current === undefined ||
    previous === null ||
    previous === undefined ||
    previous <= 0
  ) {
    return null;
  }
  const pct = Math.round(((current - previous) / previous) * 100);
  if (pct === 0) return { label: "0% vs prev", sentiment: "neutral" };
  const sign = pct > 0 ? "+" : "";
  const good = options?.lowerIsBetter ? pct < 0 : pct > 0;
  return {
    label: `${sign}${pct}% vs prev`,
    sentiment: good ? "good" : "bad",
  };
}

/** Compare two 0..1 rates, returning a signed percentage-point delta. */
export function ratePointDelta(
  current: number | null | undefined,
  previous: number | null | undefined,
  options?: { lowerIsBetter?: boolean },
): KpiDelta | null {
  if (
    current === null ||
    current === undefined ||
    previous === null ||
    previous === undefined
  ) {
    return null;
  }
  const pts = Math.round((current - previous) * 100);
  if (pts === 0) return { label: "0 pts vs prev", sentiment: "neutral" };
  const sign = pts > 0 ? "+" : "";
  const good = options?.lowerIsBetter ? pts < 0 : pts > 0;
  return {
    label: `${sign}${pts} pts vs prev`,
    sentiment: good ? "good" : "bad",
  };
}

const DELTA_TEXT: Record<TrendSentiment, string> = {
  good: "text-orange-400",
  bad: "text-red-400",
  neutral: "text-neutral-500",
};

export function AdminKpiTile({
  value,
  label,
  hint,
  delta,
  onClick,
}: {
  value: string;
  label: string;
  hint?: string;
  delta?: KpiDelta | null;
  onClick?: () => void;
}) {
  const content = (
    <>
      <div className="flex items-baseline justify-between gap-2">
        <div className="text-lg font-semibold text-neutral-100 tabular-nums truncate">{value}</div>
        {delta && (
          <span
            className={`text-[11px] font-medium tabular-nums shrink-0 ${DELTA_TEXT[delta.sentiment]}`}
          >
            {delta.label}
          </span>
        )}
      </div>
      <div className="mt-0.5 text-xs text-neutral-400">{label}</div>
      {hint && <div className="mt-1 text-[11px] text-neutral-500 truncate">{hint}</div>}
    </>
  );

  if (onClick) {
    return (
      <button
        type="button"
        onClick={onClick}
        className={`${LIST_TILE} ${TAPPABLE_HOVER} text-left w-full cursor-pointer`}
      >
        {content}
      </button>
    );
  }

  return <div className={LIST_TILE}>{content}</div>;
}

export interface BreakdownSegment {
  key: string;
  label: string;
  count: number;
  paint?: string;
}

/** Stacked horizontal proportional bar + legend pills (matching SourceHostBar). */
export function BreakdownBar({
  segments,
  emptyText = "No data in this window.",
}: {
  segments: BreakdownSegment[];
  emptyText?: string;
}) {
  const nonZero = segments.filter((s) => s.count > 0);
  if (nonZero.length === 0) {
    return <p className="text-xs text-neutral-500">{emptyText}</p>;
  }
  const total = nonZero.reduce((sum, s) => sum + s.count, 0);

  return (
    <div>
      <div className="flex h-2 w-full overflow-hidden rounded-full bg-neutral-800" aria-hidden="true">
        {nonZero.map((seg, i) => (
          <div
            key={seg.key}
            className={seg.paint ?? ACCENT_RAMP[Math.min(i, ACCENT_RAMP.length - 1)]}
            style={{ flexGrow: seg.count, flexBasis: 0, minWidth: "3px" }}
          />
        ))}
      </div>
      <ul className="mt-2.5 flex flex-wrap gap-1.5 list-none">
        {nonZero.map((seg, i) => {
          const paint = seg.paint ?? ACCENT_RAMP[Math.min(i, ACCENT_RAMP.length - 1)];
          const pct = total > 0 ? Math.round((seg.count / total) * 100) : 0;
          return (
            <li key={seg.key}>
              <Pill
                icon={
                  <span
                    className={`size-2 shrink-0 rounded-full ring-1 ring-neutral-700 ${paint}`}
                    aria-hidden="true"
                  />
                }
              >
                {seg.label} · {seg.count} ({pct}%)
              </Pill>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export interface StackedSeriesDef {
  key: string;
  label: string;
  paint: string;
}

export interface StackedBarPoint {
  date: string;
  values: Record<string, number>;
}

/** Daily stacked vertical bar chart with Y-axis ticks, gridlines, and hover/tap readout. */
export function StackedBarChart({
  data,
  series,
  unitLabel = "items",
  emptyText = "No activity in this window.",
}: {
  data: StackedBarPoint[];
  series: StackedSeriesDef[];
  unitLabel?: string;
  emptyText?: string;
}) {
  const [activeIndex, setActiveIndex] = useState<number | null>(null);

  const totals = data.map((d) => series.reduce((sum, s) => sum + (d.values[s.key] ?? 0), 0));
  const maxTotal = Math.max(0, ...totals);
  const sumAll = totals.reduce((a, b) => a + b, 0);

  if (data.length === 0 || maxTotal === 0) {
    return <p className="text-xs text-neutral-500 py-4">{emptyText}</p>;
  }

  const hourly = isHourlyBucket(data[0]?.date);
  const midTick = Math.max(1, Math.round(maxTotal / 2));
  const active = activeIndex !== null ? data[activeIndex] : null;
  const activeTotal = activeIndex !== null ? totals[activeIndex] : 0;
  const firstDate = formatBucketAxis(data[0].date);
  const midDate = formatBucketAxis(data[Math.floor(data.length / 2)].date);
  const lastDate = formatBucketAxis(data[data.length - 1].date);

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between text-[11px] text-neutral-500 tabular-nums">
        <span>
          Peak: {maxTotal}/{hourly ? "hr" : "day"}
        </span>
        <span>
          Total: {sumAll} {unitLabel}
        </span>
      </div>

      <div className="flex gap-2">
        {/* Y-axis ticks */}
        <div
          aria-hidden="true"
          className="flex h-32 flex-col justify-between pt-1 text-right text-[10px] leading-none text-neutral-500 tabular-nums shrink-0 min-w-[1.5rem]"
        >
          <span>{maxTotal}</span>
          <span>{midTick}</span>
          <span>0</span>
        </div>

        <div className="min-w-0 flex-1 space-y-1.5">
          <div
            className="relative flex h-32 items-end gap-[2px] border-b border-neutral-800 pt-1"
            onMouseLeave={() => setActiveIndex(null)}
          >
            {/* Top and midline guides */}
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-x-0 top-1 border-t border-dashed border-neutral-800/70"
            />
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-x-0 top-1/2 border-t border-dashed border-neutral-800/80"
            />
            {data.map((point, idx) => {
              const total = totals[idx];
              const heightPct = maxTotal > 0 ? (total / maxTotal) * 100 : 0;
              const isActive = activeIndex === idx;
              return (
                <button
                  key={point.date}
                  type="button"
                  onMouseEnter={() => setActiveIndex(idx)}
                  onFocus={() => setActiveIndex(idx)}
                  onClick={() => setActiveIndex(idx)}
                  aria-label={`${formatBucketDetail(point.date)}: ${total} ${unitLabel}`}
                  className={`group relative flex h-full flex-1 flex-col justify-end rounded-t-[2px] transition-colors ${
                    isActive ? "bg-neutral-800/70" : "hover:bg-neutral-800/35"
                  }`}
                >
                  {total > 0 ? (
                    <div
                      className="flex w-full flex-col-reverse overflow-hidden rounded-t-[2px]"
                      style={{ height: `${Math.max(heightPct, 4)}%` }}
                    >
                      {series.map((s) => {
                        const val = point.values[s.key] ?? 0;
                        if (val <= 0) return null;
                        return (
                          <div
                            key={s.key}
                            className={`w-full ${s.paint}`}
                            style={{ flexGrow: val, flexBasis: 0, minHeight: "2px" }}
                          />
                        );
                      })}
                    </div>
                  ) : (
                    <div className={`h-[2px] w-full ${CHART_NEUTRAL}`} />
                  )}
                </button>
              );
            })}
          </div>

          <div className="flex items-center justify-between text-[10px] text-neutral-500 tabular-nums">
            <span>{firstDate}</span>
            {data.length > 7 && <span>{midDate}</span>}
            <span>{lastDate}</span>
          </div>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-neutral-400 min-h-[1.25rem]">
        <span aria-live="polite" className="tabular-nums">
          {active ? (
            <>
              <span className="text-neutral-200 font-medium">{formatBucketDetail(active.date)}</span>
              {" · "}
              {activeTotal} {unitLabel}
              {series
                .filter((s) => (active.values[s.key] ?? 0) > 0)
                .map((s) => ` · ${s.label}: ${active.values[s.key]}`)
                .join("")}
            </>
          ) : (
            <span className="text-neutral-500">
              Hover or tap {hourly ? "an hour" : "a day"} for details
            </span>
          )}
        </span>
      </div>

      <ul className="flex flex-wrap gap-1.5 list-none">
        {series.map((s) => {
          const seriesSum = data.reduce((acc, d) => acc + (d.values[s.key] ?? 0), 0);
          return (
            <li key={s.key}>
              <Pill
                icon={
                  <span
                    className={`size-2 shrink-0 rounded-full ring-1 ring-neutral-700 ${s.paint}`}
                    aria-hidden="true"
                  />
                }
              >
                {s.label} · {seriesSum}
              </Pill>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export interface LineChartPoint {
  date: string;
  value: number | null;
  barValue?: number;
}

/** Lightweight theme-aware SVG line chart with Y-axis ticks, shaded area, and optional tight Y domain. */
export function TrendLineChart({
  data,
  formatValue,
  formatBarValue,
  barLabel,
  lineLabel,
  referenceLine,
  referenceLabel,
  tightDomain = false,
  emptyText = "Not enough data to plot a trend yet.",
}: {
  data: LineChartPoint[];
  formatValue: (v: number) => string;
  formatBarValue?: (v: number) => string;
  barLabel?: string;
  lineLabel: string;
  referenceLine?: number | null;
  referenceLabel?: string;
  /** Fit the Y axis tightly around observed min/max so subtle price or duration trends stand out. */
  tightDomain?: boolean;
  emptyText?: string;
}) {
  const [activeIndex, setActiveIndex] = useState<number | null>(null);

  const validPoints = data
    .map((d, idx) => ({ ...d, idx }))
    .filter((d): d is LineChartPoint & { value: number; idx: number } => d.value !== null);
  const maxBar = Math.max(0, ...data.map((d) => d.barValue ?? 0));

  if (validPoints.length === 0 && maxBar === 0) {
    return <p className="text-xs text-neutral-500 py-4">{emptyText}</p>;
  }

  const values = validPoints.map((d) => d.value);
  const refIncluded =
    referenceLine !== null && referenceLine !== undefined && referenceLine > 0
      ? [referenceLine]
      : [];
  const rawMax = Math.max(0, ...values, ...refIncluded);
  const rawMin = values.length > 0 ? Math.min(...values, ...refIncluded) : 0;

  let yMin = 0;
  let yMax = Math.max(rawMax, 0.0001);
  if (tightDomain && values.length > 0) {
    const span = rawMax - rawMin;
    const pad = span > 0 ? span * 0.2 : Math.max(rawMax * 0.15, 0.01);
    yMin = Math.max(0, rawMin - pad);
    yMax = rawMax + pad;
  }
  const ySpan = Math.max(yMax - yMin, 0.0001);
  const yMid = yMin + ySpan / 2;

  const width = 400;
  const height = 128;
  const padY = 8;
  const plotH = height - padY * 2;
  const stepX = data.length > 1 ? width / (data.length - 1) : width;

  const yFor = (val: number) => padY + plotH - ((val - yMin) / ySpan) * plotH;
  const xFor = (idx: number) => (data.length > 1 ? idx * stepX : width / 2);

  const polylinePoints = validPoints
    .map((p) => `${xFor(p.idx).toFixed(1)},${yFor(p.value).toFixed(1)}`)
    .join(" ");

  const areaPoints =
    validPoints.length > 1
      ? `${xFor(validPoints[0].idx).toFixed(1)},${(height - padY).toFixed(1)} ${polylinePoints} ${xFor(validPoints[validPoints.length - 1].idx).toFixed(1)},${(height - padY).toFixed(1)}`
      : "";

  const hourly = isHourlyBucket(data[0]?.date);
  const active = activeIndex !== null ? data[activeIndex] : null;
  const firstDate = formatBucketAxis(data[0].date);
  const midDate = formatBucketAxis(data[Math.floor(data.length / 2)].date);
  const lastDate = formatBucketAxis(data[data.length - 1].date);

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-neutral-500 tabular-nums">
        <span>
          Range: {formatValue(rawMin)} to {formatValue(rawMax)}
        </span>
        {referenceLabel &&
          referenceLine !== null &&
          referenceLine !== undefined &&
          referenceLine > 0 && (
            <span className="text-neutral-400">
              {referenceLabel}: {formatValue(referenceLine)}
            </span>
          )}
      </div>

      <div className="flex gap-2">
        {/* Y-axis ticks */}
        <div
          aria-hidden="true"
          className="flex h-32 flex-col justify-between py-1 text-right text-[10px] leading-none text-neutral-500 tabular-nums shrink-0 min-w-[2.5rem]"
        >
          <span>{formatValue(yMax)}</span>
          <span>{formatValue(yMid)}</span>
          <span>{formatValue(yMin)}</span>
        </div>

        <div className="min-w-0 flex-1 space-y-1.5">
          <div
            className="relative h-32 w-full border-b border-neutral-800"
            onMouseLeave={() => setActiveIndex(null)}
          >
            <svg
              viewBox={`0 0 ${width} ${height}`}
              preserveAspectRatio="none"
              className="h-full w-full overflow-visible"
              aria-hidden="true"
            >
              {/* Horizontal guides */}
              <line
                x1={0}
                x2={width}
                y1={padY}
                y2={padY}
                strokeDasharray="3 3"
                strokeWidth={1}
                vectorEffect="non-scaling-stroke"
                className="stroke-neutral-800/80"
              />
              <line
                x1={0}
                x2={width}
                y1={padY + plotH / 2}
                y2={padY + plotH / 2}
                strokeDasharray="3 3"
                strokeWidth={1}
                vectorEffect="non-scaling-stroke"
                className="stroke-neutral-800/80"
              />

              {/* Optional daily background bars */}
              {maxBar > 0 &&
                data.map((d, idx) => {
                  const bv = d.barValue ?? 0;
                  if (bv <= 0) return null;
                  const barW = Math.max(2, width / Math.max(data.length, 1) - 2);
                  const barH = Math.max(2, (bv / maxBar) * (plotH * 0.72));
                  const bx =
                    data.length > 1
                      ? Math.max(0, Math.min(width - barW, xFor(idx) - barW / 2))
                      : width / 2 - barW / 2;
                  return (
                    <rect
                      key={d.date}
                      x={bx}
                      y={height - padY - barH}
                      width={barW}
                      height={barH}
                      rx={1}
                      className="fill-orange-500/25"
                    />
                  );
                })}

              {/* Subtle area fill under line when no bars */}
              {maxBar === 0 && areaPoints && (
                <polygon points={areaPoints} className="fill-orange-500/10" />
              )}

              {/* Reference cap or window average line */}
              {referenceLine !== null &&
                referenceLine !== undefined &&
                referenceLine > 0 && (
                  <line
                    x1={0}
                    x2={width}
                    y1={yFor(referenceLine)}
                    y2={yFor(referenceLine)}
                    strokeDasharray="4 4"
                    strokeWidth={1}
                    vectorEffect="non-scaling-stroke"
                    className="stroke-neutral-400/70"
                  />
                )}

              {/* Trend polyline */}
              {validPoints.length > 1 && (
                <polyline
                  fill="none"
                  strokeWidth={2}
                  vectorEffect="non-scaling-stroke"
                  points={polylinePoints}
                  className="stroke-orange-400"
                />
              )}

              {/* Active vertical cursor */}
              {activeIndex !== null && (
                <line
                  x1={xFor(activeIndex)}
                  x2={xFor(activeIndex)}
                  y1={0}
                  y2={height}
                  strokeWidth={1}
                  vectorEffect="non-scaling-stroke"
                  className="stroke-neutral-500"
                />
              )}
            </svg>

            {/* Single observed point marker when there is no polyline yet */}
            {validPoints.length === 1 && activeIndex !== validPoints[0].idx && (
              <span
                aria-hidden="true"
                className="pointer-events-none absolute size-2 -translate-x-1/2 -translate-y-1/2 rounded-full bg-orange-400"
                style={{
                  left: `${(xFor(validPoints[0].idx) / width) * 100}%`,
                  top: `${(yFor(validPoints[0].value) / height) * 100}%`,
                }}
              />
            )}

            {/* Non-stretched active point marker */}
            {activeIndex !== null && active && active.value !== null && (
              <span
                aria-hidden="true"
                className="pointer-events-none absolute size-2 -translate-x-1/2 -translate-y-1/2 rounded-full bg-orange-400 ring-2 ring-neutral-900"
                style={{
                  left: `${(xFor(activeIndex) / width) * 100}%`,
                  top: `${(yFor(active.value) / height) * 100}%`,
                }}
              />
            )}

            {/* Hit targets */}
            <div className="absolute inset-0 flex">
              {data.map((d, idx) => (
                <button
                  key={d.date}
                  type="button"
                  onMouseEnter={() => setActiveIndex(idx)}
                  onFocus={() => setActiveIndex(idx)}
                  onClick={() => setActiveIndex(idx)}
                  aria-label={`${formatBucketDetail(d.date)}: ${d.value !== null ? formatValue(d.value) : "no data"}`}
                  className="flex-1 h-full cursor-pointer bg-transparent"
                />
              ))}
            </div>
          </div>

          <div className="flex items-center justify-between text-[10px] text-neutral-500 tabular-nums">
            <span>{firstDate}</span>
            {data.length > 7 && <span>{midDate}</span>}
            <span>{lastDate}</span>
          </div>
        </div>
      </div>

      <div className="text-xs text-neutral-400 min-h-[1.25rem] tabular-nums" aria-live="polite">
        {active ? (
          <>
            <span className="text-neutral-200 font-medium">{formatBucketDetail(active.date)}</span>
            {active.value !== null && ` · ${lineLabel}: ${formatValue(active.value)}`}
            {formatBarValue && active.barValue !== undefined && barLabel && (
              <>
                {" · "}
                {barLabel}: {formatBarValue(active.barValue)}
              </>
            )}
            {active.value === null && (!active.barValue || active.barValue === 0) && " · No runs"}
          </>
        ) : (
          <span className="text-neutral-500">
            Hover or tap {hourly ? "an hour" : "a day"} for details
          </span>
        )}
      </div>
    </div>
  );
}

/** Progress bar comparing month spend and projected month-end spend against the monthly cap. */
export function BudgetProgressBar({
  spendUsd,
  projectedUsd,
  budgetUsd,
  formatMoney,
}: {
  spendUsd: number;
  projectedUsd: number;
  budgetUsd: number;
  formatMoney: (n: number) => string;
}) {
  if (budgetUsd <= 0) {
    return (
      <div className="text-xs text-neutral-400 tabular-nums">
        Month spend: <span className="text-neutral-100 font-medium">{formatMoney(spendUsd)}</span>
        {" · "}Projected month-end:{" "}
        <span className="text-neutral-200">{formatMoney(projectedUsd)}</span>
        {" · "}No monthly cap set
      </div>
    );
  }

  const pct = Math.min(100, Math.round((spendUsd / budgetUsd) * 100));
  const projPct = Math.min(100, Math.round((projectedUsd / budgetUsd) * 100));
  const barPaint =
    spendUsd >= budgetUsd ? "bg-red-500" : pct >= 80 ? "bg-amber-500" : "bg-orange-500";

  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs tabular-nums">
        <span className="text-neutral-300">
          Month budget:{" "}
          <span className="font-medium text-neutral-100">{formatMoney(spendUsd)}</span> /{" "}
          {formatMoney(budgetUsd)} ({pct}%)
        </span>
        <span
          className={
            projectedUsd > budgetUsd ? "text-amber-300 font-medium" : "text-neutral-400"
          }
        >
          Projected month-end: {formatMoney(projectedUsd)}
        </span>
      </div>
      <div className="relative h-2 w-full overflow-hidden rounded-full bg-neutral-800">
        {projPct > pct && (
          <div
            className="absolute inset-y-0 left-0 bg-neutral-600/60 rounded-full"
            style={{ width: `${projPct}%` }}
            aria-hidden="true"
          />
        )}
        <div
          className={`relative h-full rounded-full ${barPaint}`}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}
