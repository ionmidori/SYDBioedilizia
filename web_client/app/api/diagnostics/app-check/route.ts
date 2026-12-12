/**
 * Receives the report of `/diagnostica/app-check` and writes it as one
 * structured log line (`event: app_check_diagnostic`), read from the Vercel
 * runtime logs. Nothing is stored and the backend is not called: the page runs
 * on devices that cannot get an App Check token, which the backend requires.
 *
 * Bounded body, schema fields only (lib/diagnostics/app-check-report.ts).
 * Temporary: remove with the page once the iPhone diagnosis is done.
 */
import { appCheckReportSchema, MAX_REPORT_BYTES } from '@/lib/diagnostics/app-check-report';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

function badRequest(): Response {
    return new Response(null, { status: 400 });
}

export async function POST(req: Request): Promise<Response> {
    const declared = Number(req.headers.get('content-length') ?? '0');
    if (declared > MAX_REPORT_BYTES) return badRequest();

    const text = await req.text();
    if (text.length > MAX_REPORT_BYTES) return badRequest();

    let body: unknown;
    try {
        body = JSON.parse(text);
    } catch {
        return badRequest();
    }
    const parsed = appCheckReportSchema.safeParse(body);
    if (!parsed.success) return badRequest();

    // warn: the level that reaches the production log (info is filtered by the lint rule).
    console.warn(JSON.stringify({ event: 'app_check_diagnostic', ...parsed.data }));
    return new Response(null, { status: 204 });
}
