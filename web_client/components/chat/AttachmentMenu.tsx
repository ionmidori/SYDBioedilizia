"use client";

import {
    type KeyboardEvent as ReactKeyboardEvent,
    type ReactNode,
    type RefObject,
    useEffect,
    useRef,
} from 'react';
import { motion, AnimatePresence, useReducedMotion } from 'framer-motion';
import { Camera, Video, Image as ImageIcon, FileText, Cloud } from 'lucide-react';
import { M3Duration, M3Spring } from '@/lib/m3-motion';
import { cn } from '@/lib/utils';

export interface AttachmentMenuProps {
    isOpen: boolean;
    onClose: () => void;
    /** Apre la Photo Library / Galleria foto (image/* senza capture) */
    onGalleryPhotoClick: () => void;
    /** Apre la fotocamera direttamente in modalità foto */
    onCameraClick: () => void;
    /** Apre la fotocamera in modalità video */
    onVideoClick: () => void;
    /** Apre il file manager per selezionare un PDF */
    onDocumentClick: () => void;
    /** Apre il picker di sistema con Drive/iCloud come sorgenti (image + video + pdf, no capture) */
    onCloudClick: () => void;
    /** Trigger button ref to restore keyboard focus when dismissed with Escape. */
    triggerRef?: RefObject<HTMLButtonElement | null>;
}

interface MenuOption {
    icon: ReactNode;
    label: string;
    description: string;
    onClick: () => void;
}

export function AttachmentMenu({
    isOpen,
    onClose,
    onGalleryPhotoClick,
    onCameraClick,
    onVideoClick,
    onDocumentClick,
    onCloudClick,
    triggerRef,
}: AttachmentMenuProps) {
    const reduceMotion = useReducedMotion() ?? false;
    const menuRef = useRef<HTMLDivElement>(null);

    // Focus first item when menu opens so keyboard users land inside immediately.
    useEffect(() => {
        if (!isOpen) return;
        const firstItem = menuRef.current?.querySelector<HTMLButtonElement>('[role="menuitem"]');
        firstItem?.focus();
    }, [isOpen]);

    // Close on Escape and return focus to the trigger button.
    useEffect(() => {
        if (!isOpen) return;
        const handleKeyDown = (e: KeyboardEvent) => {
            if (e.key === 'Escape') {
                e.preventDefault();
                onClose();
                triggerRef?.current?.focus();
            }
        };
        window.addEventListener('keydown', handleKeyDown, true);
        return () => window.removeEventListener('keydown', handleKeyDown, true);
    }, [isOpen, onClose, triggerRef]);

    const handleMenuKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
        if (
            e.key !== 'ArrowDown' &&
            e.key !== 'ArrowUp' &&
            e.key !== 'Home' &&
            e.key !== 'End'
        ) {
            return;
        }
        const items = Array.from(
            e.currentTarget.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)'),
        );
        if (items.length === 0) return;

        e.preventDefault();
        const currentIndex = items.indexOf(document.activeElement as HTMLButtonElement);
        let nextIndex = 0;

        if (e.key === 'ArrowDown') {
            nextIndex = currentIndex === -1 ? 0 : (currentIndex + 1) % items.length;
        } else if (e.key === 'ArrowUp') {
            nextIndex = currentIndex <= 0 ? items.length - 1 : currentIndex - 1;
        } else if (e.key === 'Home') {
            nextIndex = 0;
        } else if (e.key === 'End') {
            nextIndex = items.length - 1;
        }

        items[nextIndex]?.focus();
    };

    const menuVariants = reduceMotion
        ? {
              hidden: { opacity: 0 },
              visible: { opacity: 1, transition: { duration: 0 } },
              exit: { opacity: 0, transition: { duration: 0 } },
          }
        : {
              hidden: {
                  opacity: 0,
                  scale: 0.94,
                  y: 6,
                  transformOrigin: 'bottom left',
              },
              visible: {
                  opacity: 1,
                  scale: 1,
                  y: 0,
                  transition: M3Spring.standard,
              },
              exit: {
                  opacity: 0,
                  scale: 0.94,
                  y: 6,
                  transition: { duration: M3Duration.short2 },
              },
          };

    const options: MenuOption[] = [
        {
            icon: <ImageIcon className="w-4 h-4" aria-hidden="true" />,
            label: 'Galleria foto',
            description: 'Scegli dalla libreria del tuo telefono',
            onClick: () => {
                onClose();
                onGalleryPhotoClick();
            },
        },
        {
            icon: <Camera className="w-4 h-4" aria-hidden="true" />,
            label: 'Scatta foto',
            description: 'Apri la fotocamera',
            onClick: () => {
                onClose();
                onCameraClick();
            },
        },
        {
            icon: <Video className="w-4 h-4" aria-hidden="true" />,
            label: 'Registra video',
            description: 'Fino a 60 secondi',
            onClick: () => {
                onClose();
                onVideoClick();
            },
        },
        {
            icon: <FileText className="w-4 h-4" aria-hidden="true" />,
            label: 'Documento PDF',
            description: 'Planimetria o preventivo',
            onClick: () => {
                onClose();
                onDocumentClick();
            },
        },
        {
            icon: <Cloud className="w-4 h-4" aria-hidden="true" />,
            label: 'Google Drive / iCloud',
            description: 'Foto, video o PDF dal cloud',
            onClick: () => {
                onClose();
                onCloudClick();
            },
        },
    ];

    return (
        <AnimatePresence>
            {isOpen && (
                <motion.div
                    ref={menuRef}
                    variants={menuVariants}
                    initial="hidden"
                    animate="visible"
                    exit="exit"
                    onKeyDown={handleMenuKeyDown}
                    className={cn(
                        'absolute bottom-full left-0 mb-3 z-50 min-w-[260px] max-w-[calc(100vw-2rem)]',
                        'bg-surface',
                        'border border-line shadow-2',
                        'rounded-2xl overflow-hidden flex flex-col py-1',
                    )}
                    role="menu"
                    aria-orientation="vertical"
                    aria-label="Allega file"
                >
                    {/* Header */}
                    <div className="px-4 py-2 text-[11px] font-semibold text-primary-ink uppercase tracking-widest border-b border-line mb-1">
                        Allega
                    </div>

                    {options.map((opt) => (
                        <button
                            key={opt.label}
                            type="button"
                            onClick={opt.onClick}
                            className="flex items-center gap-3 px-4 py-3 text-left hover:bg-primary-subtle active:bg-primary-subtle focus-visible:outline-hidden focus-visible:bg-primary-subtle focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring transition-colors group w-full cursor-pointer touch-manipulation select-none"
                            role="menuitem"
                        >
                            <div className="p-2 bg-primary-subtle rounded-full text-primary-ink group-hover:bg-primary group-hover:text-on-primary transition-colors shrink-0">
                                {opt.icon}
                            </div>
                            <div className="flex flex-col min-w-0">
                                <span className="text-sm font-medium text-ink leading-tight">
                                    {opt.label}
                                </span>
                                <span className="text-xs text-ink-subtle leading-tight mt-0.5 truncate">
                                    {opt.description}
                                </span>
                            </div>
                        </button>
                    ))}
                </motion.div>
            )}
        </AnimatePresence>
    );
}
