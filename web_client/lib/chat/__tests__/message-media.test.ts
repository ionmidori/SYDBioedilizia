import type { UploadItem, ImageMediaAsset, VideoMediaAsset, DocumentMediaAsset } from '@/types/media';
import { buildMediaPayload, hasTurnMedia } from '../message-media';

function makeImageUpload(overrides: Partial<ImageMediaAsset> = {}): UploadItem {
    const serverData: ImageMediaAsset = {
        id: 'img-1',
        url: 'https://cdn.example.com/img-1.jpg',
        filename: 'kitchen.jpg',
        mime_type: 'image/jpeg',
        size_bytes: 12345,
        asset_type: 'image',
        file_path: 'user-uploads/img-1.jpg',
        ...overrides,
    };
    return {
        id: 'upload-img-1',
        file: new File([], 'kitchen.jpg'),
        previewUrl: 'blob:preview',
        progress: 100,
        status: 'success',
        serverData,
    };
}

function makeVideoUpload(overrides: Partial<VideoMediaAsset> = {}): UploadItem {
    const serverData: VideoMediaAsset = {
        id: 'vid-1',
        url: 'https://cdn.example.com/vid-1.mp4',
        filename: 'walkthrough.mp4',
        mime_type: 'video/mp4',
        size_bytes: 999999,
        asset_type: 'video',
        file_uri: 'files/vid-1-file-uri',
        state: 'ACTIVE',
        ...overrides,
    };
    return {
        id: 'upload-vid-1',
        file: new File([], 'walkthrough.mp4'),
        previewUrl: 'blob:preview',
        progress: 100,
        status: 'success',
        serverData,
    };
}

describe('buildMediaPayload', () => {
    it('returns empty payload for no uploads', () => {
        expect(buildMediaPayload([])).toEqual({
            mediaUrls: [],
            mediaMetadata: {},
            videoFileUris: undefined,
        });
    });

    it('collects image URLs and metadata, omitting videoFileUris', () => {
        const upload = makeImageUpload();
        const payload = buildMediaPayload([upload]);

        expect(payload.mediaUrls).toEqual(['https://cdn.example.com/img-1.jpg']);
        expect(payload.videoFileUris).toBeUndefined();
        expect(payload.mediaMetadata['https://cdn.example.com/img-1.jpg']).toEqual({
            mimeType: 'image/jpeg',
            fileSize: 12345,
            originalFileName: 'kitchen.jpg',
        });
    });

    it('collects video file URIs separately from mediaUrls', () => {
        const upload = makeVideoUpload();
        const payload = buildMediaPayload([upload]);

        expect(payload.mediaUrls).toEqual([]);
        expect(payload.videoFileUris).toEqual(['files/vid-1-file-uri']);
        expect(payload.mediaMetadata['https://cdn.example.com/vid-1.mp4']).toEqual({
            mimeType: 'video/mp4',
            fileSize: 999999,
            originalFileName: 'walkthrough.mp4',
        });
    });

    it('sends the chosen part of a video with its URI', () => {
        const upload = { ...makeVideoUpload(), clip: { startSeconds: 4, endSeconds: 20 } };
        expect(buildMediaPayload([upload, makeImageUpload()]).videoClips).toEqual([
            { fileUri: 'files/vid-1-file-uri', startSeconds: 4, endSeconds: 20 },
        ]);
    });

    it('sends no part for a video without one', () => {
        expect(buildMediaPayload([makeVideoUpload()])).not.toHaveProperty('videoClips');
    });

    it('handles a mix of images and videos', () => {
        const image = makeImageUpload({ url: 'https://cdn.example.com/a.jpg' });
        const video = makeVideoUpload({ url: 'https://cdn.example.com/b.mp4', file_uri: 'files/b' });
        const payload = buildMediaPayload([image, video]);

        expect(payload.mediaUrls).toEqual(['https://cdn.example.com/a.jpg']);
        expect(payload.videoFileUris).toEqual(['files/b']);
        expect(Object.keys(payload.mediaMetadata)).toEqual([
            'https://cdn.example.com/a.jpg',
            'https://cdn.example.com/b.mp4',
        ]);
    });

    it('ignores uploads without serverData (still in progress)', () => {
        const pending: UploadItem = {
            id: 'upload-pending',
            file: new File([], 'pending.jpg'),
            previewUrl: 'blob:preview',
            progress: 40,
            status: 'uploading',
        };
        expect(buildMediaPayload([pending])).toEqual({
            mediaUrls: [],
            mediaMetadata: {},
            videoFileUris: undefined,
        });
    });
});

