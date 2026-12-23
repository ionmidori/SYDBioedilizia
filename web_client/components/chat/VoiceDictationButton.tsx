'use client';

import React, { useEffect } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import { Loader2, Mic, Square, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  COUNTDOWN_WARNING_SECONDS,
  type VoiceDictationStatus,
} from '@/hooks/useVoiceDictation';
import { triggerHaptic } from '@/lib/haptics';
import { M3Duration, M3Spring } from '@/lib/m3-motion';
import { cn } from '@/lib/utils';

export interface VoiceDictationButtonProps {
  status: VoiceDictationStatus;
  isSupported: boolean;
  elapsedSeconds: number;
  remainingSeconds: number;
  disabled?: boolean;
  onStart: () => void;
  onStop: () => void;
  onCancel: () => void;
}

function formatSeconds(totalSeconds: number): string {
  const safeSeconds = Math.max(0, Math.floor(totalSeconds));
  const minutes = Math.floor(safeSeconds / 60);
  const seconds = safeSeconds % 60;
  return `${minutes}:${String(seconds).padStart(2, '0')}`;
}

function getLiveAnnouncement(
  status: VoiceDictationStatus,
  remainingSeconds: number,
): string {
  switch (status) {
    case 'requesting':
      return 'Richiesta accesso al microfono…';
    case 'recording':
      if (remainingSeconds <= 0) {
        return 'Limite di registrazione raggiunto, trascrizione in corso…';
      }
      if (remainingSeconds <= 5) {
        return 'Ancora 5 secondi disponibili.';
      }
      if (remainingSeconds <= COUNTDOWN_WARNING_SECONDS) {
        return `Ancora ${COUNTDOWN_WARNING_SECONDS} secondi disponibili.`;
      }
      return 'Sto ascoltando…';
    case 'transcribing':
      return 'Trascrizione in corso…';
    case 'idle':
    case 'error':
      return '';
  }
}

const FOCUS_RING_CLASSES =
  'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring';

const TOUCH_TARGET_CLASSES =
  'w-11 h-11 sm:w-9 sm:h-9 touch-manipulation select-none';

/**
 * Push-to-talk microphone control for the chat composer.
 *
 * Follows M3 Expressive light-only semantic roles, WCAG 2.2 AA touch targets
 * (44x44px on mobile), reduced-motion preferences, Escape-to-cancel, and
 * polite screen-reader status announcements.
 */
