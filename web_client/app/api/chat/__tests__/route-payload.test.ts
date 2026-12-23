import { buildBackendPayload } from '../backend-payload';

describe('buildBackendPayload', () => {
    const base = {
        messages: [{ id: 'm1', role: 'user' as const, parts: [{ type: 'text' as const, text: 'ciao' }] }],
        sessionId: 's1',
    };

    test('forwards the attached video URIs to the backend', () => {
        const uri = 'gs://bucket/user-uploads/s1/clip.mp4';
        expect(buildBackendPayload({ ...base, videoFileUris: [uri] }).videoFileUris).toEqual([uri]);
    });

    test('forwards the part of each video to watch', () => {
        const clip = { fileUri: 'gs://bucket/user-uploads/s1/clip.mp4', startSeconds: 2, endSeconds: 9 };
        expect(buildBackendPayload({ ...base, videoClips: [clip] }).videoClips).toEqual([clip]);
        expect(buildBackendPayload(base).videoClips).toEqual([]);
    });

    test('defaults every media field when absent', () => {
        const payload = buildBackendPayload(base);
        expect(payload).toMatchObject({
            sessionId: 's1',
            is_authenticated: false,
            imageUrls: [],
            mediaUrls: [],
            mediaTypes: [],
            mediaMetadata: {},
            videoFileUris: [],
        });
        expect(payload.messages).toHaveLength(1);
    });
});

describe('buildBackendPayload — rooms (Phase 138)', () => {
    const base = {
        messages: [{ id: 'm1', role: 'user' as const, parts: [{ type: 'text' as const, text: 'ciao' }] }],
        sessionId: 's1',
    };

    test('forwards the room of the turn', () => {
        expect(buildBackendPayload({ ...base, roomId: 'r_bagno' }).roomId).toBe('r_bagno');
    });

    test('sends null without a room', () => {
        expect(buildBackendPayload(base).roomId).toBeNull();
    });
});

describe('buildBackendPayload — the chat is the project (Phase 139)', () => {
    test('sends no projectId, even from an old client that still posts one', () => {
        const payload = buildBackendPayload({
            messages: [],
            sessionId: 's1',
            ...({ projectId: 'other-chat' } as object),
        });

        expect(payload).not.toHaveProperty('projectId');
        expect(payload.sessionId).toBe('s1');
    });
});

describe('buildBackendPayload — the card confirmed (hidden signal)', () => {
    const base = {
        messages: [{ id: 'm1', role: 'user' as const, parts: [{ type: 'text' as const, text: 'Scheda confermata.' }] }],
        sessionId: 's1',
    };

    test.each(['card_confirmed', 'quote_sent'] as const)('forwards the %s event: a field left out here never reaches the backend', (event) => {
        expect(buildBackendPayload({ ...base, event }).event).toBe(event);
    });

    test('sends no event for a normal turn', () => {
        expect(buildBackendPayload(base).event).toBeNull();
    });

    test('drops an event the backend does not know instead of failing the turn', () => {
        expect(buildBackendPayload({ ...base, event: 'send_quote' as never }).event).toBeNull();
    });
});
