"use client";

/**
 * FilePreviewItem - Unified Preview Component for Uploads.
 *
 * Displays a preview with:
 * - Image thumbnails (via blob URL)
 * - Video icons (for video files)
 * - Progress overlay during upload
 * - Error state handling
 * - Cancel/Remove button
 *
 * Uses the new `UploadItem` type from `useUpload` hook.
 */
import React from 'react';
import Image from 'next/image';
import { motion, useReducedMotion } from 'framer-motion';
import { M3Duration } from '@/lib/m3-motion';
import { cn } from '@/lib/utils';
import { X, Loader2, FileVideo, FileText, AlertCircle, RefreshCw, Image as ImageIcon } from 'lucide-react';
import type { UploadItem, UploadStatus } from '@/types/media';

interface FilePreviewItemProps {
    /** The upload item state */
    item: UploadItem;
    /** Callback to remove/cancel this item */
    onRemove: (id: string) => void;
    /** Callback to retry a failed upload */
    onRetry?: (id: string) => void;
    /** Optional: Size variant */
    size?: 'sm' | 'md' | 'lg';
    /** Optional: Hide remove button */
    hideRemove?: boolean;
}

const sizeClasses = {
    sm: 'w-16 h-16',
    md: 'w-20 h-20',
    lg: 'w-24 h-24',
};

/**
 * Returns status-specific UI elements.
 */
function getStatusInfo(status: UploadStatus, reduceMotion: boolean): {
    showOverlay: boolean;
    showProgress: boolean;
    overlayColor: string;
    icon?: React.ReactNode;
} {
    switch (status) {
        case 'compressing':
            return {
                showOverlay: true,
                showProgress: false,
                overlayColor: 'bg-shade/60',
                icon: <Loader2 className={cn('w-4 h-4 text-primary-ink', !reduceMotion && 'animate-spin')} />,
            };
        case 'uploading':
            return {
                showOverlay: true,
                showProgress: true,
                overlayColor: 'bg-shade/60',
                icon: <Loader2 className={cn('w-4 h-4 text-on-scrim', !reduceMotion && 'animate-spin')} />,
            };
        case 'error':
            return {
                showOverlay: true,
                showProgress: false,
                overlayColor: 'bg-danger',
                icon: <AlertCircle className="w-4 h-4 text-on-scrim" />,
            };
        case 'success':
        case 'idle':
        default:
            return {
                showOverlay: false,
                showProgress: false,
                overlayColor: '',
            };
    }
}

