import { countLabel, formatMeasure, measureName, packageChoiceNote, splitUnit } from '../text';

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

describe('where a package choice comes from', () => {
  it.each([
    [{ confirmed: false, defaulted: true, from_photo: false }, 'scelta predefinita'],
    [{ confirmed: false, defaulted: false, from_photo: false }, 'dalla tua descrizione'],
    [{ confirmed: false, defaulted: false, from_photo: true }, 'dalle tue foto'],
    [{ confirmed: true, defaulted: false, from_photo: false }, undefined],
  ])('%o reads %s', (from, note) => {
    expect(packageChoiceNote(from)).toBe(note);
  });
});
