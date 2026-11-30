'use client';

import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useState } from 'react';
import { Check, Star, X } from 'lucide-react';

import { ErrorBanner } from '@/components/admin/dossier/ErrorBanner';
import { formatDateTime } from '@/components/admin/quote-status';
import { Skeleton } from '@/components/ui/skeleton';
import { useAdminTestimonials, useModerateTestimonial } from '@/hooks/admin/use-admin';
import { cn } from '@/lib/utils';
import { testimonialStatusSchema, type AdminTestimonial, type TestimonialStatus } from '@/types/admin-content';

const TABS: ReadonlyArray<{ id: TestimonialStatus; label: string }> = [
  { id: 'pending', label: 'In attesa' },
  { id: 'approved', label: 'Pubblicate' },
  { id: 'rejected', label: 'Rifiutate' },
];

export function TestimonialsSkeleton() {
  return (
    <div role="status" aria-label="Caricamento" className="space-y-3">
      {Array.from({ length: 3 }, (_, i) => (
        <div key={i} className="rounded-2xl border border-line bg-surface p-4 space-y-3">
          <div className="flex items-center gap-3">
            <Skeleton className="h-4 w-32 rounded" />
            <Skeleton className="h-4 w-24 rounded" />
          </div>
          <Skeleton className="h-12 w-full rounded-lg" />
          <div className="flex gap-2">
            <Skeleton className="h-11 flex-1 rounded-xl" />
            <Skeleton className="h-11 w-28 rounded-xl" />
          </div>
        </div>
      ))}
    </div>
  );
}

function Stars({ rating }: { rating: number }) {
  return (
    <span role="img" aria-label={`${rating} stelle su 5`} className="inline-flex gap-0.5 text-accent-ink">
      {[1, 2, 3, 4, 5].map((n) => (
        <Star
          key={n}
          className={cn('w-4 h-4', n > rating && 'opacity-25')}
          fill={n <= rating ? 'currentColor' : 'none'}
          aria-hidden="true"
        />
      ))}
    </span>
  );
}

