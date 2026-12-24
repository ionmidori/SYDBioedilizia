import { renderHook } from '@testing-library/react';
import { act, useState } from 'react';
import type { ChatStatus, UIMessage as Message } from 'ai';
import type { Message as FirestoreMessage } from '@/types/chat';
import { useChatSync } from '../useChatSync';
import { WELCOME_MESSAGE } from '@/lib/chat/messages';

jest.useFakeTimers();

/**
 * Wiring-level tests only. The decision matrix (guard order, race conditions)
 * is covered exhaustively — and without React — in
 * lib/chat/__tests__/history-sync.test.ts.
 */

const SESSION = 'session-1';

function sdkMsg(id: string, text = id): Message {
    return { id, role: 'assistant', parts: [{ type: 'text', text }] } as unknown as Message;
}

function histMsg(id: string, content = id): FirestoreMessage {
    return { id, role: 'assistant', content };
}

function props(overrides: Partial<Parameters<typeof useChatSync>[0]> = {}) {
    return {
        messages: [] as Message[],
        setMessages: jest.fn(),
        historyMessages: [] as FirestoreMessage[],
        historyLoaded: true,
        loadedForSessionId: SESSION,
        sessionId: SESSION,
        status: 'ready' as ChatStatus,
        ...overrides,
    };
}

