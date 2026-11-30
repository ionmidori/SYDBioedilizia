import * as React from 'react';
import type { StatusTone } from '@/lib/brand/tokens.generated';
import { cn } from '@/lib/utils';

export type StatusBadgeTone = StatusTone | 'neutral';

/**
 * Status colours per tone, on the semantic status roles (roles.tokens.json, family `status`)
 * plus a neutral surface tone for draft/inactive states.
 */
export const STATUS_TONE_CLASS: Record<StatusBadgeTone, string> = {
  danger: 'border-danger/30 bg-danger-subtle text-danger-ink',
  warning: 'border-warning/30 bg-warning-subtle text-warning-ink',
  success: 'border-success/30 bg-success-subtle text-success-ink',
  info: 'border-info/30 bg-info-subtle text-info-ink',
  neutral: 'border-line bg-surface-muted text-ink-muted',
};

export interface StatusBadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  tone: StatusBadgeTone;
}

/** Small inline status label (quote state, payment, upload result...). */
export function StatusBadge({ tone, className, ...props }: StatusBadgeProps) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-medium whitespace-nowrap',
        STATUS_TONE_CLASS[tone],
        className,
      )}
      {...props}
    />
  );
}
