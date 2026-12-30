import { act, render, screen, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RefObject } from 'react';
import { ChatInput } from '../ChatInput';
import type {
    UseVoiceDictationOptions,
    UseVoiceDictationResult,
} from '@/hooks/useVoiceDictation';
import type { UploadItem } from '@/types/media';
import type { VideoTrimmerProps } from '../VideoTrimmer';


// Mock Lucide React (all icons used by ChatInput)
jest.mock('lucide-react', () => ({
    Send: () => <div data-testid="icon-send" />,
    Paperclip: () => <div data-testid="icon-paperclip" />,
    Loader2: () => <div data-testid="icon-loader" />,
    FileVideo: () => <div data-testid="icon-file-video" />,
    X: () => <div data-testid="icon-x" />,
    Scissors: () => <div data-testid="icon-scissors" />,
    Camera: () => <div data-testid="icon-camera" />,
    Image: () => <div data-testid="icon-image" />,
    Video: () => <div data-testid="icon-video" />,
    FileText: () => <div data-testid="icon-file-text" />,
    Mic: () => <div data-testid="icon-mic" />,
    Square: () => <div data-testid="icon-square" />,
    ChevronUp: () => <div data-testid="icon-chevron-up" />,
    ChevronDown: () => <div data-testid="icon-chevron-down" />,
    Plus: () => <div data-testid="icon-plus" />,
    Sparkles: () => <div data-testid="icon-sparkles" />,
    Cloud: () => <div data-testid="icon-cloud" />,
    AlertCircle: () => <div data-testid="icon-alert-circle" />,
    RefreshCw: () => <div data-testid="icon-refresh" />,
}));

let mockHoldExitingChildren = false;

// Mock framer-motion
jest.mock('framer-motion', () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const ReactActual = require('react') as typeof import('react');

    function MockAnimatePresence({ children }: React.PropsWithChildren<unknown>) {
        const prevChildRef = ReactActual.useRef<React.ReactElement | null>(null);
        const currentChild = ReactActual.isValidElement(children) ? children : null;

        if (
            mockHoldExitingChildren &&
            prevChildRef.current &&
            prevChildRef.current.key !== currentChild?.key &&
            (prevChildRef.current.props as { exit?: unknown })?.exit !== undefined
        ) {
            return prevChildRef.current;
        }

        prevChildRef.current = currentChild;
        return <>{children}</>;
    }

    return {
        motion: {
            button: ({ children, ...rawProps }: React.PropsWithChildren<React.ButtonHTMLAttributes<HTMLButtonElement> & Record<string, unknown>>) => {
                const props = { ...rawProps };
                delete props.whileTap;
                delete props.transition;
                return <button {...props}>{children}</button>;
            },
            div: ({ children, ...rawProps }: React.PropsWithChildren<React.HTMLAttributes<HTMLDivElement> & Record<string, unknown>>) => {
                const props = { ...rawProps };
                delete props.initial;
                delete props.animate;
                delete props.exit;
                delete props.transition;
                return <div {...props}>{children}</div>;
            },
            span: ({ children, ...rawProps }: React.PropsWithChildren<React.HTMLAttributes<HTMLSpanElement> & Record<string, unknown>>) => {
                const props = { ...rawProps };
                delete props.animate;
                delete props.transition;
                return <span {...props}>{children}</span>;
            },
        },
        AnimatePresence: MockAnimatePresence,
        useReducedMotion: () => false,
    };
});

let capturedVoiceOptions: UseVoiceDictationOptions | null = null;
const mockVoiceState: UseVoiceDictationResult = {
    status: 'idle',
    isSupported: true,
    elapsedSeconds: 0,
    remainingSeconds: 60,
    error: null,
    start: jest.fn(),
    stop: jest.fn(),
    cancel: jest.fn(),
    clearError: jest.fn(),
};

jest.mock('@/hooks/useVoiceDictation', () => ({
    DEFAULT_MAX_RECORDING_SECONDS: 60,
    COUNTDOWN_WARNING_SECONDS: 15,
    useVoiceDictation: (options: UseVoiceDictationOptions) => {
        capturedVoiceOptions = options;
        return mockVoiceState;
    },
}));

// Mock haptics
jest.mock('@/lib/haptics', () => ({
    triggerHaptic: jest.fn(),
}));

