'use client';

import * as React from 'react';
import Link from 'next/link';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { CircleAlert, RefreshCw } from 'lucide-react';

import { ApprovalsTrendChart } from '@/components/admin/dashboard/ApprovalsTrendChart';
import { ConversionFunnelCard } from '@/components/admin/dashboard/ConversionFunnelCard';
import { DashboardSkeleton } from '@/components/admin/dashboard/DashboardSkeleton';
import { PriorityQueueCard } from '@/components/admin/dashboard/PriorityQueueCard';
import { SystemHealthCard } from '@/components/admin/dashboard/SystemHealthCard';
import { formatDateTime, formatEuro } from '@/components/admin/quote-status';
import { StatusBadge } from '@/components/ui/status-badge';
import { useAdminKpis } from '@/hooks/admin/use-admin';
import { formatAgeCompact } from '@/lib/admin/admin-nav';
import { cn } from '@/lib/utils';
import { kpiRangeSchema, type AdminKpis, type KpiRange } from '@/types/admin-content';

const RANGE_OPTIONS: ReadonlyArray<{ id: KpiRange; label: string }> = [
  { id: '7d', label: '7g' },
  { id: '30d', label: '30g' },
  { id: '90d', label: '90g' },
  { id: 'all', label: 'Tutto' },
];

/** Counts shown on the overview strip and system health rows. */
export function summarize(kpis: AdminKpis) {
  const by = kpis.by_status;
  const n = (key: string) => by[key] ?? 0;
  return {
    toWork: n('pending_review') + n('in_review'),
    approved: n('approved') + n('sent'),
    rejected: n('rejected'),
    drafts: n('draft'),
    sent: n('sent'),
  };
}

function formatPercent(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return '—';
  return `${value.toLocaleString('it-IT', { maximumFractionDigits: 1 })}%`;
}

function KpiCard({
  label,
  value,
  hint,
  badge,
  testId,
  href,
}: {
  label: string;
  value: React.ReactNode;
  hint?: React.ReactNode;
  badge?: React.ReactNode;
  testId: string;
  href?: string;
}) {
  const content = (
    <div className="flex flex-col justify-between h-full gap-1.5">
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs font-medium text-ink-muted">{label}</p>
        {badge}
      </div>
      <p className="text-2xl font-semibold text-ink tabular-nums tracking-tight" data-testid={testId}>
        {value}
      </p>
      {hint && <p className="text-xs text-ink-muted">{hint}</p>}
    </div>
  );

  const boxClass =
    'bg-surface shadow-1 rounded-2xl p-4 border border-line block h-full focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring';

  return (
    <li>
      {href ? (
        <Link href={href} className={`${boxClass} hover:border-primary/50 transition-colors`}>
          {content}
        </Link>
      ) : (
        <div className={boxClass}>{content}</div>
      )}
    </li>
  );
}

