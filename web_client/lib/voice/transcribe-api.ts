import { fetchValidated, isRecentLoginRequired } from '@/lib/api-client';
import { APP_CHECK_FAILED_MESSAGE } from '@/lib/app-check-message';
import {
  transcriptionResponseSchema,
  type TranscriptionResponse,
} from '@/types/transcription';
import { extensionForAudioMime } from '@/lib/voice/media-recorder';

/** Vercel rewrite endpoint (`next.config.ts`) forwarding to `POST /api/transcribe`. */
export const TRANSCRIBE_ENDPOINT = '/api/py/transcribe';

/** Mirrors `backend_python/src/core/media_policy.py::MAX_AUDIO_SIZE` (5 MiB). */
export const MAX_AUDIO_BYTES = 5 * 1024 * 1024;

export const EMPTY_TRANSCRIPT_MESSAGE =
  'Nessun parlato rilevato. Riprova parlando vicino al microfono.';

export type VoiceClientErrorCode = 'AUDIO_EMPTY' | 'AUDIO_TOO_LARGE';

export class VoiceClientError extends Error {
  public readonly code: VoiceClientErrorCode;

  constructor(code: VoiceClientErrorCode, message: string) {
    super(message);
    this.name = 'VoiceClientError';
    this.code = code;
  }
}

interface StructuredApiError {
  code?: unknown;
  error_code?: unknown;
  message?: unknown;
  detail?: unknown;
  status?: unknown;
  status_code?: unknown;
}

const VERBATIM_BACKEND_ERROR_CODES = new Set<string>([
  'QUOTA_EXCEEDED',
  'GUEST_NETWORK_QUOTA_EXCEEDED',
  'QUOTA_UNAVAILABLE',
  'FEATURE_NOT_AVAILABLE',
  'AUDIO_TOO_LARGE',
  'AUDIO_EMPTY',
  'AUDIO_INVALID_FORMAT',
  'TRANSCRIPTION_TIMEOUT',
  'TRANSCRIPTION_FAILED',
  'RATE_LIMIT_EXCEEDED',
]);

/**
 * Returns true if the thrown error represents an intentional `AbortController` cancellation.
 */
export function isAbortError(error: unknown): boolean {
  if (!error || typeof error !== 'object') {
    return false;
  }
  return (error as { name?: unknown }).name === 'AbortError';
}

/**
 * Uploads an in-memory recorded audio Blob to `POST /api/py/transcribe` via
 * `fetchValidated` (inherits Firebase ID token, App Check retry/diagnosis, and
 * strict Zod response validation). Does not set `Content-Type` manually so the
 * browser emits the multipart boundary.
 */
export async function transcribeAudioBlob(
  blob: Blob,
  options?: { signal?: AbortSignal },
): Promise<TranscriptionResponse> {
  if (blob.size === 0) {
    throw new VoiceClientError(
      'AUDIO_EMPTY',
      'Nessun audio rilevato. Parla vicino al microfono e riprova.',
    );
  }

  if (blob.size > MAX_AUDIO_BYTES) {
    throw new VoiceClientError(
      'AUDIO_TOO_LARGE',
      'La registrazione supera il limite massimo consentito (5 MB). Prova con un messaggio più breve.',
    );
  }

  const extension = extensionForAudioMime(blob.type || 'audio/webm');
  const formData = new FormData();
  formData.append('file', blob, `voice.${extension}`);

  return fetchValidated(TRANSCRIBE_ENDPOINT, transcriptionResponseSchema, {
    method: 'POST',
    body: formData,
    signal: options?.signal,
  });
}

/**
 * Maps browser `getUserMedia` / `MediaRecorder` errors into actionable Italian
 * guidance (including iOS Safari and Android Chrome permission reset hints).
 */
