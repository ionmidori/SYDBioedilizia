'use client';

import * as React from 'react';
import * as DialogPrimitive from '@radix-ui/react-dialog';
import Link from 'next/link';
import { ArrowRight, Camera, Film, Link2, Lock, Mail, MessageSquare, Phone, Sparkles, X } from 'lucide-react';

import { useAdminShell } from '@/components/admin/AdminShellContext';
import { DELIVERY_STATUS_CHIP, QUOTE_STATUS_CHIP, formatDateTime, formatEuro } from '@/components/admin/quote-status';
import { Drawer, DrawerContent, DrawerDescription, DrawerHeader, DrawerTitle } from '@/components/ui/drawer';
import { Skeleton } from '@/components/ui/skeleton';
import { StatusBadge } from '@/components/ui/status-badge';
import { useAdminDossier, useClaimQuote } from '@/hooks/admin/use-admin';
import { useMediaQuery } from '@/hooks/use-media-query';
import { computeAgeHours, getSlaBadge } from '@/lib/admin/admin-nav';
import { confirmLeave } from '@/lib/admin/unsaved-guard';
import type { DossierMedia } from '@/types/admin-quote';

function MediaThumb({ item }: { item: DossierMedia }) {
  const Icon =
    item.kind === 'render' ? Sparkles : item.kind === 'video' ? Film : item.kind === 'link' ? Link2 : Camera;

  return (
    <div className="rounded-xl border border-line bg-surface overflow-hidden flex flex-col">
      {item.url && (item.kind === 'input_photo' || item.kind === 'render') ? (
        // Signed GCS URL (short-lived) — plain <img> mirrors MediaGallery.
        // eslint-disable-next-line @next/next/no-img-element
        <img src={item.url} alt={item.label} className="h-20 w-full object-cover bg-surface-muted" />
      ) : (
        <div className="h-20 w-full bg-surface-muted flex items-center justify-center text-ink-subtle">
          <Icon className="h-5 w-5" aria-hidden="true" />
        </div>
      )}
      <span className="px-2 py-1 text-[11px] text-ink-muted truncate">{item.label}</span>
    </div>
  );
}

