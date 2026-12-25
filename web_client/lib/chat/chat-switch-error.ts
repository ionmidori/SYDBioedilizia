/** Why the user cannot change chat now, in words for them (`describeApiError` shows `message`). */
export class ChatSwitchError extends Error {
    override name = 'ChatSwitchError';
}
