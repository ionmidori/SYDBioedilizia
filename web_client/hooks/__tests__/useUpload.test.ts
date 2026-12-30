import { renderHook, act, waitFor } from '@testing-library/react';
import { useUpload } from '../useUpload';

// =============================================================================
// MOCKS
// =============================================================================

// Mock useAuth — must include user + signInAnonymously so the hook skips anon sign-in
const mockRefreshToken = jest.fn();
jest.mock('../useAuth', () => ({
    useAuth: () => ({
        user: { uid: 'mock-user-123' },
        refreshToken: mockRefreshToken,
        signInAnonymously: jest.fn().mockResolvedValue(undefined),
    }),
}));

const mockGetAppCheckHeader = jest.fn();
jest.mock('@/lib/api-client', () => ({
    getAppCheckHeader: (...args: unknown[]) => mockGetAppCheckHeader(...args),
}));

// Mock compression utils (keep real MIME/endpoint routing, mock canvas compression)
jest.mock('@/lib/compression-utils', () => {
    const actual = jest.requireActual('@/lib/compression-utils');
    return {
        ...actual,
        compressImage: jest.fn().mockResolvedValue(new Blob(['compressed'], { type: 'image/jpeg' })),
        shouldCompress: jest.fn().mockReturnValue(false),
    };
});

// Mock crypto.randomUUID
const mockUUID = 'test-uuid-123';
global.crypto = {
    ...global.crypto,
    randomUUID: jest.fn(() => mockUUID as `${string}-${string}-${string}-${string}-${string}`),
};

// Mock URL.createObjectURL / revokeObjectURL
const mockBlobUrl = 'blob:http://localhost/mock-blob';
global.URL.createObjectURL = jest.fn(() => mockBlobUrl);
global.URL.revokeObjectURL = jest.fn();

// Mock XMLHttpRequest
class MockXHR {
    static instances: MockXHR[] = [];

