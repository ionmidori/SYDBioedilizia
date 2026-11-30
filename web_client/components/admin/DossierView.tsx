'use client';

import Link from 'next/link';

import { ArchivedRooms } from '@/components/admin/dossier/ArchivedRooms';
import { ClientCard, RequestCard } from '@/components/admin/dossier/DossierCards';
import { DeliveryLog } from '@/components/admin/dossier/DeliveryLog';
import { DossierActionBar } from '@/components/admin/dossier/DossierActionBar';
import { DossierChat } from '@/components/admin/dossier/DossierChat';
import { DossierDialogs } from '@/components/admin/dossier/DossierDialogs';
import { DossierHeader } from '@/components/admin/dossier/DossierHeader';
import { DossierNotices } from '@/components/admin/dossier/DossierNotices';
import { DossierProposal } from '@/components/admin/dossier/DossierProposal';
import { DossierSkeleton } from '@/components/admin/dossier/DossierSkeleton';
import { DossierTotalsPanel } from '@/components/admin/dossier/DossierTotalsPanel';
import { MediaGallery } from '@/components/admin/dossier/MediaGallery';
import { QuoteItemsEditor } from '@/components/admin/dossier/QuoteItemsEditor';
import { RevisionTimeline } from '@/components/admin/dossier/RevisionTimeline';
import { useDossierController } from '@/components/admin/dossier/useDossierController';
import { DELIVERY_STATUS_CHIP, QUOTE_STATUS_CHIP } from '@/components/admin/quote-status';
import { AdminApiError } from '@/lib/admin/admin-api';

/**
 * Quote review dossier orchestrator (composes header, notices, sticky action bar,
 * line-items editor, totals, AI proposal, chat, revisions with restore, and dialogs).
 */
export function DossierView({ projectId }: { projectId: string }) {
  const c = useDossierController(projectId);

  if (!c.ready) {
    if (c.dossier.isPending) return <DossierSkeleton />;
    const notFound = c.dossier.error instanceof AdminApiError && c.dossier.error.status === 404;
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
      />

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
        onSave={actions.save}
        onDiscard={actions.reload}
        onOpenDialog={c.setDialog}
      />

      <div className="grid lg:grid-cols-3 gap-4 items-start">
        <div className="lg:col-span-2 space-y-4 min-w-0">
          <RequestCard request={quote.request} projectName={data.project_name} createdAt={quote.created_at} />
          <ArchivedRooms rooms={data.archived_rooms} />
          <MediaGallery projectId={projectId} media={data.media} />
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
          />
          <DossierChat projectId={projectId} />
          <QuoteItemsEditor
            items={c.shownItems}
            saved={c.savedItems}
            errors={c.showErrors ? c.itemErrors : new Map()}
            readOnly={!c.editable}
            onChange={(next) => actions.touch({ items: next })}
            onPickFromPriceBook={() => c.setPickerOpen(true)}
            rooms={quote.rooms}
          />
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
          />
        </div>

        <div className="space-y-4 min-w-0">
          <ClientCard
            client={quote.client_snapshot}
            live={data.client_live}
            profileChanged={data.client_profile_changed}
          />
          <RevisionTimeline
            projectId={projectId}
            revisions={data.revisions}
            approvedRevision={c.approvedRevision}
            rooms={quote.rooms}
            currentVersion={quote.version}
            canRestore={!c.busy && c.proposalBlocker === undefined}
            restoreDisabledReason={c.proposalBlocker}
            restoringVersion={
              mutations.restoreRevision.isPending ? (mutations.restoreRevision.variables?.version ?? null) : null
            }
            onRestore={actions.restore}
          />
          <DeliveryLog deliveries={data.deliveries} />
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
        onPickItem={(item) => actions.touch({ items: [...c.items, item] })}
        onSent={actions.onSent}
        onReload={actions.reload}
      />
    </article>
  );
}
