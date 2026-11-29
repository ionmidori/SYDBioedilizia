'use client';

import type { MediaCategorySlice } from '@/lib/house-readiness';
import { cn } from '@/lib/utils';

export interface MediaDistributionBarProps {
    slices: readonly MediaCategorySlice[];
    activeType?: string;
    onSelectType?: (type: MediaCategorySlice['type']) => void;
    className?: string;
}

/**
 * Proportional segmented media bar + explicit text legend so color never carries meaning alone.
 */
export function MediaDistributionBar({
    slices,
    activeType,
    onSelectType,
    className,
}: MediaDistributionBarProps) {
    if (slices.length === 0) return null;

    return (
        <div className={cn('space-y-2.5', className)}>
            <div
                role="img"
                aria-label={slices.map((s) => `${s.label}: ${s.count}`).join(', ')}
                className="flex h-2 w-full gap-0.5 overflow-hidden rounded-full bg-surface-muted"
            >
                {slices.map((slice) => (
                    <div
                        key={slice.type}
                        data-testid="media-distribution-segment"
                        style={{ width: `${slice.percent}%` }}
                        className={cn(
                            'h-full first:rounded-l-full last:rounded-r-full transition-opacity duration-150 motion-reduce:transition-none',
                            slice.barClass,
                            activeType && activeType !== 'all' && activeType !== slice.type && 'opacity-35',
                        )}
                    />
                ))}
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
                {slices.map((slice) => {
                    const isActive = activeType === slice.type;
                    const content = (
                        <>
                            <span aria-hidden="true" className={cn('size-2 shrink-0 rounded-full', slice.dotClass)} />
                            <span className="font-medium text-ink">{slice.label}</span>
                            <span className="text-ink-muted tabular-nums">({slice.count})</span>
                        </>
                    );

                    if (!onSelectType) {
                        return (
                            <span
                                key={slice.type}
                                className="inline-flex min-h-8 items-center gap-1.5 rounded-lg px-2 text-xs"
                            >
                                {content}
                            </span>
                        );
                    }

                    return (
                        <button
                            key={slice.type}
                            type="button"
                            aria-pressed={isActive}
                            onClick={() => onSelectType(slice.type)}
                            className={cn(
                                'inline-flex min-h-9 cursor-pointer select-none items-center gap-1.5 rounded-lg border px-2.5 text-xs transition-colors touch-manipulation',
                                'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                                isActive
                                    ? 'border-primary/40 bg-primary-subtle text-primary-ink'
                                    : 'border-transparent bg-transparent hover:bg-surface-muted',
                            )}
                        >
                            {content}
                        </button>
                    );
                })}
            </div>
        </div>
    );
}
