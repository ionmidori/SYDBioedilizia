'use client';

import { useEffect, useId, useMemo, useRef, useState, type ReactElement } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import type { SocialLink } from '@/lib/company-info/social';
import type { PortfolioItem } from '@/lib/portfolio';
import { triggerHaptic } from '@/lib/haptics';
import { M3EasingFM } from '@/lib/m3-motion';
import { StoryViewerDialog, type StorySlide } from './StoryViewerDialog';

export interface CantiereStoriesProps {
  instagram: SocialLink | null;
  projects: readonly (PortfolioItem & { isExample?: boolean })[];
  variant?: 'strip' | 'compact' | 'notch';
}

const MAX_HIGHLIGHT_STORIES = 4;
const MAX_NOTCH_TOTAL_ITEMS = 3;

function InstagramGlyph({ className }: { className: string }): ReactElement {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      <rect width="20" height="20" x="2" y="2" rx="5" ry="5" />
      <path d="M16 11.37A4 4 0 1 1 12.63 8 4 4 0 0 1 16 11.37z" />
      <line x1="17.5" x2="17.51" y1="6.5" y2="6.5" />
    </svg>
  );
}

/**
 * Minimal story bar connecting visitors directly to SYD's verified Instagram
 * profile and real Firestore completed project highlights (never example items,
 * never AI frames).
 * - `strip`: full horizontal alabaster strip.
 * - `compact`: inline horizontal row for desktop above the Hero headline.
 * - `notch`: single gold-ringed Instagram circle beside the Hero headline that
 *   expands into 3 vertical story notches on tap/click with zero layout shift
 *   (a row beside the circle on short desktop windows, where a column would
 *   cover the Hero subtitle and CTA).
 */
