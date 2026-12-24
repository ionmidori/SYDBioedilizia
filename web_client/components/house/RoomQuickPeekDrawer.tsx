'use client';

import Link from 'next/link';
import { ArrowRight, HelpCircle, Images, MessageSquare } from 'lucide-react';
import { useDashboardDrawers } from '@/components/dashboard/DashboardDrawerContext';
import { AiImageLabel } from '@/components/ui/ai-image-label';
import { ResponsiveDrawer } from '@/components/ui/responsive-drawer';
import { Skeleton } from '@/components/ui/skeleton';
import { StatusBadge } from '@/components/ui/status-badge';
import { useChatContext } from '@/hooks/useChatContext';
import { useHouseFiles } from '@/hooks/useHouseFiles';
import { useHouseQuote } from '@/hooks/use-house-quote';
import { useRoomSheet } from '@/hooks/use-room-sheet';
import { openChat } from '@/lib/chat-events';
import { computeRoomReadiness } from '@/lib/house-readiness';
import type { RoomType } from '@/types/room';

const ROOM_TYPE_LABELS: Record<RoomType, string> = {
    cucina: 'Cucina',
    soggiorno: 'Soggiorno',
    camera: 'Camera',
    bagno: 'Bagno',
    corridoio: 'Corridoio',
    altro: 'Altro ambiente',
};

/**
 * Lightweight read-only room inspection drawer (`vaul` on mobile, modal dialog on desktop).
 * Strictly separate from the chat's `?scheda=` RoomSheet. Never displays draft euro prices.
 */
