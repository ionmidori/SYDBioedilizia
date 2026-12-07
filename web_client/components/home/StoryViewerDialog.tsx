'use client';

import { useEffect, useId, useRef, type ReactElement } from 'react';
import { ArrowUpRight, ChevronLeft, ChevronRight, X } from 'lucide-react';
import type { SocialLink } from '@/lib/company-info/social';
import { cn } from '@/lib/utils';

export interface StorySlide {
  readonly id: string;
  readonly label: string;
  readonly title: string;
  readonly subtitle: string;
  readonly imageSrc: string;
  readonly imageAlt: string;
  readonly description: string;
}

export interface StoryViewerDialogProps {
  slides: readonly StorySlide[];
  activeIndex: number;
  instagram: SocialLink | null;
  onClose: () => void;
  onNavigate: (nextIndex: number) => void;
}

/**
 * Full-screen photo-only architectural story viewer.
 * Supports Escape / ArrowLeft / ArrowRight navigation, restores focus on close,
 * and omits inert video controls (no Play/Pause or Mute when photo-only).
 */
export function StoryViewerDialog({
  slides,
  activeIndex,
  instagram,
  onClose,
  onNavigate,
}: StoryViewerDialogProps): ReactElement {
  const titleId = useId();
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  const safeIndex = Math.max(0, Math.min(slides.length - 1, activeIndex));
  const slide = slides[safeIndex];
  const hasPrev = safeIndex > 0;
  const hasNext = safeIndex < slides.length - 1;

  useEffect(() => {
    previousFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeButtonRef.current?.focus();

    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    return () => {
      document.body.style.overflow = prevOverflow;
      previousFocusRef.current?.focus();
    };
  }, []);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        onClose();
      } else if (event.key === 'ArrowRight' && hasNext) {
        event.preventDefault();
        onNavigate(safeIndex + 1);
      } else if (event.key === 'ArrowLeft' && hasPrev) {
        event.preventDefault();
        onNavigate(safeIndex - 1);
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [hasNext, hasPrev, onClose, onNavigate, safeIndex]);

  if (!slide) {
    return <></>;
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      className="surface-inverse fixed inset-0 z-50 flex items-center justify-center bg-shade/95 p-0 sm:p-6"
    >
      {/* Backdrop dismiss */}
      <button
        type="button"
        aria-label="Chiudi finestra storie"
        onClick={onClose}
        tabIndex={-1}
        className="absolute inset-0 h-full w-full cursor-default"
      />

      <div className="relative z-10 flex h-[100dvh] w-full max-w-md flex-col overflow-clip bg-shade sm:h-[88dvh] sm:max-h-[820px] sm:border sm:border-line">
        {/* Top hairline progress segments */}
        <div
          aria-hidden="true"
          className="absolute inset-x-4 top-4 z-20 flex items-center gap-1.5"
        >
          {slides.map((item, idx) => (
            <span
              key={item.id}
              className="h-0.5 flex-1 overflow-hidden bg-line"
            >
              <span
                className={cn(
                  'block h-full w-full origin-left bg-on-scrim transition-transform duration-300 motion-reduce:transition-none',
                  idx <= safeIndex ? 'scale-x-100' : 'scale-x-0',
                )}
              />
            </span>
          ))}
        </div>

        {/* Header controls */}
        <div className="absolute inset-x-4 top-8 z-20 flex items-center justify-between gap-3">
          <div className="min-w-0">
            <h2
              id={titleId}
              className="truncate font-serif text-lg font-normal text-on-scrim"
            >
              {slide.title}
            </h2>
            {slide.subtitle && (
              <p className="truncate text-xs text-ink-muted">{slide.subtitle}</p>
            )}
          </div>

          <button
            ref={closeButtonRef}
            type="button"
            onClick={onClose}
            aria-label="Chiudi"
            className="inline-flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-full bg-scrim text-on-scrim transition-colors [@media(hover:hover)]:hover:bg-primary cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        </div>

        {/* Full-bleed real project photograph */}
        <div className="relative flex-1 bg-shade">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={slide.imageSrc}
            alt={slide.imageAlt}
            className="h-full w-full object-cover"
          />

          {/* Top & bottom contrast scrims for legible controls and caption */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-x-0 top-0 h-28 bg-gradient-to-b from-shade/85 to-transparent"
          />
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-x-0 bottom-0 h-56 bg-gradient-to-t from-shade/95 via-shade/60 to-transparent"
          />

          {/* Prev / Next touch-safe controls */}
          {slides.length > 1 && (
            <div className="pointer-events-none absolute inset-x-3 top-1/2 z-20 flex -translate-y-1/2 items-center justify-between">
              <button
                type="button"
                onClick={() => hasPrev && onNavigate(safeIndex - 1)}
                disabled={!hasPrev}
                aria-label="Storia precedente"
                className="pointer-events-auto inline-flex min-h-11 min-w-11 items-center justify-center rounded-full bg-scrim text-on-scrim transition-opacity disabled:opacity-30 cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
              >
                <ChevronLeft className="h-5 w-5" aria-hidden="true" />
              </button>

              <button
                type="button"
                onClick={() => hasNext && onNavigate(safeIndex + 1)}
                disabled={!hasNext}
                aria-label="Storia successiva"
                className="pointer-events-auto inline-flex min-h-11 min-w-11 items-center justify-center rounded-full bg-scrim text-on-scrim transition-opacity disabled:opacity-30 cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
              >
                <ChevronRight className="h-5 w-5" aria-hidden="true" />
              </button>
            </div>
          )}
        </div>

        {/* Bottom caption + real Instagram profile CTA */}
        <div className="absolute inset-x-0 bottom-0 z-20 p-5 pb-[max(1.25rem,env(safe-area-inset-bottom))]">
          <p className="text-sm font-light leading-relaxed text-on-scrim">
            {slide.description}
          </p>

          <div className="mt-4 flex items-center justify-between gap-4 border-t border-line pt-3">
            <span className="text-xs tabular-nums text-ink-muted">
              {safeIndex + 1} / {slides.length}
            </span>

            {instagram && (
              <a
                href={instagram.url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex min-h-11 items-center gap-1.5 text-sm font-medium text-on-scrim underline-offset-4 [@media(hover:hover)]:hover:underline focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
              >
                <span>Segui su Instagram</span>
                <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
              </a>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
