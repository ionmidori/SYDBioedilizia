'use client';

import type { ReactElement } from 'react';
import { motion, useReducedMotion } from 'framer-motion';
import { ArrowRight } from 'lucide-react';
import { BrandLogo } from '@/components/brand/BrandLogo';
import { DatumConnector } from '@/components/home/DatumConnector';
import { openChat } from '@/lib/chat-events';
import { HERO_MINIMAL_MEDIA } from '@/lib/editorial/home-media';

const HERO_EASE = [0.22, 1, 0.36, 1] as const;

export function Hero(): ReactElement {
  const reduceMotion = useReducedMotion();

  return (
    <section className="relative min-h-[100svh] bg-canvas text-ink overflow-clip flex items-start lg:items-center">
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

      {/* Soft alabaster readability veil keeping Navbar & upper-left typography crisp */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 bg-gradient-to-b from-canvas/90 via-canvas/35 to-transparent lg:bg-gradient-to-r lg:from-canvas/95 lg:via-canvas/55 lg:to-transparent"
      />

      <div className="container relative z-10 mx-auto px-4 md:px-6 pt-28 pb-16 md:pt-32 lg:py-24">
        <motion.div
          initial={reduceMotion ? false : { opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.48, ease: HERO_EASE }}
          className="max-w-xl"
        >
          <h1 className="font-serif text-4xl sm:text-5xl lg:text-[3.5rem] font-normal tracking-[-0.025em] leading-[1.08] text-ink text-balance">
            Architettura d&apos;interni,
            <br />
            dal primo tratto alla consegna.
            <span className="mt-5 flex items-center gap-3 font-sans text-sm sm:text-base font-normal tracking-normal text-ink-muted">
              <span>con</span>
              <BrandLogo
                variant="horizontal"
                className="inline-block h-6 sm:h-7 w-auto align-middle"
                decorative
              />
            </span>
            <span className="sr-only"> — SYD Bioedilizia</span>
          </h1>

          <div className="my-6 md:my-7">
            <DatumConnector variant="vertical" className="lg:hidden" />
            <DatumConnector variant="horizontal" className="hidden lg:inline-flex" />
          </div>

          <p className="max-w-md font-sans text-base sm:text-lg font-light leading-relaxed text-ink-muted">
            Ristrutturazioni chiavi in mano a Roma: bozza di preventivo e anteprima 3D dal tuo spazio reale.
          </p>

          <div className="mt-8 flex flex-wrap items-center gap-x-7 gap-y-4">
            <button
              type="button"
              onClick={() => openChat('Vorrei iniziare a progettare la mia ristrutturazione.')}
              className="inline-flex min-h-12 items-center justify-center rounded-none bg-primary px-7 text-sm font-medium uppercase tracking-[0.06em] text-on-primary transition-[background-color,transform] duration-200 [@media(hover:hover)]:hover:bg-primary-hover active:scale-[0.98] touch-manipulation select-none cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas"
            >
              Inizia il progetto
            </button>

            <a
              href="#portfolio"
              className="group inline-flex min-h-12 items-center gap-2 text-sm font-medium text-ink underline-offset-8 decoration-line-strong transition-colors duration-200 [@media(hover:hover)]:hover:text-primary-ink [@media(hover:hover)]:hover:underline focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas"
            >
              <span>Vedi i progetti</span>
              <ArrowRight
                className="h-4 w-4 transition-transform duration-200 [@media(hover:hover)]:group-hover:translate-x-1 motion-reduce:transition-none"
                aria-hidden="true"
              />
            </a>
          </div>
        </motion.div>
      </div>
    </section>
  );
}
