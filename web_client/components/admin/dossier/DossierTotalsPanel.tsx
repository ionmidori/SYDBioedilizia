'use client';

import { EstimateRange } from '@/components/admin/dossier/EstimateRange';
import { formatEuro } from '@/components/admin/quote-status';
import type { PriceEstimate } from '@/types/quote';

export function DossierTotalsPanel({
  notes,
  vatPercent,
  editable,
  draftShown,
  dirty,
  vatInvalid,
  showErrors,
  totals,
  savedGrandTotal,
  estimate,
  onNotesChange,
  onVatChange,
  embedded = false,
}: {
  notes: string;
  vatPercent: number;
  editable: boolean;
  draftShown: boolean;
  dirty: boolean;
  vatInvalid: boolean;
  showErrors: boolean;
  totals: { subtotal: number; vatAmount: number; grandTotal: number };
  savedGrandTotal: number;
  estimate: PriceEstimate | null | undefined;
  onNotesChange: (next: string) => void;
  onVatChange: (next: number) => void;
  embedded?: boolean;
}) {
  const Container = embedded ? 'div' : 'section';
  return (
    <Container
      className={embedded ? 'space-y-4' : 'bg-surface shadow-1 rounded-2xl p-4 border border-line space-y-4'}
      data-testid="totals-panel"
    >
      <label className="block space-y-1.5">
        <span className="text-xs font-semibold uppercase tracking-wide text-primary-ink">
          Note per il cliente <span className="normal-case font-normal text-ink-muted">(compaiono nel PDF)</span>
        </span>
        <textarea
          value={notes}
          disabled={!editable}
          onChange={(e) => onNotesChange(e.target.value)}
          rows={3}
          maxLength={4000}
          data-testid="admin-notes"
          className="w-full rounded-xl bg-surface border border-line px-3 py-2 text-base md:text-sm focus:outline-hidden focus:ring-2 focus:ring-ring disabled:opacity-60"
        />
      </label>

      <dl className="ml-auto max-w-xs space-y-1.5 text-sm">
        <div className="flex justify-between gap-4">
          <dt className="text-ink-muted">Imponibile</dt>
          <dd className="tabular-nums" data-testid="totals-subtotal">
            {formatEuro(totals.subtotal)}
          </dd>
        </div>
        <div className="flex justify-between items-center gap-4">
          <dt className="text-ink-muted">
            <label htmlFor="vat-percent">IVA %</label>
          </dt>
          <dd className="flex items-center gap-2">
            <input
              id="vat-percent"
              type="number"
              inputMode="decimal"
              step="any"
              min={0}
              max={50}
              value={Number.isFinite(vatPercent) ? vatPercent : ''}
              disabled={!editable}
              onChange={(e) => onVatChange(e.target.value === '' ? Number.NaN : Number(e.target.value))}
              aria-invalid={draftShown && vatInvalid}
              data-testid="vat-percent"
              className="w-20 min-h-11 rounded-lg bg-surface border border-line px-2 py-1 text-right text-base md:text-sm tabular-nums disabled:opacity-60 focus:outline-hidden focus:ring-2 focus:ring-ring"
            />
            <span className="tabular-nums w-24 text-right" data-testid="totals-vat">
              {formatEuro(totals.vatAmount)}
            </span>
          </dd>
        </div>
        <div className="flex justify-between gap-4 border-t border-line pt-1.5 text-base font-semibold">
          <dt>Totale</dt>
          <dd className="tabular-nums" data-testid="totals-grand">
            {formatEuro(totals.grandTotal)}
          </dd>
        </div>
        {dirty && (
          <div className="flex justify-between gap-4 text-xs text-ink-muted">
            <dt>Versione salvata</dt>
            <dd className="tabular-nums">{formatEuro(savedGrandTotal)}</dd>
          </div>
        )}
      </dl>

      <EstimateRange estimate={estimate} />
      {vatInvalid && showErrors && (
        <p role="alert" className="text-sm text-danger-ink">
          L&apos;IVA deve essere tra 0 e 50%.
        </p>
      )}
      <p className="text-xs text-ink-subtle">Il server ricalcola i totali al salvataggio.</p>
    </Container>
  );
}
