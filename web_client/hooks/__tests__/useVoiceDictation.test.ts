import { renderHook, act } from '@testing-library/react';
import { useVoiceDictation } from '@/hooks/useVoiceDictation';
import { useAuth } from '@/hooks/useAuth';
import {
  EMPTY_TRANSCRIPT_MESSAGE,
  transcribeAudioBlob,
} from '@/lib/voice/transcribe-api';

jest.mock('@/hooks/useAuth', () => ({
  useAuth: jest.fn(),
}));

jest.mock('@/lib/voice/transcribe-api', () => {
  const actual = jest.requireActual('@/lib/voice/transcribe-api');
  return {
    ...actual,
    transcribeAudioBlob: jest.fn(),
  };
});

const mockUseAuth = useAuth as jest.MockedFunction<typeof useAuth>;
const mockTranscribeAudioBlob = transcribeAudioBlob as jest.MockedFunction<typeof transcribeAudioBlob>;

class MockMediaRecorder {
  static instances: MockMediaRecorder[] = [];
  static isTypeSupported = jest.fn((mime: string) => mime === 'audio/webm;codecs=opus');

  public state: 'inactive' | 'recording' | 'paused' = 'inactive';
  public mimeType: string;
  public ondataavailable: ((event: { data: Blob }) => void) | null = null;
  public onstop: (() => void) | null = null;
  public onerror: ((event: Event) => void) | null = null;

  public start = jest.fn(() => {
    this.state = 'recording';
  });

  public stop = jest.fn(() => {
    if (this.state === 'inactive') return;
    this.state = 'inactive';
    if (this.ondataavailable) {
      this.ondataavailable({
        data: new Blob([new Uint8Array([0x1a, 0x45, 0xdf, 0xa3, 0x01, 0x02])], {
          type: this.mimeType,
        }),
      });
    }
    if (this.onstop) {
      this.onstop();
    }
  });

  constructor(
    public readonly stream: MediaStream,
    public readonly options?: MediaRecorderOptions,
  ) {
    this.mimeType = options?.mimeType ?? 'audio/webm';
    MockMediaRecorder.instances.push(this);
  }
}

function createMockStream() {
  const listeners = new Map<string, Set<() => void>>();
  const track = {
    stop: jest.fn(),
    addEventListener: jest.fn((event: string, fn: () => void) => {
      if (!listeners.has(event)) listeners.set(event, new Set());
      listeners.get(event)!.add(fn);
    }),
    removeEventListener: jest.fn((event: string, fn: () => void) => {
      listeners.get(event)?.delete(fn);
    }),
    dispatchEnded: () => {
      listeners.get('ended')?.forEach((fn) => fn());
    },
  };
  const stream = {
    getTracks: () => [track],
  } as unknown as MediaStream;
  return { stream, track };
}

