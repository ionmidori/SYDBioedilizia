import { countLabel, displayUnit, formatMeasure, measureName, splitUnit } from '../text';

describe('measure text', () => {
  it('splits the unit off a backend label', () => {
    expect(splitUnit('pavimento della stanza (m²)')).toEqual({ name: 'pavimento della stanza', unit: 'm²' });
    expect(splitUnit('perimetro della stanza (m)')).toEqual({ name: 'perimetro della stanza', unit: 'm' });
  });

  it('leaves a label without a unit as it is', () => {
    expect(splitUnit('numero di finestre da sostituire')).toEqual({ name: 'numero di finestre da sostituire', unit: null });
    expect(splitUnit('Superficie pavimento')).toEqual({ name: 'Superficie pavimento', unit: null });
  });

  it('names a measure without its unit, capitalized', () => {
    expect(measureName('pavimento della stanza (m²)')).toBe('Pavimento della stanza');
  });

  it('writes price-book units as a homeowner reads them', () => {
    expect(displayUnit('mq')).toBe('m²');
    expect(displayUnit('ml')).toBe('m');
    expect(displayUnit('cad')).toBe('pz');
    expect(displayUnit('kg')).toBe('kg');
  });

  it('formats a value with its unit, or bare', () => {
    expect(formatMeasure(6, 'm²')).toBe('6 m²');
    expect(formatMeasure(2.7, null)).toBe('2,7');
  });

  it('counts with the word', () => {
    expect(countLabel(1, 'voce', 'voci')).toBe('1 voce');
    expect(countLabel(10, 'voce', 'voci')).toBe('10 voci');
    expect(countLabel(0, 'lavoro', 'lavori')).toBe('0 lavori');
  });
});
