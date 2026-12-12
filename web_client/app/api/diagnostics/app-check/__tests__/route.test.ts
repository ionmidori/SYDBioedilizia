// Minimal Web Response shim: jsdom lacks it (same as app/api/chat/__tests__).
if (typeof globalThis.Response === 'undefined') {
    class MockResponse {
        status: number;
        constructor(_body?: BodyInit | null, init?: ResponseInit) {
            this.status = init?.status ?? 200;
        }
    }
    globalThis.Response = MockResponse as unknown as typeof Response;
}

import { POST } from '../route';

const REPORT = {
    reportId: 'ab12cd34',
    userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X)',
    language: 'it-IT',
    cookieEnabled: true,
    appCheckEnabled: true,
    siteKeySet: true,
    steps: [{ name: 'ready', outcome: 'timeout', ms: 20000 }],
    cspViolations: [],
    resources: [{ url: 'https://www.google.com/recaptcha/enterprise.js', ms: 300, transferSize: 1200 }],
    recaptchaIframes: [],
    visibility: [],
    totalMs: 41000,
};

function post(body: string): Request {
    return {
        headers: new Headers({ 'Content-Type': 'application/json' }),
        text: async () => body,
    } as unknown as Request;
}

describe('POST /api/diagnostics/app-check', () => {
    let info: jest.SpyInstance;

    beforeEach(() => {
        info = jest.spyOn(console, 'warn').mockImplementation(() => {});
    });

    afterEach(() => {
        info.mockRestore();
    });

    it('logs a valid report as one structured line and answers 204', async () => {
        const res = await POST(post(JSON.stringify(REPORT)));

        expect(res.status).toBe(204);
        expect(info).toHaveBeenCalledTimes(1);
        expect(JSON.parse(info.mock.calls[0][0])).toEqual({ event: 'app_check_diagnostic', ...REPORT });
    });

    it('drops fields the schema does not know', async () => {
        await POST(post(JSON.stringify({ ...REPORT, token: 'leaked' })));

        expect(info.mock.calls[0][0]).not.toContain('leaked');
    });

    it.each([
        ['not JSON', 'not json'],
        ['a wrong shape', JSON.stringify({ ...REPORT, steps: 'many' })],
        ['too large', JSON.stringify({ ...REPORT, userAgent: 'x'.repeat(9000) })],
    ])('refuses %s with 400 and logs nothing', async (_label, body) => {
        const res = await POST(post(body));

        expect(res.status).toBe(400);
        expect(info).not.toHaveBeenCalled();
    });
});
