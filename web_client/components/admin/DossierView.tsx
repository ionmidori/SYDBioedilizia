'use client';

import Link from 'next/link';
import { useMemo, useState } from 'react';
import { ArrowLeft, CheckCircle2, Loader2, Lock, MessageSquare, Save, TriangleAlert } from 'lucide-react';

import { ApproveDialog } from '@/components/admin/dossier/ApproveDialog';
import { ArchivedRooms } from '@/components/admin/dossier/ArchivedRooms';
import { ClientCard, clientDisplayName, RequestCard } from '@/components/admin/dossier/DossierCards';
import { DeliveryLog } from '@/components/admin/dossier/DeliveryLog';
import { DossierChat } from '@/components/admin/dossier/DossierChat';
import { DossierProposal } from '@/components/admin/dossier/DossierProposal';
import { EstimateRange } from '@/components/admin/dossier/EstimateRange';
import { ErrorBanner } from '@/components/admin/dossier/ErrorBanner';
import { MediaGallery } from '@/components/admin/dossier/MediaGallery';
import { PriceBookPicker } from '@/components/admin/dossier/PriceBookPicker';
import { QuoteItemsEditor } from '@/components/admin/dossier/QuoteItemsEditor';
import { ReasonDialog } from '@/components/admin/dossier/ReasonDialog';
import { RevisionTimeline } from '@/components/admin/dossier/RevisionTimeline';
import { SendDialog } from '@/components/admin/dossier/SendDialog';
import { StatusChip } from '@/components/admin/StatusChip';
import { DELIVERY_STATUS_CHIP, formatDateTime, formatEuro, QUOTE_STATUS_CHIP } from '@/components/admin/quote-status';
import {
  useAdminDossier,
  useAdminMe,
  useApplyProposal,
  useRestoreRevision,
  useApproveQuote,
  useClaimQuote,
  useEditQuote,
  useNow,
  useRegeneratePdf,
  useRejectQuote,
  useReleaseQuote,
  useReopenQuote,
} from '@/hooks/admin/use-admin';
import { useUnsavedGuard } from '@/hooks/admin/use-unsaved-guard';
import { AdminApiError } from '@/lib/admin/admin-api';
import { confirmLeave } from '@/lib/admin/unsaved-guard';
import { computeTotals, itemsEqual, lineTotal, validateItems } from '@/lib/admin/quote-math';
import type { EditQuoteBody, SendQuoteResponse } from '@/types/admin-quote';
import type { QuoteItem, QuoteStatus } from '@/types/quote';

const REVIEWABLE: ReadonlyArray<QuoteStatus> = ['draft', 'pending_review', 'in_review'];
/** Mirrors LOCK_LEASE in backend_python/src/services/admin_quotes.py. */
const LOCK_MINUTES = 30;
// A sent quote being worked on again: the client still has the earlier version.
// draft/pending_review: a revision the client opened in the chat (Phase 139 PR-3).
const SENT_BEFORE_STATUSES: ReadonlySet<QuoteStatus> = new Set(['draft', 'pending_review', 'in_review', 'approved']);
// Where a change asked in the chat is relayed instead of written (quote_state "relay").
const FOLLOWUP_STATUSES: ReadonlySet<QuoteStatus> = new Set(['pending_review', 'in_review', 'approved']);

/**
 * Unsaved edits, tied to the version they started from (the ETag).
 * `savedAs` is set once the server accepted them: the draft stays on screen
 * until the dossier carries that ETag, so a save never flashes the old values.
 */
interface Draft {
  baseEtag: string;
  savedAs: string | null;
  items: QuoteItem[];
  notes: string;
  vatPercent: number;
}

const toPercent = (rate: number): number => Math.round(rate * 10000) / 100;

/**
 * The dossier of one quote: who asked, what for, the photos and renders, the
 * draft lines — and the decision (edit, approve or reject, then send).
 *
 * Writes are guarded by the ETag the dossier came with (If-Match): if someone
 * else changed the quote meanwhile, the server answers 409 and this view asks
 * for a reload instead of overwriting their work.
 */