export function VoiceDictationButton({
  status,
  isSupported,
  elapsedSeconds,
  remainingSeconds,
  disabled = false,
  onStart,
  onStop,
  onCancel,
}: VoiceDictationButtonProps): React.ReactElement | null {
  const reduceMotion = useReducedMotion() ?? false;
  const isCancellable =
    status === 'requesting' ||
    status === 'recording' ||
    status === 'transcribing';

  useEffect(() => {
    if (!isCancellable) {
      return;
    }

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        onCancel();
      }
    };

    window.addEventListener('keydown', handleKeyDown, true);
    return () => {
      window.removeEventListener('keydown', handleKeyDown, true);
    };
  }, [isCancellable, onCancel]);

  if (!isSupported) {
    return null;
  }

  const isInCountdown =
    status === 'recording' && remainingSeconds <= COUNTDOWN_WARNING_SECONDS;
  const isActiveBar = status === 'recording' || status === 'transcribing';
  const timerLabel = isInCountdown
    ? `-${formatSeconds(remainingSeconds)}`
    : formatSeconds(elapsedSeconds);
  const liveAnnouncement = getLiveAnnouncement(status, remainingSeconds);

  const transition = reduceMotion ? { duration: 0 } : M3Spring.standard;

  return (
    <div
      className={cn(
        'relative flex items-center shrink-0',
        isActiveBar && 'w-full',
      )}
    >
      <span
        className="sr-only"
        role="status"
        aria-live="polite"
        aria-atomic="true"
      >
        {liveAnnouncement}
      </span>

      {/* Separate AnimatePresence boundaries per layout mode (full-width bar vs
          compact icon) so leaving the voice bar unmounts the wide pill on the exact
          same commit the composer switches back to flex-row — preventing the exiting
          bar from squeezing the textarea and inflating its measured scrollHeight. */}
      {isActiveBar ? (
        <AnimatePresence key="voice-bar" mode="wait" initial={false}>
          {status === 'recording' ? (
            <motion.div
              key="recording"
              initial={reduceMotion ? false : { opacity: 0, scale: 0.96 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={reduceMotion ? undefined : { opacity: 0, scale: 0.96 }}
              transition={transition}
              className="flex w-full items-center justify-between gap-2 rounded-full border border-danger/30 bg-danger-subtle text-danger-ink pl-3 pr-1 min-h-11 sm:min-h-9"
            >
              <div className="flex items-center gap-2 min-w-0">
                <motion.span
                  aria-hidden="true"
                  className="w-2.5 h-2.5 rounded-full bg-danger shrink-0"
                  animate={
                    reduceMotion
                      ? { opacity: 1 }
                      : { opacity: [1, 0.35, 1], scale: [1, 0.85, 1] }
                  }
                  transition={
                    reduceMotion
                      ? { duration: 0 }
                      : {
                          duration: M3Duration.long2 * 1.5,
                          repeat: Infinity,
                          ease: 'easeInOut',
                        }
                  }
                />
                <span
                  aria-hidden="true"
                  className="text-xs font-medium truncate select-none"
                >
                  In ascolto…
                </span>
                <span
                  aria-hidden="true"
                  className="text-xs font-medium tabular-nums select-none min-w-[2.5rem] text-center"
                >
                  {timerLabel}
                </span>
              </div>
              <div className="flex items-center gap-1 shrink-0">
                <Button
                  type="button"
                  variant="danger"
                  size="icon"
                  onClick={() => {
                    triggerHaptic();
                    onStop();
                  }}
                  aria-label="Ferma registrazione e trascrivi"
                  aria-pressed="true"
                  className={cn(
                    TOUCH_TARGET_CLASSES,
                    FOCUS_RING_CLASSES,
                    'rounded-full shrink-0',
                  )}
                >
                  <Square className="w-4 h-4 fill-current" aria-hidden="true" />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  onClick={onCancel}
                  aria-label="Annulla registrazione"
                  className={cn(
                    TOUCH_TARGET_CLASSES,
                    FOCUS_RING_CLASSES,
                    'rounded-full shrink-0 text-danger-ink hover:bg-surface-muted hover:text-danger-ink',
                  )}
                >
                  <X className="w-4 h-4" aria-hidden="true" />
                </Button>
              </div>
            </motion.div>
          ) : (
            <motion.div
              key="transcribing"
              initial={reduceMotion ? false : { opacity: 0, scale: 0.96 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={reduceMotion ? undefined : { opacity: 0, scale: 0.96 }}
              transition={transition}
              className="flex w-full items-center justify-between gap-2 rounded-full border border-line bg-primary-subtle text-primary-ink pl-1 pr-1 min-h-11 sm:min-h-9"
            >
              <div className="flex items-center gap-1.5 min-w-0">
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  disabled
                  aria-label="Trascrizione in corso..."
                  className={cn(
                    TOUCH_TARGET_CLASSES,
                    FOCUS_RING_CLASSES,
                    'rounded-full shrink-0 text-primary-ink disabled:opacity-100',
                  )}
                >
                  <Loader2
                    className={cn('w-5 h-5', !reduceMotion && 'animate-spin')}
                    aria-hidden="true"
                  />
                </Button>
                <span
                  aria-hidden="true"
                  className="text-xs font-medium truncate select-none"
                >
                  Trascrizione in corso…
                </span>
              </div>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                onClick={onCancel}
                aria-label="Annulla trascrizione"
                className={cn(
                  TOUCH_TARGET_CLASSES,
                  FOCUS_RING_CLASSES,
                  'rounded-full shrink-0 text-primary-ink hover:bg-surface-muted hover:text-primary-ink',
                )}
              >
                <X className="w-4 h-4" aria-hidden="true" />
              </Button>
            </motion.div>
          )}
        </AnimatePresence>
      ) : (
        <AnimatePresence key="voice-icon" mode="wait" initial={false}>
          {status === 'requesting' ? (
            <motion.div
              key="requesting"
              initial={reduceMotion ? false : { opacity: 0, scale: 0.92 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={reduceMotion ? undefined : { opacity: 0, scale: 0.92 }}
              transition={transition}
            >
              <Button
                type="button"
                variant="ghost"
                size="icon"
                disabled
                aria-label="Richiesta accesso al microfono..."
                className={cn(
                  TOUCH_TARGET_CLASSES,
                  FOCUS_RING_CLASSES,
                  'rounded-full shrink-0 bg-primary-subtle text-primary-ink disabled:opacity-100',
                )}
              >
                <Loader2
                  className={cn('w-5 h-5', !reduceMotion && 'animate-spin')}
                  aria-hidden="true"
                />
              </Button>
            </motion.div>
          ) : (
            <motion.div
              key="idle"
              initial={reduceMotion ? false : { opacity: 0, scale: 0.92 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={reduceMotion ? undefined : { opacity: 0, scale: 0.92 }}
              transition={transition}
            >
              <Button
                type="button"
                variant="ghost"
                size="icon"
                onClick={() => {
                  triggerHaptic();
                  onStart();
                }}
                disabled={disabled}
                aria-label="Avvia dettatura vocale"
                aria-pressed="false"
                className={cn(
                  TOUCH_TARGET_CLASSES,
                  FOCUS_RING_CLASSES,
                  'rounded-full shrink-0 text-ink-muted hover:text-primary-ink hover:bg-primary-subtle transition-colors',
                )}
              >
                <Mic className="w-5 h-5" aria-hidden="true" />
              </Button>
            </motion.div>
          )}
        </AnimatePresence>
      )}
    </div>
  );
}
