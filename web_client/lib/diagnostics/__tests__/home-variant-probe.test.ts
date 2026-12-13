import { homeVariantReportSchema } from '../app-check-report';
import { clearStoredToken, reloadedReport, runVariantProbe, type VariantProbeDeps, type VariantWindow } from '../home-variant-probe';

const TOKEN = 'secret-app-check-token';
const timeoutError = () => Object.assign(new Error('timed out'), { code: 'client-timeout' });

const EXCHANGE = { name: 'https://content-firebaseappcheck.googleapis.com/v1/projects/p/apps/a:exchangeRecaptchaEnterpriseToken?key=k', startTime: 900, duration: 200 };

function deps(overrides: Partial<VariantProbeDeps> = {}, exchange: object[] = [EXCHANGE]): VariantProbeDeps {
    const win = {
        performance: {
            now: () => Date.now() % 100_000,
            getEntriesByType: () => [
                { name: 'https://www.google.com/recaptcha/enterprise/anchor?k=site-key', startTime: 700.4, duration: 90.2 },
                { name: 'https://example.test/photo.webp', startTime: 1, duration: 2 },
                ...exchange,
            ],
        },
        document: { visibilityState: 'visible' },
        __sydProbe: { gap: 120.6, errors: ['boom'] },
    } as unknown as VariantWindow;
    return {
        win,
        getSiteToken: () => Promise.resolve({ token: TOKEN }),
        lateOutcome: () => '',
        waitMs: 15_000,
        ...overrides,
    };
}

describe('runVariantProbe', () => {
    afterEach(() => jest.useRealTimers());

    it('reports a token by its length only, with a report the route accepts', async () => {
        const report = await runVariantProbe(deps());

        expect(report).toMatchObject({ outcome: 'ok', detail: `len=${TOKEN.length}`, longestGapMs: 121, errors: ['boom'] });
        expect(report.recaptcha).toEqual([{ url: 'https://www.google.com/recaptcha/enterprise/anchor', atMs: 700, ms: 90 }]);
        expect(report.resourceCount).toBe(3);
        expect(JSON.stringify(report)).not.toMatch(/secret|site-key/);
        expect(homeVariantReportSchema.safeParse({
            kind: 'home_variant', runId: 'ab12cd34', variant: 'light', attempt: 1, userAgent: 'x', ...report,
        }).success).toBe(true);
    });

    it.each([
        ['late-ok@7.1s', 'ok'],
        ['late-appCheck/recaptcha-error@31.0s', 'error'],
    ])('follows the request after the site gave up: %s', async (late, outcome) => {
        jest.useFakeTimers();
        let state = 'pending@5.0s';
        const done = runVariantProbe(deps({ getSiteToken: () => Promise.reject(timeoutError()), lateOutcome: () => state }));
        await jest.advanceTimersByTimeAsync(2_000);
        state = late;
        await jest.advanceTimersByTimeAsync(1_000);

        expect(await done).toMatchObject({ outcome, detail: `pending@5.0s > ${late}` });
    });

    it.each([
        ['still running after the site gave up', () => Promise.reject(timeoutError())],
        ['never settling at all', () => new Promise<never>(() => {})],
    ])('is a timeout when the request is %s', async (_name, getSiteToken) => {
        jest.useFakeTimers();
        const done = runVariantProbe(deps({ getSiteToken, lateOutcome: () => 'pending@15.0s' }));
        await jest.advanceTimersByTimeAsync(16_000);

        expect(await done).toMatchObject({ outcome: 'timeout', detail: 'pending@15.0s' });
    });

    it('asks again when another caller took the late token', async () => {
        jest.useFakeTimers();
        const getSiteToken = jest.fn()
            .mockRejectedValueOnce(timeoutError())
            .mockResolvedValue({ token: TOKEN });
        const done = runVariantProbe(deps({ getSiteToken, lateOutcome: () => '' }));
        await jest.advanceTimersByTimeAsync(2_000);

        expect(await done).toMatchObject({ outcome: 'ok', detail: `len=${TOKEN.length}` });
        expect(getSiteToken).toHaveBeenCalledTimes(2);
    });

    it('keeps the first request in the report when the SDK replaces it', async () => {
        jest.useFakeTimers();
        let state = 'pending@5.0s';
        const done = runVariantProbe(deps({ waitMs: 45_000, getSiteToken: () => Promise.reject(timeoutError()), lateOutcome: () => state }));
        await jest.advanceTimersByTimeAsync(1_000);
        state = 'pending@34.8s';
        await jest.advanceTimersByTimeAsync(1_000);
        state = 'pending@5.0s';
        await jest.advanceTimersByTimeAsync(1_000);
        state = 'pending@10.0s';
        await jest.advanceTimersByTimeAsync(45_000);

        expect(await done).toMatchObject({ outcome: 'timeout', detail: 'pending@34.8s > pending@10.0s' });
    });

    it('does not count a stored token as an answer from reCAPTCHA', async () => {
        expect(await runVariantProbe(deps({}, []))).toMatchObject({ outcome: 'cached' });
    });

    it('has a report the route accepts for a page the browser kept reloading', () => {
        const report = { kind: 'home_variant', runId: 'ab12cd34', variant: 'full', attempt: 3, userAgent: 'x', ...reloadedReport(deps().win) };

        expect(homeVariantReportSchema.safeParse(report).success).toBe(true);
    });

    it('reports any other failure with its code', async () => {
        const error = Object.assign(new Error('x'), { code: 'appCheck/recaptcha-error' });

        expect(await runVariantProbe(deps({ getSiteToken: () => Promise.reject(error) })))
            .toMatchObject({ outcome: 'error', detail: 'appCheck/recaptcha-error' });
    });
});

describe('clearStoredToken', () => {
    function idb(kind: 'present' | 'missing' | 'error') {
        const clear = jest.fn();
        const abort = jest.fn();
        const open = jest.fn(() => {
            const tx: Record<string, unknown> = { objectStore: () => ({ clear }) };
            const request: Record<string, unknown> = {
                result: {
                    close: jest.fn(),
                    transaction: () => {
                        setTimeout(() => (tx.oncomplete as () => void)(), 0);
                        return tx;
                    },
                },
                transaction: { abort },
            };
            setTimeout(() => {
                const handler = { present: 'onsuccess', missing: 'onupgradeneeded', error: 'onerror' }[kind];
                (request[handler] as () => void)();
            }, 0);
            return request;
        });
        return { factory: { open } as unknown as IDBFactory, clear, abort };
    }

    it('empties the store the SDK reads', async () => {
        const fake = idb('present');

        expect(await clearStoredToken(fake.factory)).toBe(true);
        expect(fake.clear).toHaveBeenCalledTimes(1);
    });

    it('does not leave an empty database when there was none', async () => {
        const fake = idb('missing');

        expect(await clearStoredToken(fake.factory)).toBe(true);
        expect(fake.abort).toHaveBeenCalledTimes(1);
    });

    it('says so when it cannot', async () => {
        expect(await clearStoredToken(idb('error').factory)).toBe(false);
        expect(await clearStoredToken(undefined)).toBe(false);
    });
});
