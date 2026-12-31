/**
 * Unified Upload Hook.
 *
 * A production-ready hook for handling file uploads with:
 * - Unified state management for images, PDF documents, and videos
 * - Fast-path multipart (`/api/py/upload/*`) for files <= 4 MiB
 * - Quarantined 3-step GCS resumable upload (D1-B) for files > 4 MiB
 * - Shared App Check header helper (`getAppCheckHeader`) with retry + diagnostics
 * - AbortController for request cancellation (including best-effort staging abort)
 * - Wake Lock to prevent screen sleep during uploads
 * - Automatic compression for large images
 * - Videos prepared in the browser (720p MP4, chosen part only) when it can
 */
import { useState, useCallback, useRef, useEffect } from 'react';
import { getAppCheckHeader } from '@/lib/api-client';
import { useAuth } from './useAuth';
import type {
    UploadItem,
    UploadStatus,
    MediaAsset,
    VideoRange,
    SignedUploadInitRequest,
    SignedUploadInitResponse,
    SignedUploadMediaKind,
} from '@/types/media';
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
    shouldUseSignedUpload,
    getUploadEndpoint,
    isAllowedType,
} from '@/lib/compression-utils';
import { logger } from '@/lib/logger';
import {
    MAX_UPLOAD_VIDEO_BYTES,
    canCompressVideoInBrowser,
    compressVideo,
    maxRawVideoBytes,
} from '@/lib/video/compress-video';

// =============================================================================
// CONFIGURATION
// =============================================================================

interface UseUploadOptions {
    /** Maximum file size in bytes (default: 100MB) */
    maxSize?: number;
    /** Allowed MIME type patterns (default: image/*, video/*, application/pdf) */
    allowedTypes?: string[];
    /** Session ID (= project ID) for organizing uploads */
    sessionId?: string;
    /** Room of the project the uploaded media belongs to (Phase 138) */
    roomId?: string | null;
    /** Optional callback fired whenever an individual upload completes */
    onItemSuccess?: (item: UploadItem, asset: MediaAsset) => void;
}

const MAX_IMAGE_SIZE = 10 * 1024 * 1024; // 10MB (matches backend MAX_IMAGE_SIZE)
const MAX_DOCUMENT_SIZE = 15 * 1000 * 1000; // 15MB (matches backend MAX_DOCUMENT_SIZE)
const HEIC_MIMES = new Set(['image/heic', 'image/heif']);
/** Share of the progress bar taken by the preparation of a video. */
const VIDEO_PREPARE_PROGRESS = 15;

