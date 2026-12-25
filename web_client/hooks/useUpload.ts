/**
 * Unified Upload Hook.
 *
 * A production-ready hook for handling file uploads with:
 * - Unified state management for images and videos
 * - AbortController for request cancellation
 * - Wake Lock to prevent screen sleep during uploads
 * - Automatic compression for large images
 *
 * @example
 * ```tsx
 * const { uploads, addFiles, removeFile } = useUpload();
 *
 * // Add files from input
 * const handleChange = (e: ChangeEvent<HTMLInputElement>) => {
 *   if (e.target.files) addFiles(Array.from(e.target.files));
 * };
 *
 * // Cancel an upload
 * const handleCancel = (id: string) => removeFile(id);
 * ```
 */
import { useState, useCallback, useRef, useEffect } from 'react';
import { getToken } from 'firebase/app-check';
import { appCheck } from '@/lib/firebase';
import { useAuth } from './useAuth';
import type { UploadItem, UploadStatus, MediaAsset, VideoRange } from '@/types/media';
import {
    CONTACT_SYD,
    networkUploadFailure,
    parseUploadError,
    UploadError,
    type UploadFailure,
} from '@/lib/upload/upload-error';
import {
    compressImage,
    shouldCompress,
    getUploadEndpoint,
    isAllowedType,
} from '@/lib/compression-utils';
import { logger } from '@/lib/logger';

// =============================================================================
// CONFIGURATION
// =============================================================================

interface UseUploadOptions {
    /** Maximum file size in bytes (default: 100MB) */
    maxSize?: number;
    /** Allowed MIME type patterns (default: image/*, video/*) */
    allowedTypes?: string[];
    /** Session ID for image uploads */
    sessionId?: string;
    /** Room of the project the uploaded photos/videos belong to (Phase 138) */
    roomId?: string | null;
}

const MAX_IMAGE_SIZE = 10 * 1024 * 1024; // 10MB (matches backend MAX_IMAGE_SIZE)
const MAX_DOCUMENT_SIZE = 15 * 1000 * 1000; // 15MB (matches backend MAX_DOCUMENT_SIZE)

const DEFAULT_OPTIONS: Required<UseUploadOptions> = {
    maxSize: 100 * 1024 * 1024, // 100MB
    allowedTypes: ['image/*', 'video/*', 'application/pdf'],
    sessionId: '',
    roomId: null,
};

function createRejectedUploadItem(file: File, error: string): UploadItem {
    return {
        id: crypto.randomUUID(),
        file,
        previewUrl: '',
        progress: 0,
        status: 'error',
        retryable: false,
        error,
    };
}

// =============================================================================
// HOOK
// =============================================================================

