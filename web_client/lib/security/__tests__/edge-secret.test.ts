/**
 * SYD-SEC-06: every way the site reaches the backend carries the edge secret,
 * so the backend can trust the client IP Vercel put first in X-Forwarded-For.
 */
import fs from 'node:fs';
import path from 'node:path';
import {
  appendBackendForwardHeaders,
  buildBackendServerHeaders,
  EDGE_SECRET_HEADER,
  edgeProxySecret,
} from '@/lib/security/headers';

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

describe('buildBackendServerHeaders (SSR / ISR fetches)', () => {
  it('returns the edge secret header when EDGE_PROXY_SECRET is set', () => {
    process.env.EDGE_PROXY_SECRET = '  ssr-secret-value  ';
    expect(buildBackendServerHeaders()).toEqual({ [EDGE_SECRET_HEADER]: 'ssr-secret-value' });
  });

  it('returns undefined when EDGE_PROXY_SECRET is unset or blank', () => {
    delete process.env.EDGE_PROXY_SECRET;
    expect(buildBackendServerHeaders()).toBeUndefined();

    process.env.EDGE_PROXY_SECRET = '   \n ';
    expect(buildBackendServerHeaders()).toBeUndefined();
  });
});

describe('vercel.json /api/py rewrite', () => {
  it('deletes any client-supplied edge secret before setting it from the environment', () => {
    const config = JSON.parse(fs.readFileSync(path.join(__dirname, '../../../vercel.json'), 'utf8'));
    const route = config.routes.find((r: { src: string }) => r.src === '/api/py(?:/.*)?');
    expect(route).toBeDefined();

    const pattern = new RegExp(`^${route.src}$`);
    expect(pattern.test('/api/py')).toBe(true);
    expect(pattern.test('/api/py/health')).toBe(true);
    expect(pattern.test('/api/pyfoo')).toBe(false);

    const deleteTransform = {
      type: 'request.headers',
      op: 'delete',
      target: { key: EDGE_SECRET_HEADER.toLowerCase() },
    };
    const setTransform = {
      type: 'request.headers',
      op: 'set',
      target: { key: EDGE_SECRET_HEADER.toLowerCase() },
      args: '$EDGE_PROXY_SECRET',
      env: ['EDGE_PROXY_SECRET'],
    };

    const deleteIndex = route.transforms.findIndex(
      (t: unknown) => JSON.stringify(t) === JSON.stringify(deleteTransform),
    );
    const setIndex = route.transforms.findIndex(
      (t: unknown) => JSON.stringify(t) === JSON.stringify(setTransform),
    );

    expect(deleteIndex).toBeGreaterThanOrEqual(0);
    expect(setIndex).toBeGreaterThan(deleteIndex);
  });
});

describe('client bundle isolation', () => {
  function collectSourceFiles(dir: string): string[] {
    const files: string[] = [];
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      if (entry.name === '__tests__' || entry.name === 'node_modules') continue;
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        files.push(...collectSourceFiles(full));
      } else if (/\.(ts|tsx)$/.test(entry.name) && !/\.test\.(ts|tsx)$/.test(entry.name)) {
        files.push(full);
      }
    }
    return files;
  }

  it('never imports lib/security/headers or references EDGE_PROXY_SECRET in use-client modules', () => {
    const root = path.join(__dirname, '../../..');
    const dirs = ['app', 'components', 'hooks', 'lib'].map((d) => path.join(root, d));
    const violations: string[] = [];

    for (const dir of dirs) {
      if (!fs.existsSync(dir)) continue;
      for (const file of collectSourceFiles(dir)) {
        const content = fs.readFileSync(file, 'utf8');
        if (!/^\s*['"]use client['"];?/m.test(content)) continue;
        if (content.includes('lib/security/headers') || content.includes('EDGE_PROXY_SECRET')) {
          violations.push(path.relative(root, file));
        }
      }
    }

    expect(violations).toEqual([]);
  });
});
