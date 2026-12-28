import React from 'react';
import { act, render } from '@testing-library/react';
import { ChatProvider } from '../ChatProvider';
import { useChatContext } from '@/hooks/useChatContext';
import type { ChatContextType } from '@/types/chat-context';

const mockSdkSendMessage = jest.fn();
const mockSdkMessages: { current: unknown[] } = { current: [] };
const mockActiveRoom: { current: string | null } = { current: null };
const mockStatus: { current: string } = { current: 'ready' };
const mockRegenerate = jest.fn();

jest.mock('@/hooks/useAuth', () => ({
    useAuth: () => ({ user: { uid: 'u1', isAnonymous: false }, signInAnonymously: jest.fn() }),
}));
jest.mock('@/hooks/useChatSession', () => ({
    useChatSession: () => ({
        sessionId: 'sess-1',
        userChatId: 'proj-1',
        userChatError: undefined,
        refreshUserChat: jest.fn(),
        resetToNewGuestSession: jest.fn(),
    }),
}));
jest.mock('@/hooks/useAdkStreamEvents', () => ({ useAdkStreamEvents: () => ({ streamData: [], onData: jest.fn() }) }));
jest.mock('@/hooks/useChatHistory', () => ({
    useChatHistory: () => ({ historyMessages: [], historyLoaded: true, loadedForSessionId: 'sess-1' }),
}));
jest.mock('@/hooks/useProjectRooms', () => ({ useProjectRooms: () => ({ rooms: [] }) }));
jest.mock('@/hooks/useActiveRoom', () => ({
    useActiveRoom: () => ({ activeRoomId: mockActiveRoom.current, setActiveRoomId: jest.fn() }),
}));
jest.mock('@/hooks/useChatTransport', () => ({ useChatTransport: () => ({}) }));
jest.mock('@/hooks/use-house-quote', () => ({ useRefreshHouseQuote: () => jest.fn() }));
jest.mock('@/hooks/use-confirmations', () => ({ useRefreshConfirmations: () => jest.fn() }));
jest.mock('@ai-sdk/react', () => ({
    useChat: () => ({
        messages: mockSdkMessages.current,
        status: mockStatus.current,
        sendMessage: mockSdkSendMessage,
        regenerate: mockRegenerate,
        stop: jest.fn(),
        setMessages: jest.fn(),
        error: undefined,
    }),
}));
jest.mock('@/hooks/useChatSync', () => ({ useChatSync: jest.fn() }));
const mockRecovery: { lastTurn: (() => unknown) | null } = { lastTurn: null };
jest.mock('@/hooks/useChatMoveRecovery', () => ({
    useChatMoveRecovery: (args: { lastTurn: () => unknown }) => {
        mockRecovery.lastTurn = args.lastTurn;
        return { visibleError: undefined };
    },
}));
jest.mock('@/components/auth/GlobalAuthListener', () => ({ GlobalAuthListener: () => null }));
jest.mock('@/lib/firebase', () => ({ auth: { currentUser: null } }));

function mount() {
    let ctx: ChatContextType | null = null;
    function Consumer() {
        ctx = useChatContext();
        return null;
    }
    // A new element each time: React skips a render for the very same element.
    const tree = () => (
        <ChatProvider>
            <Consumer />
        </ChatProvider>
    );
    const view = render(tree());
    const getCtx = () => ctx!;
    return Object.assign(getCtx, { rerender: () => view.rerender(tree()) });
}

