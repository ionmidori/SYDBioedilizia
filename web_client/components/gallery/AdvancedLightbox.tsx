/* eslint-disable @typescript-eslint/no-unused-vars */
'use client';

import React, { useState, useEffect, useCallback, useRef } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { TransformWrapper, TransformComponent, ReactZoomPanPinchRef } from 'react-zoom-pan-pinch';
import { X, ChevronLeft, ChevronRight, RotateCcw, Download, Share2, Info, Maximize2, Trash2, FileText } from 'lucide-react';
import { AiImageLabel } from '@/components/ui/ai-image-label';
import { RenderScopeNote } from '@/components/ui/render-scope-note';
import { M3Spring } from '@/lib/m3-motion';
import { isSafeHttpsUrl } from '@/lib/media-utils';
import { cn } from '@/lib/utils';

interface Image {
    id: string;
    url: string;
    title?: string;
    description?: string;
    type?: string;
    metadata?: Record<string, unknown>;
    }

    export interface AdvancedLightboxProps {
    images: Image[];
    initialIndex?: number;
    isOpen: boolean;
    onClose: () => void;
    onShare?: (imageUrl: string) => Promise<void>;
    onDelete?: (image: Image) => void;
    enableKeyboardShortcuts?: boolean;
    enableSwipeNavigation?: boolean;
}

/**
 * AdvancedLightbox - Enterprise Gallery Experience
 *
 * Features:
 * - 🔍 Pinch-to-zoom + Pan gestures (touch & trackpad)
 * - ⌨️ Keyboard shortcuts (arrows, +/-, ESC, etc.)
 * - 👆 Swipe navigation (mobile-first)
 * - ♿ ARIA accessible modal with focus trap
 * - ⚡ Smooth M3 Expressive animations
 * - 📱 Responsive across all devices
 */
