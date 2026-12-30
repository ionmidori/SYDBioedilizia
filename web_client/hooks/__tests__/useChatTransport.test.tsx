import { renderHook } from '@testing-library/react';
import { MAX_TRANSPORT_MESSAGES, useChatTransport } from '../useChatTransport';

const mockRefreshToken = jest.fn();
jest.mock('@/hooks/useAuth', () => ({
    useAuth: () => ({ refreshToken: mockRefreshToken }),
}));

const mockGetAppCheckToken = jest.fn();
jest.mock('firebase/app-check', () => ({
    getToken: (...args: unknown[]) => mockGetAppCheckToken(...args),
}));

jest.mock('@/lib/firebase', () => ({
    auth: { currentUser: null },
    appCheck: {},
}));

// The `ai` package ships ESM and is not in transformIgnorePatterns, so it cannot
// be loaded here. Substituting the transport with a capture class is also the
// point: these tests cover OUR resolver, not the SDK's request machinery.
jest.mock('ai', () => ({
    DefaultChatTransport: class {
        constructor(public options: TransportOptions) { }
    },
}));

interface TransportOptions {
    api: string;
    headers: () => Promise<Record<string, string>>;
    prepareSendMessagesRequest: (args: {
        id: string;
        messages: unknown[];
        body?: Record<string, unknown>;
    }) => { body: Record<string, unknown> };
}

import { auth } from '@/lib/firebase';
const mutableAuth = auth as unknown as { currentUser: { getIdToken: () => Promise<string> } | null };

function buildTransport(sessionId = 's1') {
    const { result } = renderHook(() => useChatTransport({ sessionId }));
    return (result.current as unknown as { options: TransportOptions }).options;
}

const resolveHeaders = () => buildTransport().headers();

beforeEach(() => {
    jest.clearAllMocks();
    mutableAuth.currentUser = null;
    delete process.env.NEXT_PUBLIC_ENABLE_APP_CHECK;
});

describe('useChatTransport — auth headers', () => {
    it('uses the SDK token without the setAuthCookie round trip', async () => {
        // refreshToken() awaits a Next.js server action: it must not sit in
        // front of every chat request.
        mutableAuth.currentUser = { getIdToken: jest.fn().mockResolvedValue('tok-123') };

        await expect(resolveHeaders()).resolves.toEqual({ Authorization: 'Bearer tok-123' });
        expect(mockRefreshToken).not.toHaveBeenCalled();
    });

    it('falls back to refreshToken when auth.currentUser is not set yet', async () => {
        // Bridges the window between signInAnonymously() resolving and
        // auth.currentUser being populated — without it the first message 401s.
        mockRefreshToken.mockResolvedValue('state-tok');

        await expect(resolveHeaders()).resolves.toEqual({ Authorization: 'Bearer state-tok' });
    });

    it('falls back to refreshToken when getIdToken rejects', async () => {
        mutableAuth.currentUser = { getIdToken: jest.fn().mockRejectedValue(new Error('offline')) };
        mockRefreshToken.mockResolvedValue(null);

        await expect(resolveHeaders()).resolves.toEqual({});
        expect(mockRefreshToken).toHaveBeenCalled();
    });

    it('omits Authorization when no token can be obtained', async () => {
        mockRefreshToken.mockResolvedValue(null);

        await expect(resolveHeaders()).resolves.toEqual({});
    });
});

describe('useChatTransport — App Check', () => {
    beforeEach(() => {
        mutableAuth.currentUser = { getIdToken: jest.fn().mockResolvedValue('tok-123') };
    });

    it('is skipped unless explicitly enabled', async () => {
        await resolveHeaders();

        expect(mockGetAppCheckToken).not.toHaveBeenCalled();
    });

    it('adds the App Check header when enabled', async () => {
        process.env.NEXT_PUBLIC_ENABLE_APP_CHECK = 'true';
        mockGetAppCheckToken.mockResolvedValue({ token: 'ac-tok' });

        await expect(resolveHeaders()).resolves.toEqual({
            Authorization: 'Bearer tok-123',
            'X-Firebase-AppCheck': 'ac-tok',
        });
    });

    it('still sends the request when App Check fails, saying why (backend log on iPhone)', async () => {
        process.env.NEXT_PUBLIC_ENABLE_APP_CHECK = 'true';
        mockGetAppCheckToken.mockRejectedValue(
            Object.assign(new Error('throttled'), { code: 'appCheck/throttled' })
        );

        await expect(resolveHeaders()).resolves.toEqual({
            Authorization: 'Bearer tok-123',
            'X-AppCheck-Error': 'appCheck/throttled',
        });
    });

    it('retries once with a forced refresh before giving up, like the other backend calls', async () => {
        process.env.NEXT_PUBLIC_ENABLE_APP_CHECK = 'true';
        mockGetAppCheckToken
            .mockRejectedValueOnce(new Error('first attempt'))
            .mockResolvedValueOnce({ token: 'ac-retry' });

        await expect(resolveHeaders()).resolves.toEqual({
            Authorization: 'Bearer tok-123',
            'X-Firebase-AppCheck': 'ac-retry',
        });
        expect(mockGetAppCheckToken).toHaveBeenLastCalledWith(expect.anything(), true);
    });
});

