'use client';

import { useCallback, useId, useMemo, useState } from 'react';
import { Download, Images, Loader2, MessageSquare } from 'lucide-react';
import { OptimizedGalleryViewer } from '@/components/gallery/OptimizedGalleryViewer';
import { HouseQuotePanel } from '@/components/house/HouseQuotePanel';
import { WithHouseChat } from '@/components/house/WithHouseChat';
import { Skeleton } from '@/components/ui/skeleton';
import { StatusBadge } from '@/components/ui/status-badge';
import { useChatContext } from '@/hooks/useChatContext';
import { useQuotes } from '@/hooks/use-quotes';
import { useHouseFiles } from '@/hooks/useHouseFiles';
import { describeApiError } from '@/lib/api-client';
import { openChat } from '@/lib/chat-events';
import { getQuoteStatusMeta } from '@/lib/house-readiness';
import { logger } from '@/lib/logger';
import { quotesApi } from '@/lib/quotes-api';
import type { QuoteListItem } from '@/types/quote';

const SECONDARY_BUTTON =
    'inline-flex min-h-11 items-center gap-2 rounded-xl border border-line bg-surface px-3.5 text-sm font-medium text-ink hover:bg-surface-muted transition-colors disabled:opacity-50 touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary';

export function formatDate(iso: string): string {
    if (!iso) return '';
    const date = new Date(iso);
    if (isNaN(date.getTime())) return '';
    return date.toLocaleDateString('it-IT', { day: '2-digit', month: 'short', year: 'numeric' });
}

export function formatEuro(value: number): string {
    return value.toLocaleString('it-IT', { style: 'currency', currency: 'EUR' });
}

/** Opens the chat of a quote again: it can be changed there, and its chat goes on. */
function OpenChatButton({ projectId }: { projectId: string }) {
    const { openUserChat, isSwitchingChat, isLoading } = useChatContext();
    const [openError, setOpenError] = useState<string | null>(null);

    const handleOpen = async () => {
        setOpenError(null);
        try {
            await openUserChat(projectId);
            openChat();
        } catch (error) {
            setOpenError(describeApiError(error));
        }
    };

    return (
        <>
            <button
                type="button"
                onClick={() => void handleOpen()}
                disabled={isSwitchingChat || isLoading}
                className={SECONDARY_BUTTON}
            >
                <MessageSquare className="w-4 h-4" aria-hidden="true" />
                Apri chat
            </button>
            {openError && <p role="alert" className="w-full text-xs text-danger-ink">{openError}</p>}
        </>
    );
}

/** The photos and renders of the chat of an earlier quote, to look at only. */
function PastPhotos({ projectId }: { projectId: string }) {
    const { assets, loaded, error } = useHouseFiles(projectId);
    if (!loaded) return <Skeleton className="h-24 w-full rounded-xl" />;
    if (error) return <p role="alert" className="text-xs text-danger-ink">{error}</p>;
    const visual = assets.filter((asset) => asset.type === 'image' || asset.type === 'render');
    if (visual.length === 0) return <p className="text-xs text-ink-muted">Nessuna foto in questa chat.</p>;
    return <OptimizedGalleryViewer images={visual} title="" enableVirtualization={false} />;
}

/** A quote request with its review status; the total and the PDF once approved. A quote of a chat
 *  in pause also opens its chat again and shows its photos. */
