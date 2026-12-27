import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { QuoteListClient } from '../QuoteListClient';
import { CHAT_EVENTS } from '@/lib/chat-events';
import { quotesApi } from '@/lib/quotes-api';

jest.mock('next/navigation', () => ({
    useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
}));

jest.mock('@/hooks/useAuth', () => ({
    useAuth: () => ({ user: { uid: 'u1' }, isAnonymous: false }),
}));

const mockOpenUserChat = jest.fn();
jest.mock('@/hooks/useChatContext', () => ({
    useChatContext: () => ({
        userChatId: 'chat-1',
        error: undefined,
        reload: jest.fn(),
        isLoading: false,
        isSwitchingChat: false,
        openUserChat: mockOpenUserChat,
    }),
}));

const mockUseHouseFiles = jest.fn();
jest.mock('@/hooks/useHouseFiles', () => ({ useHouseFiles: (chatId: string) => mockUseHouseFiles(chatId) }));

jest.mock('@/components/ui/responsive-drawer', () => ({
    ResponsiveDrawer: ({ open, title, children }: { open?: boolean; title?: string; children: React.ReactNode }) =>
        open ? <div role="dialog" aria-label={title}>{children}</div> : null,
}));

jest.mock('@/lib/quotes-api', () => ({
    quotesApi: {
        getQuote: jest.fn(),
        getQuoteHistory: jest.fn(),
        submitQuote: jest.fn(),
        listUserQuotes: jest.fn(),
        getQuotePdfUrl: jest.fn(),
    },
}));

const getQuote = quotesApi.getQuote as jest.Mock;
const getQuoteHistory = quotesApi.getQuoteHistory as jest.Mock;
const listUserQuotes = quotesApi.listUserQuotes as jest.Mock;
const getQuotePdfUrl = quotesApi.getQuotePdfUrl as jest.Mock;

function renderQuotesPage() {
    const client = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={client}>
            <QuoteListClient />
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    jest.clearAllMocks();
    getQuoteHistory.mockResolvedValue({ in_progress: null, sent: [] });
});

