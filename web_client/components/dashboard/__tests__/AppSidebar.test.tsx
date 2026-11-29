import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { AppSidebar } from '../AppSidebar';

const mockPush = jest.fn();
let mockPathname = '/dashboard';

jest.mock('next/navigation', () => ({
    usePathname: () => mockPathname,
    useRouter: () => ({ push: mockPush }),
    useSearchParams: () => ({ get: () => null }),
}));

const mockLogout = jest.fn();
jest.mock('@/hooks/useAuth', () => ({
    useAuth: () => ({
        user: { uid: 'u1', displayName: 'Ada Lovelace', email: 'ada@example.com', photoURL: null },
        logout: mockLogout,
    }),
}));

let mockSidebarState = {
    state: 'expanded' as 'expanded' | 'collapsed',
    open: true,
    toggleSidebar: jest.fn(),
    isMobile: false,
    openMobile: false,
    setOpenMobile: jest.fn(),
};

jest.mock('@/components/dashboard/SidebarProvider', () => ({
    useSidebar: () => mockSidebarState,
}));

const mockOpenRoom = jest.fn();
const mockOpenHouseDetails = jest.fn();
const mockOpenUpload = jest.fn();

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

jest.mock('@/hooks/useChatContext', () => ({
    useChatContext: () => ({
        userChatId: 'chat-1',
        rooms: [
            { room_id: 'bagno', label: 'Bagno', has_photo: true, floor_mq: 8, open_questions: [] },
            { room_id: 'cucina', label: 'Cucina', has_photo: false, floor_mq: null, open_questions: ['Dimensioni?'] },
        ],
    }),
}));

jest.mock('@/hooks/useHouseFiles', () => ({
    useHouseFiles: () => ({
        assets: [
            { id: 'a1', type: 'image', url: '/1.jpg', metadata: { roomId: 'bagno' } },
            { id: 'a2', type: 'render', url: '/2.jpg', metadata: { roomId: 'bagno' } },
            { id: 'a3', type: 'image', url: '/3.jpg', metadata: { roomId: null } },
        ],
        loaded: true,
        error: null,
    }),
}));

jest.mock('@/hooks/use-house-quote', () => ({
    useHouseQuote: () => ({
        data: {
            id: 'q1',
            status: 'draft',
            items: [{ id: 'i1', room_id: 'bagno', description: 'Piastrelle' }],
            sent_at: null,
        },
    }),
    useQuoteHistory: () => ({ data: null }),
}));

jest.mock('@/hooks/use-quotes', () => ({
    useQuotes: () => ({
        data: [
            { id: 'q1', project_id: 'chat-1', status: 'draft' },
            { id: 'q2', project_id: 'other-project', status: 'approved' },
        ],
    }),
}));

jest.mock('@/hooks/use-project', () => ({
    useProject: () => ({
        data: {
            id: 'chat-1',
            construction_details: {
                address: { street: 'Via Roma 12' },
                footage_sqm: 85,
            },
        },
    }),
}));

beforeEach(() => {
    jest.clearAllMocks();
    mockPathname = '/dashboard';
    mockSidebarState = {
        state: 'expanded',
        open: true,
        toggleSidebar: jest.fn(),
        isMobile: false,
        openMobile: false,
        setOpenMobile: jest.fn(),
    };
});

describe('AppSidebar — Desktop Modello B', () => {
    it('links the enlarged brand mark to the main site (/)', () => {
        render(<AppSidebar />);

        const brandLink = screen.getByRole('link', { name: /Torna al sito principale/i });
        expect(brandLink).toHaveAttribute('href', '/');
    });

    it('renders Panoramica, Media e Render with badge, Preventivi with deduplicated badge & draft indicator, and Dettagli immobile', async () => {
        const user = userEvent.setup();
        render(<AppSidebar />);

        const overviewLink = screen.getByRole('link', { name: /Panoramica/i });
        expect(overviewLink).toHaveAttribute('href', '/dashboard');
        expect(overviewLink).toHaveAttribute('aria-current', 'page');

        const galleryLink = screen.getByRole('link', { name: /Media e Render/i });
        expect(galleryLink).toHaveAttribute('href', '/dashboard/gallery');
        expect(galleryLink).toHaveTextContent('3');

        const quotesLink = screen.getByRole('link', { name: /Preventivi/i });
        expect(quotesLink).toHaveAttribute('href', '/dashboard/quotes');
        // Deduplicated count: 1 (house draft with items) + 1 (other-project approved) = 2
        expect(quotesLink).toHaveTextContent('2');
        expect(screen.getByTestId('sidebar-draft-indicator')).toBeInTheDocument();

        const detailsButton = screen.getByRole('button', { name: /Dettagli immobile/i });
        await user.click(detailsButton);
        expect(mockOpenHouseDetails).toHaveBeenCalledTimes(1);
    });

    it('renders detected rooms and calls openRoom on /dashboard or navigates to gallery filter on /dashboard/gallery', async () => {
        const user = userEvent.setup();
        const { rerender } = render(<AppSidebar />);

        const bagnoBtn = screen.getByRole('button', { name: /Bagno/i });
        expect(screen.getByRole('button', { name: /Cucina/i })).toBeInTheDocument();

        await user.click(bagnoBtn);
        expect(mockOpenRoom).toHaveBeenCalledWith('bagno');
        expect(mockPush).not.toHaveBeenCalled();

        mockPathname = '/dashboard/gallery';
        rerender(<AppSidebar />);

        await user.click(screen.getByRole('button', { name: /Bagno/i }));
        expect(mockPush).toHaveBeenCalledWith('/dashboard/gallery?room=bagno');
    });

    it('renders bottom Account Radix dropdown with profile, house details, site link, and logout', async () => {
        const user = userEvent.setup();
        render(<AppSidebar />);

        const accountTrigger = screen.getByRole('button', { name: /Ada Lovelace/i });
        await user.click(accountTrigger);

        const profileItem = await screen.findByRole('menuitem', { name: /Profilo e Sicurezza/i });
        expect(profileItem).toHaveAttribute('href', '/dashboard/profile');

        const detailsItem = screen.getByRole('menuitem', { name: /Dettagli immobile/i });
        expect(detailsItem).toBeInTheDocument();

        const siteItem = screen.getByRole('menuitem', { name: /Torna al sito/i });
        expect(siteItem).toHaveAttribute('href', '/');

        const logoutItem = screen.getByRole('menuitem', { name: /Esci/i });
        await user.click(logoutItem);
        expect(mockLogout).toHaveBeenCalledTimes(1);
    });

    it('never renders legacy mobile trigger notch or mobile drawer backdrop', () => {
        mockSidebarState.isMobile = true;
        mockSidebarState.openMobile = true;

        render(<AppSidebar />);

        expect(screen.queryByRole('button', { name: 'Toggle sidebar' })).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Chiudi menu laterale' })).not.toBeInTheDocument();
    });
});
