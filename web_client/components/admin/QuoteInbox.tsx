'use client';

import Link from 'next/link';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useMemo, useState } from 'react';
import { Eye, ImageIcon, Lock, MessageSquare, Search, X } from 'lucide-react';

import { useAdminShell } from '@/components/admin/AdminShellContext';
import {
  DELIVERY_STATUS_CHIP,
  formatDateTime,
  formatEuro,
  INBOX_FILTERS,
  type InboxFilterId,
  QUOTE_STATUS_CHIP,
} from '@/components/admin/quote-status';
import { Skeleton } from '@/components/ui/skeleton';
import { StatusBadge } from '@/components/ui/status-badge';
import { useAdminQuotes } from '@/hooks/admin/use-admin';
import { computeAgeHours, getSlaBadge } from '@/lib/admin/admin-nav';
import { cn } from '@/lib/utils';
import type { AdminQuoteListItem } from '@/types/admin-quote';

function parseFilterId(raw: string | null): InboxFilterId {
  const match = INBOX_FILTERS.find((f) => f.id === raw);
  return match ? match.id : 'open';
}

export function InboxSkeleton() {
  return (
    <div role="status" aria-label="Caricamento" data-testid="inbox-loading" className="space-y-2.5">
      {Array.from({ length: 4 }, (_, i) => (
        <div key={i} className="rounded-2xl border border-line bg-surface p-4 space-y-3">
          <div className="flex items-start justify-between gap-4">
            <div className="space-y-2 flex-1">
              <Skeleton className="h-4 w-56 rounded" />
              <Skeleton className="h-3.5 w-3/4 rounded" />
            </div>
            <Skeleton className="h-5 w-24 rounded" />
          </div>
          <div className="flex items-center gap-2">
            <Skeleton className="h-5 w-24 rounded-full" />
            <Skeleton className="h-5 w-20 rounded-full" />
          </div>
        </div>
      ))}
    </div>
  );
}

/**
 * Admin inbox: who asked, for what, how much, in which state, with 48h SLA aging
 * and in-place Quick-Peek Drawer.
 * Search is an exact token match on the backend, applied on submit, synced in URL.
 */
export function QuoteInbox() {
  const router = useRouter();
  const pathname = usePathname() ?? '/admin/quotes';
  const searchParams = useSearchParams();

  const urlFilterId = parseFilterId(searchParams.get('status'));
  const urlQuery = (searchParams.get('q') ?? '').trim();

  const urlKey = `${urlFilterId}|${urlQuery}`;
  const [prevUrlKey, setPrevUrlKey] = useState(urlKey);
  const [filterId, setFilterId] = useState<InboxFilterId>(urlFilterId);
  const [draft, setDraft] = useState(urlQuery);
  const [query, setQuery] = useState(urlQuery);

  if (urlKey !== prevUrlKey) {
    setPrevUrlKey(urlKey);
    setFilterId(urlFilterId);
    setQuery(urlQuery);
    setDraft(urlQuery);
  }

  const syncUrl = (nextFilter: InboxFilterId, nextQuery: string) => {
    const params = new URLSearchParams();
    if (nextFilter !== 'open') params.set('status', nextFilter);
    if (nextQuery) params.set('q', nextQuery);
    const qs = params.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  };

  const handleSelectFilter = (next: InboxFilterId) => {
    setFilterId(next);
    syncUrl(next, query);
  };

  const handleApplyQuery = (nextQuery: string) => {
    const trimmed = nextQuery.trim();
    setQuery(trimmed);
    setDraft(trimmed);
    syncUrl(filterId, trimmed);
  };

  const filters = useMemo(() => {
    const status = INBOX_FILTERS.find((f) => f.id === filterId)?.status;
    return { status, q: query || undefined };
  }, [filterId, query]);

  const quotes = useAdminQuotes(filters);
  const rows = quotes.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <section className="space-y-5" aria-labelledby="inbox-title">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 id="inbox-title" className="text-2xl font-semibold tracking-tight text-ink">
            Preventivi
          </h1>
          <p className="text-sm text-ink-muted">Richieste dei clienti da revisionare, approvare e inviare.</p>
        </div>

        <form
          role="search"
          onSubmit={(event) => {
            event.preventDefault();
            handleApplyQuery(draft);
          }}
          className="flex items-center gap-2 w-full sm:w-auto"
        >
          <label htmlFor="inbox-search" className="sr-only">
            Cerca per numero, nome o email
          </label>
          <div className="relative flex-1 sm:w-80">
            <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-ink-subtle" aria-hidden="true" />
            <input
              id="inbox-search"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              placeholder="PRV-2026-0042, Rossi o email"
              className="w-full min-h-11 pl-9 pr-9 py-2 rounded-xl bg-surface border border-line text-base md:text-sm focus:outline-hidden focus:ring-2 focus:ring-ring"
            />
            {query && (
              <button
                type="button"
                aria-label="Cancella ricerca"
                onClick={() => handleApplyQuery('')}
                className="absolute right-1 top-1/2 -translate-y-1/2 inline-flex h-9 w-9 items-center justify-center rounded-lg text-ink-muted hover:text-ink cursor-pointer"
              >
                <X className="w-4 h-4" aria-hidden="true" />
              </button>
            )}
          </div>
          <button
            type="submit"
            className="min-h-11 px-4 rounded-xl bg-primary-subtle border border-primary/25 text-primary-ink hover:bg-primary hover:text-on-primary transition-colors text-sm font-medium select-none touch-manipulation cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            Cerca
          </button>
        </form>
      </div>

      <div role="tablist" aria-label="Filtra per stato" className="flex gap-1 overflow-x-auto pb-1">
        {INBOX_FILTERS.map((filter) => (
          <button
            key={filter.id}
            role="tab"
            type="button"
            aria-selected={filter.id === filterId}
            onClick={() => handleSelectFilter(filter.id)}
            className={cn(
              'min-h-11 px-3.5 rounded-xl text-sm whitespace-nowrap cursor-pointer border transition-colors select-none touch-manipulation',
              'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
              filter.id === filterId
                ? 'bg-primary-subtle border-primary text-primary-ink font-medium'
                : 'border-transparent text-ink-muted hover:bg-surface hover:text-ink',
            )}
          >
            {filter.label}
          </button>
        ))}
      </div>

      {quotes.isPending ? (
        <InboxSkeleton />
      ) : quotes.isError ? (
        <p role="alert" className="py-10 text-center text-sm text-danger-ink">
          Impossibile caricare i preventivi. Riprova tra poco.
        </p>
      ) : rows.length === 0 ? (
        <p className="py-16 text-center text-sm text-ink-muted" data-testid="inbox-empty">
          {query ? `Nessun preventivo trovato per «${query}».` : 'Nessun preventivo in questa sezione.'}
        </p>
      ) : (
        <ul className="space-y-2.5" data-testid="inbox-list">
          {rows.map((row) => (
            <InboxRow key={row.project_id} row={row} />
          ))}
        </ul>
      )}

      {quotes.hasNextPage && (
        <div className="flex justify-center">
          <button
            type="button"
            onClick={() => void quotes.fetchNextPage()}
            disabled={quotes.isFetchingNextPage}
            className="min-h-11 px-4 rounded-xl border border-line bg-surface text-sm font-medium hover:bg-surface-muted transition-colors select-none touch-manipulation disabled:opacity-50 cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            {quotes.isFetchingNextPage ? 'Caricamento…' : 'Carica altri'}
          </button>
        </div>
      )}
    </section>
  );
}