export function CantiereStories({
  instagram,
  projects,
  variant = 'strip',
}: CantiereStoriesProps): ReactElement | null {
  const [activeIndex, setActiveIndex] = useState<number | null>(null);
  const [notchOpen, setNotchOpen] = useState(false);
  const notchContainerRef = useRef<HTMLDivElement>(null);
  const notchToggleRef = useRef<HTMLButtonElement>(null);
  /** Where keyboard focus goes back when the story viewer closes. */
  const returnFocusRef = useRef<HTMLButtonElement | null>(null);
  const notchMenuId = useId();
  const reduceMotion = useReducedMotion();

  const isCompact = variant === 'compact';
  const isNotch = variant === 'notch';

  const slides: StorySlide[] = useMemo(() => {
    return projects
      .filter(
        (project) =>
          !project.isExample &&
          Boolean(project.image) &&
          !project.image!.includes('/editorial/syd-sequence/'),
      )
      .slice(0, MAX_HIGHLIGHT_STORIES)
      .map((project) => ({
        id: project.id,
        label: project.title,
        title: project.title,
        subtitle: [project.category, project.location].filter(Boolean).join(' · '),
        imageSrc: project.image!,
        imageAlt: `${project.title}${project.location ? ` — ${project.location}` : ''}`,
        description: project.description,
      }));
  }, [projects]);

  useEffect(() => {
    if (!isNotch || !notchOpen) return;

    const handlePointerDown = (event: PointerEvent) => {
      if (
        notchContainerRef.current &&
        !notchContainerRef.current.contains(event.target as Node)
      ) {
        setNotchOpen(false);
      }
    };

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setNotchOpen(false);
        notchToggleRef.current?.focus();
      }
    };

    document.addEventListener('pointerdown', handlePointerDown);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('pointerdown', handlePointerDown);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [isNotch, notchOpen]);

  if (!instagram && slides.length === 0) {
    return null;
  }

  const dialog = activeIndex !== null && (
    <StoryViewerDialog
      slides={slides}
      activeIndex={activeIndex}
      instagram={instagram}
      onClose={() => setActiveIndex(null)}
      onNavigate={setActiveIndex}
      returnFocusRef={returnFocusRef}
    />
  );

  if (isNotch) {
    const maxSlidesInNotch = instagram ? MAX_NOTCH_TOTAL_ITEMS - 1 : MAX_NOTCH_TOTAL_ITEMS;
    const notchSlides = slides.slice(0, maxSlidesInNotch);

    return (
      <div
        ref={notchContainerRef}
        data-stories-variant="notch"
        className="relative inline-flex shrink-0 flex-col items-end lg:items-start"
      >
        <button
          ref={notchToggleRef}
          type="button"
          aria-expanded={notchOpen}
          aria-controls={notchMenuId}
          aria-label={
            notchOpen
              ? 'Chiudi storie Instagram e cantieri'
              : 'Apri storie Instagram e cantieri'
          }
          onClick={() => {
            triggerHaptic();
            setNotchOpen((prev) => !prev);
          }}
          className="group relative flex h-12 w-12 min-h-11 min-w-11 items-center justify-center rounded-full cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas"
        >
          <svg
            aria-hidden="true"
            viewBox="0 0 64 64"
            className="pointer-events-none absolute inset-0 h-full w-full"
          >
            <circle
              cx="32"
              cy="32"
              r="30.5"
              fill="none"
              strokeWidth="1.75"
              className="stroke-accent"
            />
          </svg>
          <span className="flex h-10 w-10 items-center justify-center rounded-full bg-surface border border-line text-ink shadow-xs transition-transform duration-200 [@media(hover:hover)]:group-hover:scale-105 active:scale-95 motion-reduce:transition-none">
            <InstagramGlyph className="h-[18px] w-[18px]" />
          </span>
        </button>

        <AnimatePresence>
          {notchOpen && (
            <motion.ul
              id={notchMenuId}
              aria-label="Storie Instagram e progetti reali"
              initial={reduceMotion ? false : { opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={reduceMotion ? undefined : { opacity: 0 }}
              transition={{ duration: 0.18, ease: M3EasingFM.editorial }}
              className="absolute right-0 lg:right-auto lg:left-0 top-full z-30 mt-2.5 flex flex-col items-end lg:items-start gap-2.5 lg:[@media(max-height:780px)]:left-full lg:[@media(max-height:780px)]:top-0 lg:[@media(max-height:780px)]:mt-0.5 lg:[@media(max-height:780px)]:ml-4 lg:[@media(max-height:780px)]:flex-row"
            >
              {instagram && (
                <motion.li
                  initial={reduceMotion ? false : { opacity: 0, y: -8, scale: 0.92 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  exit={reduceMotion ? undefined : { opacity: 0, y: -6, scale: 0.94 }}
                  transition={{ duration: 0.22, delay: 0, ease: M3EasingFM.editorial }}
                >
                  <a
                    href={instagram.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    onClick={() => setNotchOpen(false)}
                    aria-label={`Apri profilo Instagram ${instagram.handle}`}
                    className="group flex min-h-11 min-w-11 items-center focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas rounded-full"
                  >
                    <span className="relative flex h-11 w-11 shrink-0 items-center justify-center rounded-full">
                      <svg
                        aria-hidden="true"
                        viewBox="0 0 64 64"
                        className="pointer-events-none absolute inset-0 h-full w-full"
                      >
                        <circle
                          cx="32"
                          cy="32"
                          r="30.5"
                          fill="none"
                          strokeWidth="1.75"
                          className="stroke-accent"
                        />
                      </svg>
                      <span className="flex h-9 w-9 items-center justify-center rounded-full bg-surface border border-line text-ink transition-transform duration-200 [@media(hover:hover)]:group-hover:scale-105 motion-reduce:transition-none">
                        <InstagramGlyph className="h-4 w-4" />
                      </span>
                    </span>
                  </a>
                </motion.li>
              )}

              {notchSlides.map((slide, index) => (
                <motion.li
                  key={slide.id}
                  initial={reduceMotion ? false : { opacity: 0, y: -8, scale: 0.92 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  exit={reduceMotion ? undefined : { opacity: 0, y: -6, scale: 0.94 }}
                  transition={{
                    duration: 0.22,
                    delay: reduceMotion ? 0 : (index + (instagram ? 1 : 0)) * 0.045,
                    ease: M3EasingFM.editorial,
                  }}
                >
                  <button
                    type="button"
                    onClick={() => {
                      triggerHaptic();
                      // This button unmounts with the menu: focus returns to the launcher.
                      returnFocusRef.current = notchToggleRef.current;
                      setNotchOpen(false);
                      setActiveIndex(index);
                    }}
                    aria-label={`Apri storia progetto ${slide.title}`}
                    className="group flex min-h-11 min-w-11 items-center cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas rounded-full"
                  >
                    <span className="relative flex h-11 w-11 shrink-0 items-center justify-center rounded-full">
                      <svg
                        aria-hidden="true"
                        viewBox="0 0 64 64"
                        className="pointer-events-none absolute inset-0 h-full w-full"
                      >
                        <circle
                          cx="32"
                          cy="32"
                          r="30.5"
                          fill="none"
                          strokeWidth="1.75"
                          className="stroke-accent"
                        />
                      </svg>
                      <span className="h-9 w-9 overflow-hidden rounded-full bg-surface-muted border border-line">
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img
                          src={slide.imageSrc}
                          alt=""
                          loading="lazy"
                          decoding="async"
                          className="h-full w-full object-cover transition-transform duration-300 [@media(hover:hover)]:group-hover:scale-105 motion-reduce:transition-none"
                        />
                      </span>
                    </span>
                  </button>
                </motion.li>
              ))}
            </motion.ul>
          )}
        </AnimatePresence>

        {dialog}
      </div>
    );
  }

  const ringClass = isCompact ? 'h-11 w-11' : 'h-16 w-16';
  const innerClass = isCompact ? 'h-9 w-9' : 'h-14 w-14';
  const iconClass = isCompact ? 'h-4 w-4' : 'h-5 w-5';
  const labelClass = isCompact ? 'max-w-[60px] text-[11px] leading-tight' : 'max-w-[76px] text-xs';

  const listContent = (
    <ul className={isCompact ? 'flex items-start gap-3.5 sm:gap-4' : 'flex items-start gap-5 md:gap-7'}>
      {instagram && (
        <li className="shrink-0">
          <a
            href={instagram.url}
            target="_blank"
            rel="noopener noreferrer"
            aria-label={`Apri profilo Instagram ${instagram.handle}`}
            className="group flex min-h-11 min-w-11 flex-col items-center gap-1 text-center focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas"
          >
            <span className={`relative flex ${ringClass} items-center justify-center rounded-full`}>
              <svg
                aria-hidden="true"
                viewBox="0 0 64 64"
                className="pointer-events-none absolute inset-0 h-full w-full"
              >
                <circle
                  cx="32"
                  cy="32"
                  r="30.5"
                  fill="none"
                  strokeWidth={isCompact ? '1.6' : '1.25'}
                  className="stroke-accent"
                />
              </svg>
              <span
                className={`flex ${innerClass} items-center justify-center rounded-full bg-surface border border-line text-ink transition-transform duration-200 [@media(hover:hover)]:group-hover:scale-105 motion-reduce:transition-none`}
              >
                <InstagramGlyph className={iconClass} />
              </span>
            </span>
            <span className={`${labelClass} truncate font-medium text-ink`}>
              {instagram.handle}
            </span>
          </a>
        </li>
      )}

      {slides.map((slide, index) => (
        <li key={slide.id} className="shrink-0">
          <button
            type="button"
            onClick={(event) => {
              returnFocusRef.current = event.currentTarget;
              setActiveIndex(index);
            }}
            aria-label={`Apri storia progetto ${slide.title}`}
            className="group flex min-h-11 min-w-11 flex-col items-center gap-1 text-center cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas"
          >
            <span className={`relative flex ${ringClass} items-center justify-center rounded-full`}>
              <svg
                aria-hidden="true"
                viewBox="0 0 64 64"
                className="pointer-events-none absolute inset-0 h-full w-full"
              >
                <circle
                  cx="32"
                  cy="32"
                  r="30.5"
                  fill="none"
                  strokeWidth={isCompact ? '1.6' : '1.25'}
                  className="stroke-accent"
                />
              </svg>
              <span className={`${innerClass} overflow-hidden rounded-full bg-surface-muted border border-line`}>
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={slide.imageSrc}
                  alt=""
                  loading="lazy"
                  decoding="async"
                  className="h-full w-full object-cover transition-transform duration-300 [@media(hover:hover)]:group-hover:scale-105 motion-reduce:transition-none"
                />
              </span>
            </span>
            <span className={`${labelClass} truncate text-ink-muted`}>
              {slide.label}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );

  if (isCompact) {
    return (
      <div
        role="region"
        aria-label="Dal cantiere e profilo Instagram"
        className="overflow-x-auto scrollbar-hide"
      >
        {listContent}
        {dialog}
      </div>
    );
  }

  return (
    <section
      aria-label="Dal cantiere e profilo Instagram"
      className="border-y border-line bg-canvas py-5 md:py-7"
    >
      <div className="container mx-auto px-4 md:px-6">
        <div className="flex items-center gap-6 md:gap-8 overflow-x-auto scrollbar-hide pb-1">
          <div className="hidden sm:flex shrink-0 flex-col border-r border-line pr-6">
            <span className="font-serif text-base text-ink">Dal cantiere</span>
            <span className="text-xs text-ink-muted">
              {instagram ? instagram.handle : 'Lavori reali'}
            </span>
          </div>
          {listContent}
        </div>
      </div>
      {dialog}
    </section>
  );
}