describe('buildMediaPayload — rooms (Phase 138)', () => {
    it('carries the active room of the turn', () => {
        expect(buildMediaPayload([], 'r_bagno').roomId).toBe('r_bagno');
    });

    it('leaves the room out when there is none', () => {
        expect(buildMediaPayload([], null).roomId).toBeUndefined();
        expect(buildMediaPayload([]).roomId).toBeUndefined();
    });
});

describe('buildMediaPayload — room of the uploads (Phase 138)', () => {
    const uploaded = (roomId: string | null): UploadItem => ({
        id: `u-${roomId}`,
        file: new File([], 'a.jpg'),
        previewUrl: 'blob:a',
        progress: 100,
        status: 'success',
        roomId,
        serverData: {
            asset_type: 'image',
            url: 'https://cdn.example.com/a.jpg',
            mime_type: 'image/jpeg',
            size_bytes: 1,
            filename: 'a.jpg',
        } as UploadItem['serverData'],
    });

    it('sends the turn to the room the photo was filed in, not the room active now', () => {
        expect(buildMediaPayload([uploaded('r_bagno')], 'r_cucina').roomId).toBe('r_bagno');
    });

    it('falls back to the active room for uploads without a room', () => {
        expect(buildMediaPayload([uploaded(null)], 'r_cucina').roomId).toBe('r_cucina');
    });

    it('includes completed document (PDF) uploads in mediaUrls, mediaTypes, and mediaMetadata', () => {
        const serverData: DocumentMediaAsset = {
            id: 'doc-1',
            asset_type: 'document',
            url: 'https://storage.googleapis.com/b/pianta.pdf',
            filename: 'pianta.pdf',
            mime_type: 'application/pdf',
            size_bytes: 4096,
            created_at: '2026-11-14T10:00:00Z',
            file_path: 'user-uploads/s1/doc-1.pdf',
        };
        const docUpload: UploadItem = {
            id: 'upload-doc-1',
            file: new File(['%PDF'], 'pianta.pdf', { type: 'application/pdf' }),
            previewUrl: '',
            progress: 100,
            status: 'success',
            serverData,
        };
        const payload = buildMediaPayload([docUpload]);
        expect(payload.mediaUrls).toEqual(['https://storage.googleapis.com/b/pianta.pdf']);
        expect(payload.mediaTypes).toEqual(['application/pdf']);
        expect(payload.mediaMetadata['https://storage.googleapis.com/b/pianta.pdf']).toEqual({
            mimeType: 'application/pdf',
            fileSize: 4096,
            originalFileName: 'pianta.pdf',
        });
    });
});

describe('hasTurnMedia', () => {
    it('returns false when text-only (no attachments, no videoFileUris)', () => {
        expect(hasTurnMedia()).toBe(false);
        expect(hasTurnMedia([], {})).toBe(false);
        expect(hasTurnMedia([], { videoFileUris: [] })).toBe(false);
    });

    it('returns true for URL attachments (images or PDFs)', () => {
        expect(hasTurnMedia(['https://cdn.example.com/a.jpg'])).toBe(true);
    });

    it('returns true for video-only turns with empty attachments', () => {
        expect(hasTurnMedia([], { videoFileUris: ['gs://bucket/video.mp4'] })).toBe(true);
        expect(hasTurnMedia(undefined, { videoFileUris: ['files/vid-1'] })).toBe(true);
    });

    it('returns true for URL arrays inside data (mediaUrls, imageUrls)', () => {
        expect(hasTurnMedia([], { mediaUrls: ['https://cdn.example.com/a.jpg'] })).toBe(true);
        expect(hasTurnMedia([], { imageUrls: ['https://cdn.example.com/b.jpg'] })).toBe(true);
    });

    it('returns false when videoFileUris contains only invalid or blank entries', () => {
        expect(hasTurnMedia([], { videoFileUris: 'gs://bucket/video.mp4' })).toBe(false);
        expect(hasTurnMedia([], { videoFileUris: ['', '   '] })).toBe(false);
        expect(hasTurnMedia([], { videoFileUris: [null, undefined, 123] })).toBe(false);
    });
});
