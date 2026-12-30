import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { AdvancedLightbox } from '../AdvancedLightbox';

const mockZoomIn = jest.fn();
const mockZoomOut = jest.fn();
const mockResetTransform = jest.fn();

jest.mock('react-zoom-pan-pinch', () => ({
    TransformWrapper: ({ children }: { children: (api: Record<string, jest.Mock>) => React.ReactNode }) => (
        <div data-testid="zoom-wrapper">
            {children({ zoomIn: mockZoomIn, zoomOut: mockZoomOut, resetTransform: mockResetTransform })}
        </div>
    ),
    TransformComponent: ({ children }: { children: React.ReactNode }) => (
        <div data-testid="zoom-component">{children}</div>
    ),
}));

const VIDEO_ITEM = {
    id: 'vid-1',
    url: 'https://storage.example.test/sopralluogo.mp4',
    title: 'Sopralluogo cucina',
    type: 'video',
};

const PDF_ITEM = {
    id: 'pdf-1',
    url: 'https://storage.example.test/planimetria.pdf',
    title: 'Planimetria.pdf',
    type: 'quote',
};

const IMAGE_ITEM = {
    id: 'img-1',
    url: 'https://storage.example.test/cucina.jpg',
    title: 'Cucina',
    type: 'image',
};

describe('AdvancedLightbox media rendering', () => {
    it('renders videos outside the zoom wrapper with native controls and playsInline', () => {
        render(<AdvancedLightbox images={[VIDEO_ITEM]} isOpen onClose={jest.fn()} onDelete={jest.fn()} />);

        const video = screen.getByLabelText('Video: Sopralluogo cucina') as HTMLVideoElement;
        expect(video.tagName).toBe('VIDEO');
        expect(video).toHaveAttribute('src', VIDEO_ITEM.url);
        expect(video).toHaveAttribute('controls');
        expect(video).toHaveAttribute('playsinline');
        expect(video).toHaveAttribute('preload', 'metadata');
        expect(screen.queryByTestId('zoom-wrapper')).not.toBeInTheDocument();
        expect(screen.queryByRole('img')).not.toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Aumenta zoom' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Scarica video' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Elimina video' })).toBeInTheDocument();
    });

    it('renders PDF quotes as a document panel with an open/download link and no img/video', () => {
        render(<AdvancedLightbox images={[PDF_ITEM]} isOpen onClose={jest.fn()} onDelete={jest.fn()} />);

        const link = screen.getByRole('link', { name: 'Apri o scarica' });
        expect(link).toHaveAttribute('href', PDF_ITEM.url);
        expect(link).toHaveAttribute('target', '_blank');
        expect(link).toHaveAttribute('rel', 'noopener noreferrer');
        expect(screen.getByText('Documento PDF')).toBeInTheDocument();
        expect(screen.queryByTestId('zoom-wrapper')).not.toBeInTheDocument();
        expect(screen.queryByRole('img')).not.toBeInTheDocument();
        expect(document.querySelector('video')).toBeNull();
        expect(screen.queryByRole('button', { name: 'Aumenta zoom' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Scarica documento' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Elimina documento' })).toBeInTheDocument();
    });

    it('keeps images inside the zoom wrapper with zoom controls', () => {
        render(<AdvancedLightbox images={[IMAGE_ITEM]} isOpen onClose={jest.fn()} onDelete={jest.fn()} />);

        const img = screen.getByRole('img', { name: 'Cucina' });
        expect(screen.getByTestId('zoom-wrapper')).toContainElement(img);
        expect(screen.getByRole('button', { name: 'Aumenta zoom' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Scarica immagine' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Elimina immagine' })).toBeInTheDocument();
    });

    it('switches cleanly between video, PDF, and image via navigation arrows', () => {
        render(
            <AdvancedLightbox
                images={[VIDEO_ITEM, PDF_ITEM, IMAGE_ITEM]}
                isOpen
                onClose={jest.fn()}
            />
        );

        expect(screen.getByLabelText('Video: Sopralluogo cucina')).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'Immagine successiva' }));
        expect(screen.getByRole('link', { name: 'Apri o scarica' })).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: 'Immagine successiva' }));
        expect(screen.getByTestId('zoom-wrapper')).toContainElement(screen.getByRole('img', { name: 'Cucina' }));
    });

    it('lets focused video elements handle arrow keys without changing slide', () => {
        render(
            <AdvancedLightbox
                images={[VIDEO_ITEM, IMAGE_ITEM]}
                isOpen
                onClose={jest.fn()}
            />
        );

        const video = screen.getByLabelText('Video: Sopralluogo cucina');
        fireEvent.keyDown(video, { key: 'ArrowRight' });
        expect(screen.getByLabelText('Video: Sopralluogo cucina')).toBeInTheDocument();
        expect(screen.queryByRole('img')).not.toBeInTheDocument();

        fireEvent.keyDown(window, { key: '+' });
        fireEvent.keyDown(window, { key: '-' });
        fireEvent.keyDown(window, { key: '0' });
        expect(mockZoomIn).not.toHaveBeenCalled();
        expect(mockZoomOut).not.toHaveBeenCalled();
        expect(mockResetTransform).not.toHaveBeenCalled();
    });

    it('falls back to window.open with noopener,noreferrer when download fetch fails', async () => {
        const openSpy = jest.spyOn(window, 'open').mockImplementation(() => null);
        const origFetch = global.fetch;
        global.fetch = jest.fn().mockRejectedValue(new Error('CORS'));

        try {
            render(<AdvancedLightbox images={[PDF_ITEM]} isOpen onClose={jest.fn()} />);
            fireEvent.click(screen.getByRole('button', { name: 'Scarica documento' }));
            await screen.findByText('Documento PDF');
            await new Promise((r) => setTimeout(r, 0));
            expect(openSpy).toHaveBeenCalledWith(PDF_ITEM.url, '_blank', 'noopener,noreferrer');
        } finally {
            global.fetch = origFetch;
            openSpy.mockRestore();
        }
    });

    it('blocks unsafe non-https URLs in video and PDF views', () => {
        const unsafeVideo = { id: 'bad-v', url: 'javascript:alert(1)', title: 'Bad', type: 'video' };
        const unsafePdf = { id: 'bad-p', url: 'javascript:alert(1)', title: 'Bad.pdf', type: 'quote' };
        render(<AdvancedLightbox images={[unsafeVideo, unsafePdf]} isOpen onClose={jest.fn()} />);

        expect(document.querySelector('video')).toBeNull();
        expect(screen.getByText('Video non disponibile.')).toBeInTheDocument();

        fireEvent.click(screen.getByRole('button', { name: 'Immagine successiva' }));
        expect(screen.queryByRole('link', { name: 'Apri o scarica' })).not.toBeInTheDocument();
        expect(screen.getByText('Documento non disponibile.')).toBeInTheDocument();
    });

    it('updates displayed item when initialIndex changes on reopen', () => {
        const { rerender } = render(
            <AdvancedLightbox images={[VIDEO_ITEM, PDF_ITEM, IMAGE_ITEM]} initialIndex={0} isOpen={false} onClose={jest.fn()} />
        );

        rerender(
            <AdvancedLightbox images={[VIDEO_ITEM, PDF_ITEM, IMAGE_ITEM]} initialIndex={2} isOpen onClose={jest.fn()} />
        );
        expect(screen.getByRole('img', { name: 'Cucina' })).toBeInTheDocument();
    });
});
