'use client';

import Link from 'next/link';
import { useEffect } from 'react';
import { ArrowLeft } from 'lucide-react';

import { useAdminShell } from '@/components/admin/AdminShellContext';
import { formatEuro, type StatusMeta } from '@/components/admin/quote-status';
import { StatusBadge } from '@/components/ui/status-badge';
import { confirmLeave } from '@/lib/admin/unsaved-guard';

export function DossierHeader({
  quoteNumber,
  clientName,
  statusChip,
  deliveryChip,
  grandTotal,
}: {
  quoteNumber: string;
  clientName: string;
  statusChip: StatusMeta;
  deliveryChip: StatusMeta | null;
  grandTotal: number;
}) {
  const { setBreadcrumbLabel } = useAdminShell();

  useEffect(() => {
    setBreadcrumbLabel(quoteNumber);
    return () => setBreadcrumbLabel(null);
  }, [quoteNumber, setBreadcrumbLabel]);

  return (
    <div className="space-y-3">
      {/* Mobile uses AdminMobileHeader's sticky "Torna ai Preventivi" bar; keep this back link on desktop only. */}
      <Link
        href="/admin/quotes"
        onClick={(event) => {
          if (!confirmLeave()) event.preventDefault();
        }}
        className="hidden md:inline-flex min-h-11 items-center gap-1.5 rounded-xl px-1 text-sm text-ink-muted hover:text-ink transition-colors select-none touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
      >
        <ArrowLeft className="w-4 h-4" aria-hidden="true" />
        <span>Preventivi</span>
      </Link>

      <header className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <h1 className="text-2xl font-semibold tabular-nums text-primary-ink" data-testid="dossier-number">
          {quoteNumber}
        </h1>
        <span className="text-lg text-ink" data-testid="dossier-client">
          {clientName}
        </span>
        <StatusBadge tone={statusChip.tone} data-testid="dossier-status">
          {statusChip.label}
        </StatusBadge>
        {deliveryChip && (
          <StatusBadge tone={deliveryChip.tone} data-testid="dossier-delivery">
            {deliveryChip.label}
          </StatusBadge>
        )}
        <span className="ml-auto text-xl font-semibold text-ink tabular-nums" data-testid="dossier-total">
          {formatEuro(grandTotal)}
        </span>
      </header>
    </div>
  );
}