function QuickPeekBody({ projectId, onClose }: { projectId: string; onClose: () => void }) {
  const dossier = useAdminDossier(projectId, true);
  const claim = useClaimQuote(projectId);

  const quote = dossier.data?.quote;
  const title = quote?.quote_number ?? 'Anteprima preventivo';
  const clientName =
    dossier.data?.client_live?.display_name ?? quote?.client_snapshot?.display_name ?? 'Cliente';
  const email = dossier.data?.client_live?.email ?? quote?.client_snapshot?.email ?? null;
  const phone = dossier.data?.client_live?.phone ?? quote?.client_snapshot?.phone ?? null;

  const statusChip = quote ? QUOTE_STATUS_CHIP[quote.status] : null;
  const deliveryChip = quote ? DELIVERY_STATUS_CHIP[quote.delivery_status] : null;
  // Mirror backend `admin_kpis._submission_time`: prefer `submitted_at` so drafts don't inflate SLA age.
  const ageHours = quote ? computeAgeHours(quote.submitted_at ?? quote.created_at ?? quote.updated_at) : null;
  const sla =
    quote && (quote.status === 'pending_review' || quote.status === 'in_review') ? getSlaBadge(ageHours) : null;
  const canClaim =
    quote !== undefined &&
    (quote.status === 'pending_review' || quote.status === 'in_review') &&
    !quote.review?.locked_by;

  const mediaPreview = (dossier.data?.media ?? []).slice(0, 4);
  const rooms = quote?.rooms ?? [];

  return (
    <div data-vaul-no-drag className="space-y-4 pb-2">
      {dossier.isPending && (
        <div role="status" aria-label="Caricamento anteprima" className="space-y-3">
          <Skeleton className="h-6 w-40 rounded-lg" />
          <Skeleton className="h-20 w-full rounded-xl" />
          <Skeleton className="h-24 w-full rounded-xl" />
          <Skeleton className="h-11 w-full rounded-xl" />
        </div>
      )}

      {dossier.isError && (
        <p role="alert" className="rounded-xl border border-danger/30 bg-danger-subtle p-3 text-sm text-danger-ink">
          Impossibile caricare l&apos;anteprima del preventivo.
        </p>
      )}

      {quote && (
        <>
          <div className="space-y-1">
            <p className="text-base font-semibold text-ink tabular-nums">{title}</p>
            <p className="text-xs text-ink-muted">
              {clientName} · rev. {quote.version}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {statusChip && <StatusBadge tone={statusChip.tone}>{statusChip.label}</StatusBadge>}
            {deliveryChip && <StatusBadge tone={deliveryChip.tone}>{deliveryChip.label}</StatusBadge>}
            {sla && (
              <StatusBadge tone={sla.tone} className="tabular-nums">
                {sla.label}
              </StatusBadge>
            )}
            {quote.review?.locked_by && (
              <StatusBadge tone="neutral">
                <Lock className="h-3 w-3" aria-hidden="true" />
                In lavorazione
              </StatusBadge>
            )}
          </div>

          <div className="rounded-2xl border border-line bg-surface p-4 space-y-2.5">
            <div className="flex items-baseline justify-between gap-2">
              <span className="text-sm font-semibold text-ink truncate">{clientName}</span>
              <span className="text-lg font-semibold text-ink tabular-nums">
                {formatEuro(quote.financials.grand_total)}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-muted">
              {email && (
                <span className="inline-flex items-center gap-1 truncate">
                  <Mail className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  {email}
                </span>
              )}
              {phone && (
                <span className="inline-flex items-center gap-1">
                  <Phone className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  {phone}
                </span>
              )}
            </div>
            <p className="text-xs text-ink-subtle tabular-nums">
              {quote.items.length} voci · aggiornato {formatDateTime(quote.updated_at)}
            </p>
          </div>

          {quote.client_followup && (
            <div className="rounded-xl border border-warning/30 bg-warning-subtle p-3 text-xs text-warning-ink flex items-start gap-2">
              <MessageSquare className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
              <span>Il cliente ha inviato un aggiornamento in chat dopo l&apos;invio del preventivo.</span>
            </div>
          )}

          {quote.review?.reason && (
            <div className="rounded-xl border border-line bg-surface p-3 text-xs text-ink-muted">
              <span className="font-semibold text-ink">Nota revisione: </span>
              {quote.review.reason}
            </div>
          )}

          {(quote.request?.summary || rooms.length > 0) && (
            <div className="rounded-2xl border border-line bg-surface p-4 space-y-2">
              <h3 className="text-xs font-semibold text-ink">Richiesta e stanze</h3>
              {quote.request?.summary && (
                <p className="text-xs text-ink-muted leading-relaxed">{quote.request.summary}</p>
              )}
              {rooms.length > 0 && (
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {rooms.map((room) => (
                    <span
                      key={room.room_id}
                      className="rounded-lg border border-line bg-canvas px-2.5 py-1 text-xs text-ink"
                    >
                      {room.room_label || room.room_type}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}

          {mediaPreview.length > 0 && (
            <div className="space-y-2">
              <h3 className="text-xs font-semibold text-ink">
                Allegati ({dossier.data?.media.length ?? mediaPreview.length})
              </h3>
              <div className="grid grid-cols-2 gap-2">
                {mediaPreview.map((item) => (
                  <MediaThumb key={item.media_id} item={item} />
                ))}
              </div>
            </div>
          )}

          <div className="pt-2 flex flex-col sm:flex-row gap-2">
            {canClaim && (
              <button
                type="button"
                onClick={() => claim.mutate()}
                disabled={claim.isPending}
                className="inline-flex min-h-11 flex-1 items-center justify-center rounded-xl border border-line bg-surface px-4 text-sm font-semibold text-ink hover:bg-surface-muted transition-colors select-none touch-manipulation disabled:opacity-50 cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
              >
                {claim.isPending ? 'Presa in carico…' : 'Prendi in carico'}
              </button>
            )}

            <Link
              href={`/admin/quotes/${encodeURIComponent(projectId)}`}
              onClick={(event) => {
                if (!confirmLeave()) {
                  event.preventDefault();
                  return;
                }
                onClose();
              }}
              className="inline-flex min-h-11 flex-1 items-center justify-center gap-1.5 rounded-xl bg-primary px-4 text-sm font-semibold text-on-primary hover:bg-primary-hover transition-colors select-none touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
            >
              <span>Apri Dossier completo</span>
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            </Link>
          </div>
        </>
      )}
    </div>
  );
}

/**
 * Modal Quick-Peek triage drawer: Radix modal side-sheet on desktop, `vaul`
 * Drawer on mobile. Root stays mounted so Radix traps and restores focus cleanly
 * on close, while `QuickPeekBody` mounts only when open (zero idle fetches).
 */
export function QuoteQuickPeekDrawer() {
  const { quickPeekProjectId, closeQuickPeek } = useAdminShell();
  const isDesktop = useMediaQuery('(min-width: 768px)');
  const open = Boolean(quickPeekProjectId);
  const handleOpenChange = (next: boolean) => {
    if (!next) closeQuickPeek();
  };

  if (!isDesktop) {
    return (
      <Drawer open={open} onOpenChange={handleOpenChange}>
        <DrawerContent className="max-h-[88dvh] bg-canvas text-ink border-line">
          <div className="sr-only" data-testid="quick-peek-overlay" />
          <DrawerHeader className="text-left border-b border-line pb-3">
            <DrawerTitle>Anteprima preventivo</DrawerTitle>
            <DrawerDescription>Dettagli rapidi per il triage della coda.</DrawerDescription>
          </DrawerHeader>
          <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-4">
            {quickPeekProjectId && <QuickPeekBody projectId={quickPeekProjectId} onClose={closeQuickPeek} />}
          </div>
        </DrawerContent>
      </Drawer>
    );
  }

  return (
    <DialogPrimitive.Root open={open} onOpenChange={handleOpenChange} modal>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay
          data-testid="quick-peek-overlay"
          className="fixed inset-0 z-50 bg-scrim"
        />
        <DialogPrimitive.Content
          aria-describedby="quick-peek-desc"
          className="fixed right-4 top-4 bottom-4 z-50 flex w-[min(460px,calc(100vw-2rem))] flex-col overflow-hidden rounded-2xl border border-line bg-canvas text-ink shadow-3 outline-hidden"
        >
          <div className="flex shrink-0 items-start justify-between gap-2 border-b border-line bg-surface px-5 py-4">
            <div className="min-w-0">
              <DialogPrimitive.Title className="text-base font-semibold text-ink">
                Anteprima preventivo
              </DialogPrimitive.Title>
              <DialogPrimitive.Description id="quick-peek-desc" className="text-xs text-ink-muted">
                Dettagli rapidi per il triage della coda.
              </DialogPrimitive.Description>
            </div>
            <DialogPrimitive.Close
              aria-label="Chiudi anteprima"
              className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-ink-muted hover:bg-surface-muted hover:text-ink transition-colors select-none touch-manipulation cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
            >
              <X className="h-5 w-5" aria-hidden="true" />
            </DialogPrimitive.Close>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-4">
            {quickPeekProjectId && <QuickPeekBody projectId={quickPeekProjectId} onClose={closeQuickPeek} />}
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
