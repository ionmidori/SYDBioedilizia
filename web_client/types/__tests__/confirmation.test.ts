import {
  confirmationResultSchema,
  measureSourceSchema,
  confirmationStateSchema,
  confirmationUpdateSchema,
} from '../confirmation';
import { priceEstimateSchema, quoteRevisionSchema } from '../quote';

// What GET /api/projects/{id}/confirmations returns (ConfirmationState.model_dump(mode="json")).
const STATE = {
  sections: [
    {
      section_key: 'bagno1',
      label: 'Bagno',
      pending: true,
      measures: [
        {
          name: 'mq',
          label: 'Superficie pavimento',
          value: 6,
          source: 'estimated',
          proposed: null,
          candidates: [5.5, 6],
        },
        {
          name: 'mq_pareti',
          label: 'Superficie pareti',
          value: null,
          source: null,
          proposed: null,
          candidates: [],
        },
      ],
      element_choices: [
        {
          element: 'vasca',
          label: 'Vasca',
          action: 'replace',
          confirmed: false,
          options: [
            { action: 'replace', label: 'sostituisci' },
            { action: 'reuse', label: 'riutilizza' },
            { action: 'keep', label: 'lascia in posa' },
          ],
        },
      ],
      package_choices: [],
      windows: [],
    },
    {
      section_key: 'chat',
      label: null,
      pending: false,
      measures: [],
      element_choices: [],
      package_choices: [],
      windows: [],
    },
  ],
  editable: true,
  precision: null,
  proposal_pending: false,
  photo_questions: [],
  window_notice: '',
};

describe('confirmation schemas (Golden Sync with schemas/confirmation.py)', () => {
  it('accepts the state as the backend returns it', () => {
    expect(confirmationStateSchema.parse(STATE)).toEqual(STATE);
  });

  it('reads a change waiting for the button, and none from a backend that does not say', () => {
    expect(confirmationStateSchema.parse({ ...STATE, proposal_pending: true }).proposal_pending).toBe(true);
    const older: Record<string, unknown> = { ...STATE };
    delete older.proposal_pending;
    expect(confirmationStateSchema.parse(older).proposal_pending).toBe(false);
  });

  it('reads the open questions and the standard-window note, and none from a backend that does not say', () => {
    const state = { ...STATE, photo_questions: ['Cambiamo tutte le finestre?'], window_notice: 'Ne calcolo 1.' };
    expect(confirmationStateSchema.parse(state)).toEqual(state);
    const older: Record<string, unknown> = { ...STATE };
    delete older.photo_questions;
    delete older.window_notice;
    expect(confirmationStateSchema.parse(older)).toMatchObject({ photo_questions: [], window_notice: '' });
  });

  it('gives no windows and no package choices for a section of a backend that does not say', () => {
    const older: Record<string, unknown> = { ...STATE.sections[0] };
    delete older.windows;
    delete older.package_choices;
    const [section] = confirmationStateSchema.parse({ ...STATE, sections: [older] }).sections;
    expect(section.windows).toEqual([]);
    expect(section.package_choices).toEqual([]);
  });

  const WINDOW = { kind: 'porta_finestra', count: 1, width_m: null, height_m: null, opening: null, source: 'reserve' };
  const CHOICE = {
    assembly_id: 'ASM-INFISSI',
    choice: 'materiale_infissi',
    label: 'Finestre in',
    option: 'pvc',
    confirmed: false,
    options: [{ option: 'pvc', label: 'PVC' }],
  };
  const stateWith = (extra: object) => ({ ...STATE, sections: [{ ...STATE.sections[0], ...extra }] });

  it('reads the windows and the package choices of a section', () => {
    const state = stateWith({ windows: [WINDOW], package_choices: [CHOICE] });
    expect(confirmationStateSchema.parse(state).sections[0]).toMatchObject({
      windows: [WINDOW],
      package_choices: [CHOICE],
    });
  });

  it.each([
    ['kind', { kind: 'oblo' }],
    ['opening', { opening: 'vasistas' }],
    ['source', { source: 'guess' }],
  ])('rejects a window with an unknown %s', (_label, patch) => {
    const state = stateWith({ windows: [{ ...WINDOW, ...patch }] });
    expect(confirmationStateSchema.safeParse(state).success).toBe(false);
  });

  const ROW = { kind: 'finestra', count: 2, width_m: 1.2, height_m: 1.4, opening: 'battente' };

  it('sends the rows the card showed with the new ones', () => {
    const update = confirmationUpdateSchema.parse({ windows: [ROW], windows_before: [{ ...ROW, count: 1 }] });
    expect(update.windows_before).toEqual([{ ...ROW, count: 1 }]);
  });

  it.each([
    ['without the new rows', { measures: [{ name: 'mq', value: 6 }], windows_before: [ROW] }],
    ['with no row', { windows: [ROW], windows_before: [] }],
    ['with too many rows', { windows: [ROW], windows_before: Array(11).fill(ROW) }],
    ['with a source', { windows: [ROW], windows_before: [{ ...ROW, source: 'photo' }] }],
  ])('refuses the rows shown %s', (_label, body) => {
    const parsed = confirmationUpdateSchema.safeParse(body);
    expect(parsed.success).toBe(false);
  });

  it('accepts the result of a confirmation', () => {
    const result = { recalculated: false, blocked_sections: ['cucina1'], state: { ...STATE, precision: 85 } };
    expect(confirmationResultSchema.parse(result)).toEqual(result);
  });

  it.each([
    ['an unknown measure source', { source: 'guess' }],
    ['a value that is not a number', { value: '6' }],
  ])('rejects a measure with %s', (_label, patch) => {
    const section = { ...STATE.sections[0], measures: [{ ...STATE.sections[0].measures[0], ...patch }] };
    expect(confirmationStateSchema.safeParse({ ...STATE, sections: [section] }).success).toBe(false);
  });

  it('knows every source of a measure of the backend, the calculated one included', () => {
    expect(measureSourceSchema.options).toEqual([
      'declared',
      'photo',
      'estimated',
      'brief',
      'confirmed',
      'calculated',
    ]);
  });

  it('rejects an unknown element action', () => {
    const choice = { ...STATE.sections[0].element_choices[0], action: 'paint' };
    const section = { ...STATE.sections[0], element_choices: [choice] };
    expect(confirmationStateSchema.safeParse({ ...STATE, sections: [section] }).success).toBe(false);
  });

  it('builds the body of a confirmation', () => {
    const body = { measures: [{ name: 'mq', value: 6 }], element_choices: [{ element: 'vasca', action: 'keep' }] };
    expect(confirmationUpdateSchema.parse(body)).toEqual(body);
  });

  it.each([
    ['nothing to confirm', {}],
    ['a value over 10 000', { measures: [{ name: 'mq', value: 10_001 }] }],
    ['a measure twice', { measures: [{ name: 'mq', value: 6 }, { name: 'mq', value: 7 }] }],
    ['an unknown field', { measures: [{ name: 'mq', value: 6 }], price: 10 }],
    [
      'more than 32 choices',
      { element_choices: Array.from({ length: 33 }, (_, i) => ({ element: `e${i}`, action: 'keep' })) },
    ],
  ])('rejects a body with %s', (_label, body) => {
    expect(confirmationUpdateSchema.safeParse(body).success).toBe(false);
  });
});

