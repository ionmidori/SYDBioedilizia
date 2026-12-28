import { roomSheetSchema } from '../room-sheet';

// What GET /api/projects/{id}/rooms/{room_id}/sheet returns (RoomSheet.model_dump(mode="json")).
const SHEET = {
  room: {
    room_id: 'bagno1',
    label: 'Bagno',
    room_type: 'bagno',
    summary: 'Bagno da rifare',
    brief: {
      floor_mq: 6,
      walls_mq: null,
      height_m: null,
      length_m: null,
      width_m: null,
      surfaces: null,
      systems: null,
      fixtures: 'vasca',
      criticalities: [],
      decisions: ['doccia al posto della vasca'],
      open_questions: [],
    },
    archived: false,
  },
  section: {
    section_key: 'bagno1',
    label: 'Bagno',
    pending: true,
    measures: [{ name: 'mq', label: 'Pavimento', value: null, source: null, proposed: null, candidates: [] }],
    element_choices: [],
    package_choices: [],
    windows: [],
  },
  works: [{ description: 'Demolizione pavimento', qty: 6, unit: 'mq' }],
  editable: true,
  precision: 70,
};

describe('roomSheetSchema (Golden Sync with schemas/room_sheet.py)', () => {
  it('reads what the backend returns', () => {
    expect(roomSheetSchema.parse(SHEET)).toEqual(SHEET);
  });

  it('reads a room without section, works or precision', () => {
    const sheet = roomSheetSchema.parse({ ...SHEET, section: null, works: [], precision: null });
    expect(sheet.section).toBeNull();
  });

  it.each(['unit_price', 'total', 'ai_reasoning'])('refuses a work carrying %s', (field) => {
    const works = [{ ...SHEET.works[0], [field]: 1 }];
    expect(roomSheetSchema.safeParse({ ...SHEET, works }).success).toBe(false);
  });

  it('refuses a room carrying the spec', () => {
    const room = { ...SHEET.room, intervention_spec: {} };
    expect(roomSheetSchema.safeParse({ ...SHEET, room }).success).toBe(false);
  });
});
