import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import GalleryPage from '../page';
import type { MediaAsset } from '@/lib/media-utils';

const mockPush = jest.fn();
const mockReplace = jest.fn();
let mockSearchParams = new URLSearchParams();

jest.mock('next/navigation', () => ({
    useRouter: () => ({ push: mockPush, replace: mockReplace }),
    usePathname: () => '/dashboard/gallery',
    useSearchParams: () => mockSearchParams,
}));

let mockUserChatId: string | null = 'chat-1';
let mockError: Error | undefined;
jest.mock('@/hooks/useChatContext', () => ({
    useChatContext: () => ({
        userChatId: mockUserChatId,
        activeRoomId: null,
        rooms: [
            { room_id: 'bagno', label: 'Bagno', has_photo: true },
            { room_id: 'cucina', label: 'Cucina', has_photo: true },
        ],
        error: mockError,
        reload: jest.fn(),
    }),
}));

const MOCK_ASSETS: MediaAsset[] = [
    {
        id: 'a1',
        type: 'image',
        url: '/photo-bagno.jpg',
        title: 'Foto Bagno',
        createdAt: new Date('2026-01-01'),
        metadata: { roomId: 'bagno' },
    },
    {
        id: 'a2',
        type: 'render',
        url: '/render-bagno.jpg',
        title: 'Render Bagno',
        createdAt: new Date('2026-01-02'),
        metadata: { roomId: 'bagno' },
    },
    {
        id: 'a3',
        type: 'image',
        url: '/photo-cucina.jpg',
        title: 'Foto Cucina',
        createdAt: new Date('2026-01-03'),
        metadata: { roomId: 'cucina' },
    },
    {
        id: 'a4',
        type: 'quote',
        url: '/doc.pdf',
        title: 'Planimetria',
        createdAt: new Date('2026-01-04'),
        metadata: { roomId: null },
    },
];

jest.mock('@/hooks/useHouseFiles', () => ({
    useHouseFiles: () => ({
        assets: MOCK_ASSETS,
        loaded: true,
        error: null,
    }),
}));

jest.mock('@/components/dashboard/AssetGallery', () => ({
    AssetGallery: ({ assets }: { assets: MediaAsset[] }) => (
        <div data-testid="asset-gallery" data-count={assets.length}>
            {assets.map((a) => (
                <span key={a.id}>{a.title}</span>
            ))}
        </div>
    ),
}));

jest.mock('@/components/dashboard/FileUploader', () => ({
    FileUploader: () => <div data-testid="file-uploader" />,
}));

jest.mock('@/components/ui/responsive-drawer', () => ({
    ResponsiveDrawer: ({ open, children }: { open: boolean; children: React.ReactNode }) =>
        open ? <div data-testid="upload-drawer">{children}</div> : null,
}));

jest.mock('@/components/ui/ScallopedPageTransition', () => ({
    ScallopedInlineLoader: () => <div data-testid="loader" />,
}));

beforeEach(() => {
    jest.clearAllMocks();
    mockUserChatId = 'chat-1';
    mockError = undefined;
    mockSearchParams = new URLSearchParams();
});

describe('/dashboard/gallery — URL-synced Radix dropdown filters & MediaDistributionBar', () => {
    it('renders Stanza and Tipo Radix dropdown triggers and syncs room filter to URL', async () => {
        const user = userEvent.setup();
        render(<GalleryPage />);

        const stanzaTrigger = screen.getByRole('button', { name: /Stanza/i });
        expect(stanzaTrigger).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /Tipo/i })).toBeInTheDocument();
        expect(screen.getByTestId('asset-gallery')).toHaveAttribute('data-count', '4');

        await user.click(stanzaTrigger);
        const bagnoItem = await screen.findByRole('menuitemradio', { name: /Bagno/i });
        await user.click(bagnoItem);

        expect(mockReplace).toHaveBeenCalledWith('/dashboard/gallery?room=bagno', { scroll: false });
    });

    it('filters by URL params, syncs MediaDistributionBar click, and shows removable chips + Reset filtri', async () => {
        const user = userEvent.setup();
        mockSearchParams = new URLSearchParams('room=bagno');
        const { rerender } = render(<GalleryPage />);

        expect(screen.getByTestId('asset-gallery')).toHaveAttribute('data-count', '2');
        expect(screen.getByText('Foto Bagno')).toBeInTheDocument();
        expect(screen.getByText('Render Bagno')).toBeInTheDocument();
        expect(screen.queryByText('Foto Cucina')).not.toBeInTheDocument();

        // Click Render 3D in MediaDistributionBar
        const renderBarBtn = screen.getByRole('button', { name: /Render 3D/i });
        await user.click(renderBarBtn);
        expect(mockReplace).toHaveBeenCalledWith('/dashboard/gallery?room=bagno&type=render', {
            scroll: false,
        });

        // Apply both filters in URL and check removable chips + Reset filtri
        mockSearchParams = new URLSearchParams('room=bagno&type=render');
        rerender(<GalleryPage />);
        expect(screen.getByTestId('asset-gallery')).toHaveAttribute('data-count', '1');
        expect(screen.getByText('Render Bagno')).toBeInTheDocument();

        const resetBtn = screen.getByRole('button', { name: /Reset filtri/i });
        await user.click(resetBtn);
        expect(mockReplace).toHaveBeenCalledWith('/dashboard/gallery', { scroll: false });
    });

    it('falls back cleanly to showing all assets on invalid, stale, or prototype-key query params', () => {
        mockSearchParams = new URLSearchParams('room=deleted-room&type=toString');
        render(<GalleryPage />);

        expect(screen.getByTestId('asset-gallery')).toHaveAttribute('data-count', '4');
        expect(screen.queryByRole('button', { name: /Reset filtri/i })).not.toBeInTheDocument();
    });

    it('shows alert when user chat cannot be loaded', () => {
        mockUserChatId = null;
        mockError = new Error('Non riusciamo ad aprire la tua chat. Riprova.');
        render(<GalleryPage />);

        expect(screen.getByRole('alert')).toHaveTextContent('Non riusciamo ad aprire la tua chat');
        expect(screen.queryByTestId('loader')).not.toBeInTheDocument();
    });
});