describe('ChatProvider.sendSignal (the card confirmed: the agent restarts by itself)', () => {
    beforeEach(() => {
        jest.clearAllMocks();
        mockSdkMessages.current = [];
        mockActiveRoom.current = null;
        mockStatus.current = 'ready';
        mockSdkSendMessage.mockResolvedValue(undefined);
    });

    test('sends a hidden message with the event in the body (AI SDK v7: text + metadata, options.body)', async () => {
        const getCtx = mount();
        await act(async () => {
            await getCtx().sendSignal('card_confirmed');
        });

        expect(mockSdkSendMessage).toHaveBeenCalledTimes(1);
        const [message, options] = mockSdkSendMessage.mock.calls[0];
        expect(message).toEqual({ text: expect.any(String), metadata: { hidden: true } });
        expect(message.text.trim()).not.toBe('');
        expect(options).toEqual({ body: { event: 'card_confirmed' } });
    });

    test('carries the room the client is in, like any turn', async () => {
        mockActiveRoom.current = 'r-bagno';
        const getCtx = mount();
        await act(async () => {
            await getCtx().sendSignal('card_confirmed');
        });
        expect(mockSdkSendMessage.mock.calls[0][1]).toEqual({ body: { event: 'card_confirmed', roomId: 'r-bagno' } });
    });

    test('never shows the signal: the messages of the context leave it out', () => {
        mockSdkMessages.current = [
            { id: 'u1', role: 'user', parts: [{ type: 'text', text: 'ciao' }] },
            { id: 'h1', role: 'user', parts: [{ type: 'text', text: 'segnale' }], metadata: { hidden: true } },
            { id: 'a1', role: 'assistant', parts: [{ type: 'text', text: 'risposta' }] },
        ];
        const getCtx = mount();
        expect(getCtx().messages.map((m) => m.id)).toEqual(['u1', 'a1']);
    });

    test('a refused signal never sends the previous turn again (the move recovery reads the last turn)', async () => {
        const getCtx = mount();
        await act(async () => {
            await getCtx().sendMessage('Bagno 6 mq');
        });
        expect(mockRecovery.lastTurn?.()).toMatchObject({ content: 'Bagno 6 mq' });

        await act(async () => {
            await getCtx().sendSignal('card_confirmed');
        });
        expect(mockRecovery.lastTurn?.()).toBeNull();
    });

    test('waits for the turn in progress: a signal never starts while a reply is streaming', async () => {
        mockStatus.current = 'streaming';
        const getCtx = mount();
        await act(async () => {
            await getCtx().sendSignal('card_confirmed');
        });
        expect(mockSdkSendMessage).not.toHaveBeenCalled();

        mockStatus.current = 'ready';
        await act(async () => {
            getCtx.rerender();
        });

        expect(mockSdkSendMessage).toHaveBeenCalledTimes(1);
        expect(mockSdkSendMessage.mock.calls[0][1]).toEqual({ body: { event: 'card_confirmed' } });

        await act(async () => {
            getCtx.rerender();
        });
        expect(mockSdkSendMessage).toHaveBeenCalledTimes(1); // once, not again at the next render
    });

    test('"Riprova" after a signal sends the signal again, never the previous turn again', async () => {
        const getCtx = mount();
        await act(async () => {
            await getCtx().sendMessage('Bagno 6 mq');
            await getCtx().sendSignal('card_confirmed');
        });
        mockSdkSendMessage.mockClear();

        await act(async () => {
            await getCtx().reload();
        });

        expect(mockRegenerate).not.toHaveBeenCalled();
        expect(mockSdkSendMessage).toHaveBeenCalledTimes(1);
        expect(mockSdkSendMessage.mock.calls[0][1]).toEqual({ body: { event: 'card_confirmed' } });
    });

    test('"Riprova" after a normal turn still regenerates it', async () => {
        const getCtx = mount();
        await act(async () => {
            await getCtx().sendSignal('card_confirmed');
            await getCtx().sendMessage('Bagno 6 mq');
        });

        await act(async () => {
            await getCtx().reload();
        });

        expect(mockRegenerate).toHaveBeenCalledTimes(1);
    });

    test('"Riprova" sends the photos and videos of the turn again (the server reads them from the body)', async () => {
        const data = { mediaUrls: ['https://x/foto.jpg'], mediaTypes: ['image/jpeg'], roomId: 'r-bagno' };
        const getCtx = mount();
        await act(async () => {
            await getCtx().sendMessage('Rifai il bagno', data.mediaUrls, data);
        });

        await act(async () => {
            await getCtx().reload();
        });

        expect(mockRegenerate).toHaveBeenCalledWith({ body: data });
    });

    test.each([
        ['a room', 'r-bagno'],
        ['no room', null],
    ])('"Riprova" stays in the room the turn was sent from (%s), whatever the chip says now', async (_name, room) => {
        mockActiveRoom.current = room;
        const getCtx = mount();
        await act(async () => {
            await getCtx().sendMessage('Rifai il bagno');
        });
        mockActiveRoom.current = 'r-cucina';
        getCtx.rerender();

        await act(async () => {
            await getCtx().reload();
        });

        expect(mockRegenerate).toHaveBeenCalledWith({ body: { roomId: room ?? undefined } });
    });

    test('"Riprova" after a signal stays in the signal\'s room', async () => {
        mockActiveRoom.current = 'r-bagno';
        const getCtx = mount();
        await act(async () => {
            await getCtx().sendSignal('card_confirmed');
        });
        mockActiveRoom.current = 'r-cucina';
        getCtx.rerender();
        mockSdkSendMessage.mockClear();

        await act(async () => {
            await getCtx().reload();
        });

        expect(mockSdkSendMessage.mock.calls[0][1]).toEqual({ body: { event: 'card_confirmed', roomId: 'r-bagno' } });
    });

    test('"Riprova" after a signal sent from no room says so, so the chip cannot add one', async () => {
        const getCtx = mount();
        await act(async () => {
            await getCtx().sendSignal('card_confirmed');
        });
        mockActiveRoom.current = 'r-cucina';
        getCtx.rerender();
        mockSdkSendMessage.mockClear();

        await act(async () => {
            await getCtx().reload();
        });

        const { body } = mockSdkSendMessage.mock.calls[0][1];
        expect(body).toHaveProperty('roomId', undefined);
    });

    test.each(['submitted', 'streaming'])('"Riprova" does nothing while a reply is %s (never two at once)', async (status) => {
        const getCtx = mount();
        await act(async () => {
            await getCtx().sendSignal('card_confirmed');
        });
        mockStatus.current = status;
        getCtx.rerender();
        mockSdkSendMessage.mockClear();

        await act(async () => {
            await getCtx().reload();
        });

        expect(mockSdkSendMessage).not.toHaveBeenCalled();
        expect(mockRegenerate).not.toHaveBeenCalled();
    });

    test('"Riprova" never puts the failed turn\'s files on a newer message', async () => {
        const getCtx = mount();
        await act(async () => {
            await getCtx().sendMessage('Rifai il bagno', ['https://x/foto.jpg'], { mediaUrls: ['https://x/foto.jpg'] });
        });
        // Written from another device meanwhile, and synced in as the last message.
        mockSdkMessages.current = [{ id: 'pc', role: 'user', parts: [{ type: 'text', text: 'E la cucina?' }] }];
        getCtx.rerender();

        await act(async () => {
            await getCtx().reload();
        });

        expect(mockRegenerate).toHaveBeenCalledWith(undefined);
    });
});
