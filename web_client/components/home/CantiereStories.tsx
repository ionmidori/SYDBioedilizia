'use client';

import { useMemo, useState, type ReactElement } from 'react';
import type { SocialLink } from '@/lib/company-info/social';
import type { PortfolioItem } from '@/lib/portfolio';
import { StoryViewerDialog, type StorySlide } from './StoryViewerDialog';

export interface CantiereStoriesProps {
  instagram: SocialLink | null;
  projects: readonly (PortfolioItem & { isExample?: boolean })[];
}

const MAX_HIGHLIGHT_STORIES = 4;

/**
 * Minimal horizontal alabaster strip immediately below the Hero connecting
 * visitors directly to SYD's verified Instagram profile and real Firestore
 * completed project highlights (never example items, never AI frames).
 */
export function CantiereStories({
  instagram,
  projects,
}: CantiereStoriesProps): ReactElement | null {
  const [activeIndex, setActiveIndex] = useState<number | null>(null);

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

  if (!instagram && slides.length === 0) {
    return null;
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

          <ul className="flex items-start gap-5 md:gap-7">
            {instagram && (
              <li className="shrink-0">
                <a
                  href={instagram.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={`Apri profilo Instagram ${instagram.handle}`}
                  className="group flex min-h-11 min-w-11 flex-col items-center gap-2 text-center focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas"
                >
                  <span className="relative flex h-16 w-16 items-center justify-center rounded-full">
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
                        stroke="currentColor"
                        strokeWidth="1.25"
                        className="text-accent"
                      />
                    </svg>
                    <span className="flex h-14 w-14 items-center justify-center rounded-full bg-surface border border-line text-ink transition-transform duration-200 [@media(hover:hover)]:group-hover:scale-105 motion-reduce:transition-none">
                      <svg
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.5"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        className="h-5 w-5"
                        aria-hidden="true"
                      >
                        <rect width="20" height="20" x="2" y="2" rx="5" ry="5" />
                        <path d="M16 11.37A4 4 0 1 1 12.63 8 4 4 0 0 1 16 11.37z" />
                        <line x1="17.5" x2="17.51" y1="6.5" y2="6.5" />
                      </svg>
                    </span>
                  </span>
                  <span className="max-w-[76px] truncate text-xs font-medium text-ink">
                    {instagram.handle}
                  </span>
                </a>
              </li>
            )}

            {slides.map((slide, index) => (
              <li key={slide.id} className="shrink-0">
                <button
                  type="button"
                  onClick={() => setActiveIndex(index)}
                  aria-label={`Apri storia progetto ${slide.title}`}
                  className="group flex min-h-11 min-w-11 flex-col items-center gap-2 text-center cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas"
                >
                  <span className="relative flex h-16 w-16 items-center justify-center rounded-full">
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
                        stroke="currentColor"
                        strokeWidth="1.25"
                        className="text-accent"
                      />
                    </svg>
                    <span className="h-14 w-14 overflow-hidden rounded-full bg-surface-muted border border-line">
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
                  <span className="max-w-[76px] truncate text-xs text-ink-muted">
                    {slide.label}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      </div>

      {activeIndex !== null && (
        <StoryViewerDialog
          slides={slides}
          activeIndex={activeIndex}
          instagram={instagram}
          onClose={() => setActiveIndex(null)}
          onNavigate={setActiveIndex}
        />
      )}
    </section>
  );
}