const DEFAULT_OPTIONS = {
    maxSize: 100 * 1024 * 1024, // 100MB
    allowedTypes: ['image/*', 'video/*', 'application/pdf'],
    sessionId: '',
    roomId: null as string | null,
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

function resolveMediaKind(mimeType: string): SignedUploadMediaKind {
    if (mimeType.startsWith('image/')) return 'image';
    if (mimeType.startsWith('video/')) return 'video';
    if (mimeType === 'application/pdf') return 'document';
    throw new Error(`Unsupported file type: ${mimeType}`);
}

async function resolveAppCheckHeaders(): Promise<Record<string, string>> {
    if (process.env.NEXT_PUBLIC_ENABLE_APP_CHECK !== 'true') {
        return {};
    }
    return getAppCheckHeader();
}

// =============================================================================
// HOOK
// =============================================================================

export function useUpload(options: UseUploadOptions = {}) {
    const {
        maxSize = DEFAULT_OPTIONS.maxSize,
        allowedTypes = DEFAULT_OPTIONS.allowedTypes,
        sessionId = DEFAULT_OPTIONS.sessionId,
        roomId = DEFAULT_OPTIONS.roomId,
        onItemSuccess,
    } = options;
    const { user, refreshToken, signInAnonymously } = useAuth();

    // State: Record of uploads keyed by ID (mirrored in a ref to avoid stale closures in retry/clear)
    const [uploads, setUploads] = useState<Record<string, UploadItem>>({});
    const uploadsRef = useRef<Record<string, UploadItem>>({});
    const onItemSuccessRef = useRef(onItemSuccess);
    useEffect(() => {
        onItemSuccessRef.current = onItemSuccess;
    }, [onItemSuccess]);

    // What is running and what succeeded, in refs: they outlive the component, the state does not.
    const runningRef = useRef<Set<Promise<void>>>(new Set());
    const succeededRef = useRef<Map<string, UploadItem>>(new Map());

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
                logger.debug('[useUpload] Screen wake lock acquired');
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
                logger.debug('[useUpload] Screen wake lock released');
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
            setUploads((prev) => {
                if (!prev[id]) return prev;
                const next = { ...prev, [id]: { ...prev[id], ...partial } };
                uploadsRef.current = next;
                return next;
            });
        },
        []
    );

    // ==========================================================================
    // D1-B: 3-STEP QUARANTINED GCS RESUMABLE UPLOAD
    // ==========================================================================

    const uploadViaSignedResumable = useCallback(
        async (
            item: UploadItem,
            fileToUpload: File | Blob,
            effectiveMime: string,
            initialToken: string,
            initialAppCheckHeaders: Record<string, string>,
            controller: AbortController
        ): Promise<MediaAsset> => {
            const mediaKind = resolveMediaKind(effectiveMime);
            const initBody: SignedUploadInitRequest = {
                session_id: sessionId,
                room_id: roomId ?? null,
                media_kind: mediaKind,
                // A prepared video is another file (.mp4) than the picked one.
                filename: (fileToUpload instanceof File ? fileToUpload.name : item.file.name) || 'upload',
                mime_type: effectiveMime,
                size_bytes: fileToUpload.size,
            };

            // Step 1: Reserve quota & mint quarantined resumable upload URL
            let initResp: Response;
            try {
                initResp = await fetch('/api/py/upload/signed/init', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        Authorization: `Bearer ${initialToken}`,
                        ...initialAppCheckHeaders,
                    },
                    body: JSON.stringify(initBody),
                    signal: controller.signal,
                    cache: 'no-store',
                });
            } catch (err) {
                if (err instanceof DOMException && err.name === 'AbortError') throw err;
                throw new UploadError(networkUploadFailure());
            }

            if (!initResp.ok) {
                const text = await initResp.text().catch(() => '');
                throw new UploadError(parseUploadError(initResp.status, text));
            }

            let initData: SignedUploadInitResponse;
            try {
                initData = (await initResp.json()) as SignedUploadInitResponse;
            } catch {
                throw new UploadError({ message: 'Risposta del server non valida.', retryable: true });
            }

            const sendBestEffortAbort = () => {
                void (async () => {
                    try {
                        const abortToken = (await refreshToken()) ?? initialToken;
                        const abortAppCheck = await resolveAppCheckHeaders();
                        await fetch('/api/py/upload/signed/abort', {
                            method: 'POST',
                            headers: {
                                'Content-Type': 'application/json',
                                Authorization: `Bearer ${abortToken}`,
                                ...abortAppCheck,
                            },
                            body: JSON.stringify({
                                session_id: sessionId,
                                upload_id: initData.upload_id,
                            }),
                            cache: 'no-store',
                        });
                    } catch {
                        // Best effort: GCS lifecycle cleans uncompleted staging objects.
                    }
                })();
            };

            if (controller.signal.aborted) {
                sendBestEffortAbort();
                throw new DOMException('Upload cancelled', 'AbortError');
            }

            // Step 2: Stream bytes directly to GCS resumable upload URL
            try {
                await new Promise<void>((resolve, reject) => {
                    const xhr = new XMLHttpRequest();

                    xhr.upload.onprogress = (e) => {
                        if (e.lengthComputable) {
                            const percent = Math.round((e.loaded / e.total) * 70) + 20; // 20-90%
                            updateItem(item.id, { progress: percent });
                        }
                    };

                    xhr.onload = () => {
                        if (xhr.status >= 200 && xhr.status < 300) {
                            resolve();
                        } else {
                            reject(new UploadError(parseUploadError(xhr.status, xhr.responseText)));
                        }
                    };

                    xhr.onerror = () => reject(new UploadError(networkUploadFailure()));
                    xhr.onabort = () => reject(new DOMException('Upload cancelled', 'AbortError'));

                    controller.signal.addEventListener('abort', () => xhr.abort(), { once: true });

                    xhr.open('PUT', initData.upload_url);
                    xhr.setRequestHeader('Content-Type', initData.content_type);
                    xhr.send(fileToUpload);
                });
            } catch (err) {
                sendBestEffortAbort();
                throw err;
            }

            if (controller.signal.aborted) {
                sendBestEffortAbort();
                throw new DOMException('Upload cancelled', 'AbortError');
            }

            updateItem(item.id, { progress: 95 });

            // Step 3: Refresh auth/App Check tokens (large uploads may take minutes) and finalize
            const completeToken = (await refreshToken()) ?? initialToken;
            const completeAppCheck = await resolveAppCheckHeaders();

            let completeResp: Response;
            try {
                completeResp = await fetch('/api/py/upload/signed/complete', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        Authorization: `Bearer ${completeToken}`,
                        ...completeAppCheck,
                    },
                    body: JSON.stringify({
                        session_id: sessionId,
                        upload_id: initData.upload_id,
                    }),
                    signal: controller.signal,
                    cache: 'no-store',
                });
            } catch (err) {
                if (err instanceof DOMException && err.name === 'AbortError') {
                    sendBestEffortAbort();
                    throw err;
                }
                throw new UploadError(networkUploadFailure());
            }

            if (!completeResp.ok) {
                const text = await completeResp.text().catch(() => '');
                throw new UploadError(parseUploadError(completeResp.status, text));
            }

            try {
                return (await completeResp.json()) as MediaAsset;
            } catch {
                throw new UploadError({ message: 'Risposta del server non valida.', retryable: false });
            }
        },
        [refreshToken, roomId, sessionId, updateItem]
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
                let effectiveMime = item.file.type;
                let isCut = false;
                let mayWorkNextTime = false;

                // COMPRESSION STRATEGY: Compress images (and transcode HEIC -> JPEG when supported)
                if (shouldCompress(item.file.type)) {
                    updateItem(item.id, { status: 'compressing', progress: 10 });
                    try {
                        const compressed = await compressImage(item.file);
                        fileToUpload = new File([compressed], item.file.name, {
                            type: 'image/jpeg',
                        });
                        effectiveMime = 'image/jpeg';
                        logger.debug(
                            `[useUpload] Compressed ${item.file.name}: ${(item.file.size / 1024 / 1024).toFixed(2)}MB -> ${(fileToUpload.size / 1024 / 1024).toFixed(2)}MB`
                        );
                    } catch (err) {
                        if (HEIC_MIMES.has(item.file.type.toLowerCase())) {
                            updateItem(item.id, {
                                status: 'error',
                                retryable: false,
                                error: `Questo browser non supporta il formato HEIC/HEIF. Esporta la foto in JPG o PNG e riprova. ${CONTACT_SYD}`,
                            });
                            return;
                        }
                        console.error('[useUpload] Compression failed, using original:', err);
                    }
                }

                // Videos: smaller, and only the chosen part. `null` leaves the original.
                if (item.file.type.startsWith('video/') && canCompressVideoInBrowser()) {
                    updateItem(item.id, { status: 'compressing', progress: 0 });
                    const prepared = await compressVideo(item.file, {
                        clip: item.clip,
                        signal: controller.signal,
                        onTemporaryFailure: () => {
                            mayWorkNextTime = true;
                        },
                        onProgress: (done) =>
                            updateItem(item.id, { progress: Math.round(done * VIDEO_PREPARE_PROGRESS) }),
                    });
                    if (prepared) {
                        fileToUpload = prepared.file;
                        effectiveMime = prepared.file.type;
                        isCut = prepared.trimmed;
                    }
                }

                if (controller.signal.aborted) return;

                if (
                    effectiveMime.startsWith('video/') &&
                    fileToUpload.size > Math.min(maxSize, MAX_UPLOAD_VIDEO_BYTES)
                ) {
                    updateItem(item.id, {
                        status: 'error',
                        retryable: mayWorkNextTime,
                        error: mayWorkNextTime
                            ? 'Non siamo riusciti a preparare il video. Tieni aperta questa pagina e riprova.'
                            : 'Non riusciamo a ridurre questo video sotto i 100 MB. Scegline uno più breve o registrato a qualità più bassa.',
                    });
                    return;
                }

                // Enforce the backend image size limit after client-side compression.
                if (
                    effectiveMime.startsWith('image/') &&
                    fileToUpload.size > Math.min(maxSize, MAX_IMAGE_SIZE)
                ) {
                    updateItem(item.id, {
                        status: 'error',
                        retryable: false,
                        error: 'Il file supera la dimensione massima consentita.',
                    });
                    return;
                }

                // GET AUTH TOKEN & ENSURE IDENTITY
                updateItem(item.id, { status: 'uploading', progress: 20 });

                // Anonymous sign-in if guest
                if (!user) {
                    logger.debug('[useUpload] No user found, attempting anonymous sign-in...');
                    await signInAnonymously();
                }

                const token = await refreshToken();
                if (!token) {
                    // Same wording and no-retry as a 401 from the server.
                    throw new UploadError(parseUploadError(401, ''));
                }

                // GET APP CHECK HEADER (shared helper with forceRefresh retry + X-AppCheck-Error)
                const appCheckHeaders = await resolveAppCheckHeaders();

                // Removed while it was being prepared: the request below only hears of a later abort.
                if (controller.signal.aborted) return;

                let result: MediaAsset;

                if (sessionId && shouldUseSignedUpload(fileToUpload.size, effectiveMime)) {
                    // D1-B: Quarantined direct-to-GCS resumable upload (> 4 MiB)
                    result = await uploadViaSignedResumable(
                        item,
                        fileToUpload,
                        effectiveMime,
                        token,
                        appCheckHeaders,
                        controller
                    );
                } else {
                    // Fast-path single-RTT multipart upload (<= 4 MiB)
                    const endpoint = getUploadEndpoint(effectiveMime);

                    const formData = new FormData();
                    formData.append('file', fileToUpload);
                    if (
                        sessionId &&
                        (effectiveMime.startsWith('image/') ||
                            effectiveMime.startsWith('video/') ||
                            effectiveMime === 'application/pdf')
                    ) {
                        formData.append('session_id', sessionId);
                        if (roomId) formData.append('room_id', roomId);
                    }

                    result = await new Promise<MediaAsset>((resolve, reject) => {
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
                                    reject(new UploadError({ message: 'Risposta del server non valida.', retryable: false }));
                                }
                            } else {
                                reject(new UploadError(parseUploadError(xhr.status, xhr.responseText)));
                            }
                        };

                        xhr.onerror = () => reject(new UploadError(networkUploadFailure()));
                        xhr.onabort = () => reject(new DOMException('Upload cancelled', 'AbortError'));

                        controller.signal.addEventListener('abort', () => xhr.abort(), { once: true });

                        xhr.open('POST', endpoint);
                        xhr.setRequestHeader('Authorization', `Bearer ${token}`);
                        for (const [headerKey, headerValue] of Object.entries(appCheckHeaders)) {
                            xhr.setRequestHeader(headerKey, headerValue);
                        }
                        xhr.send(formData);
                    });
                }

                // SUCCESS
                const done: Partial<UploadItem> = {
                    status: 'success',
                    progress: 100,
                    serverData: result,
                    roomId,
                    // The uploaded file is the chosen part: its offsets would cut it again. Cleared
                    // only now, so that a retry still prepares the same part.
                    ...(isCut ? { clip: undefined } : {}),
                };
                const completedItem: UploadItem = { ...item, ...done };
                updateItem(item.id, done);
                succeededRef.current.set(item.id, completedItem);
                onItemSuccessRef.current?.(completedItem, result);
                logger.debug(`[useUpload] Upload complete: ${item.file.name}`);

            } catch (err: unknown) {
                if (err instanceof DOMException && err.name === 'AbortError') {
                    logger.debug(`[useUpload] Upload cancelled: ${item.file.name}`);
                    return; // Don't update state, item is being removed
                }

                const failure: UploadFailure =
                    err instanceof UploadError ? err.failure : parseUploadError(0, '');
                updateItem(item.id, { status: 'error', error: failure.message, retryable: failure.retryable });
                console.error(`[useUpload] Upload failed: ${item.file.name}`, err);

            } finally {
                activeUploadsRef.current--;
                if (activeUploadsRef.current === 0) {
                    await releaseWakeLock();
                }
            }
        },
        [
            maxSize,
            refreshToken,
            sessionId,
            roomId,
            updateItem,
            requestWakeLock,
            releaseWakeLock,
            signInAnonymously,
            uploadViaSignedResumable,
            user,
        ]
    );

    const run = useCallback(
        (item: UploadItem) => {
            const task: Promise<void> = processUpload(item).finally(() => runningRef.current.delete(task));
            runningRef.current.add(task);
        },
        [processUpload]
    );

    /** Once nothing is running: everything that succeeded. Also answers after the component is gone. */
    const settled = useCallback(async (): Promise<UploadItem[]> => {
        while (runningRef.current.size > 0) await Promise.allSettled([...runningRef.current]);
        return [...succeededRef.current.values()];
    }, []);

    // ==========================================================================
    // ADD FILES
    // ==========================================================================

    const addFiles = useCallback(
        async (files: File[], clips?: ReadonlyMap<File, VideoRange>) => {
            const validFiles: UploadItem[] = [];
            const rejectedFiles: UploadItem[] = [];

            for (const file of files) {
                if (!isAllowedType(file, allowedTypes)) {
                    console.warn(`[useUpload] Rejecting unsupported file: ${file.name} (${file.type})`);
                    rejectedFiles.push(
                        createRejectedUploadItem(file, `Formato file non supportato. ${CONTACT_SYD}`)
                    );
                    continue;
                }

                // A video that will be prepared may be heavier than the upload cap, checked after.
                const effectiveMaxSize =
                    file.type === 'application/pdf'
                        ? Math.min(maxSize, MAX_DOCUMENT_SIZE)
                        : file.type.startsWith('video/') && canCompressVideoInBrowser()
                          ? maxRawVideoBytes()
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

            const newUploads: Record<string, UploadItem> = {};
            [...rejectedFiles, ...validFiles].forEach((item) => {
                newUploads[item.id] = item;
            });
            setUploads((prev) => {
                const next = { ...prev, ...newUploads };
                uploadsRef.current = next;
                return next;
            });

            validFiles.forEach(run);
        },
        [allowedTypes, maxSize, run]
    );

    // ==========================================================================
    // REMOVE FILE
    // ==========================================================================

    const removeFile = useCallback((id: string) => {
        succeededRef.current.delete(id);
        setUploads((prev) => {
            const item = prev[id];
            if (!item) return prev;

            if (item.abortController) {
                item.abortController.abort();
            }

            if (item.previewUrl) {
                URL.revokeObjectURL(item.previewUrl);
            }

            const next = { ...prev };
            delete next[id];
            uploadsRef.current = next;
            return next;
        });
    }, []);

    // ==========================================================================
    // RETRY FAILED UPLOAD
    // ==========================================================================

    const retryUpload = useCallback(
        (id: string) => {
            const current = uploadsRef.current[id];
            if (!current || current.status !== 'error') return;

            const resetItem: UploadItem = {
                ...current,
                status: 'idle' as UploadStatus,
                progress: 0,
                error: undefined,
                retryable: undefined,
                abortController: undefined,
            };

            uploadsRef.current = { ...uploadsRef.current, [id]: resetItem };
            setUploads((prev) => (prev[id] ? { ...prev, [id]: resetItem } : prev));
            run(resetItem);
        },
        [run]
    );

    // ==========================================================================
    // CLEAR ALL
    // ==========================================================================

    const clearAll = useCallback(() => {
        Object.values(uploadsRef.current).forEach((item) => {
            if (item.abortController) item.abortController.abort();
            if (item.previewUrl) URL.revokeObjectURL(item.previewUrl);
        });
        uploadsRef.current = {};
        succeededRef.current.clear();
        setUploads({});
    }, []);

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
        settled,
        isUploading,
        successfulUploads,
    };
}
