import React from 'react';
import { act, render } from '@testing-library/react';
import { ChatProvider } from '../ChatProvider';
import { useChatContext } from '@/hooks/useChatContext';
import type { ChatContextType } from '@/types/chat-context';
import type { Message } from '@/types/chat';

const mockSessionId: { current: string | null } = { current: 'sess-1' };
const mockHistoryMessages: { current: Message[] } = { current: [] };
const mockSetMessages = jest.fn();
const mockUseChatSync = jest.fn();
const mockRefreshConfirmations = jest.fn();
const mockRefreshHouseQuote = jest.fn();
const mockRefreshUserChat = jest.fn();
const mockStartNewChat = jest.fn();
const mockOpenUserChat = jest.fn();
const mockSendMessage = jest.fn();
const mockClearError = jest.fn();
const mockSdkMessages = [{ id: 'welcome-msg', role: 'assistant', parts: [{ type: 'text', text: 'Ciao!' }] }];
const mockChat: { status: string; error: Error | undefined } = { status: 'ready', error: undefined };

jest.mock('@/hooks/useAuth', () => ({
    useAuth: () => ({
        user: { uid: 'u1', isAnonymous: false },
        signInAnonymously: jest.fn(),
    }),
}));

jest.mock('@/hooks/useChatSession', () => ({
    useChatSession: () => ({
        sessionId: mockSessionId.current,
        userChatId: mockSessionId.current,
        userChatError: undefined,
        refreshUserChat: mockRefreshUserChat,
        startNewChat: mockStartNewChat,
        openUserChat: mockOpenUserChat,
        resetToNewGuestSession: jest.fn(),
    }),
}));

jest.mock('@/hooks/useAdkStreamEvents', () => ({
    useAdkStreamEvents: () => ({
        streamData: [],
        onData: jest.fn(),
    }),
}));

jest.mock('@/hooks/useChatHistory', () => ({
    useChatHistory: () => ({
        historyMessages: mockHistoryMessages.current,
        historyLoaded: true,
        loadedForSessionId: mockSessionId.current ?? undefined,
    }),
}));

jest.mock('@/hooks/useProjectRooms', () => ({
    useProjectRooms: () => ({ rooms: [] }),
}));

jest.mock('@/hooks/useActiveRoom', () => ({
    useActiveRoom: () => ({ activeRoomId: null, setActiveRoomId: jest.fn() }),
}));

jest.mock('@/hooks/useChatTransport', () => ({
    useChatTransport: () => ({}),
}));

jest.mock('@/hooks/use-house-quote', () => ({
    useRefreshHouseQuote: () => mockRefreshHouseQuote,
}));

jest.mock('@/hooks/use-confirmations', () => ({
    useRefreshConfirmations: () => mockRefreshConfirmations,
}));

jest.mock('@ai-sdk/react', () => ({
    useChat: () => ({
        messages: mockSdkMessages,
        status: mockChat.status,
        sendMessage: mockSendMessage,
        regenerate: jest.fn(),
        stop: jest.fn(),
        setMessages: mockSetMessages,
        error: mockChat.error,
        clearError: mockClearError,
    }),
}));

jest.mock('@/hooks/useChatSync', () => ({
    useChatSync: (args: Record<string, unknown>) => mockUseChatSync(args),
}));

jest.mock('@/components/auth/GlobalAuthListener', () => ({
    GlobalAuthListener: () => null,
}));

jest.mock('@/lib/firebase', () => ({
    auth: { currentUser: null },
}));

function apiError(code: string): Error {
    const body = JSON.stringify({ error_code: code, message: 'x' });
    return Object.assign(new Error(body), { statusCode: 409, responseBody: body });
}

let ctx: ChatContextType;
const keep = (value: ChatContextType) => { ctx = value; };
function Consumer() {
    const value = useChatContext();
    React.useLayoutEffect(() => keep(value));
    return null;
}
const tree = () => <ChatProvider><Consumer /></ChatProvider>;

beforeEach(() => {
    jest.clearAllMocks();
    mockSessionId.current = 'bath';
    mockHistoryMessages.current = [];
    mockChat.status = 'ready';
    mockChat.error = undefined;
    mockClearError.mockReset();
});

