'use client';

import * as React from 'react';

import { formatEuro } from '@/components/admin/quote-status';
import { buildTrendPolyline, computeChartScale, formatEuroCompact } from '@/lib/admin/kpi-charts';
import { cn } from '@/lib/utils';
import type { KpiSeriesPoint } from '@/types/admin-content';

type MetricMode = 'value' | 'volume';

const VIEW_W = 600;
const VIEW_H = 220;
const PAD_LEFT = 54;
const PAD_RIGHT = 14;
const PAD_TOP = 16;
const PAD_BOTTOM = 30;
const PLOT_W = VIEW_W - PAD_LEFT - PAD_RIGHT;
const PLOT_H = VIEW_H - PAD_TOP - PAD_BOTTOM;

export function ApprovalsTrendChart({
  series,
  onSelectBucket,
}: {
  series: KpiSeriesPoint[];
  onSelectBucket?: (bucket: KpiSeriesPoint) => void;
}) {
  const [metric, setMetric] = React.useState<MetricMode>('value');
  const [activeIndex, setActiveIndex] = React.useState<number | null>(null);
  const [focusedIndex, setFocusedIndex] = React.useState<number | null>(null);

  const primaryValues = React.useMemo(
    () => series.map((p) => (metric === 'value' ? p.approved_value : p.approved_count)),
    [series, metric],
  );
  const secondaryValues = React.useMemo(
    () => series.map((p) => (metric === 'value' ? p.approved_count : p.submitted_count)),
    [series, metric],
  );

  const hasData = series.some((p) => p.approved_value > 0 || p.approved_count > 0 || p.submitted_count > 0);
  const scale = React.useMemo(() => {
    const base = metric === 'volume' ? [...primaryValues, ...secondaryValues] : primaryValues;
    return computeChartScale(base, 4, { integerOnly: metric === 'volume' });
  }, [metric, primaryValues, secondaryValues]);

  const secondaryMax = React.useMemo(() => {
    const raw = secondaryValues.reduce((acc, v) => Math.max(acc, v), 0);
    return raw > 0 ? raw : 1;
  }, [secondaryValues]);

  const polyline = React.useMemo(
    () =>
      buildTrendPolyline(
        secondaryValues,
        metric === 'volume' ? scale.max : secondaryMax,
        { plotLeft: PAD_LEFT, plotWidth: PLOT_W, plotTop: PAD_TOP, plotHeight: PLOT_H },
      ),
    [secondaryValues, metric, scale.max, secondaryMax],
  );

  const activePoint =
    activeIndex !== null && series[activeIndex]
      ? series[activeIndex]
      : series.length > 0
        ? series[series.length - 1]
        : null;

  const slotWidth = series.length > 0 ? PLOT_W / series.length : PLOT_W;
  const barWidth = Math.max(10, Math.min(36, slotWidth * 0.56));
  const labelStride = series.length > 8 ? 2 : 1;

  return (
    <section
      aria-labelledby="trend-chart-heading"
      className="bg-surface border border-line rounded-2xl p-5 shadow-1 flex flex-col gap-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="trend-chart-heading" className="text-sm font-semibold text-ink">
            Andamento preventivi &amp; valore
          </h2>
          <p className="text-xs text-ink-muted mt-0.5">
            {metric === 'value'
              ? 'Barre: valore approvato (€) · Linea: volume approvati'
              : 'Barre: preventivi approvati · Linea: preventivi inviati al team'}
          </p>
        </div>

        <div
          role="group"
          aria-label="Metrica grafico"
          className="inline-flex rounded-xl bg-surface-muted p-1 border border-line"
        >
          {(
            [
              { id: 'value', label: 'Valore €' },
              { id: 'volume', label: 'Volume' },
            ] as const
          ).map((tab) => {
            const selected = metric === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                aria-pressed={selected}
                onClick={() => setMetric(tab.id)}
                className={cn(
                  'min-h-11 px-3 rounded-lg text-xs font-semibold transition-colors select-none touch-manipulation cursor-pointer',
                  'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                  selected ? 'bg-surface text-ink shadow-2xs' : 'text-ink-muted hover:text-ink',
                )}
              >
                {tab.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* Dynamic live summary / tooltip (always visible inside card bounds, zero clipping) */}
      <div
        data-testid="trend-chart-tooltip"
        aria-live="polite"
        className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-line bg-canvas px-3.5 py-2 text-xs"
      >
        {activePoint ? (
          <>
            <span className="font-semibold text-ink">{activePoint.label}</span>
            <span className="flex flex-wrap items-center gap-3 text-ink-muted tabular-nums">
              <span>{activePoint.submitted_count} inviati</span>
              <span className="text-primary-ink font-medium">{activePoint.approved_count} approvati</span>
              <span className="font-semibold text-ink">{formatEuro(activePoint.approved_value)}</span>
            </span>
          </>
        ) : (
          <span className="text-ink-muted">Nessun dato nel periodo selezionato</span>
        )}
      </div>

      {!hasData ? (
        <div className="flex h-[200px] items-center justify-center rounded-xl border border-dashed border-line bg-canvas px-4 text-center text-sm text-ink-muted">
          Nessun movimento registrato nel periodo selezionato.
        </div>
      ) : (
        <div className="w-full overflow-x-auto">
          <svg
            viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
            role="img"
            aria-label={
              metric === 'value'
                ? 'Grafico andamento valore preventivi approvati nel periodo'
                : 'Grafico andamento volume preventivi approvati e inviati nel periodo'
            }
            className="w-full h-56 select-none overflow-visible"
            onMouseLeave={() => setActiveIndex(null)}
          >
            {/* Horizontal grid lines & Y-axis ticks */}
            {scale.ticks.map((tick) => {
              const y = PAD_TOP + PLOT_H - (tick / scale.max) * PLOT_H;
              return (
                <g key={tick}>
                  <line
                    x1={PAD_LEFT}
                    y1={y}
                    x2={VIEW_W - PAD_RIGHT}
                    y2={y}
                    stroke="var(--role-line)"
                    strokeWidth={1}
                    strokeDasharray={tick === 0 ? undefined : '3 3'}
                  />
                  <text
                    x={PAD_LEFT - 8}
                    y={y + 4}
                    textAnchor="end"
                    fontSize={10}
                    fill="var(--role-ink-subtle)"
                    className="tabular-nums"
                  >
                    {metric === 'value' ? formatEuroCompact(tick) : String(Math.round(tick))}
                  </text>
                </g>
              );
            })}

            {/* Interactive bars */}
            {series.map((point, index) => {
              const value = primaryValues[index] ?? 0;
              const barHeight = value > 0 ? Math.max(4, (value / scale.max) * PLOT_H) : 0;
              const centerX = PAD_LEFT + slotWidth * index + slotWidth / 2;
              const x = centerX - barWidth / 2;
              const y = PAD_TOP + PLOT_H - barHeight;
              const isHighlighted = activeIndex === index || focusedIndex === index;
              const isFocused = focusedIndex === index;
              const ariaLabel = `${point.label}: ${point.approved_count} approvati, ${formatEuro(point.approved_value)}, ${point.submitted_count} inviati`;

              return (
                <g
                  key={point.bucket_start}
                  role="button"
                  tabIndex={0}
                  aria-label={ariaLabel}
                  onMouseEnter={() => setActiveIndex(index)}
                  onFocus={() => {
                    setFocusedIndex(index);
                    setActiveIndex(index);
                  }}
                  onBlur={() => {
                    setFocusedIndex((prev) => (prev === index ? null : prev));
                    setActiveIndex((prev) => (prev === index ? null : prev));
                  }}
                  onClick={() => onSelectBucket?.(point)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault();
                      onSelectBucket?.(point);
                    }
                  }}
                  className="cursor-pointer focus-visible:outline-hidden"
                >
                  {/* Generous transparent hit target for easy hover/tap */}
                  <rect
                    x={PAD_LEFT + slotWidth * index}
                    y={PAD_TOP}
                    width={slotWidth}
                    height={PLOT_H}
                    fill={isHighlighted ? 'var(--role-surface-muted)' : 'transparent'}
                    opacity={isHighlighted ? 0.55 : 0}
                    rx={6}
                  />
                  {isFocused && (
                    <rect
                      data-testid="trend-chart-focus-ring"
                      x={PAD_LEFT + slotWidth * index + 1}
                      y={PAD_TOP + 1}
                      width={Math.max(4, slotWidth - 2)}
                      height={PLOT_H - 2}
                      rx={6}
                      fill="none"
                      stroke="var(--role-ring)"
                      strokeWidth={2}
                      pointerEvents="none"
                    />
                  )}
                  {barHeight > 0 && (
                    <rect
                      x={x}
                      y={y}
                      width={barWidth}
                      height={barHeight}
                      rx={5}
                      fill={isHighlighted ? 'var(--role-primary-hover)' : 'var(--role-primary)'}
                      className="transition-opacity duration-150 motion-reduce:transition-none"
                    />
                  )}
                  {(index % labelStride === 0 || index === series.length - 1) && (
                    <text
                      x={centerX}
                      y={VIEW_H - 8}
                      textAnchor="middle"
                      fontSize={10}
                      fill={isHighlighted ? 'var(--role-ink)' : 'var(--role-ink-subtle)'}
                      fontWeight={isHighlighted ? 600 : 400}
                    >
                      {point.label}
                    </text>
                  )}
                </g>
              );
            })}

            {/* Overlay trend polyline */}
            {polyline && (
              <polyline
                fill="none"
                stroke="var(--role-accent)"
                strokeWidth={2}
                strokeLinecap="round"
                strokeLinejoin="round"
                points={polyline}
                pointerEvents="none"
              />
            )}
          </svg>
        </div>
      )}

      {/* Full screen-reader accessible data table */}
      <table className="sr-only" aria-label="Dati andamento preventivi">
        <thead>
          <tr>
            <th>Periodo</th>
            <th>Inviati</th>
            <th>Approvati</th>
            <th>Valore approvato</th>
          </tr>
        </thead>
        <tbody>
          {series.map((point) => (
            <tr key={point.bucket_start}>
              <td>{point.label}</td>
              <td>{point.submitted_count}</td>
              <td>{point.approved_count}</td>
              <td>{formatEuro(point.approved_value)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
