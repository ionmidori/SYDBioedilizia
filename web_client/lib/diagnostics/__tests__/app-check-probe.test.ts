import { appCheckReportSchema } from '../app-check-report';
import { runAppCheckProbe, type ProbeDeps, type ProbeWindow } from '../app-check-probe';

const TOKEN = 'secret-recaptcha-token-value';
const SITE_TOKEN = 'secret-app-check-token';

function grecaptcha(overrides: Partial<{ ready: (cb: () => void) => void; execute: () => Promise<string> }> = {}) {
    return {
        enterprise: {
            ready: overrides.ready ?? ((cb: () => void) => cb()),
            render: jest.fn(() => 7),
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
        fetchScript: () => Promise.resolve({}),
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
            ['network', 'ok'],
            ['script', 'ok'],
            ['ready', 'ok'],
            ['execute', 'ok'],
            ['site_exchange', 'ok'],
            ['site_late', 'ok'],
        ]);
        expect(seen).toEqual(['network', 'script', 'ready', 'execute', 'site_exchange', 'site_late']);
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

        const done = runAppCheckProbe(deps({ getSiteToken: () => never, lateOutcome: () => 'pending@30.0s' }));
        await jest.advanceTimersByTimeAsync(80_000);
        const report = await done;

        const outcome = Object.fromEntries(report.steps.map((s) => [s.name, s.outcome]));
        expect(outcome).toMatchObject({ script: 'ok', ready: 'timeout', execute: 'skipped', site_exchange: 'timeout' });
        expect(report.steps.find((s) => s.name === 'site_late')?.detail).toBe('pending@30.0s');
    });

    it('runs execute on its own invisible widget, as the script is loaded with render=explicit', async () => {
        const fake = grecaptcha();
        (window as ProbeWindow).grecaptcha = fake;

        await runAppCheckProbe(deps());

        expect(fake.enterprise.render).toHaveBeenCalledWith(expect.any(HTMLElement), { sitekey: 'site-key', size: 'invisible' });
        expect(fake.enterprise.execute).toHaveBeenCalledWith(7, { action: 'diagnostic' });
    });

    it('says the script cannot be reached when the browser blocks it', async () => {
        jest.useFakeTimers();
        const done = runAppCheckProbe(
            deps({ fetchScript: () => Promise.reject(new TypeError('Load failed')), getSiteToken: null }),
        );
        await jest.advanceTimersByTimeAsync(80_000);
        const report = await done;

        expect(report.steps[0]).toMatchObject({ name: 'network', outcome: 'error', detail: 'Load failed' });
    });

    it('waits for what the site request left running became, instead of reading it at once', async () => {
        jest.useFakeTimers();
        (window as ProbeWindow).grecaptcha = grecaptcha();
        let late = 'pending@5.0s';
        const timedOut = Object.assign(new Error('timed out'), { code: 'client-timeout' });

        const done = runAppCheckProbe(deps({
            getSiteToken: () => Promise.reject(timedOut),
            lateOutcome: () => late,
        }));
        await jest.advanceTimersByTimeAsync(3_000);
        late = 'late-ok@9.0s';
        await jest.advanceTimersByTimeAsync(1_000);
        const report = await done;

        expect(report.steps.find((s) => s.name === 'site_exchange')).toMatchObject({ outcome: 'error', detail: 'client-timeout' });
        expect(report.steps.find((s) => s.name === 'site_late')?.detail).toBe('late-ok@9.0s');
    });

    it('keeps the violations the page buffered before the probe started', async () => {
        (window as ProbeWindow).grecaptcha = grecaptcha();
        (window as ProbeWindow).__sydCsp = [
            { blockedURI: 'https://www.google.com/recaptcha/enterprise.js?render=explicit', violatedDirective: 'script-src', effectiveDirective: 'script-src-elem' },
        ];

        const report = await runAppCheckProbe(deps());
        delete (window as ProbeWindow).__sydCsp;

        expect(report.cspViolations).toEqual([
            { blockedURI: 'https://www.google.com/recaptcha/enterprise.js', violatedDirective: 'script-src', effectiveDirective: 'script-src-elem' },
        ]);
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
            ['network', 'ok', 'reachable'],
            ['script', 'skipped', 'no-site-key'],
            ['ready', 'skipped', 'no-script'],
            ['execute', 'skipped', 'not-ready'],
            ['site_exchange', 'skipped', 'app-check-off'],
        ]);
        expect(report.siteKeySet).toBe(false);
    });
});
