import assert from 'node:assert/strict';
import { test } from 'node:test';
import { buildReport, collectTsTypes, formatReport, hasDrift, normalizeSchemaName } from './contract-diff-lib.mjs';

const spec = (schemas) => ({ openapi: '3.1.0', paths: {}, components: { schemas } });
const obj = (properties, required = Object.keys(properties)) => ({ type: 'object', properties, required });
const str = { type: 'string' };
const ts = (path, text) => ({ path, text });

test('schema names lose pydantic and module qualifiers', () => {
    assert.equal(normalizeSchemaName('ProjectDetails-Input'), 'ProjectDetails');
    assert.equal(normalizeSchemaName('ProjectDetails-Output'), 'ProjectDetails');
    assert.equal(normalizeSchemaName('src__schemas__company_info__Address'), 'Address');
    assert.equal(normalizeSchemaName('QuoteItem'), 'QuoteItem');
});

test('interfaces: a field missing in TS and one only in TS are reported, bases are followed', () => {
    const types = collectTsTypes([
        ts(
            'types/media.ts',
            `interface Base { id: string }
             export interface Image extends Base { url: string; legacy?: string }`
        ),
    ]);
    const report = buildReport(spec({ Image: obj({ id: str, url: str, mime_type: str }) }), types);
    const [m] = report.matched;
    assert.deepEqual(m.diff.missingInTs, ['mime_type']);
    assert.deepEqual(m.diff.onlyInTs, ['legacy']);
});

test('non-exported types are never matched by name', () => {
    const types = collectTsTypes([ts('types/a.ts', 'interface Hidden { a: string }')]);
    const report = buildReport(spec({ Hidden: obj({ a: str }) }), types);
    assert.equal(report.matched.length, 0);
    assert.deepEqual(report.unmatched, ['Hidden']);
});

test('zod: z.infer, shorthand consts and .extend are read', () => {
    const types = collectTsTypes([
        ts(
            'types/company.ts',
            `import { z } from 'zod';
             const title = z.string().max(80);
             const baseSchema = z.object({ title, subtitle: title });
             export const aboutSchema = baseSchema.extend({ intro: z.string() }).strict();
             export type About = z.infer<typeof aboutSchema>;`
        ),
    ]);
    const report = buildReport(spec({ About: obj({ title: str, subtitle: str, intro: str }) }), types);
    assert.equal(hasDrift(report.matched[0].diff), false);
});

test('enum values that differ are reported, through a referenced z.enum', () => {
    const types = collectTsTypes([
        ts(
            'types/quote.ts',
            `import { z } from 'zod';
             export const statusSchema = z.enum(['draft', 'sent']);
             export const quoteSchema = z.object({ status: statusSchema.default('draft') });
             export type Quote = z.infer<typeof quoteSchema>;`
        ),
    ]);
    const schemas = {
        QuoteStatus: { type: 'string', enum: ['draft', 'sent', 'approved'] },
        Quote: obj({ status: { $ref: '#/components/schemas/QuoteStatus' } }),
    };
    const [m] = buildReport(spec(schemas), types).matched;
    assert.deepEqual(m.diff.enums, [{ field: 'status', onlyBackend: ['approved'], onlyFrontend: [] }]);
});

test('a schema imported from another module is resolved', () => {
    const types = collectTsTypes(
        [ts('types/projects.ts', `import { addressSchema } from '../lib/v';\nexport type Address = z.infer<typeof addressSchema>;`)],
        [ts('lib/v.ts', `export const addressSchema = z.object({ street: z.string(), zip: z.string() });`)]
    );
    const [m] = buildReport(spec({ Address: obj({ street: str, zip: str }) }), types).matched;
    assert.equal(m.file, 'types/projects.ts');
    assert.equal(hasDrift(m.diff), false);
});

test('aliases map different names; unmatched schemas get a rename hint', () => {
    const types = collectTsTypes([
        ts('types/room.ts', 'export interface Room { id: string; name: string }'),
    ]);
    const s = spec({ RoomSchema: obj({ id: str, name: str }) });
    assert.equal(buildReport(s, types, { aliases: { RoomSchema: 'Room' } }).matched.length, 1);
    const hinted = buildReport(s, types);
    assert.deepEqual(hinted.renames.map((r) => [r.schema, r.tsName, r.score]), [['RoomSchema', 'Room', 1]]);
    assert.match(formatReport(hinted), /RoomSchema ~ Room/);
});

test('strict: optionality and nullability, but a zod default is not a mismatch', () => {
    const types = collectTsTypes([
        ts(
            'types/x.ts',
            `export const xSchema = z.object({
               a: z.string().optional(),
               b: z.string(),
               c: z.array(z.string()).default([]),
               d: z.string(),
             });
             export type X = z.infer<typeof xSchema>;`
        ),
    ]);
    const schemas = {
        X: obj(
            { a: str, b: str, c: { type: 'array' }, d: { anyOf: [str, { type: 'null' }] } },
            ['a', 'd']
        ),
    };
    const plain = buildReport(spec(schemas), types).matched[0].diff;
    assert.deepEqual(plain.optionality, []);
    const strict = buildReport(spec(schemas), types, { strict: true }).matched[0].diff;
    assert.deepEqual(
        strict.optionality.map((o) => `${o.field}: ${o.issue}`),
        [
            'a: required in backend, optional in TS',
            'b: optional in backend, required in TS',
            'd: nullable in backend, TS type has no null',
        ]
    );
});
