'use client';

import { useState } from 'react';
import { CheckCircle2, Send } from 'lucide-react';
import { ResponsiveDrawer } from '@/components/ui/responsive-drawer';
import { Button } from '@/components/ui/button';
import { SydLoader } from '@/components/ui/SydLoader';
import { useSubmitQuote } from '@/hooks/use-submit-quote';
import { describeApiError } from '@/lib/api-client';
import type { QuoteSubmitResponse } from '@/types/quote';

interface SubmitQuoteDialogProps {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    /** The user's chat: the house the quote is of. */
    projectId: string;
    /** Called once the request is with the team (`duplicate`: it already was). */
    onSent?: (result: QuoteSubmitResponse) => void;
    /**
     * Sends the change asked in the chat while the admin has the quote, instead of the quote: it
     * waits for this confirmation (decision of 2 Dec 2026). Its words name SYD Bioedilizia, never a team.
     */
    proposal?: boolean;
}

// The backend messages are for developers: the client reads these.
const ERROR_MESSAGES: Record<string, string> = {
    QUOTE_EMPTY: 'Il preventivo non ha ancora lavorazioni: completalo in chat prima di inviarlo.',
    QUOTE_NOT_FOUND: 'La tua casa non ha ancora un preventivo: preparalo in chat.',
    INVALID_TRANSITION: 'Il preventivo non può essere inviato nello stato attuale (per esempio è stato chiuso dal nostro team). Scrivici e lo verifichiamo.',
    PERMISSION_DENIED: 'Accedi con il tuo account per inviare la richiesta.',
    PROPOSAL_NOT_PENDING: 'Non c’è nessuna modifica da inviare: forse l’hai già inviata.',
    QUOTE_NO_LONGER_PENDING: 'Il preventivo è cambiato nel frattempo: scrivi di nuovo la modifica in chat.',
};

function submitErrorMessage(error: unknown): string {
    const body = error as { error_code?: unknown; error?: unknown } | null;
    const code = body?.error_code;
    if (typeof code === 'string' && ERROR_MESSAGES[code]) return ERROR_MESSAGES[code];
    // slowapi's 429 body: {"error": "Rate limit exceeded: …"}, no error_code.
    if (typeof body?.error === 'string' && body.error.startsWith('Rate limit')) {
        return 'Troppi tentativi ravvicinati. Riprova tra qualche minuto.';
    }
    if (code === 'APP_CHECK_FAILED') return describeApiError(error);
    return 'Invio non riuscito. Controlla la connessione e riprova.';
}

/**
 * "Invia al team" — explicit confirmation before the quote of the house goes to
 * the team (from the dashboard and from the chat's summary card: the only way a
 * request reaches the team, the agent never sends it). The body is
 * mounted only while open: each opening gets its own Idempotency-Key, reused
 * by a retry after an error, so a double click never sends two emails.
 */
/** The words of each variant: the quote of the house, or a change of the quote the admin has. */
const COPY = {
    quote: {
        title: 'Invia al team',
        description: 'Richiesta di preventivo della tua casa',
        action: 'Invia al team',
    },
    proposal: {
        title: 'Invia la modifica',
        description: 'Modifica del preventivo della tua casa',
        action: 'Invia la modifica',
    },
} as const;

export function SubmitQuoteDialog({ open, onOpenChange, projectId, onSent, proposal = false }: SubmitQuoteDialogProps) {
    const copy = proposal ? COPY.proposal : COPY.quote;
    return (
        <ResponsiveDrawer
            open={open}
            onOpenChange={onOpenChange}
            title={copy.title}
            description={copy.description}
            className="sm:max-w-[500px] bg-surface border-line"
        >
            {open && (
                <SubmitQuoteBody
                    projectId={projectId}
                    proposal={proposal}
                    onClose={() => onOpenChange(false)}
                    onSent={onSent}
                />
            )}
        </ResponsiveDrawer>
    );
}

function SubmitQuoteBody({
    projectId,
    proposal,
    onClose,
    onSent,
}: {
    projectId: string;
    proposal: boolean;
    onClose: () => void;
    onSent?: (result: QuoteSubmitResponse) => void;
}) {
    const [idempotencyKey] = useState(() => crypto.randomUUID());
    const submit = useSubmitQuote();
    const copy = proposal ? COPY.proposal : COPY.quote;

    const handleSubmit = () => {
        submit.mutate({ projectId, idempotencyKey, proposal }, { onSuccess: (result) => onSent?.(result) });
    };

    let sentMessage: string;
    if (proposal) sentMessage = 'Modifica inviata a SYD Bioedilizia: riceverai il preventivo aggiornato via email.';
    else if (submit.data?.duplicate) {
        sentMessage = 'La richiesta è con il nostro team: la sta esaminando e riceverai il preventivo finale via email.';
    } else sentMessage = 'Richiesta inviata. Il nostro team la esamina e riceverai il preventivo finale via email.';

    if (submit.isSuccess) {
        return (
            <div
                className="space-y-4 py-2"
                onClick={(e) => e.stopPropagation()}
                onPointerDown={(e) => e.stopPropagation()}
            >
                <div role="status" className="flex items-start gap-3">
                    <CheckCircle2 aria-hidden="true" className="w-6 h-6 text-success-ink shrink-0 mt-0.5" />
                    {/* duplicate: a retry of this same click, or the quote was already sent from the card or the dashboard */}
                    <p className="text-sm text-ink-muted">{sentMessage}</p>
                </div>
                <div className="flex justify-end pt-2">
                    <Button type="button" onClick={onClose} className="bg-accent hover:bg-accent text-on-accent">
                        Chiudi
                    </Button>
                </div>
            </div>
        );
    }

    return (
        <div
            className="space-y-4 py-2"
            onClick={(e) => e.stopPropagation()}
            onPointerDown={(e) => e.stopPropagation()}
        >
            {proposal ? (
                <p className="text-sm text-ink-muted">
                    La modifica che mi hai descritto in chat arriva a SYD Bioedilizia insieme al
                    preventivo in preparazione: riceverai il preventivo aggiornato via email.
                </p>
            ) : (
                <p className="text-sm text-ink-muted">
                    Il team esamina tutte le stanze del preventivo, definisce voci e prezzi e ti invia il
                    preventivo finale via email. Dopo l&apos;invio, per aggiungere o cambiare qualcosa
                    scrivilo in chat: lo riportiamo al team.
                </p>
            )}

            {submit.isError && (
                <p role="alert" className="text-sm text-danger-ink">
                    {submitErrorMessage(submit.error)}
                </p>
            )}

            <div className="flex justify-end gap-2 pt-2">
                <Button
                    type="button"
                    variant="ghost"
                    onClick={onClose}
                    disabled={submit.isPending}
                    className="text-ink-muted hover:text-ink hover:bg-surface-muted"
                >
                    Annulla
                </Button>
                <Button
                    type="button"
                    onClick={handleSubmit}
                    disabled={submit.isPending}
                    className="bg-accent hover:bg-accent text-on-accent font-bold flex items-center gap-2"
                >
                    {submit.isPending ? (
                        <>
                            <SydLoader size="sm" />
                            Invio in corso…
                        </>
                    ) : (
                        <>
                            <Send aria-hidden="true" className="w-4 h-4" />
                            {copy.action}
                        </>
                    )}
                </Button>
            </div>
        </div>
    );
}
