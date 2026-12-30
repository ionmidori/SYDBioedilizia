import { buildCspHeader, generateNonce, isStrictCspPath } from '../csp';

describe('isStrictCspPath', () => {
  it.each(['/dashboard', '/dashboard/', '/dashboard/quotes', '/dashboard/abc/files', '/admin', '/admin/quotes', '/admin/quotes/p1'])(
    'returns true for dynamic route %s',
    (path) => {
      expect(isStrictCspPath(path)).toBe(true);
    }
  );

  it.each(['/', '/blog', '/faq', '/dashboardfoo', '/administrator', '/terms', '/privacy'])(
    'returns false for static route %s',
    (path) => {
      expect(isStrictCspPath(path)).toBe(false);
    }
  );
});

describe('generateNonce', () => {
  it('returns a base64 string encoding 16 random bytes', () => {
    const nonce = generateNonce();
    expect(nonce).toMatch(/^[A-Za-z0-9+/]+={0,2}$/);
    expect(atob(nonce)).toHaveLength(16);
  });

  it('returns a different value on each call', () => {
    expect(generateNonce()).not.toBe(generateNonce());
  });
});

describe('buildCspHeader — fallback policy (static routes)', () => {
  const header = buildCspHeader();

  it('does NOT contain a nonce or strict-dynamic', () => {
    expect(header).not.toContain('nonce-');
    expect(header).not.toContain("'strict-dynamic'");
  });

  it("keeps script-src 'self' 'unsafe-inline' + trusted Google origins", () => {
    expect(header).toContain(
      "script-src 'self' 'unsafe-inline' https://www.google.com https://www.gstatic.com https://apis.google.com https://vercel.live;"
    );
  });

  it('is a single collapsed line (valid header value)', () => {
    expect(header).not.toMatch(/\n/);
    expect(header).not.toMatch(/\s{2,}/);
  });
});

describe('buildCspHeader — strict policy (nonce routes)', () => {
  const nonce = 'dGVzdC1ub25jZQ==';
  const header = buildCspHeader({ nonce });

  it("puts 'nonce-…' and 'strict-dynamic' first in script-src", () => {
    expect(header).toContain(`script-src 'nonce-${nonce}' 'strict-dynamic'`);
  });

  it('retains CSP2 fallbacks after strict-dynamic (ignored by CSP3 browsers)', () => {
    const scriptSrc = header.split(';').find((d) => d.trim().startsWith('script-src'));
    expect(scriptSrc).toContain("'self'");
    expect(scriptSrc).toContain("'unsafe-inline'");
    expect(scriptSrc).toContain('https://www.gstatic.com');
  });

  it("omits 'unsafe-eval' in production", () => {
    expect(header).not.toContain("'unsafe-eval'");
  });

  it("adds 'unsafe-eval' only in dev (React Refresh)", () => {
    expect(buildCspHeader({ nonce, isDev: true })).toContain(
      `'nonce-${nonce}' 'strict-dynamic' 'unsafe-eval'`
    );
  });
});

describe('buildCspHeader — directives shared by both policies', () => {
  it.each([
    ["object-src 'none'"],
    ["base-uri 'self'"],
    ["form-action 'self'"],
    ["frame-ancestors 'none'"],
    ['upgrade-insecure-requests'],
    ["style-src 'self' 'unsafe-inline'"],
    ['wss://*.firebaseio.com'],
  ])('both policies contain %s', (directive) => {
    expect(buildCspHeader()).toContain(directive);
    expect(buildCspHeader({ nonce: 'abc' })).toContain(directive);
  });

  it('does not allow direct browser connections to Cloud Run (*.run.app)', () => {
    expect(buildCspHeader()).not.toContain('run.app');
    expect(buildCspHeader({ nonce: 'abc' })).not.toContain('run.app');
  });
});

describe('buildCspHeader — Vercel Toolbar (vercel.live)', () => {
  // Without these the browser blocks the toolbar and logs
  // "Framing 'https://vercel.live/' violates … frame-src". The set is the one
  // Vercel documents; see the comment on TOOLBAR_* in csp.ts.
  const directiveOf = (header: string, name: string) =>
    header.split(';').find((d) => d.trim().startsWith(`${name} `));

  it.each([
    ['script-src', 'https://vercel.live'],
    ['style-src', 'https://vercel.live'],
    ['frame-src', 'https://vercel.live'],
    ['img-src', 'https://vercel.live'],
    ['img-src', 'https://vercel.com'],
    ['connect-src', 'https://vercel.live'],
    ['connect-src', 'wss://ws-us3.pusher.com'],
  ])('both policies allow %s %s', (directive, origin) => {
    expect(directiveOf(buildCspHeader(), directive)).toContain(origin);
    expect(directiveOf(buildCspHeader({ nonce: 'abc' }), directive)).toContain(origin);
  });

  it('does not widen font-src (toolbar fonts load inside its own iframe)', () => {
    expect(directiveOf(buildCspHeader(), 'font-src')).toBe(" font-src 'self' data:");
  });

  it('does not weaken frame-ancestors — the toolbar frames us, not the reverse', () => {
    expect(buildCspHeader()).toContain("frame-ancestors 'none'");
    expect(buildCspHeader({ nonce: 'abc' })).toContain("frame-ancestors 'none'");
  });
});

