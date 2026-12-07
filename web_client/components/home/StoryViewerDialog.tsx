'use client';

import Image from 'next/image';
import { useEffect, type ReactElement, type RefObject } from 'react';
import * as DialogPrimitive from '@radix-ui/react-dialog';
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
  /** Focused on close: the dialog has no Radix trigger to go back to. */
  returnFocusRef: RefObject<HTMLElement | null>;
}

/**
 * Full-screen photo-only architectural story viewer rendered inside a Radix
 * Dialog portal (`z-[200]`/`z-[210]`, above ChatToggleButton/ChatWidget) with
 * keyboard focus trap, sibling inertness, Escape/Arrow navigation, and zero
 * inert video controls.
 */
export function StoryViewerDialog({
  slides,
  activeIndex,
  instagram,
  onClose,
  onNavigate,
  returnFocusRef,
}: StoryViewerDialogProps): ReactElement {
  const safeIndex = Math.max(0, Math.min(slides.length - 1, activeIndex));
  const slide = slides[safeIndex];
  const hasPrev = safeIndex > 0;
  const hasNext = safeIndex < slides.length - 1;

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'ArrowRight' && hasNext) {
        event.preventDefault();
        onNavigate(safeIndex + 1);
      } else if (event.key === 'ArrowLeft' && hasPrev) {
        event.preventDefault();
        onNavigate(safeIndex - 1);
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [hasNext, hasPrev, onNavigate, safeIndex]);

  if (!slide) {
    return <></>;
  }

  return (
    <DialogPrimitive.Root open onOpenChange={(open) => !open && onClose()}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-[200] bg-shade/95" />
        <DialogPrimitive.Content
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            returnFocusRef.current?.focus();
          }}
          className="surface-inverse fixed left-1/2 top-1/2 z-[210] flex h-[100dvh] w-full max-w-md -translate-x-1/2 -translate-y-1/2 flex-col overflow-clip bg-shade focus-visible:outline-hidden sm:h-[88dvh] sm:max-h-[820px] sm:border sm:border-line"
        >
          <DialogPrimitive.Description className="sr-only">
            Storia fotografica dei progetti reali SYD Bioedilizia. Usa le frecce destra e sinistra per navigare o Esc per chiudere.
          </DialogPrimitive.Description>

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
              <DialogPrimitive.Title className="truncate font-serif text-lg font-normal text-on-scrim">
                {slide.title}
              </DialogPrimitive.Title>
              {slide.subtitle && (
                <p className="truncate text-xs text-ink-muted">{slide.subtitle}</p>
              )}
            </div>

            <DialogPrimitive.Close asChild>
              <button
                type="button"
                aria-label="Chiudi"
                className="inline-flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-full bg-scrim text-on-scrim transition-colors [@media(hover:hover)]:hover:bg-primary [@media(hover:hover)]:hover:text-on-primary cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
              >
                <X className="h-5 w-5" aria-hidden="true" />
              </button>
            </DialogPrimitive.Close>
          </div>

          {/* Full-bleed real project photograph */}
          <div className="relative min-h-0 flex-1 overflow-hidden bg-shade">
            <Image
              src={slide.imageSrc}
              alt={slide.imageAlt}
              fill
              sizes="(min-width: 768px) 480px, 100vw"
              className="object-cover"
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
                  className="pointer-events-auto inline-flex min-h-11 min-w-11 items-center justify-center rounded-full bg-scrim text-on-scrim transition-opacity disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <ChevronLeft className="h-5 w-5" aria-hidden="true" />
                </button>

                <button
                  type="button"
                  onClick={() => hasNext && onNavigate(safeIndex + 1)}
                  disabled={!hasNext}
                  aria-label="Storia successiva"
                  className="pointer-events-auto inline-flex min-h-11 min-w-11 items-center justify-center rounded-full bg-scrim text-on-scrim transition-opacity disabled:opacity-30 disabled:cursor-not-allowed cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <ChevronRight className="h-5 w-5" aria-hidden="true" />
                </button>
              </div>
            )}
          </div>

          {/* Bottom caption + real Instagram profile CTA */}
          <div className="absolute inset-x-0 bottom-0 z-20 p-5 pb-[max(1.25rem,env(safe-area-inset-bottom))]">
            <p className="line-clamp-4 text-sm font-light leading-relaxed text-on-scrim">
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
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
