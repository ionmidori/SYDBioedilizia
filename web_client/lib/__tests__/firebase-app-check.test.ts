/**
 * App Check wiring of lib/firebase.ts: reCAPTCHA Enterprise is the only
 * provider, and a build without its key says so instead of falling back to v3.
 */
type AppCheckSdk = Record<'initializeAppCheck' | 'ReCaptchaEnterpriseProvider', jest.Mock>;

const FLAG = 'NEXT_PUBLIC_ENABLE_APP_CHECK';
const ENTERPRISE_KEY = 'NEXT_PUBLIC_RECAPTCHA_ENTERPRISE_SITE_KEY';
const V3_KEY = 'NEXT_PUBLIC_RECAPTCHA_SITE_KEY';
const ORIGINAL_ENV = process.env;

/** Evaluate lib/firebase.ts from scratch (it initializes at import time). */
async function loadFirebase(env: Record<string, string>, provider?: () => object): Promise<AppCheckSdk> {
    jest.resetModules();
    process.env = { ...ORIGINAL_ENV };
    for (const name of [FLAG, ENTERPRISE_KEY, V3_KEY]) delete process.env[name];
    Object.assign(process.env, env);
    delete (window as { _firebaseAppCheckInitialized?: boolean })._firebaseAppCheckInitialized;

    const sdk = (await import('firebase/app-check')) as unknown as AppCheckSdk;
    sdk.initializeAppCheck.mockClear();
    sdk.ReCaptchaEnterpriseProvider.mockClear();
    if (provider) sdk.ReCaptchaEnterpriseProvider.mockImplementation(provider);
    await import('../firebase');
    return sdk;
}

describe('lib/firebase App Check', () => {
    let consoleError: jest.SpyInstance;

    beforeEach(() => {
        consoleError = jest.spyOn(console, 'error').mockImplementation(() => {});
    });

    afterEach(() => {
        consoleError.mockRestore();
        process.env = ORIGINAL_ENV;
    });

    it('uses reCAPTCHA Enterprise with its key', async () => {
        const sdk = await loadFirebase({ [FLAG]: 'true', [ENTERPRISE_KEY]: 'enterprise-key' });

        expect(sdk.ReCaptchaEnterpriseProvider).toHaveBeenCalledWith('enterprise-key');
        expect(sdk.initializeAppCheck).toHaveBeenCalledTimes(1);
        expect(consoleError).not.toHaveBeenCalled();
    });

    it('counts the token time limit from hydration, not from page load (slow phone)', async () => {
        const getToken = jest.fn(() => Promise.resolve({ token: 'abc' }));
        const sdk = await loadFirebase({ [FLAG]: 'true', [ENTERPRISE_KEY]: 'enterprise-key' }, () => ({ initialize: jest.fn(), getToken }));
        const { provider } = sdk.initializeAppCheck.mock.calls[0][1];
        const { markPageHydrated } = await import('../app-check-hydration');

        jest.useFakeTimers();
        try {
            const token = provider.getToken();
            await jest.advanceTimersByTimeAsync(20_000);
            expect(getToken).not.toHaveBeenCalled();
            markPageHydrated();

            await expect(token).resolves.toEqual({ token: 'abc' });
        } finally {
            jest.useRealTimers();
        }
    });

    it('does not fall back to the old v3 key: it reports the missing Enterprise key', async () => {
        const sdk = await loadFirebase({ [FLAG]: 'true', [V3_KEY]: 'v3-key' });

        expect(sdk.initializeAppCheck).not.toHaveBeenCalled();
        expect(consoleError).toHaveBeenCalledWith(expect.stringContaining(ENTERPRISE_KEY));
    });

    it('stays off without the flag (Vercel Preview)', async () => {
        const sdk = await loadFirebase({ [ENTERPRISE_KEY]: 'enterprise-key' });

        expect(sdk.initializeAppCheck).not.toHaveBeenCalled();
        expect(consoleError).not.toHaveBeenCalled();
    });
});
