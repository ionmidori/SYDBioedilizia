import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { OverviewQuoteCard } from '@/components/house/OverviewQuoteCard';
import { openChat } from '@/lib/chat-events';
import { quotesApi } from '@/lib/quotes-api';
import type { Quote, QuoteHistory } from '@/types/quote';

jest.mock('@/lib/chat-events', () => ({ openChat: jest.fn() }));
jest.mock('@/lib/quotes-api', () => ({
    quotesApi: {
        getQuotePdfUrl: jest.fn(() => Promise.resolve({ pdf_url: 'https://example.com/rev2.pdf', expires_in_seconds: 900 })),
    },
}));
jest.mock('@/components/dashboard/SubmitQuoteDialog', () => ({
    SubmitQuoteDialog: ({ open }: { open: boolean }) => (open ? <div data-testid="submit-dialog-open" /> : null),
}));

function makeQuote(overrides: Partial<Quote> = {}): Quote {
    return {
        doc_type: 'quote',
        project_id: 'chat-1',
        user_id: 'u1',
        quote_number: 'PRV-2026-0042',
        status: 'draft',
        delivery_status: 'none',
        items: [],
        rooms: [],
        financials: { subtotal: 0, vat_rate: 0.22, vat_amount: 0, grand_total: 0 },
        media: [],
        search_keys: [],
        version: 1,
        ...overrides,
    };
}

beforeEach(() => {
    jest.clearAllMocks();
    window.open = jest.fn();
});

describe('OverviewQuoteCard', () => {
    it('renders empty state CTA calling openChat when quote is null', async () => {
        render(<OverviewQuoteCard chatId="chat-1" quote={null} history={null} />);

        const cta = screen.getByRole('button', { name: /Chiedilo in chat/i });
        await userEvent.click(cta);
        expect(openChat).toHaveBeenCalled();
    });

    it('renders draft state grouped by room with zero euro symbols and submit button', () => {
        const draft = makeQuote({
            status: 'draft',
            rooms: [{ room_id: 'bagno', room_label: 'Bagno', room_type: 'bagno', floor_mq: 6, room_subtotal: 0 }],
            items: [
                { sku: 'B1', description: 'Demolizione', unit: 'mq', qty: 6, unit_price: 50, total: 300, manual_override: false, room_id: 'bagno' },
            ],
        });

        const { container } = render(<OverviewQuoteCard chatId="chat-1" quote={draft} history={null} />);

        expect(container.textContent).not.toContain('€');
        expect(screen.getByText('Bagno')).toBeInTheDocument();
        expect(screen.getByTestId('submit-quote-button')).toBeInTheDocument();
    });

    it('renders simultaneous sent quote + in_progress draft revision without euro in revision and with older revisions Radix dropdown', async () => {
        const sentQuote = makeQuote({
            status: 'sent',
            version: 3,
            sent_at: '2026-11-28T10:00:00Z',
            pdf_url: 'https://example.com/rev3.pdf',
            financials: { subtotal: 2000, vat_rate: 0.22, vat_amount: 440, grand_total: 2440 },
        });
        const history: QuoteHistory = {
            in_progress: {
                state: 'draft',
                rooms: [{ room_id: 'cucina', room_label: 'Cucina', room_type: 'cucina', floor_mq: 12, room_subtotal: 0 }],
                items: [
                    { sku: 'C1', description: 'Nuovo impianto cucina', unit: 'corpo', qty: 1, unit_price: 999, total: 999, manual_override: false, room_id: 'cucina' },
                ],
            },
            sent: [
                { revision: 3, sent_at: '2026-11-28T10:00:00Z', grand_total: 2440, pdf_available: true },
                { revision: 2, sent_at: '2026-11-20T10:00:00Z', grand_total: 2100, pdf_available: true },
            ],
        };

        render(<OverviewQuoteCard chatId="chat-1" quote={sentQuote} history={history} />);

        const revisionSection = screen.getByTestId('quote-revision');
        expect(revisionSection).toHaveTextContent('Nuova versione');
        expect(revisionSection).toHaveTextContent('Nuovo impianto cucina');
        expect(revisionSection.textContent).not.toContain('€');
        expect(screen.getByTestId('submit-quote-button')).toBeInTheDocument();

        // Valid sent quote remains visible below with grand total and PDF download
        expect(screen.getByText(/2\.?440,00\s*€/)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Scarica PDF/i })).toBeInTheDocument();

        // Older revisions Radix dropdown
        const revTrigger = screen.getByRole('button', { name: /Versioni precedenti \(1\)/i });
        await userEvent.click(revTrigger);
        const rev2Item = await screen.findByRole('menuitem', { name: /Versione 2/i });
        await userEvent.click(rev2Item);

        await waitFor(() => expect(quotesApi.getQuotePdfUrl).toHaveBeenCalledWith('chat-1', 2));
        expect(window.open).toHaveBeenCalledWith('https://example.com/rev2.pdf', '_blank', 'noopener,noreferrer');
    });
});