function InboxRow({ row }: { row: AdminQuoteListItem }) {
  const { openQuickPeek } = useAdminShell();
  const status = QUOTE_STATUS_CHIP[row.status];
  const delivery = DELIVERY_STATUS_CHIP[row.delivery_status];
  const client = row.client_display_name || (row.client_is_guest ? 'Cliente ospite' : 'Cliente senza nome');
  const isOpen = row.status === 'pending_review' || row.status === 'in_review';
  const sla = isOpen ? getSlaBadge(computeAgeHours(row.created_at ?? row.updated_at)) : null;

  return (
    <li
      data-testid="inbox-row"
      className="rounded-2xl bg-surface shadow-1 border border-line hover:border-primary/50 transition-colors p-4 flex flex-col sm:flex-row sm:items-center gap-3"
    >
      <Link
        href={`/admin/quotes/${encodeURIComponent(row.project_id)}`}
        className="block flex-1 min-w-0 rounded-xl focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
      >
        <div className="flex flex-wrap items-start gap-x-4 gap-y-2">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-baseline gap-x-2">
              <span className="font-semibold tabular-nums text-primary-ink" data-testid="inbox-number">
                {row.quote_number ?? 'Senza numero'}
              </span>
              <span className="text-ink-subtle">·</span>
              <span className="font-medium text-ink truncate" data-testid="inbox-client">
                {client}
              </span>
              {row.client_email && <span className="text-xs text-ink-muted truncate">{row.client_email}</span>}
            </div>
            {row.summary && <p className="mt-1 text-sm text-ink-muted line-clamp-2">{row.summary}</p>}
          </div>
          <div className="text-right shrink-0">
            <div className="font-semibold tabular-nums text-ink">{formatEuro(row.grand_total)}</div>
            <div className="text-xs text-ink-muted tabular-nums">{row.item_count} voci</div>
          </div>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-ink-muted">
          <StatusBadge tone={status.tone} data-testid="inbox-status">
            {status.label}
          </StatusBadge>
          {delivery && <StatusBadge tone={delivery.tone}>{delivery.label}</StatusBadge>}
          {sla && (
            <StatusBadge tone={sla.tone} data-testid="inbox-sla" className="tabular-nums">
              {sla.label}
            </StatusBadge>
          )}
          {row.channel === 'chat' && (
            <span className="inline-flex items-center gap-1">
              <MessageSquare className="w-3.5 h-3.5" aria-hidden="true" /> da chat
            </span>
          )}
          {row.thumbnail_media_id && (
            <span className="inline-flex items-center gap-1">
              <ImageIcon className="w-3.5 h-3.5" aria-hidden="true" /> con foto
            </span>
          )}
          {row.locked_by && (
            <span className="inline-flex items-center gap-1 text-info-ink">
              <Lock className="w-3.5 h-3.5" aria-hidden="true" /> in revisione da un admin
            </span>
          )}
          <span className="ml-auto">Aggiornato {formatDateTime(row.updated_at)}</span>
        </div>
      </Link>

      <div className="flex sm:flex-col justify-end shrink-0 border-t sm:border-t-0 sm:border-l border-line pt-2.5 sm:pt-0 sm:pl-3">
        <button
          type="button"
          onClick={() => openQuickPeek(row.project_id)}
          aria-label={`Anteprima ${row.quote_number ?? row.project_id}`}
          className="inline-flex min-h-11 items-center justify-center gap-1.5 rounded-xl border border-line bg-canvas px-3 text-xs font-semibold text-ink hover:bg-surface-muted transition-colors select-none touch-manipulation cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
        >
          <Eye className="h-3.5 w-3.5 text-ink-muted" aria-hidden="true" />
          <span>Anteprima</span>
        </button>
      </div>
    </li>
  );
}
