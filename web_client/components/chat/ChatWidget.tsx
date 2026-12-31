"use client";

// Components
import { ChatHeader } from '@/components/chat/ChatHeader';
import { ChatMessages } from '@/components/chat/ChatMessages';
import { ChatInput } from '@/components/chat/ChatInput';
import { RoomChips } from '@/components/chat/RoomChips';
import { ChatToggleButton } from '@/components/chat/ChatToggleButton';
import { ChatListDialog } from '@/components/chat/ChatListDialog';
import { ClearChatDialog } from '@/components/chat/ClearChatDialog';
import { ImageLightbox } from '@/components/chat/ImageLightbox';
import { RoomSheetHost } from '@/components/rooms/RoomSheetHost';
import { useSpaceBelow } from '@/hooks/use-space-below';
import { ChatErrorBoundary } from '@/components/ui/ChatErrorBoundary';
import { cn } from '@/lib/utils';

// Hooks & Utils
import { useChatContext } from '@/hooks/useChatContext';
import { useUpload } from '@/hooks/useUpload';
import { useChatScroll } from '@/hooks/useChatScroll';
import { useMobileViewport } from '@/hooks/useMobileViewport';
import { useTypingIndicator } from '@/hooks/useTypingIndicator';
import { useAuth } from '@/hooks/useAuth';
import { useState, useRef, useEffect, useCallback, useMemo } from 'react';
import { motion, AnimatePresence, useDragControls, PanInfo } from 'framer-motion';
import { useStreamStatus } from '@/hooks/useStreamStatus';
import { useStreamNotice } from '@/hooks/useStreamNotice';
import { useRoomFilter } from '@/hooks/useRoomFilter';
import { ChatAlert } from '@/components/chat/ChatAlert';
import { logger } from '@/lib/logger';
import { describeApiError } from '@/lib/api-client';
import { warmBackend } from '@/lib/backend-warmup';
import { mapErrorToMessage } from '@/lib/chat/error-messages';
import type { ChatEvent } from '@/lib/chat/hidden-message';
import { buildMediaPayload } from '@/lib/chat/message-media';
import { countMessagesByRoom, filterMessagesByRoom, type RoomViewFilter } from '@/lib/chat/room-filter';
import { useOpenChatEvents } from '@/hooks/useOpenChatEvents';
import { setChatWindowOpen } from '@/lib/chat/chat-window-state';
import { openRoomSheet, useRoomSheetParam } from '@/lib/room-sheet-url';

/**
 * ChatWidget Component
 * 
 * The main UI shell for the Global Chat.
 * 
 * Changes in Refactor (v3):
 * - Removed `useChat` hook (now consumes `ChatContext`).
 * - Removed `useChatHistory` (handled by `ChatProvider`).
 * - Simplified state synchronization (driven by `ChatContext`).
 * - Shows the turn status with `useStreamStatus`, using `data` from context.
 * - Always shows the chat of the provider: the one the user has open, or the guest's.
 *   A signed-in user starts a new one or goes back to an earlier one from the header menu.
 */
import type { Message as FirestoreMessage } from '@/types/chat';
import type { VideoRange } from '@/types/media';
import type { RoomChip } from '@/hooks/useProjectRooms';

const CHAT_DIALOG_ID = 'syd-chat-window';
const EMPTY_HISTORY: FirestoreMessage[] = [];
const EMPTY_ROOMS: RoomChip[] = [];

export interface ChatWidgetProps {
    variant?: 'floating' | 'inline';
    showWelcomeBadge?: boolean;
}

// The room sheet beside the floating chat window (`md:right-6 md:bottom-4 md:w-[450px] md:h-[850px]`).
const SHEET_BESIDE_CHAT =
    'bottom-4 right-[calc(2.5rem+450px)] h-[min(850px,calc(100vh-40px))] w-[min(400px,calc(100vw-450px-4rem))]';
// With the chat closed (a shared link, or the chat closed after opening the sheet): left of the
// round chat button and its mascot (`md:right-6`), which stay reachable, and below the page header
// row ("Parla con SYD").
const SHEET_BESIDE_TOGGLE = 'top-24 bottom-4 right-28 w-[400px]';

