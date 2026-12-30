// Minimal Web Response shim if jsdom lacks global Response
if (typeof globalThis.Response === 'undefined') {
  class MockResponse {
    status: number;
    headers: Headers;
    private readonly bodyText: string;
    constructor(body?: BodyInit | null, init?: ResponseInit) {
      this.status = init?.status ?? 200;
      this.headers = new Headers(init?.headers);
      this.bodyText = typeof body === 'string' ? body : '';
    }
    async text() {
      return this.bodyText;
    }
    async json() {
      return JSON.parse(this.bodyText || '{}');
    }
  }
  globalThis.Response = MockResponse as unknown as typeof Response;
}

jest.mock('@/lib/logger', () => ({
  logger: { debug: jest.fn(), warn: jest.fn(), error: jest.fn() },
}));

import { MAX_CHAT_BODY_BYTES, POST } from '../route';

function makeChatRequest(
  headersInit: Record<string, string> = {},
  bodyPayload: unknown = {
    sessionId: 'sess-1',
    messages: [{ id: 'm1', role: 'user', parts: [{ type: 'text', text: 'ciao' }] }],
  },
): Request {
  const headers = new Headers({
    Authorization: 'Bearer test-jwt',
    ...headersInit,
  });
  const ac = new AbortController();
  const raw = typeof bodyPayload === 'string' ? bodyPayload : JSON.stringify(bodyPayload);
  return {
    headers,
    signal: ac.signal,
    body: null,
    text: async () => raw,
    json: async () => JSON.parse(raw),
  } as unknown as Request;
}

describe('POST /api/chat proxy header forwarding', () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    jest.clearAllMocks();
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it('forwards X-Forwarded-For and X-Firebase-AppCheck when present', async () => {
    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      body: 'stream-body',
      headers: { getSetCookie: () => [] },
    });
    global.fetch = fetchMock as unknown as typeof fetch;

    const req = makeChatRequest({
      'x-forwarded-for': '203.0.113.10, 10.0.0.1',
      'X-Firebase-AppCheck': 'app-check-tok',
    });

    const res = await POST(req);
    expect(res.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    const forwardedHeaders = init.headers as Record<string, string>;
    expect(forwardedHeaders.Authorization).toBe('Bearer test-jwt');
    expect(forwardedHeaders['X-Firebase-AppCheck']).toBe('app-check-tok');
    expect(forwardedHeaders['X-Forwarded-For']).toBe('203.0.113.10');
  });

  it('forwards why the browser has no App Check token, and its User-Agent (backend diagnosis)', async () => {
    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      body: 'stream-body',
      headers: { getSetCookie: () => [] },
    });
    global.fetch = fetchMock as unknown as typeof fetch;

    await POST(makeChatRequest({
      'X-AppCheck-Error': 'appCheck/throttled',
      'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X)',
    }));

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    const forwardedHeaders = init.headers as Record<string, string>;
    expect(forwardedHeaders['X-AppCheck-Error']).toBe('appCheck/throttled');
    expect(forwardedHeaders['User-Agent']).toBe('Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X)');
  });

  it('cuts an oversized diagnostic header instead of forwarding it whole', async () => {
    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      body: 'stream-body',
      headers: { getSetCookie: () => [] },
    });
    global.fetch = fetchMock as unknown as typeof fetch;

    await POST(makeChatRequest({ 'X-AppCheck-Error': 'x'.repeat(500) }));

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect((init.headers as Record<string, string>)['X-AppCheck-Error']).toHaveLength(80);
  });

  it('omits X-Forwarded-For when absent', async () => {
    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      body: 'stream-body',
      headers: { getSetCookie: () => [] },
    });
    global.fetch = fetchMock as unknown as typeof fetch;

    await POST(makeChatRequest());

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    const forwardedHeaders = init.headers as Record<string, string>;
    expect(forwardedHeaders['X-Forwarded-For']).toBeUndefined();
  });

  it('rejects requests whose Content-Length exceeds MAX_CHAT_BODY_BYTES with 413', async () => {
    const fetchMock = jest.fn();
    global.fetch = fetchMock as unknown as typeof fetch;

    const res = await POST(
      makeChatRequest({ 'content-length': String(MAX_CHAT_BODY_BYTES + 1) }),
    );
    expect(res.status).toBe(413);
    const data = await res.json();
    expect(data.error_code).toBe('PAYLOAD_TOO_LARGE');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('rejects streamed bodies exceeding MAX_CHAT_BODY_BYTES without Content-Length with 413', async () => {
    const fetchMock = jest.fn();
    global.fetch = fetchMock as unknown as typeof fetch;

    const oversized = 'a'.repeat(MAX_CHAT_BODY_BYTES + 16);
    const res = await POST(makeChatRequest({}, oversized));
    expect(res.status).toBe(413);
    const data = await res.json();
    expect(data.error_code).toBe('PAYLOAD_TOO_LARGE');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('rejects malformed JSON bodies with 400 INVALID_JSON', async () => {
    const fetchMock = jest.fn();
    global.fetch = fetchMock as unknown as typeof fetch;

    const res = await POST(makeChatRequest({}, '{not valid json'));
    expect(res.status).toBe(400);
    const data = await res.json();
    expect(data.error_code).toBe('INVALID_JSON');
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
