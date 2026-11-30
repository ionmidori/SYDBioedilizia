/**
 * Pure scaling and formatting helpers for SYD Control native SVG charts.
 * Guaranteed finite coordinates (never NaN / Infinity) on empty or zero datasets.
 */

export function formatEuroCompact(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return '€0';
  if (value >= 1_000_000) {
    return `€${(value / 1_000_000).toLocaleString('it-IT', { maximumFractionDigits: 1 })}M`;
  }
  if (value >= 1_000) {
    return `€${(value / 1_000).toLocaleString('it-IT', { maximumFractionDigits: 1 })}k`;
  }
  return `€${Math.round(value).toLocaleString('it-IT')}`;
}

export interface ChartScale {
  max: number;
  ticks: number[];
}

export function computeChartScale(
  values: number[],
  tickCount = 4,
  options?: { integerOnly?: boolean },
): ChartScale {
  const finite = values.filter((v) => Number.isFinite(v) && v > 0);
  const rawMax = finite.length > 0 ? Math.max(...finite) : 0;
  if (rawMax <= 0) {
    return { max: 1, ticks: [0, 1] };
  }
  const magnitude = 10 ** Math.floor(Math.log10(rawMax));
  const normalized = rawMax / magnitude;
  const niceFactor = normalized <= 1 ? 1 : normalized <= 2 ? 2 : normalized <= 5 ? 5 : 10;
  const max = niceFactor * magnitude;
  const steps = Math.max(1, tickCount - 1);

  if (options?.integerOnly) {
    const intMax = Math.max(1, Math.ceil(max));
    if (intMax <= steps) {
      return {
        max: intMax,
        ticks: Array.from({ length: intMax + 1 }, (_, i) => i),
      };
    }
    const rawTicks = Array.from({ length: steps + 1 }, (_, i) => Math.round((intMax * i) / steps));
    return { max: intMax, ticks: Array.from(new Set(rawTicks)) };
  }

  const ticks = Array.from({ length: steps + 1 }, (_, i) => Math.round(((max * i) / steps) * 100) / 100);
  return { max, ticks };
}

export function buildTrendPolyline(
  values: number[],
  max: number,
  {
    plotLeft,
    plotWidth,
    plotTop,
    plotHeight,
  }: { plotLeft: number; plotWidth: number; plotTop: number; plotHeight: number },
): string {
  if (values.length === 0 || max <= 0) return '';
  const step = plotWidth / values.length;
  return values
    .map((value, idx) => {
      const clamped = Number.isFinite(value) && value > 0 ? Math.min(value, max) : 0;
      const x = plotLeft + step * idx + step / 2;
      const y = plotTop + plotHeight - (clamped / max) * plotHeight;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');
}