export function RoomQuickPeekDrawer({ chatId }: { chatId: string }) {
    const { activeRoomId, closeAll } = useDashboardDrawers();
    const { rooms } = useChatContext();
    const { assets } = useHouseFiles(chatId);
    const { data: quote } = useHouseQuote(chatId);
    const { data: sheet, isLoading: sheetLoading } = useRoomSheet(
        activeRoomId ? chatId : null,
        activeRoomId,
    );

    const open = activeRoomId !== null;
    const cachedRoom = rooms.find((r) => r.room_id === activeRoomId);
    const readiness = cachedRoom
        ? computeRoomReadiness([cachedRoom], assets, quote)[0]
        : undefined;

    const title = sheet?.room.label ?? cachedRoom?.label ?? 'Stanza';
    const roomType = sheet?.room.room_type ?? cachedRoom?.room_type ?? 'altro';
    const floorMq =
        sheet?.room.brief.floor_mq ??
        readiness?.floor_mq ??
        null;

    const works =
        sheet?.works ??
        (quote?.items
            .filter((item) => item.room_id === activeRoomId)
            .map((item) => ({
                description: item.description,
                qty: item.qty,
                unit: item.unit,
            })) ?? []);

    const openQuestions = sheet?.room.brief.open_questions ?? cachedRoom?.open_questions ?? [];
    const roomAssets = assets
        .filter((asset) => asset.metadata?.roomId === activeRoomId)
        .slice(0, 4);

    const handleAskInChat = () => {
        openChat(`Vorrei aggiornare i dettagli della stanza ${title}.`);
        closeAll();
    };

    const metaDescription = [
        ROOM_TYPE_LABELS[roomType],
        floorMq !== null ? `${floorMq} m²` : null,
    ]
        .filter(Boolean)
        .join(' · ');

    return (
        <ResponsiveDrawer
            open={open}
            onOpenChange={(nextOpen) => {
                if (!nextOpen) closeAll();
            }}
            title={title}
            description={metaDescription}
            className="max-h-[88dvh] overflow-hidden sm:max-w-lg"
        >
            <div className="max-h-[62dvh] space-y-5 overflow-y-auto overscroll-contain pr-1 pb-[calc(1rem+env(safe-area-inset-bottom))]">
                {readiness && (
                    <div className="flex items-center justify-between gap-3 rounded-xl bg-surface-muted/60 px-3.5 py-2.5">
                        <span className="text-xs font-medium text-ink-muted">Completezza stanza</span>
                        <StatusBadge
                            tone={
                                readiness.readinessPercent === 100
                                    ? 'success'
                                    : readiness.readinessPercent >= 50
                                      ? 'info'
                                      : 'warning'
                            }
                            className="tabular-nums"
                        >
                            {readiness.readinessPercent}%
                        </StatusBadge>
                    </div>
                )}

                {sheet?.room.summary && (
                    <p className="text-sm leading-relaxed text-ink-muted">{sheet.room.summary}</p>
                )}

                <section aria-label="Lavorazioni previste" className="space-y-2">
                    <h3 className="text-xs font-semibold text-ink-muted">
                        Lavorazioni previste ({works.length})
                    </h3>
                    {sheetLoading && works.length === 0 ? (
                        <div className="space-y-2">
                            <Skeleton className="h-9 w-full rounded-xl" />
                            <Skeleton className="h-9 w-4/5 rounded-xl" />
                        </div>
                    ) : works.length === 0 ? (
                        <p className="text-sm text-ink-muted">
                            Nessuna lavorazione ancora inserita per questa stanza.
                        </p>
                    ) : (
                        <ul className="divide-y divide-line rounded-xl border border-line bg-surface px-3.5">
                            {works.map((work, idx) => (
                                <li
                                    key={`${work.description}-${idx}`}
                                    className="flex items-baseline justify-between gap-3 py-2.5 text-sm text-ink"
                                >
                                    <span className="min-w-0">{work.description}</span>
                                    <span className="shrink-0 text-xs text-ink-muted tabular-nums">
                                        {work.qty} {work.unit}
                                    </span>
                                </li>
                            ))}
                        </ul>
                    )}
                </section>

                {openQuestions.length > 0 && (
                    <section aria-label="Domande aperte" className="space-y-2">
                        <h3 className="flex items-center gap-1.5 text-xs font-semibold text-warning-ink">
                            <HelpCircle aria-hidden="true" className="size-3.5" />
                            Da chiarire ({openQuestions.length})
                        </h3>
                        <ul className="space-y-1.5 rounded-xl border border-warning/25 bg-warning-subtle px-3.5 py-2.5 text-xs text-warning-ink">
                            {openQuestions.map((question, idx) => (
                                <li key={`${question}-${idx}`}>{question}</li>
                            ))}
                        </ul>
                    </section>
                )}

                {roomAssets.length > 0 && (
                    <section aria-label="Media della stanza" className="space-y-2">
                        <h3 className="text-xs font-semibold text-ink-muted">
                            Media recenti ({roomAssets.length})
                        </h3>
                        <div className="grid grid-cols-2 gap-2.5">
                            {roomAssets.map((asset) => (
                                <div
                                    key={asset.id}
                                    data-testid="room-quick-peek-media"
                                    className="relative aspect-[16/10] overflow-hidden rounded-xl border border-line bg-surface-muted"
                                >
                                    {asset.thumbnail || asset.type === 'image' || asset.type === 'render' ? (
                                        // eslint-disable-next-line @next/next/no-img-element
                                        <img
                                            src={asset.thumbnail ?? asset.url}
                                            alt={asset.title ?? title}
                                            className="size-full object-cover"
                                        />
                                    ) : (
                                        <div className="flex size-full items-center justify-center text-xs text-ink-muted">
                                            {asset.title ?? 'File'}
                                        </div>
                                    )}
                                    {asset.type === 'render' && <AiImageLabel className="absolute bottom-1.5 left-1.5 max-w-[calc(100%-0.75rem)]" />}
                                </div>
                            ))}
                        </div>
                    </section>
                )}

                <div className="flex flex-col gap-2.5 pt-2 sm:flex-row">
                    {activeRoomId && (
                        <Link
                            href={`/dashboard/gallery?room=${encodeURIComponent(activeRoomId)}`}
                            onClick={closeAll}
                            data-vaul-no-drag=""
                            className="inline-flex min-h-11 flex-1 select-none items-center justify-center gap-2 rounded-xl border border-line bg-surface px-4 text-sm font-semibold text-ink transition-colors hover:bg-surface-muted touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                        >
                            <Images aria-hidden="true" className="size-4 text-primary-ink" />
                            Vedi media della stanza
                            <ArrowRight aria-hidden="true" className="size-4" />
                        </Link>
                    )}
                    <button
                        type="button"
                        onClick={handleAskInChat}
                        data-vaul-no-drag=""
                        className="inline-flex min-h-11 flex-1 cursor-pointer select-none items-center justify-center gap-2 rounded-xl bg-primary px-4 text-sm font-semibold text-on-primary transition-colors hover:bg-primary-hover active:scale-[0.98] touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                    >
                        <MessageSquare aria-hidden="true" className="size-4" />
                        Chiedi modifiche in chat
                    </button>
                </div>
            </div>
        </ResponsiveDrawer>
    );
}
