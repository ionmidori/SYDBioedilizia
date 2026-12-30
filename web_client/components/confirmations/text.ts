import type {
  MeasureSource,
  PackageChoiceState,
  WindowKind,
  WindowOpening,
  WindowSource,
  WindowState,
} from '@/types/confirmation';

/** The backend labels start in lower case ("pavimento della stanza (m²)", "lascia in posa"). */
/** A measure as the client reads it ("1.250,5"). */
export const formatNumber = (value: number) => value.toLocaleString('it-IT');

/** Shown where a measure has no value yet. */
export const NO_VALUE_LABEL = 'da indicare';

export const capitalize = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/** A backend measure label ends with its unit in brackets ("pavimento della stanza (m²)"): split it off. */
export function splitUnit(label: string): { name: string; unit: string | null } {
  const match = /^(.*\S)\s*\(([^()]+)\)$/.exec(label);
  return match ? { name: match[1], unit: match[2] } : { name: label, unit: null };
}

/** The name of a measure as the client reads it: capitalized, without the unit. */
export const measureName = (label: string) => capitalize(splitUnit(label).name);

/** A value with its unit ("6 m²"), or bare when it has none. */
export const formatMeasure = (value: number, unit: string | null) =>
  unit ? `${formatNumber(value)} ${unit}` : formatNumber(value);

/** A count with its word ("1 voce", "10 voci"). */
export const countLabel = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** Where a value comes from, as the client reads it (`null` source: nobody gave it yet). */
export const SOURCE_LABEL: Record<MeasureSource, string> = {
  declared: 'indicata da te',
  photo: 'dalle tue foto',
  estimated: 'stimata da SYD',
  brief: 'dalla tua descrizione',
  confirmed: 'confermata',
  calculated: 'calcolata dalle misure della stanza',
};

/** Where the option of a package comes from, while the client has not confirmed it. */
export function packageChoiceNote(
  { confirmed, defaulted, from_photo }: Pick<PackageChoiceState, 'confirmed' | 'defaulted' | 'from_photo'>,
) {
  if (defaulted) return 'scelta predefinita';
  if (confirmed) return undefined;
  return from_photo ? SOURCE_LABEL.photo : SOURCE_LABEL.brief;
}

/** A side as the client reads it ("1,20"). */
export const formatSide = (metres: number) =>
  metres.toLocaleString('it-IT', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export const WINDOW_KIND_LABEL: Record<WindowKind, string> = { finestra: 'Finestra', porta_finestra: 'Porta-finestra' };
export const WINDOW_OPENING_LABEL: Record<WindowOpening, string> = { battente: 'a battente', scorrevole: 'scorrevole' };
// Nothing to say: a size the client saved on the card, and the reserve ("misura standard" is its value).
const WINDOW_SOURCE_LABEL: Record<WindowSource, string | null> = {
  declared: 'indicata da te',
  photo: 'stima dalla foto',
  confirmed: null,
  reserve: null,
};

/** A row of windows as the summary shows it: how many of what, their size, the opening and where the size comes from. */
export function windowRowText({ kind, count, width_m, height_m, opening, source }: WindowState) {
  const [one, many] = kind === 'finestra' ? ['finestra', 'finestre'] : ['porta-finestra', 'porte-finestre'];
  const openingText = opening === null ? 'apertura da indicare' : WINDOW_OPENING_LABEL[opening];
  return {
    label: countLabel(count, one, many),
    value: width_m === null || height_m === null ? 'misura standard' : `${formatSide(width_m)} × ${formatSide(height_m)} m`,
    note: [openingText, WINDOW_SOURCE_LABEL[source]].filter(Boolean).join(' · '),
  };
}
