import { visibleStats, type PortfolioItem } from '@/lib/portfolio';

/**
 * The stats row of a card. Which stats appear is configured in
 * `PORTFOLIO_VISIBLE_STATS` (lib/portfolio/config.ts), not here.
 */
export function ProjectStats({ stats }: { stats: PortfolioItem['stats'] }) {
    const items = visibleStats(stats);
    if (items.length === 0) return null;

    return (
        <dl className="flex flex-wrap gap-x-6 gap-y-2 border-t border-line pt-3.5">
            {items.map(({ key, label, value }) => (
                <div key={key} className="block">
                    <dt className="block font-sans text-[11px] font-medium uppercase tracking-[0.12em] text-ink-muted">
                        {label}
                    </dt>
                    <dd className="mt-0.5 block font-sans text-sm font-normal tabular-nums text-ink">
                        {value || '—'}
                    </dd>
                </div>
            ))}
        </dl>
    );
}
