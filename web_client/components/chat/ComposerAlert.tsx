'use client';

/**
 * ComposerAlert - a short, dismissible problem notice above the chat composer.
 *
 * Replaces blocking `window.alert()` popups (too many files, unreadable video) and
 * hosts the dictation error: the user reads why, closes it, and keeps typing.
 */
import React from 'react';
import { X } from 'lucide-react';

export interface ComposerAlertProps {
  message: string;
  onDismiss: () => void;
  dismissLabel: string;
  testId?: string;
}

export function ComposerAlert({
  message,
  onDismiss,
  dismissLabel,
  testId,
}: ComposerAlertProps): React.ReactElement {
  return (
    <div
      role="alert"
      data-testid={testId}
      className="mb-2 flex items-start justify-between gap-2 rounded-xl border border-danger/30 bg-danger-subtle px-3 py-2 text-xs leading-snug text-danger-ink"
    >
      <span>{message}</span>
      <button
        type="button"
        onClick={onDismiss}
        aria-label={dismissLabel}
        className="-my-0.5 -mr-1 inline-flex min-h-6 min-w-6 shrink-0 cursor-pointer touch-manipulation select-none items-center justify-center rounded-full text-danger-ink transition-colors hover:bg-surface-muted focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
      >
        <X className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
    </div>
  );
}
