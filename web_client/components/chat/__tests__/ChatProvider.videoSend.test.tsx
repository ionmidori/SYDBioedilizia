import React from 'react';
import { act, render } from '@testing-library/react';
import { ChatProvider } from '../ChatProvider';
import { useChatContext } from '@/hooks/useChatContext';
import type { ChatContextType } from '@/types/chat-context';

const mockSdkSendMessage = jest.fn();
const mockRecovery: { lastTurn: (() => unknown) | null } = { lastTurn: null };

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
    useActiveRoom: () => ({ activeRoomId: null, setActiveRoomId: jest.fn() }),
}));
jest.mock('@/hooks/useChatTransport', () => ({ useChatTransport: () => ({}) }));
jest.mock('@/hooks/use-house-quote', () => ({ useRefreshHouseQuote: () => jest.fn() }));
jest.mock('@/hooks/use-confirmations', () => ({ useRefreshConfirmations: () => jest.fn() }));
jest.mock('@ai-sdk/react', () => ({
    useChat: () => ({
        messages: [],
        status: 'ready',
        sendMessage: mockSdkSendMessage,
        regenerate: jest.fn(),
        stop: jest.fn(),
        setMessages: jest.fn(),
        error: undefined,
    }),
}));
jest.mock('@/hooks/useChatSync', () => ({ useChatSync: jest.fn() }));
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
    render(
        <ChatProvider>
            <Consumer />
        </ChatProvider>
    );
    return () => ctx!;
}

describe('ChatProvider.sendMessage (video-only turns)', () => {
    beforeEach(() => {
        jest.clearAllMocks();
        mockRecovery.lastTurn = null;
        mockSdkSendMessage.mockResolvedValue(undefined);
    });

    it('sends a video-only message when text and mediaUrls are empty', async () => {
        const getCtx = mount();
        const data = {
            mediaUrls: [],
            videoFileUris: ['gs://test-bucket/users/u1/video.mp4'],
            mediaMetadata: {
                'https://storage.googleapis.com/test-bucket/video.mp4': {
                    mimeType: 'video/mp4',
                    fileSize: 20_000_000,
                    originalFileName: 'sopralluogo.mp4',
                },
            },
        };

        await act(async () => {
            await getCtx().sendMessage('', [], data);
        });

        expect(mockSdkSendMessage).toHaveBeenCalledTimes(1);
        expect(mockSdkSendMessage).toHaveBeenCalledWith(
            { text: '', files: undefined },
            { body: data }
        );
        expect(mockRecovery.lastTurn?.()).toEqual({
            content: '',
            attachments: [],
            data,
        });
    });

    it('sends a video-only message when text is the placeholder "..."', async () => {
        const getCtx = mount();
        const data = { mediaUrls: [], videoFileUris: ['gs://test-bucket/users/u1/video.mp4'] };

        await act(async () => {
            await getCtx().sendMessage('...', [], data);
        });

        expect(mockSdkSendMessage).toHaveBeenCalledTimes(1);
        expect(mockSdkSendMessage).toHaveBeenCalledWith(
            { text: '...', files: undefined },
            { body: data }
        );
    });

    it('blocks an empty message with no attachments and invalid/empty videoFileUris', async () => {
        const warnSpy = jest.spyOn(console, 'warn').mockImplementation(() => {});
        const getCtx = mount();

        await act(async () => {
            await getCtx().sendMessage('   ', [], { mediaUrls: [], videoFileUris: [] });
            await getCtx().sendMessage('', [], { mediaUrls: [], videoFileUris: ['', null] });
        });

        expect(mockSdkSendMessage).not.toHaveBeenCalled();
        expect(warnSpy).toHaveBeenCalledWith(
            '[ChatProvider] Blocked empty/invalid message send:',
            expect.objectContaining({ videoFileUrisCount: 0 })
        );
        warnSpy.mockRestore();
    });
});
