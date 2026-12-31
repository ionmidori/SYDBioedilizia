import { act, render, screen, fireEvent, waitFor } from '@testing-library/react';
import { FileUploader } from '../FileUploader';
import { ChatContext } from '@/hooks/useChatContext';
import { openChat } from '@/lib/chat-events';
import type { ChatContextType } from '@/types/chat-context';
import type { UploadItem } from '@/types/media';
import type { VideoTrimmerProps } from '@/components/chat/VideoTrimmer';

jest.mock('@/components/chat/VideoTrimmer', () => ({
    VideoTrimmer: ({ file, isOpen, onConfirm, onCancel }: VideoTrimmerProps) =>
        isOpen && file ? (
            <div>
                <p>Ritaglio di {file.name}</p>
                <button onClick={() => onConfirm(file, { startSeconds: 1, endSeconds: 5 })}>conferma</button>
                <button onClick={onCancel}>annulla ritaglio</button>
            </div>
        ) : null,
}));

jest.mock('@/lib/chat-events', () => ({ openChat: jest.fn() }));

const mockPush = jest.fn();
jest.mock('next/navigation', () => ({
    useRouter: () => ({ push: mockPush }),
}));

const mockAuthState: { user: { uid: string; isAnonymous: boolean } | null } = {
    user: { uid: 'u1', isAnonymous: false },
};
jest.mock('@/hooks/useAuth', () => ({
    useAuth: () => mockAuthState,
}));

const mockValidateVideo = jest.fn();
jest.mock('@/lib/media-utils', () => ({
    validateVideo: (...args: unknown[]) => mockValidateVideo(...args),
}));

const mockAddFiles = jest.fn();
const mockRemoveFile = jest.fn();
const mockRetryUpload = jest.fn();
const mockSettled = jest.fn();
let mockUseUploadState: {
    uploads: Record<string, UploadItem>;
    isUploading: boolean;
    successfulUploads: UploadItem[];
} = {
    uploads: {},
    isUploading: false,
    successfulUploads: [],
};

jest.mock('@/hooks/useUpload', () => ({
    useUpload: () => ({
        ...mockUseUploadState,
        addFiles: mockAddFiles,
        removeFile: mockRemoveFile,
        retryUpload: mockRetryUpload,
        clearAll: jest.fn(),
        settled: mockSettled,
    }),
}));

