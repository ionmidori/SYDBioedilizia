/**
 * MINIMAL PROXY TO PYTHON BACKEND
 * 
 * This route forwards chat requests to the Python backend (FastAPI)
 * which handles:
 * - AI Logic (LangGraph + Gemini)
 * - Message Persistence (Firestore)
 * - Tool Execution (Renders, Leads, Market Prices)
 * - Auth Verification (JWT)
 */

export const maxDuration = 300;
export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

import { affinityCookieForBackend, affinityCookieForBrowser } from './affinity-cookie';
import { buildBackendPayload, type ChatProxyBody } from './backend-payload';
import { appendBackendForwardHeaders } from '@/lib/security/headers';
import { logger } from '@/lib/logger';

const PYTHON_BACKEND_URL = process.env.PYTHON_BACKEND_URL || 'http://127.0.0.1:8080';

/**
 * Upper bound on the raw JSON body accepted by the chat proxy before parsing
 * (60 messages × 8,000 chars ≈ 480 KB + media metadata overhead).
 */
export const MAX_CHAT_BODY_BYTES = 1_000_000;

class PayloadTooLargeError extends Error {
    constructor() {
        super('Chat request payload exceeds maximum allowed size');
        this.name = 'PayloadTooLargeError';
    }
}

async function readBoundedText(req: Request, maxBytes: number): Promise<string> {
    const contentLengthHeader = req.headers.get('content-length');
    if (contentLengthHeader) {
        const declared = Number(contentLengthHeader);
        if (Number.isFinite(declared) && declared > maxBytes) {
            throw new PayloadTooLargeError();
        }
    }

    if (!req.body) {
        const text = await req.text();
        if (new TextEncoder().encode(text).byteLength > maxBytes) {
            throw new PayloadTooLargeError();
        }
        return text;
    }

    const reader = req.body.getReader();
    const decoder = new TextDecoder();
    let totalBytes = 0;
    let text = '';
    try {
        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            if (value) {
                totalBytes += value.byteLength;
                if (totalBytes > maxBytes) {
                    await reader.cancel();
                    throw new PayloadTooLargeError();
                }
                text += decoder.decode(value, { stream: true });
            }
        }
        text += decoder.decode();
        return text;
    } finally {
        reader.releaseLock();
    }
}

logger.debug('[Proxy Config] URL:', PYTHON_BACKEND_URL);

