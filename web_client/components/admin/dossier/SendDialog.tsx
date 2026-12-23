'use client';

import { useRef, useState } from 'react';
import { FileText, Loader2 } from 'lucide-react';

import { ErrorBanner } from '@/components/admin/dossier/ErrorBanner';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { useRegeneratePdf, useSendDefaults, useSendQuote } from '@/hooks/admin/use-admin';
import { AdminApiError } from '@/lib/admin/admin-api';
import { sendQuoteBodySchema, type SendDefaults, type SendQuoteResponse } from '@/types/admin-quote';

interface Props {
  projectId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** 15-minute link returned by the approval, if the admin just approved. */
  pdfPreviewUrl?: string | null;
  onSent: (result: SendQuoteResponse, to: string) => void;
  onReload?: () => void;
}

/** CC addresses typed as "a@x.it, b@y.it" (comma, semicolon or whitespace). */
export function parseCc(raw: string): string[] {
  return raw
    .split(/[\s,;]+/)
    .map((part) => part.trim())
    .filter(Boolean);
}

const INPUT =
  'w-full rounded-xl bg-surface border border-line px-3 py-2 text-base md:text-sm focus:outline-hidden focus:border-primary';

/**
 * Send the approved PDF. Everything is pre-filled from the server (recipient,
 * subject) and stays editable; nothing leaves until the admin confirms here.
 */
export function SendDialog({ projectId, open, onOpenChange, ...rest }: Props) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl max-h-[90vh] overflow-y-auto bg-surface border-line text-ink">
        <DialogHeader>
          <DialogTitle>Invia il preventivo al cliente</DialogTitle>
          <DialogDescription>
            Controlla destinatario e testo: puoi cambiare tutto prima dell&apos;invio.
          </DialogDescription>
        </DialogHeader>
        {/* Mounted only while open: every opening reads fresh defaults (the
            recipient or the PDF may have changed) and gets its own Idempotency-Key. */}
        {open && <SendDialogBody projectId={projectId} onCancel={() => onOpenChange(false)} {...rest} />}
      </DialogContent>
    </Dialog>
  );
}

function SendDialogBody({
  projectId,
  onCancel,
  ...rest
}: Omit<Props, 'open' | 'onOpenChange'> & { onCancel: () => void }) {
  const defaults = useSendDefaults(projectId, true);
  if (defaults.isPending) {
    return (
      <div className="py-10 flex justify-center">
        <Loader2 className="w-6 h-6 animate-spin text-primary-ink" aria-label="Caricamento" />
      </div>
    );
  }
  // Only without data: a failed re-read after a send must not discard what the
  // admin typed, nor the Idempotency-Key that makes the retry safe.
  if (!defaults.data) return <ErrorBanner error={defaults.error} onReload={rest.onReload} />;
  return <SendForm projectId={projectId} defaults={defaults.data} onCancel={onCancel} {...rest} />;
}

