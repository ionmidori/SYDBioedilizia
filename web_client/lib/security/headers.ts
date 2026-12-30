/**
 * Single source of truth for security response headers shared between `proxy.ts`
 * (middleware) and `next.config.ts` (`headers()`), plus safe header forwarding
 * for Next.js -> Python backend Route Handler proxies.
 */

export interface SecurityHeaderEntry {
  readonly key: string;
  readonly value: string;
}

export const COMMON_SECURITY_HEADERS: readonly SecurityHeaderEntry[] = [
  { key: 'Strict-Transport-Security', value: 'max-age=63072000; includeSubDomains; preload' },
  { key: 'X-Frame-Options', value: 'DENY' },
  { key: 'X-Content-Type-Options', value: 'nosniff' },
  { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
  { key: 'Permissions-Policy', value: 'camera=(self), microphone=(self), geolocation=(), browsing-topics=()' },
];

/**
 * SYD-SEC-06: proves to the backend that a request comes through Vercel, so it
 * trusts the client IP Vercel put first in X-Forwarded-For. Server-only value
 * (never NEXT_PUBLIC_). The /api/py rewrite gets it from the vercel.json
 * transform; Route Handlers add it here.
 */
export const EDGE_SECRET_HEADER = 'X-SYD-Edge-Secret';

export function edgeProxySecret(): string | undefined {
  return process.env.EDGE_PROXY_SECRET?.trim() || undefined;
}

/**
 * Headers for Server Component / ISR / server-only fetches directly against
 * `PYTHON_BACKEND_URL`. Returns undefined when `EDGE_PROXY_SECRET` is unset
 * (local dev, CI builds without secrets) so callers preserve cache/ISR options
 * verbatim. Never import this module from a `'use client'` file.
 */
export function buildBackendServerHeaders(): Record<string, string> | undefined {
  const secret = edgeProxySecret();
  return secret ? { [EDGE_SECRET_HEADER]: secret } : undefined;
}

/**
 * Forward App Check (token + diagnosis), User-Agent and client IP headers from a Next.js Route Handler
 * request onto the upstream Python backend header map, plus the edge secret.
 */
export function appendBackendForwardHeaders(
  incoming: Pick<Headers, 'get'>,
  target: Record<string, string>,
): void {
  const appCheckToken = incoming.get('X-Firebase-AppCheck');
  if (appCheckToken) {
    target['X-Firebase-AppCheck'] = appCheckToken;
  }
  // Diagnosis only (the backend logs them next to an App Check refusal): why the
  // browser has no token, and which browser it is. Bounded, never trusted.
  const appCheckError = incoming.get('X-AppCheck-Error');
  if (appCheckError) {
    target['X-AppCheck-Error'] = appCheckError.slice(0, 80);
  }
  const userAgent = incoming.get('User-Agent');
  if (userAgent) {
    target['User-Agent'] = userAgent.slice(0, 300);
  }
  const forwardedFor = incoming.get('x-forwarded-for')?.split(',')[0]?.trim();
  if (forwardedFor) {
    target['X-Forwarded-For'] = forwardedFor;
  }
  const edgeSecret = edgeProxySecret();
  if (edgeSecret) {
    target[EDGE_SECRET_HEADER] = edgeSecret;
  }
}
