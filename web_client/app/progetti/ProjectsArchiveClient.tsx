'use client';

import { useMemo, useState } from 'react';
import { MapPin } from 'lucide-react';
import { ProjectImage } from '@/components/portfolio/ProjectImage';
import { ProjectStats } from '@/components/portfolio/ProjectStats';
import { cn } from '@/lib/utils';
import {
    ALL_CATEGORIES,
    EXAMPLE_LABEL,
    cardBadge,
    cardShowsStats,
    deriveCategories,
    filterByCategory,
    withExamples,
    type PortfolioCard,
    type PortfolioItem,
} from '@/lib/portfolio';
import { usePortfolioProjects } from '@/lib/portfolio/use-portfolio-projects';

/** "1 progetto", "3 progetti", plus the examples when there are some. */
function countLabel(cards: PortfolioCard[]): string {
    const examples = cards.filter((c) => c.isExample).length;
    const real = cards.length - examples;
    const projects = `${real} ${real === 1 ? 'progetto' : 'progetti'}`;
    return examples > 0 ? `${projects} · ${examples} ${examples === 1 ? 'esempio' : 'esempi'}` : projects;
}

export function ProjectsArchiveClient({ initial }: { initial?: PortfolioItem[] }) {
    const realProjects = usePortfolioProjects(initial);
    // Real projects first, then labelled examples up to PORTFOLIO_MIN_CARDS.
    const cards = useMemo(() => withExamples(realProjects), [realProjects]);
    const [activeCategory, setActiveCategory] = useState(ALL_CATEGORIES);

    // Filters come from REAL projects only: a chip must never advertise a kind of
    // work that only a stock example shows. Examples appear under "Tutti" only.
    const categories = deriveCategories(realProjects);
    const filtered =
        activeCategory === ALL_CATEGORIES
            ? cards
            : filterByCategory(cards.filter((c) => !c.isExample), activeCategory);
    const hasExamples = cards.some((c) => c.isExample);

    return (
        <section className="py-14 md:py-24">
            <div className="container mx-auto px-4 md:px-6">

                <header className="mb-10 md:mb-14 border-b border-line pb-8 md:pb-10">
                    <div className="flex flex-col lg:flex-row lg:items-end justify-between gap-6">
                        <h1 className="font-serif text-4xl sm:text-5xl lg:text-6xl font-normal tracking-[-0.02em] leading-[1.06] text-ink">
                            Tutti i progetti
                        </h1>

                        <div className="max-w-md space-y-3">
                            <p className="font-sans text-base font-light leading-relaxed text-ink-muted">
                                L&apos;archivio completo delle nostre ristrutturazioni a Roma e provincia.
                                Filtra per ambiente per trovare il progetto più vicino al tuo.
                            </p>
                            {hasExamples && (
                                <p className="font-sans text-xs font-light leading-relaxed text-ink-muted">
                                    Le schede «{EXAMPLE_LABEL}» sono foto di riferimento per lo stile, non
                                    lavori realizzati da noi: lasciano il posto ai nostri progetti man mano
                                    che li pubblichiamo.
                                </p>
                            )}
                        </div>
                    </div>
                </header>

                <div className="mb-10 flex flex-col sm:flex-row sm:items-end justify-between gap-4 border-b border-line">
                    <div
                        className="-mb-px flex gap-2 overflow-x-auto scrollbar-hide -mx-4 px-4 sm:mx-0 sm:px-0 sm:flex-wrap"
                        role="group"
                        aria-label="Filtra per categoria"
                    >
                        {categories.map((cat) => (
                            <button
                                key={cat}
                                type="button"
                                onClick={() => setActiveCategory(cat)}
                                aria-pressed={activeCategory === cat}
                                className={cn(
                                    'shrink-0 min-h-11 px-3 rounded-none border-b-2 font-sans text-sm transition-colors duration-200 cursor-pointer touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas',
                                    activeCategory === cat
                                        ? 'border-ink font-medium text-ink'
                                        : 'border-transparent font-light text-ink-muted [@media(hover:hover)]:hover:border-line-strong [@media(hover:hover)]:hover:text-ink',
                                )}
                            >
                                {cat}
                            </button>
                        ))}
                    </div>

                    <p
                        className="pb-3 font-sans text-xs font-medium tabular-nums tracking-[0.06em] text-ink-muted shrink-0"
                        aria-live="polite"
                    >
                        {countLabel(filtered)}
                    </p>
                </div>

                {filtered.length === 0 ? (
                    <div className="flex flex-col items-center justify-center rounded-none border border-line bg-surface py-16 px-6 text-center">
                        <p className="font-sans text-sm font-light text-ink-muted mb-5">
                            Nessun progetto nella categoria &laquo;{activeCategory}&raquo;.
                        </p>
                        <button
                            type="button"
                            onClick={() => setActiveCategory(ALL_CATEGORIES)}
                            className="min-h-11 px-6 rounded-none border border-line-strong bg-canvas font-sans text-sm font-medium text-ink transition-colors duration-200 cursor-pointer [@media(hover:hover)]:hover:border-ink [@media(hover:hover)]:hover:text-primary-ink focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas"
                        >
                            Mostra tutti
                        </button>
                    </div>
                ) : (
                    <ul className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-x-8 gap-y-12">
                        {filtered.map((project, index) => (
                            <li key={project.id}>
                                <ArchiveCard project={project} index={index} />
                            </li>
                        ))}
                    </ul>
                )}

            </div>
        </section>
    );
}

function ArchiveCard({ project, index }: { project: PortfolioCard; index: number }) {
    const ordinal = String(index + 1).padStart(2, '0');

    return (
        <article className="group flex h-full flex-col rounded-none bg-transparent">
            <div className="relative aspect-[4/5] overflow-hidden border border-line bg-surface-muted">
                <ProjectImage
                    project={project}
                    sizes="(max-width: 640px) 100vw, (max-width: 1024px) 50vw, 33vw"
                    className="object-cover transition-transform duration-700 ease-[cubic-bezier(0.22,1,0.36,1)] [@media(hover:hover)]:group-hover:scale-[1.03] motion-reduce:transition-none motion-reduce:group-hover:scale-100"
                />
                <span className="absolute left-0 top-0 z-10 rounded-none border-b border-r border-line bg-canvas px-3 py-1.5 font-sans text-[11px] font-medium uppercase tracking-[0.12em] text-ink-muted">
                    {cardBadge(project)}
                </span>
            </div>

            <div className="flex flex-1 flex-col pt-4">
                <div className="mb-2 flex items-center justify-between gap-3 font-sans text-xs text-ink-muted">
                    <span className="tabular-nums tracking-[0.08em]">{ordinal}</span>
                    {!project.isExample && project.location && (
                        <span className="inline-flex items-center gap-1 truncate">
                            <MapPin className="h-3.5 w-3.5 shrink-0" strokeWidth={1.5} aria-hidden="true" />
                            <span className="truncate">{project.location}</span>
                        </span>
                    )}
                </div>

                <h2 className="font-serif text-2xl font-normal tracking-[-0.015em] leading-snug text-ink">
                    {project.title}
                </h2>

                <p className="mt-2 mb-4 flex-1 font-sans text-sm font-light leading-relaxed text-ink-muted">
                    {project.description}
                </p>

                {/* Examples carry no measures: nothing to show, nothing invented. */}
                {cardShowsStats(project) && <ProjectStats stats={project.stats} />}
            </div>
        </article>
    );
}
