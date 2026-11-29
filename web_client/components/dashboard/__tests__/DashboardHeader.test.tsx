import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { DashboardHeader } from '../DashboardHeader';

const mockPush = jest.fn();
let mockPathname = '/dashboard';

jest.mock('next/navigation', () => ({
    usePathname: () => mockPathname,
    useRouter: () => ({ push: mockPush }),
    useSearchParams: () => new URLSearchParams(),
}));

jest.mock('@/components/brand/BrandLogo', () => ({
    BrandLogo: () => <span data-testid="brand-logo" />,
}));

const mockLogout = jest.fn();
jest.mock('@/hooks/useAuth', () => ({
    useAuth: () => ({
        user: { uid: 'u1', displayName: 'Ada', email: 'ada@example.com' },
        logout: mockLogout,
    }),
}));

const mockOpenHouseDetails = jest.fn();
const mockOpenUpload = jest.fn();
jest.mock('@/components/dashboard/DashboardDrawerContext', () => ({
    useDashboardDrawers: () => ({
        openHouseDetails: mockOpenHouseDetails,
        openUpload: mockOpenUpload,
    }),
}));

jest.mock('@/hooks/useChatContext', () => ({
    useChatContext: () => ({
        userChatId: 'chat-1',
        rooms: [{ room_id: 'bagno', label: 'Bagno' }],
    }),
}));

jest.mock('@/hooks/useHouseFiles', () => ({
    useHouseFiles: () => ({
        assets: [{ id: 'a1' }, { id: 'a2' }],
        loaded: true,
        error: null,
    }),
}));

jest.mock('@/hooks/use-house-quote', () => ({
    useHouseQuote: () => ({
        data: { id: 'q1', status: 'draft', items: [{ id: 'i1' }] },
    }),
}));

jest.mock('@/hooks/use-quotes', () => ({
    useQuotes: () => ({ data: [] }),
}));

jest.mock('@/hooks/use-project', () => ({
    useProject: () => ({
        data: {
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
});

describe('DashboardHeader — Mobile 3 Top Segmented Control', () => {
    it('links the enlarged brand mark to the main site (/)', () => {
        render(<DashboardHeader />);

        const brandLink = screen.getByRole('link', { name: /Torna al sito principale/i });
        expect(brandLink).toHaveAttribute('href', '/');
    });

    it('renders Menu Radix dropdown with Dettagli immobile, Profilo e Sicurezza, Carica media, Torna al sito, Esci', async () => {
        const user = userEvent.setup();
        render(<DashboardHeader />);

        const menuButton = screen.getByRole('button', { name: /Menu/i });
        expect(menuButton).toHaveClass('min-h-11', 'touch-manipulation', 'select-none');
        await user.click(menuButton);

        expect(await screen.findByRole('menuitem', { name: /Dettagli immobile/i })).toBeInTheDocument();
        expect(screen.getByRole('menuitem', { name: /Profilo e Sicurezza/i })).toHaveAttribute('href', '/dashboard/profile');
        expect(screen.getByRole('menuitem', { name: /Carica media/i })).toBeInTheDocument();
        expect(screen.getByRole('menuitem', { name: /Torna al sito/i })).toHaveAttribute('href', '/');

        await user.click(screen.getByRole('menuitem', { name: /Dettagli immobile/i }));
        expect(mockOpenHouseDetails).toHaveBeenCalledTimes(1);
    });

    it('renders 3-item Top Segmented Control with pure CSS translateX thumb and zero legacy PaneIndicator buttons', () => {
        const { rerender } = render(<DashboardHeader />);

        const nav = screen.getByRole('navigation', { name: 'Sezioni area clienti' });
        expect(nav).toBeInTheDocument();

        const overviewTab = screen.getByRole('link', { name: /Panoramica/i });
        const mediaTab = screen.getByRole('link', { name: /Media/i });
        const quotesTab = screen.getByRole('link', { name: /Preventivi/i });

        expect(overviewTab).toHaveAttribute('href', '/dashboard');
        expect(overviewTab).toHaveAttribute('aria-current', 'page');
        expect(overviewTab).toHaveClass('min-h-11', 'touch-manipulation', 'select-none');
        expect(mediaTab).toHaveClass('min-h-11', 'touch-manipulation', 'select-none');
        expect(quotesTab).toHaveClass('min-h-11', 'touch-manipulation', 'select-none');

        const indicator = screen.getByTestId('mobile-segmented-indicator');
        expect(indicator).toHaveStyle({ transform: 'translateX(0%)' });

        // Zero legacy PaneIndicator buttons
        expect(screen.queryByRole('button', { name: /^Vai a / })).not.toBeInTheDocument();

        // Switching route moves CSS translateX thumb to 100% (Media) and 200% (Preventivi)
        mockPathname = '/dashboard/gallery';
        rerender(<DashboardHeader />);
        expect(screen.getByRole('link', { name: /Media/i })).toHaveAttribute('aria-current', 'page');
        expect(screen.getByTestId('mobile-segmented-indicator')).toHaveStyle({ transform: 'translateX(100%)' });

        mockPathname = '/dashboard/quotes';
        rerender(<DashboardHeader />);
        expect(screen.getByRole('link', { name: /Preventivi/i })).toHaveAttribute('aria-current', 'page');
        expect(screen.getByTestId('mobile-segmented-indicator')).toHaveStyle({ transform: 'translateX(200%)' });
    });

    it('hides segmented control on /dashboard/profile and shows Torna alla Panoramica link', () => {
        mockPathname = '/dashboard/profile';
        render(<DashboardHeader />);

        expect(screen.queryByRole('navigation', { name: 'Sezioni area clienti' })).not.toBeInTheDocument();
        const backLink = screen.getByRole('link', { name: /Torna alla Panoramica/i });
        expect(backLink).toHaveAttribute('href', '/dashboard');
        expect(backLink).toHaveClass('min-h-11', 'touch-manipulation', 'select-none');
    });
});
