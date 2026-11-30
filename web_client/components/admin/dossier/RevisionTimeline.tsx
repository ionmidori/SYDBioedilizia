'use client';

import { type ReactNode, useId, useState } from 'react';
import { ChevronDown, Loader2 } from 'lucide-react';

import { formatDateTime, formatEuro } from '@/components/admin/quote-status';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { useAdminRevision } from '@/hooks/admin/use-admin';
import { cn } from '@/lib/utils';
import type { RevisionSummary } from '@/types/admin-quote';
import type { QuoteRoom, RevisionChange } from '@/types/quote';

const ACTOR_LABEL: Record<string, string> = {
  ai: 'Proposta AI',
  admin: 'Modifica admin',
  system: 'Sistema',
};

const CHANGE_LABEL: Record<RevisionChange['change'], { text: string; className: string }> = {
  added: { text: 'Aggiunta', className: 'text-success-ink' },
  removed: { text: 'Rimossa', className: 'text-danger-ink' },
  changed: { text: 'Modificata', className: 'text-warning-ink' },
};

/** Newest first. Each revision is immutable; its diff loads when opened. */
export function RevisionTimeline({
  projectId,
  revisions,
  approvedRevision,
  rooms = [],
  currentVersion,
  canRestore,
  restoreDisabledReason,
  restoringVersion,
  onRestore,
  embedded = false,
}: {
  projectId: string;
  revisions: RevisionSummary[];
  approvedRevision?: number | null;
  /** Sections of a multi-room quote: each change shows the room of its line. */
  rooms?: QuoteRoom[];
  /** The quote's version: only an older revision can be restored. */
  currentVersion: number;
  canRestore: boolean;
  /** Why the restore button is disabled (shown as its tooltip). */
  restoreDisabledReason?: string;
  /** The revision being restored, while the request runs. */
  restoringVersion: number | null;
  onRestore: (version: number) => void;
  embedded?: boolean;
}) {
  const roomLabels = new Map(rooms.map((room) => [room.room_id, room.room_label]));
  const [openVersion, setOpenVersion] = useState<number | null>(null);
  const ordered = [...revisions].sort((a, b) => b.version - a.version);
  const Container = embedded ? 'div' : 'section';

  return (
    <Container
      className={embedded ? undefined : 'bg-surface shadow-1 rounded-2xl p-4 border border-line'}
      data-testid="revision-timeline"
    >
      {!embedded && <h2 className="text-xs font-semibold uppercase tracking-wide text-primary-ink mb-3">Revisioni</h2>}
      {ordered.length === 0 ? (
        <p className="text-sm text-ink-muted">Nessuna revisione registrata.</p>
      ) : (
        <ol className="space-y-1.5">
          {ordered.map((revision) => {
            const open = openVersion === revision.version;
            return (
              <li key={revision.version} data-testid="revision-item">
                <button
                  type="button"
                  aria-expanded={open}
                  onClick={() => setOpenVersion(open ? null : revision.version)}
                  className="w-full min-h-11 flex items-center gap-2 rounded-xl px-2.5 py-2 text-left text-sm hover:bg-surface-muted/70 transition-colors select-none touch-manipulation cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <span className="font-semibold tabular-nums text-primary-ink">Rev. {revision.version}</span>
                  <span className="text-ink-muted">{ACTOR_LABEL[revision.actor_kind] ?? revision.actor_kind}</span>
                  {approvedRevision === revision.version && (
                    <span className="text-[11px] text-success-ink border border-success/30 rounded-full px-2">approvata</span>
                  )}
                  <span className="ml-auto text-xs text-ink-muted">{formatDateTime(revision.created_at)}</span>
                  <ChevronDown className={cn('w-4 h-4 transition-transform', open && 'rotate-180')} aria-hidden />
                </button>
                {open && (
                  <RevisionDetail projectId={projectId} revision={revision} roomLabels={roomLabels}>
                    {revision.version < currentVersion && (
                      <RestoreRevision
                        version={revision.version}
                        canRestore={canRestore}
                        disabledReason={restoreDisabledReason}
                        pending={restoringVersion !== null}
                        restoring={restoringVersion === revision.version}
                        onRestore={onRestore}
                      />
                    )}
                  </RevisionDetail>
                )}
              </li>
            );
          })}
        </ol>
      )}
    </Container>
  );
}

