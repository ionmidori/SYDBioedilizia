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

function storeSeen(projectId: string, timestamp: string): void {
    try {
        localStorage.setItem(seenKey(projectId), timestamp);
    } catch {
        // Private mode / blocked storage: remembered for this page only.
    }
}

interface UseFollowChatRoomOptions {
    projectId: string | null;
    rooms: RoomChip[];
    /** The project's chat history (oldest first), shared by every device. */
    history: Message[];
    /** `useChat` messages and status: they tell the turns made on this page. */
    messages: UIMessage[];
    status: ChatStatus;
}

/**
 * The active room follows the chat across devices: a message written elsewhere
 * after the last one this browser took into account makes its room active, with
 * the same event as the agent's `select_room` (chip and room filter follow).
 *
 * The turns made on this page never do: their room is already the active one,
 * or the client picked another chip while SYD was answering.
 */
export function useFollowChatRoom({ projectId, rooms, history, messages, status }: UseFollowChatRoomOptions): void {
    const ownIdsRef = useRef(new Set<string>());
    const wasInTurnRef = useRef(false);
    const seenRef = useRef<{ projectId: string; timestamp: string } | null>(null);

    useEffect(() => {
        const inTurn = status === 'submitted' || status === 'streaming';
        // The render that ends the turn may be the first with the reply's id.
        if (inTurn || wasInTurnRef.current) {
            const turnStart = messages.findLastIndex((m) => m.role === 'user');
            messages.slice(Math.max(turnStart, 0)).forEach((m) => ownIdsRef.current.add(m.id));
        }
        wasInTurnRef.current = inTurn;
    }, [messages, status]);

    useEffect(() => {
        if (!projectId) return;
        // Tool results are skipped: they are saved during the turn, before SYD's last choice of room.
        const last = history.findLast(
            (m) => (m.role === 'user' || m.role === 'assistant') && rooms.some((r) => r.room_id === m.roomId),
        );
        if (!last?.timestamp) return;
        const seen = seenRef.current?.projectId === projectId ? seenRef.current.timestamp : readSeen(projectId);
        if (last.timestamp <= seen) return;
        seenRef.current = { projectId, timestamp: last.timestamp };
        storeSeen(projectId, last.timestamp);
        if (last.id && ownIdsRef.current.has(last.id)) return;
        window.dispatchEvent(
            new CustomEvent(ACTIVE_ROOM_EVENT, { detail: { type: 'active_room', roomId: last.roomId } }),
        );
    }, [projectId, rooms, history]);
}
