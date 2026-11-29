'use client';

import { useMemo, useState } from 'react';
import { ArrowUpDown, ChevronRight, MessageSquare } from 'lucide-react';
import { useDashboardDrawers } from '@/components/dashboard/DashboardDrawerContext';
import { PrecisionGauge } from '@/components/house/PrecisionGauge';
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuRadioGroup,
    DropdownMenuRadioItem,
    DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { openChat } from '@/lib/chat-events';
import {
    sortRoomReadiness,
    type RoomReadiness,
    type RoomSortKey,
} from '@/lib/house-readiness';
import { cn } from '@/lib/utils';

const SORT_OPTIONS: ReadonlyArray<{ value: RoomSortKey; label: string }> = [
    { value: 'default', label: 'Ordine casa' },
    { value: 'readiness', label: 'Completezza' },
    { value: 'media', label: 'Più media' },
    { value: 'works', label: 'Più lavorazioni' },
];

export interface RoomProgressListProps {
    precision: number | null | undefined;
    readinessList: readonly RoomReadiness[];
}

export function RoomProgressList({ precision, readinessList }: RoomProgressListProps) {
    const { openRoom } = useDashboardDrawers();
    const [sortBy, setSortBy] = useState<RoomSortKey>('default');

    const sorted = useMemo(
        () => sortRoomReadiness(readinessList, sortBy),
        [readinessList, sortBy],
    );
    const activeSortLabel = SORT_OPTIONS.find((o) => o.value === sortBy)?.label ?? 'Ordine casa';

    const completeRooms = readinessList.filter((r) => r.readinessPercent === 100).length;
    const gaugeSubtitle =
        readinessList.length === 0
            ? undefined
            : `${completeRooms} su ${readinessList.length} stanze complete di misure, media e lavorazioni.`;

    return (
        <section
            id="stanze-completezza"
            aria-labelledby="heading-stanze-completezza"
            className="space-y-4 rounded-2xl border border-line bg-surface p-5"
        >
            <div className="flex flex-wrap items-center justify-between gap-3">
                <h2
                    id="heading-stanze-completezza"
                    className="font-serif text-lg font-bold text-ink"
                >
                    Stanze e completezza
                </h2>

                {readinessList.length > 1 && (
                    <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                            <button
                                type="button"
                                className="inline-flex min-h-10 cursor-pointer select-none items-center gap-2 rounded-xl border border-line bg-canvas px-3 text-xs font-semibold text-ink transition-colors hover:bg-surface-muted touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                            >
                                <ArrowUpDown aria-hidden="true" className="size-3.5 text-ink-muted" />
                                Ordina: {activeSortLabel}
                            </button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end">
                            <DropdownMenuRadioGroup
                                value={sortBy}
                                onValueChange={(v) => setSortBy(v as RoomSortKey)}
                            >
                                {SORT_OPTIONS.map((option) => (
                                    <DropdownMenuRadioItem key={option.value} value={option.value}>
                                        {option.label}
                                    </DropdownMenuRadioItem>
                                ))}
                            </DropdownMenuRadioGroup>
                        </DropdownMenuContent>
                    </DropdownMenu>
                )}
            </div>

            <PrecisionGauge precision={precision} subtitle={gaugeSubtitle} />

            {sorted.length === 0 ? (
                <div className="flex flex-col items-center gap-3 rounded-xl bg-canvas px-4 py-8 text-center">
                    <p className="max-w-sm text-sm text-ink-muted">
                        Racconta a SYD la prima stanza da ristrutturare: misure, foto e lavorazioni appariranno qui in tempo reale.
                    </p>
                    <button
                        type="button"
                        onClick={() => openChat('Vorrei iniziare a descrivere la prima stanza della mia casa.')}
                        className="inline-flex min-h-11 cursor-pointer select-none items-center gap-2 rounded-xl bg-primary px-4 text-sm font-semibold text-on-primary transition-colors hover:bg-primary-hover active:scale-[0.98] touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                    >
                        <MessageSquare aria-hidden="true" className="size-4" />
                        Apri la chat
                    </button>
                </div>
            ) : (
                <ul className="divide-y divide-line">
                    {sorted.map((room) => (
                        <li key={room.room_id}>
                            <button
                                type="button"
                                onClick={() => openRoom(room.room_id)}
                                className="group flex min-h-11 w-full cursor-pointer select-none items-center gap-4 py-3 text-left transition-colors hover:bg-canvas/70 rounded-xl px-2 -mx-2 touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                            >
                                <div className="min-w-0 flex-1 space-y-1.5">
                                    <div className="flex items-baseline justify-between gap-2">
                                        <span className="truncate text-sm font-semibold text-ink">
                                            {room.label}
                                        </span>
                                        <span className="shrink-0 text-xs font-semibold text-ink tabular-nums">
                                            {room.readinessPercent}%
                                        </span>
                                    </div>

                                    <div
                                        aria-hidden="true"
                                        className="h-1.5 w-full overflow-hidden rounded-full bg-surface-muted"
                                    >
                                        <div
                                            style={{ width: `${room.readinessPercent}%` }}
                                            className={cn(
                                                'h-full rounded-full transition-[width] duration-300 ease-out motion-reduce:transition-none',
                                                room.readinessPercent === 100
                                                    ? 'bg-success'
                                                    : room.readinessPercent >= 50
                                                      ? 'bg-primary'
                                                      : 'bg-warning',
                                            )}
                                        />
                                    </div>

                                    <p className="text-xs text-ink-muted tabular-nums">
                                        {[
                                            room.floor_mq !== null ? `${room.floor_mq} m²` : null,
                                            `${room.workCount} lavorazioni`,
                                            `${room.mediaCount} media`,
                                            room.missingSignals.length > 0
                                                ? `manca: ${room.missingSignals.join(', ')}`
                                                : null,
                                        ]
                                            .filter(Boolean)
                                            .join(' · ')}
                                    </p>
                                </div>

                                <ChevronRight
                                    aria-hidden="true"
                                    className="size-4 shrink-0 text-ink-subtle transition-transform duration-150 group-hover:translate-x-0.5 group-hover:text-ink motion-reduce:transition-none"
                                />
                            </button>
                        </li>
                    ))}
                </ul>
            )}
        </section>
    );
}
