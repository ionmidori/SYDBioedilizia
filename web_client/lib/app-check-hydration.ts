/**
 * Holds reCAPTCHA back until React has taken over the server HTML.
 *
 * App Check appends reCAPTCHA's invisible element to <body> as soon as
 * lib/firebase.ts loads, before hydration ends. When the HTML does not match
 * what React expects, React rebuilds the whole document and deletes that
 * element: reCAPTCHA then never answers, no token is ever issued and every chat
 * message is refused until the page is reloaded (and then again).
 *
 * It happened on every iPhone visit to a page with the footer (13 Dec 2026):
 * iOS Safari turned the VAT number into a phone link before React started. The
 * root layout now switches that off (`format-detection`); this covers any other
 * mismatch, e.g. a browser extension that edits the page.
 */
let markHydrated: () => void = () => {};
const hydrated = new Promise<void>((resolve) => {
    markHydrated = resolve;
});

/** Called by AppCheckProvider from an effect: effects run on the final document, rebuilt or not. */
export function markPageHydrated(): void {
    markHydrated();
}

type ProviderInternals = {
    initialize?: (app: unknown) => void;
    getToken?: (...args: unknown[]) => Promise<unknown>;
};

/**
 * Delay a provider's start, and the token requests that need it, in place.
 *
 * `initialize` and `getToken` are internal to the reCAPTCHA providers (left out
 * of the public typings), hence the cast; `__tests__/app-check-hydration.test.ts`
 * fails if an SDK update renames them.
 */
export function startAfterHydration<P extends object>(provider: P): P {
    const internal = provider as unknown as ProviderInternals;
    const { initialize, getToken } = internal;
    if (typeof initialize !== 'function' || typeof getToken !== 'function') return provider;

    internal.initialize = (app) => {
        void hydrated.then(() => initialize.call(provider, app));
    };
    // Registered after the one above, so the provider has started by then.
    internal.getToken = (...args) => hydrated.then(() => getToken.apply(provider, args));
    return provider;
}
