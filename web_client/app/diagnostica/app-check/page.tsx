import type { Metadata } from 'next';
import { AppCheckProbe } from '@/components/diagnostics/AppCheckProbe';

/**
 * Diagnostic page for the device check (reCAPTCHA / App Check) on iPhone
 * Safari, opened from a link sent by hand. Not linked, not indexed.
 * Temporary: remove once the diagnosis is done.
 */
export const metadata: Metadata = {
    title: 'Verifica del dispositivo',
    robots: { index: false, follow: false, nocache: true },
};

export default function AppCheckDiagnosticPage() {
    return (
        <main className="mx-auto max-w-xl px-4 py-10">
            <h1 className="font-serif text-2xl text-ink">Verifica del dispositivo</h1>
            <p className="mt-2 text-sm text-ink-muted">
                Questa pagina controlla se il tuo browser supera la verifica di sicurezza del sito. Lasciala aperta
                finché non compare il messaggio finale, poi fai uno screenshot.
            </p>
            <AppCheckProbe />
        </main>
    );
}
