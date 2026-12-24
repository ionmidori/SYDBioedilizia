'use client';

import { useMemo, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { ArrowRight, ChevronDown, Film, FileText, Upload } from 'lucide-react';
import { useDashboardDrawers } from '@/components/dashboard/DashboardDrawerContext';
import { MediaDistributionBar } from '@/components/house/MediaDistributionBar';
import { AiImageLabel } from '@/components/ui/ai-image-label';
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuRadioGroup,
    DropdownMenuRadioItem,
    DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { StatusBadge } from '@/components/ui/status-badge';
import type { RoomChip } from '@/hooks/useProjectRooms';
import {
    MEDIA_CATEGORY_META,
    computeMediaDistribution,
    type MediaCategoryType,
} from '@/lib/house-readiness';
import type { MediaAsset } from '@/lib/media-utils';

export interface OverviewMediaCardProps {
    assets: readonly MediaAsset[];
    rooms: readonly RoomChip[];
}

export function OverviewMediaCard({ assets, rooms }: OverviewMediaCardProps) {
    const router = useRouter();
    const { openUpload } = useDashboardDrawers();
    const [selectedRoom, setSelectedRoom] = useState<string>('all');

    const filteredAssets = useMemo(() => {
        if (selectedRoom === 'all') return assets;
        return assets.filter((a) => a.metadata?.roomId === selectedRoom);
    }, [assets, selectedRoom]);

    const slices = useMemo(() => computeMediaDistribution(filteredAssets), [filteredAssets]);
    const recent = filteredAssets.slice(0, 3);
    const activeRoomLabel =
        selectedRoom === 'all'
            ? 'Tutte le stanze'
            : rooms.find((r) => r.room_id === selectedRoom)?.label ?? 'Tutte le stanze';

    const roomLabelMap = useMemo(
        () => new Map(rooms.map((r) => [r.room_id, r.label])),
        [rooms],
    );

    const handleSelectCategory = (type: MediaCategoryType) => {
        const params = new URLSearchParams({ type });
        if (selectedRoom !== 'all') params.set('room', selectedRoom);
        router.push(`/dashboard/gallery?${params.toString()}`);
    };

    return (
        <section
            aria-labelledby="heading-media-casa"
            className="space-y-4 rounded-2xl border border-line bg-surface p-5"
        >
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2.5">
                    <h2 id="heading-media-casa" className="font-serif text-lg font-bold text-ink">
                        Media della casa
                    </h2>
                    <StatusBadge tone="info" className="tabular-nums">
                        {assets.length} file
                    </StatusBadge>
                </div>

                <div className="flex items-center gap-2">
                    {rooms.length > 0 && (
                        <DropdownMenu>
                            <DropdownMenuTrigger asChild>
                                <button
                                    type="button"
                                    className="inline-flex min-h-10 cursor-pointer select-none items-center gap-1.5 rounded-xl border border-line bg-canvas px-3 text-xs font-semibold text-ink transition-colors hover:bg-surface-muted touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                                >
                                    {activeRoomLabel}
                                    <ChevronDown aria-hidden="true" className="size-3.5 text-ink-muted" />
                                </button>
                            </DropdownMenuTrigger>
                            <DropdownMenuContent align="end">
                                <DropdownMenuRadioGroup value={selectedRoom} onValueChange={setSelectedRoom}>
                                    <DropdownMenuRadioItem value="all">Tutte le stanze</DropdownMenuRadioItem>
                                    {rooms.map((room) => (
                                        <DropdownMenuRadioItem key={room.room_id} value={room.room_id}>
                                            {room.label}
                                        </DropdownMenuRadioItem>
                                    ))}
                                </DropdownMenuRadioGroup>
                            </DropdownMenuContent>
                        </DropdownMenu>
                    )}

                    <Link
                        href="/dashboard/gallery"
                        className="inline-flex min-h-10 select-none items-center gap-1 rounded-xl px-2.5 text-xs font-semibold text-primary-ink transition-colors hover:bg-primary-subtle focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                    >
                        Apri Galleria
                        <ArrowRight aria-hidden="true" className="size-3.5" />
                    </Link>
                </div>
            </div>

            <MediaDistributionBar slices={slices} onSelectType={handleSelectCategory} />

            {recent.length === 0 ? (
                <div className="flex flex-col items-center gap-3 rounded-xl bg-canvas px-4 py-7 text-center">
                    <p className="text-sm text-ink-muted">
                        Carica foto o planimetrie delle tue stanze per ottenere stime e render più precisi.
                    </p>
                    <button
                        type="button"
                        onClick={() => openUpload(selectedRoom === 'all' ? null : selectedRoom)}
                        className="inline-flex min-h-11 cursor-pointer select-none items-center gap-2 rounded-xl border border-line bg-surface px-4 text-sm font-semibold text-ink transition-colors hover:bg-surface-muted touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                    >
                        <Upload aria-hidden="true" className="size-4 text-primary-ink" />
                        Carica foto o planimetria
                    </button>
                </div>
            ) : (
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                    {recent.map((asset, index) => {
                        const meta = MEDIA_CATEGORY_META[asset.type];
                        const roomName = asset.metadata?.roomId
                            ? roomLabelMap.get(asset.metadata.roomId)
                            : undefined;
                        return (
                            <Link
                                key={asset.id}
                                href={
                                    asset.metadata?.roomId
                                        ? `/dashboard/gallery?room=${encodeURIComponent(asset.metadata.roomId)}`
                                        : '/dashboard/gallery'
                                }
                                className={
                                    index === 2
                                        ? 'group hidden flex-col overflow-hidden rounded-xl border border-line bg-canvas transition-colors hover:border-accent sm:flex'
                                        : 'group flex flex-col overflow-hidden rounded-xl border border-line bg-canvas transition-colors hover:border-accent'
                                }
                            >
                                <div className="relative aspect-[16/10] w-full overflow-hidden bg-surface-muted">
                                    {asset.type === 'image' || asset.type === 'render' ? (
                                        // eslint-disable-next-line @next/next/no-img-element
                                        <img
                                            src={asset.thumbnail ?? asset.url}
                                            alt={asset.title ?? meta.label}
                                            className="size-full object-cover transition-transform duration-200 group-hover:scale-[1.03] motion-reduce:transition-none"
                                        />
                                    ) : (
                                        <div className="flex size-full items-center justify-center text-ink-muted">
                                            {asset.type === 'video' ? (
                                                <Film aria-hidden="true" className="size-6" />
                                            ) : (
                                                <FileText aria-hidden="true" className="size-6" />
                                            )}
                                        </div>
                                    )}
                                    <span className="absolute left-2 top-2 rounded-md bg-surface/90 px-2 py-0.5 text-[11px] font-semibold text-ink">
                                        {meta.label}
                                    </span>
                                    {asset.type === 'render' && <AiImageLabel className="absolute bottom-1.5 left-1.5 max-w-[calc(100%-0.75rem)]" />}
                                </div>
                                <div className="px-2.5 py-2">
                                    <p className="truncate text-xs font-semibold text-ink">
                                        {asset.title ?? meta.label}
                                    </p>
                                    {roomName && (
                                        <p className="truncate text-[11px] text-ink-muted">{roomName}</p>
                                    )}
                                </div>
                            </Link>
                        );
                    })}
                </div>
            )}
        </section>
    );
}