export function useUpload(options: UseUploadOptions = {}) {
    const { maxSize, allowedTypes, sessionId, roomId } = { ...DEFAULT_OPTIONS, ...options };
    const { user, refreshToken, signInAnonymously } = useAuth();

    // State: Record of uploads keyed by ID
    const [uploads, setUploads] = useState<Record<string, UploadItem>>({});

    // Wake Lock reference
    const wakeLockRef = useRef<WakeLockSentinel | null>(null);
    const activeUploadsRef = useRef<number>(0);

    // ==========================================================================
    // WAKE LOCK MANAGEMENT
    // ==========================================================================

    const requestWakeLock = useCallback(async () => {
        try {
            if ('wakeLock' in navigator && !wakeLockRef.current) {
                wakeLockRef.current = await navigator.wakeLock.request('screen');
                logger.debug('[useUpload] 🔒 Screen wake lock acquired');
            }
        } catch (err) {
            logger.debug('[useUpload] Wake lock request failed:', err);
        }
    }, []);

    const releaseWakeLock = useCallback(async () => {
        if (wakeLockRef.current) {
            try {
                await wakeLockRef.current.release();
                wakeLockRef.current = null;
                logger.debug('[useUpload] 🔓 Screen wake lock released');
            } catch (err) {
                logger.debug('[useUpload] Wake lock release failed:', err);
            }
        }
    }, []);

    // Auto-release wake lock when all uploads complete
    useEffect(() => {
        const activeCount = Object.values(uploads).filter(
            (u) => u.status === 'uploading' || u.status === 'compressing'
        ).length;

        if (activeCount === 0 && wakeLockRef.current) {
            releaseWakeLock();
        }
    }, [uploads, releaseWakeLock]);

    // Cleanup on unmount
    useEffect(() => {
        return () => {
            releaseWakeLock();
        };
    }, [releaseWakeLock]);

    // ==========================================================================
    // HELPER: Update single item
    // ==========================================================================

    const updateItem = useCallback(
        (id: string, partial: Partial<UploadItem>) => {
            // A file removed meanwhile (by the user, or by a change of chat) does not come back.
            setUploads((prev) => (prev[id] ? { ...prev, [id]: { ...prev[id], ...partial } } : prev));
        },
        []
    );

    // ==========================================================================
    // PROCESS SINGLE UPLOAD
    // ==========================================================================

    const processUpload = useCallback(
        async (item: UploadItem) => {
            const controller = new AbortController();
            updateItem(item.id, { abortController: controller });

            try {
                // Acquire wake lock at start
                activeUploadsRef.current++;
                if (activeUploadsRef.current === 1) {
                    await requestWakeLock();
                }

                let fileToUpload: File | Blob = item.file;

                // COMPRESSION STRATEGY: Compress images
                if (shouldCompress(item.file.type)) {
                    updateItem(item.id, { status: 'compressing', progress: 10 });
                    try {
                        const compressed = await compressImage(item.file);
                        fileToUpload = new File([compressed], item.file.name, {
                            type: 'image/jpeg',
                        });
                        logger.debug(
                            `[useUpload] Compressed ${item.file.name}: ${(item.file.size / 1024 / 1024).toFixed(2)}MB -> ${(fileToUpload.size / 1024 / 1024).toFixed(2)}MB`
                        );
                    } catch (err) {
                        console.error('[useUpload] Compression failed, using original:', err);
                    }
                }

                if (controller.signal.aborted) return;

                // Enforce the backend image size limit after client-side compression.
                if (
                    item.file.type.startsWith('image/') &&
                    fileToUpload.size > Math.min(maxSize, MAX_IMAGE_SIZE)
                ) {
                    updateItem(item.id, {
                        status: 'error',
                        retryable: false,
                        error: 'Il file supera la dimensione massima consentita.',
                    });
                    return;
                }

                // GET UPLOAD ENDPOINT
                const endpoint = getUploadEndpoint(item.file.type);

                // GET AUTH TOKEN & ENSURE IDENTITY
                updateItem(item.id, { status: 'uploading', progress: 20 });

                // ⚡ Anonymous sign-in if guest
                if (!user) {
                    logger.debug('[useUpload] No user found, attempting anonymous sign-in...');
                    await signInAnonymously();
                }

                const token = await refreshToken();
                if (!token) {
                    // Same wording and no-retry as a 401 from the server.
                    throw new UploadError(parseUploadError(401, ''));
                }

                // GET APP CHECK TOKEN (⚡ Production Protection)
                let appCheckToken: string | undefined;
                if (process.env.NEXT_PUBLIC_ENABLE_APP_CHECK === 'true' && appCheck) {
                    try {
                        const result = await getToken(appCheck, false);
                        appCheckToken = result.token;
                    } catch (error) {
                        logger.debug('[useUpload] App Check suppressed:', error);
                    }
                }

                // Removed while it was being prepared: the request below only hears of a later abort.
                if (controller.signal.aborted) return;

                // BUILD FORM DATA
                const formData = new FormData();
                formData.append('file', fileToUpload);
                // Images, videos, and PDF documents are stored under the session's Storage prefix.
                if (
                    sessionId &&
                    (item.file.type.startsWith('image/') ||
                        item.file.type.startsWith('video/') ||
                        item.file.type === 'application/pdf')
                ) {
                    formData.append('session_id', sessionId);
                    // The room active when the file was added (the backend checks it belongs to the project).
                    if (roomId) formData.append('room_id', roomId);
                }

                // UPLOAD with XHR for progress tracking
                const result = await new Promise<MediaAsset>((resolve, reject) => {
                    const xhr = new XMLHttpRequest();

                    xhr.upload.onprogress = (e) => {
                        if (e.lengthComputable) {
                            const percent = Math.round((e.loaded / e.total) * 80) + 20; // 20-100%
                            updateItem(item.id, { progress: percent });
                        }
                    };

                    xhr.onload = () => {
                        if (xhr.status >= 200 && xhr.status < 300) {
                            try {
                                const response = JSON.parse(xhr.responseText);
                                resolve(response as MediaAsset);
                            } catch {
                                // The server accepted the file (2xx) but the answer is
                                // unreadable: a retry could store it twice and spend the
                                // quota again.
                                reject(new UploadError({ message: 'Risposta del server non valida.', retryable: false }));
                            }
                        } else {
                            reject(new UploadError(parseUploadError(xhr.status, xhr.responseText)));
                        }
                    };

                    xhr.onerror = () => reject(new UploadError(networkUploadFailure()));
                    xhr.onabort = () => reject(new DOMException('Upload cancelled', 'AbortError'));

                    // Handle AbortController
                    controller.signal.addEventListener('abort', () => xhr.abort());

                    xhr.open('POST', endpoint);
                    xhr.setRequestHeader('Authorization', `Bearer ${token}`);
                    if (appCheckToken) {
                        xhr.setRequestHeader('X-Firebase-AppCheck', appCheckToken);
                    }
                    xhr.send(formData);
                });

                // SUCCESS
                updateItem(item.id, {
                    status: 'success',
                    progress: 100,
                    serverData: result,
                    roomId,
                });
                logger.debug(`[useUpload] ✅ Upload complete: ${item.file.name}`);

            } catch (err: unknown) {
                if (err instanceof DOMException && err.name === 'AbortError') {
                    logger.debug(`[useUpload] Upload cancelled: ${item.file.name}`);
                    return; // Don't update state, item is being removed
                }

                // Server/network failures were already turned into user-facing text;
                // anything else (e.g. compression, token) gets the generic one.
                const failure: UploadFailure =
                    err instanceof UploadError ? err.failure : parseUploadError(0, '');
                updateItem(item.id, { status: 'error', error: failure.message, retryable: failure.retryable });
                console.error(`[useUpload] ❌ Upload failed: ${item.file.name}`, err);

            } finally {
                activeUploadsRef.current--;
                if (activeUploadsRef.current === 0) {
                    await releaseWakeLock();
                }
            }
        },
        [maxSize, refreshToken, sessionId, roomId, updateItem, requestWakeLock, releaseWakeLock, signInAnonymously, user]
    );

    // ==========================================================================
    // ADD FILES
    // ==========================================================================

    const addFiles = useCallback(
        async (files: File[], clips?: ReadonlyMap<File, VideoRange>) => {
            const validFiles: UploadItem[] = [];
            const rejectedFiles: UploadItem[] = [];

            for (const file of files) {
                // Validate type
                if (!isAllowedType(file, allowedTypes)) {
                    console.warn(`[useUpload] Rejecting unsupported file: ${file.name} (${file.type})`);
                    rejectedFiles.push(
                        createRejectedUploadItem(file, `Formato file non supportato. ${CONTACT_SYD}`)
                    );
                    continue;
                }

                // Validate size (PDF documents follow the backend 15MB cap)
                const effectiveMaxSize =
                    file.type === 'application/pdf'
                        ? Math.min(maxSize, MAX_DOCUMENT_SIZE)
                        : maxSize;
                if (file.size > effectiveMaxSize) {
                    console.warn(`[useUpload] Rejecting oversized file: ${file.name} (${(file.size / 1024 / 1024).toFixed(2)}MB)`);
                    rejectedFiles.push(
                        createRejectedUploadItem(
                            file,
                            file.type === 'application/pdf'
                                ? `Il PDF supera i 15 MB. Dividilo in più file più piccoli e riprova. ${CONTACT_SYD}`
                                : 'Il file supera la dimensione massima consentita.'
                        )
                    );
                    continue;
                }

                // Create item with UUID
                const id = crypto.randomUUID();
                const item: UploadItem = {
                    id,
                    file,
                    previewUrl: URL.createObjectURL(file),
                    progress: 0,
                    status: 'idle',
                    clip: clips?.get(file),
                };

                validFiles.push(item);
            }

            if (rejectedFiles.length === 0 && validFiles.length === 0) return;

            // Optimistic UI update (includes rejected items so UploadErrorNotice renders reasons)
            const newUploads: Record<string, UploadItem> = {};
            [...rejectedFiles, ...validFiles].forEach((item) => {
                newUploads[item.id] = item;
            });
            setUploads((prev) => ({ ...prev, ...newUploads }));

            // Process valid uploads in parallel
            validFiles.forEach((item) => processUpload(item));
        },
        [allowedTypes, maxSize, processUpload]
    );

    // ==========================================================================
    // REMOVE FILE
    // ==========================================================================

    const removeFile = useCallback((id: string) => {
        setUploads((prev) => {
            const item = prev[id];
            if (!item) return prev;

            // Abort pending request
            if (item.abortController) {
                item.abortController.abort();
            }

            // Revoke blob URL to free memory
            if (item.previewUrl) {
                URL.revokeObjectURL(item.previewUrl);
            }

            // Remove from state
            const next = { ...prev };
            delete next[id];
            return next;
        });
    }, []);

    // ==========================================================================
    // RETRY FAILED UPLOAD
    // ==========================================================================

    const retryUpload = useCallback(
        (id: string) => {
            setUploads((prev) => {
                const item = prev[id];
                if (!item || item.status !== 'error') return prev;

                // Reset item state
                return {
                    ...prev,
                    [id]: {
                        ...item,
                        status: 'idle' as UploadStatus,
                        progress: 0,
                        error: undefined,
                        retryable: undefined,
                        abortController: undefined,
                    },
                };
            });

            // Re-process after state update
            setTimeout(() => {
                const item = uploads[id];
                if (item) processUpload(item);
            }, 0);
        },
        [uploads, processUpload]
    );

    // ==========================================================================
    // CLEAR ALL
    // ==========================================================================

    const clearAll = useCallback(() => {
        Object.values(uploads).forEach((item) => {
            if (item.abortController) item.abortController.abort();
            if (item.previewUrl) URL.revokeObjectURL(item.previewUrl);
        });
        setUploads({});
    }, [uploads]);

    // ==========================================================================
    // COMPUTED VALUES
    // ==========================================================================

    const isUploading = Object.values(uploads).some(
        (u) => u.status === 'uploading' || u.status === 'compressing'
    );

    const successfulUploads = Object.values(uploads).filter((u) => u.status === 'success');

    return {
        uploads,
        addFiles,
        removeFile,
        retryUpload,
        clearAll,
        isUploading,
        successfulUploads,
    };
}
