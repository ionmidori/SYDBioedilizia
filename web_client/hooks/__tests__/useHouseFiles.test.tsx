import { renderHook, waitFor } from '@testing-library/react';
import { onSnapshot } from 'firebase/firestore';
import { getDownloadURL, ref } from 'firebase/storage';
import {
    extractStoragePath,
    isExpiredSignedUrl,
    useHouseFiles,
} from '../useHouseFiles';

jest.mock('@/lib/firebase', () => ({
    db: { __mock: 'firestore' },
    storage: { __mock: 'storage' },
}));

jest.mock('firebase/firestore', () => ({
    collection: jest.fn(() => 'files-collection'),
    orderBy: jest.fn(() => 'order-uploadedAt-desc'),
    query: jest.fn(() => 'files-query'),
    onSnapshot: jest.fn(),
}));

jest.mock('firebase/storage', () => ({
    ref: jest.fn((_storage, path: string) => ({ path })),
    getDownloadURL: jest.fn(),
}));

const mockOnSnapshot = onSnapshot as jest.Mock;
const mockGetDownloadURL = getDownloadURL as jest.Mock;
const mockRef = ref as jest.Mock;

const EXPIRED_UPLOAD_URL =
    'https://storage.googleapis.com/demo-bucket/user-uploads/chat-1/photo.jpg?X-Goog-Algorithm=GOOG4-RSA-SHA256&X-Goog-Date=20261030T211843Z&X-Goog-Expires=3600&X-Goog-Signature=abc';
const EXPIRED_RENDER_URL =
    'https://storage.googleapis.com/demo-bucket/renders/chat-1/render.png?X-Goog-Algorithm=GOOG4-RSA-SHA256&X-Goog-Date=20261119T011933Z&X-Goog-Expires=604800&X-Goog-Signature=def';
const VALID_FUTURE_URL =
    'https://storage.googleapis.com/demo-bucket/user-uploads/chat-1/fresh.jpg?X-Goog-Algorithm=GOOG4-RSA-SHA256&X-Goog-Date=20991231T235959Z&X-Goog-Expires=3600&X-Goog-Signature=ghi';
const FIREBASE_TOKEN_URL =
    'https://firebasestorage.googleapis.com/v0/b/demo-bucket/o/user-uploads%2Fchat-1%2Fphoto.jpg?alt=media&token=live-token';

beforeEach(() => {
    jest.clearAllMocks();
});

describe('isExpiredSignedUrl & extractStoragePath', () => {
    it('detects expired GCS v4 signed URLs and ignores fresh or non-signed URLs', () => {
        const nowMs = Date.UTC(2026, 10, 29, 16, 0, 0); // 2026-11-29T16:00:00Z
        expect(isExpiredSignedUrl(EXPIRED_UPLOAD_URL, nowMs)).toBe(true);
        expect(isExpiredSignedUrl(EXPIRED_RENDER_URL, nowMs)).toBe(true);
        expect(isExpiredSignedUrl(VALID_FUTURE_URL, nowMs)).toBe(false);
        expect(isExpiredSignedUrl(FIREBASE_TOKEN_URL, nowMs)).toBe(false);
        expect(isExpiredSignedUrl(null, nowMs)).toBe(false);
    });

    it('extracts storage_path from metadata or falls back to GCS / Firebase Storage URLs', () => {
        expect(
            extractStoragePath({
                metadata: { storage_path: 'renders/chat-1/a.png' },
                url: EXPIRED_UPLOAD_URL,
            }),
        ).toBe('renders/chat-1/a.png');

        expect(extractStoragePath({ url: EXPIRED_UPLOAD_URL })).toBe(
            'user-uploads/chat-1/photo.jpg',
        );

        expect(extractStoragePath({ url: FIREBASE_TOKEN_URL })).toBe(
            'user-uploads/chat-1/photo.jpg',
        );
    });
});

describe('useHouseFiles', () => {
    it('refreshes expired GCS signed URLs via Firebase Storage getDownloadURL while leaving fresh URLs untouched', async () => {
        mockGetDownloadURL.mockImplementation(async (r: { path: string }) => {
            if (r.path === 'user-uploads/chat-1/photo.jpg') return FIREBASE_TOKEN_URL;
            if (r.path === 'renders/chat-1/render.png') {
                return 'https://firebasestorage.googleapis.com/v0/b/demo-bucket/o/renders%2Fchat-1%2Frender.png?alt=media&token=render-token';
            }
            return '';
        });

        mockOnSnapshot.mockImplementation((_q, onNext: (snap: unknown) => void) => {
            onNext({
                docs: [
                    {
                        id: 'file-photo',
                        data: () => ({
                            type: 'image',
                            name: 'photo.jpg',
                            url: EXPIRED_UPLOAD_URL,
                            roomId: 'bagno',
                            metadata: { storage_path: 'user-uploads/chat-1/photo.jpg' },
                            uploadedAt: { toDate: () => new Date('2026-10-30T21:18:43Z') },
                        }),
                    },
                    {
                        id: 'file-render',
                        data: () => ({
                            type: 'render',
                            name: 'Render transformed',
                            url: EXPIRED_RENDER_URL,
                            roomId: 'bagno',
                            metadata: { storage_path: 'renders/chat-1/render.png' },
                            uploadedAt: { toDate: () => new Date('2026-11-19T01:19:33Z') },
                        }),
                    },
                    {
                        id: 'file-fresh',
                        data: () => ({
                            type: 'image',
                            name: 'fresh.jpg',
                            url: FIREBASE_TOKEN_URL,
                            roomId: 'cucina',
                            metadata: { storage_path: 'user-uploads/chat-1/fresh.jpg' },
                            uploadedAt: { toDate: () => new Date('2026-11-29T10:00:00Z') },
                        }),
                    },
                ],
            });
            return jest.fn();
        });

        const { result } = renderHook(() => useHouseFiles('chat-1'));

        await waitFor(() => {
            expect(result.current.assets[0]?.url).toBe(FIREBASE_TOKEN_URL);
            expect(result.current.assets[1]?.url).toContain('token=render-token');
        });

        expect(result.current.assets[0]?.thumbnail).toBe(FIREBASE_TOKEN_URL);
        expect(result.current.assets[1]?.thumbnail).toContain('token=render-token');
        expect(result.current.assets[2]?.url).toBe(FIREBASE_TOKEN_URL);

        // Only the 2 expired files triggered getDownloadURL; the already-valid token URL did not.
        expect(mockRef).toHaveBeenCalledTimes(2);
        expect(mockGetDownloadURL).toHaveBeenCalledTimes(2);
    });
});