/** "Ripristina questa revisione", after an inline confirmation (like the AI proposal's apply). */
function RestoreRevision({
  version,
  canRestore,
  disabledReason,
  pending,
  restoring,
  onRestore,
}: {
  version: number;
  canRestore: boolean;
  disabledReason?: string;
  pending: boolean;
  restoring: boolean;
  onRestore: (version: number) => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const reasonId = useId();
  // Visible, not only a tooltip: a disabled button shows none on touch and screen readers skip it.
  const reason =
    !canRestore && disabledReason ? (
      <p id={reasonId} className="text-xs text-ink-muted">
        {disabledReason}
      </p>
    ) : null;
  const describedBy = reason ? reasonId : undefined;

  if (confirming) {
    return (
      <div className="space-y-2" role="group" aria-label="Conferma ripristino revisione">
        <p className="text-ink">
          Le voci tornano come nella revisione {version} (nuova revisione). IVA e note restano come sono.
        </p>
        <div className="flex gap-2">
          <Button
            size="sm"
            className="min-h-11 touch-manipulation select-none"
            disabled={pending || !canRestore}
            aria-describedby={describedBy}
            onClick={() => {
              setConfirming(false);
              onRestore(version);
            }}
          >
            Conferma
          </Button>
          <Button
            size="sm"
            variant="secondary"
            className="min-h-11 touch-manipulation select-none"
            onClick={() => setConfirming(false)}
          >
            Annulla
          </Button>
        </div>
        {reason}
      </div>
    );
  }
  return (
    <div className="space-y-1">
      <Button
        size="sm"
        variant="secondary"
        className="min-h-11 touch-manipulation select-none"
        disabled={pending || !canRestore}
        title={canRestore ? undefined : disabledReason}
        aria-describedby={describedBy}
        onClick={() => setConfirming(true)}
      >
        {restoring && <Loader2 className="w-4 h-4 animate-spin mr-1.5" aria-hidden />}
        Ripristina questa revisione
      </Button>
      {reason}
    </div>
  );
}

function RevisionDetail({
  projectId,
  revision,
  roomLabels,
  children,
}: {
  projectId: string;
  revision: RevisionSummary;
  roomLabels: Map<string, string>;
  children?: ReactNode;
}) {
  const detail = useAdminRevision(projectId, revision.version, true);

  return (
    <div className="mx-2.5 mb-2 mt-1 space-y-2 border-l border-line pl-3 text-sm" data-testid="revision-detail">
      {revision.reason && <p className="text-ink-muted">Motivo: {revision.reason}</p>}
      {revision.grand_total != null && (
        <p className="text-ink-muted">
          Totale IVA inclusa: <span className="tabular-nums font-medium">{formatEuro(revision.grand_total)}</span>
        </p>
      )}
      {detail.isPending && (
        <div role="status" aria-label="Caricamento" className="space-y-1.5 py-1">
          <Skeleton className="h-3.5 w-3/4 rounded" />
          <Skeleton className="h-3.5 w-1/2 rounded" />
        </div>
      )}
      {detail.isError && (
        <p role="alert" className="text-danger-ink">
          Impossibile caricare il dettaglio.
        </p>
      )}
      {detail.data &&
        (detail.data.diff.length === 0 ? (
          <p className="text-ink-muted">Nessuna differenza nelle voci rispetto alla revisione precedente.</p>
        ) : (
          <ul className="space-y-1.5">
            {detail.data.diff.map((change, index) => (
              <li key={`${change.room_id ?? ''}-${change.sku}-${index}`} data-testid="diff-row">
                <span className={cn('font-medium', CHANGE_LABEL[change.change].className)}>
                  {CHANGE_LABEL[change.change].text}
                </span>{' '}
                {change.room_id && (
                  <span className="text-ink-muted">[{roomLabels.get(change.room_id) ?? change.room_id}] </span>
                )}
                <span>{describe(change.after ?? change.before)}</span>
                {change.change === 'changed' && change.before && (
                  <span className="block text-xs text-ink-muted">prima: {describe(change.before)}</span>
                )}
              </li>
            ))}
          </ul>
        ))}
      {children}
    </div>
  );
}

function describe(summary: Record<string, unknown> | null | undefined): string {
  if (!summary) return '';
  const qty = typeof summary.qty === 'number' ? summary.qty : null;
  const price = typeof summary.unit_price === 'number' ? summary.unit_price : null;
  const unit = typeof summary.unit === 'string' ? summary.unit : '';
  const parts = [String(summary.description ?? '')];
  if (qty !== null && price !== null) parts.push(`${qty} ${unit} × ${formatEuro(price)}`);
  return parts.filter(Boolean).join(' — ');
}
