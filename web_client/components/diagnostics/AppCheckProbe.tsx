'use client';

/**
 * Runs the App Check probe once (lib/diagnostics/app-check-probe.ts), shows
 * each step as it ends and sends the report to `/api/diagnostics/app-check`.
 * Temporary, with the page `/diagnostica/app-check`.
 */
import { useEffect, useRef, useState } from 'react';
import { getToken } from 'firebase/app-check';
import { Alert } from '@/components/ui/alert';
import { Card } from '@/components/ui/card';
import { StatusBadge, type StatusBadgeTone } from '@/components/ui/status-badge';
import { lateTokenOutcome } from '@/lib/app-check-timeout';
import type { ProbeStep } from '@/lib/diagnostics/app-check-report';
import { newReportId, runAppCheckProbe, type ProbeWindow } from '@/lib/diagnostics/app-check-probe';
import { appCheck } from '@/lib/firebase';

const STEP_LABELS: Record<string, string> = {
    network: 'Collegamento alla verifica',
    script: 'Caricamento della verifica',
    ready: 'Verifica pronta',
    execute: 'Verifica del browser',
    site_exchange: 'Verifica nel sito',
    site_late: 'Esito finale nel sito',
};

const OUTCOME_UI: Record<ProbeStep['outcome'], { tone: StatusBadgeTone; label: string }> = {
    ok: { tone: 'success', label: 'ok' },
    error: { tone: 'danger', label: 'errore' },
    timeout: { tone: 'warning', label: 'nessuna risposta' },
    skipped: { tone: 'neutral', label: 'saltato' },
};

type Phase = 'running' | 'sent' | 'send-failed';

export function AppCheckProbe() {
    const started = useRef(false);
    const [reportId, setReportId] = useState('');
    const [steps, setSteps] = useState<ProbeStep[]>([]);
    const [phase, setPhase] = useState<Phase>('running');

    useEffect(() => {
        if (started.current) return; // once per page load (React Strict Mode runs effects twice)
        started.current = true;
        const win = window as ProbeWindow;
        const id = newReportId(win);
        setReportId(id);

        const instance = appCheck;
        void runAppCheckProbe({
            win,
            doc: document,
            siteKey: process.env.NEXT_PUBLIC_RECAPTCHA_ENTERPRISE_SITE_KEY,
            appCheckEnabled: process.env.NEXT_PUBLIC_ENABLE_APP_CHECK === 'true',
            getSiteToken: instance ? () => getToken(instance, true) : null,
            lateOutcome: lateTokenOutcome,
            onStep: (step) => setSteps((previous) => [...previous, step]),
        })
            .then((report) =>
                fetch('/api/diagnostics/app-check', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ reportId: id, ...report }),
                    keepalive: true,
                }),
            )
            .then((response) => setPhase(response.ok ? 'sent' : 'send-failed'))
            .catch(() => setPhase('send-failed'));
    }, []);

    return (
        <div className="mt-6 space-y-4">
            <Card elevation={1} className="p-4">
                <ul className="space-y-3">
                    {steps.map((step) => {
                        const ui = OUTCOME_UI[step.outcome];
                        return (
                            <li key={step.name} className="flex items-center justify-between gap-3 text-sm">
                                <span className="text-ink">{STEP_LABELS[step.name] ?? step.name}</span>
                                <span className="flex items-center gap-2">
                                    <span className="text-ink-muted tabular-nums">{(step.ms / 1000).toFixed(1)} s</span>
                                    <StatusBadge tone={ui.tone}>{ui.label}</StatusBadge>
                                </span>
                            </li>
                        );
                    })}
                    {phase === 'running' && (
                        <li className="text-sm text-ink-muted" aria-live="polite">
                            Prova in corso, può durare fino a un minuto e mezzo…
                        </li>
                    )}
                </ul>
            </Card>
            {phase === 'sent' && (
                <Alert tone="success" title="Prova completata, puoi chiudere la pagina.">
                    Codice della prova: <span className="font-mono">{reportId}</span>
                </Alert>
            )}
            {phase === 'send-failed' && (
                <Alert tone="warning" title="Prova completata, ma l'invio non è riuscito.">
                    Manda uno screenshot di questa pagina. Codice della prova:{' '}
                    <span className="font-mono">{reportId}</span>
                </Alert>
            )}
        </div>
    );
}
