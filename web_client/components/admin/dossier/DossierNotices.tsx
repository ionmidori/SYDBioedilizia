'use client';

import { CheckCircle2, Lock, MessageSquare, TriangleAlert } from 'lucide-react';

import { ErrorBanner } from '@/components/admin/dossier/ErrorBanner';
import { formatDateTime } from '@/components/admin/quote-status';
import type { QuoteStatus } from '@/types/quote';

const SENT_BEFORE_STATUSES: ReadonlySet<QuoteStatus> = new Set(['draft', 'pending_review', 'in_review', 'approved']);

export function DossierNotices({
  notice,
  stale,
  lockedByOther,
  status,
  pdfReady,
  pdfPreviewUrl,
  regeneratePending,
  onRegeneratePdf,
  followup,
  alreadySent,
  sentTo,
  sentAt,
  reviewReason,
  error,
  onReload,
  onJumpToChat,
}: {
  notice: string | null;
  stale: boolean;
  lockedByOther: boolean;
  status: QuoteStatus;
  pdfReady: boolean;
  pdfPreviewUrl: string | null;
  regeneratePending: boolean;
  onRegeneratePdf: () => void;
  followup: { requested_at?: string | null; count: number } | null;
  alreadySent: boolean;
  sentTo: string;
  sentAt: string | null;
  reviewReason: string | null | undefined;
  error: unknown;
  onReload: () => void;
  onJumpToChat?: () => void;
}) {
  return (
    <div className="space-y-3">
      {notice && (
        <p
          role="status"
          data-testid="notice"
          className="flex items-center gap-2 rounded-xl border border-success/30 bg-success-subtle px-4 py-3 text-sm text-success-ink"
        >
          <CheckCircle2 className="w-4 h-4 shrink-0" aria-hidden="true" /> {notice}
        </p>
      )}
      {stale && (
        <div
          role="alert"
          data-testid="stale-banner"
          className="flex flex-wrap items-center gap-3 rounded-xl border border-warning/30 bg-warning-subtle px-4 py-3 text-sm text-warning-ink"
        >
          <span className="flex-1 min-w-[12rem]">
            Modificato da un altro admin: le tue modifiche non salvate partono da una versione precedente.
          </span>
          <button
            type="button"
            onClick={onReload}
            className="min-h-11 px-3 rounded-xl border border-warning/40 hover:bg-warning-subtle transition-colors select-none touch-manipulation cursor-pointer"
          >
            Scarta le mie modifiche e ricarica
          </button>
        </div>
      )}
      {lockedByOther && (
        <p
          role="status"
          data-testid="locked-banner"
          className="flex items-center gap-2 rounded-xl border border-info/30 bg-info-subtle px-4 py-3 text-sm text-info-ink"
        >
          <Lock className="w-4 h-4 shrink-0" aria-hidden="true" /> In revisione da un altro admin: puoi consultarlo ma non modificarlo.
        </p>
      )}
      {(status === 'approved' || status === 'sent') && !pdfReady && (
        <div
          role="alert"
          data-testid="pdf-missing"
          className="flex flex-wrap items-center gap-3 rounded-xl border border-warning/30 bg-warning-subtle px-4 py-3 text-sm text-warning-ink"
        >
          <span className="flex-1 min-w-[12rem]">Il PDF della revisione approvata non è disponibile.</span>
          <button
            type="button"
            disabled={regeneratePending}
            onClick={onRegeneratePdf}
            className="min-h-11 px-3 rounded-xl border border-warning/40 hover:bg-warning-subtle disabled:opacity-50 transition-colors select-none touch-manipulation cursor-pointer"
          >
            {regeneratePending ? 'Generazione…' : 'Rigenera il PDF'}
          </button>
        </div>
      )}
      {status === 'approved' && pdfReady && pdfPreviewUrl && (
        <p className="text-sm">
          <a
            href={pdfPreviewUrl}
            target="_blank"
            rel="noopener noreferrer"
            data-testid="pdf-preview-link"
            className="text-primary-ink hover:underline"
          >
            Apri l&apos;anteprima del PDF approvato
          </a>{' '}
          <span className="text-ink-muted">(il link vale 15 minuti)</span>
        </p>
      )}
      {followup && (
        <p
          role="status"
          data-testid="client-followup-banner"
          className="flex items-start gap-2 rounded-xl border border-info/30 bg-info-subtle px-4 py-3 text-sm text-info-ink"
        >
          <MessageSquare className="w-4 h-4 mt-0.5 shrink-0 text-info-ink" aria-hidden="true" />
          <span>
            Il cliente ha chiesto modifiche in chat il {formatDateTime(followup.requested_at)} (
            {followup.count === 1 ? '1 richiesta' : `${followup.count} richieste`}):{' '}
            <a href="#chat-cliente" onClick={onJumpToChat} className="font-semibold underline">
              leggi la chat
            </a>{' '}
            prima di approvare o inviare.
          </span>
        </p>
      )}
      {alreadySent && SENT_BEFORE_STATUSES.has(status) && (
        <p
          role="status"
          data-testid="sent-before-banner"
          className="flex items-start gap-2 rounded-xl border border-warning/30 bg-warning-subtle px-4 py-3 text-sm text-warning-ink"
        >
          <TriangleAlert className="w-4 h-4 mt-0.5 shrink-0 text-warning-ink" aria-hidden="true" />
          <span>
            Questo preventivo era già stato inviato a {sentTo} il {formatDateTime(sentAt)}: il cliente ha ancora quella
            versione. Stai lavorando a una nuova revisione, che arriverà al cliente solo dopo l&apos;approvazione e un
            nuovo invio.
          </span>
        </p>
      )}
      {reviewReason && (status === 'rejected' || status === 'in_review') && (
        <p className="text-sm text-ink-muted" data-testid="review-reason">
          Ultimo motivo registrato: {reviewReason}
        </p>
      )}
      <ErrorBanner error={error} onReload={onReload} />
    </div>
  );
}
