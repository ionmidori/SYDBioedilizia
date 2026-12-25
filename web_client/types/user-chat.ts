/**
 * The signed-in user's chats (/api/me/chat, /api/me/chats) — Golden Sync with
 * backend_python/src/schemas/user_chat.py (one chat = one quote, one chat open at a time).
 *
 * IMPORTANT: Any change to the Pydantic model MUST be reflected here (1:1 parity).
 */
import { z } from 'zod';

export const userChatResponseSchema = z
    .object({
        chat_id: z.string().min(1),
        /** A new, empty chat was created by this call. */
        created: z.boolean(),
    })
    .strict();
export type UserChatResponse = z.infer<typeof userChatResponseSchema>;

/** Body of POST /api/me/chats: the chat on screen, so a second click opens no other one. */
export const newChatRequestSchema = z.object({ from_chat_id: z.string().min(1).max(128) }).strict();
export type NewChatRequest = z.infer<typeof newChatRequestSchema>;

export const userChatListItemSchema = z.object({
    chat_id: z.string().min(1),
    title: z.string(),
    /** Last activity. */
    updated_at: z.string(),
    /** The chat the user is in; the others open with POST /api/me/chats/{chat_id}/open. */
    active: z.boolean(),
    quote_number: z.string().nullable().optional(),
    /** As the client sees it; `deleted`: the chat cannot be opened again. */
    quote_status: z.string().nullable().optional(),
});
export type UserChatListItem = z.infer<typeof userChatListItemSchema>;

/** GET /api/me/chats: latest activity first. */
export const userChatListSchema = z.object({ chats: z.array(userChatListItemSchema) });
export type UserChatList = z.infer<typeof userChatListSchema>;
