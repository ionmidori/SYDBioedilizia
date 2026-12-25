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
        messages: [],
        status: mockChat.status,
        sendMessage: mockSendMessage,
        regenerate: jest.fn(),
        stop: jest.fn(),
        setMessages: mockSetMessages,
        error: mockChat.error,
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
function Consumer() {
    ctx = useChatContext();
    return null;
}
const tree = () => <ChatProvider><Consumer /></ChatProvider>;

beforeEach(() => {
    jest.clearAllMocks();
    mockSessionId.current = 'bath';
    mockHistoryMessages.current = [];
    mockChat.status = 'ready';
    mockChat.error = undefined;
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
});
