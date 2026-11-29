import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { HouseDashboard } from '../HouseDashboard';
import { useOpenChatEvents } from '@/hooks/useOpenChatEvents';
import { openChat } from '@/lib/chat-events';

const mockReplace = jest.fn();
const mockPush = jest.fn();
const mockOpenHouseDetails = jest.fn();
const mockOpenRoom = jest.fn();
const mockOpenUpload = jest.fn();
let mockView: string | null = null;

jest.mock('next/navigation', () => ({
    useRouter: () => ({ replace: mockReplace, push: mockPush }),
    useSearchParams: () => ({ get: (key: string) => (key === 'view' ? mockView : null) }),
}));

jest.mock('@/lib/chat-events', () => {
    const actual = jest.requireActual<typeof import('@/lib/chat-events')>('@/lib/chat-events');
    return {
        ...actual,
        openChat: jest.fn((...args: Parameters<typeof actual.openChat>) => actual.openChat(...args)),
    };
});

jest.mock('@/components/dashboard/DashboardDrawerContext', () => ({
    useDashboardDrawers: () => ({
        activeRoomId: null,
        houseDetailsOpen: false,
        uploadOpen: false,
        uploadRoomId: undefined,
        openRoom: mockOpenRoom,
        openHouseDetails: mockOpenHouseDetails,
        openUpload: mockOpenUpload,
        closeAll: jest.fn(),
    }),
}));

let mockUserChatId: string | null = 'chat-1';
let mockError: Error | undefined;
let mockRooms: Array<{ room_id: string; label: string; room_type: 'bagno' | 'cucina'; floor_mq?: number }> = [
    { room_id: 'bagno', label: 'Bagno', room_type: 'bagno', floor_mq: 6 },
];
const mockReload = jest.fn();

jest.mock('@/hooks/useChatContext', () => ({
    useChatContext: () => ({
        userChatId: mockUserChatId,
        error: mockError,
        reload: mockReload,
        rooms: mockRooms,
        activeRoomId: null,
    }),
}));

let mockAssets: Array<{ id: string; type: 'image' | 'render'; url: string; title: string; timestamp: string; metadata: { roomId: string } }> = [
    { id: 'f1', type: 'image', url: 'https://example.com/1.jpg', title: 'Foto Bagno', timestamp: '2026-11-28', metadata: { roomId: 'bagno' } },
];
jest.mock('@/hooks/useHouseFiles', () => ({
    useHouseFiles: () => ({ assets: mockAssets, loaded: true, error: null }),
}));

let mockQuote: unknown = {
    doc_type: 'quote',
    project_id: 'chat-1',
    user_id: 'u1',
    quote_number: 'PRV-2026-0042',
    status: 'draft',
    delivery_status: 'none',
    items: [{ sku: 'B1', description: 'Piastrelle', unit: 'mq', qty: 6, unit_price: 0, total: 0, manual_override: false, room_id: 'bagno' }],
    rooms: [{ room_id: 'bagno', room_label: 'Bagno', room_type: 'bagno', floor_mq: 6, room_subtotal: 0 }],
    estimate: { precision: 82 },
    financials: { subtotal: 0, vat_rate: 0.22, vat_amount: 0, grand_total: 0 },
    media: [],
    search_keys: [],
    version: 1,
};

jest.mock('@/hooks/use-house-quote', () => ({
    useHouseQuote: () => ({ data: mockQuote, isLoading: false, error: null }),
    useQuoteHistory: () => ({ data: null, isLoading: false }),
}));

let mockProject: unknown = {
    session_id: 'chat-1',
    construction_details: {
        id: 'chat-1',
        footage_sqm: 85,
        property_type: 'apartment',
        address: { street: 'Via Appia Nuova 10', city: 'Roma', zip: '00183' },
        budget_cap: 45000,
    },
};
jest.mock('@/hooks/use-project', () => ({
    useProject: () => ({ data: mockProject, isLoading: false, error: null }),
}));

jest.mock('@/components/dashboard/SubmitQuoteDialog', () => ({
    SubmitQuoteDialog: () => null,
}));
jest.mock('@/components/ui/ScallopedPageTransition', () => ({
    ScallopedInlineLoader: () => <div data-testid="loader" />,
}));

