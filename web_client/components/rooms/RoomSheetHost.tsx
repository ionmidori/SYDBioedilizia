'use client';

import { useState } from 'react';
import { ResponsiveDrawer } from '@/components/ui/responsive-drawer';
import type { RoomChip } from '@/hooks/useProjectRooms';
import { closeRoomSheet, useRoomSheetParam } from '@/lib/room-sheet-url';
import { RoomSheet } from './RoomSheet';

/**
 * Shows the room sheet named in `?scheda=` (card-recap PR C): beside the chat on desktop (non
 * modal: the client keeps writing and sees the sheet change), a two-height drawer on mobile. Only a
 * room of the project opens: an unknown id opens nothing. Closing takes the param away.
 */
export function RoomSheetHost({
  projectId,
  rooms,
  panelClassName,
}: {
  projectId: string | null;
  rooms: readonly RoomChip[];
  /** Desktop: where the panel stands (beside the floating chat). */
  panelClassName?: string;
}) {
  const roomId = useRoomSheetParam();
  const room = projectId ? rooms.find((r) => r.room_id === roomId) : undefined;
  // The last room shown stays in the panel while it closes (its exit animation).
  const [shown, setShown] = useState(room);
  if (room && (room.room_id !== shown?.room_id || room.label !== shown.label)) setShown(room);

  return (
    <ResponsiveDrawer
      kind="side-panel"
      open={room !== undefined}
      onOpenChange={(open) => !open && closeRoomSheet()}
      title={shown ? `Scheda ${shown.label}` : undefined}
      panelClassName={panelClassName}
    >
      {shown && projectId && <RoomSheet projectId={projectId} roomId={shown.room_id} />}
    </ResponsiveDrawer>
  );
}
