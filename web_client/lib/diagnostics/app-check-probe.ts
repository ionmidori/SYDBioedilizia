/**
 * Step-by-step probe of reCAPTCHA Enterprise and the App Check exchange, for
 * `/diagnostica/app-check`.
 *
 * On iPhone Safari (11 Dec 2026) the site's token request never settled and
 * the backend log only said `client-timeout;pending`. Each cause has a different
 * fix, so the probe tells them apart:
 * - `script` fails: Safari does not load reCAPTCHA (another provider is needed);
 * - `ready` / `execute` hang: reCAPTCHA loads but does not answer (key settings);
 * - `execute` works but `site_exchange` does not: our integration is at fault.
 * CSP violations, the reCAPTCHA network entries and page visibility changes are
 * collected alongside. Never a token or a key in the report.
 *
 * Pure of React and of the Firebase singleton (everything comes through
 * `ProbeDeps`), so it is unit-testable.
 */
import {
    stripQuery,
    type AppCheckReport,
    type CspViolation,
    type ProbeStep,
    type ResourceEntry,
} from '@/lib/diagnostics/app-check-report';

interface Enterprise {
    ready: (callback: () => void) => void;
    execute: (siteKey: string, options: { action: string }) => Promise<string>;
}

export type ProbeWindow = Window & { grecaptcha?: { enterprise?: Enterprise } };

export interface ProbeDeps {
    win: ProbeWindow;
    doc: Document;
    siteKey: string | undefined;
    appCheckEnabled: boolean;
    /** The site's own App Check token request (`getToken(appCheck, true)`), or null without App Check. */
    getSiteToken: (() => Promise<{ token: string }>) | null;
    /** What became of the site's request after its wait ran out (`lateTokenOutcome`). */
    lateOutcome: () => string;
    stepTimeoutMs?: number;
    /** Each step as it ends, for the page to show progress. */
    onStep?: (step: ProbeStep) => void;
}

export const PROBE_STEP_TIMEOUT_MS = 20_000;
const POLL_MS = 100;
const SCRIPT_PATH = 'recaptcha/enterprise.js';

class StepTimeout extends Error {}

function withTimeout<T>(promise: Promise<T>, ms: number): Promise<T> {
    return new Promise<T>((resolve, reject) => {
        const timer = setTimeout(() => reject(new StepTimeout()), ms);
        promise.then(
            (value) => { clearTimeout(timer); resolve(value); },
            (error: unknown) => { clearTimeout(timer); reject(error); },
        );
    });
}

function errorDetail(error: unknown): string {
    const code = (error as { code?: unknown } | null)?.code;
    if (typeof code === 'string') return code.slice(0, 200);
    const message = (error as Error | null)?.message;
    return (typeof message === 'string' && message ? message : String(error)).slice(0, 200);
}

/** Resolves once `grecaptcha.enterprise` exists. */
function waitForEnterprise(win: ProbeWindow): Promise<Enterprise> {
    return new Promise((resolve) => {
        const check = () => {
            const enterprise = win.grecaptcha?.enterprise;
            if (enterprise && typeof enterprise.ready === 'function') resolve(enterprise);
            else setTimeout(check, POLL_MS);
        };
        check();
    });
}

function loadScript(doc: Document, siteKey: string): Promise<void> {
    return new Promise((resolve, reject) => {
        const script = doc.createElement('script');
        script.src = `https://www.google.com/${SCRIPT_PATH}?render=${encodeURIComponent(siteKey)}`;
        script.async = true;
        script.onload = () => resolve();
        script.onerror = () => reject(new Error('script-onerror'));
        doc.head.appendChild(script);
    });
}

