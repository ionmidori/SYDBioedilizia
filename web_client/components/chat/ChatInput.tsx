"use client";

/**
 * ChatInput Component
 *
 * Compact single-row M3 Expressive composer card:
 * - Optional top strip for attachment previews (`FilePreviewItem`) + upload errors
 * - Single bottom-aligned row (`items-end`): Attach left · auto-growing `<textarea>` center ·
 *   hybrid smart action cluster right (Mic only when idle; Mic + Send closely grouped once text
 *   or a completed attachment is ready, or disabled Send fallback when dictation is unsupported)
 * - Clean full-width voice bar during recording/transcribing with stable live-region mount
 * - Dismissible inline alerts (`ComposerAlert`) replacing blocking `window.alert()`
 *
 * @see hooks/useUpload.ts - Source of upload state
 */
import React, { RefObject, useState, useMemo, useRef, useEffect, useCallback } from 'react';
import Link from 'next/link';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import { Button } from '@/components/ui/button';
import { Send, Paperclip, Loader2 } from 'lucide-react';
import { cn } from '@/lib/utils';
import { M3Spring } from '@/lib/m3-motion';
import type { UploadItem, VideoRange } from '@/types/media';
import { FilePreviewItem } from '@/components/chat/FilePreviewItem';
import { UploadErrorNotice } from '@/components/chat/UploadErrorNotice';
import { ComposerAlert } from '@/components/chat/ComposerAlert';
import { VoiceDictationButton } from '@/components/chat/VoiceDictationButton';
import {
    DEFAULT_MAX_RECORDING_SECONDS,
    useVoiceDictation,
} from '@/hooks/useVoiceDictation';
import {
    DEFAULT_TEXTAREA_MAX_HEIGHT,
    useAutoResizeTextarea,
} from '@/hooks/useAutoResizeTextarea';
import { triggerHaptic } from '@/lib/haptics';
import { validateVideo } from "@/lib/media-utils";
import { AttachmentMenu } from '@/components/chat/AttachmentMenu';
import { VideoTrimmer } from '@/components/chat/VideoTrimmer';

interface ChatInputProps {
    /** Current text input value */
    inputValue: string;
    /** Callback to update input value */
    setInputValue: (value: string) => void;
    /** Callback to submit the message */
    onSubmit: (e?: React.FormEvent) => void;
    /** Is the AI currently generating a response */
    isLoading: boolean;
    /** Upload state from useUpload hook */
    uploads: Record<string, UploadItem>;
    /** Callback when files are selected */
    /** `clips`: the part of each video the user chose. */
    onFileSelect: (files: File[], clips?: ReadonlyMap<File, VideoRange>) => void;
    /** Callback to remove/cancel an upload */
    onRemoveUpload: (id: string) => void;
    /** Callback to retry a failed upload */
    onRetryUpload?: (id: string) => void;
    /** Callback to scroll chat to bottom */
    onScrollToBottom: () => void;
    /** Ref to the hidden file input */
    fileInputRef: RefObject<HTMLInputElement | null>;
    /** Is auth in progress */
    authLoading?: boolean;
}

const MAX_FILES_PER_SELECTION = 3;
/** Same as MAX_TURN_MEDIA in the backend (media_policy.py), which refuses the whole message beyond it. */
const MAX_FILES_PER_MESSAGE = 10;
/** Same as MAX_MESSAGE_CHARS in the backend (main.py). */
export const MAX_MESSAGE_CHARS = 8_000;

/**
 * Chat input component with unified composer card, auto-growing textarea,
 * file upload, voice dictation, and send button.
 */
/** The videos of a selection, whose part is asked one at a time. */
interface TrimSession {
    /** The first one is on screen. */
    queue: readonly File[];
    /** Files to attach after the last video. */
    ready: File[];
    clips: ReadonlyMap<File, VideoRange>;
}

