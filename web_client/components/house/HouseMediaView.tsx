'use client';

import { useCallback, useMemo, useState } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { AlertCircle, ChevronDown, Upload, X } from 'lucide-react';
import { AssetGallery } from '@/components/dashboard/AssetGallery';
import { FileUploader } from '@/components/dashboard/FileUploader';
import { MediaDistributionBar } from '@/components/house/MediaDistributionBar';
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuRadioGroup,
    DropdownMenuRadioItem,
    DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { ResponsiveDrawer } from '@/components/ui/responsive-drawer';
import { Skeleton } from '@/components/ui/skeleton';
import { useChatContext } from '@/hooks/useChatContext';
import { useHouseFiles } from '@/hooks/useHouseFiles';
import {
    MEDIA_CATEGORY_META,
    MEDIA_CATEGORY_ORDER,
    computeMediaDistribution,
    type MediaCategoryType,
} from '@/lib/house-readiness';
import type { MediaAsset } from '@/lib/media-utils';

const ALL = 'all';
const UNFILED = 'unfiled';

interface HouseMediaViewProps {
    chatId: string;
}

function isValidMediaType(value: string | null): value is MediaCategoryType {
    return value !== null && Object.hasOwn(MEDIA_CATEGORY_META, value);
}

function GallerySkeleton() {
    return (
        <div className="space-y-4" aria-busy="true" aria-label="Caricamento galleria">
            <Skeleton className="h-28 w-full rounded-2xl" />
            <div className="grid grid-cols-2 gap-4 md:grid-cols-3 lg:grid-cols-4">
                {Array.from({ length: 8 }).map((_, i) => (
                    <Skeleton key={i} className="aspect-square w-full rounded-2xl" />
                ))}
            </div>
        </div>
    );
}

/**
 * The media of the house: every photo, video, render and document of the user's chat,
 * with URL-synced Radix dropdown filters (`?room=` and `?type=`) and `MediaDistributionBar`.
 */