export async function POST(req: Request) {
    logger.debug('----> [Proxy] Chat request received');

    try {
        // Extract request body with an explicit raw byte bound before JSON.parse
        let rawBody: string;
        try {
            rawBody = await readBoundedText(req, MAX_CHAT_BODY_BYTES);
        } catch (err) {
            if (err instanceof PayloadTooLargeError) {
                return new Response(JSON.stringify({
                    error_code: 'PAYLOAD_TOO_LARGE',
                    message: 'Il messaggio è troppo lungo. Riduci il testo e riprova.',
                }), {
                    status: 413,
                    headers: { 'Content-Type': 'application/json' },
                });
            }
            throw err;
        }

        let body: Record<string, unknown>;
        try {
            const parsed: unknown = JSON.parse(rawBody);
            if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
                return new Response(JSON.stringify({
                    error_code: 'INVALID_JSON',
                    message: 'Corpo della richiesta non valido.',
                }), {
                    status: 400,
                    headers: { 'Content-Type': 'application/json' },
                });
            }
            body = parsed as Record<string, unknown>;
        } catch {
            return new Response(JSON.stringify({
                error_code: 'INVALID_JSON',
                message: 'Corpo della richiesta non valido.',
            }), {
                status: 400,
                headers: { 'Content-Type': 'application/json' },
            });
        }

        const { messages, images, imageUrls, mediaUrls, mediaTypes, mediaMetadata, videoFileUris, sessionId, is_authenticated } = body as {
            messages?: unknown[];
            images?: unknown;
            imageUrls?: unknown[];
            mediaUrls?: unknown[];
            mediaTypes?: unknown[];
            mediaMetadata?: unknown;
            videoFileUris?: unknown[];
            sessionId?: unknown;
            is_authenticated?: unknown;
        };

        logger.debug('[Proxy] Request details:', {
            messagesCount: messages?.length || 0,
            hasImages: !!images,
            imageUrlsCount: imageUrls?.length || 0,
            mediaUrlsCount: mediaUrls?.length || 0,
            videoFileUrisCount: videoFileUris?.length || 0,
            mediaTypesCount: mediaTypes?.length || 0,
            hasMediaMetadata: !!mediaMetadata,
            sessionId,
            is_authenticated
        });

        // Validate sessionId
        if (!sessionId || typeof sessionId !== 'string' || sessionId.trim().length === 0) {
            return new Response(JSON.stringify({
                error: 'sessionId is required'
            }), {
                status: 400,
                headers: { 'Content-Type': 'application/json' }
            });
        }


        // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        // 🔄 NORMALIZE: Vercel AI SDK v3+ → Backend Contract
        // SDK sends {role, parts: [{type, text}]}, Backend expects {role, content: string}
        // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        // Messages are flattened to { role, content } keeping the client AI SDK id
        // (tool rows are filtered out — their data lives inside the assistant message).
        // Preserving the id lets the backend persist the user message under the same
        // identity the streamed bubble already has, keeping the chat from flickering.
        const pythonPayload = buildBackendPayload(body as unknown as ChatProxyBody);

        // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        // 🔒 AUTH: Forward Token (Verification is in Python)
        // ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        // NOTE: We do NOT verify the token here to ensure Zero Latency.
        // The Python backend performs verification *inside* the stream
        // after yielding the initial "..." chunk.

        const authHeader = req.headers.get('Authorization');
        if (!authHeader?.startsWith('Bearer ')) {
            return new Response(JSON.stringify({
                error: 'Authentication required',
                details: 'Missing or invalid Authorization header.'
            }), { status: 401 });
        }

        const idToken = authHeader.split('Bearer ')[1];

        logger.debug('[Proxy] Forwarding to Python backend:', PYTHON_BACKEND_URL);

        // Forward to Python backend. Keep-alive (the default) lets consecutive
        // turns reuse the TLS connection to Cloud Run instead of a new handshake
        // per message.
        const proxyHeaders: Record<string, string> = {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${idToken}`,
        };
        appendBackendForwardHeaders(req.headers, proxyHeaders);
        // Route the turn to the Cloud Run instance holding this conversation.
        const affinityCookie = affinityCookieForBackend(req.headers.get('Cookie'));
        if (affinityCookie) {
            proxyHeaders['Cookie'] = affinityCookie;
        }

        // 60s timeout for headers (backend must start streaming within 60s).
        // The stream itself is unlimited (AbortController is only for initial connect).
        const connectAbort = new AbortController();
        const connectTimeout = setTimeout(() => connectAbort.abort(), 60_000);

        let pythonResponse: Response;
        try {
            pythonResponse = await fetch(`${PYTHON_BACKEND_URL}/chat/stream`, {
                method: 'POST',
                cache: 'no-store', // ⚡ CRITICAL: Disable Next.js buffering
                headers: proxyHeaders,
                body: JSON.stringify(pythonPayload),
                // Client disconnect also cancels the upstream stream, so the
                // backend stops generating a reply nobody will read.
                signal: AbortSignal.any([connectAbort.signal, req.signal]),
            });
        } finally {
            clearTimeout(connectTimeout);
        }

        if (!pythonResponse.ok) {
            const errorText = await pythonResponse.text();
            console.error('[Proxy] Python backend error:', pythonResponse.status, errorText);

            // Parse structured error from backend (APIErrorResponse format)
            let errorCode = 'BACKEND_ERROR';
            let userMessage = 'Si è verificato un errore. Riprova tra poco.';

            try {
                const parsed = JSON.parse(errorText);
                errorCode = parsed.error_code || errorCode;
                // Only forward safe, structured messages — never raw stack traces
                if (parsed.message) userMessage = parsed.message;
            } catch {
                // errorText is not JSON — don't expose raw backend output
            }

            const responseHeaders: Record<string, string> = { 'Content-Type': 'application/json' };

            // Forward Retry-After header for 429 responses
            const retryAfter = pythonResponse.headers.get('Retry-After');
            if (pythonResponse.status === 429 && retryAfter) {
                responseHeaders['Retry-After'] = retryAfter;
            }

            return new Response(JSON.stringify({
                error_code: errorCode,
                message: userMessage,
            }), {
                status: pythonResponse.status,
                headers: responseHeaders,
            });
        }

        logger.debug('[Proxy] ✅ Streaming response from Python backend');

        const streamHeaders: Record<string, string> = {
            // AI SDK v7 UI Message Stream protocol (SSE). The backend emits
            // `data: {...}\n\n` frames; @ai-sdk/react parses them via this header.
            'Content-Type': 'text/event-stream; charset=utf-8',
            'x-vercel-ai-ui-message-stream': 'v1',
            'X-Accel-Buffering': 'no',
            'Cache-Control': 'no-cache, no-transform, no-store',
            'Connection': 'keep-alive',
        };
        const browserAffinityCookie = affinityCookieForBrowser(pythonResponse.headers.getSetCookie());
        if (browserAffinityCookie) {
            streamHeaders['Set-Cookie'] = browserAffinityCookie;
        }

        // Pass the backend SSE body straight through: no re-framing, no
        // per-chunk copy or decoding.
        return new Response(pythonResponse.body, {
            status: 200,
            headers: streamHeaders,
        });


    } catch (error: unknown) {
        console.error('[Proxy] Error:', error);
        const isTimeout = error instanceof Error && error.name === 'AbortError';
        return new Response(JSON.stringify({
            error_code: isTimeout ? 'BACKEND_TIMEOUT' : 'PROXY_ERROR',
            message: isTimeout
                ? 'Il backend non ha risposto entro 60 secondi. Riprova tra poco.'
                : 'Si è verificato un errore interno. Riprova tra poco.',
        }), {
            status: isTimeout ? 504 : 500,
            headers: { 'Content-Type': 'application/json' }
        });
    }
}
