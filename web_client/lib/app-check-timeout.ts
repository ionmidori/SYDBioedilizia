/**
 * Upper bound on the App Check token request.
 *
 * reCAPTCHA has no timeout: when its script never loads or never answers
 * (Safari content blockers, VPN, weak network), App Check's getToken() never
 * settles and every caller waits with it. Firebase Auth is one of them:
 * signInWithRedirect awaits the App Check token before leaving for Google, so
 * on iPhone the Google button spun with no end and Google never opened.
 * Firebase Auth does not enforce App Check, so the login can go on without one.
 *
 * Past the limit the provider rejects: App Check hands callers its dummy token
 * with the error (it never throws), the login leaves for Google, and backend
 * calls get a readable "missing token" refusal instead of hanging.
 *
 * The limit bounds the WAIT, not the request: reCAPTCHA keeps running, and a
 * token that arrives late (a cold iPhone can need more than 5 s for the script,
 * the attestation and the exchange) is handed to the next call instead of being
 * thrown away. Before, every call started reCAPTCHA again and timed out again,
 * so a slow device never got a token at all.
 */
export const APP_CHECK_TOKEN_TIMEOUT_MS = 5000;

/**
 * A request still running after this long is abandoned: the next call starts a
 * new one. Without it a request that never settles (iOS suspends the page in
 * the middle of the exchange) would hold every later call until a reload.
 */
export const APP_CHECK_PENDING_MAX_AGE_MS = 30_000;

/** A late token is reused only while it has at least this much life left. */
const MIN_REMAINING_VALIDITY_MS = 60_000;

type TokenFn = (...args: unknown[]) => Promise<unknown>;

/**
 * The error of a wait that ran out. Its `code` is what `X-AppCheck-Error`
 * carries: a plain Error showed up in the backend log as just "Error".
 */
export class AppCheckTimeoutError extends Error {
    readonly code = 'client-timeout';

    constructor(timeoutMs: number) {
        super(`App Check token timed out after ${timeoutMs} ms`);
        this.name = 'AppCheckTimeoutError';
    }
}

/** One request to the real provider, shared by every call that waits for it. */
interface ProviderRequest {
    limitedUse: boolean;
    promise: Promise<unknown>;
    startedAt: number;
    /** The token, once the provider answered (kept until a call takes it). */
    token?: unknown;
    /** How it ended ("ok" or the error code) and when, once it settled. */
    outcome?: string;
    settledAt?: number;
}

/** How long the outcome of a request that ended after the limit is still reported. */
export const LATE_OUTCOME_MAX_AGE_MS = 5 * 60_000;

/**
 * The last request a caller stopped waiting for. Cleared once a token is handed
 * out, and when a new request replaces it while it is still pending.
 */
let lastTimedOut: ProviderRequest | null = null;

function errorCode(error: unknown): string {
    const code = (error as { code?: unknown } | null)?.code;
    if (typeof code === 'string') return code;
    return (error as Error | null)?.name ?? 'unknown';
}

function seconds(ms: number): string {
    return `${(ms / 1000).toFixed(1)}s`;
}

/**
 * What became of the token request whose wait ran out, for `X-AppCheck-Error`
 * (the backend logs it as `client_error`): `pending@12.3s` (reCAPTCHA still
 * running, e.g. the script never loaded), `late-ok@7.1s` (a token came after
 * the limit), `late-<code>@6.0s` (it failed after the limit; with
 * `appCheck/fetch-status-error` the exchange refused it, e.g. a score under
 * the threshold). Empty when no wait ran out since the last token handed out,
 * and once the outcome is older than `LATE_OUTCOME_MAX_AGE_MS` (a token the SDK
 * then serves from its cache never comes through here to clear it).
 */
export function lateTokenOutcome(): string {
    const request = lastTimedOut;
    if (!request) return '';
    if (request.outcome === undefined) return `pending@${seconds(Date.now() - request.startedAt)}`;
    const settledAt = request.settledAt ?? Date.now();
    if (Date.now() - settledAt > LATE_OUTCOME_MAX_AGE_MS) return '';
    return `late-${request.outcome}@${seconds(settledAt - request.startedAt)}`;
}

/** Still worth joining: running for less than the max age, or a token with life left. */
function stillValid(request: ProviderRequest): boolean {
    if (request.token === undefined) return Date.now() - request.startedAt < APP_CHECK_PENDING_MAX_AGE_MS;
    const expires = (request.token as { expireTimeMillis?: unknown } | null)?.expireTimeMillis;
    return typeof expires !== 'number' || expires - Date.now() > MIN_REMAINING_VALIDITY_MS;
}

/**
 * Wrap the provider's token request with a timeout, in place.
 *
 * `getToken` is internal to the reCAPTCHA providers (left out of the public
 * typings), hence the cast; `__tests__/app-check-timeout.test.ts` fails if an
 * SDK update renames it.
 */
export function withTokenTimeout<P extends object>(
    provider: P,
    timeoutMs: number = APP_CHECK_TOKEN_TIMEOUT_MS
): P {
    const internal = provider as unknown as { getToken?: TokenFn };
    const getToken = internal.getToken;
    if (typeof getToken !== 'function') return provider;

    let current: ProviderRequest | null = null;

    const start = (args: unknown[]): ProviderRequest => {
        // An abandoned request still pending says nothing about the new one; one
        // that ended (e.g. refused) still explains what follows (the SDK's throttle).
        if (lastTimedOut && lastTimedOut.outcome === undefined) lastTimedOut = null;
        const request: ProviderRequest = {
            limitedUse: Boolean(args[0]),
            promise: getToken.apply(provider, args),
            startedAt: Date.now(),
        };
        request.promise.then(
            (token) => {
                request.token = token;
                request.outcome = 'ok';
                request.settledAt = Date.now();
            },
            // A failure is never kept: the next call asks reCAPTCHA again
            // (the SDK's own throttle decides whether it may).
            (error: unknown) => {
                request.outcome = errorCode(error).slice(0, 40);
                request.settledAt = Date.now();
                if (current === request) current = null;
            }
        );
        return request;
    };

    internal.getToken = (...args: unknown[]) => {
        const reusable = current
            && current.limitedUse === Boolean(args[0])
            && stillValid(current);
        const request = reusable && current ? current : start(args);
        current = request;

        return new Promise((resolve, reject) => {
            let timedOut = false;
            const timer = setTimeout(() => {
                timedOut = true;
                lastTimedOut = request;
                reject(new AppCheckTimeoutError(timeoutMs));
            }, timeoutMs);
            request.promise.then(
                (token) => {
                    clearTimeout(timer);
                    if (timedOut) return; // nobody here any more: keep it for the next call
                    // Handed out: the next call asks for a fresh one.
                    if (current === request) current = null;
                    lastTimedOut = null;
                    resolve(token);
                },
                (error: unknown) => {
                    clearTimeout(timer);
                    reject(error);
                }
            );
        });
    };
    return provider;
}
