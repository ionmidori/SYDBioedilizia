'use client';

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { useAuth } from '@/hooks/useAuth';
import {
  isVoiceRecordingSupported,
  selectSupportedAudioMimeType,
} from '@/lib/voice/media-recorder';
import {
  EMPTY_TRANSCRIPT_MESSAGE,
  isAbortError,
  mapMicrophoneError,
  mapTranscriptionApiError,
  transcribeAudioBlob,
} from '@/lib/voice/transcribe-api';

/** Confirmed maximum recording duration (Decision D3). */
export const DEFAULT_MAX_RECORDING_SECONDS = 60;

/** Final countdown warning window in seconds (Decision D3). */
export const COUNTDOWN_WARNING_SECONDS = 15;

const RECORDER_TIMESLICE_MS = 1000;
const AUDIO_BITS_PER_SECOND = 64_000;

const subscribeNoop = () => () => { };
const getServerVoiceSupport = () => false;

export type VoiceDictationStatus =
  | 'idle'
  | 'requesting'
  | 'recording'
  | 'transcribing'
  | 'error';

export interface UseVoiceDictationOptions {
  maxSeconds?: number;
  onTranscript: (text: string) => void;
  disabled?: boolean;
}

export interface UseVoiceDictationResult {
  status: VoiceDictationStatus;
  isSupported: boolean;
  elapsedSeconds: number;
  remainingSeconds: number;
  error: string | null;
  start: () => Promise<void>;
  stop: () => void;
  cancel: () => void;
  clearError: () => void;
}

function stopStreamTracks(stream: MediaStream | null): void {
  if (!stream) return;
  for (const track of stream.getTracks()) {
    try {
      track.stop();
    } catch {
      // Ignore errors from already-ended tracks.
    }
  }
}

function createMediaRecorder(
  stream: MediaStream,
  mimeType: string | undefined,
): { recorder: MediaRecorder; mimeHint: string | undefined } {
  const options: MediaRecorderOptions = { audioBitsPerSecond: AUDIO_BITS_PER_SECOND };
  if (mimeType) {
    options.mimeType = mimeType;
  }

  try {
    return { recorder: new MediaRecorder(stream, options), mimeHint: mimeType };
  } catch (err) {
    const isNotSupported =
      err instanceof Error && err.name === 'NotSupportedError';
    if (!isNotSupported) {
      throw err;
    }
    if (mimeType) {
      try {
        return { recorder: new MediaRecorder(stream, { mimeType }), mimeHint: mimeType };
      } catch {
        return { recorder: new MediaRecorder(stream), mimeHint: undefined };
      }
    }
    return { recorder: new MediaRecorder(stream), mimeHint: undefined };
  }
}

/**
 * Push-to-talk voice dictation state machine (`idle -> requesting -> recording -> transcribing -> idle`).
 *
 * Guarantees:
 * - Audio lives strictly in RAM (`Blob[]`) and is discarded immediately after POST.
 * - All `MediaStreamTrack`s, timers, and in-flight requests are cleaned up on stop,
 *   cancel, or unmount — including when `getUserMedia` resolves after unmount/cancel.
 * - Guests without a Firebase user automatically sign in anonymously before POST (D2).
 */