describe('useChatSync', () => {
    it('defers setMessages out of the effect commit', () => {
        const setMessages = jest.fn();
        renderHook(() => useChatSync(props({ setMessages })));

        // Cold start decided synchronously, applied only after the timer fires.
        expect(setMessages).not.toHaveBeenCalled();

        act(() => { jest.runAllTimers(); });

        expect(setMessages).toHaveBeenCalledWith([WELCOME_MESSAGE]);
    });

    it('cancels the pending write when unmounted before the timer fires', () => {
        const setMessages = jest.fn();
        const { unmount } = renderHook(() => useChatSync(props({ setMessages })));

        unmount();
        act(() => { jest.runAllTimers(); });

        expect(setMessages).not.toHaveBeenCalled();
    });

    it('does not write while the loaded session is stale', () => {
        const setMessages = jest.fn();
        renderHook(() =>
            useChatSync(props({ setMessages, loadedForSessionId: 'other-session' }))
        );

        act(() => { jest.runAllTimers(); });

        expect(setMessages).not.toHaveBeenCalled();
    });

    it('injects the welcome message only once across re-renders', () => {
        const setMessages = jest.fn();
        const { rerender } = renderHook((p: Parameters<typeof useChatSync>[0]) => useChatSync(p), {
            initialProps: props({ setMessages }),
        });

        act(() => { jest.runAllTimers(); });
        expect(setMessages).toHaveBeenCalledTimes(1);

        // The welcome message is now in SDK state and history is still empty:
        // the welcomeInjected ref must keep this a noop.
        rerender(props({ setMessages, messages: [WELCOME_MESSAGE] }));
        act(() => { jest.runAllTimers(); });

        expect(setMessages).toHaveBeenCalledTimes(1);
    });

    it('re-arms the per-session refs when the session changes', () => {
        const setMessages = jest.fn();
        const { rerender } = renderHook((p: Parameters<typeof useChatSync>[0]) => useChatSync(p), {
            initialProps: props({ setMessages }),
        });

        act(() => { jest.runAllTimers(); });
        setMessages.mockClear();

        // New session, fresh (empty) history: the welcome message must be
        // injected again rather than being suppressed by the previous session's ref.
        rerender(props({ setMessages, sessionId: 'session-2', loadedForSessionId: 'session-2' }));
        act(() => { jest.runAllTimers(); });

        expect(setMessages).toHaveBeenCalledWith([WELCOME_MESSAGE]);
    });

    it('bumping clearGeneration allows a smaller historyMessages snapshot to replace sdkMessages, then disarms', () => {
        const setMessages = jest.fn();
        const { rerender } = renderHook((p: Parameters<typeof useChatSync>[0]) => useChatSync(p), {
            initialProps: props({
                setMessages,
                messages: [WELCOME_MESSAGE, sdkMsg('u1'), sdkMsg('a1')],
                historyMessages: [histMsg('u1'), histMsg('a1')],
                clearGeneration: 0,
            }),
        });

        act(() => { jest.runAllTimers(); });
        expect(setMessages).not.toHaveBeenCalled();

        // Chat cleared -> clearGeneration bumps and Firestore snapshot shrinks to empty.
        rerender(
            props({
                setMessages,
                messages: [WELCOME_MESSAGE, sdkMsg('u1'), sdkMsg('a1')],
                historyMessages: [],
                clearGeneration: 1,
            }),
        );
        act(() => { jest.runAllTimers(); });
        expect(setMessages).toHaveBeenCalledWith([WELCOME_MESSAGE]);

        setMessages.mockClear();

        // Subsequent optimistic turn while Firestore is briefly behind must remain protected.
        rerender(
            props({
                setMessages,
                messages: [WELCOME_MESSAGE, sdkMsg('u2')],
                historyMessages: [],
                clearGeneration: 1,
                status: 'ready',
            }),
        );
        act(() => { jest.runAllTimers(); });
        expect(setMessages).not.toHaveBeenCalled();
    });

    it('does not revert optimistically cleared sdkMessages to a stale pre-clear snapshot, then disarms once shrunk', () => {
        const setMessages = jest.fn();
        const staleHistory = [histMsg('u1'), histMsg('a1')];
        const { rerender } = renderHook((p: Parameters<typeof useChatSync>[0]) => useChatSync(p), {
            initialProps: props({
                setMessages,
                messages: [WELCOME_MESSAGE, sdkMsg('u1'), sdkMsg('a1')],
                historyMessages: staleHistory,
                clearGeneration: 0,
            }),
        });

        act(() => { jest.runAllTimers(); });
        expect(setMessages).not.toHaveBeenCalled();

        // Optimistic clear runs immediately while Firestore snapshot still holds pre-clear messages.
        rerender(
            props({
                setMessages,
                messages: [WELCOME_MESSAGE],
                historyMessages: staleHistory,
                clearGeneration: 1,
            }),
        );
        act(() => { jest.runAllTimers(); });
        expect(setMessages).not.toHaveBeenCalled();

        // Firestore snapshot now catches up with empty history (already in sync, disarms allowShrink).
        rerender(
            props({
                setMessages,
                messages: [WELCOME_MESSAGE],
                historyMessages: [],
                clearGeneration: 1,
            }),
        );
        act(() => { jest.runAllTimers(); });
        expect(setMessages).not.toHaveBeenCalled();

        // Subsequent optimistic turn must NOT be wiped.
        rerender(
            props({
                setMessages,
                messages: [WELCOME_MESSAGE, sdkMsg('u2')],
                historyMessages: [],
                clearGeneration: 1,
                status: 'ready',
            }),
        );
        act(() => { jest.runAllTimers(); });
        expect(setMessages).not.toHaveBeenCalled();
    });

    it('disarms allowShrink after syncing to welcome-only following cold start', () => {
        const setMessages = jest.fn();
        const { rerender } = renderHook((p: Parameters<typeof useChatSync>[0]) => useChatSync(p), {
            initialProps: props({
                setMessages,
                messages: [],
                historyMessages: [],
                clearGeneration: 0,
            }),
        });

        // Cold start sets welcomeInjectedRef = true.
        act(() => { jest.runAllTimers(); });
        expect(setMessages).toHaveBeenCalledWith([WELCOME_MESSAGE]);
        setMessages.mockClear();

        // User had one turn, then cleared and snapshot arrived as empty.
        rerender(
            props({
                setMessages,
                messages: [WELCOME_MESSAGE, sdkMsg('u1')],
                historyMessages: [histMsg('u1')],
                clearGeneration: 0,
            }),
        );
        act(() => { jest.runAllTimers(); });
        expect(setMessages).not.toHaveBeenCalled();

        rerender(
            props({
                setMessages,
                messages: [WELCOME_MESSAGE],
                historyMessages: [],
                clearGeneration: 1,
            }),
        );
        act(() => { jest.runAllTimers(); });
        expect(setMessages).not.toHaveBeenCalled();

        // Next optimistic message must not be wiped by a still-armed allowShrinkRef.
        rerender(
            props({
                setMessages,
                messages: [WELCOME_MESSAGE, sdkMsg('u2')],
                historyMessages: [],
                clearGeneration: 1,
                status: 'ready',
            }),
        );
        act(() => { jest.runAllTimers(); });
        expect(setMessages).not.toHaveBeenCalled();
    });

    /** `useChat` as the hook sees it: what it sets is what it reads back. */
    function renderWithSdkState(initial: { historyMessages: FirestoreMessage[]; status?: ChatStatus }) {
        const view = renderHook(
            (p: { historyMessages: FirestoreMessage[]; status?: ChatStatus }) => {
                const [messages, setMessages] = useState<Message[]>([]);
                useChatSync(props({ ...p, messages, setMessages }));
                return { ids: messages.map((m) => m.id), setMessages };
            },
            { initialProps: initial },
        );
        act(() => { jest.runAllTimers(); });
        return {
            ids: () => view.result.current.ids,
            send: (id: string) => act(() => { view.result.current.setMessages((m) => [...m, sdkMsg(id)]); }),
            update: (next: { historyMessages: FirestoreMessage[]; status?: ChatStatus }) => {
                view.rerender(next);
                act(() => { jest.runAllTimers(); });
            },
        };
    }

    // 24 Dec 2026: chat cleared on the phone; the PC showed its cached copy first
    // (Firestore's IndexedDB) and then refused the shorter history of the server.
    it('drops the messages of the cached history that the server history no longer has', () => {
        const chat = renderWithSdkState({ historyMessages: [histMsg('old1'), histMsg('old2'), histMsg('old3')] });
        expect(chat.ids()).toEqual([WELCOME_MESSAGE.id, 'old1', 'old2', 'old3']);

        chat.update({ historyMessages: [histMsg('new1')] });

        expect(chat.ids()).toEqual([WELCOME_MESSAGE.id, 'new1']);
    });

    it('empties an open chat when it is cleared on another device, then protects the next message', () => {
        const chat = renderWithSdkState({ historyMessages: [histMsg('old1'), histMsg('old2')] });

        const cleared: FirestoreMessage[] = [];
        chat.update({ historyMessages: cleared });
        expect(chat.ids()).toEqual([WELCOME_MESSAGE.id]);

        chat.send('mine');
        chat.update({ historyMessages: cleared });
        expect(chat.ids()).toEqual([WELCOME_MESSAGE.id, 'mine']);
    });

    it('applies a clear made on another device during a reply once the reply ends', () => {
        const history = [histMsg('old1'), histMsg('old2')];
        const chat = renderWithSdkState({ historyMessages: history });

        const cleared: FirestoreMessage[] = [];
        chat.update({ historyMessages: cleared, status: 'streaming' });
        expect(chat.ids()).toEqual([WELCOME_MESSAGE.id, 'old1', 'old2']);

        chat.update({ historyMessages: cleared, status: 'ready' });
        expect(chat.ids()).toEqual([WELCOME_MESSAGE.id]);
    });

    it('keeps the turn just ended, not saved yet, when the older messages were cleared elsewhere meanwhile', () => {
        const chat = renderWithSdkState({ historyMessages: [histMsg('old1'), histMsg('old2'), histMsg('old3')] });

        const cleared: FirestoreMessage[] = [];
        chat.send('mine');
        chat.update({ historyMessages: cleared, status: 'submitted' });
        chat.send('reply');
        chat.update({ historyMessages: cleared, status: 'ready' });

        expect(chat.ids()).toEqual([WELCOME_MESSAGE.id, 'mine', 'reply']);
    });

    /** A saved message, one minute after the other. */
    const at = (minute: number, id = `m${minute}`): FirestoreMessage => ({
        ...histMsg(id), timestamp: new Date(Date.UTC(2026, 11, 24, 10, minute)).toISOString(),
    });

    // The history holds the newest 50 messages: the older ones leave it, but not the screen.
    it('keeps on screen what only slid out of the history, until the chat is cleared elsewhere', () => {
        const chat = renderWithSdkState({ historyMessages: [at(1), at(2), at(3)] });

        chat.send('m4');
        chat.update({ historyMessages: [at(2), at(3), at(4)] });
        expect(chat.ids()).toEqual([WELCOME_MESSAGE.id, 'm1', 'm2', 'm3', 'm4']);

        chat.update({ historyMessages: [] });
        expect(chat.ids()).toEqual([WELCOME_MESSAGE.id]);
    });

    it('drops a room cleared elsewhere when older messages take its place in the history', () => {
        const chat = renderWithSdkState({ historyMessages: [at(3), at(4, 'bath'), at(5)] });

        chat.update({ historyMessages: [at(2), at(3), at(5)] });

        expect(chat.ids()).toEqual([WELCOME_MESSAGE.id, 'm2', 'm3', 'm5']);
    });
});
