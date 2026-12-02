// Golden Sync report: compares the FastAPI OpenAPI schemas with the hand-written
// TypeScript types in web_client/types. Pure functions only (no I/O), so the
// CLI (contract-diff.mjs) and the tests share them. Report-only: nothing here
// generates or rewrites a type.
import ts from 'typescript';

// Schemas FastAPI adds on its own, or multipart bodies with no TS mirror.
const IGNORED_SCHEMA = /^(HTTPValidationError|ValidationError|Body_.*)$/;

/** "ProjectDetails-Input" -> "ProjectDetails"; "src__schemas__company_info__Address" -> "Address". */
export function normalizeSchemaName(name) {
    const base = name.replace(/-(Input|Output)$/, '');
    const cut = base.lastIndexOf('__');
    return cut >= 0 ? base.slice(cut + 2) : base;
}

function propName(nameNode) {
    if (ts.isIdentifier(nameNode) || ts.isStringLiteral(nameNode) || ts.isNumericLiteral(nameNode)) {
        return nameNode.text;
    }
    return null;
}

/** String-literal values of a union like `'a' | 'b' | null`, or null if it is not one. */
function literalValues(typeNode) {
    const parts = ts.isUnionTypeNode(typeNode) ? typeNode.types : [typeNode];
    const values = [];
    for (const part of parts) {
        if (ts.isLiteralTypeNode(part)) {
            if (ts.isStringLiteral(part.literal)) values.push(part.literal.text);
            else if (part.literal.kind === ts.SyntaxKind.NullKeyword) continue;
            else return null;
        } else if (part.kind === ts.SyntaxKind.UndefinedKeyword) {
            continue;
        } else {
            return null;
        }
    }
    return values.length ? values : null;
}

function refName(typeNode) {
    // `Foo`, `Foo | null`, `Foo | undefined` -> "Foo"
    const parts = ts.isUnionTypeNode(typeNode) ? typeNode.types : [typeNode];
    const refs = parts.filter((p) => ts.isTypeReferenceNode(p));
    const rest = parts.filter(
        (p) =>
            !ts.isTypeReferenceNode(p) &&
            p.kind !== ts.SyntaxKind.UndefinedKeyword &&
            !(ts.isLiteralTypeNode(p) && p.literal.kind === ts.SyntaxKind.NullKeyword)
    );
    if (refs.length === 1 && rest.length === 0 && ts.isIdentifier(refs[0].typeName)) {
        return refs[0].typeName.text;
    }
    return null;
}

function membersToProps(members, sf) {
    const props = new Map();
    for (const m of members) {
        if (!ts.isPropertySignature(m) || !m.type) continue;
        const name = propName(m.name);
        if (name === null) continue;
        props.set(name, {
            optional: Boolean(m.questionToken),
            typeText: m.type.getText(sf),
            literals: literalValues(m.type),
            ref: refName(m.type),
        });
    }
    return props;
}

function isExported(node) {
    return (ts.getCombinedModifierFlags(node) & ts.ModifierFlags.Export) !== 0;
}

/**
 * Exported interfaces and object-like type aliases of the given files.
 * @param {{path: string, text: string}[]} files
 * @returns {{types: Map<string, {file: string, props: Map, bases: string[]}[]>, literalAliases: Map<string, string[]>}}
 */
