/**
 * SYD-SEC-09: the chat shows (and the CSP loads) only this project's files.
 * The shared Storage hosts serve every bucket, including one a third party
 * owns and logs.
 */
import { isProjectMediaUrl, isRenderUrl, PROJECT_MEDIA_CSP_SOURCES } from '../media-sources';

describe('isRenderUrl', () => {
  it.each([
    'https://storage.googleapis.com/chatbotluca-a8a73.firebasestorage.app/renders/s1/r.png?X-Goog-Signature=abc',
    'https://firebasestorage.googleapis.com/v0/b/chatbotluca-a8a73.firebasestorage.app/o/renders%2Fs1%2Fr.png?alt=media',
    'https://chatbotluca-a8a73.firebasestorage.app/renders/s1/r.png',
  ])('recognises a render: %s', (url) => {
    expect(isRenderUrl(url)).toBe(true);
  });

  it.each([
    ['a photo of the client', 'https://storage.googleapis.com/chatbotluca-a8a73.firebasestorage.app/user-uploads/s1/a.jpg'],
    ['a photo named "renders"', 'https://storage.googleapis.com/chatbotluca-a8a73.firebasestorage.app/projects/p1/uploads/renders/a.jpg'],
    ['another folder on the bucket domain', 'https://chatbotluca-a8a73.firebasestorage.app/x/renders/a.jpg'],
    ['another bucket', 'https://storage.googleapis.com/attacker-bucket/renders/s1/r.png'],
    ['a malformed escape', 'https://storage.googleapis.com/chatbotluca-a8a73.firebasestorage.app/%E0%A4%A'],
    ['a local preview', 'blob:https://example.test/renders/1'],
  ])('is false for %s', (_label, url) => {
    expect(isRenderUrl(url)).toBe(false);
  });
});

describe('isProjectMediaUrl', () => {
  it.each([
    'https://storage.googleapis.com/chatbotluca-a8a73.firebasestorage.app/projects/p1/a.jpg?X-Goog-Signature=abc',
    'https://storage.googleapis.com/chatbotluca-a8a73.appspot.com/renders/r.png',
    'https://firebasestorage.googleapis.com/v0/b/chatbotluca-a8a73.firebasestorage.app/o/portfolio%2Fa.jpg?alt=media',
    'https://chatbotluca-a8a73.firebasestorage.app/a.jpg',
  ])('accepts a project file: %s', (url) => {
    expect(isProjectMediaUrl(url)).toBe(true);
  });

  it.each([
    ['another bucket on the shared host', 'https://storage.googleapis.com/attacker-bucket/x.png?d=secret'],
    ['another Firebase bucket', 'https://firebasestorage.googleapis.com/v0/b/attacker.appspot.com/o/x.png'],
    ['a bucket name used as a prefix', 'https://storage.googleapis.com/chatbotluca-a8a73.firebasestorage.app.evil/x.png'],
    ['a dot segment leaving the bucket', 'https://storage.googleapis.com/chatbotluca-a8a73.firebasestorage.app/../attacker/x.png'],
    ['an encoded dot segment', 'https://storage.googleapis.com/chatbotluca-a8a73.firebasestorage.app/%2e%2e/attacker/x.png'],
    ['plain http', 'http://storage.googleapis.com/chatbotluca-a8a73.firebasestorage.app/a.jpg'],
    ['a look-alike host', 'https://storage.googleapis.com.evil.test/chatbotluca-a8a73.firebasestorage.app/a.jpg'],
    ['credentials in the URL', 'https://u:p@storage.googleapis.com/chatbotluca-a8a73.firebasestorage.app/a.jpg'],
    ['an Apps Script page', 'https://script.googleusercontent.com/macros/echo?d=secret'],
    ['not a URL', 'javascript:alert(1)'],
    ['an empty string', ''],
  ])('rejects %s', (_label, url) => {
    expect(isProjectMediaUrl(url)).toBe(false);
  });

  it('gives the CSP path-scoped sources for the shared hosts', () => {
    for (const source of PROJECT_MEDIA_CSP_SOURCES) {
      const { hostname, pathname } = new URL(source);
      if (hostname === 'storage.googleapis.com' || hostname === 'firebasestorage.googleapis.com') {
        expect(pathname.length).toBeGreaterThan(1);
        expect(source.endsWith('/')).toBe(true);
      }
    }
  });
});

describe('PROJECT_BUCKETS', () => {
  it('adds the bucket the build is configured with', () => {
    const previous = process.env.NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET;
    process.env.NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET = 'other-project.firebasestorage.app';
    try {
      jest.isolateModules(() => {
        // eslint-disable-next-line @typescript-eslint/no-require-imports
        const mod = require('../media-sources') as typeof import('../media-sources');
        expect(mod.isProjectMediaUrl('https://storage.googleapis.com/other-project.firebasestorage.app/a.jpg')).toBe(true);
        expect(mod.isProjectMediaUrl('https://storage.googleapis.com/chatbotluca-a8a73.firebasestorage.app/a.jpg')).toBe(true);
        expect(mod.PROJECT_MEDIA_CSP_SOURCES).toContain('https://storage.googleapis.com/other-project.firebasestorage.app/');
      });
    } finally {
      if (previous === undefined) delete process.env.NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET;
      else process.env.NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET = previous;
    }
  });
});