describe('QuoteListClient — unified active house quote + deduplicated additional quotes', () => {
    it('renders HouseQuotePanel for active house draft (with zero € and Invia richiesta) and deduplicates additional quotes', async () => {
        getQuote.mockResolvedValue({
            project_id: 'chat-1',
            user_id: 'u1',
            status: 'draft',
            quote_number: 'PRV-2026-0007',
            items: [{ sku: 'X', description: 'Posa gres', unit: 'mq', qty: 10, unit_price: 0, total: 0, room_id: 'bagno' }],
            rooms: [{ room_id: 'bagno', room_label: 'Bagno', room_type: 'bagno', room_subtotal: 0 }],
            financials: { grand_total: 0 },
        });
        listUserQuotes.mockResolvedValue([
            // Same project_id as active house chat -> must NOT be duplicated in "Altre richieste"
            {
                project_id: 'chat-1',
                project_name: '',
                quote_number: 'PRV-2026-0007',
                status: 'approved',
                grand_total: 5000,
                item_count: 1,
                updated_at: '2026-10-12T09:00:00Z',
                pdf_available: true,
            },
            // Distinct project_id -> must appear once in "Altre richieste"
            {
                project_id: 'legacy-proj-2',
                project_name: '',
                quote_number: 'PRV-2025-0099',
                status: 'approved',
                grand_total: 8400,
                item_count: 4,
                updated_at: '2025-11-10T09:00:00Z',
                pdf_available: true,
            },
        ]);

        renderQuotesPage();

        // Active house quote panel shows draft item & submit button with zero € inside draft region
        expect(await screen.findByText('Posa gres')).toBeInTheDocument();
        expect(screen.getByTestId('submit-quote-button')).toBeInTheDocument();

        // Only 1 QuoteCard rendered (for legacy-proj-2, not duplicating chat-1)
        const cards = await screen.findAllByTestId('quote-card');
        expect(cards).toHaveLength(1);
        expect(cards[0]).toHaveAttribute('data-project-id', 'legacy-proj-2');
        expect(cards[0]).toHaveTextContent('PRV-2025-0099');
    });

    it('renders Radix Revisioni precedenti dropdown in HouseQuotePanel and triggers PDF download', async () => {
        const user = userEvent.setup();
        getQuote.mockResolvedValue({
            project_id: 'chat-1',
            user_id: 'u1',
            status: 'sent',
            version: 3,
            sent_at: '2026-10-12T09:00:00Z',
            quote_number: 'PRV-2026-0007',
            items: [{ sku: 'X', description: 'Posa gres', unit: 'mq', qty: 10, unit_price: 50, total: 500, room_id: 'bagno' }],
            rooms: [],
            financials: { subtotal: 2000, vat_rate: 0.22, vat_amount: 440, grand_total: 2440 },
        });
        listUserQuotes.mockResolvedValue([
            {
                project_id: 'chat-1',
                project_name: '',
                quote_number: 'PRV-2026-0007',
                status: 'sent',
                grand_total: 2440,
                item_count: 1,
                updated_at: '2026-10-12T09:00:00Z',
                pdf_available: true,
            },
        ]);
        getQuoteHistory.mockResolvedValue({
            in_progress: null,
            sent: [
                { revision: 3, sent_at: '2026-10-12T09:00:00Z', grand_total: 2440, pdf_available: true },
                { revision: 2, sent_at: '2026-10-05T09:00:00Z', grand_total: 1464, pdf_available: true },
            ],
        });
        getQuotePdfUrl.mockResolvedValue({ pdf_url: 'https://signed/rev2.pdf' });
        const openSpy = jest.spyOn(window, 'open').mockImplementation(() => null);

        renderQuotesPage();

        const dropdownTrigger = await screen.findByRole('button', { name: /Versioni precedenti \(1\)/i });
        await user.click(dropdownTrigger);

        const rev2Item = await screen.findByRole('menuitem', { name: /Versione 2/i });
        await user.click(rev2Item);

        await waitFor(() => expect(getQuotePdfUrl).toHaveBeenCalledWith('chat-1', 2));
        expect(openSpy).toHaveBeenCalledWith('https://signed/rev2.pdf', '_blank', 'noopener,noreferrer');
        openSpy.mockRestore();
    });

    describe('quotes of the chats in pause', () => {
        const paused = {
            project_id: 'bath', project_name: '', quote_number: 'PRV-2026-0003', status: 'draft', grand_total: 0,
            item_count: 2, updated_at: '2026-11-10T09:00:00Z', pdf_available: false, chat_frozen: true,
        };

        beforeEach(() => {
            getQuote.mockResolvedValue(null);
            mockOpenUserChat.mockResolvedValue(undefined);
        });

        it('shows them, drafts included, and opens their chat', async () => {
            const user = userEvent.setup();
            listUserQuotes.mockResolvedValue([paused, { ...paused, project_id: 'x', chat_frozen: false }]);
            const opened = jest.fn();
            window.addEventListener(CHAT_EVENTS.open, opened);
            try {
                renderQuotesPage();

                const cards = await screen.findAllByTestId('quote-card');
                expect(cards).toHaveLength(1);
                expect(cards[0]).toHaveTextContent('Bozza non ancora inviata');

                await user.click(screen.getByRole('button', { name: 'Apri chat' }));
                expect(mockOpenUserChat).toHaveBeenCalledWith('bath');
                await waitFor(() => expect(opened).toHaveBeenCalledTimes(1));
            } finally {
                window.removeEventListener(CHAT_EVENTS.open, opened);
            }
        });

        it('says why the chat did not open', async () => {
            const user = userEvent.setup();
            listUserQuotes.mockResolvedValue([paused]);
            mockOpenUserChat.mockRejectedValue({ message: 'Riprova tra poco.' });
            renderQuotesPage();

            await user.click(await screen.findByRole('button', { name: 'Apri chat' }));

            expect(await screen.findByRole('alert')).toHaveTextContent('Riprova tra poco.');
        });

        it('shows the photos of that chat, with nothing to delete, only when asked', async () => {
            const user = userEvent.setup();
            listUserQuotes.mockResolvedValue([paused]);
            mockUseHouseFiles.mockReturnValue({
                loaded: true, error: null,
                assets: [
                    { id: 'f1', url: 'https://x/f1.jpg', title: 'Doccia', type: 'image' },
                    { id: 'f2', url: 'https://x/f2.pdf', title: 'Pianta', type: 'quote' },
                ],
            });
            renderQuotesPage();

            const toggle = await screen.findByRole('button', { name: 'Vedi foto e render' });
            expect(mockUseHouseFiles).not.toHaveBeenCalledWith('bath');
            await user.click(toggle);

            expect(mockUseHouseFiles).toHaveBeenCalledWith('bath');
            expect(screen.getByRole('button', { name: 'Apri Doccia' })).toBeInTheDocument();
            expect(screen.queryByRole('button', { name: /Pianta/ })).not.toBeInTheDocument();
            expect(screen.queryByRole('button', { name: /elimina/i })).not.toBeInTheDocument();
        });
    });
});
