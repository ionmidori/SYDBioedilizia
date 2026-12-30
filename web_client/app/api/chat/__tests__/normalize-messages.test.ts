import {
    MAX_BACKEND_MESSAGE_CHARS,
    MAX_BACKEND_MESSAGES,
    normalizeMessagesForBackend,
} from '../normalize-messages';

describe('normalizeMessagesForBackend', () => {
    it('forwards the client AI SDK message id so the backend can persist the user row under it', () => {
        const result = normalizeMessagesForBackend([
            { id: 'sdk-user-abc', role: 'user', content: 'Ciao' },
        ]);

        expect(result).toEqual([{ id: 'sdk-user-abc', role: 'user', content: 'Ciao' }]);
    });

    it('forwards the id for parts-based messages, deriving text content from the parts', () => {
        const result = normalizeMessagesForBackend([
            { id: 'sdk-1', role: 'user', parts: [{ type: 'text', text: 'Hello ' }, { type: 'text', text: 'world' }] },
        ]);

        expect(result).toEqual([{ id: 'sdk-1', role: 'user', content: 'Hello world' }]);
    });

    it('omits the id key entirely when the message has no id (avoids sending id: undefined)', () => {
        const result = normalizeMessagesForBackend([
            { role: 'user', content: 'no id here' },
        ]);

        expect(result).toEqual([{ role: 'user', content: 'no id here' }]);
        expect(Object.prototype.hasOwnProperty.call(result[0], 'id')).toBe(false);
    });

    it('filters out tool messages (their data lives inside the assistant message)', () => {
        const result = normalizeMessagesForBackend([
            { id: 'u1', role: 'user', content: 'hi' },
            { id: 't1', role: 'tool', content: 'tool payload' },
            { id: 'a1', role: 'assistant', content: 'hello' },
        ]);

        expect(result).toEqual([
            { id: 'u1', role: 'user', content: 'hi' },
            { id: 'a1', role: 'assistant', content: 'hello' },
        ]);
    });

    // The input originates from req.json() (untrusted request body), so the
    // function must not throw on malformed shapes — it processes what it can.
    describe('defensive handling of malformed input', () => {
        it('returns [] for a non-array messages value instead of throwing', () => {
            // e.g. a malformed body like { messages: "oops" } or { messages: {} }
            expect(normalizeMessagesForBackend('oops' as unknown as never)).toEqual([]);
            expect(normalizeMessagesForBackend({} as unknown as never)).toEqual([]);
        });

        it('skips null/undefined message entries without throwing', () => {
            const result = normalizeMessagesForBackend([
                null,
                { id: 'u1', role: 'user', content: 'hi' },
                undefined,
            ] as unknown as never);

            expect(result).toEqual([{ id: 'u1', role: 'user', content: 'hi' }]);
        });

        it('ignores null parts and treats a text part with no text as empty', () => {
            const result = normalizeMessagesForBackend([
                { id: 'u1', role: 'user', parts: [null, { type: 'text' }, { type: 'text', text: 'ok' }] },
            ] as unknown as never);

            expect(result).toEqual([{ id: 'u1', role: 'user', content: 'ok' }]);
        });

        it('drops primitive entries and objects without a string role (no { role: undefined } leaks)', () => {
            const result = normalizeMessagesForBackend([
                'just a string',
                123,
                { content: 'no role here' },
                { role: 42, content: 'numeric role' },
                { id: 'u1', role: 'user', content: 'hi' },
            ] as unknown as never);

            expect(result).toEqual([{ id: 'u1', role: 'user', content: 'hi' }]);
        });
    });

    describe('backend payload bounds alignment (PR-3)', () => {
        it('keeps only the latest MAX_BACKEND_MESSAGES after dropping tool messages', () => {
            const input = [
                ...Array.from({ length: MAX_BACKEND_MESSAGES + 10 }, (_, idx) => ({
                    id: `m-${idx}`,
                    role: idx % 2 === 0 ? 'user' : 'assistant',
                    content: `text ${idx}`,
                })),
                { id: 't-1', role: 'tool', content: 'ignored' },
            ];

            const result = normalizeMessagesForBackend(input);

            expect(result).toHaveLength(MAX_BACKEND_MESSAGES);
            expect(result[0].id).toBe('m-10');
            expect(result[result.length - 1].id).toBe(`m-${MAX_BACKEND_MESSAGES + 9}`);
        });

        it('clamps historical messages[:-1] to MAX_BACKEND_MESSAGE_CHARS but leaves messages[-1] untouched', () => {
            const longHistory = 'h'.repeat(MAX_BACKEND_MESSAGE_CHARS + 500);
            const longCurrent = 'c'.repeat(MAX_BACKEND_MESSAGE_CHARS + 500);

            const result = normalizeMessagesForBackend([
                { id: 'old-1', role: 'assistant', content: longHistory },
                { id: 'cur-1', role: 'user', content: longCurrent },
            ]);

            expect(result[0].content).toHaveLength(MAX_BACKEND_MESSAGE_CHARS);
            expect(result[1].content).toHaveLength(MAX_BACKEND_MESSAGE_CHARS + 500);
        });
    });
});
