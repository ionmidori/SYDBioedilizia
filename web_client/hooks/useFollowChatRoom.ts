import { useEffect, useRef } from 'react';
import type { ChatStatus, UIMessage } from 'ai';
import { ACTIVE_ROOM_EVENT } from '@/hooks/useActiveRoom';
import type { RoomChip } from '@/hooks/useProjectRooms';
import type { Message } from '@/types/chat';

const seenKey = (projectId: string) => `active_room_seen:${projectId}`;

function readSeen(projectId: string): string {
    try {
        return localStorage.getItem(seenKey(projectId)) ?? '';
    } catch {
        return '';
    }
}

/** Never goes back: a pick is timed by this device, whose clock may be behind the chat's. */
function storeSeen(projectId: string, timestamp: string): void {
    if (timestamp <= readSeen(projectId)) return;
    try {
        localStorage.setItem(seenKey(projectId), timestamp);
    } catch {
        // Private mode / blocked storage: remembered for this page only.
    }
}

interface UseFollowChatRoomOptions {
    projectId: string | null;
    rooms: RoomChip[];
    /** When the client last picked a room on this page (useActiveRoom). */
    pickedAt: string | null;
    /** The project's chat history (oldest first), shared by every device. */
    history: Message[];
    /** `useChat` messages and status: they tell the turns made on this page. */
    messages: UIMessage[];
    status: ChatStatus;
}

/**
 * The active room follows the chat across devices: a turn made elsewhere after
 * the last one this browser took into account makes its room active, with the
 * same event as the agent's `select_room` (chip and room filter follow).
 *
 * A turn counts from the client's message, not from SYD's reply: a reply that
 * lands after the client picked a chip here does not undo the pick. The turns
 * made on this page are skipped: their room is already the active one.
 */
export function useFollowChatRoom({
    projectId,
    rooms,
    pickedAt,
    history,
    messages,
    status,
}: UseFollowChatRoomOptions): void {
    const ownIdsRef = useRef(new Set<string>());
    const seenRef = useRef<{ projectId: string; timestamp: string } | null>(null);

    useEffect(() => {
        if (status !== 'submitted' && status !== 'streaming') return;
        const sent = messages.findLast((m) => m.role === 'user');
        if (sent) ownIdsRef.current.add(sent.id);
    }, [messages, status]);

    // A pick holds after a reload too.
    useEffect(() => {
        if (projectId && pickedAt) storeSeen(projectId, pickedAt);
    }, [projectId, pickedAt]);

    useEffect(() => {
        if (!projectId) return;
        // The backend saves the client's message last: the whole turn is in the history with it.
        const start = history.findLastIndex((m) => m.role === 'user');
        const sentAt = history[start]?.timestamp;
        if (!sentAt || (pickedAt && sentAt <= pickedAt)) return;
        const seen = seenRef.current?.projectId === projectId ? seenRef.current.timestamp : readSeen(projectId);
        if (sentAt <= seen) return;
        // SYD's reply has the room the turn ended in. Tool results may have the one before.
        const last = history
            .slice(start)
            .findLast((m) => m.role !== 'tool' && rooms.some((r) => r.room_id === m.roomId));
        const own = ownIdsRef.current.has(history[start].id ?? '');
        if (!last && !own) return;
        seenRef.current = { projectId, timestamp: sentAt };
        storeSeen(projectId, sentAt);
        if (own || !last) return;
        window.dispatchEvent(
            new CustomEvent(ACTIVE_ROOM_EVENT, { detail: { type: 'active_room', roomId: last.roomId } }),
        );
    }, [projectId, rooms, pickedAt, history]);
}
