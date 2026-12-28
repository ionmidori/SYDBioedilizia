import { quoteRequestSchema } from '../quote';

describe('quote request: floor and lift (Golden Sync with schemas/quote.py)', () => {
  it('keeps the ground floor and a building without a lift', () => {
    expect(quoteRequestSchema.parse({ floor_number: 0, has_elevator: false })).toMatchObject({
      floor_number: 0,
      has_elevator: false,
    });
  });

  it('reads a request that says neither', () => {
    const request = quoteRequestSchema.parse({});
    expect(request.floor_number).toBeUndefined();
    expect(request.has_elevator).toBeUndefined();
  });

  it.each([-3, 61, 1.5])('rejects floor %s', (floor_number) => {
    expect(quoteRequestSchema.safeParse({ floor_number }).success).toBe(false);
  });
});
