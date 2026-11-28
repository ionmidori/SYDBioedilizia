import { cn } from '@/lib/utils';

/** From this precision on the estimate reads as good (success); below it asks for more (warning). */
const GOOD_PRECISION = 80;

export function precisionTone(precision: number): 'success' | 'warning' {
  return precision >= GOOD_PRECISION ? 'success' : 'warning';
}

/**
 * The precision of the estimate, at the top of the room sheet (critique P2): the reward of every
 * confirmation. The bar grows when a confirmation raises it (the cue that a save changed
 * something); the invite shows only while some measure of the room waits and can be confirmed.
 */
export function PrecisionMeter({ precision, canImprove }: { precision: number; canImprove: boolean }) {
  const tone = precisionTone(precision);
  return (
    <div className="space-y-1.5">
      <p className={cn('text-sm font-medium', tone === 'success' ? 'text-success-ink' : 'text-warning-ink')}>
        Stima precisa al {precision} %
      </p>
      <div
        role="meter"
        aria-label="Precisione della stima"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={precision}
        className="h-1.5 overflow-hidden rounded-full bg-surface-muted"
      >
        <div
          className={cn(
            'h-full rounded-full transition-[width] duration-500 ease-out motion-reduce:transition-none',
            tone === 'success' ? 'bg-success' : 'bg-warning',
          )}
          style={{ width: `${precision}%` }}
        />
      </div>
      {canImprove && <p className="text-xs text-ink-muted">Conferma le misure per migliorarla.</p>}
    </div>
  );
}
