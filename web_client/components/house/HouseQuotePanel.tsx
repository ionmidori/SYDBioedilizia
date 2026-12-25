'use client';

import { useCallback, useState } from 'react';
import {
    CheckCircle2,
    ChevronDown,
    Download,
    History,
    Loader2,
    MessageSquare,
    Send,
    XCircle,
} from 'lucide-react';
import { SubmitQuoteDialog } from '@/components/dashboard/SubmitQuoteDialog';
import { QuoteCard, formatDate, formatEuro } from '@/components/quotes/QuoteListClient';
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Skeleton } from '@/components/ui/skeleton';
import { StatusBadge } from '@/components/ui/status-badge';
import { useHouseQuote, useQuoteHistory } from '@/hooks/use-house-quote';
import { useQuotes } from '@/hooks/use-quotes';
import { describeApiError } from '@/lib/api-client';
import { openChat } from '@/lib/chat-events';
import { getQuoteStatusMeta } from '@/lib/house-readiness';
import { logger } from '@/lib/logger';
import { quotesApi } from '@/lib/quotes-api';
import type {
    Quote,
    QuoteHistoryItem,
    QuoteItem,
    QuoteListItem,
    QuoteRoom,
    RevisionInProgress,
} from '@/types/quote';

const WITH_THE_TEAM = new Set(['pending_review', 'in_review']);

interface Section {
    id: string;
    label: string;
    items: QuoteItem[];
}

interface Lines {
    items: QuoteItem[];
    rooms: QuoteRoom[];
}

/** The lines by room, in the quote's order; lines of no listed room last. */
function sectionsOf({ items, rooms }: Lines): Section[] {
    if (rooms.length === 0) return [{ id: 'all', label: 'Lavorazioni', items }];
    const listed = new Set(rooms.map((room) => room.room_id));
    const sections = rooms.map((room) => ({
        id: room.room_id,
        label: room.room_label,
        items: items.filter((item) => item.room_id === room.room_id),
    }));
    const others = items.filter((item) => !item.room_id || !listed.has(item.room_id));
    if (others.length > 0) sections.push({ id: 'others', label: 'Altre lavorazioni', items: others });
    return sections.filter((section) => section.items.length > 0);
}

/** What the list of the user's quotes says of this one, else what the quote itself says. */
function listItemOf(quote: Quote, listed: QuoteListItem | undefined): QuoteListItem {
    return (
        listed ?? {
            project_id: quote.project_id,
            project_name: '',
            quote_number: quote.quote_number,
            status: quote.status,
            grand_total: quote.financials?.grand_total ?? 0,
            item_count: quote.items.length,
            updated_at: quote.updated_at ?? '',
            pdf_available: false,
            chat_frozen: false,
        }
    );
}

function DraftSections({ lines }: { lines: Lines }) {
    return (
        <div className="space-y-4">
            {sectionsOf(lines).map((section) => (
                <section key={section.id} aria-label={section.label} className="space-y-2">
                    <h3 className="text-xs font-semibold text-primary-ink">{section.label}</h3>
                    <ul className="divide-y divide-line">
                        {section.items.map((item, index) => (
                            <li
                                key={`${item.sku}-${index}`}
                                className="flex items-baseline justify-between gap-3 py-2 text-sm text-ink first:pt-0 last:pb-0"
                            >
                                <span className="min-w-0">{item.description}</span>
                                <span className="shrink-0 tabular-nums text-xs text-ink-muted">
                                    {item.qty} {item.unit}
                                </span>
                            </li>
                        ))}
                    </ul>
                </section>
            ))}
        </div>
    );
}

function SendToTeamButton({ onClick }: { onClick: () => void }) {
    return (
        <button
            type="button"
            onClick={onClick}
            data-testid="submit-quote-button"
            className="flex items-center justify-center gap-2 min-h-11 w-full touch-manipulation select-none rounded-xl bg-primary text-on-primary hover:bg-primary-hover text-sm font-medium transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary"
        >
            <Send aria-hidden="true" className="w-4 h-4" />
            Invia richiesta
        </button>
    );
}

