import { fetchValidated } from '@/lib/api-client';
import { APP_CHECK_FAILED_MESSAGE } from '@/lib/app-check-message';
import { transcriptionResponseSchema } from '@/types/transcription';
import {
  extensionForAudioMime,
  isVoiceRecordingSupported,
  selectSupportedAudioMimeType,
} from '@/lib/voice/media-recorder';
import {
  MAX_AUDIO_BYTES,
  TRANSCRIBE_ENDPOINT,
  VoiceClientError,
  isAbortError,
  mapMicrophoneError,
  mapTranscriptionApiError,
  transcribeAudioBlob,
} from '@/lib/voice/transcribe-api';

jest.mock('@/lib/api-client', () => {
  const actual = jest.requireActual('@/lib/api-client');
  return {
    ...actual,
    fetchValidated: jest.fn(),
  };
});

const mockFetchValidated = fetchValidated as jest.MockedFunction<typeof fetchValidated>;

describe('media-recorder helpers', () => {
  const originalMediaRecorder = globalThis.MediaRecorder;
  const originalMediaDevices = navigator.mediaDevices;

  afterEach(() => {
    Object.defineProperty(globalThis, 'MediaRecorder', {
      configurable: true,
      writable: true,
      value: originalMediaRecorder,
    });
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      writable: true,
      value: originalMediaDevices,
    });
  });

  it('prefers audio/webm;codecs=opus on Chrome-like browsers', () => {
    const isTypeSupported = jest.fn((mime: string) => mime === 'audio/webm;codecs=opus');
    Object.defineProperty(globalThis, 'MediaRecorder', {
      configurable: true,
      writable: true,
      value: Object.assign(jest.fn(), { isTypeSupported }),
    });

    expect(selectSupportedAudioMimeType()).toBe('audio/webm;codecs=opus');
  });

  it('falls back to audio/mp4 on iOS Safari when webm is unsupported', () => {
    const isTypeSupported = jest.fn((mime: string) => mime === 'audio/mp4');
    Object.defineProperty(globalThis, 'MediaRecorder', {
      configurable: true,
      writable: true,
      value: Object.assign(jest.fn(), { isTypeSupported }),
    });

    expect(selectSupportedAudioMimeType()).toBe('audio/mp4');
  });

  it('returns undefined when no preferred MIME is supported or MediaRecorder is missing', () => {
    Object.defineProperty(globalThis, 'MediaRecorder', {
      configurable: true,
      writable: true,
      value: Object.assign(jest.fn(), { isTypeSupported: () => false }),
    });
    expect(selectSupportedAudioMimeType()).toBeUndefined();

    Object.defineProperty(globalThis, 'MediaRecorder', {
      configurable: true,
      writable: true,
      value: undefined,
    });
    expect(selectSupportedAudioMimeType()).toBeUndefined();
  });

  it('detects voice recording support accurately', () => {
    Object.defineProperty(globalThis, 'MediaRecorder', {
      configurable: true,
      writable: true,
      value: jest.fn(),
    });
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      writable: true,
      value: { getUserMedia: jest.fn() },
    });
    expect(isVoiceRecordingSupported()).toBe(true);

    Object.defineProperty(globalThis, 'MediaRecorder', {
      configurable: true,
      writable: true,
      value: undefined,
    });
    expect(isVoiceRecordingSupported()).toBe(false);
  });

  it.each([
    ['audio/webm;codecs=opus', 'webm'],
    ['audio/webm', 'webm'],
    ['audio/mp4;codecs=mp4a.40.2', 'm4a'],
    ['audio/mp4', 'm4a'],
    ['audio/x-m4a', 'm4a'],
    ['audio/ogg;codecs=opus', 'ogg'],
    ['audio/wav', 'wav'],
    ['', 'webm'],
  ])('maps MIME %s to extension %s', (mime, ext) => {
    expect(extensionForAudioMime(mime)).toBe(ext);
  });
});