export function ChatInput({
    inputValue,
    setInputValue,
    onSubmit,
    isLoading,
    uploads,
    onFileSelect,
    onRemoveUpload,
    onRetryUpload,
    onScrollToBottom,
    fileInputRef,
    authLoading = false,
}: ChatInputProps) {
    const [isFocused, setIsFocused] = useState(false);
    const [isAttachMenuOpen, setIsAttachMenuOpen] = useState(false);
    const [isDraggingOver, setIsDraggingOver] = useState(false);
    const [fileError, setFileError] = useState<string | null>(null);
    const [trimSession, setTrimSession] = useState<TrimSession | null>(null);
    const reduceMotion = useReducedMotion() ?? false;

    const textareaRef = useRef<HTMLTextAreaElement>(null);
    const attachButtonRef = useRef<HTMLButtonElement>(null);
    const inputValueRef = useRef(inputValue);
    const justWarnedPasteRef = useRef(false);
    const focusCleanupRef = useRef<(() => void) | null>(null);

    const cameraInputRef = useRef<HTMLInputElement>(null);
    const videoInputRef = useRef<HTMLInputElement>(null);
    const galleryPhotoRef = useRef<HTMLInputElement>(null); // Photo Library: image/* only, no capture
    const documentInputRef = useRef<HTMLInputElement>(null); // PDF only
    // Cloud (Google Drive / iCloud Drive): nessun capture → il picker di sistema mostra Drive/iCloud come sorgenti
    const cloudInputRef = useRef<HTMLInputElement>(null);
    const containerRef = useRef<HTMLDivElement>(null);

    useEffect(() => {
        inputValueRef.current = inputValue;
    }, [inputValue]);

    useEffect(() => {
        return () => {
            focusCleanupRef.current?.();
            focusCleanupRef.current = null;
        };
    }, []);

    const handleTranscript = useCallback(
        (transcript: string) => {
            const current = inputValueRef.current;
            const combined = current.trim()
                ? `${current.trimEnd()} ${transcript}`
                : transcript;
            let nextValue = combined;
            if (combined.length > MAX_MESSAGE_CHARS) {
                nextValue = combined.slice(0, MAX_MESSAGE_CHARS);
                setFileError(`Il messaggio può contenere al massimo ${MAX_MESSAGE_CHARS} caratteri.`);
            }
            inputValueRef.current = nextValue;
            setInputValue(nextValue);

            requestAnimationFrame(() => {
                const el = textareaRef.current;
                if (el) {
                    el.focus();
                    el.setSelectionRange(nextValue.length, nextValue.length);
                }
            });
        },
        [setInputValue],
    );

    const voice = useVoiceDictation({
        maxSeconds: DEFAULT_MAX_RECORDING_SECONDS,
        disabled: isLoading || authLoading,
        onTranscript: handleTranscript,
    });

    const isVoiceActive =
        voice.status === 'requesting' ||
        voice.status === 'recording' ||
        voice.status === 'transcribing';

    const isVoiceBarActive =
        voice.status === 'recording' || voice.status === 'transcribing';

    const { start: startVoice } = voice;

    const handleStartVoice = useCallback(() => {
        setIsAttachMenuOpen(false);
        void startVoice();
    }, [startVoice]);

    // Derived state
    const uploadItems = useMemo(() => Object.values(uploads), [uploads]);
    const hasActiveUploads = useMemo(
        () => uploadItems.some((i) => i.status === 'uploading' || i.status === 'compressing'),
        [uploadItems],
    );
    const hasSuccessfulUploads = useMemo(
        () => uploadItems.some((i) => i.status === 'success'),
        [uploadItems],
    );
    // A failed upload still counts while it can be retried: it may yet join the message.
    const freeSlots = useMemo(
        () => MAX_FILES_PER_MESSAGE - uploadItems.filter((i) => i.status !== 'error' || i.retryable !== false).length,
        [uploadItems],
    );
    const isGlobalUploading = hasActiveUploads;
    const hasText = inputValue.trim().length > 0;
    const isAttachmentDisabled =
        isLoading || isGlobalUploading || authLoading || isVoiceActive;
    const isSendDisabled =
        isLoading ||
        authLoading ||
        isVoiceActive ||
        (!hasText && !hasSuccessfulUploads) ||
        hasActiveUploads;
    const showSendButton = !voice.isSupported || hasText || hasSuccessfulUploads;
    const sendButtonTransition = reduceMotion ? { duration: 0 } : M3Spring.standard;

    useAutoResizeTextarea(
        textareaRef,
        inputValue,
        DEFAULT_TEXTAREA_MAX_HEIGHT,
        `${isVoiceBarActive}:${showSendButton}`,
    );

    // Handle click outside to close attachment menu
    useEffect(() => {
        if (!isAttachMenuOpen) return;
        const handleClickOutside = (event: MouseEvent) => {
            if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
                setIsAttachMenuOpen(false);
            }
        };

        document.addEventListener('mousedown', handleClickOutside);
        return () => {
            document.removeEventListener('mousedown', handleClickOutside);
        };
    }, [isAttachMenuOpen]);

    const processSelectedFiles = useCallback(
        async (selected: File[]) => {
            if (selected.length === 0 || isAttachmentDisabled) return;

            const accepted = selected.slice(0, Math.max(0, Math.min(MAX_FILES_PER_SELECTION, freeSlots)));

            setFileError(null);
            if (freeSlots < Math.min(selected.length, MAX_FILES_PER_SELECTION)) {
                setFileError(`Puoi allegare al massimo ${MAX_FILES_PER_MESSAGE} file per messaggio.`);
            } else if (selected.length > MAX_FILES_PER_SELECTION) {
                setFileError(`Puoi selezionare al massimo ${MAX_FILES_PER_SELECTION} file alla volta.`);
            }

            const filesToUpload: File[] = [];
            const videosToTrim: File[] = [];

            for (const file of accepted) {
                if (file.type.startsWith('video/')) {
                    const videoValidation = await validateVideo(file);
                    if (!videoValidation.valid) {
                        setFileError(videoValidation.error ?? 'Video non valido.');
                        continue;
                    }
                    videosToTrim.push(file);
                } else {
                    filesToUpload.push(file);
                }
            }

            if (videosToTrim.length > 0) {
                setTrimSession({ queue: videosToTrim, ready: filesToUpload, clips: new Map() });
            } else if (filesToUpload.length > 0) {
                onFileSelect(filesToUpload);
            }
        },
        [freeSlots, isAttachmentDisabled, onFileSelect],
    );

    const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
        if (e.target.files && e.target.files.length > 0) {
            const selected = Array.from(e.target.files);
            e.target.value = '';
            await processSelectedFiles(selected);
        }
    };

    const handlePaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
        if (isAttachmentDisabled) return;
        const clipboardFiles: File[] = [];
        const items = e.clipboardData?.items;
        if (items) {
            for (const item of Array.from(items)) {
                if (item.kind === 'file') {
                    const file = item.getAsFile();
                    if (file) clipboardFiles.push(file);
                }
            }
        }
        if (clipboardFiles.length === 0 && e.clipboardData?.files?.length) {
            clipboardFiles.push(...Array.from(e.clipboardData.files));
        }
        if (clipboardFiles.length > 0) {
            e.preventDefault();
            void processSelectedFiles(clipboardFiles);
            return;
        }

        const pastedText = e.clipboardData?.getData('text/plain');
        if (pastedText) {
            const target = e.currentTarget;
            const start = target.selectionStart ?? inputValue.length;
            const end = target.selectionEnd ?? inputValue.length;
            const nextLength = inputValue.length - (end - start) + pastedText.length;
            if (nextLength > MAX_MESSAGE_CHARS) {
                justWarnedPasteRef.current = true;
                setFileError(`Il messaggio può contenere al massimo ${MAX_MESSAGE_CHARS} caratteri.`);
            }
        }
    };

    const handleDragOver = (e: React.DragEvent<HTMLDivElement>) => {
        if (isAttachmentDisabled) return;
        if (e.dataTransfer?.types && !Array.from(e.dataTransfer.types).includes('Files')) {
            return;
        }
        e.preventDefault();
        if (!isDraggingOver) setIsDraggingOver(true);
    };

    const handleDragLeave = (e: React.DragEvent<HTMLDivElement>) => {
        if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
        setIsDraggingOver(false);
    };

    const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
        e.preventDefault();
        setIsDraggingOver(false);
        if (isAttachmentDisabled) return;
        const dropped = e.dataTransfer?.files ? Array.from(e.dataTransfer.files) : [];
        if (dropped.length > 0) {
            void processSelectedFiles(dropped);
        }
    };

    /** To the next video, or attach everything after the last one. */
    const continueTrimming = (session: TrimSession) => {
        const queue = session.queue.slice(1);
        if (queue.length > 0) {
            setTrimSession({ ...session, queue });
            return;
        }
        setTrimSession(null);
        if (session.ready.length > 0) onFileSelect(session.ready, session.clips);
    };

    const handleTrimConfirm = (file: File, range?: VideoRange) => {
        if (!trimSession) return;
        const clips = range ? new Map(trimSession.clips).set(file, range) : trimSession.clips;
        continueTrimming({ ...trimSession, ready: [...trimSession.ready, file], clips });
    };

    const handleTrimCancel = () => {
        if (trimSession) continueTrimming(trimSession);
    };

    const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
        if (e.nativeEvent.isComposing || e.keyCode === 229) {
            return;
        }
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            if (!isSendDisabled) {
                setFileError(null);
                onSubmit(e);
            }
        }
    };

    const handleFocus = () => {
        setIsFocused(true);
        focusCleanupRef.current?.();
        focusCleanupRef.current = null;

        const vv = window.visualViewport;
        if (vv) {
            const onViewportResize = () => {
                onScrollToBottom();
                cleanup();
            };
            const timerId = window.setTimeout(() => {
                onScrollToBottom();
                cleanup();
            }, 500);
            const cleanup = () => {
                vv.removeEventListener('resize', onViewportResize);
                window.clearTimeout(timerId);
                if (focusCleanupRef.current === cleanup) {
                    focusCleanupRef.current = null;
                }
            };
            focusCleanupRef.current = cleanup;
            vv.addEventListener('resize', onViewportResize, { once: true });
        } else {
            const timerId = window.setTimeout(() => {
                onScrollToBottom();
                focusCleanupRef.current = null;
            }, 300);
            focusCleanupRef.current = () => {
                window.clearTimeout(timerId);
            };
        }
    };

    return (
        <div
            className="px-3 sm:px-3.5 bg-surface border-t border-line shrink-0 w-full"
            style={{
                paddingTop: '8px',
                paddingBottom: 'calc(env(safe-area-inset-bottom, 0px) + 0.5rem)',
            }}
        >
            {voice.error && (
                <ComposerAlert
                    message={voice.error}
                    onDismiss={voice.clearError}
                    dismissLabel="Chiudi errore dettatura vocale"
                    testId="voice-dictation-error"
                />
            )}

            {fileError && (
                <ComposerAlert
                    message={fileError}
                    onDismiss={() => setFileError(null)}
                    dismissLabel="Chiudi avviso allegati"
                    testId="composer-file-error"
                />
            )}

            {/*
             * Hidden File Inputs — uno per tipo, con accept stretto per privacy e UX mobile.
             *
             * PERCHÉ INPUT SEPARATI:
             * - accept="image/*,video/mp4,..." → Android/iOS apre dialog generico (Files, Drive, ...)
             * - accept="image/*" senza capture → iOS apre Photo Library, Android apre galleria foto
             * - capture="environment" → salta la galleria e apre la fotocamera direttamente
             */}
            <input
                type="file"
                ref={galleryPhotoRef}
                className="hidden"
                accept="image/*"
                onChange={handleFileChange}
                multiple
                data-testid="chat-file-input"
                aria-hidden="true"
                tabIndex={-1}
            />
            <input
                type="file"
                ref={cameraInputRef}
                className="hidden"
                accept="image/*"
                capture="environment"
                onChange={handleFileChange}
                aria-hidden="true"
                tabIndex={-1}
            />
            <input
                type="file"
                ref={videoInputRef}
                className="hidden"
                accept="video/mp4,video/quicktime,video/webm"
                capture="environment"
                onChange={handleFileChange}
                aria-hidden="true"
                tabIndex={-1}
            />
            <input
                type="file"
                ref={documentInputRef}
                className="hidden"
                accept="application/pdf"
                onChange={handleFileChange}
                aria-hidden="true"
                tabIndex={-1}
            />
            <input
                type="file"
                ref={cloudInputRef}
                className="hidden"
                accept="application/pdf,image/jpeg,image/png,image/webp,video/mp4,video/quicktime,video/webm"
                onChange={handleFileChange}
                multiple
                aria-hidden="true"
                tabIndex={-1}
            />
            <input
                type="file"
                ref={fileInputRef as React.RefObject<HTMLInputElement>}
                className="hidden"
                accept="image/*"
                onChange={handleFileChange}
                multiple
                aria-hidden="true"
                tabIndex={-1}
            />

            {/* Compact Single-Row Composer Card */}
            <div
                data-testid="chat-composer-card"
                onDragOver={handleDragOver}
                onDragLeave={handleDragLeave}
                onDrop={handleDrop}
                className={cn(
                    'rounded-3xl border bg-surface-muted/50',
                    'transition-[border-color,background-color,box-shadow] duration-150',
                    'focus-within:bg-surface focus-within:border-primary focus-within:ring-1 focus-within:ring-ring',
                    isFocused ? 'bg-surface border-primary ring-1 ring-ring' : 'border-line',
                    isDraggingOver && 'border-primary bg-primary-subtle/30 ring-2 ring-ring',
                )}
            >
                {/* Top Strip: Attachment Previews & Upload Errors */}
                {uploadItems.length > 0 && (
                    <div className="px-3 pt-2.5 pb-1 flex flex-col gap-1.5">
                        <div
                            className="flex gap-2 overflow-x-auto scrollbar-hide"
                            role="list"
                            aria-label="File allegati"
                        >
                            <AnimatePresence mode="popLayout">
                                {uploadItems.map((item) => (
                                    <FilePreviewItem
                                        key={item.id}
                                        item={item}
                                        onRemove={onRemoveUpload}
                                        onRetry={onRetryUpload}
                                    />
                                ))}
                            </AnimatePresence>
                        </div>
                        <UploadErrorNotice items={uploadItems} />
                    </div>
                )}

                {/* Single-Row Composer: Attach · Textarea · Hybrid Smart Actions */}
                <div
                    data-testid="chat-composer-row"
                    className={cn(
                        'flex px-1.5 py-1',
                        isVoiceBarActive ? 'flex-col gap-1' : 'flex-row items-end gap-1',
                    )}
                >
                    {/* Left: Attachment Menu Trigger & Popover */}
                    {!isVoiceBarActive && (
                        <div key="composer-attach" className="relative shrink-0" ref={containerRef}>
                            <Button
                                ref={attachButtonRef}
                                type="button"
                                variant="ghost"
                                size="icon"
                                className={cn(
                                    'text-ink-muted hover:text-primary-ink shrink-0 relative',
                                    'hover:bg-primary-subtle transition-colors w-11 h-11 sm:w-9 sm:h-9',
                                    'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring rounded-full cursor-pointer',
                                    'touch-manipulation select-none',
                                    isAttachMenuOpen && 'bg-primary-subtle text-primary-ink',
                                )}
                                onClick={() => setIsAttachMenuOpen((prev) => !prev)}
                                disabled={isAttachmentDisabled}
                                aria-label="Apri menu allegati"
                                aria-expanded={isAttachMenuOpen}
                                aria-haspopup="menu"
                            >
                                {isGlobalUploading ? (
                                    <Loader2
                                        className={cn('w-5 h-5 text-primary-ink', !reduceMotion && 'animate-spin')}
                                        aria-hidden="true"
                                    />
                                ) : (
                                    <Paperclip className="w-5 h-5" aria-hidden="true" />
                                )}
                            </Button>

                            <AttachmentMenu
                                isOpen={isAttachMenuOpen}
                                onClose={() => setIsAttachMenuOpen(false)}
                                triggerRef={attachButtonRef}
                                onGalleryPhotoClick={() => {
                                    galleryPhotoRef.current?.click();
                                }}
                                onCameraClick={() => {
                                    cameraInputRef.current?.click();
                                }}
                                onVideoClick={() => {
                                    videoInputRef.current?.click();
                                }}
                                onDocumentClick={() => {
                                    documentInputRef.current?.click();
                                }}
                                onCloudClick={() => {
                                    cloudInputRef.current?.click();
                                }}
                            />
                        </div>
                    )}

                    {/* Center: Auto-Growing Textarea (stays mounted; sr-only during empty-input voice recording) */}
                    <div
                        key="composer-textarea"
                        className={cn(
                            isVoiceBarActive
                                ? inputValue
                                    ? 'w-full px-2.5 pt-1 pb-0.5'
                                    : 'sr-only'
                                : 'flex-1 min-w-0 px-1 py-2.5 sm:py-1.5',
                        )}
                    >
                        <textarea
                            ref={textareaRef}
                            value={inputValue}
                            onChange={(e) => {
                                if (justWarnedPasteRef.current) {
                                    justWarnedPasteRef.current = false;
                                } else if (fileError) {
                                    setFileError(null);
                                }
                                setInputValue(e.target.value);
                            }}
                            onKeyDown={handleKeyDown}
                            onPaste={handlePaste}
                            onFocus={handleFocus}
                            onBlur={() => setIsFocused(false)}
                            maxLength={MAX_MESSAGE_CHARS}
                            enterKeyHint="send"
                            autoCapitalize="sentences"
                            autoCorrect="on"
                            spellCheck
                            placeholder={
                                authLoading ? 'Connessione in corso...' : 'Descrivi cosa vuoi ristrutturare...'
                            }
                            aria-label="Messaggio chat"
                            className={cn(
                                'w-full bg-transparent text-ink caret-primary-ink',
                                'placeholder:text-ink-muted',
                                'text-base md:text-sm leading-5',
                                'max-h-36 min-h-[24px] focus:outline-hidden resize-none overscroll-contain',
                                'block opacity-100',
                            )}
                            rows={1}
                            disabled={isLoading || authLoading || isVoiceActive}
                        />
                    </div>

                    {/* Right (expands full-width when voice bar active): Hybrid Voice + Send */}
                    <div
                        key="composer-actions"
                        data-testid="composer-actions"
                        className={cn(
                            'flex items-center gap-0.5',
                            isVoiceBarActive ? 'w-full' : 'shrink-0',
                        )}
                    >
                        <VoiceDictationButton
                            status={voice.status}
                            isSupported={voice.isSupported}
                            elapsedSeconds={voice.elapsedSeconds}
                            remainingSeconds={voice.remainingSeconds}
                            disabled={isLoading || authLoading}
                            onStart={handleStartVoice}
                            onStop={voice.stop}
                            onCancel={voice.cancel}
                        />

                        {!isVoiceBarActive && (
                            <AnimatePresence initial={false}>
                                {showSendButton && (
                                    <motion.div
                                        key="send-button"
                                        initial={reduceMotion ? false : { opacity: 0, scale: 0.85 }}
                                        animate={{ opacity: 1, scale: 1 }}
                                        exit={reduceMotion ? undefined : { opacity: 0, scale: 0.85 }}
                                        transition={sendButtonTransition}
                                        className="shrink-0"
                                    >
                                        <Button
                                            type="button"
                                            onClick={() => {
                                                setFileError(null);
                                                triggerHaptic();
                                                onSubmit();
                                            }}
                                            disabled={isSendDisabled}
                                            className={cn(
                                                'rounded-full transition-[background-color,color,transform] duration-150 shrink-0',
                                                'w-11 h-11 sm:w-9 sm:h-9 touch-manipulation select-none',
                                                'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                                                !isSendDisabled
                                                    ? 'bg-primary hover:bg-primary-hover text-on-primary shadow-1 cursor-pointer'
                                                    : 'bg-surface-muted text-ink-subtle cursor-not-allowed',
                                            )}
                                            size="icon"
                                            aria-label="Invia messaggio"
                                        >
                                            <Send className="w-4 h-4" aria-hidden="true" />
                                        </Button>
                                    </motion.div>
                                )}
                            </AnimatePresence>
                        )}
                    </div>
                </div>
            </div>

            {/* Disclaimer GDPR / AI Act — compatto su 1 riga con rinvio all'informativa privacy */}
            <p className="mt-1 text-center text-[11px] leading-tight text-ink-muted">
                SYD è un&apos;IA e può commettere errori ·{' '}
                <Link
                    href="/privacy"
                    className="underline hover:text-primary-ink transition-colors rounded-xs focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                >
                    Informativa Privacy
                </Link>
            </p>

            <VideoTrimmer
                key={trimSession?.queue.length ?? 0}
                file={trimSession?.queue[0] ?? null}
                isOpen={trimSession !== null}
                onConfirm={handleTrimConfirm}
                onCancel={handleTrimCancel}
            />
        </div>
    );
}
