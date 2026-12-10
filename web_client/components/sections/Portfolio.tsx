'use client';

import { useState, useEffect, useRef, useCallback, useMemo, type ReactElement } from 'react';
import { ArrowRight } from 'lucide-react';
import Link from 'next/link';
import { SnapRail } from '@/components/ui/snap-rail';
import { ProjectCard } from '@/components/portfolio/ProjectCard';
import { RowArrow } from '@/components/portfolio/RowArrow';
import { cn } from '@/lib/utils';
import { prefersReducedMotion } from '@/lib/reduced-motion';
import { EXAMPLE_LABEL, PORTFOLIO_RAIL_LIMIT, withExamples, type PortfolioItem } from '@/lib/portfolio';
import { usePortfolioProjects } from '@/lib/portfolio/use-portfolio-projects';

export function Portfolio({
  className,
  initial,
}: {
  className?: string;
  /** Server-rendered real projects (`getPortfolio()`); without them the gallery fetches on mount. */
  initial?: PortfolioItem[];
}): ReactElement {
  const realProjects = usePortfolioProjects(initial);
  const projects = useMemo(() => withExamples(realProjects), [realProjects]);
  const hasExamples = projects.some((project) => project.isExample);
  const [activeRailIndex, setActiveRailIndex] = useState(0);
  const [openRailId, setOpenRailId] = useState<string | null>(null);
  const [openGridId, setOpenGridId] = useState<string | null>(null);

  const railProjects = projects.slice(0, PORTFOLIO_RAIL_LIMIT);
  const activeProject = railProjects[Math.min(activeRailIndex, railProjects.length - 1)];
  const plateCounter = `${String(Math.min(activeRailIndex + 1, railProjects.length)).padStart(2, '0')} / ${String(railProjects.length).padStart(2, '0')}`;

  // ── Desktop row (lg+): horizontal scroll driven by the arrow buttons ──
  const rowRef = useRef<HTMLDivElement>(null);
  const [canScrollPrev, setCanScrollPrev] = useState(false);
  const [canScrollNext, setCanScrollNext] = useState(false);

  const updateRowEdges = useCallback(() => {
    const row = rowRef.current;
    if (!row) return;
    setCanScrollPrev(row.scrollLeft > 1);
    setCanScrollNext(row.scrollLeft + row.clientWidth < row.scrollWidth - 1);
  }, []);

  useEffect(() => {
    const row = rowRef.current;
    if (row) {
      row.scrollLeft = 0;
    }
    updateRowEdges();
    window.addEventListener('resize', updateRowEdges);
    return () => window.removeEventListener('resize', updateRowEdges);
  }, [updateRowEdges, realProjects]);

  const scrollRow = (direction: 1 | -1) => {
    const row = rowRef.current;
    if (!row) return;
    row.scrollBy({
      left: direction * row.clientWidth,
      behavior: prefersReducedMotion() ? 'auto' : 'smooth',
    });
  };

  const handleActiveChange = (index: number) => {
    setActiveRailIndex(index);
    setOpenRailId(null);
  };

  return (
    <section
      id="portfolio"
      aria-labelledby="portfolio-title"
      // content-visibility (here, in Testimonials and in Footer): the browser skips
      // these sections' layout until they near the viewport. Their first layout was
      // most of the home hero image's render delay (mobile trace, 4x CPU, 10 Dec 2026:
      // first layout 788 -> 230 ms). The size hints are the heights measured on a phone
      // and on desktop; once rendered the browser keeps the real one (`auto`). Not on
      // the scroll-driven sections above: they measure themselves while scrolling.
      className={cn('relative bg-canvas text-ink py-20 md:py-28 border-t border-line [content-visibility:auto] [contain-intrinsic-size:auto_830px] md:[contain-intrinsic-size:auto_690px]', className)}
    >
      <div className="container mx-auto px-4 md:px-6">
        {/* Split editorial header: monumental title left (with mobile 01/06 plate index), subtitle + archive link right */}
        <div className="flex flex-col md:flex-row md:items-end justify-between gap-4 md:gap-6 mb-8 md:mb-12">
          <div className="flex items-baseline justify-between gap-4">
            <h2
              id="portfolio-title"
              className="font-serif text-3xl sm:text-4xl lg:text-5xl font-normal tracking-[-0.02em] leading-[1.1] text-ink"
            >
              Progetti in evidenza
            </h2>
            <span
              aria-hidden="true"
              className="md:hidden font-sans text-xs font-medium tabular-nums tracking-[0.12em] text-ink-muted shrink-0"
            >
              {plateCounter}
            </span>
          </div>

          <div className="flex flex-col sm:flex-row sm:items-end md:items-center justify-between gap-3 sm:gap-8">
            <p className="max-w-xs font-sans text-sm font-light leading-relaxed text-ink-muted">
              {hasExamples
                ? `Le schede «${EXAMPLE_LABEL}» sono foto di riferimento, non lavori realizzati da noi.`
                : 'Spazi completati a Roma e provincia.'}
            </p>

            <div className="flex items-center gap-4 shrink-0">
              <Link
                href="/progetti"
                className="group inline-flex min-h-11 items-center gap-2 text-sm font-medium text-ink underline-offset-8 decoration-line-strong transition-colors duration-200 [@media(hover:hover)]:hover:text-primary-ink [@media(hover:hover)]:hover:underline focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas"
              >
                <span>Tutti i progetti</span>
                <ArrowRight
                  strokeWidth={1.5}
                  className="h-4 w-4 transition-transform duration-200 [@media(hover:hover)]:group-hover:translate-x-1 motion-reduce:transition-none"
                  aria-hidden="true"
                />
              </Link>

              <div className="hidden lg:flex items-center gap-2">
                <RowArrow direction="prev" disabled={!canScrollPrev} onClick={() => scrollRow(-1)} />
                <RowArrow direction="next" disabled={!canScrollNext} onClick={() => scrollRow(1)} />
              </div>
            </div>
          </div>
        </div>

        {/* ── Mobile: manual 1:1 architectural snap gallery (zero autoplay, hairline ticks) ── */}
        <div className="md:hidden">
          <p className="sr-only" aria-live="polite">
            Progetto {activeRailIndex + 1} di {railProjects.length}: {activeProject?.title}
          </p>

          <SnapRail
            ariaLabel="Galleria dei progetti"
            itemWidth="86vw"
            gap="0.75rem"
            align="center"
            showDots
            indicatorVariant="ticks"
            activeDotClassName="bg-ink"
            dotsClassName="mt-5"
            onActiveChange={handleActiveChange}
            className="-mx-4"
          >
            {railProjects.map((project) => (
              <ProjectCard
                key={project.id}
                project={project}
                sizes="86vw"
                eager={false}
                className="aspect-[4/5] w-full rounded-none shadow-none"
                isOpen={openRailId === project.id}
                onToggle={() =>
                  setOpenRailId((prev) => (prev === project.id ? null : project.id))
                }
              />
            ))}
          </SnapRail>
        </div>

        {/* ── Tablet: 2-column grid. Desktop (lg+): 4-up horizontal row ── */}
        <div
          ref={rowRef}
          data-portfolio-row
          onScroll={updateRowEdges}
          role="region"
          aria-label="Progetti"
          tabIndex={0}
          className="hidden md:grid md:grid-cols-2 gap-6 lg:flex lg:overflow-x-auto lg:snap-x lg:snap-mandatory lg:overscroll-x-contain [overflow-anchor:none] scrollbar-hide focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas"
        >
          {projects.map((project) => (
            <ProjectCard
              key={project.id}
              project={project}
              sizes="(max-width: 1024px) 50vw, 25vw"
              eager={false}
              className="aspect-[4/5] rounded-none shadow-none lg:w-[calc((100%-4.5rem)/4)] lg:shrink-0 lg:snap-start"
              isOpen={openGridId === project.id}
              onToggle={() =>
                setOpenGridId((prev) => (prev === project.id ? null : project.id))
              }
            />
          ))}
        </div>
      </div>
    </section>
  );
}
