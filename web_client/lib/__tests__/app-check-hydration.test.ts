import path from 'path';

/** A fresh module each time: the page hydrates once per load. */
async function load() {
    jest.resetModules();
    return import('../app-check-hydration');
}

function fakeProvider() {
    return {
        initialize: jest.fn(),
        getToken: jest.fn((limitedUse?: boolean) => Promise.resolve({ token: `t:${limitedUse}` })),
    };
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

describe('startAfterHydration', () => {
    it('does not touch the page before React has hydrated it', async () => {
        const { startAfterHydration, markPageHydrated } = await load();
        const { initialize, getToken } = fakeProvider();
        const provider = startAfterHydration({ initialize, getToken });

        provider.initialize('app');
        const token = provider.getToken(true);
        await settle();
        expect(initialize).not.toHaveBeenCalled();
        expect(getToken).not.toHaveBeenCalled();

        markPageHydrated();
        await expect(token).resolves.toEqual({ token: 't:true' });
        expect(initialize).toHaveBeenCalledWith('app');
        // The SDK's getToken fails on a provider that has not started.
        expect(initialize.mock.invocationCallOrder[0]).toBeLessThan(getToken.mock.invocationCallOrder[0]);
    });

    it('keeps the provider as `this`', async () => {
        const { startAfterHydration, markPageHydrated } = await load();
        const provider = {
            key: 'k',
            initialize: jest.fn(),
            getToken: jest.fn(function (this: { key: string }) {
                return Promise.resolve(this.key);
            }),
        };
        startAfterHydration(provider);
        markPageHydrated();

        await expect(provider.getToken()).resolves.toBe('k');
    });

    it('wraps methods the installed SDK really has', async () => {
        const { startAfterHydration } = await load();
        const sdkPath = path.join(path.dirname(require.resolve('@firebase/app-check/package.json')), 'dist', 'index.cjs.js');
        const { ReCaptchaEnterpriseProvider } = jest.requireActual(sdkPath);
        const real = new ReCaptchaEnterpriseProvider('key');
        const before = { initialize: real.initialize, getToken: real.getToken };

        startAfterHydration(real);

        expect(real.initialize).not.toBe(before.initialize);
        expect(real.getToken).not.toBe(before.getToken);
    });
});
