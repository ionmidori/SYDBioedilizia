'use client';

import React, { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import { ChevronRight, ChevronUp, ClipboardList, DoorOpen, LayoutGrid, Loader2, Plus } from 'lucide-react';
import { ResponsiveDrawer } from '@/components/ui/responsive-drawer';
import { Button } from '@/components/ui/button';
import { M3Spring } from '@/lib/m3-motion';
import { roomsApi } from '@/lib/rooms-api';
import { logger } from '@/lib/logger';
import { cn } from '@/lib/utils';
import type { RoomChip } from '@/hooks/useProjectRooms';
import type { RoomViewFilter } from '@/lib/chat/room-filter';
import { GENERAL_ROOM_ID } from '@/types/quote';
import { ROOM_TYPES, type RoomType } from '@/types/room';
import { ROOM_TYPE_ICONS, ROOM_TYPE_LABELS } from '@/components/rooms/room-types';

const CHIP_CLASS = cn(
    'inline-flex items-center gap-1.5 shrink-0 snap-start scroll-mx-4 rounded-full border px-3',
    'h-11 md:h-9 text-sm font-medium whitespace-nowrap transition-colors cursor-pointer touch-manipulation select-none',
    'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
);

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
     * selected room; none with "Tutte" or "Generale" selected.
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
 * When `onSelectFilter` is supplied, a leading "Tutte" chip widens the chat to
 * every message in the project, while tapping a room filters the visible thread
 * to that room AND makes it the active target for new messages/uploads.
 * Horizontal scroll on mobile, 44px touch targets.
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
    const [prevHidden, setPrevHidden] = useState(hidden);
    const stripId = useId();
    const launcherRef = useRef<HTMLButtonElement>(null);
    const reduceMotion = useReducedMotion() ?? false;

    // Collapse the expanded rooms strip cleanly when mobile RoomSheet hides the bar.
    if (hidden !== prevHidden) {
        setPrevHidden(hidden);
        if (hidden && isExpanded) {
            setIsExpanded(false);
        }
    }

    // Escape closes the expanded rooms strip in capture phase without closing floating ChatWidget,
    // unless a higher-priority overlay (RoomSheet, ClearChatDialog, ImageLightbox, or Nuova stanza) owns Escape.
    useEffect(() => {
        if (!isExpanded || isCreating || suppressEscape) return;
        const handleKeyDown = (event: globalThis.KeyboardEvent) => {
            if (event.key !== 'Escape' || event.defaultPrevented || event.isComposing) return;
            event.preventDefault();
            setIsExpanded(false);
            launcherRef.current?.focus();
        };
        window.addEventListener('keydown', handleKeyDown, true);
        return () => window.removeEventListener('keydown', handleKeyDown, true);
    }, [isExpanded, isCreating, suppressEscape]);

    const effectiveFilter: RoomViewFilter = viewFilter ?? activeRoomId ?? 'all';
    const selectedRoom =
        effectiveFilter !== 'all'
            ? rooms.find((room) => room.room_id === effectiveFilter)
            : undefined;
    const sheetRoom = onOpenRoom && effectiveFilter !== GENERAL_ROOM_ID ? selectedRoom : undefined;
    const LauncherIcon = selectedRoom ? ROOM_TYPE_ICONS[selectedRoom.room_type] : DoorOpen;
    const launcherLabel = selectedRoom ? selectedRoom.label.trim() : '';

    const handleRoomClick = (roomId: string) => {
        if (onSelectFilter) {
            onSelectFilter(roomId);
        } else {
            onSelect(roomId);
        }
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
        buttons[nextIdx]?.focus();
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
            {/* Dedicated upper row: "Scheda <stanza>" sits above the rooms bar, never competing for horizontal chip width. */}
            <AnimatePresence initial={false}>
                {sheetRoom && onOpenRoom && (
                    <motion.div
                        key="room-sheet-row"
                        data-testid="room-sheet-row"
                        initial={reduceMotion ? false : { opacity: 0, y: 4 }}
                        animate={{ opacity: 1, y: 0 }}
                        exit={reduceMotion ? undefined : { opacity: 0, y: 4 }}
                        transition={reduceMotion ? { duration: 0 } : M3Spring.standard}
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

            {/* Lower row: flex-col-reverse keeps launcher first in DOM (natural Tab -> chips on expand)
                while visually expanding the chips strip upward above the anchored launcher pill. */}
            <div data-testid="rooms-bar-row" className="flex flex-col-reverse gap-1.5">
                <div className="flex items-center">
                    <motion.button
                        ref={launcherRef}
                        type="button"
                        data-testid="rooms-launcher"
                        aria-expanded={isExpanded}
                        aria-controls={stripId}
                        whileTap={reduceMotion ? undefined : { scale: 0.98 }}
                        onClick={() => setIsExpanded((prev) => !prev)}
                        className={cn(
                            'inline-flex items-center gap-2 max-w-full rounded-full border bg-surface px-3',
                            'h-11 md:h-9 text-sm shadow-xs transition-colors cursor-pointer touch-manipulation select-none',
                            'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                            isExpanded
                                ? 'border-primary bg-primary-subtle/30'
                                : 'border-line hover:border-primary hover:bg-primary-subtle/40',
                        )}
                    >
                        <span className="relative inline-flex size-6 shrink-0 items-center justify-center rounded-full bg-primary-subtle text-primary-ink">
                            {!isExpanded && !hidden && !reduceMotion && (
                                <motion.span
                                    data-testid="rooms-launcher-pulse"
                                    aria-hidden="true"
                                    className="pointer-events-none absolute inset-0 rounded-full border-2 border-primary"
                                    initial={{ scale: 1, opacity: 0 }}
                                    animate={{ scale: [1, 1.55], opacity: [0.45, 0] }}
                                    transition={{
                                        duration: 1.4,
                                        delay: 2.5,
                                        repeat: Infinity,
                                        repeatDelay: 5,
                                        ease: 'easeOut',
                                    }}
                                />
                            )}
                            <LauncherIcon className="w-3.5 h-3.5" aria-hidden="true" />
                        </span>
                        <span className="font-semibold text-ink shrink-0">Stanze</span>
                        {launcherLabel && (
                            <>
                                <span aria-hidden="true" className="text-ink-subtle shrink-0">
                                    ·
                                </span>
                                <span className="max-w-[9rem] truncate font-medium text-primary-ink">
                                    {launcherLabel}
                                </span>
                            </>
                        )}
                        <span
                            aria-hidden="true"
                            className="text-xs tabular-nums leading-none px-1.5 py-0.5 rounded-full font-semibold bg-primary-subtle text-primary-ink shrink-0"
                        >
                            {rooms.length}
                        </span>
                        <span className="sr-only">({rooms.length})</span>
                        <motion.span
                            aria-hidden="true"
                            animate={{ rotate: isExpanded ? 180 : 0 }}
                            transition={reduceMotion ? { duration: 0 } : M3Spring.standard}
                            className="inline-flex text-ink-muted shrink-0"
                        >
                            <ChevronUp className="w-4 h-4" />
                        </motion.span>
                    </motion.button>
                </div>

                <AnimatePresence initial={false}>
                    {isExpanded && (
                        <motion.div
                            key="rooms-strip"
                            id={stripId}
                            role="toolbar"
                            aria-label="Stanze del progetto"
                            onKeyDown={handleToolbarKeyDown}
                            initial={reduceMotion ? false : { opacity: 0, y: 6 }}
                            animate={{ opacity: 1, y: 0 }}
                            exit={reduceMotion ? undefined : { opacity: 0, y: 4 }}
                            transition={reduceMotion ? { duration: 0 } : M3Spring.standard}
                            className="w-full"
                        >
                            <div
                                data-testid="room-chips-scroll"
                                className="flex min-w-0 flex-1 gap-2 overflow-x-auto scrollbar-hide snap-x overscroll-contain"
                            >
                                {onSelectFilter && (
                                    <motion.button
                                        type="button"
                                        whileTap={reduceMotion ? undefined : { scale: 0.96 }}
                                        onClick={() => onSelectFilter('all')}
                                        aria-pressed={effectiveFilter === 'all'}
                                        className={cn(
                                            CHIP_CLASS,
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
                                            onClick={() => handleRoomClick(room.room_id)}
                                            aria-pressed={isSelected}
                                            aria-label={ariaParts.join(', ')}
                                            title={
                                                isSendTargetWhileAll
                                                    ? 'Stanza attiva per i nuovi messaggi'
                                                    : undefined
                                            }
                                            className={cn(
                                                CHIP_CLASS,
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
                                        CHIP_CLASS,
                                        'border-dashed border-primary/50 text-primary-ink hover:bg-primary-subtle',
                                    )}
                                >
                                    <Plus className="w-4 h-4" aria-hidden="true" />
                                    Nuova stanza
                                </motion.button>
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
            setError('Non è stato possibile creare la stanza. Riprova.');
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
                                CHIP_CLASS,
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
