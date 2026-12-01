import path from 'path';
import { APP_CHECK_PENDING_MAX_AGE_MS, APP_CHECK_TOKEN_TIMEOUT_MS, withTokenTimeout } from '../app-check-timeout';

type Token = { token: string };

function fakeProvider(getToken: () => Promise<Token>) {
    return { getToken: jest.fn(getToken) };
}

describe('withTokenTimeout', () => {
    afterEach(() => {
        jest.useRealTimers();
    });

    it('rejects when reCAPTCHA never answers, so the login is not held forever', async () => {
        jest.useFakeTimers();
        const provider = withTokenTimeout(fakeProvider(() => new Promise<Token>(() => {})));

        const result = provider.getToken();
        jest.advanceTimersByTime(APP_CHECK_TOKEN_TIMEOUT_MS);

        await expect(result).rejects.toThrow(`timed out after ${APP_CHECK_TOKEN_TIMEOUT_MS} ms`);
    });

    it('passes a token through and clears the timer', async () => {
        jest.useFakeTimers();
        const provider = withTokenTimeout(fakeProvider(() => Promise.resolve({ token: 'abc' })));

        await expect(provider.getToken()).resolves.toEqual({ token: 'abc' });
        expect(jest.getTimerCount()).toBe(0);
    });

    it('passes the provider error through unchanged', async () => {
        const error = Object.assign(new Error('recaptcha'), { code: 'appCheck/recaptcha-error' });
        const provider = withTokenTimeout(fakeProvider(() => Promise.reject(error)));

        await expect(provider.getToken()).rejects.toBe(error);
    });

    it('keeps the provider as `this` and forwards the arguments', async () => {
        const provider = {
            siteKey: 'key',
            getToken: jest.fn(function (this: { siteKey: string }, limitedUse?: boolean) {
                return Promise.resolve({ token: `${this.siteKey}:${limitedUse}` });
            }),
        };

        withTokenTimeout(provider);

        await expect(provider.getToken(true)).resolves.toEqual({ token: 'key:true' });
    });

    it('hands a token that arrives after the timeout to the next call (slow iPhone)', async () => {
        jest.useFakeTimers();
        let answer: (token: Token) => void = () => {};
        const provider = withTokenTimeout(
            fakeProvider(() => new Promise<Token>((resolve) => { answer = resolve; }))
        );

        const first = provider.getToken();
        jest.advanceTimersByTime(APP_CHECK_TOKEN_TIMEOUT_MS);
        await expect(first).rejects.toThrow('timed out');

        // reCAPTCHA answers late: nobody is waiting, the token must not be lost.
        answer({ token: 'late' });
        await Promise.resolve();

        await expect(provider.getToken()).resolves.toEqual({ token: 'late' });
    });

    it('lets a call made while reCAPTCHA is still running wait for that same request', async () => {
        jest.useFakeTimers();
        let answer: (token: Token) => void = () => {};
        const inner = jest.fn(() => new Promise<Token>((resolve) => { answer = resolve; }));
        const provider = withTokenTimeout({ getToken: inner });

        const first = provider.getToken();
        jest.advanceTimersByTime(APP_CHECK_TOKEN_TIMEOUT_MS);
        await expect(first).rejects.toThrow('timed out');

        const second = provider.getToken();
        answer({ token: 'same' });

        await expect(second).resolves.toEqual({ token: 'same' });
        expect(inner).toHaveBeenCalledTimes(1);
    });

    it('gives up on a request that never answers, so a later call asks reCAPTCHA again', async () => {
        jest.useFakeTimers();
        const inner = jest
            .fn()
            .mockImplementationOnce(() => new Promise(() => {})) // stalled (iOS put the page to sleep)
            .mockImplementationOnce(() => Promise.resolve({ token: 'fresh' }));
        const provider = withTokenTimeout({ getToken: inner });

        const first = provider.getToken();
        jest.advanceTimersByTime(APP_CHECK_TOKEN_TIMEOUT_MS);
        await expect(first).rejects.toThrow('timed out');

        jest.advanceTimersByTime(APP_CHECK_PENDING_MAX_AGE_MS);
        await expect(provider.getToken()).resolves.toEqual({ token: 'fresh' });
        expect(inner).toHaveBeenCalledTimes(2);
    });

    it('asks again once the late token is handed out', async () => {
        const inner = jest.fn(() => Promise.resolve({ token: 't' }));
        const provider = withTokenTimeout({ getToken: inner });

        await provider.getToken();
        await provider.getToken();

        expect(inner).toHaveBeenCalledTimes(2);
    });

    it('does not reuse a late token that has already expired', async () => {
        jest.useFakeTimers();
        let answer: (token: Token & { expireTimeMillis: number }) => void = () => {};
        const inner = jest
            .fn()
            .mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }))
            .mockImplementationOnce(() => Promise.resolve({ token: 'fresh' }));
        const provider = withTokenTimeout({ getToken: inner });

        const first = provider.getToken();
        jest.advanceTimersByTime(APP_CHECK_TOKEN_TIMEOUT_MS);
        await expect(first).rejects.toThrow('timed out');
        answer({ token: 'stale', expireTimeMillis: Date.now() - 1 });
        await Promise.resolve();

        await expect(provider.getToken()).resolves.toEqual({ token: 'fresh' });
        expect(inner).toHaveBeenCalledTimes(2);
    });

    it('does not keep a failure: the next call asks reCAPTCHA again', async () => {
        const error = new Error('recaptcha');
        const inner = jest
            .fn()
            .mockImplementationOnce(() => Promise.reject(error))
            .mockImplementationOnce(() => Promise.resolve({ token: 'ok' }));
        const provider = withTokenTimeout({ getToken: inner });

        await expect(provider.getToken()).rejects.toBe(error);
        await expect(provider.getToken()).resolves.toEqual({ token: 'ok' });
    });

    it('does not hand a normal token to a limited-use request', async () => {
        jest.useFakeTimers();
        let answer: (token: Token) => void = () => {};
        const inner = jest
            .fn()
            .mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }))
            .mockImplementationOnce(() => Promise.resolve({ token: 'limited' }));
        const provider = withTokenTimeout({ getToken: inner });

        const first = provider.getToken();
        jest.advanceTimersByTime(APP_CHECK_TOKEN_TIMEOUT_MS);
        await expect(first).rejects.toThrow('timed out');
        answer({ token: 'normal' });
        await Promise.resolve();

        await expect(provider.getToken(true)).resolves.toEqual({ token: 'limited' });
    });

    it('leaves a provider without getToken untouched', () => {
        const provider = { initialize: jest.fn() };
        expect(withTokenTimeout(provider)).toEqual({ initialize: provider.initialize });
    });
});

describe('real App Check SDK', () => {
    // jest.setup.js mocks firebase/app-check; load the CommonJS build directly
    // (the package exports map hides dist/, but exposes package.json).
    const sdkPath = path.join(
        path.dirname(require.resolve('@firebase/app-check/package.json')),
        'dist',
        'index.cjs.js'
    );
    const sdk = jest.requireActual(sdkPath) as {
        ReCaptchaV3Provider: new (key: string) => object;
        ReCaptchaEnterpriseProvider: new (key: string) => object;
    };

    it.each([
        ['ReCaptchaV3Provider', sdk.ReCaptchaV3Provider],
        ['ReCaptchaEnterpriseProvider', sdk.ReCaptchaEnterpriseProvider],
    ])('%s still has the internal getToken the timeout wraps', (_name, Provider) => {
        const provider = new Provider('site-key') as { getToken?: unknown };
        const original = provider.getToken;
        expect(typeof original).toBe('function');

        withTokenTimeout(provider);
        expect(provider.getToken).not.toBe(original);
    });
});
