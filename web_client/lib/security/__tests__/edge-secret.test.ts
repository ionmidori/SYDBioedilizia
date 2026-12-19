/**
 * SYD-SEC-06: every way the site reaches the backend carries the edge secret,
 * so the backend can trust the client IP Vercel put first in X-Forwarded-For.
 */
import fs from 'node:fs';
import path from 'node:path';
import { appendBackendForwardHeaders, EDGE_SECRET_HEADER, edgeProxySecret } from '@/lib/security/headers';

const ORIGINAL = process.env.EDGE_PROXY_SECRET;

afterEach(() => {
  if (ORIGINAL === undefined) delete process.env.EDGE_PROXY_SECRET;
  else process.env.EDGE_PROXY_SECRET = ORIGINAL;
});

function forward(incoming: Record<string, string>): Record<string, string> {
  const target: Record<string, string> = {};
  appendBackendForwardHeaders(new Headers(incoming), target);
  return target;
}

describe('appendBackendForwardHeaders (chat and feedback Route Handlers)', () => {
  it('adds the edge secret and the first forwarded hop', () => {
    process.env.EDGE_PROXY_SECRET = 'edge-value';

    const target = forward({ 'x-forwarded-for': '198.51.100.7, 10.0.0.1' });

    expect(target[EDGE_SECRET_HEADER]).toBe('edge-value');
    expect(target['X-Forwarded-For']).toBe('198.51.100.7');
  });

  it('sends no secret header while the variable is unset or blank', () => {
    delete process.env.EDGE_PROXY_SECRET;
    expect(forward({})[EDGE_SECRET_HEADER]).toBeUndefined();

    process.env.EDGE_PROXY_SECRET = '   ';
    expect(edgeProxySecret()).toBeUndefined();
    expect(forward({})[EDGE_SECRET_HEADER]).toBeUndefined();
  });

  it('never relays a secret header the browser sent', () => {
    delete process.env.EDGE_PROXY_SECRET;

    expect(forward({ [EDGE_SECRET_HEADER]: 'guessed' })[EDGE_SECRET_HEADER]).toBeUndefined();
  });
});

describe('vercel.json /api/py rewrite', () => {
  it('sets the edge secret from the environment, replacing any client value', () => {
    const config = JSON.parse(fs.readFileSync(path.join(__dirname, '../../../vercel.json'), 'utf8'));
    const route = config.routes.find((r: { src: string }) => r.src === '/api/py(/.*)?');

    expect(route.transforms).toContainEqual({
      type: 'request.headers',
      op: 'set',
      target: { key: EDGE_SECRET_HEADER.toLowerCase() },
      args: '$EDGE_PROXY_SECRET',
      env: ['EDGE_PROXY_SECRET'],
    });
  });
});
