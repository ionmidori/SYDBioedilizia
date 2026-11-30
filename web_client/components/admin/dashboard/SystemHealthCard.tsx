'use client';

import Link from 'next/link';
import { ArrowRight } from 'lucide-react';

import { formatDateTime, formatEuro } from '@/components/admin/quote-status';
import { StatusBadge } from '@/components/ui/status-badge';
import type { AdminKpis } from '@/types/admin-content';

export function SystemHealthCard({ data, drafts }: { data: AdminKpis; drafts: number }) {
  const pendingReviews = data.testimonials.pending;
  const deliveryIssues = data.delivery_issues_count;
  const incompleteErasures = data.gdpr_health.incomplete_erasure_jobs;
  const lastRunStatus = data.gdpr_health.last_lifecycle_status;
  const lastRunLabel = data.gdpr_health.last_lifecycle_run_at
    ? formatDateTime(data.gdpr_health.last_lifecycle_run_at)
    : 'Mai eseguito';

  return (
    <div className="flex flex-col gap-4">
      <section
        aria-labelledby="system-health-heading"
        className="bg-surface border border-line rounded-2xl p-5 shadow-1 space-y-3"
      >
        <h2 id="system-health-heading" className="text-sm font-semibold text-ink">
          Salute sistema &amp; azioni rapide
        </h2>

        <ul className="divide-y divide-line text-sm">
          <li>
            <Link
              href="/admin/testimonials?status=pending"
              className="flex min-h-11 items-center justify-between gap-2 py-1.5 hover:text-primary-ink transition-colors"
            >
              <span className="text-ink-muted">Recensioni da moderare</span>
              <StatusBadge
                tone={pendingReviews > 0 ? 'warning' : 'success'}
                data-testid="kpi-reviews"
                className="tabular-nums"
              >
                {pendingReviews}
              </StatusBadge>
            </Link>
          </li>

          <li>
            <Link
              href="/admin/quotes?status=sent"
              className="flex min-h-11 items-center justify-between gap-2 py-1.5 hover:text-primary-ink transition-colors"
            >
              <span className="text-ink-muted">Anomalie consegna email</span>
              <StatusBadge tone={deliveryIssues > 0 ? 'danger' : 'success'} className="tabular-nums">
                {deliveryIssues}
              </StatusBadge>
            </Link>
          </li>

          <li>
            <Link
              href="/admin/gdpr"
              className="flex min-h-11 items-center justify-between gap-2 py-1.5 hover:text-primary-ink transition-colors"
            >
              <span className="min-w-0">
                <span className="block text-ink-muted leading-tight">Ultimo ciclo GDPR</span>
                <span className="block text-[11px] text-ink-subtle truncate">{lastRunLabel}</span>
              </span>
              <StatusBadge
                tone={
                  lastRunStatus === 'ok'
                    ? 'success'
                    : lastRunStatus === 'partial_errors'
                      ? 'warning'
                      : 'neutral'
                }
              >
                {lastRunStatus === 'ok' ? 'OK' : lastRunStatus === 'partial_errors' ? 'Parziale' : '—'}
              </StatusBadge>
            </Link>
          </li>

          <li>
            <Link
              href="/admin/gdpr"
              className="flex min-h-11 items-center justify-between gap-2 py-1.5 hover:text-primary-ink transition-colors"
            >
              <span className="text-ink-muted">Cancellazioni incomplete</span>
              <StatusBadge tone={incompleteErasures > 0 ? 'danger' : 'success'} className="tabular-nums">
                {incompleteErasures}
              </StatusBadge>
            </Link>
          </li>

          <li>
            <Link
              href="/admin/quotes?status=all"
              className="flex min-h-11 items-center justify-between gap-2 py-1.5 hover:text-primary-ink transition-colors"
            >
              <span className="text-ink-muted">Bozze clienti non inviate</span>
              <StatusBadge tone="neutral" data-testid="kpi-drafts" className="tabular-nums">
                {drafts}
              </StatusBadge>
            </Link>
          </li>
        </ul>
      </section>

      <section
        aria-labelledby="recent-approvals-heading"
        data-testid="recent-approvals"
        className="bg-surface border border-line rounded-2xl p-5 shadow-1 space-y-3"
      >
        <div className="flex items-center justify-between gap-2">
          <h2 id="recent-approvals-heading" className="text-sm font-semibold text-ink">
            Ultimi approvati
          </h2>
          <Link
            href="/admin/quotes?status=approved"
            className="inline-flex items-center gap-1 text-xs font-medium text-primary-ink hover:underline"
          >
            Tutti
            <ArrowRight className="h-3 w-3" aria-hidden="true" />
          </Link>
        </div>

        {data.recent_approvals.length === 0 ? (
          <p className="text-sm text-ink-muted">Nessun preventivo approvato.</p>
        ) : (
          <ul className="divide-y divide-line">
            {data.recent_approvals.map((item) => (
              <li key={item.project_id}>
                <Link
                  href={`/admin/quotes/${encodeURIComponent(item.project_id)}`}
                  className="flex min-h-11 items-center justify-between gap-3 py-1.5 hover:text-primary-ink transition-colors"
                >
                  <span className="min-w-0">
                    <span className="block text-sm font-medium text-ink tabular-nums truncate">
                      {item.quote_number ?? 'Senza numero'}
                    </span>
                    <span className="block text-xs text-ink-muted truncate">
                      {item.client_display_name ?? 'Cliente'}
                    </span>
                  </span>
                  <span className="text-sm font-semibold text-ink tabular-nums shrink-0">
                    {formatEuro(item.grand_total)}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