describe('buildCspHeader — img-src only for image hosts the site uses', () => {
  const imgSrc = (header: string) => header.split(';').find((d) => d.trim().startsWith('img-src ')) ?? '';

  it('no longer allows replicate.delivery (no code renders it; SYD-SEC-13 review)', () => {
    expect(imgSrc(buildCspHeader())).not.toContain('replicate.delivery');
    expect(imgSrc(buildCspHeader({ nonce: 'abc' }))).not.toContain('replicate.delivery');
  });

  it('keeps the avatar hosts: old Google avatars come from lh3 to lh6', () => {
    for (const host of ['lh3', 'lh4', 'lh5', 'lh6']) {
      expect(imgSrc(buildCspHeader())).toContain(`https://${host}.googleusercontent.com`);
    }
  });

  // SYD-SEC-09: hosts that serve any bucket, or content a third party runs and
  // logs, would let an injected image carry chat data out of the page.
  it.each([['img-src'], ['media-src']])('%s allows the shared Storage hosts only under the project buckets', (name) => {
    for (const header of [buildCspHeader(), buildCspHeader({ nonce: 'abc' })]) {
      const sources = (header.split(';').find((d) => d.trim().startsWith(`${name} `)) ?? '').trim().split(/\s+/);
      expect(sources).not.toContain('https://storage.googleapis.com');
      expect(sources).not.toContain('https://firebasestorage.googleapis.com');
      expect(sources).not.toContain('https://*.googleusercontent.com');
      expect(sources).toContain('https://storage.googleapis.com/chatbotluca-a8a73.firebasestorage.app/');
      expect(sources).toContain('https://firebasestorage.googleapis.com/v0/b/chatbotluca-a8a73.firebasestorage.app/o/');
    }
  });
});

describe('buildCspHeader — emulator origins never leak into production', () => {
  // The E2E build widens connect-src to the loopback Firebase emulators and
  // drops upgrade-insecure-requests. That is gated on
  // NEXT_PUBLIC_FIREBASE_EMULATOR, which is never set in production — these
  // tests pin that so a refactor cannot silently ship a weakened policy.
  it.each([
    ['127.0.0.1'],
    ['localhost'],
    ['ws://'],
    ['http://'],
  ])('production policies never contain %s', (needle) => {
    expect(buildCspHeader()).not.toContain(needle);
    expect(buildCspHeader({ nonce: 'abc' })).not.toContain(needle);
  });

  it('production policies keep upgrade-insecure-requests', () => {
    expect(buildCspHeader()).toContain('upgrade-insecure-requests');
    expect(buildCspHeader({ nonce: 'abc' })).toContain('upgrade-insecure-requests');
  });
});

describe('buildCspHeader — E2E build (Firebase emulators)', () => {
  async function emulatorPolicy(): Promise<string> {
    const previous = process.env.NEXT_PUBLIC_FIREBASE_EMULATOR;
    process.env.NEXT_PUBLIC_FIREBASE_EMULATOR = 'true';
    try {
      let policy = '';
      await jest.isolateModulesAsync(async () => {
        policy = (await import('../csp')).buildCspHeader();
      });
      return policy;
    } finally {
      if (previous === undefined) delete process.env.NEXT_PUBLIC_FIREBASE_EMULATOR;
      else process.env.NEXT_PUBLIC_FIREBASE_EMULATOR = previous;
    }
  }

  // On phones Firebase opens the auth iframe as soon as the page loads; with the
  // emulator it comes from the Auth emulator's origin, not the site.
  it('lets the Auth emulator iframe load, so a redirect login can run', async () => {
    const frameSrc = (await emulatorPolicy()).split(';').find((d) => d.trim().startsWith('frame-src')) ?? '';
    expect(frameSrc.trim().split(/\s+/)).toEqual(expect.arrayContaining(['http://127.0.0.1:9099', 'http://localhost:9099']));
  });
});