/** Reviews left by visitors: nothing appears on the landing page until an admin publishes it. */
export function TestimonialModeration() {
  const router = useRouter();
  const pathname = usePathname() ?? '/admin/testimonials';
  const searchParams = useSearchParams();

  const parsedStatus = testimonialStatusSchema.safeParse(searchParams.get('status'));
  const urlStatus: TestimonialStatus = parsedStatus.success ? parsedStatus.data : 'pending';
  const [prevUrlStatus, setPrevUrlStatus] = useState<TestimonialStatus>(urlStatus);
  const [status, setStatus] = useState<TestimonialStatus>(urlStatus);

  if (urlStatus !== prevUrlStatus) {
    setPrevUrlStatus(urlStatus);
    setStatus(urlStatus);
  }

  const list = useAdminTestimonials(status);
  const moderate = useModerateTestimonial();

  const handleTabChange = (next: TestimonialStatus) => {
    setStatus(next);
    moderate.reset();
    const params = new URLSearchParams(searchParams.toString());
    if (next === 'pending') params.delete('status');
    else params.set('status', next);
    const qs = params.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  };

  return (
    <section className="space-y-5" aria-labelledby="reviews-title" data-testid="testimonials">
      <div>
        <h1 id="reviews-title" className="text-2xl font-semibold tracking-tight text-ink">
          Recensioni
        </h1>
        <p className="text-sm text-ink-muted">Solo le recensioni pubblicate compaiono sul sito.</p>
      </div>

      <div role="tablist" aria-label="Stato delle recensioni" className="flex gap-1 overflow-x-auto pb-1">
        {TABS.map((tab) => {
          const count = list.data?.stats[tab.id];
          return (
            <button
              key={tab.id}
              role="tab"
              type="button"
              aria-selected={tab.id === status}
              onClick={() => handleTabChange(tab.id)}
              data-testid={`tab-${tab.id}`}
              className={cn(
                'min-h-11 px-3.5 rounded-xl text-sm whitespace-nowrap cursor-pointer border transition-colors select-none touch-manipulation',
                'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                tab.id === status
                  ? 'bg-primary-subtle border-primary text-primary-ink font-medium'
                  : 'border-transparent text-ink-muted hover:bg-surface hover:text-ink',
              )}
            >
              {tab.label}
              {count !== undefined && <span className="ml-1.5 tabular-nums text-xs">{count}</span>}
            </button>
          );
        })}
      </div>

      <ErrorBanner error={moderate.error} />

      {list.isPending ? (
        <TestimonialsSkeleton />
      ) : list.isError ? (
        <p role="alert" className="py-10 text-center text-sm text-danger-ink">
          Impossibile caricare le recensioni. Riprova tra poco.
        </p>
      ) : list.data.items.length === 0 ? (
        <p className="py-16 text-center text-sm text-ink-muted" data-testid="reviews-empty">
          {status === 'pending' ? 'Nessuna recensione in attesa di moderazione.' : 'Nessuna recensione in questa sezione.'}
        </p>
      ) : (
        <ul className="space-y-3">
          {list.data.items.map((review) => (
            <ReviewCard
              key={review.id}
              review={review}
              pending={moderate.isPending}
              onModerate={(decision, notes) => moderate.mutate({ id: review.id, body: { decision, notes } })}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

function ReviewCard({
  review,
  pending,
  onModerate,
}: {
  review: AdminTestimonial;
  pending: boolean;
  onModerate: (decision: 'approve' | 'reject', notes: string | null) => void;
}) {
  const [notes, setNotes] = useState('');
  const send = (decision: 'approve' | 'reject') => onModerate(decision, notes.trim() || null);

  return (
    <li className="bg-surface shadow-1 rounded-2xl p-4 border border-line space-y-3" data-testid="review-card">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-medium text-ink" data-testid="review-name">
          {review.name}
        </span>
        {review.location && <span className="text-sm text-ink-muted">{review.location}</span>}
        <Stars rating={review.rating} />
        <span className="ml-auto text-xs text-ink-muted">{formatDateTime(review.created_at)}</span>
      </div>
      {/* Visitor-written text: rendered as plain text, never as markup. */}
      <p className="text-sm whitespace-pre-line text-ink" data-testid="review-text">
        {review.text}
      </p>
      {review.admin_notes && <p className="text-xs text-ink-muted">Nota interna: {review.admin_notes}</p>}
      <div className="flex flex-wrap items-center gap-2">
        <label className="sr-only" htmlFor={`notes-${review.id}`}>
          Nota interna (facoltativa)
        </label>
        <input
          id={`notes-${review.id}`}
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          maxLength={500}
          placeholder="Nota interna (facoltativa)"
          className="flex-1 min-w-[12rem] min-h-11 rounded-xl bg-surface border border-line px-3 py-2 text-base md:text-sm focus:outline-hidden focus:ring-2 focus:ring-ring"
        />
        {review.status !== 'approved' && (
          <button
            type="button"
            disabled={pending}
            onClick={() => send('approve')}
            data-testid="review-approve"
            className="inline-flex min-h-11 items-center gap-1.5 px-3.5 rounded-xl bg-primary hover:bg-primary-hover text-on-primary transition-colors text-sm font-medium select-none touch-manipulation disabled:opacity-50 cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            <Check className="w-4 h-4" aria-hidden="true" /> Pubblica
          </button>
        )}
        {review.status !== 'rejected' && (
          <button
            type="button"
            disabled={pending}
            onClick={() => send('reject')}
            data-testid="review-reject"
            className="inline-flex min-h-11 items-center gap-1.5 px-3.5 rounded-xl border border-danger/40 text-danger-ink text-sm hover:bg-danger-subtle transition-colors select-none touch-manipulation disabled:opacity-50 cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            <X className="w-4 h-4" aria-hidden="true" /> {review.status === 'approved' ? 'Togli dal sito' : 'Rifiuta'}
          </button>
        )}
      </div>
    </li>
  );
}
