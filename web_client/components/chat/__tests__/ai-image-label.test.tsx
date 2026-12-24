/**
 * «Immagine generata con IA» on the renders the client sees (chat, galleries, enlarged view)
 * and never on the client's own photos.
 */
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { OverviewMediaCard } from '@/components/house/OverviewMediaCard';
import { AdvancedLightbox } from '@/components/gallery/AdvancedLightbox';
import { GalleryTile } from '@/components/gallery/GalleryTile';
import { GalleryCard } from '../GalleryCard';
import { ImageLightbox } from '../ImageLightbox';
import { ToolStatus } from '../ToolStatus';

jest.mock('@/hooks/useMetadataEditor', () => ({
    useMetadataEditor: () => ({ updateMetadata: jest.fn(), isUpdating: false, error: null }),
}));

jest.mock('next/navigation', () => ({ useRouter: () => ({ push: jest.fn() }) }));
jest.mock('@/components/dashboard/DashboardDrawerContext', () => ({ useDashboardDrawers: () => ({ openUpload: jest.fn() }) }));

const BUCKET = 'https://storage.googleapis.com/chatbotluca-a8a73.firebasestorage.app';
const RENDER = `${BUCKET}/renders/s1/r.png?X-Goog-Signature=a`;
const PHOTO = `${BUCKET}/user-uploads/s1/p.jpg?X-Goog-Signature=a`;
const LABEL = 'Immagine generata con IA';

describe('the AI label on images', () => {
    it('is on the render in the chat', () => {
        const tool = { toolCallId: 'c1', toolName: 'generate_render', state: 'result' as const, result: { status: 'success', imageUrl: RENDER } };
        render(<ToolStatus tool={tool} onImageClick={jest.fn()} />);
        expect(screen.getByText(LABEL)).toBeInTheDocument();
    });

    it('is on an enlarged render and not on an enlarged photo', () => {
        const { rerender } = render(<ImageLightbox imageUrl={RENDER} onClose={jest.fn()} />);
        expect(screen.getByText(LABEL)).toBeInTheDocument();

        rerender(<ImageLightbox imageUrl={PHOTO} onClose={jest.fn()} />);
        expect(screen.queryByText(LABEL)).not.toBeInTheDocument();
    });

    it('is on the renders of the chat gallery, small and enlarged', () => {
        const items = [
            { url: PHOTO, name: 'foto.jpg', type: 'image/jpeg' },
            { url: RENDER, name: 'render.png', type: 'image/png' },
        ];
        render(<GalleryCard items={items} projectId="s1" />);
        expect(screen.getAllByText(LABEL)).toHaveLength(1);

        fireEvent.click(screen.getByAltText('foto.jpg'));
        expect(screen.getAllByText(LABEL)).toHaveLength(1);
        fireEvent.click(screen.getAllByAltText('render.png')[0]);
        expect(screen.getAllByText(LABEL)).toHaveLength(2);
    });

    it('is on the renders of the house gallery', () => {
        const tile = (type: 'image' | 'render') => (
            <GalleryTile item={{ id: type, url: `https://example.test/${type}.png`, type }} index={0} onOpen={jest.fn()} />
        );
        const { rerender } = render(tile('render'));
        expect(screen.getByText(LABEL)).toBeInTheDocument();

        rerender(tile('image'));
        expect(screen.queryByText(LABEL)).not.toBeInTheDocument();
    });

    it('is on the renders of the house overview', () => {
        const asset = (type: 'image' | 'render') => ({ id: type, type, url: `https://example.test/${type}.png`, timestamp: '2026-12-24' });
        const { rerender } = render(<OverviewMediaCard assets={[asset('render')]} rooms={[]} />);
        expect(screen.getByText(LABEL)).toBeInTheDocument();

        rerender(<OverviewMediaCard assets={[asset('image')]} rooms={[]} />);
        expect(screen.queryByText(LABEL)).not.toBeInTheDocument();
    });

    it('follows the image shown in the full-screen gallery', () => {
        const images = [
            { id: 'r', url: 'https://example.test/r.png', type: 'render' },
            { id: 'p', url: 'https://example.test/p.png', type: 'image' },
        ];
        render(<AdvancedLightbox images={images} isOpen onClose={jest.fn()} />);
        expect(screen.getByText(LABEL)).toBeInTheDocument();

        fireEvent.click(screen.getByRole('button', { name: 'Immagine successiva' }));
        expect(screen.queryByText(LABEL)).not.toBeInTheDocument();
    });
});
