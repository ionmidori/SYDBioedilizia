'use client';

import { useState, type ReactElement } from 'react';
import { useRouter } from 'next/navigation';
import { ArrowUpRight } from 'lucide-react';
import { AuthDialog } from '@/components/auth/AuthDialog';
import { DatumConnector } from '@/components/home/DatumConnector';
import { useAuth } from '@/hooks/useAuth';
import { openChat } from '@/lib/chat-events';
import { SERVICES_DETAIL_MEDIA } from '@/lib/editorial/home-media';
import { triggerHaptic } from '@/lib/haptics';
import type { HomeService } from '@/types/company-info';

/**
 * Minimal architectural diptych presenting `companyInfo.home_services` as a
 * numbered hairline index paired with a sticky vertical material plate.
 */
export function Services({ items: services }: { items: HomeService[] }): ReactElement | null {
  const { user } = useAuth();
  const router = useRouter();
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
      className="bg-canvas text-ink py-20 md:py-28 overflow-x-clip border-t border-line"
    >
      <div className="container mx-auto px-4 md:px-6">
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-10 lg:gap-14 items-start">
          {/* Left column: vertical sunlit plaster & travertine niche plate */}
          <div className="lg:col-span-5 lg:sticky lg:top-28">
            <div className="overflow-hidden bg-surface-muted">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={SERVICES_DETAIL_MEDIA.src}
                alt={SERVICES_DETAIL_MEDIA.alt}
                width={SERVICES_DETAIL_MEDIA.width}
                height={SERVICES_DETAIL_MEDIA.height}
                loading="lazy"
                decoding="async"
                className="aspect-[4/5] w-full object-cover"
              />
            </div>

            {/* Mobile vertical drop datum connecting photo edge into section heading */}
            <div className="mt-4 lg:hidden">
              <DatumConnector variant="vertical" />
            </div>
          </div>

          {/* Right column: editorial header + numbered hairline index */}
          <div className="lg:col-span-7">
            <div className="hidden lg:block mb-6">
              <DatumConnector variant="horizontal" />
            </div>

            <h2
              id="services-title"
              className="font-serif text-3xl sm:text-4xl lg:text-5xl font-normal tracking-[-0.02em] leading-[1.12] text-ink text-balance"
            >
              Tecnologia al servizio del progetto
            </h2>

            <p className="mt-4 max-w-xl font-sans text-base sm:text-lg font-light leading-relaxed text-ink-muted">
              Un percorso lineare, trasparente e misurabile, dalla prima bozza alla consegna.
            </p>

            <ol className="mt-10 md:mt-12 border-y border-line divide-y divide-line">
              {services.map((service, index) => {
                const ordinal = String(index + 1).padStart(2, '0');
                return (
                  <li key={service.id}>
                    <button
                      type="button"
                      onClick={() => handleAction(service.action)}
                      className="group flex w-full items-start justify-between gap-6 py-6 md:py-7 min-h-14 text-left cursor-pointer touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-canvas"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-3.5">
                          <span className="font-sans text-xs font-medium tabular-nums tracking-[0.08em] text-ink-muted shrink-0">
                            {ordinal}
                          </span>
                          {/* Tactile hairline hover on desktop fine-pointer devices (composite-only scaleX) */}
                          <span
                            aria-hidden="true"
                            className="hidden md:block h-px w-8 origin-left scale-x-0 bg-accent transition-transform duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] [@media(hover:hover)]:group-hover:scale-x-100 motion-reduce:transition-none"
                          />
                          <h3 className="font-serif text-xl sm:text-2xl font-normal tracking-[-0.015em] text-ink transition-colors duration-200 [@media(hover:hover)]:group-hover:text-primary-ink">
                            {service.title}
                          </h3>
                        </div>

                        <p className="mt-2.5 max-w-xl font-sans text-sm sm:text-base font-light leading-relaxed text-ink-muted">
                          {service.description}
                        </p>
                      </div>

                      <ArrowUpRight
                        aria-hidden="true"
                        strokeWidth={1.5}
                        className="mt-1 h-5 w-5 shrink-0 text-ink-subtle transition-[transform,color] duration-200 [@media(hover:hover)]:group-hover:translate-x-0.5 [@media(hover:hover)]:group-hover:-translate-y-0.5 [@media(hover:hover)]:group-hover:text-primary-ink motion-reduce:transition-none"
                      />
                    </button>
                  </li>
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
