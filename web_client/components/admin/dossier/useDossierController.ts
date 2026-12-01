'use client';

import { useMemo, useState } from 'react';

import { clientDisplayName } from '@/components/admin/dossier/DossierCards';
import type { DossierDialogKind } from '@/components/admin/dossier/DossierActionBar';
import {
  useAdminDossier,
  useAdminMe,
  useApplyProposal,
  useApproveQuote,
  useClaimQuote,
  useEditQuote,
  useNow,
  useRegeneratePdf,
  useRejectQuote,
  useReleaseQuote,
  useReopenQuote,
  useRestoreRevision,
} from '@/hooks/admin/use-admin';
import { useUnsavedGuard } from '@/hooks/admin/use-unsaved-guard';
import { computeTotals, itemsEqual, lineTotal, validateItems } from '@/lib/admin/quote-math';
import type { EditQuoteBody, SendQuoteResponse } from '@/types/admin-quote';
import type { QuoteItem, QuoteStatus } from '@/types/quote';

const REVIEWABLE: ReadonlyArray<QuoteStatus> = ['draft', 'pending_review', 'in_review'];
/** Mirrors LOCK_LEASE in backend_python/src/services/admin_quotes.py. */
const LOCK_MINUTES = 30;
const FOLLOWUP_STATUSES: ReadonlySet<QuoteStatus> = new Set(['pending_review', 'in_review', 'approved']);

interface Draft {
  baseEtag: string;
  savedAs: string | null;
  items: QuoteItem[];
  notes: string;
  vatPercent: number;
}

const toPercent = (rate: number): number => Math.round(rate * 10000) / 100;

/**
 * State & mutation controller for `DossierView`: ETag If-Match optimistic concurrency,
 * unsaved guard, review lock, AI proposal apply, revision restore, approval, and send.
 */