export function collectTsTypes(files, schemaSources = []) {
    const types = new Map();
    const literalAliases = new Map();
    const add = (name, entry) => {
        if (!types.has(name)) types.set(name, []);
        types.get(name).push(entry);
    };
    const parse = ({ path, text }) => ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
    // Zod schemas imported from other modules (e.g. lib/validation): used only
    // when the file that infers the type does not define the schema itself.
    const imported = { objects: new Map(), enums: new Map() };
    for (const src of schemaSources) {
        const z = collectZodSchemas(parse(src));
        for (const [k, v] of z.objects) if (!imported.objects.has(k)) imported.objects.set(k, v);
        for (const [k, v] of z.enums) if (!imported.enums.has(k)) imported.enums.set(k, v);
    }
    for (const file of files) {
        const { path } = file;
        const sf = parse(file);
        const own = collectZodSchemas(sf);
        const zod = {
            objects: new Map([...imported.objects, ...own.objects]),
            enums: new Map([...imported.enums, ...own.enums]),
        };
        for (const [name, values] of own.enums) literalAliases.set(name, values);
        for (const stmt of sf.statements) {
            const exported = isExported(stmt);
            if (ts.isInterfaceDeclaration(stmt)) {
                const bases = [];
                for (const clause of stmt.heritageClauses ?? []) {
                    for (const t of clause.types) {
                        if (ts.isIdentifier(t.expression)) bases.push(t.expression.text);
                    }
                }
                add(stmt.name.text, { file: path, exported, props: membersToProps(stmt.members, sf), bases });
            } else if (ts.isTypeAliasDeclaration(stmt)) {
                const t = stmt.type;
                const literals = literalValues(t);
                const inferred = zodInferTarget(t);
                if (literals) {
                    literalAliases.set(stmt.name.text, literals);
                } else if (inferred) {
                    // `type X = z.infer<typeof xSchema>`
                    const schemaName = inferred.schema;
                    if (zod.enums.has(schemaName)) literalAliases.set(stmt.name.text, zod.enums.get(schemaName));
                    const obj = zod.objects.get(schemaName);
                    if (obj) {
                        const props = inferred.mode === 'input' ? inputView(obj.props) : obj.props;
                        add(stmt.name.text, { file: path, exported, props, bases: obj.bases });
                    }
                } else if (ts.isTypeLiteralNode(t)) {
                    add(stmt.name.text, { file: path, exported, props: membersToProps(t.members, sf), bases: [] });
                } else if (ts.isIntersectionTypeNode(t)) {
                    const props = new Map();
                    const bases = [];
                    for (const part of t.types) {
                        if (ts.isTypeLiteralNode(part)) {
                            for (const [k, v] of membersToProps(part.members, sf)) props.set(k, v);
                        } else if (ts.isTypeReferenceNode(part) && ts.isIdentifier(part.typeName)) {
                            bases.push(part.typeName.text);
                        }
                    }
                    add(stmt.name.text, { file: path, exported, props, bases });
                }
            }
        }
    }
    return { types, literalAliases };
}

// ─── zod ────────────────────────────────────────────────────────────────────
// Most types in web_client/types are `z.infer<typeof fooSchema>`. We read the
// zod call chains syntactically: z.object / z.strictObject, .extend, .partial,
// and per field .optional / .nullable / .nullish / .default, z.enum, z.literal.

/** `z.infer<typeof x>` / `z.output<...>` / `z.input<...>` -> {schema: "x", mode}. */
function zodInferTarget(typeNode) {
    if (!ts.isTypeReferenceNode(typeNode) || !ts.isQualifiedName(typeNode.typeName)) return null;
    const { left, right } = typeNode.typeName;
    if (!ts.isIdentifier(left) || left.text !== 'z') return null;
    const mode = { infer: 'output', output: 'output', input: 'input' }[right.text];
    const arg = typeNode.typeArguments?.[0];
    if (!mode || !arg || !ts.isTypeQueryNode(arg) || !ts.isIdentifier(arg.exprName)) return null;
    return { schema: arg.exprName.text, mode };
}

/** In z.input, a field with .default() may be omitted. */
function inputView(props) {
    const out = new Map();
    for (const [k, v] of props) out.set(k, v.hasDefault ? { ...v, optional: true } : v);
    return out;
}

/** Unwrap `expr.method(args)` -> {method, target, args}. */
function asMethodCall(expr) {
    if (ts.isCallExpression(expr) && ts.isPropertyAccessExpression(expr.expression)) {
        return { method: expr.expression.name.text, target: expr.expression.expression, args: expr.arguments };
    }
    return null;
}

const isZ = (node) => ts.isIdentifier(node) && node.text === 'z';

function zodEnumValues(expr) {
    const call = asMethodCall(expr);
    if (call && isZ(call.target) && call.method === 'enum' && call.args[0] && ts.isArrayLiteralExpression(call.args[0])) {
        const values = call.args[0].elements.filter(ts.isStringLiteralLike).map((e) => e.text);
        return values.length === call.args[0].elements.length ? values : null;
    }
    if (call && isZ(call.target) && call.method === 'literal' && call.args[0] && ts.isStringLiteralLike(call.args[0])) {
        return [call.args[0].text];
    }
    return null;
}