    upload = { onprogress: null as ((ev: { lengthComputable: boolean; loaded: number; total: number }) => void) | null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    onabort: (() => void) | null = null;
    status = 200;
    statusText = 'OK';
    responseText = '';

    open = jest.fn();
    send = jest.fn();
    setRequestHeader = jest.fn();
    abort = jest.fn();

    constructor() {
        MockXHR.instances.push(this);
    }

    // Test helpers
    simulateProgress(loaded: number, total: number) {
        if (this.upload.onprogress) {
            this.upload.onprogress({ lengthComputable: true, loaded, total });
        }
    }

    simulateSuccess(response: object) {
        this.responseText = JSON.stringify(response);
        if (this.onload) this.onload();
    }

    simulateError() {
        if (this.onerror) this.onerror();
    }

    /** The server answered, with a non-2xx status. */
    simulateHttpError(status: number, body: object | string) {
        this.status = status;
        this.statusText = 'Error';
        this.responseText = typeof body === 'string' ? body : JSON.stringify(body);
        if (this.onload) this.onload();
    }

    simulateAbort() {
        if (this.onabort) this.onabort();
    }
}

(global as unknown as { XMLHttpRequest: typeof MockXHR }).XMLHttpRequest = MockXHR;

// =============================================================================
// TESTS
// =============================================================================

describe('useUpload', () => {
    beforeEach(() => {
        jest.clearAllMocks();
        MockXHR.instances = [];
        mockRefreshToken.mockResolvedValue('mock-jwt-token');
        mockGetAppCheckHeader.mockResolvedValue({ 'X-Firebase-AppCheck': 'app-check-tok' });
    });

    it('keeps the chosen part of a video, also when the upload is tried again', async () => {
        const video = new File(['x'], 'clip.mp4', { type: 'video/mp4' });
        const clip = { startSeconds: 3, endSeconds: 12 };
        const { result } = renderHook(() => useUpload({ sessionId: 's1' }));

        await act(async () => {
            await result.current.addFiles([video], new Map([[video, clip]]));
        });
        await waitFor(() => expect(MockXHR.instances).toHaveLength(1));
        await act(async () => MockXHR.instances[0].simulateError());
        const [failed] = Object.values(result.current.uploads);
        expect(failed).toMatchObject({ status: 'error', clip });

        act(() => result.current.retryUpload(failed.id));
        await waitFor(() => expect(MockXHR.instances).toHaveLength(2));
        await act(async () => MockXHR.instances[1].simulateSuccess({ id: 'v1', asset_type: 'video' }));
        expect(result.current.successfulUploads[0]).toMatchObject({ clip });
    });

    it('should initialize with empty uploads', () => {
        const { result } = renderHook(() => useUpload());

        expect(result.current.uploads).toEqual({});
        expect(result.current.isUploading).toBe(false);
        expect(result.current.successfulUploads).toEqual([]);
    });

    it('should add files and create UploadItems', async () => {
        const { result } = renderHook(() => useUpload());

        const mockFile = new File(['test content'], 'test.jpg', { type: 'image/jpeg' });

        await act(async () => {
            await result.current.addFiles([mockFile]);
        });

        expect(Object.keys(result.current.uploads)).toHaveLength(1);

        const upload = Object.values(result.current.uploads)[0];
        expect(upload.file).toBe(mockFile);
        expect(upload.previewUrl).toBe(mockBlobUrl);
        expect(URL.createObjectURL).toHaveBeenCalledWith(mockFile);
    });

    it('should update progress during upload', async () => {
        const { result } = renderHook(() => useUpload());

        const mockFile = new File(['test'], 'test.jpg', { type: 'image/jpeg' });

        await act(async () => {
            await result.current.addFiles([mockFile]);
        });

        // Get the XHR instance
        const xhr = MockXHR.instances[0];

        // Simulate progress
        await act(async () => {
            xhr.simulateProgress(50, 100);
        });

        const upload = Object.values(result.current.uploads)[0];
        expect(upload.progress).toBeGreaterThan(20); // 20% base + 50% of remaining 80%
    });

    it('should mark upload as success on completion', async () => {
        const { result } = renderHook(() => useUpload());

        const mockFile = new File(['test'], 'test.jpg', { type: 'image/jpeg' });

        await act(async () => {
            await result.current.addFiles([mockFile]);
        });

        const xhr = MockXHR.instances[0];

        // Simulate successful upload
        await act(async () => {
            xhr.simulateSuccess({
                asset_type: 'image',
                url: 'https://storage.example.com/test.jpg',
                mime_type: 'image/jpeg',
                size_bytes: 1024,
                filename: 'test.jpg',
            });
        });

        await waitFor(() => {
            const upload = Object.values(result.current.uploads)[0];
            expect(upload.status).toBe('success');
            expect(upload.progress).toBe(100);
        });

        expect(result.current.successfulUploads).toHaveLength(1);
    });

    it('should mark upload as error on failure', async () => {
        const { result } = renderHook(() => useUpload());

        const mockFile = new File(['test'], 'test.jpg', { type: 'image/jpeg' });

        await act(async () => {
            await result.current.addFiles([mockFile]);
        });

        const xhr = MockXHR.instances[0];

        // Simulate error
        await act(async () => {
            xhr.simulateError();
        });

        await waitFor(() => {
            const upload = Object.values(result.current.uploads)[0];
            expect(upload.status).toBe('error');
            expect(upload.error).toBeDefined();
        });
    });

    describe('server rejections', () => {
        async function failWith(status: number, body: object | string) {
            const hook = renderHook(() => useUpload());
            const mockFile = new File(['test'], 'clip.mp4', { type: 'video/mp4' });
            await act(async () => {
                await hook.result.current.addFiles([mockFile]);
            });
            await act(async () => {
                MockXHR.instances[0].simulateHttpError(status, body);
            });
            await waitFor(() => {
                expect(Object.values(hook.result.current.uploads)[0].status).toBe('error');
            });
            return Object.values(hook.result.current.uploads)[0];
        }

        it('shows the reset time of an exhausted quota and offers no retry', async () => {
            const upload = await failWith(429, {
                error_code: 'QUOTA_EXCEEDED',
                message: 'Hai raggiunto il limite giornaliero di caricamenti video. Riprova domani dopo le 09:10.',
            });

            expect(upload.error).toBe(
                'Hai raggiunto il limite giornaliero di caricamenti video. Riprova domani dopo le 09:10.'
            );
            expect(upload.retryable).toBe(false);
        });

        it('keeps retry available when the quota service is unavailable', async () => {
            const upload = await failWith(503, {
                error_code: 'QUOTA_UNAVAILABLE',
                message: 'Verifica della quota momentaneamente non disponibile. Riprova tra qualche minuto.',
            });

            expect(upload.error).toMatch(/non disponibile/);
            expect(upload.retryable).toBe(true);
        });

        it('replaces technical bodies with an Italian message', async () => {
            const upload = await failWith(500, { error_code: 'INTERNAL_SERVER_ERROR', message: 'An internal server error occurred.' });

            expect(upload.error).toBe('Caricamento non riuscito. Riprova.');
            expect(upload.retryable).toBe(true);
        });

        it('asks the user to reload when the session token cannot be refreshed, without a pointless retry', async () => {
            mockRefreshToken.mockResolvedValue(null);
            const hook = renderHook(() => useUpload());
            await act(async () => {
                await hook.result.current.addFiles([new File(['x'], 'a.jpg', { type: 'image/jpeg' })]);
            });

            await waitFor(() => {
                const upload = Object.values(hook.result.current.uploads)[0];
                expect(upload.status).toBe('error');
                expect(upload.error).toMatch(/sessione scaduta/i);
                expect(upload.retryable).toBe(false);
            });
            expect(MockXHR.instances).toHaveLength(0); // nothing was sent
        });

        it('does not offer a retry for a 2xx answer it cannot read (the file may be stored already)', async () => {
            const hook = renderHook(() => useUpload());
            await act(async () => {
                await hook.result.current.addFiles([new File(['x'], 'a.jpg', { type: 'image/jpeg' })]);
            });
            await act(async () => {
                const xhr = MockXHR.instances[0];
                xhr.status = 200;
                xhr.responseText = 'not json';
                xhr.onload?.();
            });

            await waitFor(() => {
                const upload = Object.values(hook.result.current.uploads)[0];
                expect(upload.status).toBe('error');
                expect(upload.error).toMatch(/risposta del server/i);
                expect(upload.retryable).toBe(false);
            });
        });

        it('treats a dropped connection as retryable', async () => {
            const hook = renderHook(() => useUpload());
            await act(async () => {
                await hook.result.current.addFiles([new File(['x'], 'a.jpg', { type: 'image/jpeg' })]);
            });
            await act(async () => {
                MockXHR.instances[0].simulateError();
            });

            await waitFor(() => {
                const upload = Object.values(hook.result.current.uploads)[0];
                expect(upload.error).toMatch(/connessione/i);
                expect(upload.retryable).toBe(true);
            });
        });
    });

    it('should abort upload when removeFile is called', async () => {
        const { result } = renderHook(() => useUpload());

        const mockFile = new File(['test'], 'test.jpg', { type: 'image/jpeg' });

        await act(async () => {
            await result.current.addFiles([mockFile]);
        });

        const uploadId = Object.keys(result.current.uploads)[0];

        // Remove the file (this should abort the XHR)
        act(() => {
            result.current.removeFile(uploadId);
        });

        // Verify cleanup
        expect(URL.revokeObjectURL).toHaveBeenCalledWith(mockBlobUrl);
        expect(result.current.uploads[uploadId]).toBeUndefined();
    });

    it('should retry failed upload', async () => {
        const { result } = renderHook(() => useUpload());

        const mockFile = new File(['test'], 'test.jpg', { type: 'image/jpeg' });

        await act(async () => {
            await result.current.addFiles([mockFile]);
        });

        const xhr1 = MockXHR.instances[0];

        // Simulate first upload failure
        await act(async () => {
            xhr1.simulateError();
        });

        await waitFor(() => {
            const upload = Object.values(result.current.uploads)[0];
            expect(upload.status).toBe('error');
        });

        const uploadId = Object.keys(result.current.uploads)[0];

        // Retry the upload (flush setTimeout(0) so retry XHR fires within this test)
        await act(async () => {
            result.current.retryUpload(uploadId);
            await new Promise((resolve) => setTimeout(resolve, 0));
        });

        // Should have created a new XHR
        expect(MockXHR.instances.length).toBeGreaterThanOrEqual(2);
    });

    it('should clear all uploads and abort pending requests', async () => {
        const { result } = renderHook(() => useUpload());

        const files = [
            new File(['test1'], 'test1.jpg', { type: 'image/jpeg' }),
            new File(['test2'], 'test2.jpg', { type: 'image/jpeg' }),
        ];

        // Reset mock UUID to generate unique IDs
        let callCount = 0;
        (crypto.randomUUID as jest.Mock).mockImplementation(() => `uuid-${callCount++}`);

        await act(async () => {
            await result.current.addFiles(files);
        });

        expect(Object.keys(result.current.uploads).length).toBeGreaterThan(0);

        // Clear all
        act(() => {
            result.current.clearAll();
        });

        expect(result.current.uploads).toEqual({});
        expect(URL.revokeObjectURL).toHaveBeenCalled();
    });

    it('records error items instead of silently dropping oversized or unsupported files', async () => {
        let count = 0;
        (crypto.randomUUID as jest.Mock).mockImplementation(() => `err-uuid-${count++}`);

        const { result } = renderHook(() => useUpload({ maxSize: 100 }));
        const bigFile = new File(['x'.repeat(200)], 'enorme.jpg', { type: 'image/jpeg' });
        Object.defineProperty(bigFile, 'size', { value: 200 });
        const badType = new File(['zip'], 'archivio.zip', { type: 'application/zip' });

        await act(async () => {
            await result.current.addFiles([bigFile, badType]);
        });

        const items = Object.values(result.current.uploads);
        expect(items).toHaveLength(2);
        expect(items[0]).toMatchObject({
            status: 'error',
            retryable: false,
            error: expect.stringMatching(/dimensione massima/i),
        });
        expect(items[1]).toMatchObject({
            status: 'error',
            retryable: false,
            error: expect.stringMatching(/non supportato/i),
        });
        expect(MockXHR.instances).toHaveLength(0);
    });

    it('enforces the 15MB limit for PDF files even with default maxSize', async () => {
        const { result } = renderHook(() => useUpload({ sessionId: 'sess-pdf' }));
        const hugePdf = new File(['%PDF-1.7'], 'Enorme.pdf', { type: 'application/pdf' });
        Object.defineProperty(hugePdf, 'size', { value: 15 * 1000 * 1000 + 1 });

        await act(async () => {
            await result.current.addFiles([hugePdf]);
        });

        const items = Object.values(result.current.uploads);
        expect(items).toHaveLength(1);
        expect(items[0]).toMatchObject({
            status: 'error',
            retryable: false,
            error: expect.stringMatching(/supera i 15 MB.*contatta SYD Bioedilizia/i),
        });
        expect(MockXHR.instances).toHaveLength(0);
    });

    it('accepts application/pdf by default, routes to /api/py/upload/document, and appends session_id and room_id to FormData', async () => {
        const { result } = renderHook(() => useUpload({ sessionId: 'sess-pdf', roomId: 'r_bagno' }));
        const pdf = new File(['%PDF-1.7'], 'pianta.pdf', { type: 'application/pdf' });

        await act(async () => {
            await result.current.addFiles([pdf]);
        });

        const items = Object.values(result.current.uploads);
        expect(items).toHaveLength(1);
        expect(items[0].status).toBe('uploading');

        const xhr = MockXHR.instances[0];
        expect(xhr.open).toHaveBeenCalledWith('POST', '/api/py/upload/document');
        const sentForm = xhr.send.mock.calls[0][0] as FormData;
        expect(sentForm.get('session_id')).toBe('sess-pdf');
        expect(sentForm.get('room_id')).toBe('r_bagno');
    });

    it('should set isUploading to true during active uploads', async () => {
        const { result } = renderHook(() => useUpload());

        expect(result.current.isUploading).toBe(false);

        const mockFile = new File(['test'], 'test.jpg', { type: 'image/jpeg' });

        await act(async () => {
            await result.current.addFiles([mockFile]);
        });

        // During upload, isUploading should be true
        expect(result.current.isUploading).toBe(true);

        const xhr = MockXHR.instances[0];

        // Complete the upload
        await act(async () => {
            xhr.simulateSuccess({ asset_type: 'image', url: 'test.jpg', mime_type: 'image/jpeg' });
        });

        await waitFor(() => {
            expect(result.current.isUploading).toBe(false);
        });
    });

    it('rejects an image still exceeding 10MB after compression without firing XHR', async () => {
        const compressionUtils = jest.requireMock('@/lib/compression-utils') as {
            shouldCompress: jest.Mock;
            compressImage: jest.Mock;
        };
        compressionUtils.shouldCompress.mockReturnValueOnce(true);
        compressionUtils.compressImage.mockRejectedValueOnce(new Error('canvas failure'));

        const hugeImage = new File(['x'], 'enorme.jpg', { type: 'image/jpeg' });
        Object.defineProperty(hugeImage, 'size', { value: 11 * 1024 * 1024 });

        const { result } = renderHook(() => useUpload({ sessionId: 'sess-img' }));

        await act(async () => {
            await result.current.addFiles([hugeImage]);
        });

        await waitFor(() => {
            const item = Object.values(result.current.uploads)[0];
            expect(item?.status).toBe('error');
            expect(item?.retryable).toBe(false);
            expect(item?.error).toMatch(/dimensione massima/i);
        });
        expect(MockXHR.instances).toHaveLength(0);
    });

    it('does not upload, nor bring back, a photo removed while it is being compressed', async () => {
        const compressionUtils = jest.requireMock('@/lib/compression-utils') as {
            shouldCompress: jest.Mock;
            compressImage: jest.Mock;
        };
        let compressed!: (blob: Blob) => void;
        compressionUtils.shouldCompress.mockReturnValueOnce(true);
        compressionUtils.compressImage.mockReturnValueOnce(new Promise((resolve) => { compressed = resolve; }));
        const { result } = renderHook(() => useUpload({ sessionId: 'sess-left' }));
        await act(async () => {
            await result.current.addFiles([new File(['x'], 'bagno.jpg', { type: 'image/jpeg' })]);
        });
        await waitFor(() => expect(Object.values(result.current.uploads)[0]?.status).toBe('compressing'));

        act(() => result.current.clearAll());
        await act(async () => { compressed(new Blob(['small'], { type: 'image/jpeg' })); });

        expect(result.current.uploads).toEqual({});
        expect(MockXHR.instances).toHaveLength(0);
    });

    it('forwards App Check diagnostic headers from getAppCheckHeader on multipart uploads', async () => {
        const prevFlag = process.env.NEXT_PUBLIC_ENABLE_APP_CHECK;
        process.env.NEXT_PUBLIC_ENABLE_APP_CHECK = 'true';
        mockGetAppCheckHeader.mockResolvedValueOnce({ 'X-AppCheck-Error': 'appCheck/fetch-status-error' });

        try {
            const { result } = renderHook(() => useUpload({ sessionId: 's1' }));
            await act(async () => {
                await result.current.addFiles([new File(['img'], 'foto.jpg', { type: 'image/jpeg' })]);
            });
            const xhr = MockXHR.instances[0];
            expect(mockGetAppCheckHeader).toHaveBeenCalledTimes(1);
            expect(xhr.setRequestHeader).toHaveBeenCalledWith('X-AppCheck-Error', 'appCheck/fetch-status-error');
        } finally {
            process.env.NEXT_PUBLIC_ENABLE_APP_CHECK = prevFlag;
        }
    });

    it('rejects non-transcodable HEIC images with a clear non-retryable Italian error', async () => {
        const compressionUtils = jest.requireMock('@/lib/compression-utils') as {
            shouldCompress: jest.Mock;
            compressImage: jest.Mock;
        };
        compressionUtils.shouldCompress.mockReturnValueOnce(true);
        compressionUtils.compressImage.mockRejectedValueOnce(new Error('decode error'));

        const { result } = renderHook(() => useUpload({ sessionId: 's1' }));
        await act(async () => {
            await result.current.addFiles([new File(['heic'], 'iphone.heic', { type: 'image/heic' })]);
        });

        await waitFor(() => {
            const item = Object.values(result.current.uploads)[0];
            expect(item?.status).toBe('error');
            expect(item?.retryable).toBe(false);
            expect(item?.error).toMatch(/HEIC\/HEIF/i);
        });
        expect(MockXHR.instances).toHaveLength(0);
    });

    it('routes files over 4 MiB through the 3-step D1-B signed resumable upload flow', async () => {
        const origFetch = global.fetch;
        const mockFetch = jest.fn()
            .mockResolvedValueOnce({
                ok: true,
                status: 200,
                json: async () => ({
                    upload_id: 'a'.repeat(32),
                    upload_url: 'https://storage.googleapis.com/upload/storage/v1/b/app/o?upload_id=gcs-1',
                    content_type: 'video/mp4',
                    expires_at: '2026-12-30T22:00:00Z',
                }),
            })
            .mockResolvedValueOnce({
                ok: true,
                status: 200,
                json: async () => ({
                    id: 'a'.repeat(32),
                    asset_type: 'video',
                    url: 'https://storage.googleapis.com/app/user-uploads/s1/a.mp4',
                    filename: 'tour.mp4',
                    mime_type: 'video/mp4',
                    size_bytes: 5 * 1024 * 1024,
                    file_uri: 'gs://app/user-uploads/s1/a.mp4',
                    file_path: 'user-uploads/s1/a.mp4',
                    state: 'ACTIVE',
                }),
            });
        global.fetch = mockFetch as unknown as typeof fetch;

        try {
            const largeVideo = new File(['v'], 'tour.mp4', { type: 'video/mp4' });
            Object.defineProperty(largeVideo, 'size', { value: 5 * 1024 * 1024 });

            const onItemSuccess = jest.fn();
            const { result } = renderHook(() => useUpload({ sessionId: 's1', roomId: 'bagno', onItemSuccess }));

            await act(async () => {
                await result.current.addFiles([largeVideo]);
            });

            await waitFor(() => expect(MockXHR.instances).toHaveLength(1));
            const putXhr = MockXHR.instances[0];
            expect(putXhr.open).toHaveBeenCalledWith(
                'PUT',
                'https://storage.googleapis.com/upload/storage/v1/b/app/o?upload_id=gcs-1'
            );
            expect(putXhr.setRequestHeader).toHaveBeenCalledWith('Content-Type', 'video/mp4');
            // Never leak Authorization to GCS resumable URL
            expect(putXhr.setRequestHeader).not.toHaveBeenCalledWith('Authorization', expect.anything());

            await act(async () => {
                putXhr.simulateSuccess({});
            });

            await waitFor(() => {
                const item = Object.values(result.current.uploads)[0];
                expect(item?.status).toBe('success');
                expect(item?.progress).toBe(100);
            });

            expect(mockFetch).toHaveBeenNthCalledWith(
                1,
                '/api/py/upload/signed/init',
                expect.objectContaining({ method: 'POST' })
            );
            expect(mockFetch).toHaveBeenNthCalledWith(
                2,
                '/api/py/upload/signed/complete',
                expect.objectContaining({ method: 'POST' })
            );
            expect(onItemSuccess).toHaveBeenCalledTimes(1);
        } finally {
            global.fetch = origFetch;
        }
    });

    it('sends best-effort /signed/abort when a D1-B upload is cancelled mid-transfer', async () => {
        const origFetch = global.fetch;
        const mockFetch = jest.fn()
            .mockResolvedValueOnce({
                ok: true,
                status: 200,
                json: async () => ({
                    upload_id: 'b'.repeat(32),
                    upload_url: 'https://storage.googleapis.com/upload/storage/v1/b/app/o?upload_id=gcs-2',
                    content_type: 'application/pdf',
                    expires_at: '2026-12-30T22:00:00Z',
                }),
            })
            .mockResolvedValueOnce({ ok: true, status: 204 });
        global.fetch = mockFetch as unknown as typeof fetch;

        try {
            const bigPdf = new File(['%PDF'], 'plan.pdf', { type: 'application/pdf' });
            Object.defineProperty(bigPdf, 'size', { value: 6 * 1024 * 1024 });

            const { result } = renderHook(() => useUpload({ sessionId: 's1' }));
            await act(async () => {
                await result.current.addFiles([bigPdf]);
            });

            await waitFor(() => expect(MockXHR.instances).toHaveLength(1));
            const putXhr = MockXHR.instances[0];
            putXhr.abort.mockImplementation(() => putXhr.simulateAbort());

            const uploadId = Object.keys(result.current.uploads)[0];
            act(() => {
                result.current.removeFile(uploadId);
            });

            await waitFor(() => {
                expect(mockFetch).toHaveBeenCalledWith(
                    '/api/py/upload/signed/abort',
                    expect.objectContaining({ method: 'POST' })
                );
            });
        } finally {
            global.fetch = origFetch;
        }
    });

    it('guards retryUpload against rapid double-clicks so duplicate uploads never start', async () => {
        const { result } = renderHook(() => useUpload({ sessionId: 's1' }));

        await act(async () => {
            await result.current.addFiles([new File(['img'], 'foto.jpg', { type: 'image/jpeg' })]);
        });
        await waitFor(() => expect(MockXHR.instances).toHaveLength(1));

        await act(async () => {
            MockXHR.instances[0].simulateError();
        });
        await waitFor(() => {
            expect(Object.values(result.current.uploads)[0]?.status).toBe('error');
        });

        const uploadId = Object.keys(result.current.uploads)[0];
        await act(async () => {
            result.current.retryUpload(uploadId);
            result.current.retryUpload(uploadId);
        });

        await waitFor(() => expect(MockXHR.instances).toHaveLength(2));
        expect(MockXHR.instances).toHaveLength(2);
    });
});
