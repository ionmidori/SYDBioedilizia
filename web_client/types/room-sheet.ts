/**
 * Room sheet — Golden Sync with backend_python/src/schemas/room_sheet.py (card-recap flow, PR C).
 *
 * One room as the client sees it: its brief, its section of the summary, its works without any
 * price, the precision of the estimate. Strict objects: a field the backend must never send (a
 * price, the spec) fails the read instead of reaching the screen.
 */
import { z } from 'zod';
import { sectionStateSchema } from './confirmation';
import { roomBriefSchema, roomTypeSchema } from './room';

export const roomSheetRoomSchema = z.strictObject({
  room_id: z.string(),
  label: z.string(),
  room_type: roomTypeSchema,
  summary: z.string().nullable(),
  brief: roomBriefSchema,
  // The client cleared the room's chat: it is out of the summary.
  archived: z.boolean(),
});
export type RoomSheetRoom = z.infer<typeof roomSheetRoomSchema>;

/** A line of the quote for the room, in words: no price, quantity or reasoning. `qty` is 0
 * and `unit` "" (quantities are the team's): the backend keeps them for older pages. */
export const roomWorkSchema = z.strictObject({
  description: z.string(),
  qty: z.number().min(0),
  unit: z.string(),
});
export type RoomWork = z.infer<typeof roomWorkSchema>;

export const roomSheetSchema = z.strictObject({
  room: roomSheetRoomSchema,
  // The room's section of the summary; null while it has no spec.
  section: sectionStateSchema.nullable(),
  works: z.array(roomWorkSchema),
  // The client can still change the quote (none yet, or a draft): the section can be edited.
  editable: z.boolean(),
  // Precision of the estimate (0-100); null without a draft or a range.
  precision: z.number().int().min(0).max(100).nullable(),
});
export type RoomSheet = z.infer<typeof roomSheetSchema>;
