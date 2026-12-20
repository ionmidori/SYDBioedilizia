"use client";

import React, { useCallback, useEffect, useId, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Minimize2, MoreVertical, RotateCcw } from 'lucide-react';
import ArchitectAvatar from '@/components/ArchitectAvatar';
import { cn } from '@/lib/utils';

export interface ChatHeaderProps {
    onMinimize?: () => void;
    onPointerDown?: (e: React.PointerEvent<HTMLDivElement>) => void;
    clearActionLabel?: string;
    canClear?: boolean;
    onRequestClear?: () => void;
}

const HEADER_DRAG_HANDLE = (
    <div className="md:hidden absolute top-1.5 left-1/2 -translate-x-1/2 w-8 h-1 bg-line-strong/60 rounded-full pointer-events-none" />
);
const HEADER_ICON_BUTTON_CLASS =
    'w-11 h-11 md:w-8 md:h-8 text-ink-muted hover:text-primary-ink hover:bg-primary-subtle rounded-full transition-colors cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring';
const MORE_VERTICAL_ICON = <MoreVertical className="w-4 h-4" aria-hidden="true" />;
const ROTATE_CCW_ICON = <RotateCcw className="w-4 h-4 shrink-0 text-ink-muted" aria-hidden="true" />;
const MINIMIZE_ICON = <Minimize2 className="w-4 h-4" aria-hidden="true" />;

/**
 * Chat header component with avatar, status, contextual actions menu, and minimize button.
 * Extracted from ChatWidget.tsx (lines 516-526)
 */
function ChatHeaderComponent({
    onMinimize,
    onPointerDown,
    clearActionLabel,
    canClear = true,
    onRequestClear,
}: ChatHeaderProps) {
    const [menuOpen, setMenuOpen] = useState(false);
    const menuId = useId();
    const menuContainerRef = useRef<HTMLDivElement>(null);
    const triggerRef = useRef<HTMLButtonElement>(null);
    const itemRef = useRef<HTMLButtonElement>(null);

    const showClearMenu = Boolean(onRequestClear && clearActionLabel);

    useEffect(() => {
        if (!menuOpen) return;
        if (canClear) {
            itemRef.current?.focus();
        }
        const handlePointerDownOutside = (event: PointerEvent) => {
            if (menuContainerRef.current && !menuContainerRef.current.contains(event.target as Node)) {
                setMenuOpen(false);
            }
        };
        document.addEventListener('pointerdown', handlePointerDownOutside);
        return () => {
            document.removeEventListener('pointerdown', handlePointerDownOutside);
        };
    }, [menuOpen, canClear]);

    const stopPointerDown = useCallback((e: React.PointerEvent<HTMLButtonElement>) => {
        e.stopPropagation();
    }, []);

    const toggleMenu = useCallback(() => {
        setMenuOpen((prev) => !prev);
    }, []);

    const handleSelectClear = useCallback(() => {
        if (!canClear || !onRequestClear) return;
        triggerRef.current?.focus();
        setMenuOpen(false);
        onRequestClear();
    }, [canClear, onRequestClear]);

    const handleMenuKeyDown = useCallback(
        (e: React.KeyboardEvent<HTMLDivElement>) => {
            if (!menuOpen) return;
            if (e.key === 'Escape') {
                e.preventDefault();
                e.stopPropagation();
                setMenuOpen(false);
                triggerRef.current?.focus();
            } else if (e.key === 'Tab') {
                triggerRef.current?.focus();
                setMenuOpen(false);
            } else if (
                e.key === 'ArrowDown' ||
                e.key === 'ArrowUp' ||
                e.key === 'Home' ||
                e.key === 'End'
            ) {
                e.preventDefault();
                if (canClear) {
                    itemRef.current?.focus();
                }
            }
        },
        [menuOpen, canClear],
    );

    return (
        <div
            onPointerDown={onPointerDown}
            className={cn(
                'flex flex-col p-0 bg-surface border-b border-line shadow-sm shrink-0 relative z-[60]',
                onPointerDown && 'touch-none cursor-grab active:cursor-grabbing',
            )}
            style={{ paddingTop: 'env(safe-area-inset-top, 0px)' }}
        >
            <div
                className={cn(
                    'relative flex items-center justify-between gap-2 px-3 sm:px-3.5',
                    onPointerDown ? 'pt-3 pb-1.5 md:py-1.5' : 'py-1.5',
                )}
            >
                {/* M3 Drag Handle Indicator (mobile only, anchored below safe-area-inset-top) */}
                {onPointerDown ? HEADER_DRAG_HANDLE : null}
                {/* Left: Slim Single-Row Branding */}
                <div className="flex items-center gap-2.5 min-w-0">
                    <ArchitectAvatar className="w-8 h-8 shrink-0" />
                    <div className="flex items-center gap-1.5 min-w-0">
                        <h3 className="font-serif font-bold text-ink text-base leading-none shrink-0">
                            SYD
                        </h3>
                        <span
                            aria-hidden="true"
                            className="text-ink-subtle text-xs leading-none select-none shrink-0"
                        >
                            ·
                        </span>
                        <span className="text-xs font-sans font-medium text-primary-ink leading-none truncate">
                            Architetto personale
                        </span>
                    </div>
                </div>

                {/* Right: Actions */}
                <div className="flex items-center gap-1 shrink-0">
                    {showClearMenu ? (
                        <div
                            ref={menuContainerRef}
                            className="relative"
                            onKeyDown={handleMenuKeyDown}
                        >
                            <Button
                                ref={triggerRef}
                                type="button"
                                variant="ghost"
                                size="icon"
                                aria-label="Altre azioni chat"
                                aria-haspopup="menu"
                                aria-expanded={menuOpen}
                                aria-controls={menuId}
                                onPointerDown={stopPointerDown}
                                onClick={toggleMenu}
                                className={HEADER_ICON_BUTTON_CLASS}
                            >
                                {MORE_VERTICAL_ICON}
                            </Button>
                            {menuOpen ? (
                                <div
                                    id={menuId}
                                    role="menu"
                                    aria-orientation="vertical"
                                    aria-label="Azioni chat"
                                    className="absolute right-0 top-full mt-2 z-[70] min-w-[230px] rounded-2xl bg-surface border border-line shadow-2 py-1"
                                >
                                    <button
                                        ref={itemRef}
                                        type="button"
                                        role="menuitem"
                                        disabled={!canClear}
                                        onClick={handleSelectClear}
                                        className="flex w-full items-center gap-2.5 min-h-[44px] px-4 py-2.5 text-left text-sm font-medium text-ink hover:bg-surface-muted focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
                                    >
                                        {ROTATE_CCW_ICON}
                                        <span>{clearActionLabel}</span>
                                    </button>
                                </div>
                            ) : null}
                        </div>
                    ) : null}
                    {onMinimize ? (
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            onClick={onMinimize}
                            aria-label="Riduci la chat"
                            className={HEADER_ICON_BUTTON_CLASS}
                            // Prevent drag when clicking the button
                            onPointerDown={stopPointerDown}
                        >
                            {MINIMIZE_ICON}
                        </Button>
                    ) : null}
                </div>
            </div>
        </div>
    );
}

export const ChatHeader = React.memo(ChatHeaderComponent);
