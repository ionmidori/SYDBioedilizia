'use client';

import { useId, type ReactNode } from 'react';
import { ChevronDown } from 'lucide-react';
import { cn } from '@/lib/utils';

export type DisclosureLevel = 'section' | 'group' | 'item';

export interface DossierDisclosureProps {
  indexLabel: string;
  title: string;
  summary?: ReactNode;
  actions?: ReactNode;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  level?: DisclosureLevel;
  id?: string;
  testId?: string;
  ariaLabel?: string;
  headingLevel?: 'h2' | 'h3' | 'h4';
  highlight?: 'warning' | 'danger' | 'none';
  className?: string;
  children: ReactNode;
}

const CONTAINER_STYLES: Record<DisclosureLevel, string> = {
  section: 'rounded-2xl border border-line bg-surface shadow-1',
  group: 'rounded-xl border border-line bg-canvas/60',
  item: 'rounded-xl border border-line bg-surface',
};

const HIGHLIGHT_STYLES: Record<NonNullable<DossierDisclosureProps['highlight']>, string> = {
  none: '',
  warning: 'border-warning/40 bg-warning-subtle',
  danger: 'border-danger/40 bg-danger-subtle',
};

const INDEX_STYLES: Record<DisclosureLevel, string> = {
  section:
    'inline-flex h-6 min-w-6 shrink-0 items-center justify-center rounded-md bg-primary-subtle px-1.5 text-xs font-semibold tabular-nums text-primary-ink',
  group:
    'inline-flex h-5 min-w-7 shrink-0 items-center justify-center rounded bg-surface-muted px-1.5 text-xs font-semibold tabular-nums text-ink-muted',
  item: 'shrink-0 text-xs font-semibold tabular-nums text-ink-muted',
};

const TITLE_STYLES: Record<DisclosureLevel, string> = {
  section: 'text-base font-semibold text-ink truncate',
  group: 'text-sm font-semibold text-ink truncate',
  item: 'text-sm font-medium text-ink truncate',
};

const PANEL_PADDING: Record<DisclosureLevel, string> = {
  section: 'border-t border-line px-5 py-4',
  group: 'border-t border-line px-3 py-3',
  item: 'border-t border-line px-3 py-3',
};

export function DossierDisclosure({
  indexLabel,
  title,
  summary,
  actions,
  open,
  onOpenChange,
  level = 'section',
  id,
  testId,
  ariaLabel,
  headingLevel = 'h2',
  highlight = 'none',
  className,
  children,
}: DossierDisclosureProps) {
  const generatedId = useId();
  const panelId = `${generatedId}-panel`;
  const HeadingTag = headingLevel;

  const content = (
    <>
      <div className="flex items-center gap-2">
        <HeadingTag className="min-w-0 flex-1">
          <button
            type="button"
            aria-expanded={open}
            aria-controls={panelId}
            onClick={() => onOpenChange(!open)}
            className={cn(
              'flex w-full min-h-11 min-w-0 items-center justify-between gap-2.5 text-left',
              'touch-manipulation select-none rounded-xl',
              'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1',
              level === 'section' ? 'px-3.5 sm:px-5 py-3' : 'px-3 py-2.5',
            )}
          >
            <span className="flex min-w-0 flex-1 items-center gap-2.5">
              <span className={INDEX_STYLES[level]}>{indexLabel}</span>
              <span className={TITLE_STYLES[level]}>{title}</span>
            </span>

            <span className="flex shrink-0 items-center gap-2">
              {summary && (
                <span className="text-xs text-ink-muted tabular-nums">{summary}</span>
              )}
              <ChevronDown
                className={cn(
                  'h-4 w-4 shrink-0 text-ink-muted transition-transform duration-150',
                  open && 'rotate-180',
                )}
                aria-hidden="true"
              />
            </span>
          </button>
        </HeadingTag>

        {actions && (
          <div
            className={cn(
              'flex shrink-0 items-center gap-2',
              level === 'section' ? 'pr-2.5 sm:pr-4' : 'pr-2.5',
            )}
          >
            {actions}
          </div>
        )}
      </div>

      {open && (
        <div id={panelId} className={PANEL_PADDING[level]}>
          {children}
        </div>
      )}
    </>
  );

  const containerClass = cn(
    CONTAINER_STYLES[level],
    HIGHLIGHT_STYLES[highlight],
    className,
  );

  if (level === 'item') {
    return (
      <div id={id} data-testid={testId} aria-label={ariaLabel} className={containerClass}>
        {content}
      </div>
    );
  }

  return (
    <section id={id} data-testid={testId} aria-label={ariaLabel} className={containerClass}>
      {content}
    </section>
  );
}
