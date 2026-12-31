'use client';

/* eslint-disable @next/next/no-img-element */

import { useState, useCallback, useContext, useRef, useEffect } from 'react';
import { Upload, X, FileText, Image as ImageIcon, Video, CheckCircle2, AlertCircle, Camera, RotateCcw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
    DialogTrigger,
} from '@/components/ui/dialog';
import { validateFileForUpload } from '@/lib/validation/file-upload-schema';
import { validateVideo } from '@/lib/media-utils';
import { useUpload } from '@/hooks/useUpload';
import { useAuth } from '@/hooks/useAuth';
import { useRouter } from 'next/navigation';
import { SydLoader } from '@/components/ui/SydLoader';
import { VideoTrimmer } from '@/components/chat/VideoTrimmer';
import { useVideoTrimQueue } from '@/hooks/useVideoTrimQueue';
import { ChatContext } from '@/hooks/useChatContext';
import { openChat } from '@/lib/chat-events';
import { buildMediaPayload, hasTurnMedia } from '@/lib/chat/message-media';
import type { UploadItem, VideoRange } from '@/types/media';

export interface UploadedFile {
    file: File;
    id: string;
    preview?: string;
    progress: number;
    status: 'pending' | 'uploading' | 'success' | 'error';
    error?: string;
    retryable?: boolean;
    url?: string;
    /** Part of a video the user chose. */
    clip?: VideoRange;
    /** A video being made smaller before the upload. */
    preparing?: boolean;
}

interface FileUploaderProps {
    projectId: string;
    /** Room of the house the files are filed in (null: not filed yet). */
    roomId?: string | null;
    onUploadComplete?: (files: UploadedFile[]) => void;
    maxFiles?: number;
}

function toUploadedFile(item: UploadItem): UploadedFile {
    const status: UploadedFile['status'] =
        item.status === 'compressing' || item.status === 'uploading'
            ? 'uploading'
            : item.status === 'idle'
                ? 'pending'
                : item.status;
    return {
        id: item.id,
        file: item.file,
        preview: item.file.type.startsWith('image/') && item.previewUrl ? item.previewUrl : undefined,
        progress: item.progress,
        status,
        error: item.error,
        retryable: item.retryable,
        url: item.serverData?.url,
        preparing: item.status === 'compressing' && item.file.type.startsWith('video/'),
    };
}