export function FilePreviewItem({
    item,
    onRemove,
    onRetry,
    size = 'md',
    hideRemove = false,
}: FilePreviewItemProps) {
    const isImage = item.file.type.startsWith('image/');
    const isVideo = item.file.type.startsWith('video/');
    const isPdf = item.file.type === 'application/pdf';
    const reduceMotion = useReducedMotion() ?? false;
    const statusInfo = getStatusInfo(item.status, reduceMotion);

    const handleRemove = (e: React.MouseEvent) => {
        e.stopPropagation();
        onRemove(item.id);
    };

    const handleRetry = (e: React.MouseEvent) => {
        e.stopPropagation();
        onRetry?.(item.id);
    };

    return (
        <motion.div
            initial={reduceMotion ? { opacity: 0 } : { opacity: 0, scale: 0.9 }}
            animate={{ opacity: 1, scale: 1 }}
            exit={reduceMotion ? { opacity: 0 } : { opacity: 0, scale: 0.9 }}
            transition={{ duration: reduceMotion ? 0 : M3Duration.medium1 }}
            // Upload state is otherwise conveyed only by a spinner/overlay colour;
            // exposing it lets E2E await a state instead of racing an animation.
            data-testid="file-preview"
            data-upload-status={item.status}
            className={cn(
                'relative group shrink-0 rounded-lg overflow-hidden border shadow-lg',
                sizeClasses[size],
                item.status === 'error'
                    ? 'border-danger/50'
                    : 'border-line',
                'bg-canvas/50'
            )}
            role="listitem"
            aria-label={`File: ${item.file.name}`}
        >
            {/* Preview Content */}
            {isImage && item.previewUrl && (
                <div className="relative w-full h-full">
                    <Image
                        src={item.previewUrl}
                        alt={`Anteprima: ${item.file.name}`}
                        fill
                        className={cn(
                            'object-cover transition-opacity',
                            statusInfo.showOverlay ? 'opacity-60' : 'opacity-100'
                        )}
                        sizes="80px"
                        unoptimized
                    />
                </div>
            )}

            {isVideo && (
                <div className="w-full h-full flex items-center justify-center bg-canvas">
                    <FileVideo className="w-8 h-8 text-primary-ink" />
                </div>
            )}

            {isPdf && (
                <div
                    data-testid="pdf-preview"
                    className="w-full h-full flex flex-col items-center justify-center gap-1 p-1.5 bg-canvas"
                >
                    <FileText className="w-6 h-6 text-primary-ink shrink-0" />
                    <span className="text-[10px] font-medium text-ink truncate max-w-full px-1">
                        {item.file.name}
                    </span>
                </div>
            )}

            {/* Fallback for other file types or rejected images without preview */}
            {((isImage && !item.previewUrl) || (!isImage && !isVideo && !isPdf)) && (
                <div className="w-full h-full flex items-center justify-center bg-canvas">
                    <ImageIcon className="w-6 h-6 text-ink-subtle" />
                </div>
            )}

            {/* Status Overlay */}
            {statusInfo.showOverlay && (
                <div
                    className={cn(
                        'absolute inset-0 flex flex-col items-center justify-center gap-1 p-1',
                        statusInfo.overlayColor
                    )}
                    role="progressbar"
                    aria-valuenow={item.progress}
                    aria-valuemin={0}
                    aria-valuemax={100}
                >
                    {statusInfo.icon}

                    {/* Progress Bar */}
                    {statusInfo.showProgress && item.progress > 0 && (
                        <div className="w-full max-w-[80%] bg-on-scrim/20 h-1 rounded-full overflow-hidden">
                            <motion.div
                                className="h-full bg-primary"
                                initial={{ width: 0 }}
                                animate={{ width: `${item.progress}%` }}
                                transition={{ duration: 0.3 }}
                            />
                        </div>
                    )}

                    {/* Compressing label */}
                    {item.status === 'compressing' && (
                        <span className="text-[11px] text-primary-ink font-medium">
                            {item.file.type.startsWith('video/') ? 'Preparo il video…' : 'Compressione...'}
                        </span>
                    )}

                    {/* Short label (the full reason is shown by UploadErrorNotice,
                        which has room for it) and retry, only when it can help */}
                    {item.status === 'error' && (
                        <>
                            <span title={item.error} className="text-[11px] text-on-scrim font-bold">
                                Non riuscito
                            </span>
                            {onRetry && item.retryable !== false && (
                                <button
                                    type="button"
                                    onClick={handleRetry}
                                    className={cn(
                                        'mt-1 w-6 h-6 inline-flex items-center justify-center rounded-full',
                                        'bg-on-scrim/20 hover:bg-on-scrim/40 transition-colors touch-manipulation select-none',
                                        'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring'
                                    )}
                                    aria-label="Riprova il caricamento"
                                >
                                    <RefreshCw className="w-3 h-3 text-on-scrim" />
                                </button>
                            )}
                        </>
                    )}
                </div>
            )}

            {/* Remove/Cancel Button */}
            {!hideRemove && (
                <button
                    type="button"
                    className={cn(
                        'absolute top-0.5 right-0.5 w-6 h-6 rounded-full flex items-center justify-center text-on-scrim z-10',
                        'bg-shade/50 hover:bg-shade/80 transition-[opacity,background-color] touch-manipulation select-none',
                        'opacity-80 group-hover:opacity-100 focus-visible:opacity-100',
                        'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring'
                    )}
                    onClick={handleRemove}
                    aria-label={
                        item.status === 'uploading'
                            ? `Annulla caricamento: ${item.file.name}`
                            : `Rimuovi file: ${item.file.name}`
                    }
                >
                    <X className="w-3 h-3" />
                </button>
            )}

            {/* Success Indicator */}
            {item.status === 'success' && (
                <div className="absolute bottom-0.5 right-0.5 w-4 h-4 bg-success rounded-full flex items-center justify-center">
                    <svg
                        className="w-2.5 h-2.5 text-on-scrim"
                        fill="none"
                        viewBox="0 0 24 24"
                        stroke="currentColor"
                        strokeWidth={3}
                    >
                        <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
                    </svg>
                </div>
            )}
        </motion.div>
    );
}
