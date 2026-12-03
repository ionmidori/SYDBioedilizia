'use client';

import { useCallback, useState } from 'react';
import Link from 'next/link';
import {
    ArrowRight,
    CheckCircle2,
    ChevronDown,
    Download,
    Loader2,
    MessageSquare,
    Send,
    XCircle,
} from 'lucide-react';
import { SubmitQuoteDialog } from '@/components/dashboard/SubmitQuoteDialog';
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuLabel,
    DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Skeleton } from '@/components/ui/skeleton';
import { StatusBadge } from '@/components/ui/status-badge';
import { openChat } from '@/lib/chat-events';
import { getQuoteStatusMeta } from '@/lib/house-readiness';
import { logger } from '@/lib/logger';
import { quotesApi } from '@/lib/quotes-api';
import type { Quote, QuoteHistory, QuoteItem, QuoteListItem, QuoteRoom } from '@/types/quote';

const WITH_THE_TEAM = new Set(['pending_review', 'in_review']);

function formatDate(iso: string): string {
    if (!iso) return '';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '';
    return date.toLocaleDateString('it-IT', { day: '2-digit', month: 'short', year: 'numeric' });
}

function formatEuro(value: number): string {
    return value.toLocaleString('it-IT', { style: 'currency', currency: 'EUR' });
}

function groupByRoom(items: QuoteItem[], rooms: QuoteRoom[]) {
    if (rooms.length === 0) return [{ id: 'all', label: 'Lavorazioni', items }];
    const known = new Set(rooms.map((r) => r.room_id));
    const groups = rooms.map((r) => ({
        id: r.room_id,
        label: r.room_label,
        items: items.filter((item) => item.room_id === r.room_id),
    }));
    const others = items.filter((item) => !item.room_id || !known.has(item.room_id));
    if (others.length > 0) groups.push({ id: 'others', label: 'Altre lavorazioni', items: others });
    return groups.filter((g) => g.items.length > 0);
}

export interface OverviewQuoteCardProps {
    chatId: string;
    quote: Quote | null | undefined;
    history: QuoteHistory | null | undefined;
    listedQuote?: QuoteListItem;
    isLoading?: boolean;
}

/**
 * Active house quote card on `/dashboard`. Enforces confidentiality (never shows `€`
 * in drafts or in-progress revisions) and renders simultaneous sent quote + in_progress
 * revision cleanly separated, with a Radix dropdown for older revision PDFs.
 */
