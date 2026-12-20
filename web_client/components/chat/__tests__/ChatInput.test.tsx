import { act, render, screen, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RefObject } from 'react';
import { ChatInput } from '../ChatInput';
import type {
    UseVoiceDictationOptions,
    UseVoiceDictationResult,
} from '@/hooks/useVoiceDictation';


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

// Mock framer-motion
jest.mock('framer-motion', () => ({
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
    AnimatePresence: ({ children }: React.PropsWithChildren<unknown>) => <>{children}</>,
    useReducedMotion: () => false,
}));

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
    VideoTrimmer: () => null,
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

    it('should disable send button when input is empty', () => {
        render(<ChatInput {...defaultProps} inputValue="" />);

        const sendButton = screen.getByTestId('icon-send').closest('button');
        expect(sendButton).toBeDisabled();
    });

    it('should enable send button when input has value', () => {
        render(<ChatInput {...defaultProps} inputValue="Test" />);

        const sendButton = screen.getByTestId('icon-send').closest('button');
        expect(sendButton).not.toBeDisabled();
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
        expect(accepts).toContain('application/pdf,image/jpeg,image/png,image/webp,video/mp4,video/quicktime');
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

    it('keeps Send disabled when only failed uploads exist without text, and enables it on success', () => {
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
        expect(screen.getByTestId('icon-send').closest('button')).toBeDisabled();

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
        expect(screen.getByTestId('icon-send').closest('button')).not.toBeDisabled();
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

    it.each(['recording', 'transcribing', 'requesting'] as const)(
        'disables send and attachment controls while voice status is %s',
        (voiceStatus) => {
            mockVoiceState.status = voiceStatus;
            render(<ChatInput {...defaultProps} inputValue="Testo parziale" />);

            const sendButton = screen.getByRole('button', { name: 'Invia messaggio' });
            const attachButton = screen.getByRole('button', { name: 'Apri menu allegati' });
            expect(sendButton).toBeDisabled();
            expect(attachButton).toBeDisabled();

            const textarea = screen.getByLabelText('Messaggio chat');
            fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: false });
            expect(defaultProps.onSubmit).not.toHaveBeenCalled();
        },
    );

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
});
