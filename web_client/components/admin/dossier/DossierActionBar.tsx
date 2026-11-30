'use client';

import type { ReactNode } from 'react';
import { Loader2, Save } from 'lucide-react';

import type { QuoteStatus } from '@/types/quote';

export type DossierDialogKind = 'approve' | 'reject' | 'reopen' | 'revise' | 'send' | null;

function ActionButton({
  children,
  onClick,
  disabled,
  primary,
  danger,
  testId,
  title,
}: {
  children: ReactNode;
  onClick: () => void;
  disabled?: boolean;
  primary?: boolean;
  danger?: boolean;
  testId: string;
  title?: string;
}) {
  const tone = primary
    ? 'bg-primary hover:bg-primary-hover text-on-primary font-medium border-transparent'
    : danger
      ? 'border-danger/40 bg-surface text-danger-ink hover:bg-danger-subtle'
      : 'border-line bg-surface text-ink hover:bg-primary-subtle hover:text-primary-ink hover:border-primary/40';

  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      title={title}
      data-testid={testId}
      className={`inline-flex min-h-11 items-center gap-1.5 px-4 rounded-xl border text-sm transition-colors select-none touch-manipulation disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring ${tone}`}
    >
      {children}
    </button>
  );
}

export function DossierActionBar({
  status,
  reviewable,
  canEdit,
  lockedByMe,
  lockedByOther,
  draftShown,
  dirty,
  stale,
  busy,
  editPending,
  itemCount,
  pdfReady,
  showErrors,
  hasLineErrors,
  onClaim,
  onRelease,
  onSave,
  onDiscard,
  onOpenDialog,
}: {
  status: QuoteStatus;
  reviewable: boolean;
  canEdit: boolean;
  lockedByMe: boolean;
  lockedByOther: boolean;
  draftShown: boolean;
  dirty: boolean;
  stale: boolean;
  busy: boolean;
  editPending: boolean;
  itemCount: number;
  pdfReady: boolean;
  showErrors: boolean;
  hasLineErrors: boolean;
  onClaim: () => void;
  onRelease: () => void;
  onSave: () => void;
  onDiscard: () => void;
  onOpenDialog: (dialog: Exclude<DossierDialogKind, null>) => void;
}) {
  return (
    <div className="space-y-2">
      <div
        role="toolbar"
        aria-label="Azioni sul preventivo"
        className="sticky top-0 md:top-[60px] z-10 -mx-4 px-4 md:-mx-6 md:px-6 py-2.5 bg-canvas border-y border-line flex flex-wrap items-center gap-2"
      >
        {reviewable && !lockedByOther && !lockedByMe && (
          <ActionButton onClick={onClaim} disabled={busy} testId="btn-claim">
            Prendi in carico
          </ActionButton>
        )}
        {reviewable && lockedByMe && (
          <ActionButton onClick={onRelease} disabled={busy} testId="btn-release">
            Rilascia
          </ActionButton>
        )}
        {canEdit && dirty && (
          <ActionButton onClick={onSave} disabled={busy || stale} primary testId="btn-save">
            {editPending ? (
              <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />
            ) : (
              <Save className="w-4 h-4" aria-hidden="true" />
            )}
            Salva modifiche
          </ActionButton>
        )}
        {draftShown && (
          <ActionButton onClick={onDiscard} disabled={busy} testId="btn-discard">
            Annulla modifiche
          </ActionButton>
        )}
        {canEdit && (
          <ActionButton
            onClick={() => onOpenDialog('approve')}
            disabled={busy || dirty || stale || itemCount === 0}
            primary={!dirty}
            testId="btn-approve"
            title={dirty ? 'Salva prima le modifiche' : itemCount === 0 ? 'Aggiungi almeno una voce' : undefined}
          >
            Approva
          </ActionButton>
        )}
        {canEdit && (
          <ActionButton onClick={() => onOpenDialog('reject')} disabled={busy} danger testId="btn-reject">
            Rifiuta
          </ActionButton>
        )}
        {(status === 'approved' || status === 'sent') && (
          <ActionButton onClick={() => onOpenDialog('send')} disabled={busy || !pdfReady} primary testId="btn-send">
            {status === 'sent' ? 'Invia di nuovo' : 'Invia al cliente'}
          </ActionButton>
        )}
        {status === 'sent' && (
          <ActionButton onClick={() => onOpenDialog('revise')} disabled={busy} testId="btn-revise">
            Rivedi preventivo
          </ActionButton>
        )}
        {(status === 'approved' || status === 'rejected') && (
          <ActionButton onClick={() => onOpenDialog('reopen')} disabled={busy} testId="btn-reopen">
            Riapri per modificare
          </ActionButton>
        )}
        {canEdit && dirty && showErrors && hasLineErrors && (
          <span role="alert" className="text-sm text-danger-ink">
            Correggi i campi evidenziati prima di salvare.
          </span>
        )}
      </div>

      {canEdit && dirty && !stale && (
        <p className="text-xs text-ink-muted">Hai modifiche non salvate: salvale per poter approvare.</p>
      )}
    </div>
  );
}