describe('ChatProvider: changing chat', () => {
    test('leaves the chat on screen for a new one and says where it went', async () => {
        mockStartNewChat.mockResolvedValue({ chat_id: 'empty', created: true });
        render(tree());

        await act(() => ctx.startNewChat());

        expect(mockStartNewChat).toHaveBeenCalledWith('bath');
        expect(ctx.chatNotice).toContain('Le tue chat');
        expect(ctx.isSwitchingChat).toBe(false);
    });

    test('waits for the files being uploaded', async () => {
        render(tree());
        act(() => ctx.setUploadsInProgress(true));

        await act(() => expect(ctx.openUserChat('kitchen')).rejects.toThrow('finiscano di caricarsi'));
        expect(mockOpenUserChat).not.toHaveBeenCalled();
    });

    test('says so when the chat is already empty', async () => {
        mockStartNewChat.mockResolvedValue({ chat_id: 'bath', created: false });
        render(tree());

        await act(() => ctx.startNewChat());

        expect(ctx.chatNotice).toContain('già vuota');
    });

    test('goes back to an earlier chat', async () => {
        mockOpenUserChat.mockResolvedValue({ chat_id: 'kitchen', created: false });
        render(tree());

        await act(() => ctx.openUserChat('kitchen'));

        expect(mockOpenUserChat).toHaveBeenCalledWith('kitchen');
        expect(ctx.chatNotice).toContain('riaperta');
    });

    test('waits for the reply in progress', async () => {
        mockChat.status = 'streaming';
        render(tree());

        await act(() => expect(ctx.startNewChat()).rejects.toThrow('Aspetta che SYD finisca'));

        expect(mockStartNewChat).not.toHaveBeenCalled();
    });

    test('can be tried again after a refusal, with no notice of a change', async () => {
        mockStartNewChat.mockRejectedValue(new Error('offline'));
        render(tree());

        await act(() => expect(ctx.startNewChat()).rejects.toThrow('offline'));

        expect(ctx.isSwitchingChat).toBe(false);
        expect(ctx.chatNotice).toBeNull();
    });
});

describe('ChatProvider: a message written in a chat in pause', () => {
    test('gives the text back and never sends it to the other chat', async () => {
        jest.useFakeTimers();
        try {
            const view = render(tree());
            await act(() => ctx.sendMessage('Aggiungi la doccia'));
            expect(mockSendMessage).toHaveBeenCalledTimes(1);

            mockChat.error = apiError('CHAT_FROZEN');
            view.rerender(tree());
            await act(async () => { jest.runOnlyPendingTimers(); });

            expect(ctx.input).toBe('Aggiungi la doccia');
            const drop = mockSetMessages.mock.calls.at(-1)![0] as (prev: { role: string }[]) => { role: string }[];
            expect(drop([{ role: 'assistant' }, { role: 'user' }])).toEqual([{ role: 'assistant' }]);
            expect(ctx.error).toBe(mockChat.error);
            expect(mockRefreshUserChat).not.toHaveBeenCalled();

            // Another device's chat arrives meanwhile: nothing goes there by itself.
            mockSessionId.current = 'kitchen';
            view.rerender(tree());
            await act(async () => { jest.runOnlyPendingTimers(); });
            expect(mockSendMessage).toHaveBeenCalledTimes(1);
        } finally {
            jest.useRealTimers();
        }
    });

    /** The chat was left on another device: this page hears of it from the refusal. */
    async function refuse(view: ReturnType<typeof render>) {
        mockChat.status = 'error';
        mockChat.error = apiError('CHAT_FROZEN');
        view.rerender(tree());
        await act(async () => { await new Promise((resolve) => setTimeout(resolve)); });
    }

    async function reopen(view: ReturnType<typeof render>) {
        mockOpenUserChat.mockResolvedValue({ chat_id: 'bath', created: false });
        mockClearError.mockImplementation(() => { mockChat.status = 'ready'; mockChat.error = undefined; });
        await act(() => ctx.openUserChat('bath'));
        view.rerender(tree());
        await act(async () => { await Promise.resolve(); });
    }

    test('its refusal is over once the chat is open again', async () => {
        const view = render(tree());
        await act(() => ctx.sendMessage('Aggiungi la doccia'));
        await refuse(view);
        expect(ctx.error).toBeDefined();

        await reopen(view);

        expect(mockClearError).toHaveBeenCalledTimes(1);
        expect(ctx.error).toBeUndefined();
        expect(mockSendMessage).toHaveBeenCalledTimes(1); // the text waits in the input
    });

    test('still says to attach the photos again once the chat is open', async () => {
        const view = render(tree());
        await act(() => ctx.sendMessage('Ecco il bagno', ['https://x/1.jpg']));
        await refuse(view);
        expect(ctx.chatNotice).toContain('allega di nuovo');

        await reopen(view);

        expect(ctx.chatNotice).toContain('allega di nuovo');
    });

    test('its text stays with it: out of the input in another chat, back when it opens again', async () => {
        const view = render(tree());
        await act(() => ctx.sendMessage('Aggiungi la doccia'));
        await refuse(view);
        expect(ctx.input).toBe('Aggiungi la doccia');

        mockOpenUserChat.mockResolvedValue({ chat_id: 'kitchen', created: false });
        await act(() => ctx.openUserChat('kitchen'));
        mockSessionId.current = 'kitchen';
        mockChat.status = 'ready';
        mockChat.error = undefined;
        view.rerender(tree());
        expect(ctx.input).toBe('');

        await reopen(view);
        expect(ctx.input).toBe('Aggiungi la doccia');
    });

    test('a refused signal of the card goes again, once, when the chat is open', async () => {
        const view = render(tree());
        await act(() => ctx.sendSignal('card_confirmed'));
        await refuse(view);
        expect(mockSendMessage).toHaveBeenCalledTimes(1);

        await reopen(view);
        view.rerender(tree());

        expect(mockSendMessage).toHaveBeenCalledTimes(2);
        expect(mockSendMessage.mock.calls[1][1]).toMatchObject({ body: { event: 'card_confirmed' } });
    });
});

