/**
 * Receives the reports of `/diagnostica/app-check` and `/diagnostica/home`
 * (`kind: home_variant`, one per page of the test) and writes each as one
 * structured log line (`event: app_check_diagnostic`), read from the Vercel
 * runtime logs. Nothing is stored and the backend is not called: the page runs
 * on devices that cannot get an App Check token, which the backend requires.
 *
 * Bounded body, schema fields only (lib/diagnostics/app-check-report.ts).
 * Temporary: remove with the page once the iPhone diagnosis is done.
 */
import { appCheckReportSchema, homeVariantReportSchema, MAX_REPORT_BYTES } from '@/lib/diagnostics/app-check-report';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

function badRequest(): Response {
    return new Response(null, { status: 400 });
}

/** The body as text, or null once it passes `max` bytes (read no further, whatever Content-Length says). */
async function readLimited(req: Request, max: number): Promise<string | null> {
    if (!req.body) return null;
    const reader = req.body.getReader();
    const chunks: Uint8Array[] = [];
    let size = 0;
    for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        size += value.byteLength;
        if (size > max) {
            await reader.cancel();
            return null;
        }
        chunks.push(value);
    }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) {
        bytes.set(chunk, offset);
        offset += chunk.byteLength;
    }
    return new TextDecoder().decode(bytes);
}

export async function POST(req: Request): Promise<Response> {
    const declared = Number(req.headers.get('content-length'));
    if (Number.isFinite(declared) && declared > MAX_REPORT_BYTES) return badRequest();

    const text = await readLimited(req, MAX_REPORT_BYTES);
    if (text === null) return badRequest();

    let body: unknown;
    try {
        body = JSON.parse(text);
    } catch {
        return badRequest();
    }
    const isHomeVariant = (body as { kind?: unknown } | null)?.kind === 'home_variant';
    const parsed = isHomeVariant ? homeVariantReportSchema.safeParse(body) : appCheckReportSchema.safeParse(body);
    if (!parsed.success) return badRequest();

    // warn: the level that reaches the production log (info is filtered by the lint rule).
    console.warn(JSON.stringify({ event: 'app_check_diagnostic', ...parsed.data }));
    return new Response(null, { status: 204 });
}
