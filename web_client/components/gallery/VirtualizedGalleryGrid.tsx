/* eslint-disable @typescript-eslint/no-unused-vars */
'use client';

import React, { useState, useEffect, useRef } from 'react';
import { Grid, type CellComponentProps } from 'react-window';
import { cn } from '@/lib/utils';
import { GalleryTile } from './GalleryTile';

interface GalleryItem {
    id: string;
    url: string;
    thumbnail?: string;
    title?: string;
    type: 'image' | 'render' | 'video' | 'quote';
}

interface VirtualizedGalleryGridProps {
    items: GalleryItem[];
    onItemClick: (item: GalleryItem, index: number) => void;
    onDeleteClick?: (item: GalleryItem) => void;
    columnCount?: number;
    gap?: number;
    itemAspectRatio?: number;
}

/**
 * Per-cell props passed to react-window v2's `cellComponent` via `cellProps`.
 * (v2 replaced v1's render-prop closure with a stable component + explicit props.)
 */
type GalleryCellData = {
    items: GalleryItem[];
    columnCount: number;
    onItemClick: (item: GalleryItem, index: number) => void;
    onDeleteClick?: (item: GalleryItem) => void;
    hoveredId: string | null;
    setHoveredId: (id: string | null) => void;
};

/**
 * Stable cell renderer for react-window v2 `<Grid>`.
 * Receives grid coordinates + `ariaAttributes` from the Grid, and gallery data
 * through `cellProps`. Uses the resolved `columnCount` (the value the Grid is
 * laid out with) so the flattened item index always matches the rendered layout.
 */
function GalleryCell({
    ariaAttributes,
    columnIndex,
    rowIndex,
    style,
    items,
    columnCount,
    onItemClick,
    onDeleteClick,
    hoveredId,
    setHoveredId,
}: CellComponentProps<GalleryCellData>) {
    const itemIndex = rowIndex * columnCount + columnIndex;
    const item = items[itemIndex];

    if (!item) return null;

    return (
        <div style={style} className="flex items-center justify-center p-[8px]" {...ariaAttributes}>
            <GalleryTile
                item={item}
                index={itemIndex}
                onOpen={() => onItemClick(item, itemIndex)}
                onDelete={onDeleteClick && (() => onDeleteClick(item))}
                hovered={hoveredId === item.id}
                onHoverChange={(hovered) => setHoveredId(hovered ? item.id : null)}
            />
        </div>
    );
}

/**
 * VirtualizedGalleryGrid - High-performance grid for 100+ images
 *
 * Uses react-window for:
 * - 📱 Responsive columns (auto-calculated)
 * - ⚡ Virtual scrolling (only renders visible items)
 * - 🎨 Smooth transitions and hover effects
 * - ♿ Keyboard navigation support
 */
export function VirtualizedGalleryGrid({
    items,
    onItemClick,
    onDeleteClick,
    columnCount: defaultColumnCount,
    gap = 16,
    itemAspectRatio = 1,
}: VirtualizedGalleryGridProps) {
    const [hoveredId, setHoveredId] = useState<string | null>(null);
    const [dimensions, setDimensions] = useState({ width: 0, height: 0 });
    const containerRef = useRef<HTMLDivElement>(null);

    // Handle resize
    useEffect(() => {
        const container = containerRef.current;
        if (!container) return;

        const updateDimensions = () => {
            setDimensions({
                width: container.clientWidth,
                height: container.clientHeight,
            });
        };

        updateDimensions();
        const observer = new ResizeObserver(updateDimensions);
        observer.observe(container);

        return () => observer.disconnect();
    }, []);

    if (items.length === 0) {
        return (
            <div className="flex flex-col items-center justify-center py-24 text-center border border-line rounded-3xl bg-canvas/30 p-12">
                <div className="p-6 bg-accent-subtle rounded-2xl mb-4 inline-block">
                    <svg className="w-12 h-12 text-accent-ink" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M4 16l4.586-4.586a2 2 0 012.828 0L16 16m-2-2l1.586-1.586a2 2 0 012.828 0L20 14m-6-6h.01M6 20h12a2 2 0 002-2V6a2 2 0 00-2-2H6a2 2 0 00-2 2v12a2 2 0 002 2z" />
                    </svg>
                </div>
                <h3 className="text-lg font-bold text-ink-muted mb-2">Nessun File</h3>
                <p className="text-sm text-ink-subtle">I tuoi file appariranno qui</p>
            </div>
        );
    }

    if (dimensions.width === 0) {
        return <div ref={containerRef} className="w-full" style={{ minHeight: 200 }} />;
    }

    // Auto-calculate columns based on width
    const calculatedColumns = Math.max(2, Math.floor((dimensions.width - gap * 2) / (200 + gap)));
    const columnCount = defaultColumnCount || calculatedColumns;
    const itemSize = (dimensions.width - gap * (columnCount + 1)) / columnCount;
    const rowCount = Math.ceil(items.length / columnCount);

    // Calculate exact height needed for all rows
    const exactHeight = rowCount * (itemSize + gap);

    return (
        <div ref={containerRef} className="w-full" style={{ height: exactHeight }} data-no-swipe>
            {dimensions.width > 0 && (
                <Grid
                    cellComponent={GalleryCell}
                    cellProps={{ items, columnCount, onItemClick, onDeleteClick, hoveredId, setHoveredId }}
                    columnCount={columnCount}
                    columnWidth={itemSize + gap}
                    rowCount={rowCount}
                    rowHeight={itemSize + gap}
                    defaultHeight={exactHeight}
                    defaultWidth={dimensions.width}
                    style={{ height: exactHeight, width: dimensions.width }}
                />
            )}
        </div>
    );
}
