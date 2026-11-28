import type { MeasureSource } from '@/types/confirmation';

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

const UNIT_WORDS: Record<string, string> = { mq: 'm²', ml: 'm', cad: 'pz' };

/** Price-book units as a homeowner reads them ("mq" → "m²"); the others as they are. */
export const displayUnit = (unit: string) => UNIT_WORDS[unit] ?? unit;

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