export function mapMicrophoneError(error: unknown): string {
  const name =
    error && typeof error === 'object' && typeof (error as { name?: unknown }).name === 'string'
      ? (error as { name: string }).name
      : '';

  switch (name) {
    case 'NotAllowedError':
    case 'PermissionDeniedError':
    case 'SecurityError':
      return 'Accesso al microfono negato. Abilita il microfono per questo sito nelle impostazioni del browser (su iPhone: Impostazioni › Safari › Microfono; su Android: icona lucchetto nella barra degli indirizzi) e riprova.';
    case 'NotFoundError':
    case 'DevicesNotFoundError':
      return 'Nessun microfono trovato su questo dispositivo. Verifica che sia collegato e riprova.';
    case 'NotReadableError':
    case 'TrackStartError':
    case 'AbortError':
      return 'Il microfono è occupato da un’altra applicazione. Chiudila e riprova.';
    case 'NotSupportedError':
    case 'OverconstrainedError':
      return 'Il tuo browser non supporta la registrazione vocale. Puoi scrivere il messaggio nella casella di testo.';
    default:
      return 'Impossibile accedere al microfono. Verifica i permessi del browser o scrivi il messaggio.';
  }
}

/**
 * Maps backend `APIErrorResponse`, HTTP status codes, Zod errors, and network
 * failures from `/api/py/transcribe` into user-facing Italian messages.
 */
export function mapTranscriptionApiError(error: unknown): string {
  if (error instanceof VoiceClientError) {
    return error.message;
  }

  if (error instanceof TypeError) {
    return 'Connessione assente o instabile. Verifica la rete e riprova.';
  }

  const body =
    error && typeof error === 'object' ? (error as StructuredApiError) : undefined;
  const firebaseCode = typeof body?.code === 'string' ? body.code : undefined;
  const errorCode = typeof body?.error_code === 'string' ? body.error_code : undefined;
  const rawMessage = typeof body?.message === 'string' ? body.message.trim() : '';

  if (firebaseCode === 'auth/network-request-failed') {
    return 'Connessione assente o instabile. Verifica la rete e riprova.';
  }

  if (isRecentLoginRequired(errorCode, body?.detail)) {
    return 'Per sicurezza serve un accesso recente. Esci e accedi di nuovo.';
  }

  if (errorCode === 'APP_CHECK_FAILED') {
    return APP_CHECK_FAILED_MESSAGE;
  }

  if (errorCode && VERBATIM_BACKEND_ERROR_CODES.has(errorCode) && rawMessage) {
    return rawMessage;
  }

  if (
    errorCode === 'AUTH_MISSING' ||
    errorCode === 'AUTH_INVALID' ||
    errorCode === 'AUTH_EXPIRED'
  ) {
    return 'Sessione scaduta. Ricarica la pagina o accedi di nuovo per usare la dettatura vocale.';
  }

  if (errorCode === 'VALIDATION_ERROR') {
    return 'Risposta non valida dal servizio di trascrizione. Riprova.';
  }

  const status =
    typeof body?.status === 'number'
      ? body.status
      : typeof body?.status_code === 'number'
        ? body.status_code
        : undefined;

  if (status === 401) {
    return 'Sessione scaduta. Ricarica la pagina o accedi di nuovo per usare la dettatura vocale.';
  }
  if (status === 403) {
    return 'Operazione non consentita. Ricarica la pagina e riprova.';
  }
  if (status === 413) {
    return 'La registrazione supera il limite massimo consentito (5 MB). Prova con un messaggio più breve.';
  }
  if (status === 429) {
    return 'Hai inviato troppe richieste vocali in poco tempo. Attendi un minuto e riprova.';
  }
  if (status === 504) {
    return 'La trascrizione ha impiegato troppo tempo. Riprova con un messaggio più breve.';
  }
  if (status === 502 || status === 503) {
    return 'Trascrizione vocale momentaneamente non disponibile. Riprova tra poco o scrivi il messaggio.';
  }

  return 'Errore durante la trascrizione vocale. Riprova o scrivi il messaggio.';
}
