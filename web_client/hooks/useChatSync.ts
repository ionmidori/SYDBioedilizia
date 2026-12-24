import { useEffect, useRef } from 'react';
import type { ChatStatus, UIMessage as Message } from 'ai';
import type { Message as FirestoreMessage } from '@/types/chat';
import { planHistorySync } from '@/lib/chat/history-sync';
import { buildFullHistory } from '@/lib/chat/messages';
import { logger } from '@/lib/logger';

interface UseChatSyncOptions {
    /** Current `useChat` messages. */
    messages: Message[];
    /** `useChat().setMessages` — the only writer of SDK state this hook touches. */
    setMessages: (messages: Message[]) => void;
    /** Raw Firestore history for the current session. */
    historyMessages: FirestoreMessage[];
    historyLoaded: boolean;
    /** Session the history was actually loaded for (see useChatHistory). */
    loadedForSessionId: string | undefined;
    sessionId: string | null;
    status: ChatStatus;
    /** Monotonic counter bumped after a chat clear to allow shrinking SDK state once. */
    clearGeneration?: number;
}

/**
 * Keep the AI SDK message state in sync with the Firestore history.
 *
 * The decision lives in the pure `planHistorySync` (lib/chat/history-sync.ts),
 * where every guard and race condition is unit-tested. This hook only owns the
 * per-session refs and applies the decision: the `setTimeout(…, 0)` defers
 * `setMessages` out of the effect commit.
 */
export function useChatSync({
    messages,
    setMessages,
    historyMessages,
    historyLoaded,
    loadedForSessionId,
    sessionId,
    status,
    clearGeneration,
}: UseChatSyncOptions): void {
    const welcomeInjectedRef = useRef(false);
    const isFirstSyncRef = useRef(true);
    const allowShrinkRef = useRef(false);
    const lastClearGenRef = useRef(clearGeneration ?? 0);
    const staleHistoryAtClearRef = useRef<readonly FirestoreMessage[] | null>(null);
    const lastHistoryRef = useRef<readonly FirestoreMessage[]>([]);
    /** Every message the history of this session ever had, with its timestamp (ISO). */
    const seenRef = useRef(new Map<string, string>());
    const deletedElsewhereRef = useRef(new Set<string>());

    // Reset per-session refs when sessionId changes.
    useEffect(() => {
        welcomeInjectedRef.current = false;
        isFirstSyncRef.current = true;
        allowShrinkRef.current = false;
        staleHistoryAtClearRef.current = null;
        lastHistoryRef.current = [];
        seenRef.current = new Map();
        deletedElsewhereRef.current = new Set();
    }, [sessionId]);

    useEffect(() => {
        if (clearGeneration !== undefined && clearGeneration !== lastClearGenRef.current) {
            lastClearGenRef.current = clearGeneration;
            allowShrinkRef.current = true;
            staleHistoryAtClearRef.current = historyMessages;
        }

        // Cleared on another device: messages left the history. It also happens on opening the
        // chat, when Firestore gives this browser's cached copy before the server's. Only those
        // messages go: a turn still being saved was never in the history. The history is the
        // newest messages only, so one that slid out (older than all of it) was not deleted,
        // unless the history got shorter: then it has room for every message left.
        const deletedElsewhere = deletedElsewhereRef.current;
        const historySettled = historyLoaded && loadedForSessionId === sessionId;
        if (historySettled && historyMessages !== lastHistoryRef.current) {
            const shorter = historyMessages.length < lastHistoryRef.current.length;
            const oldest = historyMessages[0]?.timestamp ?? '';
            seenRef.current.forEach((timestamp, id) => {
                if (shorter || timestamp > oldest) deletedElsewhere.add(id);
            });
            historyMessages.forEach((m) => {
                if (!m.id) return;
                seenRef.current.set(m.id, m.timestamp ?? '');
                deletedElsewhere.delete(m.id);
            });
            lastHistoryRef.current = historyMessages;
        }
        const inTurn = status === 'submitted' || status === 'streaming';
        const current = historySettled && !inTurn ? messages.filter((m) => !deletedElsewhere.has(m.id)) : messages;

        // ALWAYS prepend the welcome message to the history so it persists.
        const fullHistory = buildFullHistory(historyMessages);

        // If an optimistic clear just shrunk SDK messages before Firestore's snapshot updated,
        // skip re-applying the stale pre-clear snapshot so deleted messages do not flicker back.
        if (
            allowShrinkRef.current &&
            staleHistoryAtClearRef.current !== null &&
            historyMessages === staleHistoryAtClearRef.current &&
            fullHistory.length > current.length
        ) {
            return;
        }

        const decision = planHistorySync({
            sdkMessages: current,
            fullHistory,
            historyLength: historyMessages.length,
            status,
            historyLoaded,
            sessionMatches: loadedForSessionId === sessionId,
            isFirstSync: isFirstSyncRef.current,
            welcomeInjected: welcomeInjectedRef.current,
            allowShrink: allowShrinkRef.current,
        });

        if (decision.kind === 'noop') {
            if (decision.reason === 'awaiting-snapshot') {
                logger.debug('[ChatProvider] Sync Guard: Waiting for history snapshot...');
            } else if (decision.reason === 'in-sync' || decision.reason === 'welcome-only') {
                allowShrinkRef.current = false;
                staleHistoryAtClearRef.current = null;
            }
            if (current.length === messages.length) return;
            const timerId = setTimeout(() => setMessages(current), 0);
            return () => clearTimeout(timerId);
        }

        switch (decision.reason) {
            case 'cold-start':
                logger.debug('[ChatProvider] Cold start: Injecting welcome message.');
                welcomeInjectedRef.current = true;
                break;
            case 'first-sync':
                logger.debug(`[ChatProvider] Initial history sync (${fullHistory.length} messages)`);
                isFirstSyncRef.current = false;
                break;
            default:
                logger.debug(`[ChatProvider] History Sync (Mismatch: SDK ${messages.length} vs Hist ${fullHistory.length})`);
        }

        const timerId = setTimeout(() => {
            allowShrinkRef.current = false;
            staleHistoryAtClearRef.current = null;
            setMessages(decision.messages);
        }, 0);
        return () => clearTimeout(timerId);
    }, [historyLoaded, historyMessages, loadedForSessionId, sessionId, setMessages, status, messages, clearGeneration]);
}
