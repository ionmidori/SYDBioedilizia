/**
 * Under an enlarged render and under a reply that shows one, the client reads what the
 * quote covers. Never on thumbnails and never on the client's own photos.
 */
import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { AdvancedLightbox } from '@/components/gallery/AdvancedLightbox';
import { GalleryCard } from '../GalleryCard';
import { ImageLightbox } from '../ImageLightbox';
import { ToolStatus } from '../ToolStatus';

jest.mock('@/hooks/useMetadataEditor', () => ({
    useMetadataEditor: () => ({ updateMetadata: jest.fn(), isUpdating: false, error: null }),
}));

const BUCKET = 'https://storage.googleapis.com/chatbotluca-a8a73.firebasestorage.app';
const RENDER = `${BUCKET}/renders/s1/r.png?X-Goog-Signature=a`;
const PHOTO = `${BUCKET}/user-uploads/s1/p.jpg?X-Goog-Signature=a`;
const NOTE = 'Arredi ed elettrodomestici mostrati a scopo illustrativo: il preventivo copre esclusivamente le opere edili e impiantistiche.';

describe('the note on what the quote covers', () => {
    it('is under the render in the reply', () => {
        const tool = { toolCallId: 'c1', toolName: 'generate_render', state: 'result' as const, result: { status: 'success', imageUrl: RENDER } };
        render(<ToolStatus tool={tool} onImageClick={jest.fn()} />);
        expect(screen.getByText(NOTE)).toBeInTheDocument();
    });

    it('is on an enlarged render and not on an enlarged photo', () => {
        const { rerender } = render(<ImageLightbox imageUrl={RENDER} onClose={jest.fn()} />);
        expect(screen.getByText(NOTE)).toBeInTheDocument();

        rerender(<ImageLightbox imageUrl={PHOTO} onClose={jest.fn()} />);
        expect(screen.queryByText(NOTE)).not.toBeInTheDocument();
    });

    it('is on the enlarged render of the chat gallery, not on its thumbnails or photos', () => {
        const items = [
            { url: PHOTO, name: 'foto.jpg', type: 'image/jpeg' },
            { url: RENDER, name: 'render.png', type: 'image/png' },
        ];
        const { unmount } = render(<GalleryCard items={items} projectId="s1" />);
        expect(screen.queryByText(NOTE)).not.toBeInTheDocument();
        fireEvent.click(screen.getByAltText('render.png'));
        expect(screen.getByText(NOTE)).toBeInTheDocument();
        unmount();

        render(<GalleryCard items={items} projectId="s1" />);
        fireEvent.click(screen.getByAltText('foto.jpg'));
        expect(screen.queryByText(NOTE)).not.toBeInTheDocument();
    });

    it('follows the image shown in the full-screen gallery', () => {
        const images = [
            { id: 'r', url: 'https://example.test/r.png', type: 'render' },
            { id: 'p', url: 'https://example.test/p.png', type: 'image' },
        ];
        render(<AdvancedLightbox images={images} isOpen onClose={jest.fn()} />);
        expect(screen.getByText(NOTE)).toBeInTheDocument();

        fireEvent.click(screen.getByRole('button', { name: 'Immagine successiva' }));
        expect(screen.queryByText(NOTE)).not.toBeInTheDocument();

        fireEvent.click(screen.getByRole('button', { name: 'Immagine successiva' }));
        expect(screen.getByText(NOTE)).toBeInTheDocument();
    });
});
