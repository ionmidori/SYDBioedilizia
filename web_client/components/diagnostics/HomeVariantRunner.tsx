'use client';

/**
 * Runs one page of the automatic home test and moves on to the next one with a
 * full page load, so each starts with a fresh reCAPTCHA. The run (code, results
 * so far) travels in sessionStorage. Temporary, with `/diagnostica/home`.
 */
import { useEffect, useRef, useState } from 'react';
import { getToken } from 'firebase/app-check';
import { Alert } from '@/components/ui/alert';
import { Card } from '@/components/ui/card';
import { lateTokenOutcome } from '@/lib/app-check-timeout';
import { newReportId } from '@/lib/diagnostics/app-check-probe';
import type { HomeVariantReport } from '@/lib/diagnostics/app-check-report';
import { clearStoredToken, reloadedReport, runVariantProbe, type VariantWindow } from '@/lib/diagnostics/home-variant-probe';
import { HOME_TEST_PATH, HOME_VARIANTS, nextVariant, variantPath } from '@/lib/diagnostics/home-variants';
import { appCheck } from '@/lib/firebase';

const RUN_KEY = 'syd-home-test';
/** Opened more times than this, a page is not measured again: the browser keeps reloading it. */
const MAX_ATTEMPTS = 2;
const OUTCOME_LABELS: Record<HomeVariantReport['outcome'], string> = {
    ok: 'ok',
    error: 'errore',
    timeout: 'nessuna risposta',
    cached: 'non provata',
    reloaded: 'ricaricata dal browser',
};

interface Run {
    id: string;
    attempts: Record<string, number>;
    results: Record<string, string>;
    unsent: number;
    /** Kept after the end: iOS can reload the tab, and the code must still be there. */
    finished?: boolean;
}

function readRun(): Run | null {
    try {
        return JSON.parse(sessionStorage.getItem(RUN_KEY) ?? 'null') as Run | null;
    } catch {
        return null;
    }
}

function saveRun(run: Run): void {
    sessionStorage.setItem(RUN_KEY, JSON.stringify(run));
}

async function goTo(run: Run, id: string): Promise<void> {
    saveRun(run);
    await clearStoredToken(window.indexedDB);
    window.location.assign(variantPath(id));
}

export function HomeTestStart() {
    const [starting, setStarting] = useState(false);
    return (
        <button
            type="button"
            disabled={starting}
            onClick={() => {
                setStarting(true);
                void goTo(
                    { id: newReportId(window), attempts: {}, results: {}, unsent: 0 },
                    HOME_VARIANTS[0].id,
                );
            }}
            className="mt-6 inline-flex min-h-11 items-center rounded-full bg-primary px-6 text-on-primary focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
        >
            {starting ? 'Avvio…' : 'Avvia la prova'}
        </button>
    );
}

async function send(report: HomeVariantReport): Promise<boolean> {
    try {
        const response = await fetch('/api/diagnostics/app-check', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(report),
            keepalive: true,
        });
        return response.ok;
    } catch {
        return false;
    }
}

export function HomeVariantRunner({ variant }: { variant: string }) {
    const started = useRef(false);
    const [finished, setFinished] = useState<Run | null>(null);
    const [noRun, setNoRun] = useState(false);
    const index = HOME_VARIANTS.findIndex((v) => v.id === variant);

    useEffect(() => {
        if (started.current) return; // React Strict Mode runs effects twice
        started.current = true;

        const run = readRun();
        const measure = async () => {
            if (!run) {
                setNoRun(true); // opened without the start page
                return;
            }
            if (run.finished) {
                setFinished(run);
                return;
            }
            const attempt = (run.attempts[variant] ?? 0) + 1;
            run.attempts[variant] = attempt;
            saveRun(run);

            const instance = appCheck;
            const win = window as VariantWindow;
            const measured = attempt > MAX_ATTEMPTS
                ? reloadedReport(win)
                : await runVariantProbe({
                    win,
                    getSiteToken: () => (instance
                        ? getToken(instance, false)
                        : Promise.reject(new Error('no-app-check'))),
                    lateOutcome: lateTokenOutcome,
                    waitMs: HOME_VARIANTS[index].waitMs,
                });
            const sent = await send({
                kind: 'home_variant',
                runId: run.id,
                variant,
                attempt: Math.min(attempt, 10),
                userAgent: navigator.userAgent.slice(0, 300),
                ...measured,
            });
            run.results[variant] = OUTCOME_LABELS[measured.outcome];
            if (!sent) run.unsent += 1;

            // A stored token answered in place of reCAPTCHA: same page once more, store emptied.
            if (measured.outcome === 'cached' && attempt < MAX_ATTEMPTS) {
                await goTo(run, variant);
                return;
            }
            const next = nextVariant(variant);
            if (next) {
                await goTo(run, next.id);
                return;
            }
            run.finished = true;
            saveRun(run);
            setFinished({ ...run });
        };
        void measure();
    }, [index, variant]);

    return (
        <div className="fixed inset-x-0 top-0 z-[100] p-3">
            <Card elevation={3} className="mx-auto max-w-xl p-4">
                {finished ? (
                    <Alert
                        tone={finished.unsent ? 'warning' : 'success'}
                        title={finished.unsent
                            ? 'Prova completata, ma qualche invio non è riuscito. Manda uno screenshot.'
                            : 'Prova completata, puoi chiudere la pagina.'}
                    >
                        Codice della prova: <span className="font-mono">{finished.id}</span>
                        <ul className="mt-2 text-xs">
                            {HOME_VARIANTS.map((v) => (
                                <li key={v.id}>{v.id}: {finished.results[v.id] ?? '-'}</li>
                            ))}
                        </ul>
                    </Alert>
                ) : noRun ? (
                    <p className="text-sm text-ink">
                        Questa pagina fa parte di una prova.{' '}
                        <a href={HOME_TEST_PATH} className="text-primary-ink underline">Vai all’inizio della prova</a>
                    </p>
                ) : (
                    <p className="text-sm text-ink" aria-live="polite">
                        Prova {index + 1} di {HOME_VARIANTS.length} in corso. Lascia aperta la pagina senza toccarla:
                        si ricarica da sola più volte.
                    </p>
                )}
            </Card>
        </div>
    );
}
