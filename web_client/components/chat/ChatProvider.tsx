'use client';

import React, { useState, useEffect, useCallback, FormEvent, useMemo, useRef } from 'react';
import { useChat } from '@ai-sdk/react';
import { ChatContext } from '@/hooks/useChatContext';
import { ChatContextType } from '@/types/chat-context';
import { useAuth } from '@/hooks/useAuth';
import { useChatHistory } from '@/hooks/useChatHistory';
import { useChatSession } from '@/hooks/useChatSession';
import { useChatSync } from '@/hooks/useChatSync';
import { useChatTransport } from '@/hooks/useChatTransport';
import { useAdkStreamEvents } from '@/hooks/useAdkStreamEvents';
import { useProjectRooms } from '@/hooks/useProjectRooms';
import { useActiveRoom } from '@/hooks/useActiveRoom';
import { useFollowChatRoom } from '@/hooks/useFollowChatRoom';
import { hasMedia, useChatMoveRecovery, type SentTurn } from '@/hooks/useChatMoveRecovery';
import { useRefreshConfirmations } from '@/hooks/use-confirmations';
import { useRefreshHouseQuote } from '@/hooks/use-house-quote';
import { auth } from '@/lib/firebase';

import { GlobalAuthListener } from '@/components/auth/GlobalAuthListener';
import { logger } from '@/lib/logger';
import { chatClearApi } from '@/lib/chat-clear-api';
import { markChatFinish, markChatFirstText, markChatSend } from '@/lib/chat/latency';
import { hasTurnMedia } from '@/lib/chat/message-media';
import { isChatFrozenError } from '@/lib/chat/chat-moved';
import { hasVisibleText } from '@/lib/chat/message-text';
import { getMessageText, WELCOME_MESSAGE } from '@/lib/chat/messages';
import { HIDDEN_METADATA, SIGNAL_TEXT, withoutHidden, type ChatEvent } from '@/lib/chat/hidden-message';
import { ChatSwitchError } from '@/lib/chat/chat-switch-error';
import type { ClearChatResponse } from '@/types/chat-clear';

/** A turn a chat in pause refused, or a signal that came while the user was leaving it. */
interface PausedTurn {
    chatId: string;
    /** The card's signal to send when the chat is open again; a message goes back to the input instead. */
    event: ChatEvent | null;
    /** The message given back to the input: it stays with its chat. */
    text: string | null;
    /** The message had photos or videos, to attach again. */
    hadMedia: boolean;
    /** The chat is in pause: only the user opening it again sends the signal. */
    waitsReopening: boolean;
}

/** The room a turn is filed in, as the transport reads it: a `roomId` key in the data wins. */
function turnRoom(data: Record<string, unknown> | undefined, activeRoomId: string | null | undefined) {
    if (!data || !('roomId' in data)) return activeRoomId ?? null;
    return typeof data.roomId === 'string' ? data.roomId : null;
}

/** Files uploaded outside the chat (dashboard), waiting to be sent to it. */
interface UploadedMediaTurn {
    chatId: string;
    attachments: string[];
    data: Record<string, unknown>;
}

/**
 * ChatProvider
 *
 * Orchestrates the global chat state for the application.
 * Manages the connection between the UI (ChatWidget) and the AI Backend.
 *
 * AI SDK v7 Migration:
 * - Uses DefaultChatTransport for api/headers/body configuration
 * - sendMessage uses { text: string } format (not { content, role })
 * - No more `data` return — use onData callback for streaming metadata
 */