beforeEach(() => {
    jest.clearAllMocks();
    mockView = null;
    mockUserChatId = 'chat-1';
    mockError = undefined;
    mockRooms = [{ room_id: 'bagno', label: 'Bagno', room_type: 'bagno', floor_mq: 6 }];
    mockAssets = [
        { id: 'f1', type: 'image', url: 'https://example.com/1.jpg', title: 'Foto Bagno', timestamp: '2026-11-28', metadata: { roomId: 'bagno' } },
    ];
    mockQuote = {
        doc_type: 'quote',
        project_id: 'chat-1',
        user_id: 'u1',
        quote_number: 'PRV-2026-0042',
        status: 'draft',
        delivery_status: 'none',
        items: [{ sku: 'B1', description: 'Piastrelle', unit: 'mq', qty: 6, unit_price: 0, total: 0, manual_override: false, room_id: 'bagno' }],
        rooms: [{ room_id: 'bagno', room_label: 'Bagno', room_type: 'bagno', floor_mq: 6, room_subtotal: 0 }],
        estimate: { precision: 82 },
        financials: { subtotal: 0, vat_rate: 0.22, vat_amount: 0, grand_total: 0 },
        media: [],
        search_keys: [],
        version: 1,
    };
    mockProject = {
        session_id: 'chat-1',
        construction_details: {
            id: 'chat-1',
            footage_sqm: 85,
            property_type: 'apartment',
            address: { street: 'Via Appia Nuova 10', city: 'Roma', zip: '00183' },
            budget_cap: 45000,
        },
    };
});

describe('HouseDashboard — single-page Overview', () => {
    it('renders single-page Overview without duplicate Media/Preventivo/Casa tablist', () => {
        render(<HouseDashboard />);

        expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
        expect(screen.getByRole('heading', { level: 1, name: 'Panoramica' })).toBeInTheDocument();
        expect(screen.getByRole('img', { name: 'Precisione della stima: 82%' })).toBeInTheDocument();
        expect(screen.getByText('Stanze e completezza')).toBeInTheDocument();
        expect(screen.getByText('Preventivo attivo')).toBeInTheDocument();
        expect(screen.getByText('Media della casa')).toBeInTheDocument();
        expect(screen.getByText('Dettagli immobile')).toBeInTheDocument();
    });

    it('renders brand-new empty account safely with zero NaN and actionable CTAs', () => {
        mockRooms = [];
        mockAssets = [];
        mockQuote = null;
        mockProject = { session_id: 'chat-1', construction_details: undefined };

        const { container } = render(<HouseDashboard />);

        expect(container.textContent).not.toContain('NaN');
        expect(screen.getByText('Precisione in calcolo')).toBeInTheDocument();
        expect(screen.getByText(/Racconta a SYD la prima stanza/i)).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Chiedilo in chat/i })).toBeInTheDocument();
    });

    it('redirects legacy ?view=media and ?view=quote to canonical routes', async () => {
        mockView = 'media';
        const { rerender } = render(<HouseDashboard />);
        await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/dashboard/gallery'));

        mockView = 'quote';
        rerender(<HouseDashboard />);
        await waitFor(() => expect(mockReplace).toHaveBeenCalledWith('/dashboard/quotes'));
    });

    it('opens HouseDetailsDrawer on legacy ?view=house and ignores unknown ?view= values', async () => {
        mockView = 'house';
        const { rerender } = render(<HouseDashboard />);
        await waitFor(() => expect(mockOpenHouseDetails).toHaveBeenCalledTimes(1));

        mockView = 'unknown';
        rerender(<HouseDashboard />);
        expect(mockReplace).not.toHaveBeenCalled();
        expect(screen.getByRole('heading', { level: 1, name: 'Panoramica' })).toBeInTheDocument();
    });

    it('delivers ?view=chat OPEN_CHAT exactly once under React.StrictMode with a later-sibling listener', async () => {
        mockView = 'chat';
        const onOpen = jest.fn();
        function LateChatListener() {
            useOpenChatEvents({ setIsOpen: (open) => { if (open) onOpen(); }, setInput: jest.fn() });
            return null;
        }

        render(
            <React.StrictMode>
                <HouseDashboard />
                <LateChatListener />
            </React.StrictMode>,
        );

        await waitFor(() => expect(onOpen).toHaveBeenCalledTimes(1));
        expect(openChat).toHaveBeenCalledTimes(1);
    });

    it('cancels the pending ?view=chat openChat() microtask if unmounted before it fires', async () => {
        mockView = 'chat';
        const { unmount } = render(<HouseDashboard />);
        unmount();
        await Promise.resolve();

        expect(openChat).not.toHaveBeenCalled();
    });

    it('waits for the user’s chat and shows retry on error', async () => {
        mockUserChatId = null;
        const { rerender } = render(<HouseDashboard />);
        expect(screen.getByTestId('loader')).toBeInTheDocument();

        mockError = new Error('Non riusciamo ad aprire la tua chat. Riprova.');
        rerender(<HouseDashboard />);
        expect(screen.getByRole('alert')).toHaveTextContent('Non riusciamo ad aprire la tua chat');
        await userEvent.click(screen.getByRole('button', { name: 'Riprova' }));
        expect(mockReload).toHaveBeenCalledTimes(1);
    });
});
