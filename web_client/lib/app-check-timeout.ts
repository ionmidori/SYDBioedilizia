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

/** One request to the real provider, shared by every call that waits for it. */
interface ProviderRequest {
    limitedUse: boolean;
    promise: Promise<unknown>;
    startedAt: number;
    /** The token, once the provider answered (kept until a call takes it). */
    token?: unknown;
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
        const request: ProviderRequest = {
            limitedUse: Boolean(args[0]),
            promise: getToken.apply(provider, args),
            startedAt: Date.now(),
        };
        request.promise.then(
            (token) => { request.token = token; },
            // A failure is never kept: the next call asks reCAPTCHA again
            // (the SDK's own throttle decides whether it may).
            () => { if (current === request) current = null; }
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
                reject(new Error(`App Check token timed out after ${timeoutMs} ms`));
            }, timeoutMs);
            request.promise.then(
                (token) => {
                    clearTimeout(timer);
                    if (timedOut) return; // nobody here any more: keep it for the next call
                    // Handed out: the next call asks for a fresh one.
                    if (current === request) current = null;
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
