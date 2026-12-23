'use client';

import { useState } from 'react';
import { Loader2, Trash2 } from 'lucide-react';
import { PasskeyButton } from '@/components/auth/PasskeyButton';
import { Button } from '@/components/ui/button';
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from '@/components/ui/dialog';
import { usePasskeys, useRefreshPasskeys, useRemovePasskey } from '@/hooks/use-passkeys';
import { useAuth } from '@/hooks/useAuth';
import { describeApiError, isRecentLoginRequired } from '@/lib/api-client';
import type { PasskeySummary } from '@/types/passkey';

function formatDay(value: string | null): string | null {
    const date = value ? new Date(value) : null;
    if (!date || Number.isNaN(date.getTime())) return null;
    return date.toLocaleDateString('it-IT', { day: '2-digit', month: 'short', year: 'numeric' });
}

function nameOf(passkey: PasskeySummary): string {
    return passkey.device_name ?? 'Dispositivo non indicato';
}

function removalError(error: unknown): string {
    const { error_code: code, detail } = (error ?? {}) as { error_code?: unknown; detail?: unknown };
    return isRecentLoginRequired(code, detail) || code === 'APP_CHECK_FAILED'
        ? describeApiError(error)
        : 'Impossibile rimuovere la passkey. Riprova.';
}

/** The passkeys of the account in the profile: activate one, see them, remove one. */
export function PasskeyManager({ onChange }: { onChange?: () => void }) {
    const { user } = useAuth();
    const { data: passkeys, isPending, isError, refetch } = usePasskeys();
    const refresh = useRefreshPasskeys();
    const removal = useRemovePasskey();
    const [toRemove, setToRemove] = useState<PasskeySummary | null>(null);
    const [removed, setRemoved] = useState(false);
    // The "Disconnetti tutti i dispositivi" button is only there for these accounts.
    const canCloseSessions = !!user?.email && !user.isAnonymous;

    const askRemoval = (passkey: PasskeySummary) => {
        removal.reset();
        setRemoved(false);
        setToRemove(passkey);
    };

    const confirmRemoval = () => {
        if (!toRemove) return;
        removal.mutate(toRemove.id, {
            onSuccess: () => {
                setToRemove(null);
                setRemoved(true);
                onChange?.();
            },
        });
    };

    const handleActivated = () => {
        setRemoved(false);
        void refresh();
        onChange?.();
    };

    return (
        <div className="space-y-6">
            <PasskeyButton mode="register" onSuccess={handleActivated} />

            <div className="space-y-3">
                <h4 className="text-sm font-medium text-ink">Le tue passkey</h4>

                {isPending && <p className="text-sm text-ink-muted">Caricamento delle passkey…</p>}

                {isError && (
                    <div className="flex items-center justify-between gap-4">
                        <p role="alert" className="text-sm text-danger-ink">Impossibile caricare le passkey.</p>
                        <Button type="button" variant="secondary" size="sm" onClick={() => void refetch()}>
                            Riprova
                        </Button>
                    </div>
                )}

                {!isError && passkeys?.length === 0 && (
                    <p className="text-sm text-ink-muted">Nessuna passkey attiva su questo account.</p>
                )}

                {!isError && !!passkeys?.length && (
                    <ul className="divide-y divide-line">
                        {passkeys.map((passkey) => (
                            <li key={passkey.id} className="flex items-center justify-between gap-4 py-3">
                                <div className="min-w-0 space-y-0.5">
                                    <p className="text-sm font-medium text-ink">{nameOf(passkey)}</p>
                                    <p className="text-xs text-ink-muted">
                                        Attivata il {formatDay(passkey.created_at) ?? '—'}
                                    </p>
                                    <p className="text-xs text-ink-muted">
                                        Ultimo uso: {formatDay(passkey.last_used_at) ?? 'non disponibile'}
                                    </p>
                                </div>
                                <Button
                                    type="button"
                                    variant="secondary"
                                    className="shrink-0"
                                    aria-label={`Rimuovi la passkey ${nameOf(passkey)}`}
                                    onClick={() => askRemoval(passkey)}
                                >
                                    <Trash2 className="w-4 h-4 mr-2" aria-hidden="true" />
                                    Rimuovi
                                </Button>
                            </li>
                        ))}
                    </ul>
                )}

                {removed && (
                    <p role="status" className="text-sm text-success-ink">
                        Passkey rimossa.
                        {canCloseSessions && (
                            <>
                                {' '}Hai perso il telefono?{' '}
                                <a href="#sessioni" className="underline underline-offset-4">
                                    Disconnetti anche tutti i dispositivi
                                </a>
                                .
                            </>
                        )}
                    </p>
                )}
            </div>

            <Dialog open={toRemove !== null} onOpenChange={(open) => !open && !removal.isPending && setToRemove(null)}>
                <DialogContent className="sm:max-w-md border-line text-ink">
                    <DialogHeader>
                        <DialogTitle>Rimuovere la passkey{toRemove?.device_name ? ` «${toRemove.device_name}»` : ''}?</DialogTitle>
                        <DialogDescription className="text-ink-muted pt-2">
                            Questa passkey non potrà più accedere al tuo account SYD. Resta però salvata nel portachiavi
                            del dispositivo: per eliminarla del tutto, toglila anche dalle impostazioni delle password.
                        </DialogDescription>
                    </DialogHeader>
                    {removal.isError && (
                        <p role="alert" className="text-sm text-danger-ink">{removalError(removal.error)}</p>
                    )}
                    <DialogFooter className="gap-2">
                        <Button type="button" variant="ghost" onClick={() => setToRemove(null)} disabled={removal.isPending}>
                            Annulla
                        </Button>
                        <Button type="button" variant="danger" onClick={confirmRemoval} disabled={removal.isPending}>
                            {removal.isPending && <Loader2 className="w-4 h-4 animate-spin mr-2" aria-hidden="true" />}
                            Rimuovi
                        </Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>
        </div>
    );
}
