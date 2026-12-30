/**
 * Confirmation card — Golden Sync with backend_python/src/schemas/confirmation.py
 * (Phase 140, step 3).
 *
 * The client confirms, per quote section, the measures the lines are computed
 * from and what to do with each existing element. No amount ever: the card
 * shows the precision of the price range only.
 */
import { z } from 'zod';

// MeasureValue in schemas/intervention_spec.py.
export const MEASURE_MAX = 10_000;
const measureValueSchema = z.number().min(0).max(MEASURE_MAX);
// _MAX_CHOICES in schemas/confirmation.py (the measures are checked by name there).
const MAX_CHOICES = 32;
// WindowSide, WindowCount and WINDOWS_MAX in schemas/windows.py.
export const WINDOW_SIDE_MIN = 0.2;
export const WINDOW_SIDE_MAX = 6;
export const WINDOW_COUNT_MAX = 50;
export const WINDOWS_MAX = 10;

export const measureSourceSchema = z.enum(['declared', 'photo', 'estimated', 'brief', 'confirmed', 'calculated']);
export type MeasureSource = z.infer<typeof measureSourceSchema>;

// ElementAction in schemas/assembly_library.py.
export const elementActionSchema = z.enum(['replace', 'reuse', 'keep']);
export type ElementAction = z.infer<typeof elementActionSchema>;

// ── What the card shows ──────────────────────────────────────────────────────

/** A measure of a section; `value` null: nobody gave it yet. */
export const measureStateSchema = z.object({
  name: z.string(),
  label: z.string(),
  value: z.number().nullable(),
  source: measureSourceSchema.nullable(),
  // A new value from the model after the client confirmed this one.
  proposed: z.number().nullable().default(null),
  // The different values the model gave (quick picks).
  candidates: z.array(z.number()).default([]),
});
export type MeasureState = z.infer<typeof measureStateSchema>;

/** One action the client can choose, in the words the team reads in its checks. */
export const elementOptionSchema = z.object({
  action: elementActionSchema,
  label: z.string(),
});
export type ElementOption = z.infer<typeof elementOptionSchema>;

/** What happens to an existing element; `options` are the actions the library allows. */
export const elementChoiceStateSchema = z.object({
  element: z.string(),
  label: z.string(),
  action: elementActionSchema,
  confirmed: z.boolean(),
  options: z.array(elementOptionSchema),
});
export type ElementChoiceState = z.infer<typeof elementChoiceStateSchema>;

// WindowKind, WindowOpening and WindowSource in schemas/windows.py.
export const windowKindSchema = z.enum(['finestra', 'porta_finestra']);
export type WindowKind = z.infer<typeof windowKindSchema>;
export const windowOpeningSchema = z.enum(['battente', 'scorrevole']);
export type WindowOpening = z.infer<typeof windowOpeningSchema>;
export const windowSourceSchema = z.enum(['confirmed', 'declared', 'photo', 'reserve']);
export type WindowSource = z.infer<typeof windowSourceSchema>;

/** A group of equal windows; a null side or opening: not said. */
export const windowStateSchema = z.object({
  kind: windowKindSchema,
  count: z.number().int(),
  width_m: z.number().nullable(),
  height_m: z.number().nullable(),
  opening: windowOpeningSchema.nullable(),
  source: windowSourceSchema,
});
export type WindowState = z.infer<typeof windowStateSchema>;

export const packageOptionSchema = z.object({
  option: z.string(),
  label: z.string(),
});
export type PackageOption = z.infer<typeof packageOptionSchema>;

/** An option of a chosen package that changes the price; `options` come from the library. */
export const packageChoiceStateSchema = z.object({
  assembly_id: z.string(),
  choice: z.string(),
  label: z.string(),
  option: z.string(),
  confirmed: z.boolean(),
  // Nobody said it: the package's own default is shown.
  defaulted: z.boolean().default(false),
  // Read from the photo, the client has not said it.
  from_photo: z.boolean().default(false),
  options: z.array(packageOptionSchema),
});
export type PackageChoiceState = z.infer<typeof packageChoiceStateSchema>;