export default function ChatWidget({ variant = 'floating', showWelcomeBadge = true }: ChatWidgetProps) {
    return (
        <ChatErrorBoundary>
            <ChatWidgetContent variant={variant} showWelcomeBadge={showWelcomeBadge} />
        </ChatErrorBoundary>
    );
}

function ChatWidgetContent({ variant = 'floating', showWelcomeBadge = true }: ChatWidgetProps) {
    const isInline = variant === 'inline';

    // 1. Consume Global Context
    const {
        sessionId,
        userChatId,
        messages,
        input,
        setInput,
        sendMessage,
        sendSignal,
        uploadTurnRoomId,
        isLoading,
        error,
        reload,
        data,
        isRestoringHistory,
        historyMessages = EMPTY_HISTORY,
        rooms = EMPTY_ROOMS,
        activeRoomId,
        setActiveRoomId,
        chatNotice,
        dismissChatNotice,
        clearChat,
        isSwitchingChat,
        startNewChat,
        openUserChat,
        setUploadsInProgress,
    } = useChatContext();

    // 2. State & Refs
    const [isOpen, setIsOpen] = useState(isInline);
    const [selectedImage, setSelectedImage] = useState<string | null>(null);
    const [errorMessage, setErrorMessage] = useState<string | null>(null);
    const [isRetryableError, setIsRetryableError] = useState(false);
    const [canReopenChat, setCanReopenChat] = useState(false);
    const [chatListOpen, setChatListOpen] = useState(false);
    const [clearDialogOpen, setClearDialogOpen] = useState(false);
    const [isClearing, setIsClearing] = useState(false);
    const [clearError, setClearError] = useState<string | null>(null);
    const [clearAnnouncement, setClearAnnouncement] = useState<string | null>(null);
    const sessionIdRef = useRef<string | null>(sessionId);
    useEffect(() => {
        sessionIdRef.current = sessionId;
    }, [sessionId]);

    // Per-room view filter (decoupled from activeRoomId send target)
    const { roomFilter, selectFilter, filteredRoomLabel } = useRoomFilter({
        projectId: userChatId,
        rooms,
        onSelectActiveRoom: setActiveRoomId,
    });
    const activeRoomLabel = filteredRoomLabel?.trim() || null;
    const handleShowAllMessages = useCallback(() => selectFilter('all'), [selectFilter]);

    // Optimistic room attribution for newly sent / streaming messages before
    // the Firestore snapshot delivers `metadata.room_id`.
    const [inFlightRoomId, setInFlightRoomId] = useState<string | null>(null);
    const [prevIsLoading, setPrevIsLoading] = useState(isLoading);
    const [optimisticSession, setOptimisticSession] = useState<string | null>(sessionId);
    const [optimisticRoomById, setOptimisticRoomById] = useState<ReadonlyMap<string, string>>(() => new Map());

    const sessionChanged = optimisticSession !== sessionId;
    if (sessionChanged) {
        setOptimisticSession(sessionId);
        setOptimisticRoomById(new Map());
        setInFlightRoomId(null);
        setClearDialogOpen(false);
        setIsClearing(false);
        setClearError(null);
        setClearAnnouncement(null);
    }

    if (prevIsLoading !== isLoading) {
        setPrevIsLoading(isLoading);
        if (prevIsLoading && !isLoading && inFlightRoomId !== null) {
            setInFlightRoomId(null);
        }
    }

    const historyById = useMemo(
        () => new Map(historyMessages.map((m) => [m.id, m])),
        [historyMessages],
    );

    // A turn the dashboard started (uploaded files) is in flight too, though not sent from here.
    const turnRoomId = inFlightRoomId ?? uploadTurnRoomId;

    // Attribute all trailing unattributed messages (user + batched streaming assistant)
    // during an active in-flight turn in the same session.
    if (!sessionChanged && turnRoomId) {
        let nextMap: Map<string, string> | null = null;
        for (let i = messages.length - 1; i >= 0; i--) {
            const msg = messages[i];
            if (!msg || msg.id === 'welcome-msg') break;
            if (historyById.has(msg.id) || optimisticRoomById.has(msg.id)) break;
            if (msg.role === 'user' || msg.role === 'assistant') {
                if (!nextMap) nextMap = new Map(optimisticRoomById);
                nextMap.set(msg.id, turnRoomId);
            }
        }
        if (nextMap) {
            setOptimisticRoomById(nextMap);
        }
    }

    const filteredMessages = useMemo(
        () =>
            filterMessagesByRoom(messages, {
                filter: roomFilter,
                historyById,
                optimisticRoomById,
                isLoading,
                inFlightRoomId: turnRoomId,
            }),
        [messages, roomFilter, historyById, optimisticRoomById, isLoading, turnRoomId],
    );

    const roomMessageCounts = useMemo(
        () => countMessagesByRoom(messages, historyById, optimisticRoomById),
        [messages, historyById, optimisticRoomById],
    );

    const hasClearableMessages = filteredMessages.some((m) => m.id !== 'welcome-msg');
    const canClear = Boolean(sessionId) && !isLoading && hasClearableMessages;

    const dragControls = useDragControls();

    // Uploads use the chat's own sessionId (from the provider). A
    // locally derived id ("global-guest" for every guest) put guest files under
    // a shared prefix and made the backend drop attached videos as foreign.
    const { isInitialized, user } = useAuth();
    // The room sheet is read through the backend, which refuses guests (their project id is an access token).
    const isSignedIn = !!user && !user.isAnonymous;
    // A signed-in user starts from an empty chat with a new one, which keeps this one with its
    // quote; a guest has a single chat, and empties it.
    const clearActionLabel = activeRoomLabel
        ? `Ricomincia chat di ${activeRoomLabel}`
        : isSignedIn ? undefined : 'Pulisci tutta la chat';
    const openSheetRoomId = useRoomSheetParam();
    const isRoomSheetOpen =
        isSignedIn &&
        Boolean(userChatId && openSheetRoomId && rooms.some((room) => room.room_id === openSheetRoomId));

    const chatContainerRef = useRef<HTMLDivElement>(null);
    const fileInputRef = useRef<HTMLInputElement>(null);
    const toggleButtonRef = useRef<HTMLButtonElement>(null);

    // Opening the chat is the strongest signal a message is coming: start a
    // backend instance now so the first reply does not pay the cold start.
    useEffect(() => {
        if (isOpen) warmBackend();
    }, [isOpen]);

    // A login that leaves the page (redirect) reads this to bring
    // the user back with the chat as it was. The inline chat is always open.
    useEffect(() => {
        if (isInline) return;
        setChatWindowOpen(isOpen);
        return () => setChatWindowOpen(false);
    }, [isInline, isOpen]);

    // Dismiss floating chat dialog on Escape and restore focus to the toggle button.
    useEffect(() => {
        if (isInline || !isOpen) return;
        const handleKeyDown = (event: KeyboardEvent) => {
            if (
                event.key !== 'Escape' ||
                event.defaultPrevented ||
                event.isComposing ||
                selectedImage ||
                clearDialogOpen ||
                chatListOpen ||
                isRoomSheetOpen
            ) {
                return;
            }
            setIsOpen(false);
            requestAnimationFrame(() => toggleButtonRef.current?.focus());
        };
        window.addEventListener('keydown', handleKeyDown);
        return () => window.removeEventListener('keydown', handleKeyDown);
    }, [isInline, isOpen, selectedImage, clearDialogOpen, chatListOpen, isRoomSheetOpen]);

    // 4. Status of the turn in progress (tools, "still working")
    const { currentStatus, clearStatus } = useStreamStatus(data, isLoading);

    // Notices about the turn that are not errors (e.g. an attached video that
    // could not be read): the reply still arrives.
    const { notice, dismiss: dismissNotice } = useStreamNotice(data ?? []);

    // Clear queue, error and notice when the chat changes (login, logout, a
    // chat merged into the user's)
    useEffect(() => {
        clearStatus();
        const timerId = setTimeout(() => {
            setErrorMessage(null);
            setIsRetryableError(false);
            setCanReopenChat(false);
            dismissNotice();
        }, 0);
        return () => clearTimeout(timerId);
    }, [sessionId, clearStatus, dismissNotice]);

    // 5. Unified Upload Hook
    const { uploads, addFiles, removeFile, retryUpload, clearAll, isUploading, successfulUploads } = useUpload({ sessionId: sessionId ?? undefined, roomId: activeRoomId });

    const canChangeChat = Boolean(userChatId) && !isLoading && !isSwitchingChat && !isUploading;

    // Whoever changes chat, from any page, waits for the uploads.
    useEffect(() => {
        setUploadsInProgress(isUploading);
        return () => setUploadsInProgress(false);
    }, [isUploading, setUploadsInProgress]);

    // Files not sent yet are stored under the chat left: the backend takes none of them in another one.
    const uploadsChatRef = useRef(userChatId);
    useEffect(() => {
        const from = uploadsChatRef.current;
        uploadsChatRef.current = userChatId;
        if (from && userChatId && from !== userChatId) clearAll();
    }, [userChatId, clearAll]);

    // 6. Scroll & Viewport
    // We filter messages to show welcome message vs real messages
    // The Provider already handles initial welcome messages in `messages`.
    const { messagesContainerRef, messagesEndRef, scrollToBottom } = useChatScroll(filteredMessages, isOpen);

    // Move room-tab scroll into the interaction handler (rerender-move-effect-to-event)
    const handleSelectFilter = useCallback(
        (filter: RoomViewFilter) => {
            selectFilter(filter);
            if (isOpen) requestAnimationFrame(() => scrollToBottom('auto'));
        },
        [selectFilter, isOpen, scrollToBottom],
    );

    const handleMinimize = useCallback(() => setIsOpen(false), []);
    const handleHeaderPointerDown = useCallback(
        (e: React.PointerEvent<HTMLDivElement>) => dragControls.start(e),
        [dragControls],
    );

    const handleOpenClearDialog = useCallback(() => {
        setClearError(null);
        setClearAnnouncement(null);
        setClearDialogOpen(true);
    }, []);

    // An action goes with its own error: "Riapri" is only for the chat in pause.
    const showPlainError = useCallback((message: string | null) => {
        setErrorMessage(message);
        setIsRetryableError(false);
        setCanReopenChat(false);
    }, []);
    const handleNewChat = useCallback(() => {
        showPlainError(null);
        startNewChat().catch((err: unknown) => showPlainError(describeApiError(err)));
    }, [startNewChat, showPlainError]);
    const handleShowChats = useCallback(() => setChatListOpen(true), []);
    const handleOpenChat = useCallback(async (chatId: string) => {
        await openUserChat(chatId);
        showPlainError(null);
    }, [openUserChat, showPlainError]);

    const handleClearDialogOpenChange = useCallback(
        (nextOpen: boolean) => {
            if (isClearing) return;
            setClearDialogOpen(nextOpen);
            if (!nextOpen) {
                setClearError(null);
            }
        },
        [isClearing],
    );

    const handleConfirmClear = useCallback(async () => {
        const targetSessionId = sessionId;
        const targetRoomId = roomFilter === 'all' ? null : roomFilter;
        const targetRoomLabel = activeRoomLabel;
        setIsClearing(true);
        setClearError(null);
        try {
            await clearChat(targetRoomId);
            if (sessionIdRef.current !== targetSessionId) return;
            if (targetRoomId === null) {
                setOptimisticRoomById(new Map());
            } else {
                setOptimisticRoomById((prev) => {
                    let changed = false;
                    const next = new Map<string, string>();
                    prev.forEach((value, key) => {
                        if (value === targetRoomId) {
                            changed = true;
                        } else {
                            next.set(key, value);
                        }
                    });
                    return changed ? next : prev;
                });
            }
            clearStatus();
            dismissNotice();
            setErrorMessage(null);
            setIsRetryableError(false);
            setClearDialogOpen(false);
            setClearAnnouncement(
                targetRoomLabel ? `Chat di ${targetRoomLabel} ricominciata.` : 'Chat pulita.',
            );
        } catch (err: unknown) {
            if (sessionIdRef.current !== targetSessionId) return;
            setClearError(describeApiError(err));
        } finally {
            if (sessionIdRef.current === targetSessionId) {
                setIsClearing(false);
            }
        }
    }, [sessionId, clearChat, roomFilter, activeRoomLabel, clearStatus, dismissNotice]);
    // 🔥 FIX: Enable keyboard tracking for both floating and inline variants
    const { isMobile, keyboardHeight } = useMobileViewport(isOpen, chatContainerRef, isInline);
    const [composerRef, composerSpace, measureComposer] = useSpaceBelow<HTMLDivElement>();

    // 7. Handlers

    const handleFileSelect = useCallback((files: File[], clips?: ReadonlyMap<File, VideoRange>) => {
        if (files.length > 0) addFiles(files, clips);
    }, [addFiles]);

    // Submit Handler
    const submitMessage = async (e?: React.FormEvent) => {
        e?.preventDefault();
        if (isUploading || !isInitialized || !sessionId) return;

        // Prepare Media (ignore failed/error-only items so Submit never wipes error notices)
        const completedUploads = successfulUploads;
        if (!input.trim() && completedUploads.length === 0) return;

        logger.debug('[ChatWidget] Submit: completedUploads:', completedUploads.map(u => ({
            id: u.id,
            status: u.status,
            assetType: u.serverData?.asset_type,
            url: u.serverData?.url?.substring(0, 60),
        })));

        const dataBody = buildMediaPayload(completedUploads, activeRoomId);

        // UI Optimistic Clear (a notice belongs to the previous turn)
        clearAll();
        dismissNotice();
        // input cleared by sendMessage typically, but we can do it here if we want optimistic clear
        // setInput('') is called by sendMessage in provider on success. 
        // We can trust provider or force it.

        // Scroll
        if (isOpen) scrollToBottom();

        const targetRoomId = dataBody.roomId ?? activeRoomId;
        if (targetRoomId) setInFlightRoomId(targetRoomId);

        try {
            await sendMessage(input, dataBody.mediaUrls, dataBody);
        } catch (err: unknown) {
            setInFlightRoomId(null);
            const error = err as Error;
            showPlainError(error.message || "Invio fallito.");
        }
    };

    // Typing Indicator
    const typingMessage = useTypingIndicator(isLoading);

    // A signal of the card (the last confirmation, or the request sent with "Invia richiesta"): the
    // agent restarts by itself, with a hidden turn (the chat waits for a reply in progress). A failure
    // of the turn reaches the usual error banner, and its "Riprova" sends the signal again; a failure
    // before the request starts is only logged here.
    const handleCardSignal = useCallback((event: ChatEvent) => {
        scrollToBottom('smooth');
        if (activeRoomId) setInFlightRoomId(activeRoomId);
        sendSignal(event).catch((err: unknown) => {
            setInFlightRoomId(null);
            logger.warn(`[ChatWidget] Card signal ${event} not sent:`, err);
        });
    }, [activeRoomId, scrollToBottom, sendSignal]);

    const handleQuickPrompt = useCallback(async (prompt: string) => {
        if (isLoading || isSwitchingChat || !isInitialized || !sessionId) return;
        scrollToBottom('smooth');
        if (activeRoomId) setInFlightRoomId(activeRoomId);
        try {
            await sendMessage(prompt);
        } catch (err: unknown) {
            setInFlightRoomId(null);
            const errObj = err as Error;
            showPlainError(errObj.message || "Invio fallito.");
        }
    }, [isLoading, isSwitchingChat, isInitialized, sessionId, activeRoomId, scrollToBottom, sendMessage, showPlainError]);

    // Error Handling — map backend error codes to user-friendly Italian messages
    useEffect(() => {
        if (error) {
            const timerId = setTimeout(() => {
                const { message, retryable, canReopen = false } = mapErrorToMessage(error.message);
                setErrorMessage(message);
                setIsRetryableError(retryable);
                setCanReopenChat(canReopen);
            }, 0);
            return () => clearTimeout(timerId);
        }
    }, [error]);

    // 8. Event Listeners for External Triggers (Navbar, Hero, etc.)
    useOpenChatEvents({ setIsOpen, setInput, reopenAfterLogin: !isInline });

    // Drag-to-close handler
    const handleDragEnd = (event: MouseEvent | TouchEvent | PointerEvent, info: PanInfo) => {
        const swipeThreshold = 100; // pixels to swipe before closing
        const velocityThreshold = 500; // pixels per second

        if (info.offset.y > swipeThreshold || info.velocity.y > velocityThreshold) {
            setIsOpen(false);
        }
    };

    function renderChatContent() {
        return (
            <>
                <div className="flex-1 overflow-hidden p-0 flex flex-col relative">
                    {isRestoringHistory && (
                        <div className="flex justify-center py-4">
                            <div className="animate-spin rounded-full h-6 w-6 border-b-2 border-primary"></div>
                        </div>
                    )}

                    <ChatMessages
                        messages={filteredMessages}
                        historyMessages={historyMessages}
                        isLoading={isLoading}
                        replyId={messages.at(-1)?.id}
                        typingMessage={typingMessage}
                        sessionId={sessionId}
                        onImageClick={setSelectedImage}
                        onQuickPrompt={handleQuickPrompt}
                        onCardSignal={handleCardSignal}
                        messagesContainerRef={messagesContainerRef}
                        messagesEndRef={messagesEndRef}
                        statusMessage={currentStatus}
                        data={data} // 🔥 Pass CoT Data Stream
                        activeRoomLabel={filteredRoomLabel}
                        onShowAllMessages={handleShowAllMessages}
                    />

                    {notice && (
                        <ChatAlert
                            variant="warning"
                            message={notice.message}
                            onDismiss={dismissNotice}
                            dismissLabel="Chiudi avviso"
                        />
                    )}

                    {chatNotice && (
                        <ChatAlert
                            variant="info"
                            message={chatNotice}
                            onDismiss={dismissChatNotice}
                            dismissLabel="Chiudi avviso"
                        />
                    )}

                    {errorMessage && (
                        <ChatAlert
                            variant="error"
                            message={errorMessage}
                            onDismiss={() => showPlainError(null)}
                            dismissLabel="Chiudi errore"
                            action={canReopenChat && sessionId ? {
                                label: 'Riapri',
                                ariaLabel: 'Riapri questa chat',
                                // Still in pause when it fails: the action stays.
                                onClick: () => { handleOpenChat(sessionId).catch((err: unknown) => setErrorMessage(describeApiError(err))); },
                            } : isRetryableError ? {
                                label: 'Riprova',
                                ariaLabel: 'Riprova ultimo messaggio',
                                onClick: () => { setErrorMessage(null); setIsRetryableError(false); reload(); },
                            } : undefined}
                        />
                    )}
                </div>

                {userChatId && rooms.length > 0 && (
                    <RoomChips
                        projectId={userChatId}
                        rooms={rooms}
                        activeRoomId={activeRoomId ?? null}
                        viewFilter={roomFilter}
                        roomMessageCounts={roomMessageCounts}
                        onSelect={setActiveRoomId}
                        onSelectFilter={handleSelectFilter}
                        onOpenRoom={isSignedIn ? openRoomSheet : undefined}
                        hidden={isMobile && isRoomSheetOpen}
                        suppressEscape={isRoomSheetOpen || clearDialogOpen || chatListOpen || Boolean(selectedImage)}
                    />
                )}

                {/* Measured: the room sheet at half height (mobile) rests above it. */}
                <div ref={composerRef} className="shrink-0">
                <ChatInput
                    inputValue={input}
                    setInputValue={setInput} // Context handler
                    onSubmit={submitMessage}
                    isLoading={isLoading}
                    uploads={uploads}
                    onFileSelect={handleFileSelect}
                    onRemoveUpload={removeFile}
                    onRetryUpload={retryUpload}
                    onScrollToBottom={() => scrollToBottom('smooth')}
                    fileInputRef={fileInputRef}
                    // Disabled until the chat id is known (the user's chat is being asked for)
                    authLoading={!sessionId || isSwitchingChat}
                />
                </div>
            </>
        );
    }

    return (
        <>
            {/* Toggle Button - Hide if inline */}
            {!isInline && (
                <ChatToggleButton
                    isOpen={isOpen}
                    onClick={() => setIsOpen(!isOpen)}
                    showWelcomeBadge={showWelcomeBadge}
                    controlsId={CHAT_DIALOG_ID}
                    buttonRef={toggleButtonRef}
                />
            )}

            {/* Chat Window */}
            <AnimatePresence>
                {isOpen && (
                    <>
                        {/* Backdrop */}
                        {!isInline && (
                            <motion.div
                                key="backdrop"
                                initial={{ opacity: 0 }}
                                animate={{ opacity: 1 }}
                                exit={{ opacity: 0 }}
                                className="fixed inset-0 z-[90] bg-scrim backdrop-blur-md touch-none md:bg-transparent md:backdrop-blur-none"
                                onClick={() => setIsOpen(false)}
                            />
                        )}

                        {/* Window */}
                        {isInline ? (
                            <div
                                ref={chatContainerRef}
                                data-testid="chat-window"
                                style={{
                                    // Push content up when keyboard is open (respecting M3 easing)
                                    paddingBottom: isMobile && keyboardHeight > 0 ? `${keyboardHeight}px` : undefined,
                                    transition: 'padding-bottom 0.3s cubic-bezier(0.05, 0.7, 0.1, 1.0)'
                                }}
                                className={cn(
                                    "bg-canvas backdrop-blur-xl md:border border-line flex flex-col overflow-hidden z-10",
                                    "relative !w-full !max-w-none h-full rounded-3xl border border-line shadow-2xl"
                                )}
                            >
                                <ChatHeader
                                    clearActionLabel={clearActionLabel}
                                    canClear={canClear}
                                    onRequestClear={clearActionLabel ? handleOpenClearDialog : undefined}
                                    onNewChat={isSignedIn ? handleNewChat : undefined}
                                    onShowChats={isSignedIn ? handleShowChats : undefined}
                                    canChangeChat={canChangeChat}
                                />
                                {renderChatContent()}
                            </div>
                        ) : (
                            <motion.div
                                key="chat-window"
                                id={CHAT_DIALOG_ID}
                                role="dialog"
                                aria-label="Chat con l'assistente IA SYD"
                                data-testid="chat-window"
                                drag="y"
                                dragControls={dragControls}
                                dragListener={false} // Only drag via controls attached to header
                                dragConstraints={{ top: 0, bottom: 0 }}
                                dragElastic={0.4}
                                onDragEnd={handleDragEnd}
                                // The window slid in: the composer moved without resizing.
                                onAnimationComplete={measureComposer}
                                initial={{ opacity: 0, y: "100%", scale: 1 }}
                                animate={{ opacity: 1, y: 0, scale: 1 }}
                                exit={{ opacity: 0, y: "100%", scale: 0.95 }}
                                transition={{ type: "spring", stiffness: 300, damping: 30 }}
                                ref={chatContainerRef}
                                style={{
                                    height: isMobile
                                        ? keyboardHeight > 0
                                            ? `calc(100dvh - ${keyboardHeight}px)`
                                            : '100dvh'
                                        : undefined,
                                    bottom: isMobile ? 0 : undefined,
                                    position: 'fixed'
                                }}
                                className={cn(
                                    "bg-canvas backdrop-blur-xl md:border border-line flex flex-col overflow-hidden z-[100]",
                                    "fixed inset-x-0 md:inset-auto md:bottom-4 md:right-6 w-full md:w-[450px] md:h-[850px] md:max-h-[calc(100vh-40px)] md:rounded-3xl shadow-2xl"
                                )}
                            >
                                <ChatHeader
                                    onMinimize={handleMinimize}
                                    onPointerDown={handleHeaderPointerDown}
                                    clearActionLabel={clearActionLabel}
                                    canClear={canClear}
                                    onRequestClear={clearActionLabel ? handleOpenClearDialog : undefined}
                                    onNewChat={isSignedIn ? handleNewChat : undefined}
                                    onShowChats={isSignedIn ? handleShowChats : undefined}
                                    canChangeChat={canChangeChat}
                                />
                                {renderChatContent()}
                            </motion.div>
                        )}
                    </>
                )}
            </AnimatePresence>

            <ImageLightbox imageUrl={selectedImage} onClose={() => setSelectedImage(null)} />

            {isSignedIn && (
                <RoomSheetHost
                    projectId={userChatId ?? null}
                    rooms={rooms}
                    // Desktop: left of the floating chat (450 px at right-6), as tall as it.
                    panelClassName={isInline ? undefined : isOpen ? SHEET_BESIDE_CHAT : SHEET_BESIDE_TOGGLE}
                    bottomInset={composerSpace}
                />
            )}

            <ChatListDialog
                open={chatListOpen}
                onOpenChange={setChatListOpen}
                currentChatId={userChatId}
                onOpenChat={handleOpenChat}
            />

            <ClearChatDialog
                open={clearDialogOpen}
                onOpenChange={handleClearDialogOpenChange}
                roomLabel={activeRoomLabel}
                isClearing={isClearing}
                errorMessage={clearError}
                onConfirm={handleConfirmClear}
            />

            <div
                role={clearAnnouncement ? 'status' : undefined}
                aria-live="polite"
                className="sr-only"
            >
                {clearAnnouncement ?? ''}
            </div>
        </>
    );
}