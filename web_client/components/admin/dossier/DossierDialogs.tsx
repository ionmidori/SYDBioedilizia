'use client';

import { ApproveDialog } from '@/components/admin/dossier/ApproveDialog';
import type { DossierDialogKind } from '@/components/admin/dossier/DossierActionBar';
import { PriceBookPicker } from '@/components/admin/dossier/PriceBookPicker';
import { ReasonDialog } from '@/components/admin/dossier/ReasonDialog';
import { SendDialog } from '@/components/admin/dossier/SendDialog';
import { formatDateTime } from '@/components/admin/quote-status';
import type { SendQuoteResponse } from '@/types/admin-quote';
import type { QuoteItem } from '@/types/quote';

export function DossierDialogs({
  projectId,
  dialog,
  setDialog,
  pickerOpen,
  setPickerOpen,
  editable,
  quoteNumber,
  clientName,
  version,
  itemCount,
  grandTotal,
  sentAt,
  sentTo,
  pdfPreviewUrl,
  approvePending,
  approveError,
  onApproveReset,
  onApproveConfirm,
  rejectPending,
  rejectError,
  onRejectReset,
  onRejectConfirm,
  reopenPending,
  reopenError,
  onReopenReset,
  onReopenConfirm,
  onReviseConfirm,
  onPickItem,
  onSent,
  onReload,
}: {
  projectId: string;
  dialog: DossierDialogKind;
  setDialog: (next: DossierDialogKind) => void;
  pickerOpen: boolean;
  setPickerOpen: (open: boolean) => void;
  editable: boolean;
  quoteNumber: string;
  clientName: string;
  version: number;
  itemCount: number;
  grandTotal: number;
  sentAt: string | null;
  sentTo: string;
  pdfPreviewUrl: string | null;
  approvePending: boolean;
  approveError: unknown;
  onApproveReset: () => void;
  onApproveConfirm: () => void;
  rejectPending: boolean;
  rejectError: unknown;
  onRejectReset: () => void;
  onRejectConfirm: (reason: string) => void;
  reopenPending: boolean;
  reopenError: unknown;
  onReopenReset: () => void;
  onReopenConfirm: (reason: string) => void;
  onReviseConfirm: (reason: string) => void;
  onPickItem: (item: QuoteItem) => void;
  onSent: (result: SendQuoteResponse, to: string) => void;
  onReload: () => void;
}) {
  const closeAndReload = () => {
    setDialog(null);
    onReload();
  };

  return (
    <>
      <PriceBookPicker open={pickerOpen && editable} onOpenChange={setPickerOpen} onPick={onPickItem} />

      <ApproveDialog
        open={dialog === 'approve'}
        onOpenChange={(open) => {
          setDialog(open ? 'approve' : null);
          if (!open) onApproveReset();
        }}
        quoteNumber={quoteNumber}
        clientName={clientName}
        version={version}
        itemCount={itemCount}
        grandTotal={grandTotal}
        pending={approvePending}
        error={approveError}
        onReload={closeAndReload}
        onConfirm={onApproveConfirm}
      />

      <ReasonDialog
        open={dialog === 'reject'}
        onOpenChange={(open) => {
          setDialog(open ? 'reject' : null);
          if (!open) onRejectReset();
        }}
        title="Rifiutare il preventivo?"
        description="Il preventivo passa allo stato «Rifiutato». Potrai riaprirlo in seguito."
        confirmLabel="Rifiuta"
        destructive
        pending={rejectPending}
        error={rejectError}
        onReload={closeAndReload}
        onConfirm={onRejectConfirm}
      />

      <ReasonDialog
        open={dialog === 'reopen'}
        onOpenChange={(open) => {
          setDialog(open ? 'reopen' : null);
          if (!open) onReopenReset();
        }}
        title="Riaprire il preventivo?"
        description="Torna «In revisione» e potrai modificarlo: dovrai approvarlo di nuovo prima di inviarlo."
        confirmLabel="Riapri"
        pending={reopenPending}
        error={reopenError}
        onReload={closeAndReload}
        onConfirm={onReopenConfirm}
      />

      <ReasonDialog
        open={dialog === 'revise'}
        onOpenChange={(open) => {
          setDialog(open ? 'revise' : null);
          if (!open) onReopenReset();
        }}
        title="Rivedere un preventivo già inviato?"
        description="Torna «In revisione» e potrai modificarlo: dovrai approvarlo e inviarlo di nuovo."
        confirmLabel="Rivedi e crea nuova revisione"
        pending={reopenPending}
        error={reopenError}
        notice={
          <>
            <p className="font-medium">Attenzione: questo preventivo è già stato inviato al cliente.</p>
            <p>
              {sentAt
                ? `Inviato a ${sentTo} il ${formatDateTime(sentAt)}.`
                : `L'invio a ${sentTo} risulta avviato ma non confermato: controlla lo storico invii.`}{' '}
              Rivederlo crea una <strong>nuova revisione</strong> (rev. {version + 1}) del preventivo {quoteNumber}: il
              cliente conserva la versione che ha già ricevuto finché non approvi e invii quella nuova.
            </p>
          </>
        }
        noticeTestId="revise-warning"
        onReload={closeAndReload}
        onConfirm={onReviseConfirm}
      />

      <SendDialog
        projectId={projectId}
        open={dialog === 'send'}
        onOpenChange={(open) => setDialog(open ? 'send' : null)}
        pdfPreviewUrl={pdfPreviewUrl}
        onSent={onSent}
        onReload={closeAndReload}
      />
    </>
  );
}
