import { Message } from '@/types/chat';
import imageCompression from 'browser-image-compression';
import { logger } from '@/lib/logger';
import { isProjectMediaUrl } from '@/lib/security/media-sources';
import { MAX_UPLOAD_VIDEO_BYTES, maxRawVideoBytes } from '@/lib/video/compress-video';

export interface MediaAsset {
    id: string;
    type: 'image' | 'render' | 'quote' | 'video';
    url: string;
    thumbnail?: string;
    title?: string;
    timestamp: string | Date;
    createdAt?: string | Date;
    messageId?: string;
    metadata?: {
        projectId?: string;
        projectName?: string;
        /** Room of the house the file belongs to (Phase 138); null: not filed yet. */
        roomId?: string | null;
        size?: number;
        uploadedBy?: string;
    };
}

export function isSafeHttpsUrl(url: string): boolean {
    try {
        return new URL(url).protocol === 'https:';
    } catch {
        return false;
    }
}

/**
 * Extracts all media assets from conversation messages.
 * Parses images, render URLs, and quote PDFs from message content.
 */
export function extractMediaFromMessages(messages: Message[]): MediaAsset[] {
    const assets: MediaAsset[] = [];

    messages.forEach((msg) => {
        const timestamp = new Date().toISOString(); // Use actual timestamp if available

        // Extract from attachments (images/videos/documents mapped in useChatHistory)
        if (msg.attachments) {
            msg.attachments.images?.forEach((url, index) => {
                assets.push({
                    id: `${msg.id}-image-${index}`,
                    type: 'image',
                    url: url,
                    title: `Immagine ${index + 1}`,
                    timestamp,
                    messageId: msg.id
                });
            });

            msg.attachments.videos?.forEach((url, index) => {
                assets.push({
                    id: `${msg.id}-video-${index}`,
                    type: 'video',
                    url: url,
                    title: `Video ${index + 1}`,
                    timestamp,
                    messageId: msg.id
                });
            });

            // TODO: Handle documents if needed
        }

        // Extract URLs from content (renders, quotes)
        if (msg.content && typeof msg.content === 'string') {
            // Look for image URLs in markdown
            const imageRegex = /!\[([^\]]*)\]\(([^)]+)\)/g;
            let match;
            while ((match = imageRegex.exec(msg.content)) !== null) {
                const [, alt, url] = match;
                // Only this project's files (SYD-SEC-09): the gallery loads them by itself.
                if (isProjectMediaUrl(url)) {
                    assets.push({
                        id: `${msg.id}-md-image-${assets.length}`,
                        type: url.includes('render') ? 'render' : 'image',
                        url,
                        title: alt || 'Render generato',
                        timestamp,
                        messageId: msg.id
                    });
                }
            }

            // Look for PDF quote links
            const pdfRegex = /\[([^\]]*\.pdf)\]\(([^)]+)\)/gi;
            while ((match = pdfRegex.exec(msg.content)) !== null) {
                const [, title, url] = match;
                if (!isSafeHttpsUrl(url)) continue;
                assets.push({
                    id: `${msg.id}-pdf-${assets.length}`,
                    type: 'quote',
                    url,
                    title: title || 'Preventivo.pdf',
                    timestamp,
                    messageId: msg.id
                });
            }
        }
    });

    // Sort by timestamp descending (newest first)
    return assets.reverse();
}

/**
 * Image compression options optimized for architectural photos
 * Target: 1920px (Full HD) at ~1.2MB
 */
const DEFAULT_IMAGE_OPTIONS = {
    maxSizeMB: 1.2,
    maxWidthOrHeight: 1920,
    useWebWorker: true,
    fileType: 'image/webp' as const // Target WebP for better compression/quality ratio
};

/**
 * Compresses an image file client-side before upload
 * @param file The original File object
 * @returns A compressed File object or the original if compression fails/unsupported
 */
export async function compressImage(file: File): Promise<File> {
    // Only compress images
    if (!file.type.startsWith('image/')) return file;

    // Skip small images already under 500KB
    if (file.size < 0.5 * 1024 * 1024) return file;

    try {
        const compressedFile = await imageCompression(file, DEFAULT_IMAGE_OPTIONS);

        // Log optimization results for engineering monitoring
        const originalSize = (file.size / 1024 / 1024).toFixed(2);
        const compressedSize = (compressedFile.size / 1024 / 1024).toFixed(2);
        logger.debug(`[MediaUtils] Optimization: ${originalSize}MB -> ${compressedSize}MB`);

        return compressedFile;
    } catch (error) {
        console.error('[MediaUtils] Image compression failed:', error);
        return file; // Procedere comunque con l'originale per non bloccare l'utente
    }
}

const AVI_TYPES: ReadonlySet<string> = new Set(['video/x-msvideo', 'video/avi', 'video/msvideo']);

/**
 * Validates the format and size of a picked video (aligned with videoUploadSchema). The size cap is
 * 100 MB (backend MAX_VIDEO_SIZE), 1 GB when the browser makes the video smaller before the upload.
 */
export async function validateVideo(file: File): Promise<{ valid: boolean; error?: string }> {
    if (!file.type.startsWith('video/')) return { valid: true };

    // The backend cannot read AVI: say it before the upload.
    if (AVI_TYPES.has(file.type)) {
        return { valid: false, error: 'Formato video non supportato. Usa MP4 o MOV.' };
    }

    const maxBytes = maxRawVideoBytes();
    if (file.size > maxBytes) {
        const limit = maxBytes > MAX_UPLOAD_VIDEO_BYTES ? '1 GB' : '100 MB';
        return { valid: false, error: `Il video supera il limite di ${limit}.` };
    }

    return { valid: true };
}

/**
 * Groups assets by type for organized display.
 */
export function groupAssetsByType(assets: MediaAsset[]): Record<string, MediaAsset[]> {
    return assets.reduce((acc, asset) => {
        if (!acc[asset.type]) {
            acc[asset.type] = [];
        }
        acc[asset.type].push(asset);
        return acc;
    }, {} as Record<string, MediaAsset[]>);
}