describe('transcribeAudioBlob', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('posts multipart FormData via fetchValidated without manual Content-Type', async () => {
    const response = { text: 'Rifare il bagno', duration_ms: 820, language: 'it-IT' };
    mockFetchValidated.mockResolvedValueOnce(response);

    const blob = new Blob([new Uint8Array([0x1a, 0x45, 0xdf, 0xa3])], {
      type: 'audio/webm;codecs=opus',
    });
    const controller = new AbortController();

    const result = await transcribeAudioBlob(blob, { signal: controller.signal });

    expect(result).toEqual(response);
    expect(mockFetchValidated).toHaveBeenCalledTimes(1);
    const [url, schema, options] = mockFetchValidated.mock.calls[0];
    expect(url).toBe(TRANSCRIBE_ENDPOINT);
    expect(schema).toBe(transcriptionResponseSchema);
    expect(options?.method).toBe('POST');
    expect(options?.signal).toBe(controller.signal);
    expect(options?.headers).toBeUndefined();
    expect(options?.body).toBeInstanceOf(FormData);

    const formData = options?.body as FormData;
    const uploaded = formData.get('file') as File | null;
    expect(uploaded).not.toBeNull();
    expect(uploaded?.name).toBe('voice.webm');
  });

  it('uses voice.m4a filename for iOS Safari audio/mp4 blobs', async () => {
    mockFetchValidated.mockResolvedValueOnce({ text: 'Ciao', duration_ms: 300, language: 'it-IT' });
    const blob = new Blob([new Uint8Array(32)], { type: 'audio/mp4' });

    await transcribeAudioBlob(blob);

    const formData = mockFetchValidated.mock.calls[0][2]?.body as FormData;
    const uploaded = formData.get('file') as File;
    expect(uploaded.name).toBe('voice.m4a');
  });

  it('rejects empty blobs client-side without calling the network', async () => {
    const empty = new Blob([], { type: 'audio/webm' });

    await expect(transcribeAudioBlob(empty)).rejects.toMatchObject({
      name: 'VoiceClientError',
      code: 'AUDIO_EMPTY',
    });
    expect(mockFetchValidated).not.toHaveBeenCalled();
  });

  it('rejects blobs larger than MAX_AUDIO_BYTES client-side without calling the network', async () => {
    const oversized = new Blob([new Uint8Array(MAX_AUDIO_BYTES + 1)], { type: 'audio/webm' });

    await expect(transcribeAudioBlob(oversized)).rejects.toMatchObject({
      name: 'VoiceClientError',
      code: 'AUDIO_TOO_LARGE',
    });
    expect(mockFetchValidated).not.toHaveBeenCalled();
  });
});

