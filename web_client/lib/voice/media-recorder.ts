/**
 * Cross-browser MediaRecorder capability detection and MIME negotiation.
 *
 * Chrome/Edge/Firefox on desktop and Android prefer `audio/webm;codecs=opus`;
 * Safari on iOS/macOS falls back to `audio/mp4` (AAC).
 */

export const PREFERRED_AUDIO_MIME_TYPES = [
  'audio/webm;codecs=opus',
  'audio/webm',
  'audio/mp4;codecs=mp4a.40.2',
  'audio/mp4',
  'audio/ogg;codecs=opus',
] as const;

/**
 * Returns true when the current browser environment exposes both
 * `navigator.mediaDevices.getUserMedia` and `MediaRecorder`.
 */
export function isVoiceRecordingSupported(): boolean {
  if (typeof window === 'undefined' || typeof navigator === 'undefined') {
    return false;
  }
  const hasGetUserMedia = typeof navigator.mediaDevices?.getUserMedia === 'function';
  const hasMediaRecorder = typeof globalThis.MediaRecorder === 'function';
  return hasGetUserMedia && hasMediaRecorder;
}

/**
 * Picks the first supported audio container/codec MIME type from the preference
 * list, or `undefined` to let the browser choose its default container.
 */
export function selectSupportedAudioMimeType(): string | undefined {
  if (
    typeof globalThis.MediaRecorder !== 'function' ||
    typeof globalThis.MediaRecorder.isTypeSupported !== 'function'
  ) {
    return undefined;
  }

  for (const mime of PREFERRED_AUDIO_MIME_TYPES) {
    try {
      if (globalThis.MediaRecorder.isTypeSupported(mime)) {
        return mime;
      }
    } catch {
      // Ignore browser-specific errors on unsupported codec probes.
    }
  }

  return undefined;
}

/**
 * Maps an audio MIME type (including optional `;codecs=...` parameters) to a
 * safe file extension for multipart upload filenames.
 */
export function extensionForAudioMime(mimeType: string): string {
  const base = mimeType.split(';', 1)[0]?.trim().toLowerCase() ?? '';
  switch (base) {
    case 'audio/webm':
      return 'webm';
    case 'audio/mp4':
    case 'audio/m4a':
    case 'audio/x-m4a':
    case 'audio/aac':
      return 'm4a';
    case 'audio/ogg':
      return 'ogg';
    case 'audio/wav':
    case 'audio/x-wav':
      return 'wav';
    default:
      return 'webm';
  }
}
