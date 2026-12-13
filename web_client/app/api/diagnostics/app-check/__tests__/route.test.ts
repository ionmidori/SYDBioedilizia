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

/** A request whose body is read as a stream of chunks (no Content-Length, like a chunked upload). */
function post(body: string, chunkSize = 1024): Request {
    const bytes = new TextEncoder().encode(body);
    let offset = 0;
    const reader = {
        read: async () => {
            if (offset >= bytes.length) return { done: true, value: undefined };
            const value = bytes.slice(offset, offset + chunkSize);
            offset += chunkSize;
            return { done: false, value };
        },
        cancel: jest.fn(async () => {}),
    };
    return {
        headers: new Headers({ 'Content-Type': 'application/json' }),
        body: { getReader: () => reader },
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

    it('logs a page of the home test, and refuses one with a wrong shape', async () => {
        const page = {
            kind: 'home_variant', runId: 'ab12cd34', variant: 'full', attempt: 1, cleared: true, userAgent: 'x',
            outcome: 'timeout', detail: 'pending@45.0s', startedMs: 400, settledMs: 45400, longestGapMs: 90,
            resourceCount: 80, recaptcha: [], errors: [], visibility: 'visible',
        };

        expect((await POST(post(JSON.stringify(page)))).status).toBe(204);
        expect(JSON.parse(info.mock.calls[0][0])).toEqual({ event: 'app_check_diagnostic', ...page });
        expect((await POST(post(JSON.stringify({ ...page, outcome: 'maybe' })))).status).toBe(400);
        expect(info).toHaveBeenCalledTimes(1);
    });

    it('drops fields the schema does not know', async () => {
        await POST(post(JSON.stringify({ ...REPORT, token: 'leaked' })));

        expect(info.mock.calls[0][0]).not.toContain('leaked');
    });

    it.each([
        ['not JSON', 'not json'],
        ['a wrong shape', JSON.stringify({ ...REPORT, steps: 'many' })],
        ['too large, without a Content-Length', JSON.stringify({ ...REPORT, userAgent: 'x'.repeat(9000) })],
        ['too large in bytes, not in characters', JSON.stringify({ ...REPORT, userAgent: 'è'.repeat(4500) })],
    ])('refuses %s with 400 and logs nothing', async (_label, body) => {
        const res = await POST(post(body));

        expect(res.status).toBe(400);
        expect(info).not.toHaveBeenCalled();
    });
});