export function QuoteCard({ quote }: { quote: QuoteListItem }) {
    const [downloading, setDownloading] = useState(false);
    const [downloadError, setDownloadError] = useState<string | null>(null);
    const [photosOpen, setPhotosOpen] = useState(false);
    const photosId = useId();

    const isApproved = quote.status === 'approved' || quote.status === 'sent';

    const handleDownload = useCallback(async () => {
        setDownloading(true);
        setDownloadError(null);
        try {
            const { pdf_url } = await quotesApi.getQuotePdfUrl(quote.project_id);
            window.open(pdf_url, '_blank', 'noopener,noreferrer');
        } catch (error) {
            logger.error('[Quotes] PDF download failed', error);
            setDownloadError('PDF non disponibile al momento. Riprova tra poco.');
        } finally {
            setDownloading(false);
        }
    }, [quote.project_id]);

    if (quote.status === 'draft' && !quote.chat_frozen) return null;

    const statusMeta = getQuoteStatusMeta(quote.status);

    return (
        <div
            data-testid="quote-card"
            data-project-id={quote.project_id}
            data-quote-status={quote.status}
            className="p-5 rounded-2xl bg-canvas border border-line space-y-4"
        >
            <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                    <h3 className="font-semibold text-ink truncate">Preventivo</h3>
                    {quote.quote_number && (
                        <p
                            data-testid="quote-number"
                            className="text-xs font-medium tracking-wide text-primary-ink mt-0.5 tabular-nums"
                        >
                            {quote.quote_number}
                        </p>
                    )}
                    <p className="text-xs text-ink-muted mt-1 tabular-nums">
                        {quote.item_count} lavorazioni
                        {quote.updated_at && <> · aggiornato {formatDate(quote.updated_at)}</>}
                    </p>
                </div>
                <StatusBadge data-testid="quote-status" tone={statusMeta.tone} className="shrink-0">
                    {statusMeta.label}
                </StatusBadge>
            </div>

            {isApproved ? (
                <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                    <p className="text-lg font-bold text-ink tabular-nums">
                        {quote.grand_total > 0 ? formatEuro(quote.grand_total) : ''}
                        {quote.grand_total > 0 && (
                            <span className="text-xs font-normal text-ink-muted ml-1.5">
                                IVA inclusa
                            </span>
                        )}
                    </p>
                    {quote.pdf_available && (
                        <button
                            type="button"
                            onClick={handleDownload}
                            disabled={downloading}
                            data-testid="quote-download-pdf"
                            className="inline-flex min-h-11 items-center gap-2 px-4 rounded-xl bg-primary text-on-primary hover:bg-primary-hover text-sm font-medium transition-colors disabled:opacity-50 touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary"
                        >
                            {downloading ? (
                                <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />
                            ) : (
                                <Download className="w-4 h-4" aria-hidden="true" />
                            )}
                            Scarica PDF
                        </button>
                    )}
                </div>
            ) : (
                <p className="text-xs text-ink-muted">
                    {quote.status === 'draft'
                        ? 'Bozza non ancora inviata: apri la chat per continuare o inviarla.'
                        : quote.status === 'rejected'
                        ? 'SYD Bioedilizia ti contatterà per un preventivo personalizzato.'
                        : 'SYD Bioedilizia sta preparando il preventivo: lo riceverai via email e lo troverai qui appena pronto.'}
                </p>
            )}

            {quote.chat_frozen && (
                <div className="space-y-3 border-t border-line pt-3">
                    <div className="flex flex-wrap items-center gap-2">
                        <OpenChatButton projectId={quote.project_id} />
                        <button
                            type="button"
                            onClick={() => setPhotosOpen((shown) => !shown)}
                            aria-expanded={photosOpen}
                            aria-controls={photosId}
                            className={SECONDARY_BUTTON}
                        >
                            <Images className="w-4 h-4" aria-hidden="true" />
                            {photosOpen ? 'Nascondi foto' : 'Vedi foto e render'}
                        </button>
                    </div>
                    <div id={photosId}>{photosOpen && <PastPhotos projectId={quote.project_id} />}</div>
                </div>
            )}

            {downloadError && (
                <p data-testid="quote-download-error" className="text-xs text-danger-ink">
                    {downloadError}
                </p>
            )}
        </div>
    );
}

/**
 * Unified `/dashboard/quotes` page: renders the active house quote (`HouseQuotePanel`)
 * as the primary section, plus deduplicated `Altre richieste` below (`project_id !== chatId`):
 * the quotes of the chats in pause, drafts included.
 */
export function QuoteListClient() {
    const { userChatId } = useChatContext();
    const { data: quotes = [], isError } = useQuotes();

    const otherQuotes = useMemo(
        () =>
            quotes.filter(
                (q) =>
                    (q.status !== 'draft' || q.chat_frozen) && (userChatId === null || q.project_id !== userChatId),
            ),
        [quotes, userChatId],
    );

    return (
        <div
            data-testid="quotes-page"
            className="w-full max-w-5xl mx-auto px-4 md:px-8 py-6 space-y-8"
        >
            <div className="space-y-1.5">
                <h1 className="text-2xl md:text-3xl font-serif font-bold text-ink">Preventivi</h1>
                <p className="text-sm text-ink-muted">
                    Il preventivo attivo della tua casa, le versioni e i documenti di
                    SYD Bioedilizia.
                </p>
            </div>

            {isError && (
                <p role="alert" className="text-sm text-danger-ink">
                    Errore nel caricamento dei preventivi. Riprova tra poco.
                </p>
            )}

            <WithHouseChat>{(chatId) => <HouseQuotePanel chatId={chatId} />}</WithHouseChat>

            {otherQuotes.length > 0 && (
                <section aria-label="Altre richieste" className="space-y-4">
                    <h2 className="text-lg font-serif font-bold text-ink">Altre richieste</h2>
                    <div className="grid gap-4 md:grid-cols-2">
                        {otherQuotes.map((quote) => (
                            <QuoteCard key={quote.project_id} quote={quote} />
                        ))}
                    </div>
                </section>
            )}
        </div>
    );
}