describe('useChatTransport — request body', () => {
    it('injects the sessionId, and no projectId: the chat is the project (Phase 139)', () => {
        const { prepareSendMessagesRequest } = buildTransport('sess-9');

        const { body } = prepareSendMessagesRequest({ id: 'req-1', messages: [] });

        expect(body).toMatchObject({ id: 'req-1', sessionId: 'sess-9' });
        expect(body).not.toHaveProperty('projectId');
    });

    it('preserves per-request body fields from the caller', () => {
        // ChatWidget passes mediaUrls / videoFileUris this way.
        const { prepareSendMessagesRequest } = buildTransport();

        const { body } = prepareSendMessagesRequest({
            id: 'req-1',
            messages: [],
            body: { mediaUrls: ['https://cdn/a.jpg'] },
        });

        expect(body.mediaUrls).toEqual(['https://cdn/a.jpg']);
    });

    it('does not let a caller override the sessionId', () => {
        const { prepareSendMessagesRequest } = buildTransport('sess-9');

        const { body } = prepareSendMessagesRequest({
            id: 'req-1',
            messages: [],
            body: { sessionId: 'spoofed' },
        });

        expect(body).toMatchObject({ sessionId: 'sess-9' });
    });

    it('slices the wire payload to the latest MAX_TRANSPORT_MESSAGES while preserving the last turn', () => {
        const { prepareSendMessagesRequest } = buildTransport('sess-9');
        const messages = Array.from({ length: MAX_TRANSPORT_MESSAGES + 15 }, (_, idx) => ({
            id: `m-${idx}`,
            role: idx % 2 === 0 ? 'user' : 'assistant',
            parts: [{ type: 'text', text: `msg ${idx}` }],
        }));

        const { body } = prepareSendMessagesRequest({ id: 'req-1', messages });
        const sent = body.messages as Array<{ id: string }>;

        expect(sent).toHaveLength(MAX_TRANSPORT_MESSAGES);
        expect(sent[0].id).toBe('m-15');
        expect(sent[sent.length - 1].id).toBe(`m-${MAX_TRANSPORT_MESSAGES + 14}`);
    });
});

describe('useChatTransport — memoisation', () => {
    it('keeps the same transport instance until the sessionId changes', () => {
        mockRefreshToken.mockResolvedValue('tok');
        const { result, rerender } = renderHook(
            (p: { sessionId: string }) => useChatTransport(p),
            { initialProps: { sessionId: 's1' } }
        );

        const first = result.current;
        rerender({ sessionId: 's1' });
        expect(result.current).toBe(first);

        // A new transport is required, otherwise requests keep the old sessionId.
        rerender({ sessionId: 's2' });
        expect(result.current).not.toBe(first);
    });
});

describe('useChatTransport — room of the turn (Phase 138)', () => {
    function buildWithRoom(activeRoomId: string | null) {
        const { result } = renderHook(() => useChatTransport({ sessionId: 'p1', activeRoomId }));
        return (result.current as unknown as { options: TransportOptions }).options;
    }

    it('sends the active room', () => {
        const { body } = buildWithRoom('r_cucina').prepareSendMessagesRequest({ id: 'c', messages: [] });
        expect(body.roomId).toBe('r_cucina');
    });

    it('keeps the room the uploads were made for', () => {
        const { body } = buildWithRoom('r_cucina').prepareSendMessagesRequest({
            id: 'c', messages: [], body: { roomId: 'r_bagno' },
        });
        expect(body.roomId).toBe('r_bagno');
    });

    it('sends no room without rooms', () => {
        const { body } = buildWithRoom(null).prepareSendMessagesRequest({ id: 'c', messages: [] });
        expect(body.roomId).toBeUndefined();
    });
});

describe('useChatTransport — the room of a turn', () => {
    const roomSent = (body?: Record<string, unknown>) => {
        const { result } = renderHook(() => useChatTransport({ sessionId: 's1', activeRoomId: 'r-now' }));
        const { prepareSendMessagesRequest } = (result.current as unknown as { options: TransportOptions }).options;
        return prepareSendMessagesRequest({ id: 's1', messages: [], body }).body.roomId;
    };

    it('takes the chip when the caller says nothing about the room', () => {
        expect(roomSent()).toBe('r-now');
    });

    it('keeps "no room" when the caller says so (a turn tried again)', () => {
        expect(roomSent({ roomId: undefined })).toBeUndefined();
    });
});