export function OverviewQuoteCard({
    chatId,
    quote,
    history,
    listedQuote,
    isLoading = false,
}: OverviewQuoteCardProps) {
    const [submitOpen, setSubmitOpen] = useState(false);
    const [downloadingRev, setDownloadingRev] = useState<number | 'current' | null>(null);
    const [downloadError, setDownloadError] = useState<string | null>(null);

    const handleDownloadPdf = useCallback(
        async (revision?: number) => {
            setDownloadingRev(revision ?? 'current');
            setDownloadError(null);
            try {
                const { pdf_url } = await quotesApi.getQuotePdfUrl(chatId, revision);
                window.open(pdf_url, '_blank', 'noopener,noreferrer');
            } catch (error) {
                logger.error('[OverviewQuoteCard] PDF download failed', error);
                setDownloadError('PDF non disponibile al momento. Riprova tra poco.');
            } finally {
                setDownloadingRev(null);
            }
        },
        [chatId],
    );

    if (isLoading) {
        return (
            <section
                aria-busy="true"
                aria-label="Caricamento preventivo"
                className="flex flex-col justify-between gap-4 rounded-2xl border border-line bg-surface p-5"
            >
                <div className="space-y-3">
                    <Skeleton className="h-6 w-44 rounded-lg" />
                    <Skeleton className="h-24 w-full rounded-xl" />
                    <Skeleton className="h-11 w-full rounded-xl" />
                </div>
            </section>
        );
    }

    const statusMeta = getQuoteStatusMeta(quote?.status);
    const isDraft = quote?.status === 'draft';
    const isApprovedOrSent = quote?.status === 'approved' || quote?.status === 'sent';
    const olderRevisions =
        history?.sent.filter((entry) => entry.revision !== quote?.version) ?? [];
    const currentSentEntry = history?.sent.find((entry) => entry.revision === quote?.version);
    const displayTotal =
        (quote?.financials?.grand_total ?? 0) > 0
            ? quote!.financials.grand_total
            : (listedQuote?.grand_total ?? currentSentEntry?.grand_total ?? 0);
    const canDownloadPdf =
        listedQuote !== undefined
            ? listedQuote.pdf_available
            : currentSentEntry !== undefined
              ? currentSentEntry.pdf_available
              : true;

    return (
        <section
            aria-labelledby="heading-preventivo-attivo"
            className="flex flex-col justify-between gap-4 rounded-2xl border border-line bg-surface p-5"
        >
            <div className="space-y-4">
                <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                        <h2
                            id="heading-preventivo-attivo"
                            className="font-serif text-lg font-bold text-ink"
                        >
                            Preventivo attivo
                        </h2>
                        {quote?.quote_number && (
                            <p className="mt-0.5 text-xs font-medium text-accent-ink tabular-nums">
                                {quote.quote_number}
                            </p>
                        )}
                    </div>
                    <StatusBadge tone={statusMeta.tone}>{statusMeta.label}</StatusBadge>
                </div>

                {!quote ? (
                    <div className="flex flex-col items-center gap-3 rounded-xl bg-canvas px-4 py-6 text-center">
                        <p className="text-sm text-ink-muted">
                            Ancora nessun preventivo. Racconta in chat i lavori che vuoi fare: SYD lo prepara stanza per stanza.
                        </p>
                        <button
                            type="button"
                            onClick={() => openChat('Vorrei preparare il preventivo della mia casa.')}
                            className="inline-flex min-h-11 cursor-pointer select-none items-center gap-2 rounded-xl bg-accent px-4 text-sm font-semibold text-on-accent transition-colors hover:bg-accent/90 touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                        >
                            <MessageSquare aria-hidden="true" className="size-4" />
                            Chiedilo in chat
                        </button>
                    </div>
                ) : (
                    <div className="space-y-4">
                        {history?.in_progress && (
                            <div
                                data-testid="quote-revision"
                                data-revision-state={history.in_progress.state}
                                className="space-y-3 rounded-xl border border-line bg-accent-subtle p-4"
                            >
                                <div className="flex items-center justify-between gap-2">
                                    <h3 className="text-sm font-bold text-ink">Nuova versione</h3>
                                    {history.in_progress.state === 'with_team' && (
                                        <StatusBadge tone="success">In lavorazione</StatusBadge>
                                    )}
                                    {history.in_progress.state === 'rejected' && (
                                        <StatusBadge tone="danger">Non accolta</StatusBadge>
                                    )}
                                </div>

                                {history.in_progress.items.length > 0 && (
                                    <ul className="divide-y divide-line">
                                        {groupByRoom(
                                            history.in_progress.items,
                                            history.in_progress.rooms,
                                        ).map((group) => (
                                            <li key={group.id} className="py-2 first:pt-0 last:pb-0">
                                                <p className="text-xs font-semibold text-accent-ink">
                                                    {group.label}
                                                </p>
                                                <p className="mt-0.5 text-xs text-ink">
                                                    {group.items.map((i) => i.description).join(' · ')}
                                                </p>
                                            </li>
                                        ))}
                                    </ul>
                                )}

                                <p className="text-xs text-ink-muted">
                                    Il preventivo ricevuto resta valido finché SYD Bioedilizia non invia quello aggiornato.
                                </p>

                                {history.in_progress.state === 'draft' && (
                                    <button
                                        type="button"
                                        data-testid="submit-quote-button"
                                        onClick={() => setSubmitOpen(true)}
                                        className="inline-flex min-h-11 w-full cursor-pointer select-none items-center justify-center gap-2 rounded-xl bg-primary px-4 text-sm font-semibold text-on-primary transition-colors hover:bg-primary-hover active:scale-[0.98] touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                                    >
                                        <Send aria-hidden="true" className="size-4" />
                                        Invia richiesta
                                    </button>
                                )}
                            </div>
                        )}

                        {isDraft && quote.items.length === 0 && (
                            <p className="text-sm text-ink-muted">
                                Il preventivo è in preparazione in chat.
                            </p>
                        )}

                        {isDraft && quote.items.length > 0 && (
                            <div className="space-y-3">
                                <ul className="divide-y divide-line">
                                    {groupByRoom(quote.items, quote.rooms).map((group) => (
                                        <li key={group.id} className="py-2.5 first:pt-0">
                                            <div className="flex items-baseline justify-between gap-2">
                                                <span className="text-sm font-semibold text-ink">
                                                    {group.label}
                                                </span>
                                                <span className="text-xs text-ink-muted tabular-nums">
                                                    {group.items.length} voci
                                                </span>
                                            </div>
                                            <p className="mt-0.5 line-clamp-2 text-xs text-ink-muted">
                                                {group.items.map((i) => i.description).join(' · ')}
                                            </p>
                                        </li>
                                    ))}
                                </ul>
                                <p className="text-xs text-ink-muted">
                                    I prezzi arrivano con il preventivo di SYD Bioedilizia.
                                </p>
                                <button
                                    type="button"
                                    data-testid="submit-quote-button"
                                    onClick={() => setSubmitOpen(true)}
                                    className="inline-flex min-h-11 w-full cursor-pointer select-none items-center justify-center gap-2 rounded-xl bg-primary px-4 text-sm font-semibold text-on-primary transition-colors hover:bg-primary-hover active:scale-[0.98] touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                                >
                                    <Send aria-hidden="true" className="size-4" />
                                    Invia richiesta
                                </button>
                            </div>
                        )}

                        {WITH_THE_TEAM.has(quote.status) && (
                            <p
                                data-testid="quote-with-team"
                                className="flex items-center gap-2 rounded-xl bg-success-subtle px-3.5 py-3 text-sm font-medium text-success-ink"
                            >
                                <CheckCircle2 aria-hidden="true" className="size-4 shrink-0" />
                                Inviato a SYD Bioedilizia, in lavorazione
                            </p>
                        )}

                        {quote.status === 'rejected' && (
                            <p className="flex items-center gap-2 rounded-xl bg-danger-subtle px-3.5 py-3 text-sm text-danger-ink">
                                <XCircle aria-hidden="true" className="size-4 shrink-0" />
                                SYD Bioedilizia ti contatterà per un preventivo personalizzato.
                            </p>
                        )}

                        {isApprovedOrSent && (
                            <div className="space-y-3 rounded-xl bg-canvas p-4">
                                <div className="flex flex-wrap items-baseline justify-between gap-2">
                                    <div>
                                        <p className="text-xs text-ink-muted">Totale IVA inclusa</p>
                                        <p className="font-serif text-2xl font-bold text-ink tabular-nums">
                                            {displayTotal > 0 ? formatEuro(displayTotal) : '—'}
                                        </p>
                                    </div>
                                    {canDownloadPdf && (
                                        <button
                                            type="button"
                                            onClick={() => void handleDownloadPdf()}
                                            disabled={downloadingRev !== null}
                                            className="inline-flex min-h-11 cursor-pointer select-none items-center gap-2 rounded-xl border border-line bg-surface px-4 text-sm font-semibold text-ink transition-colors hover:bg-surface-muted disabled:opacity-50 touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                                        >
                                            {downloadingRev === 'current' ? (
                                                <Loader2 aria-hidden="true" className="size-4 animate-spin" />
                                            ) : (
                                                <Download aria-hidden="true" className="size-4 text-primary-ink" />
                                            )}
                                            Scarica PDF
                                        </button>
                                    )}
                                </div>

                                {olderRevisions.length > 0 && (
                                    <DropdownMenu>
                                        <DropdownMenuTrigger asChild>
                                            <button
                                                type="button"
                                                className="inline-flex min-h-10 cursor-pointer select-none items-center gap-1.5 rounded-lg border border-line bg-surface px-3 text-xs font-semibold text-ink-muted transition-colors hover:text-ink touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                                            >
                                                Versioni precedenti ({olderRevisions.length})
                                                <ChevronDown aria-hidden="true" className="size-3.5" />
                                            </button>
                                        </DropdownMenuTrigger>
                                        <DropdownMenuContent align="start">
                                            <DropdownMenuLabel>Scarica PDF storico</DropdownMenuLabel>
                                            {olderRevisions.map((entry) => (
                                                <DropdownMenuItem
                                                    key={entry.revision}
                                                    disabled={!entry.pdf_available || downloadingRev !== null}
                                                    onSelect={() => void handleDownloadPdf(entry.revision)}
                                                    className="justify-between gap-4 tabular-nums"
                                                >
                                                    <span>
                                                        Versione {entry.revision} · {formatDate(entry.sent_at)}
                                                    </span>
                                                    <span className="text-xs font-semibold text-ink-muted">
                                                        {entry.grand_total > 0 ? formatEuro(entry.grand_total) : 'PDF'}
                                                    </span>
                                                </DropdownMenuItem>
                                            ))}
                                        </DropdownMenuContent>
                                    </DropdownMenu>
                                )}

                                {downloadError && (
                                    <p role="alert" className="text-xs text-danger-ink">{downloadError}</p>
                                )}
                            </div>
                        )}
                    </div>
                )}
            </div>

            <div className="border-t border-line pt-3">
                <Link
                    href="/dashboard/quotes"
                    className="inline-flex min-h-10 select-none items-center gap-1.5 text-xs font-semibold text-primary-ink transition-colors hover:underline focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring rounded-lg"
                >
                    Vai a tutti i preventivi
                    <ArrowRight aria-hidden="true" className="size-3.5" />
                </Link>
            </div>

            <SubmitQuoteDialog open={submitOpen} onOpenChange={setSubmitOpen} projectId={chatId} />
        </section>
    );
}