function SendForm({
  projectId,
  defaults,
  pdfPreviewUrl,
  onSent,
  onReload,
  onCancel,
}: Omit<Props, 'open' | 'onOpenChange'> & { defaults: SendDefaults; onCancel: () => void }) {
  const [to, setTo] = useState(defaults.to ?? '');
  const [cc, setCc] = useState('');
  const [subject, setSubject] = useState(defaults.subject);
  const [message, setMessage] = useState('');
  // The key identifies one exact send: retrying the SAME body after a lost
  // response is a no-op on the server, but a CHANGED body must get a new key,
  // otherwise the server would answer "already registered" and drop the fix.
  const keyRef = useRef<{ signature: string; key: string } | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(pdfPreviewUrl ?? null);

  const send = useSendQuote(projectId);
  const regenerate = useRegeneratePdf(projectId);

  const parsed = sendQuoteBodySchema.safeParse({
    to: to.trim(),
    cc: parseCc(cc),
    subject: subject.trim() || null,
    message: message.trim() || null,
  });
  const toInvalid = to.trim() !== '' && !sendQuoteBodySchema.shape.to.safeParse(to.trim()).success;
  const ccInvalid = cc.trim() !== '' && !sendQuoteBodySchema.shape.cc.safeParse(parseCc(cc)).success;
  const canSend = parsed.success && defaults.pdf_ready && !send.isPending;

  const submit = () => {
    if (!parsed.success) return;
    const signature = JSON.stringify(parsed.data);
    if (keyRef.current?.signature !== signature) keyRef.current = { signature, key: crypto.randomUUID() };
    send.mutate(
      { body: parsed.data, idempotencyKey: keyRef.current.key },
      { onSuccess: (result) => onSent(result, parsed.data.to) },
    );
  };

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
      className="space-y-4"
    >
      {!defaults.pdf_ready && (
        <div role="alert" className="rounded-xl border border-warning/30 bg-warning-subtle px-4 py-3 text-sm text-warning-ink space-y-2">
          <p>Il PDF di questa revisione non è pronto: senza non si può inviare.</p>
          <button
            type="button"
            disabled={regenerate.isPending}
            onClick={() => regenerate.mutate(undefined, { onSuccess: (r) => setPreviewUrl(r.pdf_preview_url ?? null) })}
            className="px-3 py-1.5 rounded-lg border border-warning/40 hover:bg-warning-subtle disabled:opacity-50 cursor-pointer"
          >
            {regenerate.isPending ? 'Generazione…' : 'Rigenera il PDF'}
          </button>
          <ErrorBanner error={regenerate.error} />
        </div>
      )}

      <label className="block space-y-1.5">
        <span className="text-sm">A (destinatario)</span>
        <input
          type="email"
          value={to}
          onChange={(e) => setTo(e.target.value)}
          autoComplete="off"
          aria-invalid={toInvalid}
          data-testid="send-to"
          className={INPUT}
        />
        {defaults.to_source === 'none' && (
          <span className="block text-xs text-warning-ink">Il cliente non ha lasciato un&apos;email: inseriscila a mano.</span>
        )}
        {defaults.to_source === 'profile' && (
          <span className="block text-xs text-ink-muted">Presa dal profilo attuale del cliente.</span>
        )}
        {toInvalid && <span role="alert" className="block text-xs text-danger-ink">Indirizzo email non valido.</span>}
      </label>

      <label className="block space-y-1.5">
        <span className="text-sm">In copia (facoltativo, max 3)</span>
        <input
          value={cc}
          onChange={(e) => setCc(e.target.value)}
          placeholder="nome@esempio.it, altro@esempio.it"
          autoComplete="off"
          aria-invalid={ccInvalid}
          data-testid="send-cc"
          className={INPUT}
        />
        {ccInvalid && <span role="alert" className="block text-xs text-danger-ink">Massimo 3 indirizzi email validi.</span>}
      </label>

      <label className="block space-y-1.5">
        <span className="text-sm">Oggetto</span>
        <input
          value={subject}
          onChange={(e) => setSubject(e.target.value)}
          maxLength={200}
          data-testid="send-subject"
          className={INPUT}
        />
      </label>

      <label className="block space-y-1.5">
        <span className="text-sm">Messaggio personale (facoltativo)</span>
        <textarea
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          rows={3}
          maxLength={2000}
          placeholder="Una riga in più per il cliente, aggiunta al testo standard."
          data-testid="send-message"
          className={INPUT}
        />
      </label>

      <details className="rounded-xl border border-line px-3 py-2 text-sm">
        <summary className="cursor-pointer text-ink-muted">Testo standard dell&apos;email</summary>
        <pre className="mt-2 whitespace-pre-wrap font-sans text-xs text-ink-muted" data-testid="send-body-preview">
          {defaults.body_preview}
        </pre>
      </details>

      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span className="inline-flex items-center gap-1.5 text-ink-muted">
          <FileText className="w-4 h-4" aria-hidden /> Allegato: <span className="font-medium">{defaults.attachment_name}</span>{' '}
          (rev. {defaults.revision})
        </span>
        {previewUrl && (
          <a
            href={previewUrl}
            target="_blank"
            rel="noopener noreferrer"
            data-testid="send-pdf-preview"
            className="text-primary-ink hover:underline"
          >
            Apri anteprima PDF
          </a>
        )}
      </div>

      <ErrorBanner error={send.error} onReload={onReload} />
      {send.error && !(send.error instanceof AdminApiError && send.error.status < 500) && (
        <p role="note" data-testid="send-ambiguous" className="text-xs text-warning-ink">
          Il server potrebbe aver già ricevuto la richiesta: controlla «Invii al cliente» prima di riprovare. Se cambi
          qualcosa e invii di nuovo, partirà una nuova email.
        </p>
      )}

      <div className="flex justify-end gap-2">
        <button type="button" onClick={onCancel} className="px-4 py-2 rounded-xl border border-line text-sm hover:bg-surface-muted transition-colors cursor-pointer">
          Annulla
        </button>
        <button
          type="submit"
          disabled={!canSend}
          data-testid="send-confirm"
          className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-primary hover:bg-primary-hover text-on-primary text-sm font-medium transition-colors disabled:opacity-50 cursor-pointer"
        >
          {send.isPending && <Loader2 className="w-4 h-4 animate-spin" aria-hidden />}
          Invia email
        </button>
      </div>
    </form>
  );
}
