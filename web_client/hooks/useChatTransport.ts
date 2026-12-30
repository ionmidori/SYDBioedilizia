import { useCallback, useMemo } from 'react';
import { DefaultChatTransport, type UIMessage as Message } from 'ai';
import { useAuth } from '@/hooks/useAuth';
import { auth } from '@/lib/firebase';
import { getAppCheckHeader } from '@/lib/api-client';
import { getMessageText } from '@/lib/chat/messages';
import { logger } from '@/lib/logger';

/** Window sent on the wire (backend accepts up to 60 and only reads the last message). */
export const MAX_TRANSPORT_MESSAGES = 50;

interface UseChatTransportOptions {
    /** `null` while the chat id is not known: ChatProvider sends nothing then. */
    sessionId: string | null;
    /** Room of the chat the turn is about (Phase 138). */
    activeRoomId?: string | null;
}

/**
 * Build the AI SDK transport: authenticated headers plus the request body
 * enrichment that every chat call needs (sessionId / roomId). The chat is the
 * project (Phase 139): no separate project id.
 */
export function useChatTransport({
    sessionId,
    activeRoomId = null,
}: UseChatTransportOptions): DefaultChatTransport<Message> {
    const { refreshToken } = useAuth();

    // -- DYNAMIC HEADERS/BODY RESOLVER --
    // AI SDK v7: transport headers/body can be async functions (Resolvable)
    // The ID token comes straight from the Firebase SDK, which caches it and
    // refreshes it only when it is about to expire. `refreshToken()` is NOT on
    // this path: it also awaits the `setAuthCookie` server action (a round trip
    // to Next.js before the chat request could even start), and the cookie is
    // already kept in sync by AuthProvider on every token change.
    const getBearerToken = useCallback(async (): Promise<string | null> => {
        const currentUser = auth.currentUser;
        if (currentUser) {
            try {
                return await currentUser.getIdToken();
            } catch (err) {
                console.error('[ChatProvider] getIdToken failed:', err);
            }
        }
        // Rare: React state holds the user before auth.currentUser is set
        // (right after signInAnonymously). refreshToken() falls back to it.
        logger.debug('[ChatProvider] auth.currentUser unavailable, falling back to refreshToken()');
        return refreshToken();
    }, [refreshToken]);

    // Same helper as fetchWithAuth: one retry with a forced refresh, and when no
    // token comes `X-AppCheck-Error` tells the backend log why (iPhone: low
    // reCAPTCHA score, throttle, timeout). The request goes out either way: the
    // backend decides what an unattested request may do.
    const getAppCheckHeaders = useCallback(async (): Promise<Record<string, string>> => {
        if (process.env.NEXT_PUBLIC_ENABLE_APP_CHECK !== 'true') return {};
        return getAppCheckHeader();
    }, []);

    const resolveHeaders = useCallback(async (): Promise<Record<string, string>> => {
        // Independent: fetched in parallel.
        const [token, appCheckHeaders] = await Promise.all([getBearerToken(), getAppCheckHeaders()]);
        const headers: Record<string, string> = {};

        if (token) {
            headers['Authorization'] = `Bearer ${token}`;
        } else {
            console.warn('[ChatProvider] ⚠️ No token available for Authorization header — request may fail with 401');
        }
        return { ...headers, ...appCheckHeaders };
    }, [getBearerToken, getAppCheckHeaders]);

    // NOTE: DefaultChatTransport does NOT accept `body` as a function.
    // Dynamic body fields must be injected via `prepareSendMessagesRequest`.
    return useMemo(() => new DefaultChatTransport<Message>({
        api: '/api/chat',
        headers: resolveHeaders,
        prepareSendMessagesRequest: ({ id, messages, body: sdkBody }) => {
            // sdkBody = { ...transport.body (static), ...options.body (per-request) }
            // options.body carries mediaUrls, mediaMetadata, videoFileUris from ChatWidget.
            const extra = (sdkBody ?? {}) as Record<string, unknown>;
            const wireMessages = messages.slice(-MAX_TRANSPORT_MESSAGES);
            const body: Record<string, unknown> = {
                id,
                messages: wireMessages,
                ...extra,
                sessionId,
                // A room set by the caller wins, "no room" included (a turn tried again):
                // buildMediaPayload sends the room the photos of this turn were filed in.
                roomId: 'roomId' in extra ? (extra.roomId ?? undefined) : (activeRoomId ?? undefined),
            };

            const msgs = body.messages as Message[];
            const lastMsg = msgs?.[msgs.length - 1];
            const lastMsgContent = getMessageText(lastMsg);

            if (process.env.NODE_ENV === 'development') {
                logger.debug('[ChatProvider] prepareSendMessagesRequest body:', JSON.stringify({
                    sessionId: body.sessionId,
                    messagesCount: msgs?.length,
                    lastMessageRole: lastMsg?.role,
                    lastMessageContent: String(lastMsgContent).substring(0, 50),
                    mediaUrlsCount: Array.isArray(body.mediaUrls) ? (body.mediaUrls as unknown[]).length : 0,
                }));
            }
            return { body };
        },
    }), [resolveHeaders, sessionId, activeRoomId]);
}
