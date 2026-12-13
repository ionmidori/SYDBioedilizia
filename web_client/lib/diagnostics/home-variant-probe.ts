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
 * The resource buffer is enlarged: the home can fill the default 250 entries.
 * Static text, no data (the fallback CSP of static pages allows inline scripts).
 */
export const EARLY_PROBE_SCRIPT = `(function(){try{performance.setResourceTimingBufferSize(1000)}catch(e){}var p=window.__sydProbe={gap:0,errors:[]};var last=performance.now();setInterval(function(){var n=performance.now();if(n-last>p.gap)p.gap=n-last;last=n},50);function add(t){if(p.errors.length<5)p.errors.push(String(t).slice(0,150))}window.addEventListener('error',function(e){add(e.message||'error')});window.addEventListener('unhandledrejection',function(e){add('rejection: '+((e.reason&&(e.reason.code||e.reason.message))||e.reason))});document.addEventListener('securitypolicyviolation',function(e){add('csp: '+e.violatedDirective+' '+String(e.blockedURI||'').split('?')[0])})})();`;

const POLL_MS = 250;
/** The call that turns a reCAPTCHA answer into an App Check token. */
const EXCHANGE_PATH = 'exchangeRecaptchaEnterpriseToken';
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

/**
 * Every state of the request, in order. The SDK replaces a request older than
 * 30 s with a new one whose age starts again: without the trail the report
 * would describe only the last one.
 */
function createTrail(): { note: (late: string) => void; text: () => string } {
    const states: string[] = [];
    const age = (state: string) => Number(/^pending@([\d.]+)s$/.exec(state)?.[1] ?? NaN);
    return {
        note(late) {
            const last = states.at(-1);
            if (!late || late === last) return;
            // Same request, only older: keep its latest age.
            if (last !== undefined && age(late) >= age(last)) states[states.length - 1] = late;
            else states.push(late);
        },
        text: () => states.join(' > '),
    };
}

async function waitForToken(deps: VariantProbeDeps): Promise<TokenOutcome> {
    const deadline = Date.now() + deps.waitMs;
    const trail = createTrail();
    const expired = pause(deps.waitMs).then((): TokenOutcome => {
        trail.note(deps.lateOutcome());
        return { outcome: 'timeout', detail: trail.text() };
    });

    const follow = async (): Promise<TokenOutcome> => {
        while (Date.now() < deadline) {
            try {
                const { token } = await deps.getSiteToken();
                return token ? { outcome: 'ok', detail: `len=${token.length}` } : { outcome: 'error', detail: 'empty-token' };
            } catch (error) {
                const code = codeOf(error);
                if (code !== 'client-timeout') return { outcome: 'error', detail: [trail.text(), code].filter(Boolean).join(' > ') };
            }
            // The site gave up after 5 s but reCAPTCHA is still running: follow it.
            while (Date.now() < deadline) {
                const late = deps.lateOutcome();
                trail.note(late);
                if (late.startsWith('late-ok')) return { outcome: 'ok', detail: trail.text() };
                if (late.startsWith('late-')) return { outcome: 'error', detail: trail.text() };
                // Empty: another caller took the token, or a new request replaced this one. Ask again.
                if (!late) break;
                await pause(POLL_MS);
            }
            await pause(POLL_MS);
        }
        return expired;
    };
    return Promise.race([follow(), expired]);
}

type Measured = Omit<HomeVariantReport, 'kind' | 'runId' | 'variant' | 'attempt' | 'userAgent'>;

export async function runVariantProbe(deps: VariantProbeDeps): Promise<Measured> {
    const { win } = deps;
    const startedMs = Math.round(win.performance.now());
    const result = await waitForToken(deps);
    const settledMs = Math.round(win.performance.now());
    await pause(POLL_MS); // the exchange's own entry is listed just after the answer
    const entries = (win.performance.getEntriesByType?.('resource') ?? []) as PerformanceResourceTiming[];
    const exchanged = entries.some((entry) => entry.name.includes(EXCHANGE_PATH));
    const cached = result.outcome === 'ok' && !exchanged;
    return {
        outcome: cached ? 'cached' : result.outcome,
        detail: result.detail.slice(0, 160),
        startedMs,
        settledMs,
        longestGapMs: Math.round(win.__sydProbe?.gap ?? 0),
        resourceCount: entries.length,
        // When each reCAPTCHA file was asked for and how long it took.
        recaptcha: entries
            .filter((entry) => /recaptcha\//.test(entry.name))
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

/** The line for a page the browser kept reloading: there is no measure, but the log must say so. */
export function reloadedReport(win: VariantWindow): Measured {
    const now = Math.round(win.performance.now());
    return {
        outcome: 'reloaded',
        detail: '',
        startedMs: now,
        settledMs: now,
        longestGapMs: 0,
        resourceCount: 0,
        recaptcha: [],
        errors: [],
        visibility: win.document.visibilityState,
    };
}

/**
 * Empties the App Check token store: the next page must ask reCAPTCHA, not
 * reuse a token (the SDK keeps it for an hour). A request still running can
 * write one back: such a page is recognised by its `cached` outcome.
 * False when it could not.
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
