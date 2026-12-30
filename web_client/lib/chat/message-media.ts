import type { UploadItem, VideoClip } from '@/types/media';

/**
 * Media payload assembled from completed uploads, shaped for the chat
 * `sendMessage` body (mediaUrls for images, videoFileUris = gs:// Storage
 * URIs the model reads natively, mediaMetadata keyed by URL for
 * size/mime/filename display).
 *
 * Pure — no React, no upload hook — so image/video/mixed/empty cases are
 * unit-tested without mounting ChatWidget.
 */
// A `type` alias (not `interface`) gets an implicit index signature for object
// literal types, so this satisfies `sendMessage`'s `body: Record<string, unknown>`
// parameter without a cast — while keeping property-name typo checking, which an
// explicit `[key: string]: unknown` index signature would silently disable.
export type ChatMediaPayload = {
    mediaUrls: string[];
    mediaTypes?: string[];
    mediaMetadata: Record<string, { mimeType: string; fileSize: number; originalFileName: string }>;
    videoFileUris?: string[];
    /** Part of each video to watch, for those with a chosen one. */
    videoClips?: VideoClip[];
    /** Room of the project the turn (and its uploads) is about (Phase 138). */
    roomId?: string;
};

const TURN_MEDIA_FIELDS = ['mediaUrls', 'imageUrls', 'videoFileUris'] as const;

function hasNonEmptyString(value: unknown): boolean {
    return Array.isArray(value) && value.some((entry) => typeof entry === 'string' && entry.trim().length > 0);
}

/**
 * True when a chat turn carries any non-empty media attachment — either URL-based
 * (images, PDFs) in `attachments` or `data.mediaUrls`/`data.imageUrls`, or
 * Gemini/GCS video URIs in `data.videoFileUris`.
 */
export function hasTurnMedia(attachments?: readonly string[], data?: Record<string, unknown>): boolean {
    if (hasNonEmptyString(attachments)) return true;
    return TURN_MEDIA_FIELDS.some((field) => hasNonEmptyString(data?.[field]));
}

/**
 * `roomId` is the active room; when the uploads were filed in a room, the turn
 * goes to that room instead (the chip may have moved since the upload).
 */
export function buildMediaPayload(completedUploads: UploadItem[], roomId?: string | null): ChatMediaPayload {
    const urlUploads = completedUploads.filter(
        u => u.serverData?.asset_type === 'image' || u.serverData?.asset_type === 'document'
    );
    const mediaUrls = urlUploads.map(u => u.serverData!.url);
    const mediaTypes = urlUploads.map(u => u.serverData!.mime_type);

    const videos = completedUploads.flatMap(({ serverData, clip }) =>
        serverData?.asset_type === 'video' ? [{ fileUri: serverData.file_uri, clip }] : []
    );
    const videoFileUris = videos.map(v => v.fileUri);
    const videoClips = videos.flatMap(({ fileUri, clip }) => (clip ? [{ fileUri, ...clip }] : []));

    const mediaMetadata: ChatMediaPayload['mediaMetadata'] = {};
    completedUploads.forEach(u => {
        if (u.serverData) {
            mediaMetadata[u.serverData.url] = {
                mimeType: u.serverData.mime_type,
                fileSize: u.serverData.size_bytes,
                originalFileName: u.serverData.filename,
            };
        }
    });

    return {
        mediaUrls,
        ...(mediaTypes.length > 0 ? { mediaTypes } : {}),
        mediaMetadata,
        videoFileUris: videoFileUris.length > 0 ? videoFileUris : undefined,
        ...(videoClips.length > 0 ? { videoClips } : {}),
        roomId: completedUploads.find((u) => u.serverData && u.roomId)?.roomId ?? roomId ?? undefined,
    };
}
