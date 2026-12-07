import type { ReactElement } from 'react';
import { cn } from '@/lib/utils';

export interface DatumConnectorProps {
  variant: 'horizontal' | 'vertical' | 'pencil';
  active?: boolean;
  tone?: 'default' | 'on-scrim';
  marker?: 'dot' | 'cross';
  className?: string;
}

function DatumMarker({
  marker,
  tone,
}: {
  marker: 'dot' | 'cross';
  tone: 'default' | 'on-scrim';
}): ReactElement {
  if (marker === 'cross') {
    return (
      <svg
        data-datum-marker="cross"
        width="9"
        height="9"
        viewBox="0 0 9 9"
        fill="none"
        aria-hidden="true"
        className={cn(
          'shrink-0',
          tone === 'on-scrim' ? 'text-on-scrim' : 'text-line-strong',
        )}
      >
        <path
          d="M4.5 0V9M0 4.5H9"
          stroke="currentColor"
          strokeWidth="1"
          vectorEffect="non-scaling-stroke"
        />
      </svg>
    );
  }

  return (
    <span
      data-datum-marker="dot"
      className={cn(
        'block h-1 w-1 shrink-0 rounded-full',
        tone === 'on-scrim' ? 'bg-on-scrim' : 'bg-accent',
      )}
    />
  );
}

/**
 * Shared architectural hairline ("Filo di Quota") connecting photographs to their
 * accompanying editorial copy or marking a scroll-video threshold beat.
 */
export function DatumConnector({
  variant,
  active = true,
  tone = 'default',
  marker = 'dot',
  className,
}: DatumConnectorProps): ReactElement {
  const lineToneClass = tone === 'on-scrim' ? 'bg-on-scrim' : 'bg-line-strong';

  if (variant === 'vertical') {
    return (
      <div
        aria-hidden="true"
        data-datum-variant="vertical"
        className={cn('inline-flex flex-col items-center', className)}
      >
        <DatumMarker marker={marker} tone={tone} />
        <span data-datum-line className={cn('block h-8 w-px', lineToneClass)} />
      </div>
    );
  }

  if (variant === 'pencil') {
    return (
      <div
        aria-hidden="true"
        data-datum-variant="pencil"
        className={cn('inline-flex items-center gap-2', className)}
      >
        <DatumMarker marker={marker} tone={tone} />
        <span
          data-datum-line
          data-active={active ? 'true' : 'false'}
          className={cn(
            'block h-px w-12 origin-left transition-transform duration-[240ms] ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none',
            lineToneClass,
            active ? 'scale-x-100' : 'scale-x-0',
          )}
        />
      </div>
    );
  }

  return (
    <div
      aria-hidden="true"
      data-datum-variant="horizontal"
      className={cn('inline-flex items-center gap-2', className)}
    >
      <DatumMarker marker={marker} tone={tone} />
      <span data-datum-line className={cn('block h-px w-12 md:w-16', lineToneClass)} />
    </div>
  );
}
