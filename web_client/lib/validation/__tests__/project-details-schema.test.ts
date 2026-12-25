import { addressSchema, projectDetailsSchema, savedProjectDetailsSchema } from '../project-details-schema';

const validAddress = { street: 'Via Roma 1', city: 'Roma', zip: '00100' };

const validDetails = {
    id: 'proj-1',
    footage_sqm: 85,
    property_type: 'apartment' as const,
    address: validAddress,
    budget_cap: 40000,
    renovation_constraints: ['vincolo storico'],
};

describe('addressSchema', () => {
    it('accepts a complete address', () => {
        expect(addressSchema.safeParse(validAddress).success).toBe(true);
    });

    it.each([
        ['an empty street', { street: '' }],
        ['an empty city', { city: '' }],
        ['an empty zip', { zip: '' }],
        ['a zip over 20 chars', { zip: '0'.repeat(21) }],
    ])('rejects %s', (_label, override) => {
        expect(addressSchema.safeParse({ ...validAddress, ...override }).success).toBe(false);
    });
});

describe('projectDetailsSchema', () => {
    it('accepts complete details without optional notes', () => {
        expect(projectDetailsSchema.safeParse(validDetails).success).toBe(true);
    });

    it('accepts an empty constraints array', () => {
        expect(
            projectDetailsSchema.safeParse({ ...validDetails, renovation_constraints: [] }).success
        ).toBe(true);
    });

    it.each([
        ['the longest id', { id: 'p'.repeat(128) }],
        ['the highest budget', { budget_cap: 100_000_000 }],
        ['50 constraints of 200 chars', { renovation_constraints: Array(50).fill('v'.repeat(200)) }],
    ])('accepts %s', (_label, override) => {
        expect(projectDetailsSchema.safeParse({ ...validDetails, ...override }).success).toBe(true);
    });

    it.each([
        ['an id over 128 chars', { id: 'p'.repeat(129) }, 'Identificativo del progetto non valido'],
        ['a budget over the limit', { budget_cap: 100_000_001 }, 'Il budget può arrivare a 100 milioni di euro'],
        ['an infinite budget', { budget_cap: Infinity }, 'Inserisci il budget'],
        ['a budget that is not a number', { budget_cap: NaN }, 'Inserisci il budget'],
        ['51 constraints', { renovation_constraints: Array(51).fill('v') }, 'Puoi indicare al massimo 50 vincoli'],
        ['a constraint over 200 chars', { renovation_constraints: ['v'.repeat(201)] }, 'Ogni vincolo può avere al massimo 200 caratteri'],
    ])('rejects %s with an Italian message', (_label, override, message) => {
        const result = projectDetailsSchema.safeParse({ ...validDetails, ...override });
        expect(result.error?.issues.map((i) => i.message)).toEqual([message]);
    });

    it('still reads details saved over the limits', () => {
        const saved = { ...validDetails, budget_cap: 250_000_000, renovation_constraints: Array(60).fill('v'.repeat(500)) };
        expect(savedProjectDetailsSchema.safeParse(saved).success).toBe(true);
        expect(projectDetailsSchema.safeParse(saved).success).toBe(false);
    });

    it.each([null, undefined])('reads a house without a budget (%s), which the form still asks', (budget_cap) => {
        const saved = { ...validDetails, budget_cap };
        expect(savedProjectDetailsSchema.parse(saved).budget_cap).toBeUndefined();
        expect(projectDetailsSchema.safeParse(saved).success).toBe(false);
    });

    it.each([
        ['a zero footage', { footage_sqm: 0 }],
        ['a negative footage', { footage_sqm: -5 }],
        ['a footage over 100000', { footage_sqm: 100001 }],
        ['a non-numeric footage', { footage_sqm: '85' }],
        ['an unknown property type', { property_type: 'castle' }],
        ['a zero budget', { budget_cap: 0 }],
        ['notes over 1000 chars', { technical_notes: 'a'.repeat(1001) }],
        ['a missing address field', { address: { street: 'Via Roma 1', city: 'Roma' } }],
    ])('rejects %s', (_label, override) => {
        expect(projectDetailsSchema.safeParse({ ...validDetails, ...override }).success).toBe(false);
    });

    it('surfaces the Italian message for a missing footage', () => {
        const { footage_sqm, ...rest } = validDetails;
        void footage_sqm;
        const result = projectDetailsSchema.safeParse(rest);
        expect(result.success).toBe(false);
        if (!result.success) {
            const messages = result.error.issues.map((i) => i.message);
            expect(messages).toContain('Inserisci la metratura');
        }
    });
});
