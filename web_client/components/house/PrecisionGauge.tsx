'use client';

import { StatusBadge } from '@/components/ui/status-badge';
import type { StatusTone } from '@/lib/brand/tokens.generated';
import { cn } from '@/lib/utils';

const RADIUS = 40;
const CIRCUMFERENCE = 2 * Math.PI * RADIUS;

interface PrecisionTier {
    label: string;
    tone: StatusTone;
}

function resolvePrecisionTier(value: number | null): PrecisionTier {
    if (value === null) return { label: 'In attesa', tone: 'info' };
    if (value >= 80) return { label: 'Alta affidabilità', tone: 'success' };
    if (value >= 50) return { label: 'Media affidabilità', tone: 'info' };
    return { label: 'In raccolta', tone: 'warning' };
}

export interface PrecisionGaugeProps {
    precision: number | null | undefined;
    subtitle?: string;
    compact?: boolean;
    className?: string;
}

/**
 * Native SVG radial gauge displaying the real estimate precision (`quote.estimate.precision`).
 * Animated solely via `stroke-dashoffset` with strict `prefers-reduced-motion` support.
 */
export function PrecisionGauge({
    precision,
    subtitle,
    compact = false,
    className,
}: PrecisionGaugeProps) {
    const normalized =
        typeof precision === 'number' && Number.isFinite(precision)
            ? Math.min(100, Math.max(0, Math.round(precision)))
            : null;

    const dashOffset =
        normalized === null ? CIRCUMFERENCE : CIRCUMFERENCE * (1 - normalized / 100);
    const tier = resolvePrecisionTier(normalized);
    const ariaLabel =
        normalized === null
            ? 'Precisione della stima non ancora disponibile'
            : `Precisione della stima: ${normalized}%`;

    return (
        <div
            className={cn(
                'flex items-center gap-4 rounded-xl bg-primary-subtle/60 p-4',
                compact && 'gap-3 p-3',
                className,
            )}
        >
            <div
                role="img"
                aria-label={ariaLabel}
                className={cn('relative shrink-0', compact ? 'size-16' : 'size-20')}
            >
                <svg viewBox="0 0 104 104" className="size-full -rotate-90" aria-hidden="true">
                    <circle
                        cx="52"
                        cy="52"
                        r={RADIUS}
                        fill="none"
                        stroke="var(--role-surface-muted)"
                        strokeWidth="9"
                    />
                    <circle
                        data-testid="precision-gauge-arc"
                        cx="52"
                        cy="52"
                        r={RADIUS}
                        fill="none"
                        stroke="var(--role-primary)"
                        strokeWidth="9"
                        strokeLinecap="round"
                        strokeDasharray={CIRCUMFERENCE}
                        strokeDashoffset={dashOffset}
                        className="transition-[stroke-dashoffset] duration-500 ease-out motion-reduce:transition-none"
                    />
                </svg>
                <span
                    className={cn(
                        'pointer-events-none absolute inset-0 flex items-center justify-center font-serif font-bold text-ink tabular-nums',
                        compact ? 'text-base' : 'text-lg',
                    )}
                >
                    {normalized === null ? '—' : `${normalized}%`}
                </span>
            </div>

            <div className="min-w-0 flex-1 space-y-1.5">
                <div className="flex flex-wrap items-center gap-2">
                    <p className="text-sm font-semibold text-ink">
                        {normalized === null ? 'Precisione in calcolo' : 'Precisione della stima'}
                    </p>
                    <StatusBadge tone={tier.tone}>{tier.label}</StatusBadge>
                </div>
                <p className="text-xs leading-relaxed text-ink-muted">
                    {subtitle ??
                        (normalized === null
                            ? 'Inizia in chat per raccogliere misure e foto delle stanze.'
                            : normalized >= 80
                              ? 'Dati completi per una valutazione accurata del team.'
                              : 'Aggiungi misure o foto nelle stanze mancanti per aumentare la precisione.')}
                </p>
            </div>
        </div>
    );
}
