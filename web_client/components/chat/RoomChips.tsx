'use client';

import React, { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import { ChevronLeft, ChevronRight, ClipboardList, LayoutGrid, Loader2, Plus } from 'lucide-react';
import { ResponsiveDrawer } from '@/components/ui/responsive-drawer';
import { Button } from '@/components/ui/button';
import { useHorizontalDragScroll } from '@/hooks/useHorizontalDragScroll';
import { M3Duration, M3EasingFM, M3Spring } from '@/lib/m3-motion';
import { roomsApi } from '@/lib/rooms-api';
import { logger } from '@/lib/logger';
import { cn } from '@/lib/utils';
import type { RoomChip } from '@/hooks/useProjectRooms';
import type { RoomViewFilter } from '@/lib/chat/room-filter';
import { GENERAL_ROOM_ID } from '@/types/quote';
import { ROOM_TYPES, type RoomType } from '@/types/room';
import { ROOM_TYPE_ICONS, ROOM_TYPE_LABELS } from '@/components/rooms/room-types';

const MAX_BADGE_COUNT = 9;

const PULSE_ANIMATE = { scale: [1, 1.38], opacity: [0.45, 0] };
const PULSE_TRANSITION = {
    duration: 1.4,
    delay: 2.5,
    repeat: Infinity,
    repeatDelay: 5,
    ease: 'easeOut' as const,
};

const FAST_EXIT_TRANSITION = {
    duration: M3Duration.medium1,
    ease: M3EasingFM.accelerate,
};

const CHIP_BASE_CLASS = cn(
    'inline-flex items-center gap-1.5 shrink-0 snap-start scroll-mx-4 rounded-full border px-3',
    'h-11 md:h-9 text-sm font-medium whitespace-nowrap transition-colors touch-manipulation select-none',
    'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
);

const EDGE_FADE_BASE_CLASS =
    'pointer-events-none absolute inset-y-0 z-10 w-6 transition-opacity duration-150 motion-reduce:transition-none';

function scrollChipIntoView(target: HTMLElement | null, reduceMotion: boolean) {
    target?.scrollIntoView?.({
        inline: 'nearest',
        block: 'nearest',
        behavior: reduceMotion ? 'auto' : 'smooth',
    });
}

interface RoomChipsProps {
    projectId: string;
    rooms: RoomChip[];
    activeRoomId: string | null;
    /** Currently selected view filter (`'all'` or `room_id`). Defaults to `activeRoomId ?? 'all'`. */
    viewFilter?: RoomViewFilter;
    /** Optional per-room message counts for subtle badge display. */
    roomMessageCounts?: ReadonlyMap<string, number>;
    onSelect: (roomId: string) => void;
    /** Optional view-filter callback; if provided, renders the leading "Tutte" chip. */
    onSelectFilter?: (filter: RoomViewFilter) => void;
    /**
     * Opens the sheet of a room (card-recap PR C, decision D2): one "Scheda <stanza>" button for the
     * selected room when the rooms bar is expanded; none with "Tutte" or "Generale" selected.
     */
    onOpenRoom?: (roomId: string) => void;
    /** Hides the bar on mobile while a room sheet covers this area, keeping DOM mounted for focus return. */
    hidden?: boolean;
    /** Suppresses capture-phase Escape collapse while a higher-priority overlay (RoomSheet, modal, lightbox) is open. */
    suppressEscape?: boolean;
}

/**
 * Room chips above the composer (Phase 138: one chat for the whole home).
 *
 * - Collapsed: compact icon-only "Hybrid A+B" launcher (`LayoutGrid` on "Tutte", active room icon +
 *   primary highlight when filtered to a room) with count badge (`9+` cap) and subtle attention pulse.
 * - Expanded: `ChevronLeft` launcher, horizontal chip rail to its right with desktop mouse click-and-drag
 *   + wheel scrolling + semantic edge fades, and `Scheda <stanza>` on the dedicated upper row.
 */
function RoomChipsComponent({
    projectId,
    rooms,
    activeRoomId,
    viewFilter,
    roomMessageCounts,
    onSelect,
    onSelectFilter,
    onOpenRoom,
    hidden = false,
    suppressEscape = false,
}: RoomChipsProps) {
    const [isCreating, setIsCreating] = useState(false);
    const [isExpanded, setIsExpanded] = useState(false);
    const stripId = useId();
    const activeFilterDescId = useId();
    const launcherRef = useRef<HTMLButtonElement>(null);
    const reduceMotion = useReducedMotion() ?? false;

    const {
        scrollRef,
        hasOverflow,
        canScrollLeft,
        canScrollRight,
        isDragging,
        containerProps,
    } = useHorizontalDragScroll({
        contentKey: rooms.length,
        hidden,
    });

    // Escape closes the expanded rooms strip in capture phase without closing floating ChatWidget,
    // unless the bar is hidden behind a mobile sheet or a higher-priority overlay owns Escape.
    useEffect(() => {
        if (!isExpanded || isCreating || suppressEscape || hidden) return;
        const handleKeyDown = (event: globalThis.KeyboardEvent) => {
            if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return;
            event.preventDefault();
            setIsExpanded(false);
            launcherRef.current?.focus();
        };
        window.addEventListener('keydown', handleKeyDown, true);
        return () => window.removeEventListener('keydown', handleKeyDown, true);
    }, [isExpanded, isCreating, suppressEscape, hidden]);

    const effectiveFilter: RoomViewFilter = viewFilter ?? activeRoomId ?? 'all';
    const selectedRoom =
        effectiveFilter !== 'all'
            ? rooms.find((room) => room.room_id === effectiveFilter)
            : undefined;
    const isRoomFiltered = Boolean(selectedRoom);
    const ClosedIcon = selectedRoom ? ROOM_TYPE_ICONS[selectedRoom.room_type] : LayoutGrid;
    const sheetRoom = onOpenRoom && effectiveFilter !== GENERAL_ROOM_ID ? selectedRoom : undefined;
    const chipCursorClass = isDragging ? 'cursor-grabbing' : 'cursor-pointer';

    const handleRoomClick = (roomId: string, target?: HTMLElement | null) => {
        if (onSelectFilter) {
            onSelectFilter(roomId);
        } else {
            onSelect(roomId);
        }
        scrollChipIntoView(target ?? null, reduceMotion);
    };

    // WCAG 2.2 toolbar keyboard navigation: ArrowLeft / ArrowRight / Home / End
    const handleToolbarKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
        if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft' && e.key !== 'Home' && e.key !== 'End') return;
        const buttons = Array.from(e.currentTarget.querySelectorAll<HTMLButtonElement>('button:not(:disabled)'));
        const currentIdx = buttons.indexOf(document.activeElement as HTMLButtonElement);
        if (currentIdx === -1 || buttons.length === 0) return;

        e.preventDefault();
        let nextIdx = currentIdx;
        if (e.key === 'ArrowRight') nextIdx = (currentIdx + 1) % buttons.length;
        else if (e.key === 'ArrowLeft') nextIdx = (currentIdx - 1 + buttons.length) % buttons.length;
        else if (e.key === 'Home') nextIdx = 0;
        else if (e.key === 'End') nextIdx = buttons.length - 1;

        const target = buttons[nextIdx] ?? null;
        if (target) {
            target.focus();
            scrollChipIntoView(target, reduceMotion);
        }
    };

    return (
        <div
            data-testid="room-chips-bar"
            className={cn(
                'flex flex-col gap-1.5 px-3 sm:px-3.5 pt-1.5 pb-1 shrink-0',
                hidden && 'hidden',
            )}
            aria-hidden={hidden || undefined}
        >
            {/* Dedicated upper row: "Scheda <stanza>" appears only while the rooms bar is expanded. */}
            <AnimatePresence initial={false}>
                {isExpanded && sheetRoom && onOpenRoom && (
                    <motion.div
                        key="room-sheet-row"
                        data-testid="room-sheet-row"
                        initial={reduceMotion ? false : { opacity: 0, y: 4 }}
                        animate={{
                            opacity: 1,
                            y: 0,
                            transition: reduceMotion ? { duration: 0 } : M3Spring.standard,
                        }}
                        exit={
                            reduceMotion
                                ? { opacity: 0, transition: { duration: 0 } }
                                : { opacity: 0, y: 4, transition: FAST_EXIT_TRANSITION }
                        }
                        className="flex items-center"
                    >
                        <motion.button
                            type="button"
                            whileTap={reduceMotion ? undefined : { scale: 0.98 }}
                            onClick={() => onOpenRoom(sheetRoom.room_id)}
                            className={cn(
                                'inline-flex items-center gap-2 max-w-full rounded-full border border-line-strong bg-surface px-3.5',
                                'h-11 md:h-9 text-sm font-medium text-primary-ink shadow-xs',
                                'hover:border-primary hover:bg-primary-subtle transition-colors cursor-pointer touch-manipulation select-none',
                                'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                            )}
                        >
                            <ClipboardList className="w-4 h-4 shrink-0" aria-hidden="true" />
                            <span className="truncate">Scheda {sheetRoom.label}</span>
                            <ChevronRight className="w-3.5 h-3.5 text-ink-muted shrink-0" aria-hidden="true" />
                        </motion.button>
                    </motion.div>
                )}
            </AnimatePresence>

            {/* Lower row: icon-only Hybrid A+B launcher anchored on the left; clicking expands the rooms strip horizontally to its right. */}
            <div data-testid="rooms-bar-row" className="flex items-center gap-2 min-w-0">
                <motion.button
                    ref={launcherRef}
                    type="button"
                    data-testid="rooms-launcher"
                    data-room-icon={selectedRoom?.room_type ?? 'all'}
                    data-filter-active={isRoomFiltered ? 'true' : 'false'}
                    aria-expanded={isExpanded}
                    aria-controls={stripId}
                    aria-describedby={isRoomFiltered && !isExpanded ? activeFilterDescId : undefined}
                    whileTap={reduceMotion ? undefined : { scale: 0.94 }}
                    onClick={() => setIsExpanded((prev) => !prev)}
                    className={cn(
                        'relative inline-flex h-11 w-11 md:h-9 md:w-9 shrink-0 items-center justify-center rounded-full border shadow-xs',
                        'transition-colors cursor-pointer touch-manipulation select-none',
                        'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                        isExpanded
                            ? 'border-primary bg-primary-subtle text-primary-ink'
                            : isRoomFiltered
                                ? 'border-primary bg-primary-subtle/40 text-primary-ink hover:bg-primary-subtle/70'
                                : 'border-line bg-surface text-primary-ink hover:border-primary hover:bg-primary-subtle/40',
                    )}
                >
                    {!isExpanded && !hidden && !reduceMotion && (
                        <motion.span
                            data-testid="rooms-launcher-pulse"
                            aria-hidden="true"
                            className="pointer-events-none absolute inset-0 rounded-full border-2 border-primary"
                            initial={{ scale: 1, opacity: 0 }}
                            animate={PULSE_ANIMATE}
                            transition={PULSE_TRANSITION}
                        />
                    )}
                    {isExpanded ? (
                        <ChevronLeft className="w-4 h-4 shrink-0" aria-hidden="true" />
                    ) : (
                        <ClosedIcon className="w-4 h-4 shrink-0" aria-hidden="true" />
                    )}
                    {!isExpanded && rooms.length > 0 && (
                        <span
                            data-testid="rooms-launcher-badge"
                            aria-hidden="true"
                            className="pointer-events-none absolute -top-0.5 -right-0.5 inline-flex min-w-4 h-4 items-center justify-center rounded-full bg-primary px-1 text-[10px] font-semibold leading-none tabular-nums text-on-primary ring-2 ring-surface"
                        >
                            {rooms.length > MAX_BADGE_COUNT ? `${MAX_BADGE_COUNT}+` : rooms.length}
                        </span>
                    )}
                    <span className="sr-only">Stanze ({rooms.length})</span>
                </motion.button>
                {selectedRoom && !isExpanded && (
                    <span id={activeFilterDescId} className="sr-only">
                        Filtro attivo: {selectedRoom.label}
                    </span>
                )}

                <AnimatePresence initial={false}>
                    {isExpanded && (
                        <motion.div
                            key="rooms-strip"
                            id={stripId}
                            role="toolbar"
                            aria-label="Stanze del progetto"
                            onKeyDown={handleToolbarKeyDown}
                            initial={reduceMotion ? false : { opacity: 0, x: -8 }}
                            animate={{
                                opacity: 1,
                                x: 0,
                                transition: reduceMotion ? { duration: 0 } : M3Spring.standard,
                            }}
                            exit={
                                reduceMotion
                                    ? { opacity: 0, transition: { duration: 0 } }
                                    : { opacity: 0, x: -6, transition: FAST_EXIT_TRANSITION }
                            }
                            className="min-w-0 flex-1 overflow-x-clip"
                        >
                            <div className="relative min-w-0 flex-1 -my-0.5">
                                <div
                                    data-testid="room-chips-fade-left"
                                    aria-hidden="true"
                                    className={cn(
                                        EDGE_FADE_BASE_CLASS,
                                        'left-0 bg-linear-to-r from-canvas to-transparent',
                                        canScrollLeft ? 'opacity-100' : 'opacity-0',
                                    )}
                                />
                                <div
                                    ref={scrollRef}
                                    data-testid="room-chips-scroll"
                                    data-overflow={hasOverflow ? 'true' : 'false'}
                                    data-dragging={isDragging ? 'true' : 'false'}
                                    {...containerProps}
                                    className={cn(
                                        'flex min-w-0 flex-1 gap-2 overflow-x-auto scrollbar-hide overscroll-contain select-none py-0.5 px-0.5',
                                        !isDragging && 'snap-x',
                                        hasOverflow && (isDragging ? 'cursor-grabbing' : 'cursor-grab'),
                                    )}
                                >
                                    {onSelectFilter && (
                                        <motion.button
                                            type="button"
                                            whileTap={reduceMotion ? undefined : { scale: 0.96 }}
                                            onClick={(e) => {
                                                onSelectFilter('all');
                                                scrollChipIntoView(e.currentTarget, reduceMotion);
                                            }}
                                            aria-pressed={effectiveFilter === 'all'}
                                            className={cn(
                                                CHIP_BASE_CLASS,
                                                chipCursorClass,
                                                effectiveFilter === 'all'
                                                    ? 'bg-primary text-on-primary border-primary'
                                                    : 'bg-surface text-ink border-line hover:border-primary hover:bg-primary-subtle/50',
                                            )}
                                        >
                                            <LayoutGrid className="w-4 h-4" aria-hidden="true" />
                                            <span>Tutte</span>
                                        </motion.button>
                                    )}
                                    {rooms.map((room) => {
                                        const Icon = ROOM_TYPE_ICONS[room.room_type];
                                        const isSelected = effectiveFilter === room.room_id;
                                        const isSendTargetWhileAll =
                                            effectiveFilter === 'all' && room.room_id === activeRoomId;
                                        const count = roomMessageCounts?.get(room.room_id) ?? 0;
                                        const ariaParts = [room.label];
                                        if (count > 0) {
                                            ariaParts.push(count === 1 ? '1 messaggio' : `${count} messaggi`);
                                        }
                                        if (isSendTargetWhileAll) {
                                            ariaParts.push('stanza attiva per i nuovi messaggi');
                                        }
                                        return (
                                            <motion.button
                                                key={room.room_id}
                                                type="button"
                                                whileTap={reduceMotion ? undefined : { scale: 0.96 }}
                                                onClick={(e) => handleRoomClick(room.room_id, e.currentTarget)}
                                                aria-pressed={isSelected}
                                                aria-label={ariaParts.join(', ')}
                                                title={
                                                    isSendTargetWhileAll
                                                        ? 'Stanza attiva per i nuovi messaggi'
                                                        : undefined
                                                }
                                                className={cn(
                                                    CHIP_BASE_CLASS,
                                                    chipCursorClass,
                                                    isSelected
                                                        ? 'bg-primary text-on-primary border-primary'
                                                        : isSendTargetWhileAll
                                                            ? 'bg-primary-subtle/40 text-ink border-primary/50 hover:border-primary'
                                                            : 'bg-surface text-ink border-line hover:border-primary hover:bg-primary-subtle/50',
                                                )}
                                            >
                                                <Icon className="w-4 h-4" aria-hidden="true" />
                                                <span className="max-w-[10rem] truncate">{room.label}</span>
                                                {count > 0 && (
                                                    <span
                                                        aria-hidden="true"
                                                        className={cn(
                                                            'text-xs tabular-nums leading-none px-1.5 py-0.5 rounded-full font-semibold',
                                                            isSelected
                                                                ? 'bg-canvas text-primary-ink'
                                                                : 'bg-primary-subtle text-primary-ink',
                                                        )}
                                                    >
                                                        {count}
                                                    </span>
                                                )}
                                            </motion.button>
                                        );
                                    })}
                                    <motion.button
                                        type="button"
                                        whileTap={reduceMotion ? undefined : { scale: 0.96 }}
                                        onClick={() => setIsCreating(true)}
                                        className={cn(
                                            CHIP_BASE_CLASS,
                                            chipCursorClass,
                                            'border-dashed border-primary/50 text-primary-ink hover:bg-primary-subtle',
                                        )}
                                    >
                                        <Plus className="w-4 h-4" aria-hidden="true" />
                                        Nuova stanza
                                    </motion.button>
                                </div>
                                <div
                                    data-testid="room-chips-fade-right"
                                    aria-hidden="true"
                                    className={cn(
                                        EDGE_FADE_BASE_CLASS,
                                        'right-0 bg-linear-to-l from-canvas to-transparent',
                                        canScrollRight ? 'opacity-100' : 'opacity-0',
                                    )}
                                />
                            </div>
                        </motion.div>
                    )}
                </AnimatePresence>
            </div>

            <ResponsiveDrawer
                open={isCreating}
                onOpenChange={setIsCreating}
                title="Nuova stanza"
                description="Le foto e i messaggi che invii ora andranno in questa stanza."
            >
                {isCreating && (
                    <NewRoomForm
                        projectId={projectId}
                        onCreated={(roomId) => {
                            handleRoomClick(roomId);
                            setIsCreating(false);
                        }}
                    />
                )}
            </ResponsiveDrawer>
        </div>
    );
}

export const RoomChips = React.memo(RoomChipsComponent);

function NewRoomForm({ projectId, onCreated }: { projectId: string; onCreated: (roomId: string) => void }) {
    const [roomType, setRoomType] = useState<RoomType>('bagno');
    // Empty name = the type's label ("Bagno"); a typed name wins.
    const [label, setLabel] = useState('');
    const [isSaving, setIsSaving] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const handleSubmit = async (e: FormEvent) => {
        e.preventDefault();
        setIsSaving(true);
        setError(null);
        try {
            const room = await roomsApi.createRoom(projectId, {
                label: label.trim() || ROOM_TYPE_LABELS[roomType],
                room_type: roomType,
            });
            onCreated(room.room_id);
        } catch (err) {
            logger.debug('[RoomChips] Room not created:', err);
            const errorCode = (err as { error_code?: unknown } | null | undefined)?.error_code;
            if (errorCode === 'ROOM_LIMIT_REACHED') {
                setError('Hai raggiunto il numero massimo di stanze per questo progetto. Usa o rinomina una stanza esistente.');
            } else {
                setError('Non è stato possibile creare la stanza. Riprova.');
            }
            setIsSaving(false);
        }
    };

    return (
        <form onSubmit={handleSubmit} className="flex flex-col gap-4 px-4 pb-4 md:px-0 md:pb-0">
            <fieldset className="flex flex-wrap gap-2">
                <legend className="text-sm text-ink-muted mb-2">Tipo di stanza</legend>
                {ROOM_TYPES.map((type) => {
                    const Icon = ROOM_TYPE_ICONS[type];
                    const isSelected = type === roomType;
                    return (
                        <button
                            key={type}
                            type="button"
                            onClick={() => setRoomType(type)}
                            aria-pressed={isSelected}
                            className={cn(
                                CHIP_BASE_CLASS,
                                'cursor-pointer',
                                isSelected
                                    ? 'bg-accent text-on-accent border-accent'
                                    : 'text-ink border-line hover:border-accent',
                            )}
                        >
                            <Icon className="w-4 h-4" aria-hidden="true" />
                            {ROOM_TYPE_LABELS[type]}
                        </button>
                    );
                })}
            </fieldset>

            <label className="flex flex-col gap-1.5 text-sm text-ink-muted">
                Nome (facoltativo)
                <input
                    value={label}
                    onChange={(e) => setLabel(e.target.value)}
                    maxLength={60}
                    placeholder={`es. ${ROOM_TYPE_LABELS[roomType]} principale`}
                    className={cn(
                        'h-11 rounded-xl border border-line bg-canvas/30 px-3',
                        'text-base text-ink placeholder:text-ink-muted',
                        'focus:outline-hidden focus:ring-1 focus:ring-ring',
                    )}
                />
            </label>

            {error && (
                <p role="alert" className="text-sm text-danger-ink">
                    {error}
                </p>
            )}

            <Button type="submit" disabled={isSaving} className="h-11 rounded-full">
                {isSaving && <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />}
                Crea stanza
            </Button>
        </form>
    );
}