export function HouseMediaView({ chatId }: HouseMediaViewProps) {
    const router = useRouter();
    const pathname = usePathname();
    const searchParams = useSearchParams();
    const { assets, loaded, error } = useHouseFiles(chatId);
    const { rooms, activeRoomId } = useChatContext();
    const [uploading, setUploading] = useState(false);

    const knownRoomIds = useMemo(() => new Set(rooms.map((r) => r.room_id)), [rooms]);

    // A file belonging to a deleted/unknown room counts as unfiled.
    const roomOf = useCallback(
        (a: MediaAsset) => {
            const roomId = a.metadata?.roomId ?? null;
            return roomId !== null && knownRoomIds.has(roomId) ? roomId : null;
        },
        [knownRoomIds],
    );

    const unfiledCount = useMemo(
        () => assets.filter((a) => roomOf(a) === null).length,
        [assets, roomOf],
    );

    const rawRoom = searchParams.get('room');
    const rawType = searchParams.get('type');

    // Validate URL params against live rooms and known media categories; fall back safely to 'all'.
    const roomFilter = useMemo(() => {
        if (!rawRoom) return ALL;
        if (rawRoom === UNFILED && unfiledCount > 0) return UNFILED;
        if (knownRoomIds.has(rawRoom)) return rawRoom;
        return ALL;
    }, [rawRoom, unfiledCount, knownRoomIds]);

    const typeFilter: typeof ALL | MediaCategoryType = isValidMediaType(rawType) ? rawType : ALL;

    const updateFilters = useCallback(
        (nextRoom: string, nextType: string) => {
            const params = new URLSearchParams();
            if (nextRoom !== ALL) params.set('room', nextRoom);
            if (nextType !== ALL) params.set('type', nextType);
            const query = params.toString();
            router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
        },
        [pathname, router],
    );

    const inRoom = useMemo(() => {
        if (roomFilter === ALL) return assets;
        if (roomFilter === UNFILED) return assets.filter((a) => roomOf(a) === null);
        return assets.filter((a) => roomOf(a) === roomFilter);
    }, [assets, roomFilter, roomOf]);

    const shown = useMemo(
        () => (typeFilter === ALL ? inRoom : inRoom.filter((a) => a.type === typeFilter)),
        [inRoom, typeFilter],
    );

    const mediaSlices = useMemo(() => computeMediaDistribution(inRoom), [inRoom]);

    const activeRoomLabel = useMemo(() => {
        if (roomFilter === ALL) return 'Tutte';
        if (roomFilter === UNFILED) return 'Senza stanza';
        return rooms.find((r) => r.room_id === roomFilter)?.label ?? 'Tutte';
    }, [roomFilter, rooms]);

    const activeTypeLabel = typeFilter === ALL ? 'Tutti' : MEDIA_CATEGORY_META[typeFilter].label;
    const hasActiveFilters = roomFilter !== ALL || typeFilter !== ALL;

    // Filed in the room on screen; from "Senza stanza" in none; else in the chat's active room.
    const uploadRoom =
        roomFilter === UNFILED ? null : roomFilter !== ALL ? roomFilter : activeRoomId;

    if (!loaded) {
        return <GallerySkeleton />;
    }

    return (
        <div className="flex flex-col w-full gap-5">
            {/* Compact filter toolbar + MediaDistributionBar */}
            <div className="rounded-2xl border border-line bg-surface p-4 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex flex-wrap items-center gap-2">
                        {/* Stanza Radix Dropdown */}
                        <DropdownMenu>
                            <DropdownMenuTrigger asChild>
                                <button
                                    type="button"
                                    className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-line bg-canvas px-3.5 text-sm font-medium text-ink hover:bg-surface-muted transition-colors touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary"
                                >
                                    <span className="text-ink-muted">Stanza:</span>
                                    <span>{activeRoomLabel}</span>
                                    <ChevronDown className="h-4 w-4 text-ink-subtle" aria-hidden="true" />
                                </button>
                            </DropdownMenuTrigger>
                            <DropdownMenuContent align="start" className="w-56">
                                <DropdownMenuRadioGroup
                                    value={roomFilter}
                                    onValueChange={(value) => updateFilters(value, typeFilter)}
                                >
                                    <DropdownMenuRadioItem value={ALL}>
                                        <span className="flex-1">Tutte le stanze</span>
                                        <span className="text-xs text-ink-muted tabular-nums">
                                            {assets.length}
                                        </span>
                                    </DropdownMenuRadioItem>
                                    {rooms.map((room) => {
                                        const count = assets.filter((a) => roomOf(a) === room.room_id).length;
                                        return (
                                            <DropdownMenuRadioItem key={room.room_id} value={room.room_id}>
                                                <span className="flex-1 truncate">{room.label}</span>
                                                <span className="text-xs text-ink-muted tabular-nums">{count}</span>
                                            </DropdownMenuRadioItem>
                                        );
                                    })}
                                    {unfiledCount > 0 && (
                                        <DropdownMenuRadioItem value={UNFILED}>
                                            <span className="flex-1">Senza stanza</span>
                                            <span className="text-xs text-ink-muted tabular-nums">
                                                {unfiledCount}
                                            </span>
                                        </DropdownMenuRadioItem>
                                    )}
                                </DropdownMenuRadioGroup>
                            </DropdownMenuContent>
                        </DropdownMenu>

                        {/* Tipo Radix Dropdown */}
                        <DropdownMenu>
                            <DropdownMenuTrigger asChild>
                                <button
                                    type="button"
                                    className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-line bg-canvas px-3.5 text-sm font-medium text-ink hover:bg-surface-muted transition-colors touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary"
                                >
                                    <span className="text-ink-muted">Tipo:</span>
                                    <span>{activeTypeLabel}</span>
                                    <ChevronDown className="h-4 w-4 text-ink-subtle" aria-hidden="true" />
                                </button>
                            </DropdownMenuTrigger>
                            <DropdownMenuContent align="start" className="w-52">
                                <DropdownMenuRadioGroup
                                    value={typeFilter}
                                    onValueChange={(value) => updateFilters(roomFilter, value)}
                                >
                                    <DropdownMenuRadioItem value={ALL}>
                                        <span className="flex-1">Tutti</span>
                                        <span className="text-xs text-ink-muted tabular-nums">
                                            {inRoom.length}
                                        </span>
                                    </DropdownMenuRadioItem>
                                    {MEDIA_CATEGORY_ORDER.map((typeKey) => {
                                        const meta = MEDIA_CATEGORY_META[typeKey];
                                        const count = inRoom.filter((a) => a.type === typeKey).length;
                                        return (
                                            <DropdownMenuRadioItem key={typeKey} value={typeKey}>
                                                <span className="flex-1">{meta.label}</span>
                                                <span className="text-xs text-ink-muted tabular-nums">{count}</span>
                                            </DropdownMenuRadioItem>
                                        );
                                    })}
                                </DropdownMenuRadioGroup>
                            </DropdownMenuContent>
                        </DropdownMenu>
                    </div>

                    <button
                        type="button"
                        onClick={() => setUploading(true)}
                        aria-label="Carica file"
                        className="inline-flex min-h-11 items-center gap-2 rounded-xl bg-primary px-4 text-sm font-medium text-on-primary hover:bg-primary-hover transition-colors touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary"
                    >
                        <Upload aria-hidden="true" className="h-4 w-4" />
                        <span>Carica</span>
                    </button>
                </div>

                {/* Proportional Media Distribution Bar */}
                {mediaSlices.length > 0 && (
                    <MediaDistributionBar
                        slices={mediaSlices}
                        activeType={typeFilter}
                        onSelectType={(selected) =>
                            updateFilters(roomFilter, typeFilter === selected ? ALL : selected)
                        }
                    />
                )}

                {/* Active removable filter chips */}
                {hasActiveFilters && (
                    <div className="flex flex-wrap items-center gap-2 pt-1 border-t border-line">
                        {roomFilter !== ALL && (
                            <button
                                type="button"
                                onClick={() => updateFilters(ALL, typeFilter)}
                                className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-primary/30 bg-primary-subtle px-2.5 text-xs font-medium text-primary-ink hover:bg-primary-subtle/80 transition-colors touch-manipulation select-none"
                            >
                                <span>Stanza: {activeRoomLabel}</span>
                                <X className="h-3.5 w-3.5" aria-hidden="true" />
                            </button>
                        )}
                        {typeFilter !== ALL && (
                            <button
                                type="button"
                                onClick={() => updateFilters(roomFilter, ALL)}
                                className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-primary/30 bg-primary-subtle px-2.5 text-xs font-medium text-primary-ink hover:bg-primary-subtle/80 transition-colors touch-manipulation select-none"
                            >
                                <span>Tipo: {activeTypeLabel}</span>
                                <X className="h-3.5 w-3.5" aria-hidden="true" />
                            </button>
                        )}
                        <button
                            type="button"
                            onClick={() => updateFilters(ALL, ALL)}
                            className="inline-flex min-h-9 items-center px-2.5 text-xs font-medium text-ink-muted hover:text-ink transition-colors touch-manipulation select-none"
                        >
                            Reset filtri
                        </button>
                    </div>
                )}
            </div>

            {error && (
                <div
                    role="alert"
                    className="p-4 bg-danger-subtle border border-danger/20 rounded-2xl flex items-center gap-3"
                >
                    <AlertCircle aria-hidden="true" className="w-5 h-5 text-danger-ink shrink-0" />
                    <p className="text-sm text-danger-ink font-medium">{error}</p>
                </div>
            )}

            {!error && shown.length === 0 ? (
                <div className="rounded-2xl border border-line bg-surface py-12 px-6 text-center space-y-2">
                    <p className="text-sm font-medium text-ink">Nessun file trovato</p>
                    <p className="text-sm text-ink-muted">
                        {hasActiveFilters
                            ? 'Prova a rimuovere i filtri attivi oppure carica nuovi file.'
                            : 'Mandali in chat a SYD o caricali con «Carica».'}
                    </p>
                </div>
            ) : (
                <AssetGallery assets={shown} />
            )}

            <ResponsiveDrawer
                open={uploading}
                onOpenChange={setUploading}
                title="Carica file"
                description="Aggiungi foto, video o documenti alla tua casa."
            >
                <div className="p-4 md:p-0" data-vaul-no-drag>
                    <FileUploader
                        projectId={chatId}
                        roomId={uploadRoom}
                        onUploadComplete={() => setUploading(false)}
                    />
                </div>
            </ResponsiveDrawer>
        </div>
    );
}
