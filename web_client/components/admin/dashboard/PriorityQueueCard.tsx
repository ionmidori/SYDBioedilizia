'use client';

import Link from 'next/link';
import { ArrowRight, Eye, Lock, MessageSquare } from 'lucide-react';

import { useAdminShell } from '@/components/admin/AdminShellContext';
import { QUOTE_STATUS_CHIP, formatEuro } from '@/components/admin/quote-status';
import { StatusBadge } from '@/components/ui/status-badge';
import { getSlaBadge } from '@/lib/admin/admin-nav';
import type { PriorityQueueItem } from '@/types/admin-content';
import type { QuoteStatus } from '@/types/quote';

export function PriorityQueueCard({ items }: { items: PriorityQueueItem[] }) {
  const { openQuickPeek } = useAdminShell();

  return (
    <section
      aria-labelledby="priority-queue-heading"
      data-testid="priority-queue"
      className="bg-surface border border-line rounded-2xl p-5 shadow-1 flex flex-col gap-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 id="priority-queue-heading" className="text-sm font-semibold text-ink">
            Coda operativa prioritaria
          </h2>
          <p className="text-xs text-ink-muted mt-0.5">
            Ordinata per anzianità decrescente · soglia SLA 48 ore
          </p>
        </div>
        <Link
          href="/admin/quotes?status=open"
          className="inline-flex min-h-11 items-center gap-1 rounded-xl px-2.5 text-xs font-semibold text-primary-ink hover:bg-primary-subtle transition-colors select-none touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
        >
          <span>Vedi tutta la coda</span>
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
      </div>

      {items.length === 0 ? (
        <div className="rounded-xl border border-dashed border-line bg-canvas px-4 py-8 text-center text-sm text-ink-muted">
          Nessun preventivo in coda: tutto aggiornato.
        </div>
      ) : (
        <ul className="divide-y divide-line">
          {items.map((item) => {
            const sla = getSlaBadge(item.age_hours);
            const statusMeta = QUOTE_STATUS_CHIP[item.status as QuoteStatus] ?? {
              label: item.status,
              tone: 'neutral' as const,
            };

            return (
              <li
                key={item.project_id}
                data-testid="priority-queue-row"
                className="py-3 first:pt-0 last:pb-0 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Link
                      href={`/admin/quotes/${encodeURIComponent(item.project_id)}`}
                      className="text-sm font-semibold text-ink hover:text-primary-ink transition-colors tabular-nums truncate"
                    >
                      {item.quote_number || 'Bozza senza numero'}
                    </Link>
                    <span className="text-sm text-ink-muted truncate">
                      {item.client_display_name || 'Cliente'}
                    </span>
                    <StatusBadge tone={statusMeta.tone}>{statusMeta.label}</StatusBadge>
                    {sla && <StatusBadge tone={sla.tone} className="tabular-nums">{sla.label}</StatusBadge>}
                  </div>

                  <div className="flex flex-wrap items-center gap-2 text-xs text-ink-muted">
                    {item.room_summary && <span className="truncate max-w-[260px]">{item.room_summary}</span>}
                    {item.has_followup && (
                      <span className="inline-flex items-center gap-1 text-warning-ink font-medium">
                        <MessageSquare className="h-3 w-3" aria-hidden="true" />
                        Aggiornamento cliente
                      </span>
                    )}
                    {item.locked_by && (
                      <span className="inline-flex items-center gap-1 text-ink-subtle">
                        <Lock className="h-3 w-3" aria-hidden="true" />
                        In lavorazione
                      </span>
                    )}
                  </div>
                </div>

                <div className="flex items-center justify-between sm:justify-end gap-2 shrink-0">
                  <span className="text-sm font-semibold text-ink tabular-nums mr-1">
                    {formatEuro(item.grand_total)}
                  </span>
                  <button
                    type="button"
                    onClick={() => openQuickPeek(item.project_id)}
                    aria-label={`Anteprima ${item.quote_number || item.project_id}`}
                    className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-canvas px-3 text-xs font-semibold text-ink hover:bg-surface-muted transition-colors select-none touch-manipulation cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    <Eye className="h-3.5 w-3.5 text-ink-muted" aria-hidden="true" />
                    <span>Anteprima</span>
                  </button>
                  <Link
                    href={`/admin/quotes/${encodeURIComponent(item.project_id)}`}
                    aria-label={`Apri dossier ${item.quote_number || item.project_id}`}
                    className="inline-flex min-h-11 items-center justify-center rounded-xl border border-line bg-surface px-3 text-xs font-semibold text-primary-ink hover:bg-primary-subtle transition-colors select-none touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    Apri
                  </Link>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
