'use client';

import { Camera, Film, Link2, Sparkles } from 'lucide-react';

import { StatusBadge } from '@/components/ui/status-badge';
import type { MediaActivity, QuoteFunnel, RoomDistributionItem } from '@/types/admin-content';

function pct(part: number, whole: number): number {
  if (whole <= 0) return 0;
  return Math.min(100, Math.round((part / whole) * 100));
}

export function ConversionFunnelCard({
  funnel,
  rooms,
  media,
}: {
  funnel: QuoteFunnel;
  rooms: RoomDistributionItem[];
  media: MediaActivity;
}) {
  const base = Math.max(funnel.drafts + funnel.submitted, funnel.submitted, 1);
  const steps = [
    { id: 'drafts', label: 'Bozze', count: funnel.drafts, width: pct(funnel.drafts, base), ratio: null, bar: 'bg-line-strong' },
    {
      id: 'submitted',
      label: 'Inviati al team',
      count: funnel.submitted,
      width: pct(funnel.submitted, base),
      ratio: funnel.submitted > 0 ? 100 : 0,
      bar: 'bg-info',
    },
    {
      id: 'approved',
      label: 'Approvati',
      count: funnel.approved,
      width: pct(funnel.approved, Math.max(funnel.submitted, 1)),
      ratio: pct(funnel.approved, funnel.submitted),
      bar: 'bg-primary',
    },
    {
      id: 'sent',
      label: 'Inviati al cliente',
      count: funnel.sent,
      width: pct(funnel.sent, Math.max(funnel.submitted, 1)),
      ratio: pct(funnel.sent, funnel.submitted),
      bar: 'bg-success',
    },
  ] as const;

  const maxRoomCount = rooms.reduce((acc, item) => Math.max(acc, item.count), 0);

  return (
    <section
      aria-labelledby="funnel-heading"
      className="bg-surface border border-line rounded-2xl p-5 shadow-1 flex flex-col justify-between gap-5"
    >
      <div className="space-y-3.5">
        <div className="flex items-center justify-between gap-2">
          <h2 id="funnel-heading" className="text-sm font-semibold text-ink">
            Funnel preventivi
          </h2>
          {funnel.rejected > 0 && (
            <StatusBadge tone="danger" className="tabular-nums">
              {funnel.rejected} rifiutati
            </StatusBadge>
          )}
        </div>

        <div className="space-y-2.5">
          {steps.map((step) => (
            <div key={step.id} className="space-y-1">
              <div className="flex items-baseline justify-between gap-2 text-xs">
                <span className="text-ink-muted font-medium">{step.label}</span>
                <span className="flex items-baseline gap-2 tabular-nums">
                  <span className="font-semibold text-ink">{step.count}</span>
                  {step.ratio !== null && <span className="text-ink-subtle w-9 text-right">{step.ratio}%</span>}
                </span>
              </div>
              <div className="h-2 w-full rounded-full bg-surface-muted overflow-hidden">
                <div
                  className={`h-full rounded-full ${step.bar} transition-[width] duration-200 ease-out motion-reduce:transition-none`}
                  style={{ width: `${step.count > 0 ? Math.max(4, step.width) : 0}%` }}
                />
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Room distribution & media activity */}
      <div className="border-t border-line pt-4 space-y-3">
        <div>
          <h3 className="text-xs font-semibold text-ink mb-2">Tipologie stanza richieste</h3>
          {rooms.length === 0 ? (
            <p className="text-xs text-ink-muted">Nessuna stanza rilevata nel periodo.</p>
          ) : (
            <div className="flex flex-wrap gap-1.5">
              {rooms.map((room) => (
                <span
                  key={room.room_type}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-canvas px-2.5 py-1 text-xs text-ink"
                >
                  <span className="truncate max-w-[140px]">{room.room_type}</span>
                  <span
                    className="rounded bg-surface-muted px-1.5 py-0.5 text-[11px] font-semibold text-ink-muted tabular-nums"
                    title={maxRoomCount > 0 ? `${pct(room.count, maxRoomCount)}% rispetto alla prima` : undefined}
                  >
                    {room.count}
                  </span>
                </span>
              ))}
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-3 text-xs text-ink-muted tabular-nums pt-1">
          <span className="inline-flex items-center gap-1">
            <Camera className="h-3.5 w-3.5 text-ink-subtle" aria-hidden="true" />
            {media.photos} foto
          </span>
          <span className="inline-flex items-center gap-1">
            <Sparkles className="h-3.5 w-3.5 text-ink-subtle" aria-hidden="true" />
            {media.renders} render
          </span>
          <span className="inline-flex items-center gap-1">
            <Film className="h-3.5 w-3.5 text-ink-subtle" aria-hidden="true" />
            {media.videos} video
          </span>
          {media.links > 0 && (
            <span className="inline-flex items-center gap-1">
              <Link2 className="h-3.5 w-3.5 text-ink-subtle" aria-hidden="true" />
              {media.links} link
            </span>
          )}
        </div>
      </div>
    </section>
  );
}