export function FileUploader({ projectId, roomId = null, onUploadComplete, maxFiles = 10 }: FileUploaderProps) {
    // Staged files waiting for the user to click "Carica N File" (or rejected client-side before upload).
    const [stagedFiles, setStagedFiles] = useState<UploadedFile[]>([]);
    const [cameraError, setCameraError] = useState<string | null>(null);
    const [isDragging, setIsDragging] = useState(false);
    const [isUploadDialogOpen, setIsUploadDialogOpen] = useState(false);
    const fileInputRef = useRef<HTMLInputElement>(null);
    const cameraInputRef = useRef<HTMLInputElement>(null);
    const previewUrlsRef = useRef<Set<string>>(new Set());
    const wasUploadingRef = useRef(false);
    /** Uploads already handed over: a later batch does not send them again. */
    const handledIdsRef = useRef<Set<string>>(new Set());
    /** Project the running batch is being uploaded to. */
    const batchProjectRef = useRef<string | null>(null);
    // Read directly, not through useChatContext: the uploader also works without a chat.
    const chat = useContext(ChatContext);
    const { user } = useAuth();
    const router = useRouter();

    // Backend-validated upload pipeline (multipart <= 4 MiB, D1-B resumable > 4 MiB)
    const {
        uploads,
        addFiles: startBackendUploads,
        removeFile: removeBackendUpload,
        retryUpload: retryBackendUpload,
        isUploading,
        settled,
    } = useUpload({
        sessionId: projectId,
        roomId,
        maxSize: 100 * 1024 * 1024,
    });

    // Cleanup local staged previews on unmount to prevent memory leaks
    useEffect(() => {
        const urls = previewUrlsRef.current;
        return () => {
            urls.forEach((url) => URL.revokeObjectURL(url));
            urls.clear();
        };
    }, []);

    /** Shows SYD the files not handed over yet, only in the chat of the project they went to. */
    const sendToChat = useCallback((items: UploadItem[]) => {
        const batch = items.filter((u) => !handledIdsRef.current.has(u.id));
        if (batch.length === 0) return batch;
        batch.forEach((u) => handledIdsRef.current.add(u.id));

        const payload = buildMediaPayload(batch, roomId);
        const sameChat = chat?.sessionId === (batchProjectRef.current ?? projectId);
        if (chat && sameChat && hasTurnMedia(payload.mediaUrls, payload)) {
            openChat();
            chat.sendUploadedMedia(payload.mediaUrls, payload);
        }
        return batch;
    }, [chat, projectId, roomId]);

    // Once a batch is complete: fire onUploadComplete and show the files to SYD in the chat
    useEffect(() => {
        if (isUploading) {
            if (!wasUploadingRef.current) batchProjectRef.current = projectId;
            wasUploadingRef.current = true;
            return;
        }
        if (!wasUploadingRef.current) return;

        const items = Object.values(uploads);
        // A failed file (to retry or remove) or one not started yet: the batch is not complete.
        if (items.some((u) => u.status !== 'success')) return;
        wasUploadingRef.current = false;

        const batch = sendToChat(items);
        if (batch.length > 0) onUploadComplete?.(batch.map(toUploadedFile));
    }, [isUploading, uploads, onUploadComplete, projectId, sendToChat]);

    // The drawer can be closed while the files are still on their way: the uploads go on, so what
    // succeeds is still sent. Nothing left to close: onUploadComplete stays quiet.
    const sendToChatRef = useRef(sendToChat);
    useEffect(() => {
        sendToChatRef.current = sendToChat;
    }, [sendToChat]);
    useEffect(() => () => {
        void settled().then((items) => sendToChatRef.current(items));
    }, [settled]);

    const uploadItems = Object.values(uploads);
    const totalCurrentFiles = stagedFiles.length + uploadItems.length;

    /** Stages as many as there is room for. */
    const stage = useCallback(
        (nextStaged: UploadedFile[]) => {
            setStagedFiles((prev) => {
                const remainingSlots = Math.max(0, maxFiles - uploadItems.length - prev.length);
                const accepted = nextStaged.slice(0, remainingSlots);
                const discarded = nextStaged.slice(remainingSlots);
                for (const item of discarded) {
                    if (item.preview) {
                        URL.revokeObjectURL(item.preview);
                        previewUrlsRef.current.delete(item.preview);
                    }
                }
                return [...prev, ...accepted];
            });
        },
        [maxFiles, uploadItems.length]
    );

    // Videos are staged once their part to keep has been chosen.
    const { trimVideos, trimmerKey, trimmerProps } = useVideoTrimQueue((videos, clips) => {
        stage(
            videos.map((file) => ({
                file,
                id: crypto.randomUUID(),
                progress: 0,
                status: 'pending',
                clip: clips.get(file),
            }))
        );
    });

    const addFiles = useCallback(
        async (newFiles: FileList | File[]) => {
            const fileArray = Array.from(newFiles);
            const nextStaged: UploadedFile[] = [];
            const videos: File[] = [];

            for (const file of fileArray) {
                if (file.type.startsWith('video/')) {
                    const videoValidation = await validateVideo(file);
                    if (!videoValidation.valid) {
                        nextStaged.push({
                            file,
                            id: crypto.randomUUID(),
                            progress: 0,
                            status: 'error',
                            retryable: false,
                            error: videoValidation.error ?? 'Video non valido.',
                        });
                        continue;
                    }
                }

                const validation = validateFileForUpload(file);
                if (!validation.valid) {
                    nextStaged.push({
                        file,
                        id: crypto.randomUUID(),
                        progress: 0,
                        status: 'error',
                        retryable: false,
                        error: validation.error,
                    });
                    continue;
                }

                if (file.type.startsWith('video/')) {
                    videos.push(file);
                    continue;
                }

                let preview: string | undefined;
                if (file.type.startsWith('image/')) {
                    preview = URL.createObjectURL(file);
                    previewUrlsRef.current.add(preview);
                }

                nextStaged.push({
                    file,
                    id: crypto.randomUUID(),
                    preview,
                    progress: 0,
                    status: 'pending',
                });
            }

            stage(nextStaged);

            // No trimming of a video there is no room for.
            const room = maxFiles - uploadItems.length - stagedFiles.length - nextStaged.length;
            const toTrim = videos.slice(0, Math.max(0, room));
            if (toTrim.length > 0) trimVideos(toTrim);
        },
        [maxFiles, uploadItems.length, stagedFiles.length, stage, trimVideos]
    );

    const uploadAll = async () => {
        const pendingFiles = stagedFiles.filter((f) => f.status === 'pending');
        if (pendingFiles.length === 0) return;

        // Release staged preview URLs (useUpload creates and manages its own)
        for (const f of pendingFiles) {
            if (f.preview) {
                URL.revokeObjectURL(f.preview);
                previewUrlsRef.current.delete(f.preview);
            }
        }
        setStagedFiles((prev) => prev.filter((f) => f.status !== 'pending'));

        const clips = new Map(pendingFiles.flatMap((f) => (f.clip ? [[f.file, f.clip] as const] : [])));
        await startBackendUploads(pendingFiles.map((f) => f.file), clips);
    };

    const removeStagedFile = (id: string) => {
        setStagedFiles((prev) => {
            const target = prev.find((f) => f.id === id);
            if (target?.preview) {
                URL.revokeObjectURL(target.preview);
                previewUrlsRef.current.delete(target.preview);
            }
            return prev.filter((f) => f.id !== id);
        });
    };

    const handleDrop = useCallback(
        (e: React.DragEvent<HTMLDivElement>) => {
            e.preventDefault();
            setIsDragging(false);

            if (e.dataTransfer.files) {
                void addFiles(e.dataTransfer.files);
            }
        },
        [addFiles]
    );

    const handleDragOver = useCallback((e: React.DragEvent<HTMLDivElement>) => {
        e.preventDefault();
        setIsDragging(true);
    }, []);

    const handleDragLeave = useCallback((e: React.DragEvent<HTMLDivElement>) => {
        e.preventDefault();
        setIsDragging(false);
    }, []);

    const handleFileInput = (e: React.ChangeEvent<HTMLInputElement>) => {
        if (e.target.files) {
            void addFiles(e.target.files);
            e.target.value = '';
        }
    };

    const getFileIcon = (file: File) => {
        if (file.type.startsWith('image/')) return <ImageIcon className="w-6 h-6" />;
        if (file.type.startsWith('video/')) return <Video className="w-6 h-6" />;
        return <FileText className="w-6 h-6" />;
    };

    const getStatusIcon = (status: UploadedFile['status']) => {
        switch (status) {
            case 'uploading':
                return <SydLoader size="sm" />;
            case 'success':
                return <CheckCircle2 className="w-5 h-5 text-success-ink" />;
            case 'error':
                return <AlertCircle className="w-5 h-5 text-danger-ink" />;
            default:
                return null;
        }
    };

    const combinedRows: Array<{ data: UploadedFile; source: 'staged' | 'backend' }> = [
        ...uploadItems.map((item) => ({ data: toUploadedFile(item), source: 'backend' as const })),
        ...stagedFiles.map((item) => ({ data: item, source: 'staged' as const })),
    ];

    const pendingCount = stagedFiles.filter((f) => f.status === 'pending').length;

    return (
        <div className="space-y-6">
            {/* Drop Zone */}
            {user?.isAnonymous ? (
                <div className="border-2 border-dashed border-line rounded-2xl p-12 text-center bg-surface">
                    <AlertCircle className="w-16 h-16 mx-auto mb-4 text-accent-ink" />
                    <h3 className="text-xl font-bold text-ink mb-2">
                        Login Richiesto
                    </h3>
                    <p className="text-ink-muted mb-6">
                        Devi essere registrato per caricare file nella tua casa.
                    </p>
                    <button
                        type="button"
                        onClick={() => router.push('/auth')}
                        className="px-6 py-2 bg-accent text-on-accent font-bold rounded-xl hover:bg-accent transition-all focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-accent"
                    >
                        Accedi o Registrati
                    </button>
                </div>
            ) : (
                <div
                    onDrop={handleDrop}
                    onDragOver={handleDragOver}
                    onDragLeave={handleDragLeave}
                    className={`
                        relative border-2 border-dashed rounded-2xl p-8 sm:p-12 text-center
                        transition-all duration-300
                        ${isDragging
                            ? 'border-accent bg-accent-subtle scale-[1.02]'
                            : 'border-line bg-surface hover:border-accent hover:bg-surface-muted'
                        }
                    `}
                >
                    <input
                        ref={fileInputRef}
                        type="file"
                        multiple
                        accept="image/*,application/pdf,video/*"
                        onChange={handleFileInput}
                        className="hidden"
                    />
                    {/* Enterprise Mobile Capture Pattern */}
                    <input
                        ref={cameraInputRef}
                        type="file"
                        accept="image/*,video/mp4,video/quicktime;capture=camera"
                        capture="environment"
                        onChange={handleFileInput}
                        className="hidden"
                    />

                    <Upload className="w-16 h-16 mx-auto mb-6 text-accent-ink" />

                    <Dialog open={isUploadDialogOpen} onOpenChange={setIsUploadDialogOpen}>
                        <DialogTrigger asChild>
                            <div className="flex justify-center mb-6">
                                <Button
                                    variant="primary"
                                    disabled={totalCurrentFiles >= maxFiles}
                                    className="bg-accent text-on-accent hover:bg-accent w-full sm:w-auto font-bold shadow-lg"
                                >
                                    <Upload className="w-4 h-4 mr-2" /> Carica File
                                </Button>
                            </div>
                        </DialogTrigger>
                        <DialogContent className="sm:max-w-md bg-canvas border-line z-[100]">
                            <DialogHeader>
                                <DialogTitle className="text-ink">Scegli la modalità di caricamento</DialogTitle>
                                <DialogDescription className="text-ink-muted">
                                    Vuoi scattare una foto/video dal vivo o caricare un file esistente?
                                </DialogDescription>
                            </DialogHeader>
                            <div className="grid gap-4 py-4">
                                <Button
                                    variant="secondary"
                                    className="h-16 justify-start px-6 bg-surface border-line hover:border-accent hover:bg-surface-muted text-ink transition-all"
                                    onClick={async (e) => {
                                        e.stopPropagation();
                                        setCameraError(null);
                                        setIsUploadDialogOpen(false);

                                        try {
                                            if (navigator.permissions && navigator.permissions.query) {
                                                const status = await navigator.permissions.query({ name: 'camera' as PermissionName });
                                                if (status.state === 'denied') {
                                                    setCameraError(
                                                        "Permessi fotocamera negati. Abilita l'accesso nelle impostazioni del browser o del dispositivo."
                                                    );
                                                    return;
                                                }
                                            }
                                        } catch (err) {
                                            console.warn('Permission query not supported', err);
                                        }

                                        setTimeout(() => cameraInputRef.current?.click(), 100);
                                    }}
                                >
                                    <Camera className="w-6 h-6 mr-4 text-accent-ink" />
                                    <div className="flex flex-col items-start">
                                        <span className="font-semibold text-base">Fotocamera / Videocamera</span>
                                        <span className="text-xs text-ink-muted">Scatta dal vivo con il dispositivo</span>
                                    </div>
                                </Button>
                                <Button
                                    variant="secondary"
                                    className="h-16 justify-start px-6 bg-surface border-line hover:border-accent hover:bg-surface-muted text-ink transition-all"
                                    onClick={(e) => {
                                        e.stopPropagation();
                                        setCameraError(null);
                                        setIsUploadDialogOpen(false);
                                        setTimeout(() => fileInputRef.current?.click(), 100);
                                    }}
                                >
                                    <ImageIcon className="w-6 h-6 mr-4 text-accent-ink" />
                                    <div className="flex flex-col items-start">
                                        <span className="font-semibold text-base">Galleria o Documenti</span>
                                        <span className="text-xs text-ink-muted">Scegli file già salvati</span>
                                    </div>
                                </Button>
                            </div>
                        </DialogContent>
                    </Dialog>

                    <h3 className="text-xl font-bold text-ink mb-2 hidden sm:block">
                        oppure trascina i file qui
                    </h3>
                    <p className="text-sm text-ink-subtle mt-4">
                        Immagini (JPG, PNG, WEBP) • PDF • Video (MP4, MOV)
                    </p>
                    <p className="text-xs text-ink-muted mt-2">
                        Max {maxFiles} file • Immagini: 10MB • PDF: 15MB • Video: fino a 60 s
                    </p>
                </div>
            )}

            {/* Inline camera permission notice */}
            {cameraError && (
                <div
                    role="alert"
                    data-testid="camera-error"
                    className="rounded-xl border border-danger-ink bg-danger-subtle px-4 py-3 text-sm text-danger-ink flex items-center justify-between gap-3"
                >
                    <span>{cameraError}</span>
                    <button
                        type="button"
                        aria-label="Chiudi avviso fotocamera"
                        onClick={() => setCameraError(null)}
                        className="p-1 rounded-lg hover:bg-surface focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-accent"
                    >
                        <X className="w-4 h-4" />
                    </button>
                </div>
            )}

            {/* File List */}
            {combinedRows.length > 0 && (
                <div className="space-y-3">
                    {combinedRows.map(({ data: fileData, source }) => (
                        <div
                            key={fileData.id}
                            data-testid="file-row"
                            data-file-status={fileData.status}
                            className="glass border-line p-4 rounded-xl flex items-center gap-4"
                        >
                            {/* File Icon/Preview */}
                            <div className="flex-shrink-0">
                                {fileData.preview ? (
                                    <img
                                        src={fileData.preview}
                                        alt={fileData.file.name}
                                        className="w-12 h-12 rounded-lg object-cover border border-line"
                                    />
                                ) : (
                                    <div className="w-12 h-12 rounded-lg bg-accent-subtle flex items-center justify-center text-accent-ink border border-line">
                                        {getFileIcon(fileData.file)}
                                    </div>
                                )}
                            </div>

                            {/* File Info */}
                            <div className="flex-1 min-w-0">
                                <p className="text-ink font-medium truncate">
                                    {fileData.file.name}
                                </p>
                                <p className="text-sm text-ink-muted">
                                    {(fileData.file.size / 1024 / 1024).toFixed(2)} MB
                                </p>

                                {fileData.preparing && (
                                    <p className="text-xs text-ink-muted mt-1">Preparo il video…</p>
                                )}

                                {/* Progress Bar */}
                                {fileData.status === 'uploading' && (
                                    <div className="mt-2 w-full bg-surface rounded-full h-1.5">
                                        <div
                                            className="bg-accent h-1.5 rounded-full transition-all"
                                            style={{ width: `${fileData.progress}%` }}
                                        />
                                    </div>
                                )}

                                {/* Error Message */}
                                {fileData.error && (
                                    <p data-testid="file-error" className="text-xs text-danger-ink mt-1">
                                        {fileData.error}
                                    </p>
                                )}
                            </div>

                            {/* Retry Button (only when backend marks error as retryable) */}
                            {source === 'backend' && fileData.status === 'error' && fileData.retryable && (
                                <button
                                    type="button"
                                    onClick={() => retryBackendUpload(fileData.id)}
                                    className="flex-shrink-0 inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg bg-surface-muted text-ink border border-line hover:border-accent transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-accent"
                                >
                                    <RotateCcw className="w-3.5 h-3.5" />
                                    Riprova
                                </button>
                            )}

                            {/* Status Icon */}
                            <div className="flex-shrink-0">
                                {getStatusIcon(fileData.status)}
                            </div>

                            {/* Remove / Cancel Button */}
                            <button
                                type="button"
                                aria-label={
                                    fileData.status === 'uploading'
                                        ? `Annulla caricamento ${fileData.file.name}`
                                        : `Rimuovi ${fileData.file.name}`
                                }
                                onClick={() =>
                                    source === 'backend'
                                        ? removeBackendUpload(fileData.id)
                                        : removeStagedFile(fileData.id)
                                }
                                className="flex-shrink-0 p-2 hover:bg-danger-subtle rounded-lg transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-accent"
                            >
                                <X className="w-5 h-5 text-ink-muted hover:text-danger-ink" />
                            </button>
                        </div>
                    ))}
                </div>
            )}

            {/* Upload Button */}
            {pendingCount > 0 && (
                <button
                    type="button"
                    onClick={() => void uploadAll()}
                    className="w-full px-6 py-4 bg-accent text-on-accent font-bold rounded-xl hover:bg-accent transition-all shadow-lg flex items-center justify-center gap-3 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-accent"
                >
                    <Upload className="w-5 h-5" />
                    Carica {pendingCount} {pendingCount === 1 ? 'File' : 'File'}
                </button>
            )}

            <VideoTrimmer key={trimmerKey} {...trimmerProps} />
        </div>
    );
}
