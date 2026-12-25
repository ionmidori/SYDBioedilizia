'use client';

import Link from 'next/link';
import { ChevronsDownUp, ChevronsUpDown, Search } from 'lucide-react';

import { ArchivedRooms } from '@/components/admin/dossier/ArchivedRooms';
import { ClientOtherQuotes } from '@/components/admin/dossier/ClientOtherQuotes';
import { ClientCard, RequestCard } from '@/components/admin/dossier/DossierCards';
import { DeliveryLog } from '@/components/admin/dossier/DeliveryLog';
import { DossierActionBar } from '@/components/admin/dossier/DossierActionBar';
import { DossierChat } from '@/components/admin/dossier/DossierChat';
import { DossierDialogs } from '@/components/admin/dossier/DossierDialogs';
import { DossierDisclosure } from '@/components/admin/dossier/DossierDisclosure';
import { DossierHeader } from '@/components/admin/dossier/DossierHeader';
import { DossierNotices } from '@/components/admin/dossier/DossierNotices';
import { DossierProposal } from '@/components/admin/dossier/DossierProposal';
import { DossierSkeleton } from '@/components/admin/dossier/DossierSkeleton';
import { DossierTotalsPanel } from '@/components/admin/dossier/DossierTotalsPanel';
import { MediaGallery } from '@/components/admin/dossier/MediaGallery';
import { QuoteItemsEditor } from '@/components/admin/dossier/QuoteItemsEditor';
import { RevisionTimeline } from '@/components/admin/dossier/RevisionTimeline';
import { useDossierController } from '@/components/admin/dossier/useDossierController';
import {
  useDossierOutline,
  type DossierSectionKey,
} from '@/components/admin/dossier/useDossierOutline';
import {
  DELIVERY_STATUS_CHIP,
  formatEuro,
  QUOTE_STATUS_CHIP,
} from '@/components/admin/quote-status';
import { AdminApiError } from '@/lib/admin/admin-api';
import { groupByRoom } from '@/lib/admin/quote-math';
import { GENERAL_ROOM_ID } from '@/types/quote';

/**
 * Quote review dossier orchestrator (composes always-visible operational chrome
 * plus a numbered, collapsed-by-default outline of every section and 3-level
 * room/item hierarchy).
 */
