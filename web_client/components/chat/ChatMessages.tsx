import React, { RefObject } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import ArchitectAvatar from '@/components/ArchitectAvatar';
import { MessageItem } from '@/components/chat/MessageItem';
import { Message } from '@/types/chat'; // ✅ Message interface compatible with AI SDK
import { ReasoningStep } from '@/types/reasoning'; // 🔥 CoT Types
import { ThinkingIndicator } from '@/components/chat/ThinkingIndicator';
import type { ChatEvent } from '@/lib/chat/hidden-message';
import { useQuietReply } from '@/hooks/useQuietReply';
import { useAuth } from '@/hooks/useAuth';
import { useCardHold } from '@/hooks/use-card-hold';
import { getVisibleText } from '@/lib/chat/message-text';
import { lastQuoteToolIndex } from '@/lib/chat/tool-invocations';

interface ChatMessagesProps {
    messages: Message[];
    /** Firestore history, used by MessageItem for fields the AI SDK strips. */
    historyMessages?: Message[];
    isLoading: boolean;
    /** Last reply of the whole chat: `messages` may show another room only. */
    replyId?: string;
    typingMessage?: string | null;
    sessionId?: string | null;
    onImageClick?: (url: string) => void;
    onQuickPrompt?: (prompt: string) => void;
    /**
     * A signal of the card (the last confirmation saved, or the request sent with "Invia richiesta"):
     * the chat restarts the agent (stable function).
     */
    onCardSignal?: (event: ChatEvent) => void;

    // Status Logic 
    statusMessage?: string | null;

    // 🔥 NEW: CoT Data Stream
    data?: unknown[];

    messagesContainerRef: RefObject<HTMLDivElement | null>;
    messagesEndRef: RefObject<HTMLDivElement | null>;

    /** When viewing a single room tab with 0 messages, show a focused empty state. */
    activeRoomLabel?: string | null;
    onShowAllMessages?: () => void;
}

const scrollStyle = { WebkitOverflowScrolling: 'touch' as const };
// Module-level so MessageItem's memo sees the same function on every render.
const noopImageClick = () => {};
// Under the open questions, when the card is there without an answer.
const SEND_ANYWAY = 'Puoi rispondermi qui, oppure inviare già la richiesta.';