/** One zod field expression -> prop info. `consts` lets `title` resolve to `const title = z.string().max(80)`. */
function zodField(expr, sf, consts, seen = new Set()) {
    let optional = false;
    let nullable = false;
    let hasDefault = false;
    let node = expr;
    for (;;) {
        const call = asMethodCall(node);
        if (call && !isZ(call.target)) {
            if (call.method === 'optional') optional = true;
            else if (call.method === 'nullable') nullable = true;
            else if (call.method === 'nullish') optional = nullable = true;
            else if (call.method === 'default' || call.method === 'catch') hasDefault = true;
            node = call.target;
            continue;
        }
        // A local const holding a field schema (not an object/enum schema): follow it.
        if (ts.isIdentifier(node) && consts?.has(node.text) && !seen.has(node.text)) {
            const init = consts.get(node.text);
            if (asMethodCall(init) && !zodEnumValues(init)) {
                seen.add(node.text);
                node = init;
                continue;
            }
        }
        break;
    }
    let literals = zodEnumValues(node);
    let ref = ts.isIdentifier(node) ? node.text : null;
    const call = asMethodCall(node);
    if (!literals && call && isZ(call.target) && call.method === 'union' && call.args[0] && ts.isArrayLiteralExpression(call.args[0])) {
        const parts = call.args[0].elements.map(zodEnumValues);
        if (parts.every(Boolean)) literals = parts.flat();
    }
    const base = node.getText(sf);
    return {
        // z.infer: a field with .default() is always present.
        optional: optional && !hasDefault,
        hasDefault,
        typeText: nullable ? `${base} | null` : base,
        literals,
        ref,
    };
}

function objectLiteralProps(obj, sf, consts) {
    const props = new Map();
    for (const p of obj.properties) {
        if (ts.isPropertyAssignment(p)) {
            const name = propName(p.name);
            if (name !== null) props.set(name, zodField(p.initializer, sf, consts));
        } else if (ts.isShorthandPropertyAssignment(p)) {
            // `{ title, ... }` where `const title = z.string()...`
            props.set(p.name.text, zodField(p.name, sf, consts));
        }
    }
    return props;
}

/** A schema expression -> {props, bases} when it is an object schema. */
function zodObject(expr, sf, known, consts) {
    const call = asMethodCall(expr);
    if (ts.isIdentifier(expr)) {
        return known.get(expr.text) ? { props: new Map(), bases: [`@zod:${expr.text}`] } : null;
    }
    if (!call) return null;
    if (isZ(call.target)) {
        if ((call.method === 'object' || call.method === 'strictObject') && call.args[0] && ts.isObjectLiteralExpression(call.args[0])) {
            return { props: objectLiteralProps(call.args[0], sf, consts), bases: [] };
        }
        return null;
    }
    const inner = zodObject(call.target, sf, known, consts);
    if (!inner) return null;
    if (call.method === 'extend' && call.args[0] && ts.isObjectLiteralExpression(call.args[0])) {
        for (const [k, v] of objectLiteralProps(call.args[0], sf, consts)) inner.props.set(k, v);
    } else if (call.method === 'partial') {
        inner.partial = true;
    }
    // .strict(), .refine(), .superRefine(), .passthrough(), .describe(): same shape.
    return inner;
}

function collectZodSchemas(sf) {
    const objects = new Map();
    const enums = new Map();
    const consts = new Map();
    for (const stmt of sf.statements) {
        if (!ts.isVariableStatement(stmt)) continue;
        for (const decl of stmt.declarationList.declarations) {
            if (ts.isIdentifier(decl.name) && decl.initializer) consts.set(decl.name.text, decl.initializer);
        }
    }
    for (const stmt of sf.statements) {
        if (!ts.isVariableStatement(stmt)) continue;
        for (const decl of stmt.declarationList.declarations) {
            if (!ts.isIdentifier(decl.name) || !decl.initializer) continue;
            const name = decl.name.text;
            const values = zodEnumValues(decl.initializer);
            if (values) {
                enums.set(name, values);
                continue;
            }
            const obj = zodObject(decl.initializer, sf, objects, consts);
            if (obj) objects.set(name, obj);
        }
    }
    // Resolve `base.extend({...})` and `.partial()` into flat props (same file only).
    const resolve = (obj, seen = new Set()) => {
        const props = new Map();
        for (const b of obj.bases) {
            const baseName = b.slice('@zod:'.length);
            const base = objects.get(baseName);
            if (base && !seen.has(baseName)) {
                seen.add(baseName);
                for (const [k, v] of resolve(base, seen)) props.set(k, v);
            }
        }
        for (const [k, v] of obj.props) props.set(k, v);
        if (obj.partial) for (const [k, v] of props) props.set(k, { ...v, optional: true });
        return props;
    };
    const flat = new Map();
    for (const [name, obj] of objects) flat.set(name, { props: resolve(obj), bases: [] });
    return { objects: flat, enums };
}

