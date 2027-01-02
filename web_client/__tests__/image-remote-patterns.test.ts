/**
 * The Next.js image optimizer fetches and resizes, on our Vercel bill, any URL
 * that matches `images.remotePatterns`. A public host without a `pathname`
 * opens the whole domain to it (SYD-SEC-13, audit 2026-12-18): every remote
 * pattern must name the paths the site really uses.
 */
import nextConfig from '../next.config';

type Pattern = { protocol?: string; hostname: string; port?: string; pathname?: string };

const patterns = ((nextConfig as { images?: { remotePatterns?: Pattern[] } }).images?.remotePatterns ?? []);

// Hosts that serve only this project's files: the bucket's own domain and the
// local Storage emulator.
const OWN_HOSTS = new Set(['chatbotluca-a8a73.firebasestorage.app', 'localhost', '127.0.0.1']);

describe('images.remotePatterns', () => {
    it('gives every public host a pathname narrower than the whole domain', () => {
        const open = patterns
            .filter((p) => !OWN_HOSTS.has(p.hostname))
            .filter((p) => !p.pathname || p.pathname === '/**' || p.pathname === '**');
        expect(open.map((p) => p.hostname)).toEqual([]);
    });

    it('lets through the images the site uses', () => {
        const allows = (url: string) => {
            const { hostname, pathname } = new URL(url);
            return patterns.some((p) => {
                if (p.hostname !== hostname) return false;
                if (!p.pathname) return true;
                // Next's glob: `**` any path, `*` one segment.
                const re = new RegExp(
                    '^' + p.pathname.replace(/[.+?^${}()|[\]\\]/g, '\\$&').replace(/\*\*/g, '\u0000').replace(/\*/g, '[^/]*').replace(/\u0000/g, '.*') + '$',
                );
                return re.test(pathname);
            });
        };
        // Blog covers (lib/blog/posts) and Google account avatars (user.photoURL).
        expect(allows('https://images.unsplash.com/photo-1554224155-8d04cb21cd6c')).toBe(true);
        expect(allows('https://lh3.googleusercontent.com/a/ACg8ocJ_x-y=s96-c')).toBe(true);
        expect(allows('https://lh3.googleusercontent.com/a-/AOh14Gh=s96-c')).toBe(true);
        // Portfolio photos: public objects of our bucket, no token.
        expect(allows('https://storage.googleapis.com/chatbotluca-a8a73.firebasestorage.app/portfolio/1700_ab.webp')).toBe(true);
        expect(allows('https://storage.googleapis.com/another-bucket/portfolio/1700_ab.webp')).toBe(false);
        // Anything else on those domains stays out.
        expect(allows('https://images.unsplash.com/profile-123/large.jpg')).toBe(false);
        expect(allows('https://lh3.googleusercontent.com/d/someone-elses-drive-file')).toBe(false);
        expect(allows('https://replicate.delivery/pbxt/abc/out.png')).toBe(false);
    });
});
