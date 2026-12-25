import Link from 'next/link';
import { MessagesSquare } from 'lucide-react';

import { formatDateTime, QUOTE_STATUS_CHIP } from '@/components/admin/quote-status';
import { confirmLeave } from '@/lib/admin/unsaved-guard';
import { StatusBadge } from '@/components/ui/status-badge';
import type { ClientQuoteRef } from '@/types/admin-quote';

/**
 * The client works in one chat at a time and each has its quote. Says when they left the chat of
 * this one, and links their other quotes. Nothing is locked for the team: they go on as before.
 */
export function ClientOtherQuotes({ chatFrozen = false, quotes = [] }: {
  chatFrozen?: boolean;
  quotes?: readonly ClientQuoteRef[];
}) {
  if (!chatFrozen && quotes.length === 0) return null;
  return (
    <section
      aria-label="Altre chat del cliente"
      data-testid="client-other-quotes"
      className="bg-surface shadow-1 rounded-2xl p-4 border border-line space-y-2"
    >
      {chatFrozen && (
        <p className="flex items-start gap-2 text-sm text-ink">
          <MessagesSquare className="mt-0.5 h-4 w-4 shrink-0 text-primary-ink" aria-hidden="true" />
          <span>
            <span className="font-medium">Il cliente ha aperto un&apos;altra chat.</span>{' '}
            <span className="text-ink-muted">
              Può leggere questo preventivo, non modificarlo. Tu puoi continuare e inviarlo come sempre.
            </span>
          </span>
        </p>
      )}
      {quotes.length > 0 && (
        <>
          <h2 className="text-xs font-semibold uppercase tracking-wide text-primary-ink">
            Altri preventivi dello stesso cliente
          </h2>
          <ul className="space-y-1">
            {quotes.map((quote) => {
              const status = QUOTE_STATUS_CHIP[quote.status];
              return (
                <li key={quote.project_id} className="flex flex-wrap items-center gap-2 text-sm">
                  <Link
                    href={`/admin/quotes/${encodeURIComponent(quote.project_id)}`}
                    onClick={(event) => {
                      if (!confirmLeave()) event.preventDefault();
                    }}
                    className="inline-flex min-h-11 items-center rounded-md font-medium text-primary-ink underline underline-offset-2 tabular-nums focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    {quote.quote_number ?? 'Preventivo senza numero'}
                  </Link>
                  <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
                  {quote.updated_at && (
                    <span className="text-xs text-ink-muted">{formatDateTime(quote.updated_at)}</span>
                  )}
                </li>
              );
            })}
          </ul>
        </>
      )}
    </section>
  );
}
