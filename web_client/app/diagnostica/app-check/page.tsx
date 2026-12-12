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

/**
 * Buffers CSP violations from the first byte, before Firebase App Check (loaded
 * by the root layout) injects the reCAPTCHA script: the probe starts after
 * hydration and would miss a violation on that load. Read as `window.__sydCsp`.
 * Static text, no data: the fallback CSP of static pages allows inline scripts.
 */
const EARLY_CSP_BUFFER = `window.__sydCsp=[];document.addEventListener('securitypolicyviolation',function(e){if(window.__sydCsp.length<10){window.__sydCsp.push({blockedURI:String(e.blockedURI||''),violatedDirective:String(e.violatedDirective||''),effectiveDirective:String(e.effectiveDirective||'')})}});`;

export default function AppCheckDiagnosticPage() {
    return (
        <main className="mx-auto max-w-xl px-4 py-10">
            <script dangerouslySetInnerHTML={{ __html: EARLY_CSP_BUFFER }} />
            <h1 className="font-serif text-2xl text-ink">Verifica del dispositivo</h1>
            <p className="mt-2 text-sm text-ink-muted">
                Questa pagina controlla se il tuo browser supera la verifica di sicurezza del sito. Lasciala aperta
                finché non compare il messaggio finale, poi fai uno screenshot.
            </p>
            <AppCheckProbe />
        </main>
    );
}