export async function runAppCheckProbe(deps: ProbeDeps): Promise<Omit<AppCheckReport, 'reportId'>> {
    const { win, doc, siteKey } = deps;
    const timeoutMs = deps.stepTimeoutMs ?? PROBE_STEP_TIMEOUT_MS;
    const startedAt = Date.now();
    const steps: ProbeStep[] = [];
    const cspViolations: CspViolation[] = [];
    const visibility: string[] = [];

    const onViolation = (event: Event) => {
        const v = event as SecurityPolicyViolationEvent;
        if (cspViolations.length >= 10) return;
        cspViolations.push({
            blockedURI: stripQuery(v.blockedURI ?? ''),
            violatedDirective: (v.violatedDirective ?? '').slice(0, 100),
            effectiveDirective: (v.effectiveDirective ?? '').slice(0, 100),
        });
    };
    const elapsed = () => `${Math.round((Date.now() - startedAt) / 100) / 10}s`;
    const onVisibility = () => {
        if (visibility.length < 20) visibility.push(`${doc.visibilityState}@${elapsed()}`);
    };
    const onPageHide = () => {
        if (visibility.length < 20) visibility.push(`pagehide@${elapsed()}`);
    };
    doc.addEventListener('securitypolicyviolation', onViolation);
    doc.addEventListener('visibilitychange', onVisibility);
    win.addEventListener('pagehide', onPageHide);

    const record = (step: ProbeStep) => {
        steps.push(step);
        deps.onStep?.(step);
    };

    async function step<T>(name: string, run: () => Promise<T>, detail: (value: T) => string): Promise<T | undefined> {
        const t0 = Date.now();
        try {
            const value = await withTimeout(run(), timeoutMs);
            record({ name, outcome: 'ok', ms: Date.now() - t0, detail: detail(value).slice(0, 200) });
            return value;
        } catch (error) {
            const timedOut = error instanceof StepTimeout;
            record({
                name,
                outcome: timedOut ? 'timeout' : 'error',
                ms: Date.now() - t0,
                detail: timedOut ? undefined : errorDetail(error),
            });
            return undefined;
        }
    }
    const skip = (name: string, detail: string) => record({ name, outcome: 'skipped', ms: 0, detail });

    // The site's own request, started at once like a page of the site would.
    const siteStartedAt = Date.now();
    const siteRequest = deps.getSiteToken?.();
    siteRequest?.catch(() => {}); // awaited below; never an unhandled rejection meanwhile

    // 1. reCAPTCHA script: already there (Firebase App Check loads it), or ours.
    let enterprise: Enterprise | undefined;
    if (!siteKey) {
        skip('script', 'no-site-key');
    } else {
        const present = doc.querySelector(`script[src*="${SCRIPT_PATH}"]`) !== null;
        enterprise = await step(
            'script',
            async () => {
                if (!win.grecaptcha?.enterprise && !present) await loadScript(doc, siteKey);
                return waitForEnterprise(win);
            },
            () => (present ? 'loaded-by-site' : 'loaded-by-probe'),
        );
    }

    // 2-3. reCAPTCHA on its own: ready, then a token (its length only).
    const ready = enterprise
        ? await step('ready', () => new Promise<true>((resolve) => enterprise.ready(() => resolve(true))), () => '')
        : (skip('ready', 'no-script'), undefined);
    if (enterprise && ready && siteKey) {
        await step(
            'execute',
            () => enterprise.execute(siteKey, { action: 'diagnostic' }),
            (token) => `len=${typeof token === 'string' ? token.length : 0}`,
        );
    } else {
        skip('execute', 'not-ready');
    }

    // 4. The site's App Check exchange (the request the backend log reports).
    if (siteRequest) {
        const remaining = Math.max(0, timeoutMs - (Date.now() - siteStartedAt));
        try {
            const result = await withTimeout(siteRequest, remaining);
            record({
                name: 'site_exchange',
                outcome: result.token ? 'ok' : 'error',
                ms: Date.now() - siteStartedAt,
                detail: result.token ? `len=${result.token.length}` : 'empty-token',
            });
        } catch (error) {
            const timedOut = error instanceof StepTimeout;
            record({
                name: 'site_exchange',
                outcome: timedOut ? 'timeout' : 'error',
                ms: Date.now() - siteStartedAt,
                detail: timedOut ? undefined : errorDetail(error),
            });
        }
        // What the site's request (left running past its own limit) became by now.
        record({ name: 'site_late', outcome: 'ok', ms: Date.now() - siteStartedAt, detail: deps.lateOutcome() || 'none' });
    } else {
        skip('site_exchange', deps.appCheckEnabled ? 'no-instance' : 'app-check-off');
    }

    doc.removeEventListener('securitypolicyviolation', onViolation);
    doc.removeEventListener('visibilitychange', onVisibility);
    win.removeEventListener('pagehide', onPageHide);

    return {
        userAgent: (win.navigator?.userAgent ?? '').slice(0, 300),
        language: (win.navigator?.language ?? '').slice(0, 20),
        cookieEnabled: Boolean(win.navigator?.cookieEnabled),
        appCheckEnabled: deps.appCheckEnabled,
        siteKeySet: Boolean(siteKey),
        steps,
        cspViolations,
        resources: recaptchaResources(win),
        recaptchaIframes: Array.from(doc.querySelectorAll('iframe'))
            .map((frame) => frame.getAttribute('src') ?? '')
            .filter((src) => src.includes('recaptcha'))
            .slice(0, 10)
            .map(stripQuery),
        visibility,
        totalMs: Date.now() - startedAt,
    };
}

function recaptchaResources(win: ProbeWindow): ResourceEntry[] {
    const entries = (win.performance?.getEntriesByType?.('resource') ?? []) as PerformanceResourceTiming[];
    return entries
        .filter((entry) => /recaptcha|gstatic/.test(entry.name))
        .slice(0, 20)
        .map((entry) => {
            const status = (entry as PerformanceResourceTiming & { responseStatus?: number }).responseStatus;
            return {
                url: stripQuery(entry.name),
                ms: Math.max(0, Math.round(entry.duration)),
                ...(entry.transferSize !== undefined ? { transferSize: Math.max(0, Math.round(entry.transferSize)) } : {}),
                ...(typeof status === 'number' ? { responseStatus: status } : {}),
            };
        });
}

/** Short random id shown on screen and sent in the report, to match a screenshot to its log line. */
export function newReportId(win: ProbeWindow): string {
    const bytes = new Uint8Array(4);
    win.crypto?.getRandomValues?.(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}
