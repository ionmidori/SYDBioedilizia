import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { RoomQuickPeekDrawer } from '@/components/house/RoomQuickPeekDrawer';
import { openChat } from '@/lib/chat-events';

const mockCloseAll = jest.fn();
let mockActiveRoomId: string | null = 'bagno';
let mockSheetQuery: { data: unknown; isLoading: boolean } = {
    data: {
        room: {
            room_id: 'bagno',
            label: 'Bagno',
            room_type: 'bagno',
            summary: 'Rifacimento completo bagno padronale.',
            brief: {
                floor_mq: 6,
                criticalities: [],
                decisions: [],
                open_questions: ['Preferisci piatto doccia filo pavimento?'],
            },
            archived: false,
        },
        section: null,
        works: [
            { description: 'Demolizione rivestimenti', qty: 6, unit: 'mq' },
            { description: 'Posa gres porcellanato', qty: 6, unit: 'mq' },
        ],
        editable: true,
        precision: 82,
    },
    isLoading: false,
};

jest.mock('@/components/dashboard/DashboardDrawerContext', () => ({
    useDashboardDrawers: () => ({
        activeRoomId: mockActiveRoomId,
        closeAll: mockCloseAll,
    }),
}));

jest.mock('@/hooks/use-room-sheet', () => ({
    useRoomSheet: () => mockSheetQuery,
}));

jest.mock('@/hooks/useChatContext', () => ({
    useChatContext: () => ({
        rooms: [{ room_id: 'bagno', label: 'Bagno', room_type: 'bagno', floor_mq: 6, open_questions: [] }],
    }),
}));

jest.mock('@/hooks/useHouseFiles', () => ({
    useHouseFiles: () => ({
        assets: [
            { id: 'm1', type: 'image', url: 'https://example.com/1.jpg', title: 'Foto 1', timestamp: '2026-11-28', metadata: { roomId: 'bagno' } },
            { id: 'm2', type: 'render', url: 'https://example.com/2.jpg', title: 'Render 1', timestamp: '2026-11-28', metadata: { roomId: 'bagno' } },
            { id: 'm3', type: 'image', url: 'https://example.com/3.jpg', title: 'Foto 2', timestamp: '2026-11-28', metadata: { roomId: 'bagno' } },
            { id: 'm4', type: 'image', url: 'https://example.com/4.jpg', title: 'Foto 3', timestamp: '2026-11-28', metadata: { roomId: 'bagno' } },
            { id: 'm5', type: 'image', url: 'https://example.com/5.jpg', title: 'Foto 4', timestamp: '2026-11-28', metadata: { roomId: 'bagno' } },
        ],
        loaded: true,
        error: null,
    }),
}));

jest.mock('@/hooks/use-house-quote', () => ({
    useHouseQuote: () => ({
        data: {
            project_id: 'chat-1',
            status: 'draft',
            rooms: [{ room_id: 'bagno', room_label: 'Bagno', room_type: 'bagno', floor_mq: 6, room_subtotal: 0 }],
            items: [{ sku: 'B1', description: 'Demolizione rivestimenti', qty: 6, unit: 'mq', unit_price: 99, total: 594, room_id: 'bagno' }],
        },
    }),
}));

jest.mock('@/lib/chat-events', () => ({
    openChat: jest.fn(),
}));

jest.mock('@/components/ui/responsive-drawer', () => ({
    ResponsiveDrawer: ({
        open,
        title,
        description,
        children,
    }: {
        open?: boolean;
        title?: string;
        description?: string;
        children: React.ReactNode;
    }) =>
        open ? (
            <div role="dialog" aria-label={title}>
                <h2>{title}</h2>
                {description && <p>{description}</p>}
                {children}
            </div>
        ) : null,
}));

beforeEach(() => {
    jest.clearAllMocks();
    mockActiveRoomId = 'bagno';
    mockSheetQuery = {
        data: {
            room: {
                room_id: 'bagno',
                label: 'Bagno',
                room_type: 'bagno',
                summary: 'Rifacimento completo bagno padronale.',
                brief: {
                    floor_mq: 6,
                    criticalities: [],
                    decisions: [],
                    open_questions: ['Preferisci piatto doccia filo pavimento?'],
                },
                archived: false,
            },
            section: null,
            works: [
                { description: 'Demolizione rivestimenti', qty: 6, unit: 'mq' },
                { description: 'Posa gres porcellanato', qty: 6, unit: 'mq' },
            ],
            editable: true,
            precision: 82,
        },
        isLoading: false,
    };
});

describe('RoomQuickPeekDrawer', () => {
    it('renders room details, works without euro prices, max 4 media previews, open questions, and actions with data-vaul-no-drag', async () => {
        render(<RoomQuickPeekDrawer chatId="chat-1" />);

        const dialog = screen.getByRole('dialog', { name: 'Bagno' });
        expect(dialog).toBeInTheDocument();
        expect(dialog).toHaveTextContent('6 m²');
        expect(dialog).toHaveTextContent('Demolizione rivestimenti');
        expect(dialog).toHaveTextContent('Preferisci piatto doccia filo pavimento?');
        expect(dialog.textContent).not.toContain('€');
        expect(dialog).not.toHaveTextContent('6 mq'); // no quantity of a work

        const thumbs = screen.getAllByTestId('room-quick-peek-media');
        // m2 is the only render: its AI label, and none on the photos.
        expect(thumbs.map((t) => /Immagine generata con IA/.test(t.textContent ?? ''))).toEqual([false, true, false, false]);
        expect(thumbs).toHaveLength(4);

        const mediaLink = screen.getByRole('link', { name: /Vedi media della stanza/i });
        expect(mediaLink).toHaveAttribute('href', '/dashboard/gallery?room=bagno');
        expect(mediaLink).toHaveAttribute('data-vaul-no-drag');

        const chatButton = screen.getByRole('button', { name: /Chiedi modifiche in chat/i });
        expect(chatButton).toHaveAttribute('data-vaul-no-drag');

        await userEvent.click(chatButton);
        expect(openChat).toHaveBeenCalledWith(expect.stringContaining('Bagno'));
        expect(mockCloseAll).toHaveBeenCalled();
    });

    it('falls back gracefully to cached room and quote data when sheet query has no data yet', () => {
        mockSheetQuery = { data: undefined, isLoading: true };
        render(<RoomQuickPeekDrawer chatId="chat-1" />);

        const dialog = screen.getByRole('dialog', { name: 'Bagno' });
        expect(dialog).toHaveTextContent('6 m²');
        expect(dialog).toHaveTextContent('Demolizione rivestimenti');
        expect(dialog.textContent).not.toContain('€');
        expect(dialog).not.toHaveTextContent('6 mq');
    });
});
