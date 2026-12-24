import React from 'react';
import Image from 'next/image';
import { Minimize2 } from 'lucide-react';

interface ImagePreviewProps {
    src: string;
    alt?: string;
    onClick: (url: string) => void;
    className?: string;
    /** Shown over the image, e.g. the AI label of a render. */
    badge?: React.ReactNode;
}

/**
 * Reusable image preview component with hover overlay
 * ✅ BUG FIX #14: Refactored duplicated image rendering logic
 */
export function ImagePreview({ src, alt = 'Generated image', onClick, className = '', badge }: ImagePreviewProps) {
    return (
        <span
            className={`group relative mt-2 cursor-pointer overflow-hidden rounded-lg border border-on-scrim/10 block ${className}`}
            onClick={() => onClick(src)}
        >
            <Image
                src={src}
                alt={alt}
                width={0}
                height={0}
                sizes="100vw"
                className="w-full h-auto transition-transform hover:scale-105"
            />
            <span className="absolute inset-0 bg-shade/40 opacity-0 group-hover:opacity-100 transition-opacity flex items-center justify-center">
                <span className="text-xs text-on-scrim font-medium bg-shade/60 px-3 py-1.5 rounded-full backdrop-blur-sm border border-on-scrim/20 flex items-center gap-1">
                    <Minimize2 className="w-3 h-3 rotate-45" /> Espandi
                </span>
            </span>
            {badge && <span className="absolute bottom-2 left-2 right-2 flex">{badge}</span>}
        </span>
    );
}