/** The next revision of the quote the client received: what they asked, without prices. */
function RevisionBox({
    revision,
    onSubmit,
}: {
    revision: RevisionInProgress;
    onSubmit: () => void;
}) {
    return (
        <section
            aria-label="Nuova versione"
            data-testid="quote-revision"
            data-revision-state={revision.state}
            className="space-y-4 p-4 rounded-xl border border-line bg-accent-subtle/60"
        >
            <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-ink">Nuova versione</h3>
                <StatusBadge tone={revision.state === 'rejected' ? 'danger' : 'warning'}>
                    {revision.state === 'with_team'
                        ? 'In lavorazione'
                        : revision.state === 'rejected'
                          ? 'Non accolta'
                          : 'Bozza'}
                </StatusBadge>
            </div>
            {revision.state === 'with_team' && (
                <p className="flex items-center gap-2 text-sm font-medium text-success-ink">
                    <CheckCircle2 aria-hidden="true" className="w-4 h-4 shrink-0" />
                    Inviata a SYD Bioedilizia, in lavorazione
                </p>
            )}
            {revision.state === 'rejected' && (
                <p className="flex items-center gap-2 text-sm text-danger-ink">
                    <XCircle aria-hidden="true" className="w-4 h-4 shrink-0" />
                    SYD Bioedilizia non ha accolto queste modifiche: scrivi in chat per prepararne altre.
                </p>
            )}
            {revision.items.length > 0 && <DraftSections lines={revision} />}
            <p className="text-xs text-ink-muted">
                Il preventivo che hai ricevuto resta valido finché SYD Bioedilizia non ti invia quello
                aggiornato.
            </p>
            {revision.state === 'draft' && <SendToTeamButton onClick={onSubmit} />}
        </section>
    );
}

function OlderRevisionsDropdown({
    chatId,
    older,
}: {
    chatId: string;
    older: QuoteHistoryItem[];
}) {
    const [downloadingRev, setDownloadingRev] = useState<number | null>(null);
    const [failedRev, setFailedRev] = useState<number | null>(null);

    const handleDownload = useCallback(
        async (revision: number) => {
            setDownloadingRev(revision);
            setFailedRev(null);
            try {
                const { pdf_url } = await quotesApi.getQuotePdfUrl(chatId, revision);
                window.open(pdf_url, '_blank', 'noopener,noreferrer');
            } catch (error) {
                logger.error('[Quotes] Revision PDF download failed', error);
                setFailedRev(revision);
            } finally {
                setDownloadingRev(null);
            }
        },
        [chatId],
    );

    if (older.length === 0) return null;

    return (
        <div className="space-y-1.5">
            <DropdownMenu>
                <DropdownMenuTrigger asChild>
                    <button
                        type="button"
                        className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-line bg-canvas px-3.5 text-sm font-medium text-ink hover:bg-surface-muted transition-colors touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary"
                    >
                        <History className="h-4 w-4 text-ink-muted" aria-hidden="true" />
                        <span className="tabular-nums">Versioni precedenti ({older.length})</span>
                        <ChevronDown className="h-4 w-4 text-ink-subtle" aria-hidden="true" />
                    </button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start" className="w-72">
                    {older.map((entry) => {
                        const isBusy = downloadingRev === entry.revision;
                        return (
                            <DropdownMenuItem
                                key={entry.revision}
                                disabled={!entry.pdf_available || isBusy}
                                onSelect={() => {
                                    if (entry.pdf_available) {
                                        void handleDownload(entry.revision);
                                    }
                                }}
                                className="flex items-center justify-between gap-3"
                            >
                                <span className="min-w-0 truncate tabular-nums">
                                    Versione {entry.revision} · {formatDate(entry.sent_at)}
                                    {entry.grand_total > 0 && ` · ${formatEuro(entry.grand_total)}`}
                                </span>
                                {entry.pdf_available && (
                                    <span className="shrink-0 text-primary-ink">
                                        {isBusy ? (
                                            <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                                        ) : (
                                            <Download className="h-4 w-4" aria-hidden="true" />
                                        )}
                                    </span>
                                )}
                            </DropdownMenuItem>
                        );
                    })}
                </DropdownMenuContent>
            </DropdownMenu>

            {failedRev !== null && (
                <p role="alert" className="text-xs text-danger-ink">
                    PDF della versione {failedRev} non disponibile al momento.
                </p>
            )}
        </div>
    );
}

/**
 * The active quote of the house, by state: none yet -> ask in chat; draft -> room lines
 * without prices + "Invia richiesta"; with team -> review status; approved/sent/rejected ->
 * QuoteCard with total & PDF + Radix dropdown for older revisions.
 */