/** Own props plus the props of every base found among the collected types. */
export function flattenProps(entry, types, seen = new Set()) {
    const props = new Map();
    for (const base of entry.bases) {
        if (seen.has(base)) continue;
        seen.add(base);
        const baseEntry = types.get(base)?.[0];
        if (baseEntry) for (const [k, v] of flattenProps(baseEntry, types, seen)) props.set(k, v);
    }
    for (const [k, v] of entry.props) props.set(k, v);
    return props;
}

function resolveRef(ref, schemas) {
    return ref?.startsWith('#/components/schemas/') ? schemas[ref.slice('#/components/schemas/'.length)] : undefined;
}

/** Enum values of an OpenAPI property, following one $ref and anyOf/oneOf with null. */
function schemaLiterals(prop, schemas) {
    if (!prop) return null;
    if (Array.isArray(prop.enum)) return prop.enum.filter((v) => typeof v === 'string');
    if (typeof prop.const === 'string') return [prop.const];
    if (prop.$ref) return schemaLiterals(resolveRef(prop.$ref, schemas), schemas);
    const branches = prop.anyOf ?? prop.oneOf;
    if (Array.isArray(branches)) {
        const nonNull = branches.filter((b) => b.type !== 'null');
        if (nonNull.length === 1) return schemaLiterals(nonNull[0], schemas);
        if (nonNull.length > 1 && nonNull.every((b) => typeof b.const === 'string')) {
            return nonNull.map((b) => b.const);
        }
    }
    return null;
}

function isNullable(prop) {
    const branches = prop?.anyOf ?? prop?.oneOf;
    return Array.isArray(branches) && branches.some((b) => b.type === 'null');
}

/** @returns {Map<string, {required: boolean, nullable: boolean, literals: string[] | null}>} */
export function schemaProps(schema, schemas) {
    const required = new Set(schema.required ?? []);
    const props = new Map();
    for (const [name, prop] of Object.entries(schema.properties ?? {})) {
        props.set(name, {
            required: required.has(name),
            nullable: isNullable(prop),
            literals: schemaLiterals(prop, schemas),
        });
    }
    return props;
}

const sorted = (values) => [...values].sort();

/** Differences between one backend schema and one TS type. */
export function compareProps(backend, frontend, literalAliases, { strict = false } = {}) {
    const missingInTs = sorted([...backend.keys()].filter((k) => !frontend.has(k)));
    const onlyInTs = sorted([...frontend.keys()].filter((k) => !backend.has(k)));
    const enums = [];
    const optionality = [];
    for (const [name, b] of backend) {
        const f = frontend.get(name);
        if (!f) continue;
        const fLiterals = f.literals ?? (f.ref ? literalAliases.get(f.ref) : null) ?? null;
        if (b.literals && fLiterals) {
            const onlyBackend = sorted(b.literals.filter((v) => !fLiterals.includes(v)));
            const onlyFrontend = sorted(fLiterals.filter((v) => !b.literals.includes(v)));
            if (onlyBackend.length || onlyFrontend.length) enums.push({ field: name, onlyBackend, onlyFrontend });
        }
        if (strict) {
            if (b.required && f.optional) optionality.push({ field: name, issue: 'required in backend, optional in TS' });
            if (!b.required && !f.optional && !f.hasDefault) optionality.push({ field: name, issue: 'optional in backend, required in TS' });
            if (b.nullable && !/\bnull\b/.test(f.typeText) && !f.optional) {
                optionality.push({ field: name, issue: 'nullable in backend, TS type has no null' });
            }
        }
    }
    return { missingInTs, onlyInTs, enums, optionality };
}

export const hasDrift = (d) =>
    d.missingInTs.length + d.onlyInTs.length + d.enums.length + d.optionality.length > 0;