/** One quote unit: a room, "generale", or "chat" (a project without rooms, `label` null). */
export const sectionStateSchema = z.object({
  section_key: z.string(),
  label: z.string().nullable(),
  // Something the client has not confirmed yet (a measure, a proposal, an element).
  pending: z.boolean(),
  measures: z.array(measureStateSchema),
  element_choices: z.array(elementChoiceStateSchema),
  package_choices: z.array(packageChoiceStateSchema).default([]),
  windows: z.array(windowStateSchema).default([]),
});
export type SectionState = z.infer<typeof sectionStateSchema>;

export const confirmationStateSchema = z.object({
  sections: z.array(sectionStateSchema),
  // The client can still change the quote: none yet, or a draft.
  editable: z.boolean(),
  // Precision of the draft's price range (0-100); null without a draft or a range.
  precision: z.number().int().min(0).max(100).nullable(),
  // A change asked in the chat while the admin has the quote waits for the card's
  // button (POST /api/quote/{id}/proposal/submit).
  proposal_pending: z.boolean().default(false),
  // The questions about the photo waiting for an answer: the chat holds the card back
  // until they are answered (hooks/use-card-hold.ts).
  photo_questions: z.array(z.string()).default([]),
  // Which windows are counted as standard ones, shown above "Invia richiesta"; '' for none.
  window_notice: z.string().default(''),
});
export type ConfirmationState = z.infer<typeof confirmationStateSchema>;

export const confirmationResultSchema = z.object({
  // The draft was recomputed from the confirmed values (no model call).
  recalculated: z.boolean(),
  // Sections still missing a measure: the draft waits for them.
  blocked_sections: z.array(z.string()),
  state: confirmationStateSchema,
});
export type ConfirmationResult = z.infer<typeof confirmationResultSchema>;

// ── What the client confirms (PUT body) ──────────────────────────────────────

export const measureConfirmationSchema = z.strictObject({
  name: z.string().min(1),
  value: measureValueSchema,
});

export const choiceConfirmationSchema = z.strictObject({
  element: z.string().min(1).max(64),
  action: elementActionSchema,
});

export const packageChoiceConfirmationSchema = z.strictObject({
  assembly_id: z.string().min(1).max(64),
  choice: z.string().min(1).max(64),
  option: z.string().min(1).max(64),
});
export type PackageChoiceConfirmation = z.infer<typeof packageChoiceConfirmationSchema>;

const windowSideSchema = z.number().min(WINDOW_SIDE_MIN).max(WINDOW_SIDE_MAX);

/** A row as the client saves it: no source, the backend settles it. */
export const windowRowSchema = z
  .strictObject({
    kind: windowKindSchema,
    count: z.number().int().min(1).max(WINDOW_COUNT_MAX),
    width_m: windowSideSchema.nullable(),
    height_m: windowSideSchema.nullable(),
    opening: windowOpeningSchema.nullable(),
  })
  .refine((row) => (row.width_m === null) === (row.height_m === null), 'a window has both sides or neither');
export type WindowRow = z.infer<typeof windowRowSchema>;

const unique = (values: string[]) => new Set(values).size === values.length;

/** At least one measure, element, package choice or the windows, each once (the backend checks the names). */
export const confirmationUpdateSchema = z
  .strictObject({
    measures: z.array(measureConfirmationSchema).default([]),
    element_choices: z.array(choiceConfirmationSchema).max(MAX_CHOICES).default([]),
    // No default: a backend that does not know the key refuses a body that has it.
    package_choices: z.array(packageChoiceConfirmationSchema).max(MAX_CHOICES).optional(),
    // Every row of the section. No default: a body that does not touch them has no key.
    windows: z.array(windowRowSchema).min(1).max(WINDOWS_MAX).optional(),
    // The rows the card was showing: the backend refuses (WINDOWS_CHANGED) to replace rows saved since.
    windows_before: z.array(windowRowSchema).min(1).max(WINDOWS_MAX).optional(),
  })
  .refine(
    (u) => u.measures.length + u.element_choices.length + (u.package_choices ?? []).length > 0 || u.windows !== undefined,
    'nothing to confirm',
  )
  .refine((u) => u.windows_before === undefined || u.windows !== undefined, 'the rows shown without the new ones')
  .refine(
    (u) =>
      unique(u.measures.map((m) => m.name)) &&
      unique(u.element_choices.map((c) => c.element)) &&
      unique((u.package_choices ?? []).map((c) => `${c.assembly_id}:${c.choice}`)),
    'a measure, an element or a choice confirmed twice',
  );
export type ConfirmationUpdate = z.infer<typeof confirmationUpdateSchema>;