export function HouseQuotePanel({ chatId }: { chatId: string }) {
    const { data: quote, isLoading, error } = useHouseQuote(chatId);
    const { data: quotes = [] } = useQuotes();
    const { data: history } = useQuoteHistory(chatId, Boolean(quote?.sent_at));
    const [submitOpen, setSubmitOpen] = useState(false);

    if (isLoading) {
        return (
            <div className="rounded-2xl border border-line bg-surface p-6 space-y-4" aria-busy="true">
                <Skeleton className="h-6 w-40 rounded-lg" />
                <Skeleton className="h-24 w-full rounded-xl" />
                <Skeleton className="h-11 w-full rounded-xl" />
            </div>
        );
    }

    if (error) {
        return (
            <p
                role="alert"
                className="p-4 rounded-2xl bg-danger-subtle border border-danger/20 text-sm text-danger-ink"
            >
                {describeApiError(error)}
            </p>
        );
    }

    if (!quote) {
        return (
            <div
                data-testid="quotes-empty"
                className="rounded-2xl border border-line bg-surface p-8 flex flex-col items-center gap-4 text-center"
            >
                <p className="text-sm text-ink-muted max-w-sm">
                    Ancora nessun preventivo. Racconta in chat i lavori che vuoi fare: SYD lo prepara
                    stanza per stanza.
                </p>
                <button
                    type="button"
                    onClick={() => openChat('Vorrei preparare il preventivo della mia casa.')}
                    className="inline-flex items-center gap-2 min-h-11 px-5 rounded-xl bg-primary text-on-primary text-sm font-medium hover:bg-primary-hover transition-colors touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary"
                >
                    <MessageSquare aria-hidden="true" className="w-4 h-4" />
                    Chiedilo in chat
                </button>
            </div>
        );
    }

    const isDraft = quote.status === 'draft';
    const precision = quote.estimate?.precision;
    const older = history?.sent.filter((entry) => entry.revision !== quote.version) ?? [];
    const statusMeta = getQuoteStatusMeta(quote.status);

    return (
        <div className="rounded-2xl border border-line bg-surface p-5 md:p-6 flex flex-col gap-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-baseline gap-3 min-w-0">
                    <h2 className="text-lg font-serif font-bold text-ink">Preventivo della casa</h2>
                    {quote.quote_number && (
                        <span className="text-xs font-medium text-ink-muted tabular-nums">
                            {quote.quote_number}
                        </span>
                    )}
                </div>
                <StatusBadge tone={statusMeta.tone}>{statusMeta.label}</StatusBadge>
            </div>

            {history?.in_progress && (
                <RevisionBox
                    revision={history.in_progress}
                    onSubmit={() => setSubmitOpen(true)}
                />
            )}

            {isDraft && quote.items.length === 0 && (
                <p className="text-sm text-ink-muted">Il preventivo è in preparazione in chat.</p>
            )}

            {isDraft && quote.items.length > 0 && (
                <>
                    <DraftSections lines={quote} />
                    {typeof precision === 'number' && (
                        <p
                            data-testid="quote-precision"
                            className="text-sm font-medium text-success-ink tabular-nums"
                        >
                            Stima precisa al {precision} %
                        </p>
                    )}
                    <p className="text-xs text-ink-muted">
                        I prezzi arrivano con il preventivo di SYD Bioedilizia.
                    </p>
                    <SendToTeamButton onClick={() => setSubmitOpen(true)} />
                </>
            )}

            {WITH_THE_TEAM.has(quote.status) && (
                <p
                    data-testid="quote-with-team"
                    className="flex items-center gap-2 text-sm font-medium text-success-ink"
                >
                    <CheckCircle2 aria-hidden="true" className="w-4 h-4 shrink-0" />
                    Inviato a SYD Bioedilizia, in lavorazione
                </p>
            )}

            {!isDraft && !WITH_THE_TEAM.has(quote.status) && (
                <QuoteCard
                    quote={listItemOf(
                        quote,
                        quotes.find((q) => q.project_id === chatId),
                    )}
                />
            )}

            <OlderRevisionsDropdown chatId={chatId} older={older} />

            <p className="text-xs text-ink-muted">Per modificarlo scrivi in chat.</p>

            <SubmitQuoteDialog open={submitOpen} onOpenChange={setSubmitOpen} projectId={chatId} />
        </div>
    );
}