describe('ChatProvider: what starts while the chat is changing', () => {
    async function startSwitching() {
        let finish!: (chat: { chat_id: string; created: boolean }) => void;
        let fail!: (error: Error) => void;
        mockStartNewChat.mockReturnValue(new Promise((resolve, reject) => { finish = resolve; fail = reject; }));
        const view = render(tree());
        let change!: Promise<unknown>;
        await act(async () => { change = ctx.startNewChat().catch((error: unknown) => error); });
        expect(ctx.isSwitchingChat).toBe(true);
        return { view, change, finish, fail };
    }

    test('a message is refused with a reason, not lost', async () => {
        const { change, finish } = await startSwitching();

        await act(() => expect(ctx.sendMessage('Ciao')).rejects.toThrow('Stai cambiando chat'));
        expect(mockSendMessage).not.toHaveBeenCalled();

        await act(async () => { finish({ chat_id: 'empty', created: true }); await change; });
    });

    test('a signal waits for its chat and never goes to the new one', async () => {
        const { view, change, finish } = await startSwitching();
        await act(() => ctx.sendSignal('card_confirmed'));

        await act(async () => { finish({ chat_id: 'empty', created: true }); await change; });
        mockSessionId.current = 'empty';
        view.rerender(tree());
        expect(mockSendMessage).not.toHaveBeenCalled();

        mockOpenUserChat.mockImplementation(async () => {
            mockSessionId.current = 'bath';
            return { chat_id: 'bath', created: false };
        });
        await act(() => ctx.openUserChat('bath'));
        view.rerender(tree());
        expect(mockSendMessage).toHaveBeenCalledTimes(1);
    });

    test('a signal goes at once when the change fails', async () => {
        const { change, fail } = await startSwitching();
        await act(() => ctx.sendSignal('card_confirmed'));

        await act(async () => { fail(new Error('offline')); await change; });

        expect(mockSendMessage).toHaveBeenCalledTimes(1);
    });

    test('a second change waits for the first', async () => {
        const { change, finish } = await startSwitching();

        await act(() => expect(ctx.openUserChat('kitchen')).rejects.toThrow('Stai già cambiando chat'));
        expect(mockOpenUserChat).not.toHaveBeenCalled();

        await act(async () => { finish({ chat_id: 'empty', created: true }); await change; });
    });
});
