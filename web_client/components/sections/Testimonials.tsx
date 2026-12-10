'use client';

import { useState, useEffect, useRef, type ReactElement } from 'react';
import { motion, useInView, useReducedMotion } from 'framer-motion';
import { Star, Plus, Loader2 } from 'lucide-react';
import { cn } from '@/lib/utils';
import { useAuth } from '@/hooks/useAuth';
import { createStaggerVariants } from '@/lib/m3-motion';
import { DatumConnector } from '@/components/home/DatumConnector';
import { SnapRail } from '@/components/ui/snap-rail';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { fetchWithAuth } from '@/lib/api-client';
import { TESTIMONIALS_DETAIL_MEDIA } from '@/lib/editorial/home-media';
import type { PublicTestimonial } from '@/lib/testimonials/server';

import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { testimonialFormSchema, type TestimonialFormValues } from '@/schemas/testimonial-form';
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from '@/components/ui/form';

const GRID_REVEAL = createStaggerVariants({ y: 20 }, 0.1);

type TestimonialItem = {
  id: string | number;
  name: string;
  role: string;
  location: string;
  text: string;
  rating: number;
};

const defaultTestimonials: TestimonialItem[] = [
  {
    id: 1,
    name: 'Marco Rossi',
    role: 'Imprenditore',
    location: 'Roma (EUR)',
    text: "Ero scettico sull'uso dell'IA per una ristrutturazione, ma il livello di dettaglio dei render preliminari mi ha sbalordito. Abbiamo risparmiato settimane di indecisioni scelte sui materiali.",
    rating: 5,
  },
  {
    id: 2,
    name: 'Sofia Bianchi',
    role: 'Architetto',
    location: 'Roma (Prati)',
    text: "Come professionista, apprezzo la precisione dei rilievi e la facilità di gestione del cantiere tramite la dashboard. Un partner tecnologico, non solo un'impresa.",
    rating: 5,
  },
  {
    id: 3,
    name: 'Luca e Giulia',
    role: 'Coppia',
    location: 'Frascati',
    text: 'Volevamo ristrutturare il nostro primo appartamento senza stress. Il preventivo è stato rispettato al centesimo e la consegna è avvenuta in anticipo. Incredibile.',
    rating: 5,
  },
];

function mapApprovedTestimonials(
  items: readonly { id: string; name: string; location?: string; text: string; rating: number }[],
): TestimonialItem[] {
  return items.map((d) => ({
    id: d.id,
    name: d.name,
    role: 'Cliente SYD',
    location: d.location ?? '',
    text: d.text,
    rating: d.rating,
  }));
}