describe('FileUploader (backend-validated pipeline)', () => {
    beforeEach(() => {
        jest.clearAllMocks();
        mockAuthState.user = { uid: 'u1', isAnonymous: false };
        mockUseUploadState = { uploads: {}, isUploading: false, successfulUploads: [] };
        mockSettled.mockResolvedValue([]);
        mockValidateVideo.mockResolvedValue({ valid: true });
        global.URL.createObjectURL = jest.fn(() => 'blob:preview-1');
        global.URL.revokeObjectURL = jest.fn();
        global.crypto = {
            ...global.crypto,
            randomUUID: jest.fn(() => '11111111-1111-1111-1111-111111111111'),
        };
    });

    it('prompts anonymous users to sign in instead of showing the upload zone', () => {
        mockAuthState.user = { uid: 'anon', isAnonymous: true };
        render(<FileUploader projectId="p1" />);
        expect(screen.getByText('Login Richiesto')).toBeInTheDocument();
        fireEvent.click(screen.getByRole('button', { name: /Accedi o Registrati/i }));
        expect(mockPush).toHaveBeenCalledWith('/auth');
    });

    it('shows inline error without calling window.alert when video validation fails', async () => {
        const alertSpy = jest.spyOn(window, 'alert').mockImplementation(() => {});
        mockValidateVideo.mockResolvedValue({ valid: false, error: 'Video troppo lungo' });

        const { container } = render(<FileUploader projectId="p1" roomId="bagno" />);
        const input = container.querySelector('input[type="file"]') as HTMLInputElement;
        const badVideo = new File(['v'], 'lungo.mp4', { type: 'video/mp4' });

        fireEvent.change(input, { target: { files: [badVideo] } });

        await waitFor(() => {
            expect(screen.getByTestId('file-error')).toHaveTextContent('Video troppo lungo');
        });
        expect(alertSpy).not.toHaveBeenCalled();
        alertSpy.mockRestore();
    });

    it('stages valid files and submits them through useUpload.addFiles when clicking Carica', async () => {
        const { container } = render(<FileUploader projectId="p1" roomId="cucina" />);
        const input = container.querySelector('input[type="file"]') as HTMLInputElement;
        const photo = new File(['img'], 'cucina.jpg', { type: 'image/jpeg' });

        fireEvent.change(input, { target: { files: [photo] } });

        const submitBtn = await screen.findByRole('button', { name: /Carica 1 File/i });
        fireEvent.click(submitBtn);

        await waitFor(() => {
            expect(mockAddFiles).toHaveBeenCalledWith([photo], new Map());
        });
    });

    it('shows Riprova only for retryable backend errors and lets users cancel active uploads', () => {
        const retryableFile = new File(['a'], 'a.jpg', { type: 'image/jpeg' });
        const quotaFile = new File(['b'], 'b.pdf', { type: 'application/pdf' });
        const activeFile = new File(['c'], 'c.mp4', { type: 'video/mp4' });

        mockUseUploadState = {
            isUploading: true,
            successfulUploads: [],
            uploads: {
                'id-retry': {
                    id: 'id-retry',
                    file: retryableFile,
                    previewUrl: '',
                    progress: 0,
                    status: 'error',
                    error: 'Connessione interrotta.',
                    retryable: true,
                },
                'id-quota': {
                    id: 'id-quota',
                    file: quotaFile,
                    previewUrl: '',
                    progress: 0,
                    status: 'error',
                    error: 'Hai raggiunto il limite giornaliero.',
                    retryable: false,
                },
                'id-active': {
                    id: 'id-active',
                    file: activeFile,
                    previewUrl: '',
                    progress: 55,
                    status: 'uploading',
                },
            },
        };

        render(<FileUploader projectId="p1" />);

        const retryButtons = screen.getAllByRole('button', { name: /Riprova/i });
        expect(retryButtons).toHaveLength(1);
        fireEvent.click(retryButtons[0]);
        expect(mockRetryUpload).toHaveBeenCalledWith('id-retry');

        const cancelBtn = screen.getByRole('button', { name: /Annulla caricamento c\.mp4/i });
        expect(cancelBtn).not.toBeDisabled();
        fireEvent.click(cancelBtn);
        expect(mockRemoveFile).toHaveBeenCalledWith('id-active');
    });

    it('fires onUploadComplete once an active upload batch finishes without errors', () => {
        const onComplete = jest.fn();
        const photo = new File(['img'], 'done.jpg', { type: 'image/jpeg' });

        mockUseUploadState = {
            isUploading: true,
            successfulUploads: [],
            uploads: {
                'id-1': {
                    id: 'id-1',
                    file: photo,
                    previewUrl: '',
                    progress: 50,
                    status: 'uploading',
                },
            },
        };

        const { rerender } = render(<FileUploader projectId="p1" onUploadComplete={onComplete} />);
        expect(onComplete).not.toHaveBeenCalled();

        mockUseUploadState = {
            isUploading: false,
            successfulUploads: [],
            uploads: {
                'id-1': {
                    id: 'id-1',
                    file: photo,
                    previewUrl: '',
                    progress: 100,
                    status: 'success',
                    serverData: {
                        id: 'asset-1',
                        asset_type: 'image',
                        url: 'https://storage.googleapis.com/b/user-uploads/p1/asset-1.jpg',
                        filename: 'done.jpg',
                        mime_type: 'image/jpeg',
                        size_bytes: 3,
                        file_path: 'user-uploads/p1/asset-1.jpg',
                    },
                },
            },
        };

        rerender(<FileUploader projectId="p1" onUploadComplete={onComplete} />);
        expect(onComplete).toHaveBeenCalledTimes(1);
        expect(onComplete.mock.calls[0][0][0]).toMatchObject({
            id: 'id-1',
            status: 'success',
            url: 'https://storage.googleapis.com/b/user-uploads/p1/asset-1.jpg',
        });
    });

    describe('videos', () => {
        const video = (name: string) => new File(['v'], name, { type: 'video/mp4' });

        function pick(files: File[], props: { maxFiles?: number } = {}) {
            const { container } = render(<FileUploader projectId="p1" {...props} />);
            const input = container.querySelector('input[type="file"]') as HTMLInputElement;
            fireEvent.change(input, { target: { files } });
        }

        beforeEach(() => {
            let id = 0;
            global.crypto.randomUUID = jest.fn(
                () => `00000000-0000-0000-0000-${String(id++).padStart(12, '0')}` as const,
            ) as unknown as typeof crypto.randomUUID;
        });

        it('asks which part of each video to keep, one at a time, and uploads it with that part', async () => {
            const first = video('cucina.mp4');
            const second = video('bagno.mp4');
            pick([first, second]);

            expect(await screen.findByText('Ritaglio di cucina.mp4')).toBeInTheDocument();
            expect(screen.queryByTestId('file-row')).not.toBeInTheDocument();
            fireEvent.click(screen.getByRole('button', { name: 'conferma' }));
            expect(screen.getByText('Ritaglio di bagno.mp4')).toBeInTheDocument();
            fireEvent.click(screen.getByRole('button', { name: 'conferma' }));

            fireEvent.click(screen.getByRole('button', { name: /Carica 2 File/i }));

            const clip = { startSeconds: 1, endSeconds: 5 };
            expect(mockAddFiles).toHaveBeenCalledWith([first, second], new Map([[first, clip], [second, clip]]));
        });

        it('does not stage a video whose trim is cancelled', async () => {
            pick([video('cucina.mp4'), new File(['i'], 'foto.jpg', { type: 'image/jpeg' })]);

            fireEvent.click(await screen.findByRole('button', { name: 'annulla ritaglio' }));

            expect(screen.queryByText('cucina.mp4')).not.toBeInTheDocument();
            expect(screen.getByText('foto.jpg')).toBeInTheDocument();
        });

        it('does not ask to trim a video there is no room for', async () => {
            pick([new File(['i'], 'foto.jpg', { type: 'image/jpeg' }), video('cucina.mp4')], { maxFiles: 1 });

            expect(await screen.findByText('foto.jpg')).toBeInTheDocument();
            expect(screen.queryByText('Ritaglio di cucina.mp4')).not.toBeInTheDocument();
        });

        it('says that a video is being prepared', () => {
            mockUseUploadState = {
                isUploading: true,
                successfulUploads: [],
                uploads: {
                    v: { id: 'v', file: video('cucina.mp4'), previewUrl: '', progress: 5, status: 'compressing' },
                },
            };
            render(<FileUploader projectId="p1" />);

            expect(screen.getByText('Preparo il video…')).toBeInTheDocument();
        });
    });

    describe('sending the uploaded files to the chat', () => {
        const sendUploadedMedia = jest.fn();
        const onUploadComplete = jest.fn();
        const chat = (sessionId: string) => ({ sessionId, sendUploadedMedia }) as unknown as ChatContextType;

        function item(id: string, type: 'image' | 'video' | 'document', status: UploadItem['status']): UploadItem {
            const url = `https://cdn.example.com/${id}`;
            return {
                id,
                file: new File(['x'], id),
                previewUrl: '',
                progress: 100,
                status,
                roomId: 'bagno',
                ...(status === 'success'
                    ? {
                          serverData: {
                              id,
                              url,
                              filename: id,
                              mime_type: 'x/y',
                              size_bytes: 1,
                              asset_type: type,
                              file_uri: `gs://b/${id}`,
                          } as unknown as UploadItem['serverData'],
                      }
                    : {}),
            };
        }

        /** Renders the uploader, then moves the upload through the given states. */
        function run(context: ChatContextType | undefined, ...states: UploadItem[][]) {
            const set = (items: UploadItem[]) => {
                mockUseUploadState = {
                    isUploading: items.some((i) => i.status === 'uploading' || i.status === 'compressing'),
                    successfulUploads: [],
                    uploads: Object.fromEntries(items.map((i) => [i.id, i])),
                };
            };
            const tree = () => (
                <ChatContext.Provider value={context}>
                    <FileUploader projectId="p1" roomId="bagno" onUploadComplete={onUploadComplete} />
                </ChatContext.Provider>
            );
            set([]);
            const view = render(tree());
            for (const items of states) {
                set(items);
                view.rerender(tree());
            }
        }

        const uploading = [item('a', 'image', 'uploading')];

        it('sends what was still uploading when the drawer was closed, without closing anything else', async () => {
            const set = { isUploading: true, successfulUploads: [], uploads: { a: uploading[0]! } };
            mockUseUploadState = set;
            mockSettled.mockResolvedValue([item('a', 'image', 'success')]);
            const view = render(
                <ChatContext.Provider value={chat('p1')}>
                    <FileUploader projectId="p1" roomId="bagno" onUploadComplete={onUploadComplete} />
                </ChatContext.Provider>,
            );

            await act(async () => view.unmount());

            expect(openChat).toHaveBeenCalledTimes(1);
            expect(sendUploadedMedia).toHaveBeenCalledTimes(1);
            expect(onUploadComplete).not.toHaveBeenCalled();
        });

        it('never sends files to the chat of another project than the one they were uploaded to', () => {
            mockUseUploadState = { uploads: {}, isUploading: false, successfulUploads: [] };
            const tree = (projectId: string) => (
                <ChatContext.Provider value={chat(projectId)}>
                    <FileUploader projectId={projectId} onUploadComplete={onUploadComplete} />
                </ChatContext.Provider>
            );
            const view = render(tree('p1'));
            mockUseUploadState = { uploads: { a: uploading[0]! }, isUploading: true, successfulUploads: [] };
            view.rerender(tree('p1'));
            view.rerender(tree('p2'));
            mockUseUploadState = { uploads: { a: item('a', 'image', 'success') }, isUploading: false, successfulUploads: [] };
            view.rerender(tree('p2'));

            expect(sendUploadedMedia).not.toHaveBeenCalled();
        });

        it('closes the drawer, opens the chat and sends photos, videos and PDFs together', () => {
            run(chat('p1'), uploading, [
                item('a', 'image', 'success'),
                item('b', 'video', 'success'),
                item('c', 'document', 'success'),
            ]);

            expect(onUploadComplete).toHaveBeenCalledTimes(1);
            expect(openChat).toHaveBeenCalledTimes(1);
            expect(sendUploadedMedia).toHaveBeenCalledTimes(1);
            const [urls, data] = sendUploadedMedia.mock.calls[0]!;
            expect(urls).toEqual(['https://cdn.example.com/a', 'https://cdn.example.com/c']);
            expect(data).toMatchObject({ videoFileUris: ['gs://b/b'], roomId: 'bagno' });
        });

        it('waits for a failed file to be retried or removed, then sends the batch once', () => {
            const done = item('a', 'image', 'success');
            run(chat('p1'), uploading, [done, item('b', 'image', 'error')]);
            expect(sendUploadedMedia).not.toHaveBeenCalled();

            jest.clearAllMocks();
            run(chat('p1'), uploading, [done, item('b', 'image', 'error')], [done], [done]);
            expect(sendUploadedMedia).toHaveBeenCalledTimes(1);
        });

        it('never sends again the files of an earlier batch', () => {
            const first = item('a', 'image', 'success');
            run(chat('p1'), uploading, [first], [first, item('b', 'image', 'uploading')], [first, item('b', 'image', 'success')]);

            expect(sendUploadedMedia).toHaveBeenCalledTimes(2);
            expect(sendUploadedMedia.mock.calls[1]![0]).toEqual(['https://cdn.example.com/b']);
        });

        it.each([
            ['the chat on screen is another one', chat('altra')],
            ['there is no chat', undefined],
        ])('only finishes the upload when %s', (_when, context) => {
            run(context, uploading, [item('a', 'image', 'success')]);

            expect(onUploadComplete).toHaveBeenCalledTimes(1);
            expect(openChat).not.toHaveBeenCalled();
            expect(sendUploadedMedia).not.toHaveBeenCalled();
        });
    });
});