export function DossierView({ projectId }: { projectId: string }) {
  const c = useDossierController(projectId);
  const hasPendingProposal = Boolean(
    c.ready && c.data.proposal && !c.data.proposal.applied_at,
  );
  const visibleSections: DossierSectionKey[] = [
    'request',
    'media',
    'chat',
    'items',
    ...(hasPendingProposal ? (['proposal'] as const) : []),
    'totals',
    'client',
    'revisions',
    'deliveries',
  ];
  const outline = useDossierOutline(visibleSections.length);

  if (!c.ready) {
    if (c.dossier.isPending) return <DossierSkeleton />;
    const notFound =
      c.dossier.error instanceof AdminApiError && c.dossier.error.status === 404;
    return (
      <div role="alert" className="py-10 text-center space-y-3">
        <p className="text-sm text-danger-ink">
          {notFound ? 'Preventivo non trovato.' : 'Impossibile caricare il preventivo.'}
        </p>
        <Link href="/admin/quotes" className="text-sm text-primary-ink hover:underline">
          Torna ai preventivi
        </Link>
      </div>
    );
  }

  const { data, quote, status, mutations, actions } = c;
  const sectionNumber = (key: DossierSectionKey) =>
    String(visibleSections.indexOf(key) + 1);

  const manualChecksCount =
    (quote.request?.manual_work?.length ?? 0) +
    (quote.request?.ai_warnings?.length ?? 0);
  const itemsErrorVisible = c.showErrors && c.itemErrors.size > 0;
  const vatErrorVisible = c.showErrors && c.vatInvalid;

  const allRoomIds = groupByRoom(c.shownItems, quote.rooms ?? []).map(
    (group) => group.room.room_id,
  );

  const handleSave = () => {
    if (c.itemErrors.size > 0) {
      const indices = [...c.itemErrors.keys()];
      const hasRooms = (quote.rooms?.length ?? 0) > 0;
      const roomIds = hasRooms
        ? indices.map((idx) => c.shownItems[idx]?.room_id || GENERAL_ROOM_ID)
        : [];
      outline.revealItems(indices, roomIds);
    }
    if (c.vatInvalid) {
      outline.setSectionOpen('totals', true);
    }
    actions.save();
  };

  const handleToggleAll = () => {
    if (outline.allExpanded) {
      outline.collapseAll();
    } else {
      outline.expandAll(visibleSections, allRoomIds, c.shownItems.length);
    }
  };

  return (
    <article className="space-y-5" data-testid="dossier-view">
      <DossierHeader
        quoteNumber={c.quoteNumber}
        clientName={c.clientName}
        statusChip={QUOTE_STATUS_CHIP[status]}
        deliveryChip={DELIVERY_STATUS_CHIP[quote.delivery_status]}
        grandTotal={c.dirty ? c.totals.grandTotal : quote.financials.grand_total}
      />

      <DossierNotices
        notice={c.notice}
        stale={c.stale}
        lockedByOther={c.lockedByOther}
        status={status}
        pdfReady={c.pdfReady}
        pdfPreviewUrl={c.pdfPreviewUrl}
        regeneratePending={mutations.regenerate.isPending}
        onRegeneratePdf={actions.regeneratePdf}
        followup={c.followup}
        alreadySent={!!c.sentAt}
        sentTo={c.sentTo}
        sentAt={c.sentAt}
        reviewReason={c.review?.reason}
        error={c.bannerError}
        onReload={actions.reload}
        onJumpToChat={() => outline.setSectionOpen('chat', true)}
      />

      <ClientOtherQuotes chatFrozen={data.chat_frozen} quotes={data.other_quotes} />

      <DossierActionBar
        status={status}
        reviewable={c.reviewable}
        canEdit={c.canEdit}
        lockedByMe={c.lockedByMe}
        lockedByOther={c.lockedByOther}
        draftShown={c.draftShown}
        dirty={c.dirty}
        stale={c.stale}
        busy={c.busy}
        editPending={mutations.edit.isPending}
        itemCount={c.shownItems.length}
        pdfReady={c.pdfReady}
        showErrors={c.showErrors}
        hasLineErrors={c.hasLineErrors}
        onClaim={() => mutations.claim.mutate()}
        onRelease={() => mutations.release.mutate()}
        onSave={handleSave}
        onDiscard={actions.reload}
        onOpenDialog={c.setDialog}
      />

      <div className="flex items-center justify-between gap-3">
        <p className="text-xs text-ink-muted tabular-nums">
          {visibleSections.length} sezioni del preventivo
        </p>
        <button
          type="button"
          onClick={handleToggleAll}
          data-testid="dossier-toggle-all"
          className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-surface px-3 py-1.5 text-xs font-medium text-ink hover:bg-surface-muted touch-manipulation select-none cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
        >
          {outline.allExpanded ? (
            <>
              <ChevronsDownUp className="h-3.5 w-3.5" aria-hidden="true" /> Comprimi tutto
            </>
          ) : (
            <>
              <ChevronsUpDown className="h-3.5 w-3.5" aria-hidden="true" /> Espandi tutto
            </>
          )}
        </button>
      </div>

      <div className="grid lg:grid-cols-3 gap-4 items-start">
        <div className="lg:col-span-2 space-y-3 min-w-0">
          <DossierDisclosure
            indexLabel={sectionNumber('request')}
            title="Cosa chiede il cliente"
            open={outline.isSectionOpen('request')}
            onOpenChange={(open) => outline.setSectionOpen('request', open)}
            testId="dossier-section-request"
            summary={
              <span className="inline-flex items-center gap-2">
                {data.project_name && (
                  <span className="hidden sm:inline max-w-[16rem] truncate text-ink-muted">
                    {data.project_name}
                  </span>
                )}
                {manualChecksCount > 0 && (
                  <span className="rounded-full bg-warning-subtle px-2 py-0.5 text-[11px] font-medium text-warning-ink">
                    {manualChecksCount === 1
                      ? '1 verifica'
                      : `${manualChecksCount} verifiche`}
                  </span>
                )}
              </span>
            }
          >
            <div className="space-y-4">
              <RequestCard
                request={quote.request}
                projectName={data.project_name}
                createdAt={quote.created_at}
                embedded
              />
              <ArchivedRooms rooms={data.archived_rooms} />
            </div>
          </DossierDisclosure>

          <DossierDisclosure
            indexLabel={sectionNumber('media')}
            title="Foto e render"
            open={outline.isSectionOpen('media')}
            onOpenChange={(open) => outline.setSectionOpen('media', open)}
            testId="dossier-section-media"
            summary={
              data.media.length === 0 ? 'Nessun file' : `${data.media.length} file`
            }
          >
            <MediaGallery projectId={projectId} media={data.media} embedded />
          </DossierDisclosure>

          <DossierDisclosure
            id="chat-cliente"
            className="scroll-mt-36"
            indexLabel={sectionNumber('chat')}
            title="Chat del cliente"
            open={outline.isSectionOpen('chat')}
            onOpenChange={(open) => outline.setSectionOpen('chat', open)}
            testId="dossier-section-chat"
            summary={
              c.followup ? (
                <span className="rounded-full bg-info-subtle px-2 py-0.5 text-[11px] font-medium text-info-ink">
                  Aggiornamento
                </span>
              ) : undefined
            }
          >
            <DossierChat projectId={projectId} embedded />
          </DossierDisclosure>

          <DossierDisclosure
            indexLabel={sectionNumber('items')}
            title="Voci del preventivo"
            open={outline.isSectionOpen('items')}
            onOpenChange={(open) => outline.setSectionOpen('items', open)}
            testId="dossier-section-items"
            highlight={itemsErrorVisible ? 'danger' : 'none'}
            summary={
              <span>
                <span className="hidden sm:inline">
                  {c.shownItems.length === 1 ? '1 voce' : `${c.shownItems.length} voci`} ·{' '}
                </span>
                <span className="font-semibold text-ink">
                  {formatEuro(c.shownTotals.subtotal)}
                </span>
              </span>
            }
            actions={
              c.editable ? (
                <button
                  type="button"
                  onClick={() => c.setPickerOpen(true)}
                  data-testid="add-from-price-book"
                  className="inline-flex min-h-11 items-center gap-1.5 rounded-lg bg-primary-subtle border border-primary/25 px-3 py-1.5 text-xs font-medium text-primary-ink hover:bg-primary hover:text-on-primary transition-colors touch-manipulation select-none cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <Search className="h-3.5 w-3.5" aria-hidden="true" /> Dal listino
                </button>
              ) : undefined
            }
          >
            <QuoteItemsEditor
              items={c.shownItems}
              saved={c.savedItems}
              errors={c.showErrors ? c.itemErrors : new Map()}
              readOnly={!c.editable}
              onChange={(next) => actions.touch({ items: next })}
              rooms={quote.rooms}
              sectionPrefix={sectionNumber('items')}
              openRooms={outline.openRooms}
              onRoomOpenChange={outline.setRoomOpen}
              openItems={outline.openItems}
              onItemOpenChange={outline.setItemOpen}
              embedded
            />
          </DossierDisclosure>

          {hasPendingProposal && data.proposal && (
            <DossierDisclosure
              indexLabel={sectionNumber('proposal')}
              title="Proposta AI"
              open={outline.isSectionOpen('proposal')}
              onOpenChange={(open) => outline.setSectionOpen('proposal', open)}
              testId="dossier-section-proposal"
              summary={
                <span className="inline-flex items-center gap-2">
                  <span>Rev. {data.proposal.based_on_version}</span>
                  <span className="rounded-full bg-info-subtle px-2 py-0.5 text-[11px] font-medium text-info-ink">
                    Da applicare
                  </span>
                </span>
              }
            >
              <DossierProposal
                proposal={data.proposal}
                quoteVersion={quote.version}
                quoteRooms={quote.rooms}
                quoteItems={c.savedItems}
                vatRate={quote.financials.vat_rate}
                canApply={!c.busy && c.proposalBlocker === undefined}
                disabledReason={c.proposalBlocker}
                pending={mutations.applyProposal.isPending}
                onApply={actions.applyAiProposal}
                embedded
              />
            </DossierDisclosure>
          )}

          <DossierDisclosure
            indexLabel={sectionNumber('totals')}
            title="Note e totali"
            open={outline.isSectionOpen('totals')}
            onOpenChange={(open) => outline.setSectionOpen('totals', open)}
            testId="dossier-section-totals"
            highlight={vatErrorVisible ? 'danger' : 'none'}
            summary={
              <span>
                Totale{' '}
                <span className="font-semibold text-ink">
                  {formatEuro(c.shownTotals.grandTotal)}
                </span>{' '}
                · IVA {Number.isFinite(c.shownVat) ? `${c.shownVat}%` : '—'}
              </span>
            }
          >
            <DossierTotalsPanel
              notes={c.shownNotes}
              vatPercent={c.shownVat}
              editable={c.editable}
              draftShown={c.draftShown}
              dirty={c.dirty}
              vatInvalid={c.vatInvalid}
              showErrors={c.showErrors}
              totals={c.shownTotals}
              savedGrandTotal={quote.financials.grand_total}
              estimate={quote.estimate}
              onNotesChange={(next) => actions.touch({ notes: next })}
              onVatChange={(next) => actions.touch({ vatPercent: next })}
              embedded
            />
          </DossierDisclosure>
        </div>

        <div className="space-y-3 min-w-0">
          <DossierDisclosure
            indexLabel={sectionNumber('client')}
            title="Cliente"
            open={outline.isSectionOpen('client')}
            onOpenChange={(open) => outline.setSectionOpen('client', open)}
            testId="dossier-section-client"
            summary={
              <span className="inline-flex items-center gap-1.5 max-w-[11rem] truncate">
                <span className="truncate text-ink-muted">{c.clientName}</span>
                {data.client_profile_changed && (
                  <span className="shrink-0 rounded-full bg-warning-subtle px-1.5 py-0.5 text-[10px] font-medium text-warning-ink">
                    Aggiornato
                  </span>
                )}
              </span>
            }
          >
            <ClientCard
              client={quote.client_snapshot}
              live={data.client_live}
              profileChanged={data.client_profile_changed}
              embedded
            />
          </DossierDisclosure>

          <DossierDisclosure
            indexLabel={sectionNumber('revisions')}
            title="Revisioni"
            open={outline.isSectionOpen('revisions')}
            onOpenChange={(open) => outline.setSectionOpen('revisions', open)}
            testId="dossier-section-revisions"
            summary={`${data.revisions.length} rev.`}
          >
            <RevisionTimeline
              projectId={projectId}
              revisions={data.revisions}
              approvedRevision={c.approvedRevision}
              rooms={quote.rooms}
              currentVersion={quote.version}
              canRestore={!c.busy && c.proposalBlocker === undefined}
              restoreDisabledReason={c.proposalBlocker}
              restoringVersion={
                mutations.restoreRevision.isPending
                  ? (mutations.restoreRevision.variables?.version ?? null)
                  : null
              }
              onRestore={actions.restore}
              embedded
            />
          </DossierDisclosure>

          <DossierDisclosure
            indexLabel={sectionNumber('deliveries')}
            title="Invii al cliente"
            open={outline.isSectionOpen('deliveries')}
            onOpenChange={(open) => outline.setSectionOpen('deliveries', open)}
            testId="dossier-section-deliveries"
            summary={
              data.deliveries.length === 1
                ? '1 invio'
                : `${data.deliveries.length} invii`
            }
          >
            <DeliveryLog deliveries={data.deliveries} embedded />
          </DossierDisclosure>
        </div>
      </div>

      <DossierDialogs
        projectId={projectId}
        dialog={c.dialog}
        setDialog={c.setDialog}
        pickerOpen={c.pickerOpen}
        setPickerOpen={c.setPickerOpen}
        editable={c.editable}
        quoteNumber={c.quoteNumber}
        clientName={c.clientName}
        version={quote.version}
        itemCount={c.savedItems.length}
        grandTotal={quote.financials.grand_total}
        sentAt={c.sentAt}
        sentTo={c.sentTo}
        pdfPreviewUrl={c.pdfPreviewUrl}
        approvePending={mutations.approve.isPending}
        approveError={mutations.approve.error}
        onApproveReset={() => mutations.approve.reset()}
        onApproveConfirm={actions.confirmApprove}
        rejectPending={mutations.reject.isPending}
        rejectError={mutations.reject.error}
        onRejectReset={() => mutations.reject.reset()}
        onRejectConfirm={actions.confirmReject}
        reopenPending={mutations.reopen.isPending}
        reopenError={mutations.reopen.error}
        onReopenReset={() => mutations.reopen.reset()}
        onReopenConfirm={actions.confirmReopen}
        onReviseConfirm={actions.confirmRevise}
        onPickItem={(item) => {
          const nextIndex = c.items.length;
          actions.touch({ items: [...c.items, item] });
          const targetRoomId =
            (quote.rooms?.length ?? 0) > 0 ? (item.room_id ?? GENERAL_ROOM_ID) : null;
          outline.revealItem(nextIndex, targetRoomId);
        }}
        onSent={actions.onSent}
        onReload={actions.reload}
      />
    </article>
  );
}
