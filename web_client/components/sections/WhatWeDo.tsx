'use client';

import { useState, type ReactElement } from 'react';
import { Plus } from 'lucide-react';
import { DatumConnector } from '@/components/home/DatumConnector';
import { activities } from '@/lib/activities-data';
import { MATERIAL_BRIDGE_MEDIA } from '@/lib/editorial/home-media';
import { cn } from '@/lib/utils';

/**
 * Straight-cut full-bleed travertine & oak material photograph linked via
 * DatumConnector into an asymmetric hairline method accordion (01-06).
 */
export function WhatWeDo(): ReactElement {
  const [openId, setOpenId] = useState<string | null>(activities[0]?.id ?? null);

  return (
    <section
      id="cosa-facciamo"
      aria-labelledby="cosa-facciamo-title"
      className="bg-canvas text-ink overflow-x-clip border-t border-line"
    >
      {/* Full-bleed straight-cut material bridge plate (single-fetch per viewport) */}
      <div className="w-full overflow-clip bg-surface-muted">
        <picture className="block w-full">
          <source
            media="(min-width: 1024px)"
            srcSet={MATERIAL_BRIDGE_MEDIA.desktopUrl}
          />
          <img
            src={MATERIAL_BRIDGE_MEDIA.mobileUrl}
            alt={MATERIAL_BRIDGE_MEDIA.alt}
            width={MATERIAL_BRIDGE_MEDIA.mobileWidth}
            height={MATERIAL_BRIDGE_MEDIA.mobileHeight}
            loading="lazy"
            decoding="async"
            className="block h-[46svh] md:h-[62svh] w-full object-cover"
          />
        </picture>
      </div>

      {/* Restrained datum caption descending from the photograph edge */}
      <div className="container mx-auto px-4 md:px-6 pt-5">
        <div className="flex flex-col items-start gap-2">
          <DatumConnector variant="vertical" marker="cross" />
          <p className="font-serif italic text-sm text-ink-muted">
            {MATERIAL_BRIDGE_MEDIA.caption}
          </p>
        </div>
      </div>

      {/* Asymmetric 12-column hairline accordion (01-06) */}
      <div className="container mx-auto px-4 md:px-6 py-16 md:py-24">
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-10 lg:gap-14 items-start">
          <div className="lg:col-span-4 lg:sticky lg:top-28">
            <h2
              id="cosa-facciamo-title"
              className="font-serif text-3xl sm:text-4xl lg:text-5xl font-normal tracking-[-0.02em] leading-[1.12] text-ink"
            >
              Come lavoriamo
            </h2>
            <p className="mt-4 font-sans text-base font-light leading-relaxed text-ink-muted">
              Dalla singola lavorazione alla ristrutturazione integrale: squadre specializzate,
              materiali certificati e impianti a norma, con un unico referente dal sopralluogo alla consegna.
            </p>
          </div>

          <div className="lg:col-span-8">
            <ol className="border-y border-line divide-y divide-line">
              {activities.map((activity, index) => {
                const ordinal = String(index + 1).padStart(2, '0');
                const isOpen = openId === activity.id;
                const panelId = `what-we-do-panel-${activity.id}`;

                return (
                  <li key={activity.id}>
                    <button
                      type="button"
                      aria-expanded={isOpen}
                      aria-controls={panelId}
                      onClick={() => setOpenId((prev) => (prev === activity.id ? null : activity.id))}
                      className="group flex w-full items-center justify-between gap-4 py-5 md:py-6 min-h-14 text-left cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas"
                    >
                      <span className="flex items-center gap-3.5 min-w-0">
                        <span className="font-sans text-xs font-medium tabular-nums tracking-[0.08em] text-ink-muted shrink-0">
                          {ordinal}
                        </span>
                        <span
                          aria-hidden="true"
                          className="hidden md:block h-px w-8 origin-left scale-x-0 bg-accent transition-transform duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] [@media(hover:hover)]:group-hover:scale-x-100 motion-reduce:transition-none"
                        />
                        <span className="font-serif text-xl sm:text-2xl font-normal tracking-[-0.015em] text-ink transition-colors duration-200 [@media(hover:hover)]:group-hover:text-primary-ink">
                          {activity.title}
                        </span>
                      </span>

                      <Plus
                        aria-hidden="true"
                        strokeWidth={1.5}
                        className={cn(
                          'h-5 w-5 shrink-0 text-ink-subtle transition-transform duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
                          isOpen && 'rotate-45 text-ink',
                        )}
                      />
                    </button>

                    <div
                      id={panelId}
                      className={cn(
                        'grid transition-[grid-template-rows,visibility] duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
                        isOpen ? 'visible grid-rows-[1fr]' : 'invisible grid-rows-[0fr]',
                      )}
                    >
                      <div className="overflow-hidden">
                        <p className="pb-6 pl-0 md:pl-8 max-w-2xl font-sans text-sm sm:text-base font-light leading-relaxed text-ink-muted">
                          {activity.description}
                        </p>
                      </div>
                    </div>
                  </li>
                );
              })}
            </ol>
          </div>
        </div>
      </div>
    </section>
  );
}
