import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { HouseMediaView } from '../HouseMediaView';
import type { MediaAsset } from '@/lib/media-utils';

const asset = (id: string, type: MediaAsset['type'], roomId: string | null): MediaAsset => ({
    id,
    type,
    url: `https://cdn/${id}`,
    title: id,
    timestamp: new Date(),
    metadata: { projectId: 'chat-1', roomId },
});

let mockSearchParams = new URLSearchParams();
const mockReplace = jest.fn((href: string) => {
    const [, query = ''] = href.split('?');
    mockSearchParams = new URLSearchParams(query);
});

jest.mock('next/navigation', () => ({
    useRouter: () => ({ replace: mockReplace }),
    usePathname: () => '/dashboard/gallery',
    useSearchParams: () => mockSearchParams,
}));

let mockFiles: { assets: MediaAsset[]; loaded: boolean; error: string | null };
jest.mock('@/hooks/useHouseFiles', () => ({ useHouseFiles: () => mockFiles }));
jest.mock('@/hooks/useChatContext', () => ({
    useChatContext: () => ({
        rooms: [
            { room_id: 'bagno', label: 'Bagno', room_type: 'bagno' },
            { room_id: 'cucina', label: 'Cucina', room_type: 'cucina' },
        ],
        activeRoomId: 'cucina',
    }),
}));
jest.mock('@/components/dashboard/AssetGallery', () => ({
    AssetGallery: ({ assets }: { assets: MediaAsset[] }) => (
        <ul data-testid="gallery">
            {assets.map((a) => (
                <li key={a.id}>{a.title}</li>
            ))}
        </ul>
    ),
}));
const MockUploader = jest.fn<React.ReactElement, [{ projectId: string; roomId?: string | null }]>(
    () => <div data-testid="uploader" />,
);
jest.mock('@/components/dashboard/FileUploader', () => ({
    FileUploader: (props: { projectId: string; roomId?: string | null }) => MockUploader(props),
}));
jest.mock('@/components/ui/responsive-drawer', () => ({
    ResponsiveDrawer: ({
        open,
        onOpenChange,
        title,
        children,
    }: {
        open: boolean;
        onOpenChange: (open: boolean) => void;
        title?: string;
        children: React.ReactNode;
    }) =>
        open ? (
            <div role="dialog" aria-label={title}>
                <button type="button" onClick={() => onOpenChange(false)}>
                    Chiudi
                </button>
                {children}
            </div>
        ) : null,
}));

const shown = () => screen.getAllByRole('listitem').map((li) => li.textContent);

beforeEach(() => {
    jest.clearAllMocks();
    mockSearchParams = new URLSearchParams();
    mockFiles = {
        loaded: true,
        error: null,
        assets: [
            asset('foto-bagno', 'image', 'bagno'),
            asset('render-bagno', 'render', 'bagno'),
            asset('foto-cucina', 'image', 'cucina'),
            asset('pianta', 'quote', null),
        ],
    };
});

describe('HouseMediaView (URL-synced Radix filters & ResponsiveDrawer upload)', () => {
    it('shows every file and lists every room in the Stanza dropdown', async () => {
        const user = userEvent.setup();
        render(<HouseMediaView chatId="chat-1" />);

        expect(shown()).toEqual(['foto-bagno', 'render-bagno', 'foto-cucina', 'pianta']);
        await user.click(screen.getByRole('button', { name: /Stanza/i }));
        for (const name of ['Tutte le stanze', 'Bagno', 'Cucina', 'Senza stanza']) {
            expect(await screen.findByRole('menuitemradio', { name: new RegExp(name) })).toBeInTheDocument();
        }
    });

    it('shows the files of one room via URL param', () => {
        mockSearchParams = new URLSearchParams('room=bagno');
        const { rerender } = render(<HouseMediaView chatId="chat-1" />);
        expect(shown()).toEqual(['foto-bagno', 'render-bagno']);

        mockSearchParams = new URLSearchParams('room=unfiled');
        rerender(<HouseMediaView chatId="chat-1" />);
        expect(shown()).toEqual(['pianta']);
    });

    it('combines the room with the kind of file', () => {
        mockSearchParams = new URLSearchParams('room=bagno&type=render');
        render(<HouseMediaView chatId="chat-1" />);

        expect(shown()).toEqual(['render-bagno']);
    });

    it('files an upload in the room on screen, else in the active room', async () => {
        const user = userEvent.setup();
        const { rerender } = render(<HouseMediaView chatId="chat-1" />);

        await user.click(screen.getByRole('button', { name: 'Carica file' }));
        expect(MockUploader.mock.calls.at(-1)?.[0]).toMatchObject({
            projectId: 'chat-1',
            roomId: 'cucina',
        });
        await user.click(screen.getByRole('button', { name: 'Chiudi' }));

        mockSearchParams = new URLSearchParams('room=bagno');
        rerender(<HouseMediaView chatId="chat-1" />);
        await user.click(screen.getByRole('button', { name: 'Carica file' }));
        expect(MockUploader.mock.calls.at(-1)?.[0]).toMatchObject({ roomId: 'bagno' });
    });

    it('files an upload from "Senza stanza" in no room', async () => {
        const user = userEvent.setup();
        mockSearchParams = new URLSearchParams('room=unfiled');
        render(<HouseMediaView chatId="chat-1" />);

        await user.click(screen.getByRole('button', { name: 'Carica file' }));
        expect(MockUploader.mock.calls.at(-1)?.[0]).toMatchObject({ roomId: null });
    });

    it('counts a file of a room the house no longer has as "Senza stanza"', async () => {
        const user = userEvent.setup();
        mockFiles.assets.push(asset('foto-studio', 'image', 'studio'));
        const { rerender } = render(<HouseMediaView chatId="chat-1" />);

        await user.click(screen.getByRole('button', { name: /Stanza/i }));
        const unfiledItem = await screen.findByRole('menuitemradio', { name: /Senza stanza/i });
        expect(unfiledItem).toHaveTextContent('2');
        await user.click(unfiledItem);

        rerender(<HouseMediaView chatId="chat-1" />);
        expect(shown()).toEqual(['pianta', 'foto-studio']);
    });

    it('says when there is nothing yet', () => {
        mockFiles = { loaded: true, error: null, assets: [] };
        render(<HouseMediaView chatId="chat-1" />);

        expect(screen.getByText(/Nessun file/)).toBeInTheDocument();
    });

    it('shows why the files cannot be read', () => {
        mockFiles = {
            loaded: true,
            error: 'Non hai i permessi per vedere i file della tua casa.',
            assets: [],
        };
        render(<HouseMediaView chatId="chat-1" />);

        expect(screen.getByRole('alert')).toHaveTextContent('Non hai i permessi');
    });

    it('opens the upload flow inside ResponsiveDrawer', async () => {
        const user = userEvent.setup();
        render(<HouseMediaView chatId="chat-1" />);

        await user.click(screen.getByRole('button', { name: 'Carica file' }));
        expect(screen.getByRole('dialog', { name: 'Carica file' })).toBeInTheDocument();
    });
});