export function useVoiceDictation(
  options: UseVoiceDictationOptions,
): UseVoiceDictationResult {
  const {
    maxSeconds = DEFAULT_MAX_RECORDING_SECONDS,
    onTranscript,
    disabled = false,
  } = options;

  const { user, signInAnonymously } = useAuth();

  const isSupported = useSyncExternalStore(
    subscribeNoop,
    isVoiceRecordingSupported,
    getServerVoiceSupport,
  );
  const [status, setStatus] = useState<VoiceDictationStatus>('idle');
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const isMountedRef = useRef(true);
  const statusRef = useRef<VoiceDictationStatus>('idle');
  const sessionTokenRef = useRef(0);
  const elapsedRef = useRef(0);
  const streamRef = useRef<MediaStream | null>(null);
  const trackEndedCleanupRef = useRef<(() => void) | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const abortControllerRef = useRef<AbortController | null>(null);

  const onTranscriptRef = useRef(onTranscript);
  const userRef = useRef(user);
  const signInAnonymouslyRef = useRef(signInAnonymously);
  const maxSecondsRef = useRef(maxSeconds);

  useEffect(() => {
    onTranscriptRef.current = onTranscript;
  }, [onTranscript]);

  useEffect(() => {
    userRef.current = user;
  }, [user]);

  useEffect(() => {
    signInAnonymouslyRef.current = signInAnonymously;
  }, [signInAnonymously]);

  useEffect(() => {
    maxSecondsRef.current = maxSeconds;
  }, [maxSeconds]);

  const updateStatus = useCallback((next: VoiceDictationStatus) => {
    statusRef.current = next;
    if (isMountedRef.current) {
      setStatus(next);
    }
  }, []);

  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const releaseMediaResources = useCallback(() => {
    clearTimer();
    const detachTrackListeners = trackEndedCleanupRef.current;
    trackEndedCleanupRef.current = null;
    detachTrackListeners?.();
    const stream = streamRef.current;
    streamRef.current = null;
    stopStreamTracks(stream);
  }, [clearTimer]);

  const stopRecorderSilently = useCallback(() => {
    const recorder = recorderRef.current;
    recorderRef.current = null;
    if (recorder) {
      recorder.ondataavailable = null;
      recorder.onstop = null;
      recorder.onerror = null;
      if (recorder.state !== 'inactive') {
        try {
          recorder.stop();
        } catch {
          // Ignore recorder stop race if already stopped by browser.
        }
      }
    }
  }, []);

  const finalizeTranscription = useCallback(
    async (blob: Blob, session: number) => {
      updateStatus('transcribing');
      const controller = new AbortController();
      abortControllerRef.current = controller;

      try {
        // Decision D2: voice dictation is open to everyone; guests without a
        // Firebase session yet acquire an anonymous token before POST.
        if (!userRef.current) {
          await signInAnonymouslyRef.current();
        }

        if (
          !isMountedRef.current ||
          sessionTokenRef.current !== session ||
          controller.signal.aborted
        ) {
          return;
        }

        const response = await transcribeAudioBlob(blob, {
          signal: controller.signal,
        });

        if (
          !isMountedRef.current ||
          sessionTokenRef.current !== session ||
          controller.signal.aborted
        ) {
          return;
        }

        const transcript = response.text.trim();
        elapsedRef.current = 0;
        if (isMountedRef.current) {
          setElapsedSeconds(0);
        }

        if (!transcript) {
          if (isMountedRef.current) {
            setError(EMPTY_TRANSCRIPT_MESSAGE);
          }
          updateStatus('error');
          return;
        }

        if (isMountedRef.current) {
          setError(null);
        }
        updateStatus('idle');
        onTranscriptRef.current(transcript);
      } catch (err) {
        if (
          !isMountedRef.current ||
          sessionTokenRef.current !== session ||
          controller.signal.aborted ||
          isAbortError(err)
        ) {
          return;
        }

        elapsedRef.current = 0;
        if (isMountedRef.current) {
          setElapsedSeconds(0);
          setError(mapTranscriptionApiError(err));
        }
        updateStatus('error');
      } finally {
        if (abortControllerRef.current === controller) {
          abortControllerRef.current = null;
        }
      }
    },
    [updateStatus],
  );

  const stop = useCallback(() => {
    if (statusRef.current !== 'recording') {
      return;
    }
    clearTimer();
    const recorder = recorderRef.current;
    if (recorder && recorder.state !== 'inactive') {
      // Transition synchronously before recorder.stop() so rapid double-taps
      // cannot re-enter while waiting for the browser's async `onstop` event.
      updateStatus('transcribing');
      try {
        recorder.stop();
      } catch {
        recorderRef.current = null;
        chunksRef.current = [];
        releaseMediaResources();
        elapsedRef.current = 0;
        if (isMountedRef.current) {
          setElapsedSeconds(0);
          setError('Errore durante la registrazione audio. Riprova.');
        }
        updateStatus('error');
      }
    } else {
      releaseMediaResources();
      updateStatus('idle');
    }
  }, [clearTimer, releaseMediaResources, updateStatus]);

  const cancel = useCallback(() => {
    sessionTokenRef.current += 1;
    clearTimer();

    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }

    stopRecorderSilently();
    releaseMediaResources();
    chunksRef.current = [];
    elapsedRef.current = 0;

    if (isMountedRef.current) {
      setElapsedSeconds(0);
      setError(null);
    }
    updateStatus('idle');
  }, [clearTimer, releaseMediaResources, stopRecorderSilently, updateStatus]);

  const clearError = useCallback(() => {
    if (isMountedRef.current) {
      setError(null);
    }
    if (statusRef.current === 'error') {
      updateStatus('idle');
    }
  }, [updateStatus]);

  const start = useCallback(async () => {
    if (disabled || !isVoiceRecordingSupported()) {
      return;
    }

    // Idempotent guard against rapid double-clicks during active states.
    if (
      statusRef.current === 'requesting' ||
      statusRef.current === 'recording' ||
      statusRef.current === 'transcribing'
    ) {
      return;
    }

    sessionTokenRef.current += 1;
    const session = sessionTokenRef.current;

    elapsedRef.current = 0;
    if (isMountedRef.current) {
      setElapsedSeconds(0);
      setError(null);
    }
    updateStatus('requesting');

    let stream: MediaStream | null = null;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });

      // Cancelled or unmounted while waiting for the browser permission prompt:
      // release the acquired microphone stream immediately.
      if (!isMountedRef.current || sessionTokenRef.current !== session) {
        stopStreamTracks(stream);
        return;
      }

      streamRef.current = stream;
      chunksRef.current = [];

      const selectedMime = selectSupportedAudioMimeType();
      const { recorder, mimeHint } = createMediaRecorder(stream, selectedMime);
      recorderRef.current = recorder;

      recorder.ondataavailable = (event: BlobEvent) => {
        if (event.data && event.data.size > 0) {
          chunksRef.current.push(event.data);
        }
      };

      recorder.onerror = () => {
        if (sessionTokenRef.current !== session) return;
        recorderRef.current = null;
        chunksRef.current = [];
        releaseMediaResources();
        elapsedRef.current = 0;
        if (isMountedRef.current) {
          setElapsedSeconds(0);
          setError('Errore durante la registrazione audio. Riprova.');
        }
        updateStatus('error');
      };

      recorder.onstop = () => {
        recorderRef.current = null;
        releaseMediaResources();

        if (!isMountedRef.current || sessionTokenRef.current !== session) {
          chunksRef.current = [];
          return;
        }

        const chunks = chunksRef.current;
        chunksRef.current = [];
        const effectiveMime =
          recorder.mimeType || chunks[0]?.type || mimeHint || 'audio/webm';
        const blob = new Blob(chunks, { type: effectiveMime });

        void finalizeTranscription(blob, session);
      };

      recorder.start(RECORDER_TIMESLICE_MS);
      updateStatus('recording');

      // Stop cleanly if the OS revokes the microphone mid-recording (incoming call,
      // screen lock, Bluetooth disconnect) without waiting for the 60s timeout.
      const tracks = stream.getTracks();
      const handleTrackEnded = () => {
        if (sessionTokenRef.current !== session || statusRef.current !== 'recording') {
          return;
        }
        stop();
      };
      for (const track of tracks) {
        track.addEventListener?.('ended', handleTrackEnded);
      }
      trackEndedCleanupRef.current = () => {
        for (const track of tracks) {
          track.removeEventListener?.('ended', handleTrackEnded);
        }
      };

      timerRef.current = setInterval(() => {
        if (!isMountedRef.current || sessionTokenRef.current !== session) {
          clearTimer();
          return;
        }
        const nextElapsed = elapsedRef.current + 1;
        elapsedRef.current = nextElapsed;
        setElapsedSeconds(nextElapsed);

        if (nextElapsed >= maxSecondsRef.current) {
          stop();
        }
      }, 1000);
    } catch (err) {
      stopStreamTracks(stream);
      streamRef.current = null;
      recorderRef.current = null;
      chunksRef.current = [];
      clearTimer();

      if (!isMountedRef.current || sessionTokenRef.current !== session) {
        return;
      }

      elapsedRef.current = 0;
      setElapsedSeconds(0);
      setError(mapMicrophoneError(err));
      updateStatus('error');
    }
  }, [clearTimer, disabled, finalizeTranscription, releaseMediaResources, stop, updateStatus]);

  // Guaranteed cleanup on unmount
  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      sessionTokenRef.current += 1;
      clearTimer();
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
        abortControllerRef.current = null;
      }
      stopRecorderSilently();
      releaseMediaResources();
      chunksRef.current = [];
    };
  }, [clearTimer, releaseMediaResources, stopRecorderSilently]);

  const remainingSeconds = Math.max(0, maxSeconds - elapsedSeconds);

  return {
    status,
    isSupported,
    elapsedSeconds,
    remainingSeconds,
    error,
    start,
    stop,
    cancel,
    clearError,
  };
}
