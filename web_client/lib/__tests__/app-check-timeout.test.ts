import path from 'path';
import {
    APP_CHECK_PENDING_MAX_AGE_MS,
    APP_CHECK_TOKEN_TIMEOUT_MS,
    withTokenTimeout,
} from '../app-check-timeout';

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

describe('lateTokenOutcome (what the backend log learns after a timeout)', () => {
    // The outcome is module state: every test loads a fresh copy of the module.
    let mod: typeof import('../app-check-timeout');

    beforeEach(() => {
        jest.useFakeTimers();
        jest.isolateModules(() => {
            mod = jest.requireActual('../app-check-timeout');
        });
    });

    afterEach(() => {
        jest.useRealTimers();
    });

    function deferredProvider() {
        const answers: Array<(token: Token) => void> = [];
        const failures: Array<(error: unknown) => void> = [];
        const provider = mod.withTokenTimeout(
            fakeProvider(() => new Promise<Token>((resolve, reject) => {
                answers.push(resolve);
                failures.push(reject);
            }))
        );
        return {
            provider,
            answer: (t: Token, i = 0) => answers[i](t),
            fail: (e: unknown, i = 0) => failures[i](e),
        };
    }

    async function timeOut(provider: { getToken: () => Promise<unknown> }) {
        const call = provider.getToken();
        jest.advanceTimersByTime(mod.APP_CHECK_TOKEN_TIMEOUT_MS);
        await expect(call).rejects.toThrow('timed out');
    }

    async function flush() {
        await Promise.resolve();
        await Promise.resolve();
    }

    it('is empty before any timeout', () => {
        expect(mod.lateTokenOutcome()).toBe('');
    });

    it('names the timeout, instead of a bare "Error"', async () => {
        const { provider } = deferredProvider();
        const call = provider.getToken();
        jest.advanceTimersByTime(mod.APP_CHECK_TOKEN_TIMEOUT_MS);
        await expect(call).rejects.toMatchObject({ code: 'client-timeout', name: 'AppCheckTimeoutError' });
    });

    it('says reCAPTCHA is still running', async () => {
        const { provider } = deferredProvider();
        await timeOut(provider);
        jest.advanceTimersByTime(2_000);

        expect(mod.lateTokenOutcome()).toBe('pending@7.0s');
    });

    it('says how a request that failed after the limit ended (a refused score)', async () => {
        const { provider, fail } = deferredProvider();
        await timeOut(provider);
        jest.advanceTimersByTime(3_000);

        fail(Object.assign(new Error('403'), { code: 'appCheck/fetch-status-error' }));
        await flush();

        expect(mod.lateTokenOutcome()).toBe('late-appCheck/fetch-status-error@8.0s');
    });

    it('reports a late token, then forgets it once the token is handed out', async () => {
        const { provider, answer } = deferredProvider();
        await timeOut(provider);
        jest.advanceTimersByTime(1_500);

        answer({ token: 'late' });
        await flush();
        expect(mod.lateTokenOutcome()).toBe('late-ok@6.5s');

        await expect(provider.getToken()).resolves.toEqual({ token: 'late' });
        expect(mod.lateTokenOutcome()).toBe('');
    });

    it('drops an abandoned pending request once a new one starts', async () => {
        const { provider, fail } = deferredProvider();
        await timeOut(provider);
        jest.advanceTimersByTime(mod.APP_CHECK_PENDING_MAX_AGE_MS);

        const second = provider.getToken(); // starts a new request
        fail(Object.assign(new Error('down'), { code: 'appCheck/recaptcha-error' }), 1);
        await expect(second).rejects.toMatchObject({ code: 'appCheck/recaptcha-error' });

        expect(mod.lateTokenOutcome()).toBe('');
    });

    it('drops an outcome older than the max age', async () => {
        const { provider, fail } = deferredProvider();
        await timeOut(provider);
        fail(Object.assign(new Error('403'), { code: 'appCheck/fetch-status-error' }));
        await flush();
        expect(mod.lateTokenOutcome()).not.toBe('');

        jest.advanceTimersByTime(mod.LATE_OUTCOME_MAX_AGE_MS + 1);
        expect(mod.lateTokenOutcome()).toBe('');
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
        ReCaptchaEnterpriseProvider: new (key: string) => object;
    };

    it('ReCaptchaEnterpriseProvider still has the internal getToken the timeout wraps', () => {
        const provider = new sdk.ReCaptchaEnterpriseProvider('site-key') as { getToken?: unknown };
        const original = provider.getToken;
        expect(typeof original).toBe('function');

        withTokenTimeout(provider);
        expect(provider.getToken).not.toBe(original);
    });
});
