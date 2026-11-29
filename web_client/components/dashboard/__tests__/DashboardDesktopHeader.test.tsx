import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { DashboardDesktopHeader } from '../DashboardDesktopHeader';

let mockPathname = '/dashboard';
let mockSearchParams = new URLSearchParams();

jest.mock('next/navigation', () => ({
    usePathname: () => mockPathname,
    useSearchParams: () => mockSearchParams,
}));

const mockOpenUpload = jest.fn();
jest.mock('@/components/dashboard/DashboardDrawerContext', () => ({
    useDashboardDrawers: () => ({
        openUpload: mockOpenUpload,
    }),
}));

const mockOpenChat = jest.fn();
jest.mock('@/lib/chat-events', () => ({
    openChat: (...args: unknown[]) => mockOpenChat(...args),
}));

jest.mock('@/hooks/useChatContext', () => ({
    useChatContext: () => ({
        rooms: [
            { room_id: 'bagno', label: 'Bagno' },
            { room_id: 'cucina', label: 'Cucina' },
        ],
    }),
}));

beforeEach(() => {
    jest.clearAllMocks();
    mockPathname = '/dashboard';
    mockSearchParams = new URLSearchParams();
});

describe('DashboardDesktopHeader', () => {
    it('renders semantic breadcrumb for /dashboard and gallery room filter', () => {
        const { rerender } = render(<DashboardDesktopHeader />);

        const nav = screen.getByRole('navigation', { name: 'Breadcrumb' });
        expect(nav).toHaveTextContent('Area Clienti');
        expect(nav).toHaveTextContent('Panoramica');

        mockPathname = '/dashboard/gallery';
        mockSearchParams = new URLSearchParams('room=bagno');
        rerender(<DashboardDesktopHeader />);

        const updatedNav = screen.getByRole('navigation', { name: 'Breadcrumb' });
        expect(updatedNav).toHaveTextContent('Area Clienti');
        expect(updatedNav).toHaveTextContent('Media e Render');
        expect(updatedNav).toHaveTextContent('Bagno');
    });

    it('triggers openUpload on Carica media and openChat on Chiedi a SYD', async () => {
        const user = userEvent.setup();
        render(<DashboardDesktopHeader />);

        await user.click(screen.getByRole('button', { name: /Carica media/i }));
        expect(mockOpenUpload).toHaveBeenCalledTimes(1);

        await user.click(screen.getByRole('button', { name: /Chiedi a SYD/i }));
        expect(mockOpenChat).toHaveBeenCalledTimes(1);
    });
});