const ChatMessagesComponent = ({
    messages,
    historyMessages,
    isLoading,
    replyId,
    typingMessage,
    sessionId,
    onImageClick,
    onQuickPrompt,
    onCardSignal,
    statusMessage,
    data, // Capture data
    messagesContainerRef,
    messagesEndRef,
    activeRoomLabel,
    onShowAllMessages,
}: ChatMessagesProps) => {

    const { user } = useAuth();
    const historyById = React.useMemo(
        () => new Map((historyMessages ?? []).map(m => [m.id, m])),
        [historyMessages]
    );

    // The confirmation card (Phase 140) goes under the last reply that prepared the quote only.
    const confirmationsIndex = React.useMemo(() => lastQuoteToolIndex(messages, historyById), [messages, historyById]);

    // 🧠 Extract latest reasoning step from data stream
    const latestReasoning = React.useMemo(() => {
        if (!data || data.length === 0) return null;
        // Search backwards for the last "reasoning" event
        for (let i = data.length - 1; i >= 0; i--) {
            const item = data[i] as { type?: string; data?: unknown };
            if (item && item.type === 'reasoning') {
                return item.data as ReasoningStep;
            }
        }
        return null;
    }, [data]);


    // With token streaming the reply itself shows progress: hide the "thinking"
    // indicator as soon as the assistant message has visible text, and bring it
    // back while that text stands still (a slow model or a tool halfway). An old
    // reply of another room stands still by nature: it does not count.
    const lastMessage = messages[messages.length - 1];
    const replyText = lastMessage?.role === 'assistant'
        ? getVisibleText(lastMessage.parts as { type: string; text?: unknown; data?: unknown }[] | undefined).trim()
        : '';
    const isWriting = isLoading && replyText.length > 0;
    const isQuiet = useQuietReply(isWriting && lastMessage?.id === replyId ? `${replyId}:${replyText.length}` : null);
    const showThinking = isLoading && (!isWriting || isQuiet);

    // Replies streamed live in this tab (not restored from history) get the
    // progressive reveal. State adjusted during render (React's documented
    // pattern for derived state): runs once per new live reply.
    const [liveReplyIds, setLiveReplyIds] = React.useState<ReadonlySet<string>>(() => new Set());
    const liveCandidate = isLoading && lastMessage?.role === 'assistant' ? lastMessage.id : undefined;
    if (liveCandidate && !liveReplyIds.has(liveCandidate)) {
        setLiveReplyIds(new Set(liveReplyIds).add(liveCandidate));
    }

    // While SYD asks about the windows of the photo the card waits for the answer (1.1-bis).
    const cardMessage = messages[confirmationsIndex];
    const cardMessageId = cardMessage?.id ?? null;
    const { held, reminder } = useCardHold({
        // A guest has no card, and their project id is an access token.
        projectId: user && !user.isAnonymous ? sessionId || null : null,
        cardMessageId,
        replyText: getVisibleText(cardMessage?.parts as { type: string; text?: unknown; data?: unknown }[] | undefined),
        // With the reply being written now, not yet in the state: it was never read from the history.
        live: cardMessageId !== null && (liveReplyIds.has(cardMessageId) || cardMessageId === liveCandidate),
        busy: isLoading,
        answered: cardMessageId !== null && cardMessageId !== (replyId ?? lastMessage?.id),
        // Saved by the backend with the stream, the reply may reach the history a moment after it.
        replyPending: !!replyId && liveReplyIds.has(replyId) && !historyById.has(replyId),
    });
    // One string: MessageItem's memo compares it by value.
    const cardReminder = reminder.length > 0 ? [...reminder, SEND_ANYWAY].join('\n') : undefined;

    return (
        <div
            ref={messagesContainerRef}
            data-testid="chat-messages"
            className="flex-1 overflow-y-auto px-3 py-2.5 space-y-3.5 scrollbar-thin scrollbar-thumb-line-strong/30 hover:scrollbar-thumb-line-strong/50 scrollbar-track-transparent overscroll-contain touch-pan-y"
            style={scrollStyle}
        >
            {/* Keep this flex-col div as the persistent firstElementChild so
                useChatScroll's ResizeObserver never detaches when toggling the room empty state. */}
            <div className="flex flex-col space-y-3.5">
                {/* Always there, so a screen reader hears what appears above the card. */}
                <span className="sr-only" role="status">{cardReminder}</span>
                {activeRoomLabel && (
                    <span className="sr-only" role="status" aria-live="polite" aria-atomic="true">
                        {messages.length === 0
                            ? `Stanza ${activeRoomLabel}: nessun messaggio`
                            : `Stanza ${activeRoomLabel}: ${messages.length} ${messages.length === 1 ? 'messaggio' : 'messaggi'}`}
                    </span>
                )}
                {!isLoading && messages.length === 0 && activeRoomLabel ? (
                    <div
                        data-testid="room-empty-state"
                        className="my-10 mx-auto max-w-xs px-4 text-center space-y-3"
                    >
                        <p className="text-base font-semibold text-ink text-balance">
                            Nessun messaggio ancora in {activeRoomLabel}
                        </p>
                        <p className="text-sm text-ink-muted leading-relaxed">
                            Scrivi un messaggio o carica una foto per iniziare in questa stanza.
                        </p>
                        {onShowAllMessages && (
                            <button
                                type="button"
                                onClick={onShowAllMessages}
                                className="inline-flex items-center justify-center rounded-full border border-line bg-surface px-4 h-11 md:h-9 text-sm font-medium text-ink hover:border-primary hover:bg-primary-subtle/50 transition-colors focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                            >
                                Mostra tutti i messaggi
                            </button>
                        )}
                    </div>
                ) : (
                    <AnimatePresence initial={false}>
                        {messages.map((msg, idx) => (
                            <MessageItem
                                key={msg.id || idx}
                                message={msg}
                                sessionId={sessionId || ""}
                                onImageClick={onImageClick || noopImageClick}
                                onQuickPrompt={msg.id === 'welcome-msg' && !isLoading ? onQuickPrompt : undefined}
                                historyMessage={msg.id ? historyById.get(msg.id) : undefined}
                                animate={!!msg.id && liveReplyIds.has(msg.id)}
                                showConfirmations={idx === confirmationsIndex && !held}
                                cardReminder={idx === confirmationsIndex ? cardReminder : undefined}
                                onCardSignal={onCardSignal}
                            />
                        ))}
                    </AnimatePresence>
                )}

                {/* AI Processing State - Dynamic Status */}
                {/* 🔒 FIX: Strict Loading Gate - Only show when actually loading */}
                {/* Inside the div useChatScroll follows: when it comes back under a long reply it stays in view. */}
                {showThinking && (
                    <motion.div
                        initial={{ opacity: 0, y: 10 }}
                        animate={{ opacity: 1, y: 0 }}
                        exit={{ opacity: 0, scale: 0.9 }}
                        className="flex gap-2.5 items-end"
                    >
                        <ArchitectAvatar className="w-8 h-8 mb-0.5 shrink-0" />
                        <div className="pl-2">
                            <ThinkingIndicator
                                message={typingMessage || undefined}
                                statusMessage={statusMessage || undefined}
                                reasoningData={latestReasoning}
                            />
                        </div>
                    </motion.div>
                )}
            </div>

            <div ref={messagesEndRef} />
        </div>
    );
};

// ✅ Memoize component to prevent re-renders when props haven't changed
export const ChatMessages = React.memo(ChatMessagesComponent);