export function KpiDashboard() {
  const router = useRouter();
  const pathname = usePathname() ?? '/admin';
  const searchParams = useSearchParams();

  const parsedRange = kpiRangeSchema.safeParse(searchParams.get('range'));
  const range: KpiRange = parsedRange.success ? parsedRange.data : '30d';

  const kpis = useAdminKpis(range);

  const handleRangeChange = (next: KpiRange) => {
    const params = new URLSearchParams(searchParams.toString());
    if (next === '30d') {
      params.delete('range');
    } else {
      params.set('range', next);
    }
    const qs = params.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  };

  if (kpis.isPending) {
    return <DashboardSkeleton />;
  }

  if (kpis.isError) {
    return (
      <p role="alert" className="py-10 text-center text-sm text-danger-ink">
        Impossibile caricare i dati. Riprova tra poco.
      </p>
    );
  }

  const data = kpis.data;
  const s = summarize(data);

  return (
    <section className="space-y-6" aria-labelledby="dash-title" data-testid="kpi-dashboard">
      {/* Header + Period selector + Refresh */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 id="dash-title" className="text-2xl font-semibold tracking-tight text-ink">
            Panoramica
          </h1>
          <p className="text-sm text-ink-muted mt-0.5">
            Aggiornata alle {formatDateTime(data.generated_at)}.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div
            role="group"
            aria-label="Periodo di analisi"
            className="inline-flex rounded-xl bg-surface-muted p-1 border border-line"
          >
            {RANGE_OPTIONS.map((option) => {
              const selected = range === option.id;
              return (
                <button
                  key={option.id}
                  type="button"
                  aria-pressed={selected}
                  onClick={() => handleRangeChange(option.id)}
                  className={cn(
                    'min-h-11 px-3 rounded-lg text-xs font-semibold transition-colors select-none touch-manipulation cursor-pointer',
                    'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                    selected ? 'bg-surface text-ink shadow-2xs' : 'text-ink-muted hover:text-ink',
                  )}
                >
                  {option.label}
                </button>
              );
            })}
          </div>

          <button
            type="button"
            onClick={() => void kpis.refetch()}
            disabled={kpis.isFetching}
            className="inline-flex min-h-11 items-center gap-1.5 px-3.5 rounded-xl border border-line bg-surface text-sm font-medium text-ink hover:bg-surface-muted transition-colors select-none touch-manipulation disabled:opacity-50 cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            <RefreshCw className={`w-4 h-4 ${kpis.isFetching ? 'animate-spin' : ''}`} aria-hidden="true" />
            <span>Aggiorna</span>
          </button>
        </div>
      </div>

      {data.period_truncated && (
        <p className="inline-flex items-center gap-2 rounded-xl border border-warning/30 bg-warning-subtle px-3.5 py-2 text-xs text-warning-ink">
          <CircleAlert className="h-4 w-4 shrink-0" aria-hidden="true" />
          Analisi del periodo calcolata sugli ultimi 500 preventivi aggiornati.
        </p>
      )}

      {/* 4-card KPI Strip */}
      <ul aria-label="Indicatori" className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <KpiCard
          label="Da lavorare"
          value={String(s.toWork)}
          hint="da revisionare o in revisione"
          badge={
            data.sla_breaches_48h > 0 ? (
              <StatusBadge tone="danger" className="tabular-nums">
                {data.sla_breaches_48h} oltre 48h
              </StatusBadge>
            ) : undefined
          }
          testId="kpi-to-work"
          href="/admin/quotes?status=open"
        />

        <KpiCard
          label="Pipeline aperta"
          value={formatEuro(data.pending_value)}
          hint={data.pending_truncated ? 'somma parziale (oltre 500 preventivi)' : 'IVA inclusa'}
          testId="kpi-pending-value"
          href="/admin/quotes?status=open"
        />

        <KpiCard
          label="Tempo mediano risposta"
          value={formatAgeCompact(data.median_response_hours)}
          hint={
            data.median_response_hours === null
              ? 'nessun preventivo deciso nel periodo'
              : 'da invio cliente ad approvazione'
          }
          testId="kpi-response-time"
        />

        <KpiCard
          label="Conversione periodo"
          value={formatPercent(data.conversion_rate)}
          hint={
            <>
              <span data-testid="kpi-approved" className="font-semibold text-ink tabular-nums">
                {s.approved}
              </span>{' '}
              approvati · {s.sent} inviati
            </>
          }
          testId="kpi-conversion"
          href="/admin/quotes?status=approved"
        />
      </ul>

      {/* Analytics Row: 7 + 5 */}
      <div className="grid lg:grid-cols-12 gap-4 items-stretch">
        <div className="lg:col-span-7">
          <ApprovalsTrendChart
            series={data.series}
            onSelectBucket={() => router.push('/admin/quotes?status=approved')}
          />
        </div>
        <div className="lg:col-span-5">
          <ConversionFunnelCard
            funnel={data.funnel}
            rooms={data.room_distribution}
            media={data.media_activity}
          />
        </div>
      </div>

      {/* Operational Row: 8 + 4 */}
      <div className="grid lg:grid-cols-12 gap-4 items-start">
        <div className="lg:col-span-8">
          <PriorityQueueCard items={data.priority_queue} />
        </div>
        <div className="lg:col-span-4">
          <SystemHealthCard data={data} drafts={s.drafts} />
        </div>
      </div>
    </section>
  );
}