describe('error mappers', () => {
  it('identifies AbortError instances and DOMException-like objects', () => {
    const domAbort = Object.assign(new Error('Aborted'), { name: 'AbortError' });
    expect(isAbortError(domAbort)).toBe(true);
    expect(isAbortError({ name: 'AbortError' })).toBe(true);
    expect(isAbortError(new Error('Other'))).toBe(false);
    expect(isAbortError(null)).toBe(false);
  });

  it('maps microphone permission and hardware errors to actionable Italian messages', () => {
    const denied = mapMicrophoneError(Object.assign(new Error('denied'), { name: 'NotAllowedError' }));
    expect(denied).toMatch(/microfono/i);
    expect(denied).toMatch(/iPhone|Safari/i);
    expect(denied).toMatch(/Android/i);

    const notFound = mapMicrophoneError(Object.assign(new Error('none'), { name: 'NotFoundError' }));
    expect(notFound).toMatch(/Nessun microfono/i);

    const busy = mapMicrophoneError(Object.assign(new Error('busy'), { name: 'NotReadableError' }));
    expect(busy).toMatch(/occupato|altra applicazione/i);

    const unsupported = mapMicrophoneError(Object.assign(new Error('no'), { name: 'NotSupportedError' }));
    expect(unsupported).toMatch(/non supporta/i);
  });

  it('maps backend APIErrorResponse codes verbatim when message is provided', () => {
    expect(
      mapTranscriptionApiError({
        error_code: 'QUOTA_EXCEEDED',
        message: 'Limite giornaliero di dettature vocali raggiunto.',
      }),
    ).toBe('Limite giornaliero di dettature vocali raggiunto.');

    expect(
      mapTranscriptionApiError({
        error_code: 'QUOTA_UNAVAILABLE',
        message: 'Servizio temporaneamente non disponibile.',
      }),
    ).toBe('Servizio temporaneamente non disponibile.');

    expect(
      mapTranscriptionApiError({
        error_code: 'FEATURE_NOT_AVAILABLE',
        message: 'Funzionalità non disponibile.',
      }),
    ).toBe('Funzionalità non disponibile.');

    expect(
      mapTranscriptionApiError({
        error_code: 'TRANSCRIPTION_TIMEOUT',
        message: 'La trascrizione ha impiegato troppo tempo.',
      }),
    ).toBe('La trascrizione ha impiegato troppo tempo.');

    expect(
      mapTranscriptionApiError({
        error_code: 'AUDIO_TOO_LARGE',
        message: 'La registrazione supera il limite massimo consentito (5 MB).',
      }),
    ).toBe('La registrazione supera il limite massimo consentito (5 MB).');

    expect(
      mapTranscriptionApiError({
        error_code: 'AUDIO_EMPTY',
        message: 'Nessun audio rilevato.',
      }),
    ).toBe('Nessun audio rilevato.');
  });

  it('maps APP_CHECK_FAILED to shared APP_CHECK_FAILED_MESSAGE', () => {
    expect(mapTranscriptionApiError({ error_code: 'APP_CHECK_FAILED', message: 'raw' })).toBe(
      APP_CHECK_FAILED_MESSAGE,
    );
  });

  it('maps VoiceClientError, HTTP statuses, and network TypeError cleanly', () => {
    expect(mapTranscriptionApiError(new VoiceClientError('AUDIO_EMPTY', 'Audio vuoto'))).toBe('Audio vuoto');
    expect(mapTranscriptionApiError({ status: 401, message: 'Network response was not ok' })).toMatch(
      /Sessione scaduta/i,
    );
    expect(mapTranscriptionApiError({ status: 413, message: 'Network response was not ok' })).toMatch(
      /5 MB/i,
    );
    expect(mapTranscriptionApiError({ status: 429, message: 'Network response was not ok' })).toMatch(
      /troppe richieste/i,
    );
    expect(mapTranscriptionApiError({ status: 504, message: 'Network response was not ok' })).toMatch(
      /troppo tempo/i,
    );
    expect(mapTranscriptionApiError(new TypeError('Failed to fetch'))).toMatch(/Connessione/i);
  });

  it('never leaks raw English/internal Firebase, JSON, or 500 error strings to users', () => {
    const firebaseNetworkErr = Object.assign(
      new Error('Firebase: Error (auth/network-request-failed).'),
      { code: 'auth/network-request-failed' },
    );
    expect(mapTranscriptionApiError(firebaseNetworkErr)).toMatch(/Connessione/i);

    const firebaseGenericErr = Object.assign(
      new Error('Firebase: Error (auth/operation-not-allowed).'),
      { code: 'auth/operation-not-allowed' },
    );
    expect(mapTranscriptionApiError(firebaseGenericErr)).toBe(
      'Errore durante la trascrizione vocale. Riprova o scrivi il messaggio.',
    );

    const syntaxErr = new SyntaxError("Unexpected token '<', \"<html>\" is not valid JSON");
    expect(mapTranscriptionApiError(syntaxErr)).toBe(
      'Errore durante la trascrizione vocale. Riprova o scrivi il messaggio.',
    );

    expect(
      mapTranscriptionApiError({
        error_code: 'INTERNAL_ERROR',
        message: 'An unexpected error occurred.',
        status: 500,
      }),
    ).toBe('Errore durante la trascrizione vocale. Riprova o scrivi il messaggio.');
  });
});
