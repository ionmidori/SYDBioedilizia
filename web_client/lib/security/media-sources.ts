/**
 * Where this project's own files are served from (SYD-SEC-09).
 *
 * `storage.googleapis.com` and `firebasestorage.googleapis.com` serve EVERY
 * bucket, including one a third party owns and whose access logs it reads. An
 * image the page loads from such a bucket can carry chat data in its URL (an
 * image written by the model after a prompt injection). So both the chat and
 * the CSP accept those hosts only under this project's bucket paths.
 *
 * Kept in step with `images.remotePatterns` in next.config.ts.
 */

/** Production buckets: the current default and the legacy appspot one. */
const DEFAULT_BUCKETS = ['chatbotluca-a8a73.firebasestorage.app', 'chatbotluca-a8a73.appspot.com'];

/**
 * This project's Storage buckets: the one the build is configured with (a
 * deployment on another Firebase project keeps its images), plus production's.
 */
export const PROJECT_BUCKETS: readonly string[] = [
  ...new Set(
    [process.env.NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET?.trim(), ...DEFAULT_BUCKETS].filter(
      (bucket): bucket is string => !!bucket,
    ),
  ),
];

/** The default bucket's own domain: it serves that bucket only. */
const PROJECT_BUCKET_HOST = 'chatbotluca-a8a73.firebasestorage.app';

/**
 * CSP source expressions for the project's files. A source ending in `/`
 * matches the paths under it (CSP Level 3, path matching).
 */
export const PROJECT_MEDIA_CSP_SOURCES: readonly string[] = [
  ...PROJECT_BUCKETS.flatMap((bucket) => [
    `https://storage.googleapis.com/${bucket}/`,
    `https://firebasestorage.googleapis.com/v0/b/${bucket}/o/`,
  ]),
  `https://${PROJECT_BUCKET_HOST}`,
];

/**
 * True for a render of this project: its object path starts with `renders/`, where the backend
 * saves them. The client's photos live under other folders.
 */
export function isRenderUrl(rawUrl: string): boolean {
  if (!isProjectMediaUrl(rawUrl)) return false;
  try {
    const { hostname, pathname } = new URL(rawUrl);
    // The default bucket's own domain has no bucket segment in the path.
    const path = hostname === PROJECT_BUCKET_HOST ? `/bucket${pathname}` : pathname;
    return /^\/(?:v0\/b\/[^/]+\/o\/|[^/]+\/)renders\//.test(decodeURIComponent(path));
  } catch {
    return false; // malformed percent-encoding
  }
}

/** True only for an https URL of a file in one of this project's buckets. */
export function isProjectMediaUrl(rawUrl: string): boolean {
  let url: URL;
  try {
    url = new URL(rawUrl);
  } catch {
    return false;
  }
  if (url.protocol !== 'https:' || url.username || url.password || url.port) return false;
  const host = url.hostname.toLowerCase();
  if (host === PROJECT_BUCKET_HOST) return true;
  // URL() has already resolved `..` segments (also percent-encoded ones).
  return PROJECT_BUCKETS.some(
    (bucket) =>
      (host === 'storage.googleapis.com' && url.pathname.startsWith(`/${bucket}/`)) ||
      (host === 'firebasestorage.googleapis.com' && url.pathname.startsWith(`/v0/b/${bucket}/o/`)),
  );
}
