import { clientQuoteSchema, quoteHistorySchema } from '@/types/quote';

// What GET /quote/{id} serves the owner: each line in words with its total.
const RESPONSE = {
    project_id: 'chat-1',
    user_id: 'u1',
    status: 'approved',
    items: [{ sku: '', description: 'Posa del pavimento', unit: '', qty: 0, unit_price: 0, total: 180 }],
};

describe('the client view of a quote', () => {
    it('carries what is not included', () => {
        expect(clientQuoteSchema.parse({ ...RESPONSE, not_included: ['Scaldabagno'] }).not_included).toEqual(['Scaldabagno']);
    });

    it('still reads a backend that does not send it yet', () => {
        expect(clientQuoteSchema.parse(RESPONSE).not_included).toEqual([]);
        expect(quoteHistorySchema.parse({ in_progress: { state: 'draft' }, sent: [] }).in_progress?.not_included).toEqual([]);
    });
});