describe('useVoiceDictation', () => {
  const originalMediaRecorder = globalThis.MediaRecorder;
  const originalMediaDevices = navigator.mediaDevices;
  let mockGetUserMedia: jest.Mock;
  let mockSignInAnonymously: jest.Mock;

  beforeEach(() => {
    jest.useFakeTimers();
    jest.clearAllMocks();
    MockMediaRecorder.instances = [];
    MockMediaRecorder.isTypeSupported.mockImplementation((mime: string) => mime === 'audio/webm;codecs=opus');

    mockGetUserMedia = jest.fn();
    mockSignInAnonymously = jest.fn().mockResolvedValue(undefined);

    Object.defineProperty(globalThis, 'MediaRecorder', {
      configurable: true,
      writable: true,
      value: MockMediaRecorder,
    });
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      writable: true,
      value: { getUserMedia: mockGetUserMedia },
    });

    mockUseAuth.mockReturnValue({
      user: { uid: 'u-1', isAnonymous: false } as never,
      loading: false,
      isInitialized: true,
      idToken: 'tok',
      error: null,
      isAnonymous: false,
      isAdmin: false,
      signInAnonymously: mockSignInAnonymously,
      loginWithGoogle: jest.fn(),
      logout: jest.fn(),
      refreshToken: jest.fn(),
      refreshUser: jest.fn(),
    });
  });

  afterEach(() => {
    jest.useRealTimers();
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

  it('completes full flow: idle -> requesting -> recording -> stop -> transcribing -> onTranscript -> idle', async () => {
    const { stream, track } = createMockStream();
    mockGetUserMedia.mockResolvedValueOnce(stream);

    let resolveApi!: (val: { text: string; duration_ms: number; language: string }) => void;
    mockTranscribeAudioBlob.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveApi = resolve;
        }),
    );

    const onTranscript = jest.fn();
    const { result } = renderHook(() => useVoiceDictation({ onTranscript }));

    expect(result.current.isSupported).toBe(true);
    expect(result.current.status).toBe('idle');
    expect(result.current.remainingSeconds).toBe(60);

    await act(async () => {
      await result.current.start();
    });

    expect(result.current.status).toBe('recording');
    expect(MockMediaRecorder.instances).toHaveLength(1);
    expect(MockMediaRecorder.instances[0].start).toHaveBeenCalledWith(1000);

    act(() => {
      result.current.stop();
    });

    expect(result.current.status).toBe('transcribing');
    expect(track.stop).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveApi({ text: '  Rifare il bagno  ', duration_ms: 900, language: 'it-IT' });
      await Promise.resolve();
    });

    expect(onTranscript).toHaveBeenCalledTimes(1);
    expect(onTranscript).toHaveBeenCalledWith('Rifare il bagno');
    expect(result.current.status).toBe('idle');
    expect(result.current.elapsedSeconds).toBe(0);
    expect(result.current.error).toBeNull();
    expect(mockSignInAnonymously).not.toHaveBeenCalled();
  });

  it('signs in anonymously before POST when guest has no Firebase user yet (D2)', async () => {
    const { stream } = createMockStream();
    mockGetUserMedia.mockResolvedValueOnce(stream);
    mockUseAuth.mockReturnValue({
      user: null,
      loading: false,
      isInitialized: true,
      idToken: null,
      error: null,
      isAnonymous: false,
      isAdmin: false,
      signInAnonymously: mockSignInAnonymously,
      loginWithGoogle: jest.fn(),
      logout: jest.fn(),
      refreshToken: jest.fn(),
      refreshUser: jest.fn(),
    });
    mockTranscribeAudioBlob.mockResolvedValueOnce({
      text: 'Preventivo cucina',
      duration_ms: 400,
      language: 'it-IT',
    });

    const onTranscript = jest.fn();
    const { result } = renderHook(() => useVoiceDictation({ onTranscript }));

    await act(async () => {
      await result.current.start();
    });

    await act(async () => {
      result.current.stop();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(mockSignInAnonymously).toHaveBeenCalledTimes(1);
    expect(mockTranscribeAudioBlob).toHaveBeenCalledTimes(1);
    expect(onTranscript).toHaveBeenCalledWith('Preventivo cucina');
  });

  it('counts down and automatically stops recording at maxSeconds (60s)', async () => {
    const { stream, track } = createMockStream();
    mockGetUserMedia.mockResolvedValueOnce(stream);
    mockTranscribeAudioBlob.mockResolvedValueOnce({
      text: 'Messaggio lungo',
      duration_ms: 1200,
      language: 'it-IT',
    });

    const onTranscript = jest.fn();
    const { result } = renderHook(() => useVoiceDictation({ onTranscript }));

    await act(async () => {
      await result.current.start();
    });

    act(() => {
      jest.advanceTimersByTime(45_000);
    });
    expect(result.current.elapsedSeconds).toBe(45);
    expect(result.current.remainingSeconds).toBe(15);
    expect(result.current.status).toBe('recording');

    await act(async () => {
      jest.advanceTimersByTime(15_000);
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(track.stop).toHaveBeenCalledTimes(1);
    expect(mockTranscribeAudioBlob).toHaveBeenCalledTimes(1);
    expect(onTranscript).toHaveBeenCalledWith('Messaggio lungo');
    expect(result.current.status).toBe('idle');
  });

  it('cancels during recording: stops tracks, skips API call, and returns to idle', async () => {
    const { stream, track } = createMockStream();
    mockGetUserMedia.mockResolvedValueOnce(stream);

    const onTranscript = jest.fn();
    const { result } = renderHook(() => useVoiceDictation({ onTranscript }));

    await act(async () => {
      await result.current.start();
    });

    act(() => {
      result.current.cancel();
    });

    expect(track.stop).toHaveBeenCalledTimes(1);
    expect(mockTranscribeAudioBlob).not.toHaveBeenCalled();
    expect(onTranscript).not.toHaveBeenCalled();
    expect(result.current.status).toBe('idle');
    expect(result.current.elapsedSeconds).toBe(0);
  });

  it('cancels during transcribing: aborts fetch, ignores AbortError, and never calls onTranscript', async () => {
    const { stream } = createMockStream();
    mockGetUserMedia.mockResolvedValueOnce(stream);

    let capturedSignal: AbortSignal | undefined;
    mockTranscribeAudioBlob.mockImplementationOnce(
      (_blob, opts) =>
        new Promise((_resolve, reject) => {
          capturedSignal = opts?.signal;
          opts?.signal?.addEventListener('abort', () => {
            reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }));
          });
        }),
    );

    const onTranscript = jest.fn();
    const { result } = renderHook(() => useVoiceDictation({ onTranscript }));

    await act(async () => {
      await result.current.start();
    });

    act(() => {
      result.current.stop();
    });
    expect(result.current.status).toBe('transcribing');

    await act(async () => {
      result.current.cancel();
      await Promise.resolve();
    });

    expect(capturedSignal?.aborted).toBe(true);
    expect(onTranscript).not.toHaveBeenCalled();
    expect(result.current.status).toBe('idle');
    expect(result.current.error).toBeNull();
  });

  it('releases tracks and aborts in-flight request on unmount', async () => {
    const { stream, track } = createMockStream();
    let resolveMedia!: (s: MediaStream) => void;
    mockGetUserMedia.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveMedia = resolve;
        }),
    );

    const onTranscript = jest.fn();
    const { result, unmount } = renderHook(() => useVoiceDictation({ onTranscript }));

    act(() => {
      void result.current.start();
    });

    // Unmount while getUserMedia is still pending
    unmount();

    await act(async () => {
      resolveMedia(stream);
      await Promise.resolve();
    });

    // Stream obtained after unmount must be stopped immediately
    expect(track.stop).toHaveBeenCalledTimes(1);
    expect(onTranscript).not.toHaveBeenCalled();
  });

  it('transitions to error with Italian guidance when microphone permission is denied', async () => {
    mockGetUserMedia.mockRejectedValueOnce(
      Object.assign(new Error('Permission denied'), { name: 'NotAllowedError' }),
    );

    const onTranscript = jest.fn();
    const { result } = renderHook(() => useVoiceDictation({ onTranscript }));

    await act(async () => {
      await result.current.start();
    });

    expect(result.current.status).toBe('error');
    expect(result.current.error).toMatch(/microfono/i);
    expect(onTranscript).not.toHaveBeenCalled();

    act(() => {
      result.current.clearError();
    });
    expect(result.current.status).toBe('idle');
    expect(result.current.error).toBeNull();
  });

  it('handles silent audio (empty text response) without polluting the textarea', async () => {
    const { stream } = createMockStream();
    mockGetUserMedia.mockResolvedValueOnce(stream);
    mockTranscribeAudioBlob.mockResolvedValueOnce({
      text: '   ',
      duration_ms: 210,
      language: 'it-IT',
    });

    const onTranscript = jest.fn();
    const { result } = renderHook(() => useVoiceDictation({ onTranscript }));

    await act(async () => {
      await result.current.start();
    });

    await act(async () => {
      result.current.stop();
      await Promise.resolve();
    });

    expect(onTranscript).not.toHaveBeenCalled();
    expect(result.current.status).toBe('error');
    expect(result.current.error).toBe(EMPTY_TRANSCRIPT_MESSAGE);
  });

  it('ignores rapid double-click on start while requesting or recording', async () => {
    const { stream } = createMockStream();
    let resolveMedia!: (s: MediaStream) => void;
    mockGetUserMedia.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveMedia = resolve;
        }),
    );

    const { result } = renderHook(() => useVoiceDictation({ onTranscript: jest.fn() }));

    act(() => {
      void result.current.start();
      void result.current.start();
    });

    expect(mockGetUserMedia).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveMedia(stream);
      await Promise.resolve();
    });

    await act(async () => {
      await result.current.start();
    });

    expect(mockGetUserMedia).toHaveBeenCalledTimes(1);
    expect(MockMediaRecorder.instances).toHaveLength(1);
  });

  it('handles double-tap on stop safely when MediaRecorder.onstop fires asynchronously', async () => {
    const { stream, track } = createMockStream();
    mockGetUserMedia.mockResolvedValueOnce(stream);
    mockTranscribeAudioBlob.mockResolvedValueOnce({
      text: 'Testo registrato',
      duration_ms: 300,
      language: 'it-IT',
    });

    const onTranscript = jest.fn();
    const { result } = renderHook(() => useVoiceDictation({ onTranscript }));

    await act(async () => {
      await result.current.start();
    });

    const recorder = MockMediaRecorder.instances[0];
    let fireAsyncStop!: () => void;
    recorder.stop.mockImplementation(() => {
      if (recorder.state === 'inactive') return;
      recorder.state = 'inactive';
      fireAsyncStop = () => {
        recorder.ondataavailable?.({
          data: new Blob([new Uint8Array([0x1a, 0x45, 0xdf, 0xa3, 0x01, 0x02])], {
            type: 'audio/webm',
          }),
        });
        recorder.onstop?.();
      };
    });

    act(() => {
      result.current.stop();
      result.current.stop();
    });

    // Must remain in transcribing (never flash back to idle) while waiting for async onstop.
    expect(result.current.status).toBe('transcribing');
    expect(recorder.stop).toHaveBeenCalledTimes(1);

    await act(async () => {
      fireAsyncStop();
      await Promise.resolve();
    });

    expect(mockTranscribeAudioBlob).toHaveBeenCalledTimes(1);
    expect(onTranscript).toHaveBeenCalledWith('Testo registrato');
    expect(track.stop).toHaveBeenCalledTimes(1);
    expect(result.current.status).toBe('idle');
  });

  it('recovers to error status if recorder.stop throws during auto-stop at maxSeconds', async () => {
    const { stream, track } = createMockStream();
    mockGetUserMedia.mockResolvedValueOnce(stream);

    const { result } = renderHook(() =>
      useVoiceDictation({ maxSeconds: 3, onTranscript: jest.fn() }),
    );

    await act(async () => {
      await result.current.start();
    });

    const recorder = MockMediaRecorder.instances[0];
    recorder.stop.mockImplementation(() => {
      throw new Error('InvalidStateError');
    });

    act(() => {
      jest.advanceTimersByTime(3000);
    });

    expect(track.stop).toHaveBeenCalledTimes(1);
    expect(result.current.status).toBe('error');
    expect(result.current.error).toMatch(/Errore durante la registrazione/i);
  });

  it('prefers actual chunk MIME over rejected hint when MediaRecorder falls back to default', async () => {
    const { stream } = createMockStream();
    mockGetUserMedia.mockResolvedValueOnce(stream);
    mockTranscribeAudioBlob.mockResolvedValueOnce({
      text: 'Audio MP4',
      duration_ms: 200,
      language: 'it-IT',
    });

    class FallbackMediaRecorder {
      static isTypeSupported = jest.fn((mime: string) => mime === 'audio/webm;codecs=opus');
      public state: 'inactive' | 'recording' = 'inactive';
      public mimeType = '';
      public ondataavailable: ((event: { data: Blob }) => void) | null = null;
      public onstop: (() => void) | null = null;
      public onerror: ((event: Event) => void) | null = null;

      constructor(_stream: MediaStream, options?: MediaRecorderOptions) {
        if (options?.mimeType) {
          throw Object.assign(new Error('Unsupported'), { name: 'NotSupportedError' });
        }
      }

      start() {
        this.state = 'recording';
      }

      stop() {
        this.state = 'inactive';
        this.ondataavailable?.({
          data: new Blob([new Uint8Array([0x00, 0x00, 0x00, 0x18, 0x66, 0x74, 0x79, 0x70])], {
            type: 'audio/mp4',
          }),
        });
        this.onstop?.();
      }
    }

    Object.defineProperty(globalThis, 'MediaRecorder', {
      configurable: true,
      writable: true,
      value: FallbackMediaRecorder,
    });

    const onTranscript = jest.fn();
    const { result } = renderHook(() => useVoiceDictation({ onTranscript }));

    await act(async () => {
      await result.current.start();
    });

    await act(async () => {
      result.current.stop();
      await Promise.resolve();
    });

    const uploadedBlob = mockTranscribeAudioBlob.mock.calls[0][0];
    expect(uploadedBlob.type).toBe('audio/mp4');
    expect(onTranscript).toHaveBeenCalledWith('Audio MP4');
  });

  it('stops cleanly and transcribes when OS revokes microphone track mid-recording', async () => {
    const { stream, track } = createMockStream();
    mockGetUserMedia.mockResolvedValueOnce(stream);
    mockTranscribeAudioBlob.mockResolvedValueOnce({
      text: 'Prima della chiamata',
      duration_ms: 180,
      language: 'it-IT',
    });

    const onTranscript = jest.fn();
    const { result } = renderHook(() => useVoiceDictation({ onTranscript }));

    await act(async () => {
      await result.current.start();
    });

    await act(async () => {
      track.dispatchEnded();
      await Promise.resolve();
    });

    expect(onTranscript).toHaveBeenCalledWith('Prima della chiamata');
    expect(result.current.status).toBe('idle');
    expect(track.removeEventListener).toHaveBeenCalledWith('ended', expect.any(Function));
  });
});
