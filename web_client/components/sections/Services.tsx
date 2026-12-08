'use client';

import { useState, type ReactElement } from 'react';
import { useRouter } from 'next/navigation';
import { motion, useReducedMotion } from 'framer-motion';
import { ArrowUpRight } from 'lucide-react';
import { AuthDialog } from '@/components/auth/AuthDialog';
import { DatumConnector } from '@/components/home/DatumConnector';
import { useAuth } from '@/hooks/useAuth';
import { openChat } from '@/lib/chat-events';
import { SERVICES_DETAIL_MEDIA } from '@/lib/editorial/home-media';
import { triggerHaptic } from '@/lib/haptics';
import { M3EasingFM } from '@/lib/m3-motion';
import type { HomeService } from '@/types/company-info';

/**
 * Minimal architectural diptych on desktop (`lg+`) and full-bleed sticky-photo
 * sequential scroll-reveal experience on mobile (`< lg`), presenting
 * `companyInfo.home_services` with white typography over the sunlit travertine niche.
 */
export function Services({ items: services }: { items: HomeService[] }): ReactElement | null {
  const { user } = useAuth();
  const router = useRouter();
  const reduceMotion = useReducedMotion();
  const [authDialogOpen, setAuthDialogOpen] = useState(false);

  const handleAction = (action: HomeService['action']) => {
    triggerHaptic();

    switch (action) {
      case 'dashboard':
        if (user && !user.isAnonymous) {
          router.push('/dashboard');
        } else {
          setAuthDialogOpen(true);
        }
        break;
      case 'chat':
        openChat();
        break;
    }
  };

  if (services.length === 0) return null;

  return (
    <section
      id="services"
      aria-labelledby="services-title"
      className="relative bg-shade text-on-scrim lg:bg-canvas lg:text-ink py-0 lg:py-28 border-t border-line"
    >
      <div className="lg:container lg:mx-auto lg:px-6">
        <div className="lg:grid lg:grid-cols-12 lg:gap-14 lg:items-start">
          {/* Mobile: full-bleed sticky backdrop spanning the entire tall section; Desktop: sticky left editorial plate */}
          <div className="pointer-events-none absolute inset-0 lg:pointer-events-auto lg:static lg:inset-auto lg:col-span-5 lg:sticky lg:top-28">
            <div className="sticky top-0 h-stage w-full overflow-hidden bg-shade lg:static lg:h-auto lg:bg-surface-muted">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={SERVICES_DETAIL_MEDIA.src}
                alt={SERVICES_DETAIL_MEDIA.alt}
                width={SERVICES_DETAIL_MEDIA.width}
                height={SERVICES_DETAIL_MEDIA.height}
                loading="lazy"
                decoding="async"
                className="h-full w-full object-cover object-center lg:aspect-[4/5] lg:h-auto"
              />
              {/* Editorial dark scrim on mobile only for crisp white text legibility over sunlit plaster */}
              <div
                aria-hidden="true"
                className="absolute inset-0 bg-gradient-to-b from-shade/45 via-shade/55 to-shade/75 lg:hidden"
              />
            </div>
          </div>

          {/* Foreground column: sequential scroll reveal on mobile over photo; crisp hairline index on desktop */}
          <div className="relative z-10 px-5 pt-[26svh] pb-[20svh] sm:px-[max(2rem,env(safe-area-inset-left),env(safe-area-inset-right))] lg:col-span-7 lg:px-0 lg:py-0">
            <motion.div
              initial={reduceMotion ? false : { opacity: 0, y: 24 }}
              whileInView={{ opacity: 1, y: 0 }}
              viewport={{ once: true, amount: 0.45 }}
              transition={{ duration: 0.55, ease: M3EasingFM.editorial }}
            >
              <div className="mb-5 lg:hidden">
                <DatumConnector variant="horizontal" tone="on-scrim" />
              </div>
              <div className="hidden lg:block mb-6">
                <DatumConnector variant="horizontal" />
              </div>

              <h2
                id="services-title"
                className="font-serif text-3xl sm:text-4xl lg:text-5xl font-normal tracking-[-0.02em] leading-[1.12] text-on-scrim lg:text-ink text-balance"
              >
                Tecnologia al servizio del progetto
              </h2>

              <p className="mt-4 max-w-xl font-sans text-base sm:text-lg font-light leading-relaxed text-on-scrim lg:text-ink-muted">
                Un percorso lineare, trasparente e misurabile, dalla prima bozza alla consegna.
              </p>
            </motion.div>

            <ol className="mt-14 space-y-8 border-t border-on-scrim/30 pt-4 lg:mt-12 lg:space-y-0 lg:border-y lg:border-line lg:pt-0 lg:divide-y lg:divide-line">
              {services.map((service, index) => {
                const ordinal = String(index + 1).padStart(2, '0');
                return (
                  <motion.li
                    key={service.id}
                    initial={reduceMotion ? false : { opacity: 0, y: 28 }}
                    whileInView={{ opacity: 1, y: 0 }}
                    viewport={{ once: true, amount: 0.55 }}
                    transition={{ duration: 0.55, ease: M3EasingFM.editorial }}
                    className="border-b border-on-scrim/25 pb-8 lg:border-b-0 lg:pb-0"
                  >
                    <button
                      type="button"
                      onClick={() => handleAction(service.action)}
                      className="group flex w-full items-start justify-between gap-6 py-4 lg:py-7 min-h-14 text-left cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-shade lg:focus-visible:ring-offset-canvas"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-3.5">
                          <span className="font-sans text-xs font-medium tabular-nums tracking-[0.08em] text-on-scrim lg:text-ink-muted shrink-0">
                            {ordinal}
                          </span>
                          {/* Tactile hairline hover on desktop fine-pointer devices (composite-only scaleX) */}
                          <span
                            aria-hidden="true"
                            className="hidden md:block h-px w-8 origin-left scale-x-0 bg-accent transition-transform duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] [@media(hover:hover)]:group-hover:scale-x-100 motion-reduce:transition-none"
                          />
                          <h3 className="font-serif text-2xl lg:text-2xl font-normal tracking-[-0.015em] text-on-scrim lg:text-ink transition-colors duration-200 lg:[@media(hover:hover)]:group-hover:text-primary-ink">
                            {service.title}
                          </h3>
                        </div>

                        <p className="mt-2.5 max-w-xl font-sans text-sm sm:text-base font-light leading-relaxed text-on-scrim lg:text-ink-muted">
                          {service.description}
                        </p>
                      </div>

                      <ArrowUpRight
                        aria-hidden="true"
                        strokeWidth={1.5}
                        className="mt-1 h-5 w-5 shrink-0 text-on-scrim lg:text-ink-subtle transition-[transform,color] duration-200 [@media(hover:hover)]:group-hover:translate-x-0.5 [@media(hover:hover)]:group-hover:-translate-y-0.5 lg:[@media(hover:hover)]:group-hover:text-primary-ink motion-reduce:transition-none"
                      />
                    </button>
                  </motion.li>
                );
              })}
            </ol>
          </div>
        </div>
      </div>

      <AuthDialog open={authDialogOpen} onOpenChange={setAuthDialogOpen} />
    </section>
  );
}
