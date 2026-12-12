import { appCheckReportSchema } from '../app-check-report';
import { runAppCheckProbe, type ProbeDeps, type ProbeWindow } from '../app-check-probe';

const TOKEN = 'secret-recaptcha-token-value';
const SITE_TOKEN = 'secret-app-check-token';

function grecaptcha(overrides: Partial<{ ready: (cb: () => void) => void; execute: () => Promise<string> }> = {}) {
    return {
        enterprise: {
            ready: overrides.ready ?? ((cb: () => void) => cb()),
            execute: jest.fn(overrides.execute ?? (() => Promise.resolve(TOKEN))),
        },
    };
}

function deps(overrides: Partial<ProbeDeps> = {}): ProbeDeps {
    return {
        win: window as ProbeWindow,
        doc: document,
        siteKey: 'site-key',
        appCheckEnabled: true,
        getSiteToken: () => Promise.resolve({ token: SITE_TOKEN }),
        lateOutcome: () => '',
        stepTimeoutMs: 20_000,
        ...overrides,
    };
}

describe('runAppCheckProbe', () => {
    afterEach(() => {
        delete (window as ProbeWindow).grecaptcha;
        jest.useRealTimers();
    });

    it('goes through every step when reCAPTCHA answers', async () => {
        (window as ProbeWindow).grecaptcha = grecaptcha();
        const seen: string[] = [];

        const report = await runAppCheckProbe(deps({ onStep: (s) => seen.push(s.name) }));

        expect(report.steps.map((s) => [s.name, s.outcome])).toEqual([
            ['script', 'ok'],
            ['ready', 'ok'],
            ['execute', 'ok'],
            ['site_exchange', 'ok'],
            ['site_late', 'ok'],
        ]);
        expect(seen).toEqual(['script', 'ready', 'execute', 'site_exchange', 'site_late']);
        expect(appCheckReportSchema.omit({ reportId: true }).safeParse(report).success).toBe(true);
    });

    it('never puts a token in the report, only its length', async () => {
        (window as ProbeWindow).grecaptcha = grecaptcha();

        const report = await runAppCheckProbe(deps());

        const json = JSON.stringify(report);
        expect(json).not.toContain(TOKEN);
        expect(json).not.toContain(SITE_TOKEN);
        expect(json).not.toContain('site-key');
        expect(report.steps.find((s) => s.name === 'execute')?.detail).toBe(`len=${TOKEN.length}`);
    });

    it('marks a ready that never answers as a timeout and still ends (the iPhone case)', async () => {
        jest.useFakeTimers();
        (window as ProbeWindow).grecaptcha = grecaptcha({ ready: () => {} });
        const never = new Promise<{ token: string }>(() => {});

        const done = runAppCheckProbe(deps({ getSiteToken: () => never, lateOutcome: () => 'pending@20.0s' }));
        await jest.advanceTimersByTimeAsync(40_000);
        const report = await done;

        const outcome = Object.fromEntries(report.steps.map((s) => [s.name, s.outcome]));
        expect(outcome).toMatchObject({ script: 'ok', ready: 'timeout', execute: 'skipped', site_exchange: 'timeout' });
        expect(report.steps.find((s) => s.name === 'site_late')?.detail).toBe('pending@20.0s');
    });

    it('reports the site error code when the exchange fails', async () => {
        (window as ProbeWindow).grecaptcha = grecaptcha();
        const refused = Object.assign(new Error('refused'), { code: 'appCheck/fetch-status-error' });

        const report = await runAppCheckProbe(deps({ getSiteToken: () => Promise.reject(refused) }));

        const site = report.steps.find((s) => s.name === 'site_exchange');
        expect(site).toMatchObject({ outcome: 'error', detail: 'appCheck/fetch-status-error' });
    });

    it('records a CSP violation seen during the probe, without its query', async () => {
        (window as ProbeWindow).grecaptcha = grecaptcha({
            ready: (cb) => {
                const event = new Event('securitypolicyviolation');
                Object.assign(event, {
                    blockedURI: 'https://www.gstatic.com/recaptcha/releases/x/recaptcha__it.js?k=site-key',
                    violatedDirective: 'script-src',
                    effectiveDirective: 'script-src-elem',
                });
                document.dispatchEvent(event);
                cb();
            },
        });

        const report = await runAppCheckProbe(deps());

        expect(report.cspViolations).toEqual([
            {
                blockedURI: 'https://www.gstatic.com/recaptcha/releases/x/recaptcha__it.js',
                violatedDirective: 'script-src',
                effectiveDirective: 'script-src-elem',
            },
        ]);
    });

    it('skips the reCAPTCHA steps without a site key and the exchange without App Check', async () => {
        const report = await runAppCheckProbe(
            deps({ siteKey: undefined, getSiteToken: null, appCheckEnabled: false }),
        );

        expect(report.steps.map((s) => [s.name, s.outcome, s.detail])).toEqual([
            ['script', 'skipped', 'no-site-key'],
            ['ready', 'skipped', 'no-script'],
            ['execute', 'skipped', 'not-ready'],
            ['site_exchange', 'skipped', 'app-check-off'],
        ]);
        expect(report.siteKeySet).toBe(false);
    });
});