export function Testimonials({ initial }: { initial?: PublicTestimonial[] } = {}): ReactElement {
  const [activeIndex, setActiveIndex] = useState(0);
  const hasInitial = Boolean(initial && initial.length > 0);
  const [testimonials, setTestimonials] = useState<TestimonialItem[]>(() =>
    hasInitial && initial ? mapApprovedTestimonials(initial) : defaultTestimonials,
  );
  const { user } = useAuth();

  useEffect(() => {
    if (hasInitial) return;
    const loadApproved = async () => {
      try {
        const res = await fetch('/api/py/content/testimonials');
        if (!res.ok) return;
        const items: { id: string; name: string; location?: string; text: string; rating: number }[] =
          await res.json();
        if (items.length > 0) {
          setTestimonials(mapApprovedTestimonials(items));
        }
      } catch {
        // Keep Rome fallback testimonials silently
      }
    };
    void loadApproved();
  }, [hasInitial]);

  const [isDialogOpen, setIsDialogOpen] = useState(false);
  const [submitSuccess, setSubmitSuccess] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const successTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const form = useForm<TestimonialFormValues>({
    resolver: zodResolver(testimonialFormSchema),
    defaultValues: {
      name: '',
      location: '',
      rating: 5,
      text: '',
    },
  });

  useEffect(() => {
    return () => {
      if (successTimeoutRef.current) clearTimeout(successTimeoutRef.current);
    };
  }, []);

  const handleDialogOpenChange = (open: boolean) => {
    setIsDialogOpen(open);
    if (open) {
      if (successTimeoutRef.current) {
        clearTimeout(successTimeoutRef.current);
        successTimeoutRef.current = null;
      }
      setSubmitSuccess(false);
      setSubmitError(null);
      form.reset({
        name: user?.displayName ?? '',
        location: '',
        rating: 5,
        text: '',
      });
    }
  };

  const reduceMotion = useReducedMotion();
  const gridRef = useRef<HTMLDivElement>(null);
  const gridInView = useInView(gridRef, { once: true, margin: '0px 0px -20% 0px' });

  const isRegisteredUser = Boolean(user && !user.isAnonymous);

  async function onSubmit(data: TestimonialFormValues) {
    setSubmitError(null);

    if (!user) {
      setSubmitError('Devi accedere per inviare una recensione.');
      return;
    }

    try {
      const res = await fetchWithAuth('/api/py/content/testimonials', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: data.name.trim(),
          location: data.location.trim(),
          text: data.text.trim(),
          rating: data.rating,
        }),
      });
      if (!res.ok) throw new Error('Submit failed');
      setSubmitSuccess(true);
      successTimeoutRef.current = setTimeout(() => {
        setIsDialogOpen(false);
        setSubmitSuccess(false);
        form.reset();
      }, 2000);
    } catch (error) {
      console.error('Error submitting review:', error);
      setSubmitError('Invio non riuscito. Riprova tra qualche istante.');
    }
  }

  return (
    <section
      id="testimonials"
      aria-labelledby="testimonials-title"
      // content-visibility: layout skipped until near the viewport (see Portfolio).
      className="relative bg-canvas text-ink pb-24 md:pb-32 border-t border-line overflow-x-clip [content-visibility:auto] [contain-intrinsic-size:auto_910px] md:[contain-intrinsic-size:auto_1070px]"
    >
      <div className="container mx-auto px-4 md:px-6 pt-16 md:pt-24">
        <DatumConnector variant="horizontal" />

        {/* Header row */}
        <div className="mt-5 mb-8 md:mt-6 md:mb-12 flex flex-col md:flex-row md:items-end justify-between gap-6">
          <h2
            id="testimonials-title"
            className="font-serif text-3xl sm:text-4xl lg:text-5xl font-normal tracking-[-0.02em] leading-[1.1] text-ink"
          >
            Dicono di noi
          </h2>

          {isRegisteredUser && (
            <Dialog open={isDialogOpen} onOpenChange={handleDialogOpenChange}>
              <DialogTrigger asChild>
                <Button
                  variant="secondary"
                  className="h-11 rounded-none border border-line-strong bg-transparent px-5 text-sm font-medium text-ink [@media(hover:hover)]:hover:border-primary [@media(hover:hover)]:hover:text-primary-ink gap-2 transition-colors cursor-pointer"
                >
                  <Plus className="w-4 h-4" aria-hidden="true" />
                  Lascia una recensione
                </Button>
              </DialogTrigger>
              <DialogContent className="sm:max-w-md rounded-none bg-canvas border border-line text-ink p-8 shadow-3 overflow-hidden">
                <DialogHeader className="mb-2">
                  <DialogTitle className="font-serif text-3xl font-normal text-left">
                    La tua esperienza
                  </DialogTitle>
                </DialogHeader>

                <div>
                  {submitSuccess ? (
                    <div className="py-12 text-center flex flex-col items-center gap-4">
                      <div className="w-14 h-14 rounded-full bg-success-subtle text-success-ink flex items-center justify-center border border-success/20">
                        <Star className="w-6 h-6 fill-current" aria-hidden="true" />
                      </div>
                      <p className="text-2xl font-serif mt-2">Grazie!</p>
                      <p className="text-ink-muted font-light">Il tuo feedback è prezioso per noi.</p>
                    </div>
                  ) : (
                    <Form {...form}>
                      <form
                        onSubmit={(e) => {
                          void form.handleSubmit(onSubmit)(e);
                        }}
                        className="space-y-6 py-4"
                      >
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                          <FormField
                            control={form.control}
                            name="name"
                            render={({ field }) => (
                              <FormItem className="space-y-2">
                                <FormLabel className="text-ink-muted font-light">Nome</FormLabel>
                                <FormControl>
                                  <Input
                                    {...field}
                                    placeholder="Il tuo nome"
                                    className="bg-surface border-line rounded-none text-ink placeholder:text-ink-muted focus-visible:ring-ring"
                                  />
                                </FormControl>
                                <FormMessage />
                              </FormItem>
                            )}
                          />

                          <FormField
                            control={form.control}
                            name="location"
                            render={({ field }) => (
                              <FormItem className="space-y-2">
                                <FormLabel className="text-ink-muted font-light">Località</FormLabel>
                                <FormControl>
                                  <Input
                                    {...field}
                                    placeholder="Es. Roma"
                                    className="bg-surface border-line rounded-none text-ink placeholder:text-ink-muted focus-visible:ring-ring"
                                  />
                                </FormControl>
                                <FormMessage />
                              </FormItem>
                            )}
                          />
                        </div>

                        <FormField
                          control={form.control}
                          name="rating"
                          render={({ field }) => (
                            <FormItem className="space-y-3 flex flex-col items-start">
                              <FormLabel className="text-ink-muted font-light">La tua valutazione</FormLabel>
                              <FormControl>
                                <div className="flex gap-1" role="group" aria-label="La tua valutazione">
                                  {[1, 2, 3, 4, 5].map((star) => (
                                    <button
                                      key={star}
                                      type="button"
                                      aria-label={`${star} ${star === 1 ? 'stella' : 'stelle'}`}
                                      aria-pressed={star === field.value}
                                      onClick={() => field.onChange(star)}
                                      className={cn(
                                        'min-h-11 min-w-11 p-2 inline-flex items-center justify-center transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                                        star <= field.value
                                          ? 'text-accent-ink'
                                          : 'text-ink-subtle [@media(hover:hover)]:hover:text-ink-muted',
                                      )}
                                    >
                                      <Star
                                        className={cn('w-6 h-6', star <= field.value && 'fill-current')}
                                        strokeWidth={1.5}
                                        aria-hidden="true"
                                      />
                                    </button>
                                  ))}
                                </div>
                              </FormControl>
                              <FormMessage />
                            </FormItem>
                          )}
                        />

                        <FormField
                          control={form.control}
                          name="text"
                          render={({ field }) => (
                            <FormItem className="space-y-2">
                              <FormLabel className="text-ink-muted font-light">La tua recensione</FormLabel>
                              <FormControl>
                                <Textarea
                                  {...field}
                                  placeholder="Racconta la tua esperienza con noi..."
                                  className="min-h-[140px] resize-none bg-surface border-line rounded-none focus-visible:ring-ring text-base p-4 placeholder:text-ink-muted font-light"
                                />
                              </FormControl>
                              <FormMessage />
                            </FormItem>
                          )}
                        />

                        {submitError && (
                          <p role="alert" className="text-center text-sm text-danger-ink">
                            {submitError}
                          </p>
                        )}

                        <div className="pt-2">
                          <Button
                            type="submit"
                            disabled={form.formState.isSubmitting}
                            className="w-full h-12 bg-primary [@media(hover:hover)]:hover:bg-primary-hover text-on-primary rounded-none font-medium text-sm uppercase tracking-[0.06em] transition-colors disabled:opacity-50"
                          >
                            {form.formState.isSubmitting ? (
                              <>
                                <Loader2 className="w-4 h-4 mr-2 animate-spin" aria-hidden="true" />
                                Invio in corso...
                              </>
                            ) : (
                              'Invia Recensione'
                            )}
                          </Button>
                        </div>
                      </form>
                    </Form>
                  )}
                </div>
              </DialogContent>
            </Dialog>
          )}
        </div>

        {/* Calm architectural counter-shot plate */}
        <div className="mb-12 md:mb-16 overflow-hidden bg-surface-muted">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={TESTIMONIALS_DETAIL_MEDIA.src}
            alt={TESTIMONIALS_DETAIL_MEDIA.alt}
            width={TESTIMONIALS_DETAIL_MEDIA.width}
            height={TESTIMONIALS_DETAIL_MEDIA.height}
            loading="lazy"
            decoding="async"
            className="aspect-[16/9] max-h-[54svh] w-full object-cover"
          />
        </div>

        {/* ── Mobile: editorial snap rail ── */}
        <div className="md:hidden">
          <p className="text-left text-xs tabular-nums text-ink-muted mb-4" aria-live="polite">
            {activeIndex + 1} di {testimonials.length}
          </p>
          <SnapRail
            ariaLabel="Recensioni dei clienti"
            itemWidth="90vw"
            align="center"
            showDots
            onActiveChange={setActiveIndex}
            className="-mx-4"
          >
            {testimonials.map((t) => (
              <EditorialQuote key={t.id} testimonial={t} expandable />
            ))}
          </SnapRail>
        </div>

        {/* ── Desktop: hairline typographic pull-quotes ── */}
        <motion.div
          ref={gridRef}
          variants={GRID_REVEAL.container}
          initial={reduceMotion ? false : 'hidden'}
          animate={reduceMotion || gridInView ? 'visible' : 'hidden'}
          className="hidden md:grid md:grid-cols-3 gap-10 lg:gap-12"
        >
          {testimonials.map((t) => (
            <motion.article
              key={t.id}
              data-testimonial-card="true"
              variants={GRID_REVEAL.item}
              className="border-t border-line pt-7 flex flex-col justify-between gap-8"
            >
              <div>
                <div
                  className="flex gap-1 text-accent-ink mb-5"
                  role="img"
                  aria-label={`Valutazione: ${t.rating} su 5`}
                >
                  {[...Array(t.rating)].map((_, i) => (
                    <Star key={i} className="w-3.5 h-3.5 fill-current" aria-hidden="true" />
                  ))}
                </div>

                <blockquote className="font-serif italic text-lg lg:text-xl leading-relaxed text-ink">
                  &ldquo;{t.text}&rdquo;
                </blockquote>
              </div>

              <footer className="pt-4 border-t border-line">
                <p className="font-sans text-sm font-medium text-ink">{t.name}</p>
                <p className="mt-0.5 font-sans text-xs text-ink-muted">
                  {t.location ? `${t.role} · ${t.location}` : t.role}
                </p>
              </footer>
            </motion.article>
          ))}
        </motion.div>
      </div>
    </section>
  );
}

