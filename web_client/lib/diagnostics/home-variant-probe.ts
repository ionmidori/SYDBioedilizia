/**
 * Measures one page of the automatic home test (home-variants.ts). It only
 * watches the site's own App Check request: no widget of its own, which could
 * change the outcome. Pure of React and Firebase, so it is unit-testable.
 */
import { stripQuery, type HomeVariantReport } from '@/lib/diagnostics/app-check-report';

/** Filled by the page's inline script from the first byte (EARLY_PROBE_SCRIPT). */
interface EarlyProbe {
    /** Longest time the main thread did not run a 50 ms timer, ms. */
    gap: number;
    errors: string[];
}

export type VariantWindow = Window & { __sydProbe?: EarlyProbe };

/**
 * Runs before any bundle: the token request starts within the first second.
 * Static text, no data (the fallback CSP of static pages allows inline scripts).
 */
export const EARLY_PROBE_SCRIPT = `(function(){var p=window.__sydProbe={gap:0,errors:[]};var last=performance.now();setInterval(function(){var n=performance.now();if(n-last>p.gap)p.gap=n-last;last=n},50);function add(t){if(p.errors.length<5)p.errors.push(String(t).slice(0,150))}window.addEventListener('error',function(e){add(e.message||'error')});window.addEventListener('unhandledrejection',function(e){add('rejection: '+((e.reason&&(e.reason.code||e.reason.message))||e.reason))});document.addEventListener('securitypolicyviolation',function(e){add('csp: '+e.violatedDirective+' '+String(e.blockedURI||'').split('?')[0])})})();`;

const POLL_MS = 250;
const DB_NAME = 'firebase-app-check-database';
const STORE_NAME = 'firebase-app-check-store';

interface TokenOutcome {
    outcome: HomeVariantReport['outcome'];
    detail: string;
}

export interface VariantProbeDeps {
    win: VariantWindow;
    /** `getToken(appCheck, false)`: joins the request the page already started. */
    getSiteToken: () => Promise<{ token: string }>;
    /** What became of the request after the site stopped waiting (`lateTokenOutcome`). */
    lateOutcome: () => string;
    waitMs: number;
}

const pause = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

function codeOf(error: unknown): string {
    const code = (error as { code?: unknown } | null)?.code;
    if (typeof code === 'string') return code.slice(0, 100);
    return ((error as Error | null)?.message ?? String(error)).slice(0, 100);
}

async function waitForToken(deps: VariantProbeDeps): Promise<TokenOutcome> {
    const deadline = Date.now() + deps.waitMs;
    const expired = pause(deps.waitMs).then((): TokenOutcome => ({ outcome: 'timeout', detail: deps.lateOutcome() }));
    const asked = deps.getSiteToken().then(
        (result): TokenOutcome => (result.token
            ? { outcome: 'ok', detail: `len=${result.token.length}` }
            : { outcome: 'error', detail: 'empty-token' }),
        async (error: unknown): Promise<TokenOutcome> => {
            const code = codeOf(error);
            if (code !== 'client-timeout') return { outcome: 'error', detail: code };
            // The site gave up after 5 s but reCAPTCHA is still running: follow it.
            while (Date.now() < deadline) {
                const late = deps.lateOutcome();
                if (late.startsWith('late-ok')) return { outcome: 'ok', detail: late };
                if (late.startsWith('late-')) return { outcome: 'error', detail: late };
                await pause(POLL_MS);
            }
            return { outcome: 'timeout', detail: deps.lateOutcome() };
        },
    );
    return Promise.race([asked, expired]);
}

export async function runVariantProbe(
    deps: VariantProbeDeps,
): Promise<Omit<HomeVariantReport, 'kind' | 'runId' | 'variant' | 'attempt' | 'cleared' | 'userAgent'>> {
    const { win } = deps;
    const startedMs = Math.round(win.performance.now());
    const { outcome, detail } = await waitForToken(deps);
    const entries = (win.performance.getEntriesByType?.('resource') ?? []) as PerformanceResourceTiming[];
    return {
        outcome,
        detail: detail.slice(0, 120),
        startedMs,
        settledMs: Math.round(win.performance.now()),
        longestGapMs: Math.round(win.__sydProbe?.gap ?? 0),
        resourceCount: entries.length,
        // When each reCAPTCHA file was asked for and how long it took.
        recaptcha: entries
            .filter((entry) => /recaptcha/.test(entry.name))
            .slice(0, 8)
            .map((entry) => ({
                url: stripQuery(entry.name),
                atMs: Math.max(0, Math.round(entry.startTime)),
                ms: Math.max(0, Math.round(entry.duration)),
            })),
        errors: (win.__sydProbe?.errors ?? []).slice(0, 5).map((text) => text.slice(0, 150)),
        visibility: win.document.visibilityState,
    };
}

/**
 * Empties the App Check token store: the next page must ask reCAPTCHA, not
 * reuse a token (the SDK keeps it for an hour). False when it could not.
 */
export function clearStoredToken(idb: IDBFactory | undefined): Promise<boolean> {
    if (!idb) return Promise.resolve(false);
    const work = new Promise<boolean>((resolve) => {
        const open = idb.open(DB_NAME);
        open.onerror = () => resolve(false);
        // Never created on this device: nothing stored. Abort, or an empty
        // database would be left without the store the SDK expects.
        open.onupgradeneeded = () => {
            open.transaction?.abort();
            resolve(true);
        };
        open.onsuccess = () => {
            const db = open.result;
            try {
                const tx = db.transaction(STORE_NAME, 'readwrite');
                tx.objectStore(STORE_NAME).clear();
                tx.oncomplete = () => { db.close(); resolve(true); };
                tx.onabort = () => { db.close(); resolve(false); };
            } catch {
                db.close();
                resolve(false);
            }
        };
    }).catch(() => false);
    return Promise.race([work, pause(3000).then(() => false)]);
}
