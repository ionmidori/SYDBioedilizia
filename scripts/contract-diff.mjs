#!/usr/bin/env node
// Golden Sync report: FastAPI OpenAPI schemas vs web_client/types.
//
//   npm run contract:diff                      # build the spec in-process and report
//   npm run contract:diff -- --openapi spec.json
//   npm run contract:diff -- --strict          # also required/optional/null mismatches
//   npm run contract:diff -- --json            # machine-readable
//   npm run contract:diff -- --fail-on-drift   # exit 1 when anything differs
//
// The spec is built by importing the FastAPI app (`app.openapi()`): no server,
// no network, no model call. Nothing is generated or rewritten: the report says
// where the hand-written TS types and the backend disagree; a person fixes them.
import { spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildReport, collectTsTypes, formatReport, hasDrift } from './contract-diff-lib.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const WEB_DIR = join(ROOT, 'web_client');
const TYPES_DIR = join(WEB_DIR, 'types');
const ALIASES_FILE = join(ROOT, 'contracts', 'openapi-ts-aliases.json');

const DUMP_SPEC = [
    'import json, sys',
    'from main import app',
    'with open(sys.argv[1], "w", encoding="utf-8") as fh:',
    '    json.dump(app.openapi(), fh)',
].join('\n');

function parseArgs(argv) {
    const args = { openapi: null, strict: false, json: false, failOnDrift: false };
    for (let i = 0; i < argv.length; i++) {
        const a = argv[i];
        if (a === '--openapi') args.openapi = argv[++i];
        else if (a === '--strict') args.strict = true;
        else if (a === '--json') args.json = true;
        else if (a === '--fail-on-drift') args.failOnDrift = true;
        else throw new Error(`unknown argument: ${a}`);
    }
    return args;
}

function buildSpec() {
    const dir = mkdtempSync(join(tmpdir(), 'syd-openapi-'));
    const out = join(dir, 'openapi.json');
    try {
        const run = spawnSync('uv', ['run', 'python', '-c', DUMP_SPEC, out], {
            cwd: join(ROOT, 'backend_python'),
            encoding: 'utf8',
        });
        if (run.error || run.status !== 0) {
            const detail = run.error?.message ?? (run.stderr || '').trim().split('\n').slice(-15).join('\n');
            throw new Error(`could not build the OpenAPI spec from backend_python/main.py:\n${detail}`);
        }
        return JSON.parse(readFileSync(out, 'utf8'));
    } finally {
        rmSync(dir, { recursive: true, force: true });
    }
}

const asFile = (abs) => ({ path: relative(ROOT, abs).replaceAll('\\', '/'), text: readFileSync(abs, 'utf8') });

function readTypes() {
    return readdirSync(TYPES_DIR)
        .filter((f) => f.endsWith('.ts') && !f.endsWith('.d.ts'))
        .map((f) => asFile(join(TYPES_DIR, f)));
}

const IMPORT_FROM = /\bfrom\s+['"]([^'"]+)['"]/g;

/** Modules inside web_client imported by the type files (relative or `@/`), followed recursively. */
function readSchemaSources(typeFiles) {
    const start = typeFiles.map((f) => join(ROOT, f.path));
    const seen = new Set(start);
    const queue = [...start];
    const out = [];
    while (queue.length) {
        const from = queue.shift();
        for (const [, spec] of readFileSync(from, 'utf8').matchAll(IMPORT_FROM)) {
            let base;
            if (spec.startsWith('.')) base = resolve(dirname(from), spec);
            else if (spec.startsWith('@/')) base = join(WEB_DIR, spec.slice(2));
            else continue;
            const hit = ['.ts', '.tsx', join('/', 'index.ts')].map((ext) => base + ext).find((p) => existsSync(p));
            if (!hit || seen.has(hit) || !hit.startsWith(WEB_DIR)) continue;
            seen.add(hit);
            out.push(asFile(hit));
            queue.push(hit);
        }
    }
    return out;
}

function main() {
    const args = parseArgs(process.argv.slice(2));
    const spec = args.openapi ? JSON.parse(readFileSync(args.openapi, 'utf8')) : buildSpec();
    const aliases = existsSync(ALIASES_FILE) ? JSON.parse(readFileSync(ALIASES_FILE, 'utf8')).aliases ?? {} : {};
    const typeFiles = readTypes();
    const tsInfo = collectTsTypes(typeFiles, readSchemaSources(typeFiles));
    const report = buildReport(spec, tsInfo, { aliases, strict: args.strict });
    console.log(args.json ? JSON.stringify(report, null, 2) : formatReport(report));
    if (args.failOnDrift && report.matched.some((m) => hasDrift(m.diff))) process.exitCode = 1;
}

try {
    main();
} catch (err) {
    console.error(`contract-diff: ${err.message}`);
    process.exitCode = 2;
}