export function AdvancedLightbox({
    images,
    initialIndex = 0,
    isOpen,
    onClose,
    onShare,
    onDelete,
    enableKeyboardShortcuts = true,
    enableSwipeNavigation = true,
}: AdvancedLightboxProps) {
    const [currentIndex, setCurrentIndex] = useState(initialIndex);
    const [showInfo, setShowInfo] = useState(false);
    const [isFullscreen, setIsFullscreen] = useState(false);
    const [touchStart, setTouchStart] = useState<number | null>(null);
    const [isSharing, setIsSharing] = useState(false);
    const containerRef = useRef<HTMLDivElement>(null);
    const transformWrapperRef = useRef<ReactZoomPanPinchRef | null>(null);

    // Navigation (defined before useEffect that references them)
    const handleNext = useCallback(() => {
        setCurrentIndex((prev) => (prev + 1) % images.length);
    }, [images.length]);

    const handlePrevious = useCallback(() => {
        setCurrentIndex((prev) => (prev - 1 + images.length) % images.length);
    }, [images.length]);

    const resetZoom = useCallback(() => {
        transformWrapperRef.current?.resetTransform?.();
    }, []);

    // Sync currentIndex whenever the lightbox opens or initialIndex changes
    useEffect(() => {
        if (!isOpen || images.length === 0) return;
        const clamped = Math.min(Math.max(0, initialIndex), images.length - 1);
        // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional: honor initialIndex when reopening a mounted lightbox
        setCurrentIndex(clamped);
    }, [isOpen, initialIndex, images.length]);

    // Ensure index stays in bounds
    useEffect(() => {
        if (images.length > 0 && currentIndex >= images.length) {
            // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional: clamp the index back in range when the image array shrinks
            setCurrentIndex(images.length - 1);
        }
    }, [images.length, currentIndex]);

    const currentMedia = images[Math.min(currentIndex, Math.max(0, images.length - 1))];
    const isVideo = currentMedia?.type === 'video';
    const isPdf = currentMedia?.type === 'quote';
    const isZoomable = !isVideo && !isPdf;

    // Fullscreen API
    const handleFullscreen = useCallback(async () => {
        try {
            if (!document.fullscreenElement) {
                await containerRef.current?.requestFullscreen?.();
                setIsFullscreen(true);
            } else {
                await document.exitFullscreen();
                setIsFullscreen(false);
            }
        } catch (err) {
            console.error('Fullscreen error:', err);
        }
    }, []);

    // Keyboard shortcuts
    useEffect(() => {
        if (!isOpen || !enableKeyboardShortcuts) return;

        const handleKeyDown = (e: KeyboardEvent) => {
            if (e.key !== 'Escape' && e.target instanceof HTMLMediaElement) {
                return;
            }
            switch (e.key) {
                case 'Escape':
                    e.preventDefault();
                    onClose();
                    break;
                case 'ArrowLeft':
                    e.preventDefault();
                    handlePrevious();
                    break;
                case 'ArrowRight':
                    e.preventDefault();
                    handleNext();
                    break;
                case 'i':
                case 'I':
                    e.preventDefault();
                    setShowInfo(prev => !prev);
                    break;
                case '+':
                case '=':
                    if (!isZoomable) break;
                    e.preventDefault();
                    transformWrapperRef.current?.zoomIn?.();
                    break;
                case '-':
                    if (!isZoomable) break;
                    e.preventDefault();
                    transformWrapperRef.current?.zoomOut?.();
                    break;
                case '0':
                    if (!isZoomable) break;
                    e.preventDefault();
                    transformWrapperRef.current?.resetTransform?.();
                    break;
                case 'f':
                case 'F':
                    e.preventDefault();
                    void handleFullscreen();
                    break;
            }
        };

        window.addEventListener('keydown', handleKeyDown);
        return () => window.removeEventListener('keydown', handleKeyDown);
    }, [isOpen, enableKeyboardShortcuts, isZoomable, onClose, handleNext, handlePrevious, handleFullscreen]);

    // Touch/swipe handling
    const handleTouchStart = (e: React.TouchEvent) => {
        if (!enableSwipeNavigation) return;
        setTouchStart(e.touches[0].clientX);
    };

    const handleTouchMove = (e: React.TouchEvent) => {
        if (!enableSwipeNavigation || touchStart === null) return;

        // 🛡️ Chrome Intervention Fix: Prevent default only if event is cancelable
        if (e.cancelable) {
            // e.preventDefault(); // Optional: only if we want to block scroll
        }
    };

    const handleTouchEnd = (e: React.TouchEvent) => {
        if (!enableSwipeNavigation || touchStart === null) return;

        const touchEnd = e.changedTouches[0].clientX;
        const diff = touchStart - touchEnd;

        // Swipe left -> next, swipe right -> previous
        if (Math.abs(diff) > 50) {
            if (diff > 0) {
                handleNext();
            } else {
                handlePrevious();
            }
        }
        setTouchStart(null);
    };

    // Reset zoom when changing images
    useEffect(() => {
        resetZoom();
    }, [currentIndex, resetZoom]);

    // Derive currentImage after all hooks — safe because index is always in bounds
    const currentImage = currentMedia;

    // Render nothing if no images (after all hooks)
    if (!isOpen || images.length === 0) return null;

    const mediaNoun = isVideo ? 'video' : isPdf ? 'documento' : 'immagine';
    const fallbackTitle = isVideo
        ? `Video ${currentIndex + 1}`
        : isPdf
            ? `Documento ${currentIndex + 1}`
            : `Immagine ${currentIndex + 1}`;
    const displayTitle = currentImage.title === 'Render generated'
        ? 'Rendering Generato'
        : (currentImage.title || fallbackTitle);
    const safeUrl = isSafeHttpsUrl(currentImage.url) ? currentImage.url : null;

    // Share handler
    const handleShare = async () => {
        if (!onShare || !safeUrl) return;
        setIsSharing(true);
        try {
            await onShare(safeUrl);
        } catch (err) {
            console.error('Share error:', err);
        } finally {
            setIsSharing(false);
        }
    };

    // Download handler — uses blob to force download across CORS origins (e.g. Firebase Storage)
    const handleDownload = async () => {
        if (!safeUrl) return;
        try {
            const response = await fetch(safeUrl);
            const blob = await response.blob();
            const blobUrl = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = blobUrl;
            a.download = currentImage.title || `${mediaNoun}-${currentIndex + 1}`;
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
            URL.revokeObjectURL(blobUrl);
        } catch {
            // Fallback: open in new tab if fetch fails
            window.open(safeUrl, '_blank', 'noopener,noreferrer');
        }
    };

    return (
        <motion.div
            ref={containerRef}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={M3Spring.expressive}
            className={cn(
                'fixed inset-0 z-[9999] bg-shade/95 backdrop-blur-2xl',
                'flex flex-col items-center justify-center overflow-hidden',
                isZoomable && 'cursor-grab active:cursor-grabbing'
            )}
            style={{ touchAction: isZoomable ? 'none' : 'auto' }}
            role="dialog"
            aria-label="Visualizzatore file"
            aria-modal="true"
            onTouchStart={handleTouchStart}
            onTouchEnd={handleTouchEnd}
        >
            {/* Header Bar */}
            <div className="absolute top-0 left-0 right-0 z-50 bg-gradient-to-b from-shade/80 to-transparent px-4 py-3 md:px-6 md:py-4">
                <div className="flex items-center justify-between">
                    <div className="flex-1 min-w-0 pr-4">
                        <h2 className="text-on-scrim font-bold text-base md:text-lg truncate tracking-tight">
                            {displayTitle}
                        </h2>
                        <p className="text-on-scrim text-[10px] md:text-xs tracking-[0.2em] uppercase font-bold">
                            {currentIndex + 1} di {images.length}
                        </p>
                        {currentImage.type === 'render' && <AiImageLabel className="mt-1" />}
                    </div>

                    {/* Header Actions */}
                    <div className="flex items-center gap-2 ml-4">
                        <motion.button
                            whileHover={{ scale: 1.1 }}
                            whileTap={{ scale: 0.95 }}
                            onClick={() => setShowInfo(!showInfo)}
                            aria-label="Mostra informazioni"
                            aria-expanded={showInfo}
                            className="p-2 hover:bg-on-scrim/10 rounded-full transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                            title="Info (I)"
                        >
                            <Info className="w-5 h-5 text-on-scrim" />
                        </motion.button>

                        <motion.button
                            whileHover={{ scale: 1.1 }}
                            whileTap={{ scale: 0.95 }}
                            onClick={handleFullscreen}
                            aria-label="Schermo intero"
                            className="p-2 hover:bg-on-scrim/10 rounded-full transition-colors hidden md:block focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                            title="Fullscreen (F)"
                        >
                            <Maximize2 className="w-5 h-5 text-on-scrim" />
                        </motion.button>

                        <motion.button
                            whileHover={{ scale: 1.1 }}
                            whileTap={{ scale: 0.95 }}
                            onClick={onClose}
                            aria-label="Chiudi"
                            className="p-2 hover:bg-on-scrim/10 rounded-full transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                            title="Chiudi (ESC)"
                        >
                            <X className="w-5 h-5 text-on-scrim" />
                        </motion.button>
                    </div>
                </div>
            </div>

            {/* Main Media Area */}
            <div
                className="flex-1 w-full relative h-full flex items-center justify-center overflow-hidden"
                style={{ touchAction: isZoomable ? 'none' : 'auto' }}
            >
                {isVideo ? (
                    <div
                        className="w-full h-full flex items-center justify-center px-4 py-20"
                        style={{ touchAction: 'auto' }}
                        onTouchStart={(e) => e.stopPropagation()}
                        onTouchEnd={(e) => e.stopPropagation()}
                    >
                        {safeUrl ? (
                            <video
                                key={currentImage.id}
                                src={safeUrl}
                                controls
                                playsInline
                                preload="metadata"
                                aria-label={`Video: ${displayTitle}`}
                                className="max-w-[95vw] md:max-w-[90vw] max-h-[80vh] rounded-lg bg-shade focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                            />
                        ) : (
                            <p className="rounded-xl border border-line bg-surface px-4 py-3 text-sm text-ink">
                                Video non disponibile.
                            </p>
                        )}
                    </div>
                ) : isPdf ? (
                    <div
                        className="mx-4 w-full max-w-md rounded-2xl border border-line bg-surface p-6 text-center text-ink shadow-xl"
                        onTouchStart={(e) => e.stopPropagation()}
                        onTouchEnd={(e) => e.stopPropagation()}
                    >
                        <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-accent-subtle text-accent-ink">
                            <FileText aria-hidden="true" className="h-7 w-7" />
                        </div>
                        <h3 className="truncate text-base font-bold text-ink">{displayTitle}</h3>
                        <p className="mt-1 text-sm text-ink-muted">Documento PDF</p>
                        {safeUrl ? (
                            <a
                                href={safeUrl}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="mt-5 inline-flex items-center gap-2 rounded-full bg-accent px-5 py-2.5 text-sm font-bold text-on-accent transition-colors hover:bg-accent/90 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-surface"
                            >
                                <Download aria-hidden="true" className="h-4 w-4" />
                                Apri o scarica
                            </a>
                        ) : (
                            <p className="mt-5 text-sm text-ink-muted">Documento non disponibile.</p>
                        )}
                    </div>
                ) : (
                    <TransformWrapper
                        ref={transformWrapperRef}
                        initialScale={1}
                        minScale={0.8}
                        maxScale={4}
                        centerOnInit
                        wheel={{ step: 0.1 }}
                        panning={{ disabled: false }}
                        pinch={{ disabled: false }}
                        doubleClick={{ disabled: false }}
                    >
                        {({ zoomIn, zoomOut, resetTransform }) => (
                            <TransformComponent
                                wrapperStyle={{ width: "100%", height: "100%" }}
                                wrapperClass="!w-full !h-full flex items-center justify-center"
                                contentClass="!w-full !h-full flex items-center justify-center"
                                contentStyle={{ width: "100%", height: "100%" }}
                            >
                                <motion.img
                                    key={currentIndex}
                                    initial={{ opacity: 0, scale: 0.95 }}
                                    animate={{ opacity: 1, scale: 1 }}
                                    exit={{ opacity: 0, scale: 0.95 }}
                                    transition={M3Spring.standard}
                                    src={safeUrl ?? undefined}
                                    alt={currentImage.title || 'Full screen image view'}
                                    className="max-w-[95vw] md:max-w-[90vw] max-h-[85vh] md:max-h-[90vh] object-contain rounded-lg select-none"
                                    draggable={false}
                                />
                            </TransformComponent>
                        )}
                    </TransformWrapper>
                )}
            </div>

            {/* Navigation Arrows */}
            {images.length > 1 && (
                <>
                    <motion.button
                        whileHover={{ scale: 1.1, x: -4 }}
                        whileTap={{ scale: 0.95 }}
                        onClick={handlePrevious}
                        aria-label="Immagine precedente"
                        className={cn(
                            'absolute left-4 top-1/2 -translate-y-1/2 z-40',
                            'p-3 rounded-full bg-on-scrim/10 hover:bg-on-scrim/20',
                            'transition-colors backdrop-blur-md border border-on-scrim/10',
                            'hidden sm:flex items-center justify-center focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring'
                        )}
                        title="Precedente (←)"
                    >
                        <ChevronLeft className="w-6 h-6 text-on-scrim" />
                    </motion.button>

                    <motion.button
                        whileHover={{ scale: 1.1, x: 4 }}
                        whileTap={{ scale: 0.95 }}
                        onClick={handleNext}
                        aria-label="Immagine successiva"
                        className={cn(
                            'absolute right-4 top-1/2 -translate-y-1/2 z-40',
                            'p-3 rounded-full bg-on-scrim/10 hover:bg-on-scrim/20',
                            'transition-colors backdrop-blur-md border border-on-scrim/10',
                            'hidden sm:flex items-center justify-center focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring'
                        )}
                        title="Successiva (→)"
                    >
                        <ChevronRight className="w-6 h-6 text-on-scrim" />
                    </motion.button>
                </>
            )}

            {/* Bottom Controls Bar */}
            <div className="absolute bottom-0 left-0 right-0 z-50 bg-gradient-to-t from-shade/80 to-transparent px-4 py-4 md:px-6 md:py-6">
                {currentImage.type === 'render' && <RenderScopeNote className="mb-3 text-center text-on-scrim" />}
                <div className="flex items-center justify-between gap-4">
                    {/* Zoom Controls (images and renders only) */}
                    {isZoomable && (
                        <div className="flex items-center gap-1.5 bg-on-scrim/5 backdrop-blur-md border border-on-scrim/10 rounded-full p-1">
                            <motion.button
                                whileHover={{ scale: 1.1 }}
                                whileTap={{ scale: 0.9 }}
                                onClick={() => transformWrapperRef.current?.zoomOut?.()}
                                className="w-8 h-8 flex items-center justify-center bg-on-scrim/10 hover:bg-on-scrim/20 rounded-full text-on-scrim text-lg font-light transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                                title="Zoom out (-)"
                                aria-label="Riduci zoom"
                            >
                                −
                            </motion.button>
                            <span className="text-on-scrim text-[10px] uppercase tracking-wider font-bold px-2 hidden sm:block">Zoom</span>
                            <motion.button
                                whileHover={{ scale: 1.1 }}
                                whileTap={{ scale: 0.9 }}
                                onClick={() => transformWrapperRef.current?.zoomIn?.()}
                                className="w-8 h-8 flex items-center justify-center bg-on-scrim/10 hover:bg-on-scrim/20 rounded-full text-on-scrim text-lg font-light transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                                title="Zoom in (+)"
                                aria-label="Aumenta zoom"
                            >
                                +
                            </motion.button>
                            <div className="w-[1px] h-4 bg-on-scrim/10 mx-1" />
                            <motion.button
                                whileHover={{ scale: 1.1 }}
                                whileTap={{ scale: 0.9 }}
                                onClick={() => transformWrapperRef.current?.resetTransform?.()}
                                className="w-8 h-8 flex items-center justify-center bg-on-scrim/10 hover:bg-on-scrim/20 rounded-full text-on-scrim transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                                title="Reset (0)"
                                aria-label="Ripristina zoom"
                            >
                                <RotateCcw className="w-3.5 h-3.5" />
                            </motion.button>
                        </div>
                    )}

                    {/* Spacer */}
                    <div className="flex-1" />

                    {/* Action Buttons */}
                    <div className="flex items-center gap-2">
                        {onDelete && (
                            <motion.button
                                whileHover={{ scale: 1.05 }}
                                whileTap={{ scale: 0.95 }}
                                onClick={() => onDelete(currentImage)}
                                className="px-4 py-2 bg-danger-subtle hover:bg-danger-subtle border border-danger/20 text-danger-ink rounded-full text-sm font-bold transition-colors mr-2 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                                title="Elimina"
                                aria-label={`Elimina ${mediaNoun}`}
                            >
                                <Trash2 className="w-4 h-4" />
                            </motion.button>
                        )}
                        {onShare && (
                            <motion.button
                                whileHover={{ scale: 1.05 }}
                                whileTap={{ scale: 0.95 }}
                                onClick={handleShare}
                                disabled={isSharing}
                                className="px-4 py-2 bg-on-scrim/10 hover:bg-on-scrim/20 rounded-full text-on-scrim text-sm font-bold transition-colors disabled:opacity-50 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                                title="Condividi"
                                aria-label={`Condividi ${mediaNoun}`}
                            >
                                <Share2 className="w-4 h-4" />
                            </motion.button>
                        )}

                        <motion.button
                            whileHover={{ scale: 1.05 }}
                            whileTap={{ scale: 0.95 }}
                            onClick={handleDownload}
                            className="px-4 py-2 bg-accent hover:bg-accent/80 text-on-accent rounded-full text-sm font-bold transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                            title="Scarica"
                            aria-label={`Scarica ${mediaNoun}`}
                        >
                            <Download className="w-4 h-4" />
                        </motion.button>
                    </div>
                </div>

                {/* Keyboard Shortcuts Hint */}
                {enableKeyboardShortcuts && (
                    <div className="mt-3 text-[10px] text-on-scrim text-center space-y-1 hidden md:block">
                        <p>
                            {isZoomable
                                ? 'Scorciatoie: ← → Naviga · + − Zoom · 0 Reset · I Info · F Fullscreen · ESC Chiudi'
                                : 'Scorciatoie: ← → Naviga · I Info · F Fullscreen · ESC Chiudi'}
                        </p>
                    </div>
                )}
            </div>

            {/* Info Panel */}
            <AnimatePresence>
                {showInfo && currentImage.metadata && (
                    <motion.div
                        initial={{ opacity: 0, x: 20 }}
                        animate={{ opacity: 1, x: 0 }}
                        exit={{ opacity: 0, x: 20 }}
                        transition={M3Spring.standard}
                        className="absolute top-20 right-4 z-40 bg-shade/80 backdrop-blur-xl border border-on-scrim/10 rounded-xl p-4 max-w-xs"
                    >
                        <h3 className="text-on-scrim font-bold text-sm mb-3">
                            {isVideo ? 'Info Video' : isPdf ? 'Info Documento' : 'Info Immagine'}
                        </h3>
                        <div className="space-y-2 text-xs text-on-scrim">
                            {Object.entries(currentImage.metadata).map(([key, value]) => (
                                <div key={key}>
                                    <span className="font-bold text-on-scrim">{key}:</span> {String(value)}
                                </div>
                            ))}
                        </div>
                    </motion.div>
                )}
            </AnimatePresence>
        </motion.div>
    );
}
