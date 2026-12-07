'use client';

import type { ReactElement, ReactNode } from 'react';
import { motion, useReducedMotion } from 'framer-motion';
import { ArrowRight } from 'lucide-react';
import { BrandLogo } from '@/components/brand/BrandLogo';
import { DatumConnector } from '@/components/home/DatumConnector';
import { openChat } from '@/lib/chat-events';
import { HERO_MINIMAL_MEDIA } from '@/lib/editorial/home-media';
import { M3EasingFM } from '@/lib/m3-motion';

export interface HeroProps {
  stories?: ReactNode;
}

export function Hero({ stories }: HeroProps = {}): ReactElement {
  const reduceMotion = useReducedMotion();

  return (
    <section className="relative min-h-[100svh] bg-canvas text-ink overflow-clip flex items-stretch">
      {/* Full-bleed curated architectural photograph (single-fetch per viewport) */}
      <picture className="pointer-events-none select-none absolute inset-0 h-full w-full">
        <source
          media="(min-width: 1024px)"
          srcSet={HERO_MINIMAL_MEDIA.desktopUrl}
        />
        <img
          src={HERO_MINIMAL_MEDIA.mobileUrl}
          alt={HERO_MINIMAL_MEDIA.alt}
          width={HERO_MINIMAL_MEDIA.mobileWidth}
          height={HERO_MINIMAL_MEDIA.mobileHeight}
          fetchPriority="high"
          decoding="async"
          className="h-full w-full object-cover object-bottom lg:object-right"
        />
      </picture>

      {/* Subtle alabaster readability veil confined to the top/left headline edge */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 bg-gradient-to-b from-canvas/75 via-canvas/20 via-32% to-transparent lg:bg-gradient-to-r lg:from-canvas/65 lg:via-canvas/15 lg:via-36% lg:to-transparent"
      />

      {/* Bottom dark scrim giving white subtitle & CTA crisp contrast along the lower edge */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 bottom-0 h-[44%] lg:h-[34%] lg:min-h-[340px] bg-gradient-to-t from-shade/85 via-shade/50 to-transparent lg:from-shade/80 lg:via-shade/60 lg:via-55% lg:to-transparent"
      />

      <div className="container relative z-10 mx-auto flex flex-col px-4 md:px-6 pt-24 pb-[calc(1.75rem+env(safe-area-inset-bottom))] md:pt-28 lg:pt-28 lg:pb-10">
        <motion.div
          // No opacity: headline and CTA must be readable in the server HTML, before hydration.
          initial={reduceMotion ? false : { y: 12 }}
          animate={{ y: 0 }}
          transition={{ duration: 0.48, ease: M3EasingFM.editorial }}
          className="flex flex-1 flex-col justify-between"
        >
          <div className="max-w-xl">
            <div className="flex items-start justify-between gap-3 lg:flex-col lg:items-start lg:justify-start lg:gap-0">
              <h1 className="min-w-0 font-serif text-[2.1rem] sm:text-5xl lg:text-[3.5rem] font-normal tracking-[-0.025em] leading-[1.08] text-ink text-balance">
                Ristrutturazioni
                <br />
                ad opera d&apos;arte
                <span className="mt-4 lg:mt-5 flex items-center gap-2.5 font-sans text-sm sm:text-base font-normal tracking-normal text-ink-muted">
                  <span>con</span>
                  <BrandLogo
                    variant="horizontal"
                    className="inline-block h-5 sm:h-6 w-auto max-w-full align-middle"
                    decorative
                  />
                </span>
                <span className="sr-only"> SYD Bioedilizia</span>
              </h1>

              <div className="hidden lg:my-5 lg:block">
                <DatumConnector variant="horizontal" />
              </div>

              {stories && <div className="shrink-0 pt-1 lg:pt-0">{stories}</div>}
            </div>
          </div>

          <div className="mt-auto pt-12 max-w-xl lg:max-w-2xl">
            <p className="max-w-md lg:max-w-xl font-sans text-base sm:text-lg font-light leading-relaxed text-on-scrim">
              Ristrutturazioni chiavi in mano a Roma: bozza di preventivo e anteprima 3D dal tuo spazio reale.
            </p>

            <div className="mt-5 lg:mt-6 flex flex-nowrap items-center gap-3.5 sm:gap-7">
              <button
                type="button"
                onClick={() => openChat('Vorrei iniziare a progettare la mia ristrutturazione.')}
                className="inline-flex min-h-12 shrink-0 items-center justify-center whitespace-nowrap rounded-none bg-primary px-4 sm:px-7 text-xs sm:text-sm font-medium uppercase tracking-[0.06em] text-on-primary transition-[background-color,transform] duration-200 [@media(hover:hover)]:hover:bg-primary-hover active:scale-[0.98] touch-manipulation select-none cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-shade"
              >
                Inizia il progetto
              </button>

              <a
                href="#portfolio"
                className="group inline-flex min-h-12 shrink-0 items-center gap-1.5 sm:gap-2 whitespace-nowrap text-xs sm:text-sm font-medium text-on-scrim underline-offset-8 decoration-on-scrim transition-colors duration-200 [@media(hover:hover)]:hover:underline focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-shade"
              >
                <span>Vedi i nostri progetti</span>
                <ArrowRight
                  className="h-4 w-4 transition-transform duration-200 [@media(hover:hover)]:group-hover:translate-x-1 motion-reduce:transition-none"
                  aria-hidden="true"
                />
              </a>
            </div>
          </div>
        </motion.div>
      </div>
    </section>
  );
}
