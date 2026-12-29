import {
  type MeasureSource,
  type MeasureState,
  type PackageChoiceState,
  type SectionState,
  WINDOWS_MAX,
} from '@/types/confirmation';

/** Values nobody gave: a photo reading, SYD's estimate. The client confirms them on the card. */
const SOURCES_TO_CONFIRM: ReadonlySet<MeasureSource> = new Set(['photo', 'estimated']);

/**
 * Same rule as the backend's `measure_needs_answer` (spec_confirmation.py): the card asks a measure
 * only when it is missing, in conflict, has a new value from the chat, or comes from a photo or
 * SYD's estimate. What the client said, the room brief and the code's calculation are accepted
 * (decision U3, 27 Nov): a summary row with "Modifica". The element and package choices are always
 * a summary.
 */
export const measurePending = (measure: MeasureState) =>
  measure.value === null ||
  measure.candidates.length > 0 ||
  measure.proposed !== null ||
  (measure.source !== null && SOURCES_TO_CONFIRM.has(measure.source));

/** Identifies one voice (a measure, an element or package choice, a row of windows) inside a section. */
export const measureVoice = (name: string) => `measure:${name}`;
export const choiceVoice = (element: string) => `choice:${element}`;
export const windowVoice = (index: number) => `window:${index}`;
export const packageChoiceVoice = ({ assembly_id, choice }: Pick<PackageChoiceState, 'assembly_id' | 'choice'>) =>
  `package:${assembly_id}:${choice}`;
/** The row the client is adding. */
export const NEW_WINDOW_VOICE = windowVoice(-1);

/**
 * What the row of a window voice holds; `''` for any other voice. A row is known by its place:
 * an editor whose place holds something else since it was opened would change, or take out,
 * another row than the one the client chose.
 */
export const voiceContent = (section: SectionState, voice: string): string =>
  JSON.stringify(section.windows.find((_, index) => windowVoice(index) === voice)) ?? '';

/** A row can be added to the windows the section has, up to what a section keeps. */
export const canAddWindow = (section: SectionState) =>
  section.windows.length > 0 && section.windows.length < WINDOWS_MAX;

/** What is being saved: a section, through one summary voice or (`null`) its group "Conferma". */
export interface SaveOrigin {
  section: string;
  voice: string | null;
}

/** The voice exists in the section and is a summary row: the only kind the client can open to change. */
export function voiceConfirmed(section: SectionState, voice: string): boolean {
  const measure = section.measures.find((m) => measureVoice(m.name) === voice);
  if (measure) return !measurePending(measure);
  if (voice === NEW_WINDOW_VOICE) return canAddWindow(section);
  if (section.windows.some((_, index) => windowVoice(index) === voice)) return true;
  if (section.package_choices.some((c) => packageChoiceVoice(c) === voice)) return true;
  return section.element_choices.some((c) => choiceVoice(c.element) === voice);
}