export function useDossierController(projectId: string) {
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
  const [dialog, setDialog] = useState<DossierDialogKind>(null);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [pdfPreviewUrl, setPdfPreviewUrl] = useState<string | null>(null);

  const quote = dossier.data?.quote;
  const etag = dossier.data?.etag ?? '';
  const savedItems = useMemo(() => quote?.items ?? [], [quote]);
  const savedNotes = quote?.admin_notes ?? '';
  const savedVat = toPercent(quote?.financials.vat_rate ?? 0.22);

  const activeDraft = draft && draft.savedAs && draft.savedAs === etag ? null : draft;
  const awaitingRefresh = !!activeDraft?.savedAs && dossier.isFetching;
  const items = activeDraft?.items ?? savedItems;
  const review = quote?.review;
  const lockedAt = review?.locked_at ? Date.parse(review.locked_at) : Number.NaN;
  const lockActive = !!review?.locked_by && Number.isFinite(lockedAt) && now - lockedAt < LOCK_MINUTES * 60_000;
  const lockedByMe = lockActive && review?.locked_by === me.data?.uid;
  const lockedByOther = lockActive && !lockedByMe;
  const reviewable = quote ? REVIEWABLE.includes(quote.status) : false;
  const canEdit = reviewable && !lockedByOther;

  const hasUnsavedEdits =
    canEdit &&
    activeDraft !== null &&
    (!itemsEqual(activeDraft.items, savedItems) ||
      activeDraft.notes !== savedNotes ||
      activeDraft.vatPercent !== savedVat);
  useUnsavedGuard('dossier', hasUnsavedEdits);

  const notes = activeDraft?.notes ?? savedNotes;
  const vatPercent = activeDraft?.vatPercent ?? savedVat;
  const itemErrors = useMemo(() => validateItems(items), [items]);
  const vatInvalid = !Number.isFinite(vatPercent) || vatPercent < 0 || vatPercent > 50;
  const totals = useMemo(() => computeTotals(items, vatInvalid ? 0 : vatPercent / 100), [items, vatPercent, vatInvalid]);

  if (!quote || !dossier.data) {
    return { ready: false as const, dossier };
  }

  const status = quote.status;
  const editable = canEdit && !awaitingRefresh;
  const draftShown = canEdit && activeDraft !== null;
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
  const pdfReady = !!quote.pdf_blob_path && (approvedRevision === null || quote.pdf_revision === approvedRevision);
  const lastSent = [...dossier.data.deliveries]
    .filter((d) => d.status !== 'failed' && d.status !== 'queued')
    .sort((a, b) => (b.sent_at ?? b.created_at ?? '').localeCompare(a.sent_at ?? a.created_at ?? ''))[0];
  const sentAt = quote.sent_at ?? lastSent?.sent_at ?? null;
  const followup =
    quote.client_followup?.version === quote.version && FOLLOWUP_STATUSES.has(status) ? quote.client_followup : null;
  const sentTo = lastSent?.to ?? quote.client_snapshot?.email ?? 'il cliente';
  const quoteNumber = quote.quote_number ?? 'Senza numero';
  const clientName = clientDisplayName(quote.client_snapshot);
  const proposalBlocker = !reviewable
    ? 'Riapri il preventivo per modificarlo'
    : lockedByOther
      ? 'Il preventivo è in revisione da un altro admin'
      : draftShown
        ? 'Salva o annulla prima le modifiche'
        : undefined;

  const touch = (patch: Partial<Pick<Draft, 'items' | 'notes' | 'vatPercent'>>) =>
    setDraft({
      baseEtag: activeDraft?.savedAs ?? activeDraft?.baseEtag ?? etag,
      savedAs: null,
      items: activeDraft?.items ?? savedItems,
      notes: activeDraft?.notes ?? savedNotes,
      vatPercent: activeDraft?.vatPercent ?? savedVat,
      ...patch,
    });

  const resetErrors = () => {
    for (const m of [claim, release, edit, applyProposal, restoreRevision, approve, reject, reopen, regenerate]) {
      m.reset();
    }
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
        onSuccess: (r) => {
          setDraft((prev) => (prev ? { ...prev, savedAs: r.etag } : prev));
          setShowErrors(false);
          setNotice(`Modifiche salvate: nuova revisione ${r.version}.`);
        },
      },
    );
  };

  const applyAiProposal = (proposalCreatedAt: string) => {
    if (busy || proposalBlocker) return;
    setNotice(null);
    applyProposal.mutate(
      { etag, proposalCreatedAt },
      { onSuccess: (r) => setNotice(`Proposta AI applicata alla bozza: nuova revisione ${r.version}.`) },
    );
  };

  const restore = (version: number) => {
    if (busy || proposalBlocker) return;
    setNotice(null);
    restoreRevision.mutate(
      { etag, version },
      { onSuccess: (r) => setNotice(`Revisione ${version} ripristinata: nuova revisione ${r.version}.`) },
    );
  };

  const confirmApprove = () =>
    approve.mutate(etag, {
      onSuccess: (r) => {
        setDialog(null);
        setPdfPreviewUrl(r.pdf_preview_url ?? null);
        setNotice(
          r.pdf_ready === false
            ? `Preventivo approvato (revisione ${r.version}), ma il PDF non è stato generato: usa «Rigenera il PDF».`
            : `Preventivo approvato (revisione ${r.version}). Ora puoi inviarlo al cliente.`,
        );
      },
    });

  const confirmReject = (reason: string) =>
    reject.mutate(reason, {
      onSuccess: () => {
        setDialog(null);
        setDraft(null);
        setNotice('Preventivo rifiutato.');
      },
    });

  const confirmReopen = (reason: string) =>
    reopen.mutate(reason, {
      onSuccess: () => {
        setDialog(null);
        setPdfPreviewUrl(null);
        setNotice('Preventivo riaperto: ora è in revisione.');
      },
    });

  const confirmRevise = (reason: string) =>
    reopen.mutate(reason, {
      onSuccess: () => {
        setDialog(null);
        setPdfPreviewUrl(null);
        setNotice(
          'Preventivo riaperto in revisione. Il cliente ha ancora la versione già inviata: servono approvazione e un nuovo invio.',
        );
      },
    });

  const onSent = (result: SendQuoteResponse, to: string) => {
    setDialog(null);
    setNotice(
      result.duplicate
        ? 'Questo invio era già stato registrato.'
        : result.delivery_status === 'queued'
          ? `Email messa in coda per ${to}: partirà a breve.`
          : `Email inviata a ${to}.`,
    );
  };

  return {
    ready: true as const,
    dossier,
    data: dossier.data,
    quote,
    status,
    review,
    quoteNumber,
    clientName,
    savedItems,
    items,
    shownItems,
    shownNotes,
    shownVat,
    shownTotals,
    totals,
    itemErrors,
    vatInvalid,
    showErrors,
    hasLineErrors,
    reviewable,
    canEdit,
    editable,
    draftShown,
    stale,
    dirty,
    busy,
    lockedByMe,
    lockedByOther,
    approvedRevision,
    pdfReady,
    pdfPreviewUrl,
    sentAt,
    sentTo,
    followup,
    notice,
    dialog,
    setDialog,
    pickerOpen,
    setPickerOpen,
    proposalBlocker,
    mutations: { claim, release, edit, approve, reject, reopen, regenerate, applyProposal, restoreRevision },
    bannerError:
      claim.error ?? release.error ?? edit.error ?? applyProposal.error ?? restoreRevision.error ?? regenerate.error,
    actions: {
      touch,
      reload,
      save,
      applyAiProposal,
      restore,
      confirmApprove,
      confirmReject,
      confirmReopen,
      confirmRevise,
      onSent,
      regeneratePdf: () => regenerate.mutate(undefined, { onSuccess: (r) => setPdfPreviewUrl(r.pdf_preview_url ?? null) }),
    },
  };
}
