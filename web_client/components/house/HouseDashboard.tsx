'use client';

import { useEffect, useMemo, useRef } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useDashboardDrawers } from '@/components/dashboard/DashboardDrawerContext';
import { OverviewHouseDetailsCard } from '@/components/house/OverviewHouseDetailsCard';
import { OverviewKpiStrip } from '@/components/house/OverviewKpiStrip';
import { OverviewMediaCard } from '@/components/house/OverviewMediaCard';
import { OverviewQuoteCard } from '@/components/house/OverviewQuoteCard';
import { RoomProgressList } from '@/components/house/RoomProgressList';
import { WithHouseChat } from '@/components/house/WithHouseChat';
import { Skeleton } from '@/components/ui/skeleton';
import { useChatContext } from '@/hooks/useChatContext';
import { useHouseFiles } from '@/hooks/useHouseFiles';
import { useHouseQuote, useQuoteHistory } from '@/hooks/use-house-quote';
import { useProject } from '@/hooks/use-project';
import { openChat } from '@/lib/chat-events';
import { computeRoomReadiness } from '@/lib/house-readiness';

function OverviewSkeleton() {
    return (
        <div className="space-y-6" aria-busy="true" aria-label="Caricamento panoramica">
            <div className="grid grid-cols-2 gap-3.5 lg:grid-cols-4">
                {Array.from({ length: 4 }).map((_, i) => (
                    <Skeleton key={i} className="h-24 w-full rounded-2xl" />
                ))}
            </div>
            <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
                <div className="space-y-5 lg:col-span-7">
                    <Skeleton className="h-72 w-full rounded-2xl" />
                    <Skeleton className="h-56 w-full rounded-2xl" />
                </div>
                <div className="space-y-5 lg:col-span-5">
                    <Skeleton className="h-72 w-full rounded-2xl" />
                    <Skeleton className="h-44 w-full rounded-2xl" />
                </div>
            </div>
        </div>
    );
}

function HouseOverviewContent({ chatId }: { chatId: string }) {
    const { rooms } = useChatContext();
    const { assets, loaded: filesLoaded } = useHouseFiles(chatId);
    const { data: quote, isLoading: quoteLoading } = useHouseQuote(chatId);
    const { data: history } = useQuoteHistory(chatId, Boolean(quote?.sent_at));
    const { data: project, isLoading: projectLoading, isFetching: projectFetching } = useProject(chatId);

    const readinessList = useMemo(
        () => computeRoomReadiness(rooms, assets, quote),
        [rooms, assets, quote],
    );

    if (!filesLoaded && quoteLoading && projectLoading) {
        return <OverviewSkeleton />;
    }

    return (
        <div className="space-y-6">
            <OverviewKpiStrip
                precision={quote?.estimate?.precision}
                readinessList={readinessList}
                assets={assets}
                quote={quote}
            />

            <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
                <div className="space-y-5 lg:col-span-7">
                    <RoomProgressList
                        precision={quote?.estimate?.precision}
                        readinessList={readinessList}
                    />
                    <OverviewMediaCard assets={assets} rooms={rooms} />
                </div>

                <div className="space-y-5 lg:col-span-5">
                    <OverviewQuoteCard
                        chatId={chatId}
                        quote={quote}
                        history={history}
                        isLoading={quoteLoading}
                    />
                    <OverviewHouseDetailsCard
                        details={project?.construction_details}
                        isLoading={projectLoading || (projectFetching && !project)}
                    />
                </div>
            </div>
        </div>
    );
}

/**
 * Single-page client area Overview (`/dashboard`), preserving legacy `?view=` deep links:
 * - `?view=chat` -> opens floating SYD chat once per entry
 * - `?view=media` -> redirects to `/dashboard/gallery`
 * - `?view=quote` -> redirects to `/dashboard/quotes`
 * - `?view=house` -> opens `HouseDetailsDrawer`
 */
export function HouseDashboard() {
    const router = useRouter();
    const view = useSearchParams().get('view');
    const { openHouseDetails } = useDashboardDrawers();
    const handledViewRef = useRef<string | null>(null);

    useEffect(() => {
        if (!view) {
            handledViewRef.current = null;
            return;
        }
        if (handledViewRef.current === view) return;
        handledViewRef.current = view;

        if (view === 'media') {
            router.replace('/dashboard/gallery');
            return;
        }
        if (view === 'quote') {
            router.replace('/dashboard/quotes');
            return;
        }
        if (view === 'house') {
            openHouseDetails();
            return;
        }
        if (view === 'chat') {
            let cancelled = false;
            queueMicrotask(() => {
                if (!cancelled) openChat();
            });
            return () => {
                cancelled = true;
                handledViewRef.current = null;
            };
        }
    }, [view, router, openHouseDetails]);

    return (
        <div className="mx-auto w-full max-w-7xl space-y-6 px-4 py-6 md:px-8">
            <div>
                <h1 className="font-serif text-2xl font-bold text-ink md:text-3xl">Panoramica</h1>
                <p className="mt-1 text-sm text-ink-muted">
                    Stato della tua casa, completezza delle stanze, media e preventivo attivo.
                </p>
            </div>

            <WithHouseChat>{(chatId) => <HouseOverviewContent chatId={chatId} />}</WithHouseChat>
        </div>
    );
}