describe('package choices (L5, PR 5)', () => {
  const CHOICE = { assembly_id: 'ASM-PAVIMENTO', choice: 'posa_pavimento', option: 'sopra' };

  it('takes a package choice alone', () => {
    expect(confirmationUpdateSchema.parse({ package_choices: [CHOICE] }).package_choices).toEqual([CHOICE]);
  });

  it('leaves the key out of a body without choices', () => {
    const body = confirmationUpdateSchema.parse({ measures: [{ name: 'mq', value: 6 }] });
    expect(body).not.toHaveProperty('package_choices');
  });

  it.each([
    ['the same choice twice', [CHOICE, { ...CHOICE, option: 'togliere' }]],
    ['an empty option', [{ ...CHOICE, option: '' }]],
    ['an unknown field', [{ ...CHOICE, label: 'Posa' }]],
    ['more than 32 choices', Array.from({ length: 33 }, (_, i) => ({ ...CHOICE, choice: `c${i}` }))],
  ])('rejects %s', (_label, choices) => {
    expect(confirmationUpdateSchema.safeParse({ package_choices: choices }).success).toBe(false);
  });

  it('takes the same choice of two packages', () => {
    const choices = [CHOICE, { ...CHOICE, assembly_id: 'ASM-CUCINA-FULL' }];
    expect(confirmationUpdateSchema.safeParse({ package_choices: choices }).success).toBe(true);
  });

  it('reads a state from a backend that does not say a choice is the default', () => {
    const state = {
      ...STATE,
      sections: [{ ...STATE.sections[0], package_choices: [{ ...CHOICE, label: 'Posa', confirmed: false, options: [] }] }],
    };
    expect(confirmationStateSchema.parse(state).sections[0].package_choices[0]).toMatchObject({
      defaulted: false, from_photo: false,
    });
  });
});

describe('price estimate (Golden Sync with schemas/price_range.py)', () => {
  const FULL = { low: 1100, high: 1400, precision: 90, policy_version: '1.0.0' };

  it('reads the range the team sees', () => {
    expect(priceEstimateSchema.parse(FULL)).toEqual(FULL);
  });

  it('reads the precision only, as the client gets it', () => {
    expect(priceEstimateSchema.parse({ precision: 90 })).toEqual({ precision: 90 });
  });

  it('keeps the range of a revision', () => {
    const revision = quoteRevisionSchema.parse({ version: 1, actor_kind: 'ai', estimate: FULL });
    expect(revision.estimate).toEqual(FULL);
  });
});

describe('confirmation body with the windows (L5)', () => {
  const ROW = { kind: 'finestra', count: 2, width_m: 1.2, height_m: 1.4, opening: 'battente' };

  it('takes the rows alone, and leaves the key out when the windows are not touched', () => {
    expect(confirmationUpdateSchema.parse({ windows: [ROW] }).windows).toEqual([ROW]);
    const measures = confirmationUpdateSchema.parse({ measures: [{ name: 'mq', value: 6 }] });
    expect('windows' in measures).toBe(false);
  });

  it.each([
    ['no rows', []],
    ['eleven rows', Array.from({ length: 11 }, () => ROW)],
    ['a count of zero', [{ ...ROW, count: 0 }]],
    ['half a window', [{ ...ROW, count: 1.5 }]],
    ['sides in centimetres', [{ ...ROW, width_m: 120, height_m: 140 }]],
    ['one side only', [{ ...ROW, height_m: null }]],
    ['a source, which the client never sends', [{ ...ROW, source: 'confirmed' }]],
  ])('rejects %s', (_label, windows) => {
    expect(confirmationUpdateSchema.safeParse({ windows }).success).toBe(false);
  });
});