// Mock VideoTrimmer
jest.mock('@/components/chat/VideoTrimmer', () => ({
    VideoTrimmer: ({ file, isOpen, onConfirm, onCancel }: VideoTrimmerProps) =>
        isOpen && file ? (
            <div>
                <p>Ritaglio di {file.name}</p>
                <button onClick={() => onConfirm(file, { startSeconds: 1, endSeconds: 5 })}>conferma</button>
                <button onClick={() => onConfirm(file, undefined)}>conferma senza parte</button>
                <button onClick={onCancel}>annulla</button>
            </div>
        ) : null,
}));

// Mock useUpload
jest.mock('@/hooks/useUpload', () => ({
    useUpload: () => ({
        uploads: {},
        addFiles: jest.fn(),
        removeFile: jest.fn(),
        retryUpload: jest.fn(),
        clearAll: jest.fn(),
        isUploading: false,
        successfulUploads: [],
        hasActiveUploads: false,
    }),
}));

describe('ChatInput', () => {
    const mockFileInputRef = {
        current: null,
    } as unknown as RefObject<HTMLInputElement>;

    const defaultProps = {
        inputValue: '',
        setInputValue: jest.fn(),
        onSubmit: jest.fn(),
        onFileSelect: jest.fn(),
        onScrollToBottom: jest.fn(),
        isLoading: false,
        uploads: {},
        onRemoveUpload: jest.fn(),
        onRetryUpload: jest.fn(),
        fileInputRef: mockFileInputRef,
    };

    beforeEach(() => {
        jest.clearAllMocks();
        mockHoldExitingChildren = false;
        capturedVoiceOptions = null;
        mockVoiceState.status = 'idle';
        mockVoiceState.isSupported = true;
        mockVoiceState.elapsedSeconds = 0;
        mockVoiceState.remainingSeconds = 60;
        mockVoiceState.error = null;
    });

    it('tells the user why an attachment failed', () => {
        const reason = 'Hai raggiunto il limite giornaliero di caricamenti video. Riprova domani dopo le 09:10.';
        const uploads = {
            v1: {
                id: 'v1',
                file: new File(['x'], 'clip.mp4', { type: 'video/mp4' }),
                previewUrl: 'blob:v1',
                progress: 0,
                status: 'error' as const,
                error: reason,
                retryable: false,
            },
        };
        render(<ChatInput {...defaultProps} uploads={uploads} />);

        // Below the thumbnails, where it is not clipped to the 80px preview.
        expect(screen.getByTestId('upload-errors')).toHaveTextContent(reason);
    });

    it('should render textarea with placeholder', () => {
        render(<ChatInput {...defaultProps} />);

        const textarea = screen.getByPlaceholderText(/descrivi cosa vuoi ristrutturare/i);
        expect(textarea).toBeInTheDocument();
    });

    it('should display inputValue in textarea', () => {
        render(<ChatInput {...defaultProps} inputValue="Test message" />);

        const textarea = screen.getByDisplayValue('Test message');
        expect(textarea).toBeInTheDocument();
    });

    it('should call setInputValue when typing', async () => {
        const user = userEvent.setup();
        render(<ChatInput {...defaultProps} />);

        const textarea = screen.getByPlaceholderText(/descrivi cosa vuoi ristrutturare/i);
        await user.type(textarea, 'H');

        expect(defaultProps.setInputValue).toHaveBeenCalled();
    });

    it('should call onSubmit on Enter key', () => {
        render(<ChatInput {...defaultProps} inputValue="Test message" />);

        const textarea = screen.getByPlaceholderText(/descrivi cosa vuoi ristrutturare/i);
        fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });

        expect(defaultProps.onSubmit).toHaveBeenCalled();
    });

    it('should not submit on Shift+Enter', () => {
        render(<ChatInput {...defaultProps} inputValue="Test message" />);

        const textarea = screen.getByPlaceholderText(/descrivi cosa vuoi ristrutturare/i);
        fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: true });

        expect(defaultProps.onSubmit).not.toHaveBeenCalled();
    });


    it('should disable textarea when isLoading is true', () => {
        render(<ChatInput {...defaultProps} isLoading={true} />);

        const textarea = screen.getByPlaceholderText(/descrivi cosa vuoi ristrutturare/i);
        expect(textarea).toBeDisabled();
    });

    it('hides send button when input is empty and voice dictation is supported, keeping only the microphone on the right', () => {
        render(<ChatInput {...defaultProps} inputValue="" />);

        expect(screen.queryByRole('button', { name: 'Invia messaggio' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Avvia dettatura vocale' })).toBeInTheDocument();
    });

    it('falls back to showing disabled send button when input is empty and voice dictation is unsupported', () => {
        mockVoiceState.isSupported = false;
        render(<ChatInput {...defaultProps} inputValue="" />);

        const sendButton = screen.getByRole('button', { name: 'Invia messaggio' });
        expect(sendButton).toBeDisabled();
        expect(screen.queryByRole('button', { name: 'Avvia dettatura vocale' })).not.toBeInTheDocument();
    });

    it('renders single-row composer with microphone and send button closely grouped when input has text', () => {
        render(<ChatInput {...defaultProps} inputValue="Test" />);

        const row = screen.getByTestId('chat-composer-row');
        expect(row.className).toContain('flex-row');
        expect(row.className).toContain('items-end');

        const micButton = screen.getByRole('button', { name: 'Avvia dettatura vocale' });
        const sendButton = screen.getByRole('button', { name: 'Invia messaggio' });
        expect(micButton).toBeInTheDocument();
        expect(sendButton).not.toBeDisabled();

        const actionsCluster = screen.getByTestId('composer-actions');
        expect(actionsCluster.className).toContain('gap-0.5');
        expect(actionsCluster).toContainElement(micButton);
        expect(actionsCluster).toContainElement(sendButton);
    });

    it('renders a compact single-line AI/privacy disclaimer with WCAG ink-muted text and focus-visible link to /privacy', () => {
        render(<ChatInput {...defaultProps} />);

        const privacyLink = screen.getByRole('link', { name: /informativa privacy/i });
        expect(privacyLink).toHaveAttribute('href', '/privacy');
        expect(privacyLink.className).toContain('focus-visible:outline-hidden');
        expect(privacyLink.className).toContain('focus-visible:ring-2');

        const disclaimer = privacyLink.closest('p');
        expect(disclaimer?.textContent).toContain("SYD è un'IA e può commettere errori");
        expect(disclaimer?.className).toContain('text-ink-muted');
        expect(disclaimer?.className).not.toContain('text-ink-subtle');
    });

    it('visually hides empty textarea with sr-only during recording and keeps non-empty textarea visible above the voice bar', () => {
        mockVoiceState.status = 'recording';
        const { rerender } = render(<ChatInput {...defaultProps} inputValue="" />);

        const emptyWrapper = screen.getByLabelText('Messaggio chat').parentElement;
        expect(emptyWrapper?.className).toContain('sr-only');
        expect(screen.queryByRole('button', { name: 'Invia messaggio' })).not.toBeInTheDocument();

        rerender(<ChatInput {...defaultProps} inputValue="Testo già scritto" />);
        const filledWrapper = screen.getByLabelText('Messaggio chat').parentElement;
        expect(filledWrapper?.className).not.toContain('sr-only');
        expect(filledWrapper?.className).toContain('w-full');
        expect(screen.queryByRole('button', { name: 'Invia messaggio' })).not.toBeInTheDocument();
    });

    it('should call onSubmit when send button clicked', () => {
        render(<ChatInput {...defaultProps} inputValue="Test" />);

        const sendButton = screen.getByTestId('icon-send').closest('button')!;
        fireEvent.click(sendButton);

        expect(defaultProps.onSubmit).toHaveBeenCalled();
    });

    it('should have file inputs for attachments (separate by type)', () => {
        const { container } = render(<ChatInput {...defaultProps} />);

        const fileInputs = container.querySelectorAll('input[type="file"]');
        expect(fileInputs.length).toBeGreaterThanOrEqual(4);
        // Verify distinct accept types exist across the inputs
        const accepts = Array.from(fileInputs).map(el => el.getAttribute('accept'));
        expect(accepts).toContain('image/*');
        expect(accepts).toContain('application/pdf');
        expect(accepts).toContain('application/pdf,image/jpeg,image/png,image/webp,video/mp4,video/quicktime,video/webm');
    });

    it('should open attach dialog when paperclip button clicked', () => {
        render(<ChatInput {...defaultProps} />);

        // Dialog is closed initially
        expect(screen.queryByText(/carica un file/i)).not.toBeInTheDocument();

        // Find the button containing the Paperclip icon and click it
        const attachButton = screen.getByTestId('icon-paperclip').closest('button')!;
        fireEvent.click(attachButton);

        // After clicking, the dialog should open showing "Allega" title
        expect(screen.getByText(/allega/i)).toBeInTheDocument();
    });

    it('omits Send when only failed uploads exist without text, and shows both Mic and enabled Send on upload success', () => {
        const failedOnly = {
            err1: {
                id: 'err1',
                file: new File(['x'], 'bad.zip', { type: 'application/zip' }),
                previewUrl: '',
                progress: 0,
                status: 'error' as const,
                retryable: false,
                error: 'Formato file non supportato.',
            },
        };
        const { rerender } = render(<ChatInput {...defaultProps} inputValue="" uploads={failedOnly} />);
        expect(screen.queryByRole('button', { name: 'Invia messaggio' })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Avvia dettatura vocale' })).toBeInTheDocument();

        rerender(
            <ChatInput
                {...defaultProps}
                inputValue=""
                uploads={{
                    ok1: {
                        id: 'ok1',
                        file: new File(['%PDF-1.7'], 'pianta.pdf', { type: 'application/pdf' }),
                        previewUrl: 'blob:ok1',
                        progress: 100,
                        status: 'success' as const,
                    },
                }}
            />
        );
        expect(screen.getByRole('button', { name: 'Avvia dettatura vocale' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Invia messaggio' })).not.toBeDisabled();
    });

    it('forwards non-video file selections to onFileSelect without blocking alert popups', () => {
        const alertSpy = jest.spyOn(window, 'alert').mockImplementation(() => {});
        const { container } = render(<ChatInput {...defaultProps} />);
        const docInput = container.querySelector('input[accept="application/pdf"]') as HTMLInputElement;
        const hugePdf = new File(['%PDF-1.7'], 'enorme.pdf', { type: 'application/pdf' });
        Object.defineProperty(hugePdf, 'size', { value: 26 * 1024 * 1024 });

        fireEvent.change(docInput, { target: { files: [hugePdf] } });

        expect(defaultProps.onFileSelect).toHaveBeenCalledWith([hugePdf]);
        expect(alertSpy).not.toHaveBeenCalled();
        alertSpy.mockRestore();
    });

    it('appends transcribed text without auto-submitting and moves cursor to end', () => {
        const queuedRafs: FrameRequestCallback[] = [];
        const rafSpy = jest
            .spyOn(window, 'requestAnimationFrame')
            .mockImplementation((cb: FrameRequestCallback) => {
                queuedRafs.push(cb);
                return queuedRafs.length;
            });

        try {
            const setInputValue = jest.fn();
            const { rerender } = render(
                <ChatInput
                    {...defaultProps}
                    inputValue="Vorrei rifare"
                    setInputValue={setInputValue}
                />,
            );

            expect(capturedVoiceOptions).not.toBeNull();
            act(() => {
                capturedVoiceOptions?.onTranscript('il bagno con gres');
            });

            expect(setInputValue).toHaveBeenCalledWith('Vorrei rifare il bagno con gres');
            expect(defaultProps.onSubmit).not.toHaveBeenCalled();

            // Simulate parent committing updated controlled inputValue before next frame
            rerender(
                <ChatInput
                    {...defaultProps}
                    inputValue="Vorrei rifare il bagno con gres"
                    setInputValue={setInputValue}
                />,
            );
            act(() => {
                for (const cb of queuedRafs) {
                    cb(0);
                }
            });

            const textarea = screen.getByLabelText('Messaggio chat') as HTMLTextAreaElement;
            expect(document.activeElement).toBe(textarea);
            expect(textarea.selectionStart).toBe('Vorrei rifare il bagno con gres'.length);
            expect(textarea.selectionEnd).toBe('Vorrei rifare il bagno con gres'.length);
        } finally {
            rafSpy.mockRestore();
        }
    });

    it('inserts transcribed text directly when textarea is empty without auto-submitting', () => {
        const setInputValue = jest.fn();
        render(<ChatInput {...defaultProps} inputValue="" setInputValue={setInputValue} />);

        act(() => {
            capturedVoiceOptions?.onTranscript('Il bagno è 8 mq');
        });

        expect(setInputValue).toHaveBeenCalledWith('Il bagno è 8 mq');
        expect(defaultProps.onSubmit).not.toHaveBeenCalled();
    });

    it('displays voice dictation error in an alert region with dismiss button without blocking typing', async () => {
        const user = userEvent.setup();
        mockVoiceState.status = 'error';
        mockVoiceState.error = 'Permesso microfono negato. Abilitalo nelle impostazioni del browser.';

        render(<ChatInput {...defaultProps} />);

        const alert = screen.getByRole('alert');
        expect(alert).toHaveTextContent('Permesso microfono negato.');

        const textarea = screen.getByLabelText('Messaggio chat');
        expect(textarea).toBeEnabled();

        const dismissBtn = screen.getByRole('button', {
            name: 'Chiudi errore dettatura vocale',
        });
        await user.click(dismissBtn);
        expect(mockVoiceState.clearError).toHaveBeenCalledTimes(1);
    });

    it('disables send and attachment controls while voice status is requesting', () => {
        mockVoiceState.status = 'requesting';
        render(<ChatInput {...defaultProps} inputValue="Testo parziale" />);

        const sendButton = screen.getByRole('button', { name: 'Invia messaggio' });
        const attachButton = screen.getByRole('button', { name: 'Apri menu allegati' });
        expect(sendButton).toBeDisabled();
        expect(attachButton).toBeDisabled();

        const textarea = screen.getByLabelText('Messaggio chat');
        fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });
        expect(defaultProps.onSubmit).not.toHaveBeenCalled();
    });

    it.each(['recording', 'transcribing'] as const)(
        'replaces action bar controls with full-width voice bar during %s while keeping textarea visible',
        (voiceStatus) => {
            mockVoiceState.status = voiceStatus;
            render(<ChatInput {...defaultProps} inputValue="Testo parziale" />);

            const textarea = screen.getByLabelText('Messaggio chat');
            expect(textarea).toBeInTheDocument();
            expect(textarea).toBeDisabled();
            expect(screen.queryByRole('button', { name: 'Invia messaggio' })).not.toBeInTheDocument();
            expect(screen.queryByRole('button', { name: 'Apri menu allegati' })).not.toBeInTheDocument();

            fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });
            expect(defaultProps.onSubmit).not.toHaveBeenCalled();
        },
    );

    it('ignores Enter while IME composition is active', () => {
        render(<ChatInput {...defaultProps} inputValue="Testo in composizione" />);

        const textarea = screen.getByLabelText('Messaggio chat');
        const event = new KeyboardEvent('keydown', {
            key: 'Enter',
            shiftKey: false,
            bubbles: true,
            cancelable: true,
        });
        Object.defineProperty(event, 'isComposing', { value: true });
        textarea.dispatchEvent(event);

        expect(defaultProps.onSubmit).not.toHaveBeenCalled();
    });

    it('shows dismissible inline alert instead of window.alert when more than 3 files are selected', async () => {
        const user = userEvent.setup();
        const alertSpy = jest.spyOn(window, 'alert').mockImplementation(() => {});
        try {
            const { container } = render(<ChatInput {...defaultProps} />);
            const galleryInput = container.querySelector('[data-testid="chat-file-input"]') as HTMLInputElement;
            const files = [1, 2, 3, 4].map(
                (i) => new File(['img'], `foto-${i}.jpg`, { type: 'image/jpeg' }),
            );

            fireEvent.change(galleryInput, { target: { files } });

            expect(alertSpy).not.toHaveBeenCalled();
            expect(defaultProps.onFileSelect).toHaveBeenCalledWith(files.slice(0, 3));

            const fileAlert = screen.getByTestId('composer-file-error');
            expect(fileAlert).toHaveAttribute('role', 'alert');
            expect(fileAlert).toHaveTextContent(/massimo 3 file/i);

            await user.click(screen.getByRole('button', { name: 'Chiudi avviso allegati' }));
            expect(screen.queryByTestId('composer-file-error')).not.toBeInTheDocument();
        } finally {
            alertSpy.mockRestore();
        }
    });

    it('accepts pasted images from clipboard and forwards them to onFileSelect', () => {
        render(<ChatInput {...defaultProps} />);
        const textarea = screen.getByLabelText('Messaggio chat');
        const pastedImage = new File(['png'], 'bagno.png', { type: 'image/png' });

        fireEvent.paste(textarea, {
            clipboardData: {
                items: [
                    {
                        kind: 'file',
                        type: 'image/png',
                        getAsFile: () => pastedImage,
                    },
                ],
                files: [pastedImage],
            },
        });

        expect(defaultProps.onFileSelect).toHaveBeenCalledWith([pastedImage]);
    });

    it('accepts dropped files on composer card and ignores drops when loading or voice active', () => {
        const dropped = new File(['jpg'], 'cucina.jpg', { type: 'image/jpeg' });
        const { rerender } = render(<ChatInput {...defaultProps} />);
        const card = screen.getByTestId('chat-composer-card');

        fireEvent.dragOver(card, { dataTransfer: { types: ['Files'] } });
        fireEvent.drop(card, { dataTransfer: { files: [dropped] } });
        expect(defaultProps.onFileSelect).toHaveBeenCalledWith([dropped]);

        jest.clearAllMocks();
        rerender(<ChatInput {...defaultProps} isLoading={true} />);
        fireEvent.drop(screen.getByTestId('chat-composer-card'), {
            dataTransfer: { files: [dropped] },
        });
        expect(defaultProps.onFileSelect).not.toHaveBeenCalled();
    });

    it('sets enterKeyHint="send" and avoids transition-all across composer controls', () => {
        const { container } = render(<ChatInput {...defaultProps} inputValue="Ciao" />);
        const textarea = screen.getByLabelText('Messaggio chat');
        expect(textarea).toHaveAttribute('enterkeyhint', 'send');

        const allElements = container.querySelectorAll<HTMLElement>('[class]');
        allElements.forEach((el) => {
            if (typeof el.className === 'string') {
                expect(el.className).not.toContain('transition-all');
                expect(el.className).not.toContain('outline-none');
            }
        });
    });

    it('triggers hidden file input synchronously when selecting an attachment menu option', () => {
        const { container } = render(<ChatInput {...defaultProps} />);
        const galleryInput = container.querySelector('[data-testid="chat-file-input"]') as HTMLInputElement;
        const clickSpy = jest.spyOn(galleryInput, 'click').mockImplementation(() => {});

        try {
            fireEvent.click(screen.getByRole('button', { name: 'Apri menu allegati' }));
            fireEvent.click(screen.getByRole('menuitem', { name: /galleria foto/i }));
            expect(clickSpy).toHaveBeenCalledTimes(1);
        } finally {
            clickSpy.mockRestore();
        }
    });

    it('keeps VoiceDictationButton live region mounted across idle -> recording -> idle transitions', () => {
        mockVoiceState.status = 'idle';
        const { rerender } = render(<ChatInput {...defaultProps} />);
        const initialStatusNode = screen.getByRole('status');

        mockVoiceState.status = 'recording';
        rerender(<ChatInput {...defaultProps} />);
        expect(screen.getByRole('status')).toBe(initialStatusNode);

        mockVoiceState.status = 'idle';
        rerender(<ChatInput {...defaultProps} />);
        expect(screen.getByRole('status')).toBe(initialStatusNode);
    });

    it('cleans up visualViewport resize listener on unmount after focus', () => {
        const vv = window.visualViewport;
        expect(vv).toBeDefined();
        const addSpy = jest.spyOn(vv!, 'addEventListener');
        const removeSpy = jest.spyOn(vv!, 'removeEventListener');

        try {
            const { unmount } = render(<ChatInput {...defaultProps} />);
            const textarea = screen.getByLabelText('Messaggio chat');
            fireEvent.focus(textarea);
            expect(addSpy).toHaveBeenCalledWith('resize', expect.any(Function), { once: true });

            unmount();
            expect(removeSpy).toHaveBeenCalledWith('resize', expect.any(Function));
        } finally {
            addSpy.mockRestore();
            removeSpy.mockRestore();
        }
    });

    it('closes attachment menu before starting voice dictation', () => {
        render(<ChatInput {...defaultProps} />);

        const attachButton = screen.getByRole('button', { name: 'Apri menu allegati' });
        fireEvent.click(attachButton);
        expect(screen.getByText(/allega/i)).toBeInTheDocument();

        const micButton = screen.getByRole('button', { name: 'Avvia dettatura vocale' });
        fireEvent.click(micButton);

        expect(screen.queryByText(/allega/i)).not.toBeInTheDocument();
        expect(mockVoiceState.start).toHaveBeenCalledTimes(1);
    });

    it('restores exact single-row composer immediately on transcribing -> idle without a lingering voice bar', () => {
        mockHoldExitingChildren = true;
        mockVoiceState.status = 'transcribing';
        const { rerender } = render(<ChatInput {...defaultProps} inputValue="" />);

        expect(screen.getByRole('button', { name: 'Annulla trascrizione' })).toBeInTheDocument();

        // Simulate finalizeTranscription committing idle + inserted transcript in the same render.
        mockVoiceState.status = 'idle';
        rerender(<ChatInput {...defaultProps} inputValue="Vorrei rifare il bagno" />);

        expect(screen.queryByRole('button', { name: 'Annulla trascrizione' })).not.toBeInTheDocument();
        expect(screen.queryByText('Trascrizione in corso…')).not.toBeInTheDocument();
        const row = screen.getByTestId('chat-composer-row');
        expect(row.className).toContain('flex-row');
        expect(row.className).toContain('items-end');
        expect(screen.getByRole('button', { name: 'Apri menu allegati' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Avvia dettatura vocale' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Invia messaggio' })).not.toBeDisabled();
    });

    it('unmounts send button immediately when entering voice recording with existing text', () => {
        mockHoldExitingChildren = true;
        mockVoiceState.status = 'idle';
        const { rerender } = render(<ChatInput {...defaultProps} inputValue="Testo già presente" />);

        expect(screen.getByRole('button', { name: 'Invia messaggio' })).toBeInTheDocument();

        mockVoiceState.status = 'recording';
        rerender(<ChatInput {...defaultProps} inputValue="Testo già presente" />);

        expect(screen.queryByRole('button', { name: 'Invia messaggio' })).not.toBeInTheDocument();
        expect(screen.getByText('In ascolto…')).toBeInTheDocument();
    });

    describe('videos', () => {
        const video = (name: string, type = 'video/mp4') => new File(['x'], name, { type });
        const photo = new File(['x'], 'foto.jpg', { type: 'image/jpeg' });
        const clip = { startSeconds: 1, endSeconds: 5 };
        const drop = (files: File[]) =>
            act(async () => {
                fireEvent.drop(screen.getByPlaceholderText(/descrivi cosa vuoi ristrutturare/i), {
                    dataTransfer: { files, types: ['Files'] },
                });
            });

        it('sends the chosen part with the file', async () => {
            render(<ChatInput {...defaultProps} />);
            const a = video('a.mp4');
            await drop([a, photo]);
            fireEvent.click(screen.getByText('conferma'));

            expect(defaultProps.onFileSelect).toHaveBeenCalledTimes(1);
            expect(defaultProps.onFileSelect).toHaveBeenCalledWith([photo, a], new Map([[a, clip]]));
        });

        it('asks the part of every video, one at a time', async () => {
            render(<ChatInput {...defaultProps} />);
            const [a, b] = [video('a.mp4'), video('b.mov', 'video/quicktime')];
            await drop([a, b]);

            expect(screen.getByText('Ritaglio di a.mp4')).toBeInTheDocument();
            fireEvent.click(screen.getByText('conferma'));
            expect(defaultProps.onFileSelect).not.toHaveBeenCalled();
            expect(screen.getByText('Ritaglio di b.mov')).toBeInTheDocument();
            fireEvent.click(screen.getByText('conferma senza parte'));

            expect(defaultProps.onFileSelect).toHaveBeenCalledWith([a, b], new Map([[a, clip]]));
            expect(screen.queryByText(/Ritaglio di/)).not.toBeInTheDocument();
        });

        it('leaves out only the video that is cancelled', async () => {
            render(<ChatInput {...defaultProps} />);
            const [a, b] = [video('a.mp4'), video('b.mp4')];
            await drop([a, b]);
            fireEvent.click(screen.getByText('annulla'));
            fireEvent.click(screen.getByText('conferma'));

            expect(defaultProps.onFileSelect).toHaveBeenCalledWith([b], new Map([[b, clip]]));
        });

        it('attaches nothing when the only video is cancelled', async () => {
            render(<ChatInput {...defaultProps} />);
            await drop([video('a.mp4')]);
            fireEvent.click(screen.getByText('annulla'));

            expect(defaultProps.onFileSelect).not.toHaveBeenCalled();
        });

        it('does not offer AVI and refuses one that is dropped', async () => {
            const { container } = render(<ChatInput {...defaultProps} />);
            expect(container.innerHTML).not.toContain('msvideo');
            await drop([video('vecchio.avi', 'video/x-msvideo')]);

            expect(screen.getByText(/Usa MP4 o MOV\./)).toBeInTheDocument();
            expect(defaultProps.onFileSelect).not.toHaveBeenCalled();
        });
    });

    describe('attachments per message', () => {
        const photo = (name: string) => new File(['x'], name, { type: 'image/jpeg' });
        const attached = (count: number, extra: Partial<UploadItem> = {}): Record<string, UploadItem> =>
            Object.fromEntries(
                Array.from({ length: count }, (_, i): [string, UploadItem] => {
                    const id = `${extra.status ?? 'ok'}-${i}`;
                    return [id, {
                        id, file: photo(`${id}.jpg`), previewUrl: 'blob:x', progress: 100, status: 'success', ...extra,
                    }];
                }),
            );
        const paste = async (files: File[]) => {
            await act(async () => {
                fireEvent.paste(screen.getByLabelText('Messaggio chat'), { clipboardData: { items: [], files } });
            });
        };

        it('takes only the files that fit in the ten of a message, and says why', async () => {
            render(<ChatInput {...defaultProps} uploads={attached(9)} />);
            const first = photo('a.jpg');
            await paste([first, photo('b.jpg')]);
            expect(defaultProps.onFileSelect).toHaveBeenCalledWith([first]);
            expect(screen.getByText(/al massimo 10 file per messaggio/i)).toBeInTheDocument();
        });

        it('takes no file when ten are attached', async () => {
            render(<ChatInput {...defaultProps} uploads={attached(10)} />);
            await paste([photo('a.jpg')]);
            expect(defaultProps.onFileSelect).not.toHaveBeenCalled();
            expect(screen.getByText(/al massimo 10 file per messaggio/i)).toBeInTheDocument();
        });

        it('takes the tenth file without a notice', async () => {
            render(<ChatInput {...defaultProps} uploads={attached(9)} />);
            await paste([photo('a.jpg')]);
            expect(defaultProps.onFileSelect).toHaveBeenCalledTimes(1);
            expect(screen.queryByText(/al massimo/i)).not.toBeInTheDocument();
        });

        it('counts a failed upload only while it can be retried', async () => {
            const { rerender } = render(
                <ChatInput {...defaultProps} uploads={{ ...attached(9), ...attached(1, { status: 'error', retryable: false }) }} />,
            );
            await paste([photo('a.jpg')]);
            expect(defaultProps.onFileSelect).toHaveBeenCalledTimes(1);

            rerender(
                <ChatInput {...defaultProps} uploads={{ ...attached(9), ...attached(1, { status: 'error', retryable: true }) }} />,
            );
            await paste([photo('b.jpg')]);
            expect(defaultProps.onFileSelect).toHaveBeenCalledTimes(1);
        });
    });

    describe('message length limit (PR-3)', () => {
        it('enforces maxLength=8000 on the composer textarea', () => {
            render(<ChatInput {...defaultProps} />);
            const textarea = screen.getByLabelText('Messaggio chat');
            expect(textarea).toHaveAttribute('maxlength', '8000');
        });

        it('clamps voice transcript overflow to 8000 chars and shows a non-blocking alert', () => {
            const setInputValue = jest.fn();
            const existing = 'a'.repeat(7995);
            render(<ChatInput {...defaultProps} inputValue={existing} setInputValue={setInputValue} />);

            expect(capturedVoiceOptions).not.toBeNull();
            act(() => {
                capturedVoiceOptions?.onTranscript('parole oltre il limite consentito');
            });

            expect(setInputValue).toHaveBeenCalledTimes(1);
            const updatedValue = setInputValue.mock.calls[0][0] as string;
            expect(updatedValue).toHaveLength(8000);
            expect(screen.getByText(/al massimo 8000 caratteri/i)).toBeInTheDocument();
        });

        it('warns when pasted text exceeds 8000 chars and clears the alert on subsequent edit or submit', () => {
            const onSubmit = jest.fn();
            const setInputValue = jest.fn();
            render(
                <ChatInput
                    {...defaultProps}
                    inputValue="ciao"
                    setInputValue={setInputValue}
                    onSubmit={onSubmit}
                />,
            );
            const textarea = screen.getByLabelText('Messaggio chat');

            fireEvent.paste(textarea, {
                clipboardData: {
                    items: [],
                    files: [],
                    getData: (type: string) => (type === 'text/plain' ? 'x'.repeat(8005) : ''),
                },
            });
            // Immediate synthetic change from the same paste keeps the warning visible
            fireEvent.change(textarea, { target: { value: 'x'.repeat(8000) } });
            expect(screen.getByText(/al massimo 8000 caratteri/i)).toBeInTheDocument();

            // Subsequent user edit clears the alert
            fireEvent.change(textarea, { target: { value: 'nuovo testo' } });
            expect(screen.queryByText(/al massimo 8000 caratteri/i)).not.toBeInTheDocument();

            // Re-trigger alert and verify submitting clears it
            fireEvent.paste(textarea, {
                clipboardData: {
                    items: [],
                    files: [],
                    getData: (type: string) => (type === 'text/plain' ? 'y'.repeat(8005) : ''),
                },
            });
            expect(screen.getByText(/al massimo 8000 caratteri/i)).toBeInTheDocument();
            fireEvent.click(screen.getByLabelText('Invia messaggio'));
            expect(onSubmit).toHaveBeenCalledTimes(1);
            expect(screen.queryByText(/al massimo 8000 caratteri/i)).not.toBeInTheDocument();
        });
    });
});
