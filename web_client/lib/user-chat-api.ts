/**
 * The signed-in user's chats: one chat = one quote, one chat open at a time, chosen by the backend.
 *
 * Golden Sync with backend_python/src/schemas/user_chat.py (types/user-chat.ts).
 */
import { fetchValidated } from '@/lib/api-client';
import {
    newChatRequestSchema,
    userChatListSchema,
    userChatResponseSchema,
    type UserChatList,
    type UserChatResponse,
} from '@/types/user-chat';

const API_ROOT = process.env.NEXT_PUBLIC_API_URL || '/api/py';

export const userChatApi = {
    /** The user's chat id, assigned by the backend on the first call (403 for guests). */
    getMyChat: (): Promise<UserChatResponse> => fetchValidated(`${API_ROOT}/me/chat`, userChatResponseSchema),

    /** Every chat of the user, latest activity first. */
    listMyChats: (): Promise<UserChatList> => fetchValidated(`${API_ROOT}/me/chats`, userChatListSchema),

    /** Leave `fromChatId`, the chat on screen, for an empty one. Nothing is deleted. */
    startNewChat: (fromChatId: string): Promise<UserChatResponse> =>
        fetchValidated(`${API_ROOT}/me/chats`, userChatResponseSchema, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(newChatRequestSchema.parse({ from_chat_id: fromChatId })),
        }),

    /** Go back to an earlier chat (409 when it cannot be opened again). */
    openChat: (chatId: string): Promise<UserChatResponse> =>
        fetchValidated(`${API_ROOT}/me/chats/${encodeURIComponent(chatId)}/open`, userChatResponseSchema, {
            method: 'POST',
        }),
};
