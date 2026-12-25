import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ChatListDialog } from '../ChatListDialog';
import { userChatApi } from '@/lib/user-chat-api';

jest.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ user: { uid: 'u1', isAnonymous: false } }) }));
jest.mock('@/lib/user-chat-api', () => ({ userChatApi: { listMyChats: jest.fn() } }));

const listMyChats = userChatApi.listMyChats as jest.Mock;

const CHATS = [
    { chat_id: 'now', title: 'Nuova chat', updated_at: '2026-12-20T10:00:00Z', active: true, quote_number: null, quote_status: null },
    { chat_id: 'bath', title: 'Bagno', updated_at: '2026-12-01T10:00:00Z', active: false, quote_number: 'PRV-2026-0007', quote_status: 'sent' },
    { chat_id: 'gone', title: 'Cucina', updated_at: '2026-11-01T10:00:00Z', active: false, quote_number: 'PRV-2026-0003', quote_status: 'deleted' },
];

function setup(props: Partial<React.ComponentProps<typeof ChatListDialog>> = {}) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const onOpenChange = jest.fn();
    const onOpenChat = jest.fn().mockResolvedValue(undefined);
    render(
        <QueryClientProvider client={client}>
            <ChatListDialog open currentChatId="now" onOpenChange={onOpenChange} onOpenChat={onOpenChat} {...props} />
        </QueryClientProvider>,
    );
    return { onOpenChange, onOpenChat };
}

beforeEach(() => {
    jest.clearAllMocks();
    listMyChats.mockResolvedValue({ chats: CHATS });
});

describe('ChatListDialog', () => {
    it('lists each chat with its title, date and quote', async () => {
        setup();

        const bath = await screen.findByRole('button', { name: /Bagno/ });
        expect(bath).toHaveTextContent('PRV-2026-0007');
        expect(bath).toHaveTextContent('2026');
        expect(bath).toHaveTextContent('Inviato');
        expect(bath).toBeEnabled();

        const current = screen.getByRole('button', { name: /Nuova chat/ });
        expect(current).toHaveAttribute('aria-current', 'true');
        expect(current).toBeDisabled();
    });

    it('goes back to a chat with one click and closes', async () => {
        const user = userEvent.setup();
        const { onOpenChange, onOpenChat } = setup();

        await user.click(await screen.findByRole('button', { name: /Bagno/ }));

        expect(onOpenChat).toHaveBeenCalledTimes(1);
        expect(onOpenChat).toHaveBeenCalledWith('bath');
        await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    });

    it('takes one click at a time', async () => {
        const user = userEvent.setup();
        const onOpenChat = jest.fn(() => new Promise<void>(() => undefined));
        setup({ onOpenChat });

        await user.dblClick(await screen.findByRole('button', { name: /Bagno/ }));

        expect(onOpenChat).toHaveBeenCalledTimes(1);
    });

    it('does not open the chat of a deleted quote', async () => {
        setup();

        const gone = await screen.findByRole('button', { name: /Cucina/ });
        expect(gone).toBeDisabled();
        expect(gone).toHaveTextContent('non si può riaprire');
    });

    it('opens again the chat on screen when another device left it', async () => {
        const user = userEvent.setup();
        const { onOpenChat } = setup({ currentChatId: 'bath' });

        await user.click(await screen.findByRole('button', { name: /Bagno/ }));

        expect(onOpenChat).toHaveBeenCalledWith('bath');
    });

    it('stays open and says why when the chat does not open', async () => {
        const user = userEvent.setup();
        const { onOpenChange } = setup({ onOpenChat: jest.fn().mockRejectedValue({ message: 'Questa chat non si può riaprire.' }) });

        await user.click(await screen.findByRole('button', { name: /Bagno/ }));

        expect(await screen.findByRole('alert')).toHaveTextContent('Questa chat non si può riaprire.');
        expect(onOpenChange).not.toHaveBeenCalled();
        expect(screen.getByRole('button', { name: /Bagno/ })).toBeEnabled();
    });

    it('lets the user ask for the list again when it fails', async () => {
        const user = userEvent.setup();
        listMyChats.mockRejectedValueOnce({ message: 'Errore di rete.' });
        setup();

        expect(await screen.findByRole('alert')).toHaveTextContent('Errore di rete.');
        await user.click(screen.getByRole('button', { name: 'Riprova' }));

        expect(await screen.findByRole('button', { name: /Bagno/ })).toBeInTheDocument();
    });
});
