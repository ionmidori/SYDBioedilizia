import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { FilePreviewItem } from '../FilePreviewItem';
import type { UploadItem } from '@/types/media';

jest.mock('next/image', () => ({
    __esModule: true,
    // eslint-disable-next-line @next/next/no-img-element
    default: ({ alt }: { alt: string }) => <img alt={alt} />,
}));

function item(overrides: Partial<UploadItem> = {}): UploadItem {
    return {
        id: 'u1',
        file: new File(['x'], 'clip.mp4', { type: 'video/mp4' }),
        previewUrl: 'blob:preview',
        progress: 0,
        status: 'error',
        ...overrides,
    };
}

describe('FilePreviewItem — failed upload', () => {
    it('shows a short label that fits the thumbnail, with the full reason on hover', () => {
        const reason = 'Hai raggiunto il limite giornaliero di caricamenti video. Riprova domani dopo le 09:10.';
        render(<FilePreviewItem item={item({ error: reason })} onRemove={jest.fn()} onRetry={jest.fn()} />);

        // The long reason is shown by ChatInput; a 10px label inside an 80px
        // thumbnail would clip it.
        const label = screen.getByText('Non riuscito');
        expect(label).toHaveAttribute('title', reason);
        expect(screen.queryByText(reason)).not.toBeInTheDocument();
    });

    it('offers a retry when trying again can help', async () => {
        const onRetry = jest.fn();
        render(<FilePreviewItem item={item({ error: 'Rete assente', retryable: true })} onRemove={jest.fn()} onRetry={onRetry} />);

        await userEvent.click(screen.getByRole('button', { name: /riprova/i }));

        expect(onRetry).toHaveBeenCalledWith('u1');
    });

    it('offers a retry by default, when the failure carries no hint', () => {
        render(<FilePreviewItem item={item({ error: 'boh' })} onRemove={jest.fn()} onRetry={jest.fn()} />);

        expect(screen.getByRole('button', { name: /riprova/i })).toBeInTheDocument();
    });

    it('hides the retry button when retrying cannot help (quota used up)', () => {
        render(
            <FilePreviewItem item={item({ error: 'Limite raggiunto', retryable: false })} onRemove={jest.fn()} onRetry={jest.fn()} />
        );

        expect(screen.queryByRole('button', { name: /riprova/i })).not.toBeInTheDocument();
        expect(screen.getByText('Non riuscito')).toBeInTheDocument();
    });

    it('shows the label for a failure without any text', () => {
        render(<FilePreviewItem item={item({ error: undefined })} onRemove={jest.fn()} />);

        expect(screen.getByText('Non riuscito')).not.toHaveAttribute('title');
    });

    it('shows no failure label for a healthy upload', () => {
        render(<FilePreviewItem item={item({ status: 'success', progress: 100 })} onRemove={jest.fn()} />);

        expect(screen.queryByText('Non riuscito')).not.toBeInTheDocument();
    });

    it('names the preparation of a video, which is not the compression of a photo', () => {
        const video = new File(['v'], 'cucina.mp4', { type: 'video/mp4' });
        render(<FilePreviewItem item={item({ file: video, status: 'compressing', error: undefined })} onRemove={jest.fn()} />);
        expect(screen.getByText('Preparo il video…')).toBeInTheDocument();
    });

    it('renders PDF document indicator and filename for application/pdf uploads', () => {
        const pdfItem = item({
            status: 'success',
            progress: 100,
            file: new File(['%PDF-1.7'], 'planimetria-casa.pdf', { type: 'application/pdf' }),
        });
        render(<FilePreviewItem item={pdfItem} onRemove={jest.fn()} />);

        expect(screen.getByTestId('pdf-preview')).toBeInTheDocument();
        expect(screen.getByText('planimetria-casa.pdf')).toBeInTheDocument();
    });

    it('gives remove and retry 24px targets with a focus ring and no transition-all (WCAG 2.5.8)', () => {
        render(
            <FilePreviewItem
                item={item({ error: 'Rete assente', retryable: true })}
                onRemove={jest.fn()}
                onRetry={jest.fn()}
            />
        );

        const previewRoot = screen.getByTestId('file-preview');
        expect(previewRoot.className).toContain('shrink-0');

        const removeBtn = screen.getByRole('button', { name: /rimuovi file/i });
        const retryBtn = screen.getByRole('button', { name: /riprova il caricamento/i });

        expect(removeBtn.className).toContain('focus-visible:ring-inset');
        for (const btn of [removeBtn, retryBtn]) {
            expect(btn).toHaveAttribute('type', 'button');
            expect(btn.className).toContain('w-6');
            expect(btn.className).toContain('h-6');
            expect(btn.className).toContain('focus-visible:outline-hidden');
            expect(btn.className).toContain('focus-visible:ring-2');
            expect(btn.className).not.toContain('transition-all');
        }
    });

    it('renders fallback icon instead of an empty <Image src=""> for rejected images', () => {
        const rejectedImage = item({
            status: 'error',
            retryable: false,
            previewUrl: '',
            error: 'Il file supera la dimensione massima consentita.',
            file: new File(['img'], 'enorme.jpg', { type: 'image/jpeg' }),
        });
        render(<FilePreviewItem item={rejectedImage} onRemove={jest.fn()} />);

        expect(screen.queryByRole('img')).not.toBeInTheDocument();
        expect(screen.getByText('Non riuscito')).toHaveAttribute(
            'title',
            'Il file supera la dimensione massima consentita.'
        );
    });
});
