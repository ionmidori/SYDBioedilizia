/**
 * Step-by-step probe of reCAPTCHA Enterprise and the App Check exchange, for
 * `/diagnostica/app-check`.
 *
 * On iPhone Safari (11 Dec 2026) the site's token request never settled and
 * the backend log only said `client-timeout;pending`. Each cause has a different
 * fix, so the probe tells them apart:
 * - `network` / `script` fail: Safari does not load reCAPTCHA (another provider
 *   is needed). Firebase's script tag has no onerror: a failed load leaves the
 *   site's token request pending for ever, which is what the iPhone log shows;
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
    render: (container: HTMLElement, parameters: { sitekey: string; size: 'invisible' }) => number;
    execute: (widgetId: number, options: { action: string }) => Promise<string>;
}

/** `__sydCsp`: CSP violations buffered by the page's inline script from the first byte (page.tsx). */
export type ProbeWindow = Window & { grecaptcha?: { enterprise?: Enterprise }; __sydCsp?: CspViolation[] };

export interface ProbeDeps {
    win: ProbeWindow;
    doc: Document;
    siteKey: string | undefined;
    appCheckEnabled: boolean;
    /** The site's own App Check token request (`getToken(appCheck, true)`), or null without App Check. */
    getSiteToken: (() => Promise<{ token: string }>) | null;
    /** What became of the site's request after its wait ran out (`lateTokenOutcome`). */
    lateOutcome: () => string;
    /** Network check of the script URL (`fetch` no-cors): rejects when the browser blocks it. */
    fetchScript?: (url: string) => Promise<unknown>;
    stepTimeoutMs?: number;
    /** How long to wait for the site's request left running after its own timeout. */
    lateWaitMs?: number;
    /** Each step as it ends, for the page to show progress. */
    onStep?: (step: ProbeStep) => void;
}

export const PROBE_STEP_TIMEOUT_MS = 20_000;
/** The site abandons a token request this old (APP_CHECK_PENDING_MAX_AGE_MS): no point waiting longer. */
export const PROBE_LATE_WAIT_MS = 30_000;
const POLL_MS = 100;
const SCRIPT_PATH = 'recaptcha/enterprise.js';
/** The URL Firebase App Check loads (it renders its own invisible widget). */
export const RECAPTCHA_SCRIPT_URL = `https://www.google.com/${SCRIPT_PATH}?render=explicit`;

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

function loadScript(doc: Document): Promise<void> {
    return new Promise((resolve, reject) => {
        const script = doc.createElement('script');
        script.src = RECAPTCHA_SCRIPT_URL;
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

    // 0. Can the browser reach the script at all? A blocker or a network policy
    // rejects the fetch; Firebase's own tag has no onerror, so its failure is silent.
    const fetchScript = deps.fetchScript
        ?? ((url: string) => win.fetch(url, { mode: 'no-cors', cache: 'no-store' }));
    await step('network', () => fetchScript(RECAPTCHA_SCRIPT_URL), () => 'reachable');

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
                if (!win.grecaptcha?.enterprise && !present) await loadScript(doc);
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
        // Same as Firebase: the script is loaded with render=explicit, so the token
        // comes from an invisible widget of our own (execute by site key is refused).
        await step(
            'execute',
            () => {
                const container = doc.createElement('div');
                container.style.display = 'none';
                doc.body.appendChild(container);
                const widgetId = enterprise.render(container, { sitekey: siteKey, size: 'invisible' });
                return enterprise.execute(widgetId, { action: 'diagnostic' });
            },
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
        // What the site's request, left running past its own limit, became: wait
        // while it is still pending, up to the age at which the site abandons it.
        const lateWaitMs = deps.lateWaitMs ?? PROBE_LATE_WAIT_MS;
        while (deps.lateOutcome().startsWith('pending') && Date.now() - siteStartedAt < lateWaitMs) {
            await new Promise((resolve) => setTimeout(resolve, POLL_MS * 5));
        }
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
        cspViolations: mergeViolations(win.__sydCsp ?? [], cspViolations),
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

/** The page's early buffer first (it saw Firebase's own script load), then the probe's, without repeats. */
function mergeViolations(early: CspViolation[], own: CspViolation[]): CspViolation[] {
    const seen = new Set<string>();
    const merged: CspViolation[] = [];
    for (const raw of [...early, ...own]) {
        const v = {
            blockedURI: stripQuery(String(raw.blockedURI ?? '')),
            violatedDirective: String(raw.violatedDirective ?? '').slice(0, 100),
            effectiveDirective: String(raw.effectiveDirective ?? '').slice(0, 100),
        };
        const key = JSON.stringify(v);
        if (seen.has(key)) continue;
        seen.add(key);
        merged.push(v);
        if (merged.length >= 10) break;
    }
    return merged;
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
