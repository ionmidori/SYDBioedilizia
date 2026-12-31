import React from 'react';
import { act, render } from '@testing-library/react';
import { ChatProvider } from '../ChatProvider';
import { useChatContext } from '@/hooks/useChatContext';
import type { ChatContextType } from '@/types/chat-context';

const mockSdkSendMessage = jest.fn();
const mockRegenerate = jest.fn();
type Recovery = { resend: (turn: unknown) => void; restore: (turn: unknown) => void };
const mockRecovery: { current: Recovery | null } = { current: null };
const mockStatus: { current: string } = { current: 'ready' };
const mockSession: { current: string } = { current: 'sess-1' };
// The history of the chat on screen has been synced: the SDK holds at least the welcome.
const mockMessages = [{ id: 'welcome-msg', role: 'assistant', parts: [{ type: 'text', text: 'Ciao' }] }];

jest.mock('@/hooks/useAuth', () => ({
    useAuth: () => ({ user: { uid: 'u1', isAnonymous: false }, signInAnonymously: jest.fn() }),
}));
jest.mock('@/hooks/useChatSession', () => ({
    useChatSession: () => ({
        sessionId: mockSession.current,
        userChatId: 'proj-1',
        userChatError: undefined,
        refreshUserChat: jest.fn(),
        resetToNewGuestSession: jest.fn(),
    }),
}));
jest.mock('@/hooks/useAdkStreamEvents', () => ({ useAdkStreamEvents: () => ({ streamData: [], onData: jest.fn() }) }));
jest.mock('@/hooks/useChatHistory', () => ({
    useChatHistory: () => ({ historyMessages: [], historyLoaded: true, loadedForSessionId: mockSession.current }),
}));
jest.mock('@/hooks/useProjectRooms', () => ({ useProjectRooms: () => ({ rooms: [] }) }));
jest.mock('@/hooks/useActiveRoom', () => ({
    useActiveRoom: () => ({ activeRoomId: 'r-cucina', setActiveRoomId: jest.fn() }),
}));
jest.mock('@/hooks/useChatTransport', () => ({ useChatTransport: () => ({}) }));
jest.mock('@/hooks/use-house-quote', () => ({ useRefreshHouseQuote: () => jest.fn() }));
jest.mock('@/hooks/use-confirmations', () => ({ useRefreshConfirmations: () => jest.fn() }));
jest.mock('@ai-sdk/react', () => ({
    useChat: () => ({
        messages: mockMessages,
        status: mockStatus.current,
        sendMessage: mockSdkSendMessage,
        regenerate: mockRegenerate,
        stop: jest.fn(),
        setMessages: jest.fn(),
        error: undefined,
    }),
}));
jest.mock('@/hooks/useChatSync', () => ({ useChatSync: jest.fn() }));
jest.mock('@/hooks/useChatMoveRecovery', () => ({
    useChatMoveRecovery: (options: Recovery) => {
        mockRecovery.current = options;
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
    const tree = () => (
        <ChatProvider>
            <Consumer />
        </ChatProvider>
    );
    const view = render(tree());
    return Object.assign(() => ctx!, { rerender: () => view.rerender(tree()) });
}

const settle = () => act(async () => void (await new Promise((resolve) => setTimeout(resolve, 5))));

const photo = 'https://cdn.example.com/a.jpg';
const payload = { mediaUrls: [photo], roomId: 'r-bagno' };
const video = { mediaUrls: [], videoFileUris: ['gs://bucket/v.mp4'] };

describe('ChatProvider.sendUploadedMedia (files uploaded outside the chat)', () => {
    beforeEach(() => {
        jest.clearAllMocks();
        mockStatus.current = 'ready';
        mockSession.current = 'sess-1';
        mockSdkSendMessage.mockResolvedValue(undefined);
    });

    it('sends the uploaded files as a turn of their own, keeping the draft', async () => {
        const getCtx = mount();
        act(() => getCtx().setInput('bozza non inviata'));

        act(() => getCtx().sendUploadedMedia([photo], payload));
        await settle();

        expect(mockSdkSendMessage).toHaveBeenCalledTimes(1);
        expect(mockSdkSendMessage.mock.calls[0]).toEqual([
            { text: '', files: [{ type: 'file', mediaType: 'image/jpeg', url: photo }] },
            { body: payload },
        ]);
        expect(getCtx().input).toBe('bozza non inviata');
    });

    it('waits for the reply in progress', async () => {
        mockStatus.current = 'streaming';
        const getCtx = mount();
        act(() => getCtx().sendUploadedMedia([], video));
        await settle();
        expect(mockSdkSendMessage).not.toHaveBeenCalled();

        mockStatus.current = 'ready';
        getCtx.rerender();
        await settle();
        expect(mockSdkSendMessage).toHaveBeenCalledTimes(1);
    });

    it('sends two batches one after the other, never together', async () => {
        let finish: () => void = () => {};
        mockSdkSendMessage.mockImplementationOnce(() => new Promise<void>((resolve) => { finish = resolve; }));
        const getCtx = mount();

        act(() => getCtx().sendUploadedMedia([photo], payload));
        await settle();
        act(() => getCtx().sendUploadedMedia([], video));
        await settle();
        expect(mockSdkSendMessage).toHaveBeenCalledTimes(1);

        await act(async () => finish());
        await settle();
        expect(mockSdkSendMessage).toHaveBeenCalledTimes(2);
    });

    it('says which room the turn is about while it runs', async () => {
        let finish: () => void = () => {};
        mockSdkSendMessage.mockImplementationOnce(() => new Promise<void>((resolve) => { finish = resolve; }));
        const getCtx = mount();

        act(() => getCtx().sendUploadedMedia([photo], payload));
        await settle();
        expect(getCtx().uploadTurnRoomId).toBe('r-bagno');

        await act(async () => finish());
        expect(getCtx().uploadTurnRoomId).toBeNull();
    });

    it('files no room for an upload filed in none, whatever room is selected', async () => {
        let finish: () => void = () => {};
        mockSdkSendMessage.mockImplementationOnce(() => new Promise<void>((resolve) => { finish = resolve; }));
        const getCtx = mount();

        act(() => getCtx().sendUploadedMedia([photo], { mediaUrls: [photo], roomId: undefined }));
        await settle();
        expect(getCtx().uploadTurnRoomId).toBeNull();
        await act(async () => finish());

        await act(() => getCtx().reload());
        expect(mockRegenerate.mock.calls[0][0].body.roomId).toBeUndefined();
    });

    it.each(['restore', 'resend'] as const)('keeps the draft when the chat moved and the turn is given to %s', async (path) => {
        const getCtx = mount();
        act(() => getCtx().setInput('bozza non inviata'));

        await act(async () => mockRecovery.current![path]({ content: '', attachments: [photo], data: payload }));

        expect(getCtx().input).toBe('bozza non inviata');
    });

    it('never sends to another chat than the one the files were uploaded to', async () => {
        mockStatus.current = 'streaming';
        const getCtx = mount();
        act(() => getCtx().sendUploadedMedia([photo], payload));

        mockSession.current = 'sess-2';
        mockStatus.current = 'ready';
        getCtx.rerender();
        await settle();

        expect(mockSdkSendMessage).not.toHaveBeenCalled();
    });
});
