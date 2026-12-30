/**
 * MediaAsset Types (Golden Sync with backend_python/src/models/media.py)
 *
 * This file contains TypeScript interfaces that mirror the Python Pydantic models.
 * ANY CHANGES TO THE BACKEND MODELS MUST BE REFLECTED HERE.
 *
 * @see backend_python/src/models/media.py
 */

/**
 * Base fields common to all media asset types.
 */
interface MediaAssetBase {
    /** Unique asset ID (UUID hex) */
    id: string;
    /** Public URL to access the asset */
    url: string;
    /** Original sanitized filename */
    filename: string;
    /** Validated MIME type from Magic Bytes */
    mime_type: string;
    /** File size in bytes */
    size_bytes: number;
    /** ISO timestamp of upload */
    created_at?: string;
    /** Room of the project the file was filed under (null = not filed yet) */
    room_id?: string | null;
}

/**
 * Image-specific asset.
 * Discriminator: asset_type = "image"
 */
export interface ImageMediaAsset extends MediaAssetBase {
    asset_type: 'image';
    /** Image width in pixels */
    width?: number;
    /** Image height in pixels */
    height?: number;
    /** Storage path in bucket */
    file_path: string;
    /** Signed URL (expires) */
    signed_url?: string;
}

/**
 * Video-specific asset.
 * Discriminator: asset_type = "video"
 */
export interface VideoMediaAsset extends MediaAssetBase {
    asset_type: 'video';
    /** Video width in pixels */
    width?: number;
    /** Video height in pixels */
    height?: number;
    /** Duration in seconds */
    duration_seconds?: number;
    /** gs:// URI of the video in the app bucket (read natively by the model) */
    file_uri: string;
    /** Storage path in bucket */
    file_path?: string;
    /** Processing state (always ACTIVE once stored) */
    state: string;
}

/**
 * Document-specific asset (PDF, etc).
 * Discriminator: asset_type = "document"
 */
export interface DocumentMediaAsset extends MediaAssetBase {
    asset_type: 'document';
    /** Number of pages (PDF) */
    page_count?: number;
    /** Storage path in bucket */
    file_path: string;
    /** Signed URL (expires) */
    signed_url?: string;
}

/**
 * Discriminated union type for all media assets.
 *
 * Use `asset_type` field to narrow the type:
 * ```ts
 * if (asset.asset_type === 'image') {
 *   console.log(asset.file_path); // OK
 * }
 * ```
 */
export type MediaAsset = ImageMediaAsset | VideoMediaAsset | DocumentMediaAsset;

// =============================================================================
// SIGNED RESUMABLE UPLOAD (D1-B)
// Golden Sync: backend_python/src/services/signed_upload.py
// =============================================================================

export type SignedUploadMediaKind = 'image' | 'document' | 'video';

/** Golden Sync: `SignedUploadInitRequest` in backend_python/src/services/signed_upload.py. */
export interface SignedUploadInitRequest {
    session_id: string;
    room_id?: string | null;
    media_kind: SignedUploadMediaKind;
    filename: string;
    mime_type: string;
    size_bytes: number;
}

/** Golden Sync: `SignedUploadInitResponse` in backend_python/src/services/signed_upload.py. */
export interface SignedUploadInitResponse {
    upload_id: string;
    upload_url: string;
    content_type: string;
    expires_at: string;
}

/** Golden Sync: `SignedUploadCompleteRequest` in backend_python/src/services/signed_upload.py. */
export interface SignedUploadCompleteRequest {
    session_id: string;
    upload_id: string;
}



/** Part of a video SYD watches: the start is included, the end is not. */
export interface VideoRange {
    startSeconds: number;
    endSeconds: number;
}

/** Golden Sync: `VideoClip` in backend_python/src/schemas/video_clip.py. */
export interface VideoClip extends VideoRange {
    /** gs:// URI of the video, as in `videoFileUris` */
    fileUri: string;
}

// =============================================================================
// UPLOAD ITEM STATE (Frontend-only, used by useUpload hook)
// =============================================================================

export type UploadStatus = 'idle' | 'compressing' | 'uploading' | 'success' | 'error';

/**
 * Frontend upload state item.
 * Tracks the lifecycle of a file from selection to completion.
 */
export interface UploadItem {
    /** Unique client-side ID (UUID) */
    id: string;
    /** Original File object */
    file: File;
    /** Local blob URL for preview */
    previewUrl: string;
    /** Upload progress (0-100) */
    progress: number;
    /** Current status */
    status: UploadStatus;
    /** User-facing (Italian) reason if status === 'error' */
    error?: string;
    /** Whether a retry can help (false when e.g. the daily quota is used up). Frontend-only. */
    retryable?: boolean;
    /** Server response data when upload completes */
    serverData?: MediaAsset;
    /** Room of the project the file was filed in (Phase 138). Frontend-only. */
    roomId?: string | null;
    /** Part of the video chosen by the user. Frontend-only. */
    clip?: VideoRange;
    /** AbortController for cancellation */
    abortController?: AbortController;
}
