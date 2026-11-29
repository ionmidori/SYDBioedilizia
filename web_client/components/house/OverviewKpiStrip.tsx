'use client';

import Link from 'next/link';
import { ArrowUpRight } from 'lucide-react';
import { StatusBadge } from '@/components/ui/status-badge';
import type { StatusTone } from '@/lib/brand/tokens.generated';
import { getQuoteStatusMeta, type RoomReadiness } from '@/lib/house-readiness';
import type { MediaAsset } from '@/lib/media-utils';
import type { Quote } from '@/types/quote';

export interface OverviewKpiStripProps {
    precision: number | null | undefined;
    readinessList: readonly RoomReadiness[];
    assets: readonly MediaAsset[];
    quote: Quote | null | undefined;
}

function precisionBadge(precision: number | null): { label: string; tone: StatusTone } {
    if (precision === null) return { label: 'In attesa', tone: 'info' };
    if (precision >= 80) return { label: 'Alta', tone: 'success' };
    if (precision >= 50) return { label: 'Media', tone: 'info' };
    return { label: 'In raccolta', tone: 'warning' };
}

const CARD_BASE =
    'group flex flex-col justify-between gap-3 rounded-2xl border border-line bg-surface p-4 transition-colors duration-150 hover:border-accent focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring';

export function OverviewKpiStrip({
    precision,
    readinessList,
    assets,
    quote,
}: OverviewKpiStripProps) {
    const normalizedPrecision =
        typeof precision === 'number' && Number.isFinite(precision)
            ? Math.min(100, Math.max(0, Math.round(precision)))
            : null;
    const pBadge = precisionBadge(normalizedPrecision);

    const totalMq = readinessList.reduce((acc, r) => acc + (r.floor_mq ?? 0), 0);
    const workCount = quote?.items.length ?? 0;

    const photoCount = assets.filter((a) => a.type === 'image').length;
    const renderCount = assets.filter((a) => a.type === 'render').length;
    const mediaSubtitle =
        assets.length === 0
            ? 'Nessun file caricato'
            : `${photoCount} foto · ${renderCount} render`;

    const quoteMeta = getQuoteStatusMeta(quote?.status);

    return (
        <section
            aria-label="Indicatori chiave della casa"
            className="grid grid-cols-2 gap-3.5 lg:grid-cols-4"
        >
            <a href="#stanze-completezza" className={CARD_BASE}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-medium text-ink-muted">Precisione stima</span>
                    <StatusBadge tone={pBadge.tone}>{pBadge.label}</StatusBadge>
                </div>
                <div>
                    <p className="font-serif text-2xl font-bold text-ink tabular-nums">
                        {normalizedPrecision === null ? '—' : `${normalizedPrecision}%`}
                    </p>
                    <p className="mt-0.5 text-xs text-ink-muted">
                        {normalizedPrecision === null ? 'Avvia la stima in chat' : 'Basata sui dati raccolti'}
                    </p>
                </div>
            </a>

            <a href="#stanze-completezza" className={CARD_BASE}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-medium text-ink-muted">Stanze rilevate</span>
                    <StatusBadge tone={workCount > 0 ? 'info' : 'warning'} className="tabular-nums">
                        {workCount} lavorazioni
                    </StatusBadge>
                </div>
                <div>
                    <p className="font-serif text-2xl font-bold text-ink tabular-nums">
                        {readinessList.length}
                    </p>
                    <p className="mt-0.5 text-xs text-ink-muted tabular-nums">
                        {totalMq > 0 ? `${totalMq} m² rilevati` : 'Superfici in raccolta'}
                    </p>
                </div>
            </a>

            <Link href="/dashboard/gallery" className={CARD_BASE}>
                <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-medium text-ink-muted">Media e Render</span>
                    <ArrowUpRight
                        aria-hidden="true"
                        className="size-4 text-ink-subtle transition-colors group-hover:text-primary-ink"
                    />
                </div>
                <div>
                    <p className="font-serif text-2xl font-bold text-ink tabular-nums">
                        {assets.length}
                    </p>
                    <p className="mt-0.5 text-xs text-ink-muted tabular-nums">{mediaSubtitle}</p>
                </div>
            </Link>

            <Link href="/dashboard/quotes" className={CARD_BASE}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-medium text-ink-muted">Stato preventivo</span>
                    <StatusBadge tone={quoteMeta.tone}>{quoteMeta.label}</StatusBadge>
                </div>
                <div>
                    <p className="truncate font-serif text-xl font-bold text-ink tabular-nums">
                        {quote?.quote_number ?? 'Nessun numero'}
                    </p>
                    <p className="mt-0.5 text-xs text-ink-muted">
                        {quote ? 'Apri dettaglio preventivi' : 'Prepara bozza in chat'}
                    </p>
                </div>
            </Link>
        </section>
    );
}