function overlap(a, b) {
    const shared = [...a].filter((k) => b.has(k)).length;
    const union = new Set([...a, ...b.keys()]).size;
    return union ? shared / union : 0;
}

/**
 * Full report. `aliases` maps a backend schema name to the TS type name when they differ.
 * @param {object} spec OpenAPI document
 * @param {ReturnType<typeof collectTsTypes>} tsInfo
 */
export function buildReport(spec, tsInfo, { aliases = {}, strict = false } = {}) {
    const schemas = spec.components?.schemas ?? {};
    const { types, literalAliases } = tsInfo;
    const matched = [];
    const unmatched = [];
    const usedTs = new Set();
    for (const [rawName, schema] of Object.entries(schemas)) {
        if (IGNORED_SCHEMA.test(rawName) || !schema.properties) continue;
        const base = normalizeSchemaName(rawName);
        const tsName = aliases[rawName] ?? aliases[base] ?? base;
        const candidates = (types.get(tsName) ?? []).filter((e) => e.exported);
        const backend = schemaProps(schema, schemas);
        if (!candidates.length) {
            unmatched.push({ schema: rawName, props: backend });
            continue;
        }
        usedTs.add(tsName);
        // Same name in several TS files (e.g. Address): compare with the closest one.
        const best = candidates
            .map((entry) => ({ entry, props: flattenProps(entry, types) }))
            .sort((x, y) => overlap(new Set(backend.keys()), y.props) - overlap(new Set(backend.keys()), x.props))[0];
        matched.push({
            schema: rawName,
            tsName,
            file: best.entry.file,
            diff: compareProps(backend, best.props, literalAliases, { strict }),
        });
    }
    // Rename hints: unmatched schema vs unused TS type with most fields in common.
    const renames = [];
    for (const u of unmatched) {
        let bestHint = null;
        for (const [tsName, entries] of types) {
            const entry = entries.find((e) => e.exported);
            if (!entry || usedTs.has(tsName)) continue;
            const score = overlap(new Set(u.props.keys()), flattenProps(entry, types));
            if (score >= 0.5 && (!bestHint || score > bestHint.score)) {
                bestHint = { schema: u.schema, tsName, file: entry.file, score };
            }
        }
        if (bestHint) renames.push(bestHint);
    }
    return {
        matched: matched.sort((a, b) => a.schema.localeCompare(b.schema)),
        unmatched: unmatched.map((u) => u.schema).sort(),
        renames: renames.sort((a, b) => b.score - a.score),
    };
}

export function formatReport(report) {
    const lines = [];
    const drifted = report.matched.filter((m) => hasDrift(m.diff));
    lines.push(
        `Golden Sync: ${report.matched.length} backend schemas matched to a TS type, ${drifted.length} with differences, ` +
            `${report.unmatched.length} without a TS type of the same name.`
    );
    for (const m of drifted) {
        lines.push('', `## ${m.schema}${m.tsName !== m.schema ? ` -> ${m.tsName}` : ''}  (${m.file})`);
        if (m.diff.missingInTs.length) lines.push(`  - in backend, missing in TS: ${m.diff.missingInTs.join(', ')}`);
        if (m.diff.onlyInTs.length) lines.push(`  - only in TS: ${m.diff.onlyInTs.join(', ')}`);
        for (const e of m.diff.enums) {
            const parts = [];
            if (e.onlyBackend.length) parts.push(`backend only [${e.onlyBackend.join(', ')}]`);
            if (e.onlyFrontend.length) parts.push(`TS only [${e.onlyFrontend.join(', ')}]`);
            lines.push(`  - values of ${e.field}: ${parts.join('; ')}`);
        }
        for (const o of m.diff.optionality) lines.push(`  - ${o.field}: ${o.issue}`);
    }
    if (report.renames.length) {
        lines.push('', '## Possible renames (add to contracts/openapi-ts-aliases.json if right)');
        for (const r of report.renames) {
            lines.push(`  - ${r.schema} ~ ${r.tsName} (${r.file}), ${Math.round(r.score * 100)}% fields in common`);
        }
    }
    if (report.unmatched.length) {
        lines.push('', `## Backend schemas with no TS type of the same name`, `  ${report.unmatched.join(', ')}`);
    }
    return lines.join('\n');
}