export function DossierView({ projectId }: { projectId: string }) {
  const dossier = useAdminDossier(projectId);
  const me = useAdminMe();
  const now = useNow(60_000);

  const claim = useClaimQuote(projectId);
  const release = useReleaseQuote(projectId);
  const edit = useEditQuote(projectId);
  const approve = useApproveQuote(projectId);
  const reject = useRejectQuote(projectId);
  const reopen = useReopenQuote(projectId);
  const regenerate = useRegeneratePdf(projectId);
  const applyProposal = useApplyProposal(projectId);
  const restoreRevision = useRestoreRevision(projectId);

  const [draft, setDraft] = useState<Draft | null>(null);
  const [showErrors, setShowErrors] = useState(false);
  const [dialog, setDialog] = useState<'approve' | 'reject' | 'reopen' | 'revise' | 'send' | null>(null);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [pdfPreviewUrl, setPdfPreviewUrl] = useState<string | null>(null);

  const quote = dossier.data?.quote;
  const etag = dossier.data?.etag ?? '';
  const savedItems = useMemo(() => quote?.items ?? [], [quote]);
  const savedNotes = quote?.admin_notes ?? '';
  const savedVat = toPercent(quote?.financials.vat_rate ?? 0.22);

  // A draft the server already accepted disappears when the dossier catches up.
  const activeDraft = draft && draft.savedAs && draft.savedAs === etag ? null : draft;
  const awaitingRefresh = !!activeDraft?.savedAs && dossier.isFetching;

  const items = activeDraft?.items ?? savedItems;
  const hasUnsavedEdits =
    activeDraft !== null &&
    (!itemsEqual(activeDraft.items, savedItems) || activeDraft.notes !== savedNotes || activeDraft.vatPercent !== savedVat);
  // Closing the tab, reloading or using the console menu asks first while edits are unsaved.
  useUnsavedGuard('dossier', hasUnsavedEdits);
  const notes = activeDraft?.notes ?? savedNotes;
  const vatPercent = activeDraft?.vatPercent ?? savedVat;

  const itemErrors = useMemo(() => validateItems(items), [items]);
  const vatInvalid = !Number.isFinite(vatPercent) || vatPercent < 0 || vatPercent > 50;
  const totals = useMemo(() => computeTotals(items, vatInvalid ? 0 : vatPercent / 100), [items, vatPercent, vatInvalid]);

  if (dossier.isPending) {
    return (
      <div className="py-16 flex justify-center">
        <Loader2 className="w-6 h-6 animate-spin text-primary-ink" aria-label="Caricamento" />
      </div>
    );
  }
  if (dossier.isError || !quote) {
    const notFound = dossier.error instanceof AdminApiError && dossier.error.status === 404;
    return (
      <div role="alert" className="py-10 text-center space-y-3">
        <p className="text-sm text-danger-ink">{notFound ? 'Preventivo non trovato.' : 'Impossibile caricare il preventivo.'}</p>
        <Link href="/admin/quotes" className="text-sm text-primary-ink hover:underline">
          Torna ai preventivi
        </Link>
      </div>
    );
  }

  // ── Derived state ──────────────────────────────────────────────────────────
  const status = quote.status;
  const review = quote.review;
  const lockedAt = review?.locked_at ? Date.parse(review.locked_at) : Number.NaN;
  const lockActive =
    !!review?.locked_by && Number.isFinite(lockedAt) && now - lockedAt < LOCK_MINUTES * 60_000;
  const lockedByMe = lockActive && review?.locked_by === me.data?.uid;
  const lockedByOther = lockActive && !lockedByMe;

  const reviewable = REVIEWABLE.includes(status);
  const canEdit = reviewable && !lockedByOther;
  // Edits only exist while the quote is editable: once it is not (rejected,
  // locked by someone else…) the saved version is what is shown.
  // While a save settles (its refetch not yet here) nothing can be edited: typing now would build on stale data.
  const editable = canEdit && !awaitingRefresh;
  const draftShown = canEdit && activeDraft !== null;
  // The price book search closes with the editor (and does not pop back open when editing resumes).
  if (!editable && pickerOpen) setPickerOpen(false);
  const stale = draftShown && !awaitingRefresh && activeDraft.baseEtag !== etag;
  const dirty =
    draftShown &&
    (!itemsEqual(activeDraft.items, savedItems) ||
      activeDraft.notes !== savedNotes ||
      activeDraft.vatPercent !== savedVat);
  const shownItems = draftShown ? items : savedItems;
  const shownNotes = draftShown ? notes : savedNotes;
  const shownVat = draftShown ? vatPercent : savedVat;
  const shownTotals = draftShown
    ? totals
    : {
        subtotal: quote.financials.subtotal,
        vatAmount: quote.financials.vat_amount,
        grandTotal: quote.financials.grand_total,
      };
  const hasLineErrors = draftShown && (itemErrors.size > 0 || vatInvalid);
  const busy =
    awaitingRefresh ||
    claim.isPending ||
    release.isPending ||
    edit.isPending ||
    applyProposal.isPending ||
    restoreRevision.isPending ||
    approve.isPending ||
    reject.isPending ||
    reopen.isPending;

  const approvedRevision = review?.approved_revision ?? null;
  const pdfReady =
    !!quote.pdf_blob_path && (approvedRevision === null || quote.pdf_revision === approvedRevision);

  // A quote that was already sent: who got it and when (the latest delivery that went out).
  const lastSent = [...dossier.data.deliveries]
    .filter((d) => d.status !== 'failed' && d.status !== 'queued')
    .sort((a, b) => (b.sent_at ?? b.created_at ?? '').localeCompare(a.sent_at ?? a.created_at ?? ''))[0];
  const sentAt = quote.sent_at ?? lastSent?.sent_at ?? null;
  const alreadySent = !!sentAt;
  // Asked on the version on screen, while the team still has it: once the team
  // changed the quote, or sent it, the request was taken into account.
  const followup =
    quote.client_followup?.version === quote.version && FOLLOWUP_STATUSES.has(status) ? quote.client_followup : null;
  const sentTo = lastSent?.to ?? quote.client_snapshot?.email ?? 'il cliente';
  const statusChip = QUOTE_STATUS_CHIP[status];
  const deliveryChip = DELIVERY_STATUS_CHIP[quote.delivery_status];
  const quoteNumber = quote.quote_number ?? 'Senza numero';
  const clientName = clientDisplayName(quote.client_snapshot);

  // ── Actions ────────────────────────────────────────────────────────────────
  const touch = (patch: Partial<Pick<Draft, 'items' | 'notes' | 'vatPercent'>>) =>
    setDraft({
      // Built on the version the server returned for the previous save, if its refetch has not arrived yet.
      baseEtag: activeDraft?.savedAs ?? activeDraft?.baseEtag ?? etag,
      savedAs: null,
      items: activeDraft?.items ?? savedItems,
      notes: activeDraft?.notes ?? savedNotes,
      vatPercent: activeDraft?.vatPercent ?? savedVat,
      ...patch,
    });

  const resetErrors = () => {
    for (const mutation of [claim, release, edit, applyProposal, restoreRevision, approve, reject, reopen, regenerate])
      mutation.reset();
  };

  const reload = () => {
    setDraft(null);
    setShowErrors(false);
    setNotice(null);
    resetErrors();
    void dossier.refetch();
  };

  const save = () => {
    if (!activeDraft || stale || busy) return;
    if (hasLineErrors) {
      setShowErrors(true);
      return;
    }
    const body: EditQuoteBody = {};
    if (!itemsEqual(activeDraft.items, savedItems)) body.items = activeDraft.items.map((i) => ({ ...i, total: lineTotal(i) }));
    if (activeDraft.notes !== savedNotes) body.admin_notes = activeDraft.notes;
    if (activeDraft.vatPercent !== savedVat) body.vat_rate = activeDraft.vatPercent / 100;
    setNotice(null);
    edit.mutate(
      { etag, body },
      {
        onSuccess: (result) => {
          // Keep showing the saved edits until the refetched dossier carries the new ETag.
          setDraft((prev) => (prev ? { ...prev, savedAs: result.etag } : prev));
          setShowErrors(false);
          setNotice(`Modifiche salvate: nuova revisione ${result.version}.`);
        },
      },
    );
  };

  // The proposal (or a restored revision) replaces the draft: unsaved edits must be saved or dropped first.
  const proposalBlocker = !reviewable
    ? 'Riapri il preventivo per modificarlo'
    : lockedByOther
      ? 'Il preventivo è in revisione da un altro admin'
      : draftShown
        ? 'Salva o annulla prima le modifiche'
        : undefined;

  const applyAiProposal = (proposalCreatedAt: string) => {
    if (busy || proposalBlocker) return;
    setNotice(null);
    applyProposal.mutate({ etag, proposalCreatedAt }, {
      onSuccess: (result) => setNotice(`Proposta AI applicata alla bozza: nuova revisione ${result.version}.`),
    });
  };

  const restore = (version: number) => {
    if (busy || proposalBlocker) return;
    setNotice(null);
    restoreRevision.mutate({ etag, version }, {
      onSuccess: (result) => setNotice(`Revisione ${version} ripristinata: nuova revisione ${result.version}.`),
    });
  };

  const onSent = (result: SendQuoteResponse, to: string) => {
    setDialog(null);
    const outcome = result.duplicate
      ? 'Questo invio era già stato registrato.'
      : result.delivery_status === 'queued'
        ? `Email messa in coda per ${to}: partirà a breve.`
        : `Email inviata a ${to}.`;
    setNotice(outcome);
  };

  return (
    <article className="space-y-5" data-testid="dossier-view">
      <Link
        href="/admin/quotes"
        onClick={(event) => {
          if (!confirmLeave()) event.preventDefault();
        }}
        className="inline-flex items-center gap-1.5 text-sm text-ink-muted hover:text-ink"
      >
        <ArrowLeft className="w-4 h-4" aria-hidden /> Preventivi
      </Link>

      <header className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <h1 className="text-2xl font-semibold tabular-nums text-primary-ink" data-testid="dossier-number">
          {quoteNumber}
        </h1>
        <span className="text-lg text-ink" data-testid="dossier-client">
          {clientName}
        </span>
        <StatusChip label={statusChip.label} className={statusChip.className} testId="dossier-status" />
        {deliveryChip && <StatusChip label={deliveryChip.label} className={deliveryChip.className} testId="dossier-delivery" />}
        <span className="ml-auto text-xl font-semibold tabular-nums" data-testid="dossier-total">
          {formatEuro(dirty ? totals.grandTotal : quote.financials.grand_total)}
        </span>
      </header>

      {/* ── Notices ─────────────────────────────────────────────────────────── */}
      {notice && (
        <p
          role="status"
          data-testid="notice"
          className="flex items-center gap-2 rounded-xl border border-success/30 bg-success-subtle px-4 py-3 text-sm text-success-ink"
        >
          <CheckCircle2 className="w-4 h-4 shrink-0" aria-hidden /> {notice}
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
          <button type="button" onClick={reload} className="px-3 py-1.5 rounded-lg border border-warning/40 hover:bg-warning-subtle cursor-pointer">
            Scarta le mie modifiche e ricarica
          </button>
        </div>
      )}
      {lockedByOther && (
        <p role="status" data-testid="locked-banner" className="flex items-center gap-2 rounded-xl border border-info/30 bg-info-subtle px-4 py-3 text-sm text-info-ink">
          <Lock className="w-4 h-4 shrink-0" aria-hidden /> In revisione da un altro admin: puoi consultarlo ma non modificarlo.
        </p>
      )}
      {(status === 'approved' || status === 'sent') && !pdfReady && (
        <div role="alert" data-testid="pdf-missing" className="flex flex-wrap items-center gap-3 rounded-xl border border-warning/30 bg-warning-subtle px-4 py-3 text-sm text-warning-ink">
          <span className="flex-1 min-w-[12rem]">Il PDF della revisione approvata non è disponibile.</span>
          <button
            type="button"
            disabled={regenerate.isPending}
            onClick={() => regenerate.mutate(undefined, { onSuccess: (r) => setPdfPreviewUrl(r.pdf_preview_url ?? null) })}
            className="px-3 py-1.5 rounded-lg border border-warning/40 hover:bg-warning-subtle disabled:opacity-50 cursor-pointer"
          >
            {regenerate.isPending ? 'Generazione…' : 'Rigenera il PDF'}
          </button>
        </div>
      )}
      {status === 'approved' && pdfReady && pdfPreviewUrl && (
        <p className="text-sm">
          <a href={pdfPreviewUrl} target="_blank" rel="noopener noreferrer" data-testid="pdf-preview-link" className="text-primary-ink hover:underline">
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
          <MessageSquare className="w-4 h-4 mt-0.5 shrink-0 text-info-ink" aria-hidden />
          <span>
            Il cliente ha chiesto modifiche in chat il {formatDateTime(followup.requested_at)} (
            {followup.count === 1 ? '1 richiesta' : `${followup.count} richieste`}):{' '}
            <a href="#chat-cliente" className="font-semibold underline">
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
          <TriangleAlert className="w-4 h-4 mt-0.5 shrink-0 text-warning-ink" aria-hidden />
          <span>
            Questo preventivo era già stato inviato a {sentTo} il {formatDateTime(sentAt)}: il cliente ha ancora quella
            versione. Stai lavorando a una nuova revisione, che arriverà al cliente solo dopo l&apos;approvazione e un
            nuovo invio.
          </span>
        </p>
      )}
      {review?.reason && (status === 'rejected' || status === 'in_review') && (
        <p className="text-sm text-ink-muted" data-testid="review-reason">
          Ultimo motivo registrato: {review.reason}
        </p>
      )}
      <ErrorBanner
        error={claim.error ?? release.error ?? edit.error ?? applyProposal.error ?? restoreRevision.error ?? regenerate.error}
        onReload={reload}
      />

      {/* ── Actions ─────────────────────────────────────────────────────────── */}
      <div className="flex flex-wrap items-center gap-2" role="toolbar" aria-label="Azioni sul preventivo">
        {reviewable && !lockedByOther && !lockedByMe && (
          <ActionButton onClick={() => claim.mutate()} disabled={busy} testId="btn-claim">
            Prendi in carico
          </ActionButton>
        )}
        {reviewable && lockedByMe && (
          <ActionButton onClick={() => release.mutate()} disabled={busy} testId="btn-release">
            Rilascia
          </ActionButton>
        )}
        {canEdit && dirty && (
          <ActionButton onClick={save} disabled={busy || stale} primary testId="btn-save">
            {edit.isPending ? <Loader2 className="w-4 h-4 animate-spin" aria-hidden /> : <Save className="w-4 h-4" aria-hidden />}
            Salva modifiche
          </ActionButton>
        )}
        {draftShown && (
          <ActionButton onClick={reload} disabled={busy} testId="btn-discard">
            Annulla modifiche
          </ActionButton>
        )}
        {canEdit && (
          <ActionButton
            onClick={() => setDialog('approve')}
            disabled={busy || dirty || stale || shownItems.length === 0}
            primary={!dirty}
            testId="btn-approve"
            title={dirty ? 'Salva prima le modifiche' : shownItems.length === 0 ? 'Aggiungi almeno una voce' : undefined}
          >
            Approva
          </ActionButton>
        )}
        {canEdit && (
          <ActionButton onClick={() => setDialog('reject')} disabled={busy} danger testId="btn-reject">
            Rifiuta
          </ActionButton>
        )}
        {(status === 'approved' || status === 'sent') && (
          <ActionButton onClick={() => setDialog('send')} disabled={busy || !pdfReady} primary testId="btn-send">
            {status === 'sent' ? 'Invia di nuovo' : 'Invia al cliente'}
          </ActionButton>
        )}
        {status === 'sent' && (
          <ActionButton onClick={() => setDialog('revise')} disabled={busy} testId="btn-revise">
            Rivedi preventivo
          </ActionButton>
        )}
        {(status === 'approved' || status === 'rejected') && (
          <ActionButton onClick={() => setDialog('reopen')} disabled={busy} testId="btn-reopen">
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

      {/* ── Content ─────────────────────────────────────────────────────────── */}
      <div className="grid lg:grid-cols-3 gap-4 items-start">
        <div className="lg:col-span-2 space-y-4 min-w-0">
          <RequestCard request={quote.request} projectName={dossier.data.project_name} createdAt={quote.created_at} />
          <ArchivedRooms rooms={dossier.data.archived_rooms} />
          <MediaGallery projectId={projectId} media={dossier.data.media} />
          <DossierProposal
            proposal={dossier.data.proposal}
            quoteVersion={quote.version}
            quoteRooms={quote.rooms}
            quoteItems={savedItems}
            vatRate={quote.financials.vat_rate}
            canApply={!busy && proposalBlocker === undefined}
            disabledReason={proposalBlocker}
            pending={applyProposal.isPending}
            onApply={applyAiProposal}
          />
          <DossierChat projectId={projectId} />
          <QuoteItemsEditor
            items={shownItems}
            saved={savedItems}
            errors={showErrors ? itemErrors : new Map()}
            readOnly={!editable}
            onChange={(next) => touch({ items: next })}
            onPickFromPriceBook={() => setPickerOpen(true)}
            rooms={quote.rooms}
          />
          <section className="bg-surface shadow-1 rounded-2xl p-4 border border-line space-y-4" data-testid="totals-panel">
            <label className="block space-y-1.5">
              <span className="text-xs font-semibold uppercase tracking-wide text-primary-ink">
                Note per il cliente <span className="normal-case font-normal text-ink-muted">(compaiono nel PDF)</span>
              </span>
              <textarea
                value={shownNotes}
                disabled={!editable}
                onChange={(e) => touch({ notes: e.target.value })}
                rows={3}
                maxLength={4000}
                data-testid="admin-notes"
                className="w-full rounded-xl bg-surface border border-line px-3 py-2 text-base md:text-sm focus:outline-hidden focus:border-primary disabled:opacity-60"
              />
            </label>
            <dl className="ml-auto max-w-xs space-y-1.5 text-sm">
              <div className="flex justify-between gap-4">
                <dt className="text-ink-muted">Imponibile</dt>
                <dd className="tabular-nums" data-testid="totals-subtotal">{formatEuro(shownTotals.subtotal)}</dd>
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
                    value={Number.isFinite(shownVat) ? shownVat : ''}
                    disabled={!editable}
                    onChange={(e) => touch({ vatPercent: e.target.value === '' ? Number.NaN : Number(e.target.value) })}
                    aria-invalid={draftShown && vatInvalid}
                    data-testid="vat-percent"
                    className="w-20 rounded-lg bg-surface border border-line px-2 py-1 text-right text-base md:text-sm tabular-nums disabled:opacity-60"
                  />
                  <span className="tabular-nums w-24 text-right" data-testid="totals-vat">{formatEuro(shownTotals.vatAmount)}</span>
                </dd>
              </div>
              <div className="flex justify-between gap-4 border-t border-line pt-1.5 text-base font-semibold">
                <dt>Totale</dt>
                <dd className="tabular-nums" data-testid="totals-grand">{formatEuro(shownTotals.grandTotal)}</dd>
              </div>
              {dirty && (
                <div className="flex justify-between gap-4 text-xs text-ink-muted">
                  <dt>Versione salvata</dt>
                  <dd className="tabular-nums">{formatEuro(quote.financials.grand_total)}</dd>
                </div>
              )}
            </dl>
            <EstimateRange estimate={quote.estimate} />
            {vatInvalid && showErrors && <p role="alert" className="text-sm text-danger-ink">L&apos;IVA deve essere tra 0 e 50%.</p>}
            <p className="text-xs text-ink-subtle">Il server ricalcola i totali al salvataggio.</p>
          </section>
        </div>

        <div className="space-y-4 min-w-0">
          <ClientCard client={quote.client_snapshot} live={dossier.data.client_live} profileChanged={dossier.data.client_profile_changed} />
          <RevisionTimeline
            projectId={projectId}
            revisions={dossier.data.revisions}
            approvedRevision={approvedRevision}
            rooms={quote.rooms}
            currentVersion={quote.version}
            canRestore={!busy && proposalBlocker === undefined}
            restoreDisabledReason={proposalBlocker}
            restoringVersion={restoreRevision.isPending ? (restoreRevision.variables?.version ?? null) : null}
            onRestore={restore}
          />
          <DeliveryLog deliveries={dossier.data.deliveries} />
        </div>
      </div>

      <PriceBookPicker
        open={pickerOpen && editable}
        onOpenChange={setPickerOpen}
        onPick={(item) => touch({ items: [...items, item] })}
      />

      {/* ── Dialogs ─────────────────────────────────────────────────────────── */}
      <ApproveDialog
        open={dialog === 'approve'}
        onOpenChange={(open) => {
          setDialog(open ? 'approve' : null);
          if (!open) approve.reset();
        }}
        quoteNumber={quoteNumber}
        clientName={clientName}
        version={quote.version}
        itemCount={savedItems.length}
        grandTotal={quote.financials.grand_total}
        pending={approve.isPending}
        error={approve.error}
        onReload={() => {
          setDialog(null);
          reload();
        }}
        onConfirm={() =>
          approve.mutate(etag, {
            onSuccess: (result) => {
              setDialog(null);
              setPdfPreviewUrl(result.pdf_preview_url ?? null);
              setNotice(
                result.pdf_ready === false
                  ? `Preventivo approvato (revisione ${result.version}), ma il PDF non è stato generato: usa «Rigenera il PDF».`
                  : `Preventivo approvato (revisione ${result.version}). Ora puoi inviarlo al cliente.`,
              );
            },
          })
        }
      />
      <ReasonDialog
        open={dialog === 'reject'}
        onOpenChange={(open) => {
          setDialog(open ? 'reject' : null);
          if (!open) reject.reset();
        }}
        title="Rifiutare il preventivo?"
        description="Il preventivo passa allo stato «Rifiutato». Potrai riaprirlo in seguito."
        confirmLabel="Rifiuta"
        destructive
        pending={reject.isPending}
        error={reject.error}
        onReload={() => {
          setDialog(null);
          reload();
        }}
        onConfirm={(reason) =>
          reject.mutate(reason, {
            onSuccess: () => {
              setDialog(null);
              setDraft(null);
              setNotice('Preventivo rifiutato.');
            },
          })
        }
      />
      <ReasonDialog
        open={dialog === 'reopen'}
        onOpenChange={(open) => {
          setDialog(open ? 'reopen' : null);
          if (!open) reopen.reset();
        }}
        title="Riaprire il preventivo?"
        description="Torna «In revisione» e potrai modificarlo: dovrai approvarlo di nuovo prima di inviarlo."
        confirmLabel="Riapri"
        pending={reopen.isPending}
        error={reopen.error}
        onReload={() => {
          setDialog(null);
          reload();
        }}
        onConfirm={(reason) =>
          reopen.mutate(reason, {
            onSuccess: () => {
              setDialog(null);
              setPdfPreviewUrl(null);
              setNotice('Preventivo riaperto: ora è in revisione.');
            },
          })
        }
      />
      <ReasonDialog
        open={dialog === 'revise'}
        onOpenChange={(open) => {
          setDialog(open ? 'revise' : null);
          if (!open) reopen.reset();
        }}
        title="Rivedere un preventivo già inviato?"
        description="Torna «In revisione» e potrai modificarlo: dovrai approvarlo e inviarlo di nuovo."
        confirmLabel="Rivedi e crea nuova revisione"
        pending={reopen.isPending}
        error={reopen.error}
        notice={
          <>
            <p className="font-medium">Attenzione: questo preventivo è già stato inviato al cliente.</p>
            <p>
              {sentAt
                ? `Inviato a ${sentTo} il ${formatDateTime(sentAt)}.`
                : `L'invio a ${sentTo} risulta avviato ma non confermato: controlla lo storico invii.`}{' '}
              Rivederlo crea una <strong>nuova revisione</strong> (rev.{' '}
              {quote.version + 1}) del preventivo {quoteNumber}: il cliente conserva la versione che ha già ricevuto finché
              non approvi e invii quella nuova.
            </p>
          </>
        }
        noticeTestId="revise-warning"
        onReload={() => {
          setDialog(null);
          reload();
        }}
        onConfirm={(reason) =>
          reopen.mutate(reason, {
            onSuccess: () => {
              setDialog(null);
              setPdfPreviewUrl(null);
              setNotice(
                'Preventivo riaperto in revisione. Il cliente ha ancora la versione già inviata: servono approvazione e un nuovo invio.',
              );
            },
          })
        }
      />
      <SendDialog
        projectId={projectId}
        open={dialog === 'send'}
        onOpenChange={(open) => setDialog(open ? 'send' : null)}
        pdfPreviewUrl={pdfPreviewUrl}
        onSent={onSent}
        onReload={() => {
          setDialog(null);
          reload();
        }}
      />
    </article>
  );
}

function ActionButton({
  children,
  onClick,
  disabled,
  primary,
  danger,
  testId,
  title,
}: {
  children: React.ReactNode;
  onClick: () => void;
  disabled?: boolean;
  primary?: boolean;
  danger?: boolean;
  testId: string;
  title?: string;
}) {
  const tone = primary
    ? 'bg-primary hover:bg-primary-hover text-on-primary font-medium border-transparent transition-colors'
    : danger
      ? 'border-danger/40 bg-surface text-danger-ink hover:bg-danger-subtle transition-colors'
      : 'border-line bg-surface hover:bg-primary-subtle hover:text-primary-ink hover:border-primary/40 transition-colors';
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      title={title}
      data-testid={testId}
      className={`inline-flex items-center gap-1.5 px-4 py-2 rounded-xl border text-sm disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer ${tone}`}
    >
      {children}
    </button>
  );
}