export function ChatProvider({ children }: { children: React.ReactNode }) {
    const { user, signInAnonymously } = useAuth();

    // -- STATE --
    const [isRestoringHistory, setIsRestoringHistory] = useState<boolean>(false);
    const [input, setInput] = useState<string>(''); // Local input state
    // prevUserRef tracks auth state transitions to detect logout.
    // The actual cleanup effect is defined AFTER useChat (needs setMessages).
    const prevUserRef = useRef(user);

    // -- SESSION IDENTITY (the user's chat from the backend, or the guest id) --
    const {
        sessionId,
        userChatId,
        userChatError,
        refreshUserChat,
        startNewChat: startSessionChat,
        openUserChat: openSessionChat,
        resetToNewGuestSession,
    } = useChatSession();
    const sessionIdRef = useRef<string | null>(sessionId);
    useEffect(() => {
        sessionIdRef.current = sessionId;
    }, [sessionId]);

    // -- ADK CUSTOM-DATA STREAM (status / interrupt / ui_widget / artifact) --
    const { streamData, onData } = useAdkStreamEvents(sessionId);

    // -- HISTORY SYNC --
    const { historyMessages, historyLoaded, loadedForSessionId } = useChatHistory(sessionId ?? undefined);
    const historyMessagesRef = useRef(historyMessages);
    useEffect(() => {
        historyMessagesRef.current = historyMessages;
    }, [historyMessages]);
    const [clearGeneration, setClearGeneration] = useState(0);

    // -- ROOMS (Phase 138: one chat for the whole home) --
    // Only the signed-in user's chat has rooms the client can read (owner-only
    // rules on projects/{id}); a guest chat gets no chips.
    const { rooms } = useProjectRooms(userChatId);
    const { activeRoomId, setActiveRoomId, pickedAt } = useActiveRoom(userChatId, rooms);

    // -- AI SDK v7 TRANSPORT (auth headers + request body enrichment) --
    const transport = useChatTransport({ sessionId, activeRoomId });

    // The agent writes the quote of the house during a turn (Phase 139 dashboard).
    const refreshHouseQuote = useRefreshHouseQuote();
    // ...and the specs behind the confirmation card.
    const refreshConfirmations = useRefreshConfirmations();

    const chatHelpers = useChat({
        // No id yet (the user's chat is being asked for): a placeholder chat that
        // sendMessage never uses.
        id: sessionId ?? undefined,
        transport,
        // Batch streamed updates: one React render per 50 ms instead of one per
        // SSE chunk (the whole chat context changes on every update).
        throttle: 50,
        onData,
        onFinish(message) {
            markChatFinish();
            void refreshHouseQuote();
            void refreshConfirmations();
            logger.debug('[ChatProvider] Turn finished. Last message:', message);
        },
        onError: (err) => {
            console.error('[ChatProvider] SDK Error:', err);
        },
    });

    const {
        messages,
        status,
        sendMessage: sdkSendMessage,
        regenerate,
        stop,
        setMessages,
        error: sdkError,
        clearError,
    } = chatHelpers;

    useEffect(() => {
        logger.debug('[ChatProvider Debug] SDK messages updated:', messages.length, messages.map(m => m.id));
    }, [messages]);

    // What the client sees: a signal sent by the client itself (sendSignal) stays in the SDK state
    // (the turn is a normal one for the SDK) but is never drawn, counted or filtered by room.
    const visibleMessages = useMemo(() => withoutHidden(messages) as typeof messages, [messages]);

    // Latency: first assistant text visible during this turn (the leading "..."
    // placeholder chunk is not real content).
    useEffect(() => {
        if (status !== 'streaming') return;
        const last = messages[messages.length - 1];
        if (last?.role !== 'assistant') return;
        if (hasVisibleText(last.parts)) markChatFirstText();
    }, [messages, status]);

    // When an authenticated user logs out, clear the AI SDK messages immediately and
    // generate a fresh guest session ID. This prevents stale authenticated chat history
    // from being shown in the anonymous session.
    // - setMessages([]) clears the AI SDK state (independent of Firestore)
    // - setStableGuestId(newUUID) changes the sessionId, triggering a fresh Firestore listener
    // - localStorage was already cleared by AuthProvider.logout() (privacy)
    useEffect(() => {
        const wasAuthenticated = prevUserRef.current && !prevUserRef.current.isAnonymous;
        const isNowLoggedOut = !user || user.isAnonymous;
        if (wasAuthenticated && isNowLoggedOut) {
            // Use setTimeout to avoid cascading renders during effect cleanup/transition
            setTimeout(() => {
                setMessages([]);
                resetToNewGuestSession();
            }, 0);
        }
        prevUserRef.current = user;
    }, [user, setMessages, resetToNewGuestSession]);

    const isLoading = status === 'streaming' || status === 'submitted';

    // -- HISTORY -> SDK STATE RECONCILIATION --
    useChatSync({
        messages,
        setMessages,
        historyMessages,
        historyLoaded,
        loadedForSessionId,
        sessionId,
        status,
        clearGeneration,
    });

    // The chat went on in another room on another device: the chip follows.
    useFollowChatRoom({
        projectId: loadedForSessionId === userChatId ? userChatId : null,
        rooms,
        pickedAt,
        history: historyMessages,
        messages,
        status,
    });

    // -- HANDLERS --
    const handleInputChange = useCallback((e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
        setInput(e.target.value);
    }, []);

    // -- FACADE: Flexible Send Message --
    // attachments: array of Firebase Storage URLs (strings) for images
    const lastTurnRef = useRef<SentTurn | null>(null);
    // The signal of the last turn, while it is the last turn: "Riprova" sends it again instead of
    // regenerating the previous reply (which would answer the client's older message twice).
    const lastSignalRef = useRef<ChatEvent | null>(null);
    // The room the last turn or signal was sent from: "Riprova" stays there, whatever the chip says by then.
    const lastRoomRef = useRef<string | null>(null);
    // A signal that came while a reply was streaming: sent once the chat is ready (two requests at
    // once would write two streams into the same messages, and share one agent session).
    const pendingSignalRef = useRef<ChatEvent | null>(null);
    // The user is moving to another chat: a ref, because a turn may start from an older render.
    const switchingRef = useRef(false);
    const uploadsInProgressRef = useRef(false);
    const setUploadsInProgress = useCallback((inProgress: boolean) => { uploadsInProgressRef.current = inProgress; }, []);
    // What this page still owes to a chat in pause, for when the user is back in it.
    const pausedTurnRef = useRef<PausedTurn | null>(null);
    // A notice about the chat, e.g. a refused turn given back to the user.
    const [chatNotice, setChatNotice] = useState<string | null>(null);
    const sendMessage = useCallback(async (
        content: string,
        attachments?: string[],
        data?: Record<string, unknown>,
    ) => {
        const trimmed = content.trim();
        const hasAttachments = attachments && attachments.length > 0;

        if ((!trimmed || trimmed === '...') && !hasTurnMedia(attachments, data)) {
            console.warn('[ChatProvider] Blocked empty/invalid message send:', {
                content,
                attachments,
                videoFileUrisCount: Array.isArray(data?.videoFileUris) ? data.videoFileUris.length : 0,
            });
            return;
        }
        // The chat id is not known yet (the input is disabled meanwhile).
        if (!sessionId) {
            console.warn('[ChatProvider] Blocked send before the chat id is known');
            return;
        }
        if (switchingRef.current) throw new ChatSwitchError('Stai cambiando chat: scrivi tra un attimo.');
        lastTurnRef.current = { content: trimmed, attachments, data };
        lastSignalRef.current = null;
        lastRoomRef.current = turnRoom(data, activeRoomId);
        setChatNotice(null);

        markChatSend();
        try {
            // Anonymous sign-in if guest — MUST happen BEFORE sending
            if (!user) {
                logger.debug('[ChatProvider] No user found, attempting anonymous sign-in...');
                await signInAnonymously();
                logger.debug('[ChatProvider] Anonymous sign-in completed');

                // ⚡ CRITICAL: Force token hydration before transport resolveHeaders() runs.
                // signInAnonymously() resolves when Firebase has the User object, but the
                // ID token may not be cached yet. Calling getIdToken() here warms the local
                // token cache so that the next call inside refreshToken() returns instantly
                // instead of racing with the network — preventing a 401 from the Next.js proxy.
                if (auth.currentUser) {
                    try {
                        await auth.currentUser.getIdToken();
                        logger.debug('[ChatProvider] ✅ Token pre-warmed after anonymous sign-in');
                    } catch (tokenErr) {
                        console.error('[ChatProvider] ⚠️ Token pre-warm failed, sending anyway:', tokenErr);
                    }
                }
            }

            // Optimistic UI: Clear input immediately
            // A turn with no text (files only, or uploaded from the dashboard) leaves the draft.
            if (content) setInput('');

            // Build FileUIPart[] for AI SDK v7 — these populate message.parts with type:'file'
            // which MessageItem reads to render image thumbnails and PDF document links in the user bubble.
            const mediaTypes = Array.isArray(data?.mediaTypes) ? (data.mediaTypes as unknown[]) : [];
            const mediaMetadata =
                data?.mediaMetadata && typeof data.mediaMetadata === 'object'
                    ? (data.mediaMetadata as Record<string, { mimeType?: string; originalFileName?: string } | undefined>)
                    : undefined;
            const files = hasAttachments
                ? attachments!.map((url, idx) => {
                    const hintedType = typeof mediaTypes[idx] === 'string' ? (mediaTypes[idx] as string) : undefined;
                    const meta = mediaMetadata?.[url];
                    const isPdf =
                        (hintedType || meta?.mimeType) === 'application/pdf' ||
                        url.split('?')[0].toLowerCase().endsWith('.pdf');
                    return {
                        type: 'file' as const,
                        mediaType: hintedType || meta?.mimeType || (isPdf ? 'application/pdf' : 'image/jpeg'),
                        ...(meta?.originalFileName ? { filename: meta.originalFileName } : {}),
                        url,
                    };
                })
                : undefined;

            // AI SDK v7: sendMessage({ text, files }, { body, headers })
            // Transport-level headers/body are resolved automatically,
            // request-level options here override/extend them.
            const requestBody = {
                ...data,
            };

            await sdkSendMessage(
                { text: trimmed, files },
                { body: requestBody }
            );
        } catch (err) {
            console.error('[ChatProvider] SendMessage Error:', err);
            throw err;
        }
    }, [user, sessionId, activeRoomId, signInAnonymously, sdkSendMessage]);

    // -- SIGNAL: a turn the client starts by itself (the card confirmed), not a message of the client --
    // AI SDK v7: sendMessage({ text, metadata }, { body }). The message is hidden (metadata.hidden); the
    // backend takes the event from the body, never saves the turn, and gives the agent its own words.
    const sendSignalNow = useCallback(async (event: ChatEvent, room: string | null = activeRoomId) => {
        if (!sessionId) {
            console.warn('[ChatProvider] Blocked signal before the chat id is known');
            return;
        }
        // The signal is about the chat on screen: it waits for it, and goes nowhere else.
        if (switchingRef.current) {
            const held = pausedTurnRef.current?.chatId === sessionId ? pausedTurnRef.current : null;
            pausedTurnRef.current = { chatId: sessionId, text: null, hadMedia: false, ...held, event, waitsReopening: false };
            return;
        }
        // A refused signal must not send an older turn again (the chat-moved recovery reads this).
        lastTurnRef.current = null;
        lastSignalRef.current = event;
        lastRoomRef.current = room;
        setChatNotice(null);
        markChatSend();
        await sdkSendMessage(
            { text: SIGNAL_TEXT, metadata: HIDDEN_METADATA },
            // The key is there even with no room: the transport then adds none of its own.
            { body: { event, roomId: room ?? undefined } },
        );
    }, [sessionId, activeRoomId, sdkSendMessage]);
    const sendSignal = useCallback(async (event: ChatEvent) => {
        if (status === 'streaming' || status === 'submitted') {
            pendingSignalRef.current = event;
            return;
        }
        await sendSignalNow(event);
    }, [status, sendSignalNow]);
    useEffect(() => {
        const pending = pendingSignalRef.current;
        if (status !== 'ready' || pending === null) return;
        pendingSignalRef.current = null;
        sendSignalNow(pending).catch((err: unknown) => {
            console.error('[ChatProvider] Signal not sent:', err);
        });
    }, [status, sendSignalNow]);

    // -- CHAT MOVED (Phase 139): a turn refused for a chat that is no longer the
    // user's goes again, once, in the chat the backend gives now --
    const lastTurn = useCallback(() => lastTurnRef.current, []);
    const resendTurn = useCallback((turn: SentTurn) => {
        void sendMessage(turn.content, turn.attachments, turn.data);
    }, [sendMessage]);
    const dismissChatNotice = useCallback(() => setChatNotice(null), []);
    const restoreTurn = useCallback((turn: SentTurn) => {
        if (turn.content) setInput(turn.content);
        setChatNotice('La tua chat è stata aggiornata: allega di nuovo le foto o i video e invia il messaggio.');
    }, []);
    // -- CHAT IN PAUSE: the user opened another chat (tab, device) and wrote in this one. The turn
    // was not saved: its text goes back to the input, to send once they open this chat again. A signal
    // of the card has nothing to give back: it is sent again when this chat is open --
    const frozenErrorRef = useRef<Error | null>(null);
    useEffect(() => {
        if (!sdkError || frozenErrorRef.current === sdkError || !isChatFrozenError(sdkError)) return;
        frozenErrorRef.current = sdkError;
        const turn = lastTurnRef.current;
        const event = lastSignalRef.current;
        if (!sessionId || (!turn && !event)) return;
        const hadMedia = turn !== null && hasMedia(turn);
        pausedTurnRef.current = { chatId: sessionId, event, text: turn?.content ?? null, hadMedia, waitsReopening: true };
        lastTurnRef.current = null;
        lastSignalRef.current = null;
        setTimeout(() => {
            setMessages((prev) => (prev.at(-1)?.role === 'user' ? prev.slice(0, -1) : prev));
            if (!turn) return;
            setInput((typed) => typed || turn.content);
            if (hadMedia) setChatNotice('Quando riapri la chat, allega di nuovo le foto o i video.');
        }, 0);
    }, [sdkError, sessionId, setMessages]);

    // The chat's history is in the SDK messages (its first sync, welcome included, has run): a turn
    // sent earlier would be wiped by that sync.
    const historyReady = historyLoaded && loadedForSessionId === sessionId && messages.length > 0;
    const { visibleError } = useChatMoveRecovery({
        error: sdkError,
        sessionId,
        historyReady,
        enabled: userChatId !== null,
        refreshUserChat,
        resend: resendTurn,
        restore: restoreTurn,
        lastTurn,
    });

    // The user's chat could not be had: say so, and "Riprova" asks again.
    const chatIdError = useMemo(
        () => (userChatError ? new Error('Non riusciamo ad aprire la tua chat. Riprova.') : undefined),
        [userChatError],
    );
    const reload = useCallback(async () => {
        if (chatIdError && !visibleError) {
            await refreshUserChat().catch(() => undefined);
            return;
        }
        // A reply is on its way (an older banner can still be tapped): never two at once.
        if (status === 'streaming' || status === 'submitted') return;
        // The last turn was a signal: send it again, not the client's previous message.
        if (lastSignalRef.current) {
            await sendSignalNow(lastSignalRef.current, lastRoomRef.current);
            return;
        }
        // With the body of the first send: the server reads the photos, videos and room only from it.
        // Only for the message it belongs to: a newer one, synced from another device, is regenerated as it is.
        const turn = lastTurnRef.current;
        const asked = [...visibleMessages].reverse().find((message) => message.role === 'user');
        const same = turn && (!asked || getMessageText(asked) === turn.content);
        await regenerate(same ? { body: { ...turn.data, roomId: lastRoomRef.current ?? undefined } } : undefined);
    }, [chatIdError, visibleError, status, visibleMessages, refreshUserChat, regenerate, sendSignalNow]);

    // Unified submit handler
    const handleSubmit = useCallback(async (e?: FormEvent) => {
        if (e) e.preventDefault();
        await sendMessage(input);
    }, [input, sendMessage]);

    const submitMessage = handleSubmit;

    // Force refresh history
    // F5 FIX: properly reset isRestoringHistory after sync completes
    const refreshHistory = useCallback(async () => {
        setIsRestoringHistory(true);
        logger.debug('[ChatProvider] Refresh requested');
        // Allow the history sync effect to run, then reset the flag
        setTimeout(() => setIsRestoringHistory(false), 1000);
    }, []);

    const clearChat = useCallback(async (roomId?: string | null): Promise<ClearChatResponse> => {
        const targetSessionId = sessionId;
        if (!targetSessionId) {
            throw new Error('Sessione chat non disponibile.');
        }
        const normalizedRoomId = roomId ?? null;
        const result = await chatClearApi.clearChat(targetSessionId, { room_id: normalizedRoomId });
        if (sessionIdRef.current !== targetSessionId) {
            return result;
        }
        setChatNotice(null);
        // The clear changes the draft and drops the change waiting for the button.
        void refreshHouseQuote();
        void refreshConfirmations();
        setClearGeneration((g) => g + 1);
        if (normalizedRoomId === null) {
            setMessages([WELCOME_MESSAGE]);
        } else {
            const clearedIds = new Set(
                historyMessagesRef.current
                    .filter((m) => m.roomId === normalizedRoomId)
                    .map((m) => m.id),
            );
            setMessages((prev) => prev.filter((m) => !clearedIds.has(m.id)));
        }
        return result;
    }, [sessionId, setMessages, refreshHouseQuote, refreshConfirmations]);

    // -- CHANGE CHAT: a new one, or an earlier one --
    const [isSwitchingChat, setIsSwitchingChat] = useState(false);
    const switchChat = useCallback(async (change: () => Promise<string>) => {
        // The turn in progress belongs to the chat on screen: its reply would be lost from view.
        if (isLoading) throw new ChatSwitchError('Aspetta che SYD finisca di rispondere, poi cambia chat.');
        if (uploadsInProgressRef.current) throw new ChatSwitchError('Aspetta che i file finiscano di caricarsi, poi cambia chat.');
        if (switchingRef.current) throw new ChatSwitchError('Stai già cambiando chat: aspetta un attimo.');
        switchingRef.current = true;
        setIsSwitchingChat(true);
        try {
            const notice = await change();
            // Nothing of the chat left may start by itself in the other one.
            lastTurnRef.current = null;
            lastSignalRef.current = null;
            pendingSignalRef.current = null;
            setChatNotice(notice);
        } finally {
            switchingRef.current = false;
            setIsSwitchingChat(false);
        }
    }, [isLoading]);
    // A signal that came during the change waits for its chat: the page hears of the new chat id only
    // a moment after the change ends, and until then the chat left still looks open.
    const leaveChat = useCallback((from: string | null, to: string) => {
        const paused = pausedTurnRef.current;
        if (!paused || paused.chatId !== from || from === to) return;
        pausedTurnRef.current = { ...paused, waitsReopening: true };
        // Its refused message leaves the input with it: one Enter would send it into the other chat.
        setInput((typed) => (typed === paused.text ? '' : typed));
    }, []);
    const startNewChat = useCallback(() => switchChat(async () => {
        if (!userChatId) throw new ChatSwitchError('La tua chat non è ancora pronta. Riprova tra poco.');
        const chat = await startSessionChat(userChatId);
        leaveChat(userChatId, chat.chat_id);
        if (chat.chat_id === userChatId) return 'Questa chat è già vuota: scrivi pure qui.';
        return chat.created
            ? 'Nuova chat aperta. Quella di prima è salvata in «Le tue chat».'
            : 'Questa è la chat aperta ora. Le altre sono in «Le tue chat».';
    }), [switchChat, startSessionChat, leaveChat, userChatId]);
    const openUserChat = useCallback((chatId: string) => switchChat(async () => {
        await openSessionChat(chatId);
        leaveChat(userChatId, chatId);
        // The refusal of the chat in pause is over: no other page may show it again.
        clearError();
        const paused = pausedTurnRef.current;
        if (paused?.chatId !== chatId) return 'Chat riaperta: puoi continuare da qui.';
        pausedTurnRef.current = paused.event ? { ...paused, text: null, hadMedia: false, waitsReopening: false } : null;
        if (paused.text) setInput((typed) => typed || paused.text || '');
        return paused.hadMedia
            ? 'Chat riaperta: allega di nuovo le foto o i video, poi invia il messaggio.'
            : 'Chat riaperta: puoi continuare da qui.';
    }), [switchChat, openSessionChat, leaveChat, clearError, userChatId]);
    // The signal kept for this chat goes once the chat is open and its history is on screen.
    useEffect(() => {
        const paused = pausedTurnRef.current;
        if (!paused?.event || paused.waitsReopening || isSwitchingChat || status !== 'ready') return;
        if (paused.chatId !== sessionId || !historyReady) return;
        pausedTurnRef.current = null;
        sendSignalNow(paused.event).catch((err: unknown) => {
            console.error('[ChatProvider] Signal not sent:', err);
        });
    }, [isSwitchingChat, status, sessionId, historyReady, sendSignalNow]);

    // -- FILES UPLOADED OUTSIDE THE CHAT: a turn of their own, after the one in progress --
    const mediaQueueRef = useRef<UploadedMediaTurn[]>([]);
    const sendingMediaRef = useRef(false);
    // Bumped to look at the queue again.
    const [mediaQueueTick, setMediaQueueTick] = useState(0);
    const [uploadTurnRoomId, setUploadTurnRoomId] = useState<string | null>(null);
    const sendUploadedMedia = useCallback((attachments: string[], data: Record<string, unknown>) => {
        if (!sessionId) return;
        mediaQueueRef.current.push({ chatId: sessionId, attachments, data });
        setMediaQueueTick((tick) => tick + 1);
    }, [sessionId]);
    useEffect(() => {
        if (sendingMediaRef.current || isSwitchingChat || !historyReady) return;
        if (status === 'streaming' || status === 'submitted') return;
        // One tick later: a signal that waited for the same reply starts first, and this one is
        // called off by the status it brings.
        const timer = setTimeout(() => {
            // Uploaded to another chat than the one on screen: the files stay in the project.
            mediaQueueRef.current = mediaQueueRef.current.filter((turn) => turn.chatId === sessionId);
            const next = mediaQueueRef.current.shift();
            if (!next) return;
            sendingMediaRef.current = true;
            setUploadTurnRoomId(turnRoom(next.data, activeRoomId));
            sendMessage('', next.attachments, next.data)
                .catch((err: unknown) => {
                    console.error('[ChatProvider] Uploaded files not sent:', err);
                })
                .finally(() => {
                    sendingMediaRef.current = false;
                    setUploadTurnRoomId(null);
                    setMediaQueueTick((tick) => tick + 1);
                });
        }, 0);
        return () => clearTimeout(timer);
    }, [mediaQueueTick, status, isSwitchingChat, historyReady, sessionId, activeRoomId, sendMessage]);

    // -- CONTEXT VALUE --
    const value = useMemo<ChatContextType>(() => ({
        sessionId,
        userChatId,
        isRestoringHistory,
        isLoading,
        messages: visibleMessages,
        historyMessages,
        input,
        handleInputChange,
        submitMessage,
        sendMessage,
        sendSignal,
        sendUploadedMedia,
        uploadTurnRoomId,
        error: visibleError ?? chatIdError,
        chatNotice,
        dismissChatNotice,
        reload,
        stop,
        setInput,
        refreshHistory,
        data: streamData,
        rooms,
        activeRoomId,
        setActiveRoomId,
        clearChat,
        isSwitchingChat,
        startNewChat,
        openUserChat,
        setUploadsInProgress,
    }), [
        sessionId,
        userChatId,
        isRestoringHistory,
        isLoading,
        visibleMessages,
        historyMessages,
        input,
        handleInputChange,
        submitMessage,
        sendMessage,
        sendSignal,
        sendUploadedMedia,
        uploadTurnRoomId,
        visibleError,
        chatIdError,
        chatNotice,
        dismissChatNotice,
        reload,
        stop,
        setInput,
        refreshHistory,
        streamData,
        rooms,
        activeRoomId,
        setActiveRoomId,
        clearChat,
        isSwitchingChat,
        startNewChat,
        openUserChat,
        setUploadsInProgress,
    ]);
    return (
        <ChatContext.Provider value={value}>
            {children}
            <GlobalAuthListener />
        </ChatContext.Provider>
    );
}
