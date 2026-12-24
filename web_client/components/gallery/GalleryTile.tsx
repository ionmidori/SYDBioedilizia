/* eslint-disable @next/next/no-img-element */
'use client';

import React from 'react';
import { motion } from 'framer-motion';
import { Trash2 } from 'lucide-react';
import { AiImageLabel } from '@/components/ui/ai-image-label';
import { M3Spring } from '@/lib/m3-motion';
import { cn } from '@/lib/utils';

export interface GalleryTileItem {
    id: string;
    url: string;
    thumbnail?: string;
    title?: string;
    type: 'image' | 'render' | 'video' | 'quote';
}

interface GalleryTileProps {
    item: GalleryTileItem;
    index: number;
    onOpen: () => void;
    onDelete?: () => void;
    /** Hover ring shared across the grid (virtualized grid only). */
    hovered?: boolean;
    onHoverChange?: (hovered: boolean) => void;
}

/**
 * One file of a gallery: a button that opens it and, beside it (never inside it: axe
 * nested-interactive), a delete button shown on hover or keyboard focus.
 */
export function GalleryTile({ item, index, onOpen, onDelete, hovered = false, onHoverChange }: GalleryTileProps) {
    return (
        <motion.div
            initial={{ opacity: 0, scale: 0.9 }}
            whileInView={{ opacity: 1, scale: 1 }}
            transition={M3Spring.standard}
            whileHover={{ scale: 1.05 }}
            whileTap={{ scale: 0.95 }}
            onMouseEnter={() => onHoverChange?.(true)}
            onMouseLeave={() => onHoverChange?.(false)}
            className="relative w-full aspect-square rounded-2xl overflow-hidden group bg-canvas/30 border border-line hover:border-line transition-all duration-300"
        >
            <button
                type="button"
                onClick={onOpen}
                aria-label={`Apri ${item.title || 'immagine'}`}
                className="absolute inset-0 block w-full h-full cursor-pointer rounded-2xl focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset"
            >
                {/* Image or Placeholder */}
                {(item.type === 'image' || item.type === 'render') ? (
                    <img
                        src={item.thumbnail || item.url}
                        alt=""
                        className="w-full h-full object-cover group-hover:scale-110 transition-transform duration-500 select-none"
                        loading="lazy"
                        decoding="async"
                    />
                ) : (
                    <span className="w-full h-full flex items-center justify-center bg-gradient-to-br from-canvas via-canvas/80 to-canvas/60">
                        <span className="text-accent-ink text-xs font-bold uppercase tracking-widest">
                            {item.type === 'quote' ? 'PDF' : item.type.toUpperCase()}
                        </span>
                    </span>
                )}

                {/* Hover Overlay */}
                <span aria-hidden="true" className={cn("absolute inset-0 bg-gradient-to-t from-shade/70 via-shade/20 to-transparent opacity-0 group-hover:opacity-100 transition-opacity duration-300 flex items-end p-3", item.type === 'render' && "pb-10")}>
                    <span className="text-on-scrim text-xs font-bold truncate pr-8">
                        {item.title || `${item.type} ${index + 1}`}
                    </span>
                </span>
            </button>

            {item.type === 'render' && <AiImageLabel className="absolute bottom-2 left-2 z-10 max-w-[calc(100%-1rem)]" />}

            {/* Delete Button (Hover, or keyboard focus) */}
            {onDelete && (
                <button
                    type="button"
                    onClick={onDelete}
                    aria-label={`Elimina ${item.title || 'file'}`}
                    className="absolute top-2 left-2 z-20 p-2 bg-danger hover:bg-danger text-on-scrim rounded-full opacity-0 group-hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring transition-opacity backdrop-blur-md"
                    title="Elimina"
                >
                    <Trash2 aria-hidden="true" className="w-3.5 h-3.5" />
                </button>
            )}

            {/* Type Badge */}
            <div aria-hidden="true" className="pointer-events-none absolute top-2 right-2 px-2 py-1 bg-accent-subtle text-accent-ink text-[8px] font-bold uppercase tracking-wider rounded-full backdrop-blur-sm border border-line z-10">
                {item.type === 'quote' ? 'PDF' : item.type.substring(0, 3).toUpperCase()}
            </div>

            {/* Hover Focus Ring */}
            {hovered && (
                <motion.div
                    layoutId="focus-ring"
                    className="absolute inset-0 border-2 border-accent rounded-2xl pointer-events-none"
                    transition={M3Spring.expressive}
                />
            )}
        </motion.div>
    );
}
