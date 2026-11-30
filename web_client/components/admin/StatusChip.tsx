import { StatusBadge, type StatusBadgeTone } from '@/components/ui/status-badge';

/**
 * Thin compatibility wrapper over the shared `StatusBadge` primitive so callers
 * share a single source of truth for semantic status colors.
 */
export function StatusChip({
  label,
  tone = 'neutral',
  className,
  testId,
}: {
  label: string;
  tone?: StatusBadgeTone;
  className?: string;
  testId?: string;
}) {
  return (
    <StatusBadge tone={tone} data-testid={testId} className={className}>
      {label}
    </StatusBadge>
  );
}