function EditorialQuote({
  testimonial: t,
  expandable = false,
}: {
  testimonial: TestimonialItem;
  expandable?: boolean;
}): ReactElement {
  const [isExpanded, setIsExpanded] = useState(false);

  return (
    <article className="h-full border-t border-line pt-6 pr-2 flex flex-col justify-between gap-6">
      <div>
        <div
          className="flex gap-1 text-accent-ink mb-4"
          role="img"
          aria-label={`Valutazione: ${t.rating} su 5`}
        >
          {[...Array(t.rating)].map((_, i) => (
            <Star key={i} className="w-3.5 h-3.5 fill-current" aria-hidden="true" />
          ))}
        </div>

        <blockquote
          className={cn(
            'font-serif italic text-lg leading-relaxed text-ink',
            expandable && !isExpanded && 'line-clamp-4',
          )}
        >
          &ldquo;{t.text}&rdquo;
        </blockquote>

        {expandable && (
          <button
            type="button"
            onClick={() => setIsExpanded((prev) => !prev)}
            aria-expanded={isExpanded}
            className="mt-2 min-h-11 text-sm font-medium text-accent-ink transition-colors [@media(hover:hover)]:hover:text-ink cursor-pointer"
          >
            {isExpanded ? 'Riduci' : 'Leggi tutto'}
          </button>
        )}
      </div>

      <footer className="pt-4 border-t border-line">
        <p className="font-sans text-sm font-medium text-ink">{t.name}</p>
        <p className="mt-0.5 font-sans text-xs text-ink-muted">
          {t.location ? `${t.role} · ${t.location}` : t.role}
        </p>
      </footer>
    </article>
  );
}
