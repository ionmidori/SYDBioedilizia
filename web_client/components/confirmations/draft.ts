import {
  type ConfirmationUpdate,
  type ElementAction,
  type ElementChoiceState,
  type MeasureState,
  type PackageChoiceState,
  type WindowKind,
  type WindowOpening,
  type WindowRow,
  MEASURE_MAX,
  WINDOW_COUNT_MAX,
  WINDOW_SIDE_MAX,
  WINDOW_SIDE_MIN,
  confirmationUpdateSchema,
} from '@/types/confirmation';

/** What the client is about to confirm: the given measures and choices, or what is wrong with them. */
export type Draft = { update: ConfirmationUpdate } | { problem: 'empty' | 'range' };

export const PROBLEM_HINT = {
  empty: 'Indica tutte le misure per confermare.',
  range: `Ogni misura va da 0 a ${MEASURE_MAX.toLocaleString('it-IT')}.`,
} as const;

/**
 * The fields of a section after the server sent new values (the card is read again): what the
 * client touched stays as typed, the rest takes the server value, what the server no longer asks
 * for goes away.
 */
export function reconcileDraft<T>(
  local: Readonly<Record<string, T>>,
  touched: ReadonlySet<string>,
  server: Readonly<Record<string, T>>,
): Record<string, T> {
  return Object.fromEntries(
    Object.entries(server).map(([key, value]) => [key, touched.has(key) && key in local ? local[key] : value]),
  );
}

/** `values` holds the text of each measure (the client may be typing), `actions` the action of each choice. */
export function buildDraft(
  measures: readonly MeasureState[],
  choices: readonly ElementChoiceState[],
  values: Record<string, string>,
  actions: Record<string, ElementAction>,
): Draft {
  const typed = measures.map((measure) => ({ name: measure.name, text: values[measure.name].trim() }));
  if (typed.some(({ text }) => text === '')) return { problem: 'empty' };
  const parsed = confirmationUpdateSchema.safeParse({
    measures: typed.map(({ name, text }) => ({ name, value: Number(text) })),
    element_choices: choices.map(({ element }) => ({ element, action: actions[element] })),
  });
  // The schema is the backend's: what it refuses is a value out of range or a repeated name.
  return parsed.success ? { update: parsed.data } : { problem: 'range' };
}

/** The body that saves one option of a package: that choice only. */
export const packageChoiceUpdate = ({ assembly_id, choice }: PackageChoiceState, option: string): ConfirmationUpdate =>
  confirmationUpdateSchema.parse({ package_choices: [{ assembly_id, choice, option }] });

/** A row of windows as its fields hold it (text: the client may be typing). */
export interface WindowText {
  kind: WindowKind;
  count: string;
  width: string;
  height: string;
  opening: WindowOpening | null;
}

export type WindowProblem = 'count' | 'sides' | 'number' | 'centimetres' | 'range';

export const WINDOW_HINT: Record<WindowProblem, string> = {
  count: `Indica quante sono: un numero da 1 a ${WINDOW_COUNT_MAX}.`,
  sides: 'Indica larghezza e altezza, oppure lascia vuote entrambe.',
  number: 'Scrivi un numero, per esempio 1,20.',
  centimetres: 'Le misure vanno in metri: scrivi 1,20 e non 120.',
  range: 'Ogni lato va da 0,20 a 6,00 metri.',
};

// From this a side can only be centimetres: the narrowest window there is, 20 cm.
const CENTIMETRES_FROM = 20;

/** A side in metres, with a comma or a point; `null`: left empty. */
function parseSide(text: string): { side: number | null } | { problem: WindowProblem } {
  const typed = text.trim().replace(',', '.');
  if (typed === '') return { side: null };
  if (!/^(\d+(\.\d*)?|\.\d+)$/.test(typed)) return { problem: 'number' };
  const side = Number(typed);
  if (side >= CENTIMETRES_FROM) return { problem: 'centimetres' };
  return side >= WINDOW_SIDE_MIN && side <= WINDOW_SIDE_MAX ? { side } : { problem: 'range' };
}

/** The row the client typed, or what is wrong with it. */
export function parseWindow(text: WindowText): { row: WindowRow } | { problem: WindowProblem } {
  const count = Number(text.count.trim());
  if (!/^\d+$/.test(text.count.trim()) || count < 1 || count > WINDOW_COUNT_MAX) return { problem: 'count' };
  const width = parseSide(text.width);
  if ('problem' in width) return width;
  const height = parseSide(text.height);
  if ('problem' in height) return height;
  if ((width.side === null) !== (height.side === null)) return { problem: 'sides' };
  return { row: { kind: text.kind, count, width_m: width.side, height_m: height.side, opening: text.opening } };
}

/** The body that saves the windows: every row of the section, and the rows the card was showing. */
export const windowsUpdate = (rows: readonly WindowRow[], shown: readonly WindowRow[]): ConfirmationUpdate =>
  confirmationUpdateSchema.parse({ windows: rows, windows_before: shown });
