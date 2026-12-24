'use client';

import { useState, type ReactNode } from 'react';
import { ChevronDown } from 'lucide-react';
import { SectionEditor } from '@/components/confirmations/SectionEditor';
import { countLabel, displayUnit, formatMeasure, formatNumber } from '@/components/confirmations/text';
import { AiImageLabel } from '@/components/ui/ai-image-label';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog';
import { Skeleton } from '@/components/ui/skeleton';
import { StatusBadge } from '@/components/ui/status-badge';
import { useHouseFiles } from '@/hooks/useHouseFiles';
import { useRoomSheet } from '@/hooks/use-room-sheet';
import type { MediaAsset } from '@/lib/media-utils';
import { cn } from '@/lib/utils';
import type { RoomBrief } from '@/types/room';
import type { RoomSheet as RoomSheetData } from '@/types/room-sheet';
import { PrecisionMeter } from './PrecisionMeter';
import { ROOM_TYPE_ICONS, ROOM_TYPE_LABELS } from './room-types';

/** One voice of the summary; a list (decisions, criticalities…) is one voice with its items. */
interface BriefVoice {
  label: string;
  values: string[];
}

/**
 * The brief as summary voices: measures, surfaces, systems, fixed elements, then each list item.
 * `inSection`: the measures the room's section already shows (and edits), by name; the summary
 * does not repeat them in another format. Height and size are never in a section: always here.
 */
function briefVoices(brief: RoomBrief, inSection: ReadonlySet<string>): BriefVoice[] {
  const voices: BriefVoice[] = [];
  const measure = (label: string, value: number | null | undefined, unit: string) => {
    if (value != null) voices.push({ label, values: [formatMeasure(value, unit)] });
  };
  if (!inSection.has('mq')) measure('Pavimento', brief.floor_mq, 'm²');
  if (!inSection.has('mq_pareti')) measure('Pareti', brief.walls_mq, 'm²');
  measure('Altezza', brief.height_m, 'm');
  if (brief.length_m != null && brief.width_m != null) {
    voices.push({ label: 'Dimensioni', values: [`${formatNumber(brief.length_m)} × ${formatNumber(brief.width_m)} m`] });
  }
  const text = (label: string, value: string | null | undefined) => {
    if (value) voices.push({ label, values: [value] });
  };
  text('Superfici', brief.surfaces);
  text('Impianti', brief.systems);
  text('Elementi fissi', brief.fixtures);
  const list = (label: string, items: readonly string[]) => {
    if (items.length > 0) voices.push({ label, values: [...items] });
  };
  list('Criticità', brief.criticalities);
  list('Decisione', brief.decisions);
  list('Da chiarire', brief.open_questions);
  return voices;
}

const BLOCK_TITLE = 'font-serif text-base font-semibold text-ink';
const EMPTY_LINE = 'text-sm text-ink-muted';

/** A block that closes, with the number of its voices beside the title (not inside the heading). */
function Collapsible({
  title,
  count,
  testId,
  defaultOpen = true,
  children,
}: {
  title: string;
  count: string;
  testId: string;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  return (
    <details open={defaultOpen} data-testid={testId} className="group border-t border-line pt-4">
      <summary
        className={cn(
          'flex min-h-11 cursor-pointer list-none items-center justify-between gap-2 rounded-lg md:min-h-9',
          'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring [&::-webkit-details-marker]:hidden',
        )}
      >
        <span className="flex items-baseline gap-2">
          <h3 className={BLOCK_TITLE}>{title}</h3>
          <span className="text-sm tabular-nums text-ink-muted">{count}</span>
        </span>
        <ChevronDown aria-hidden="true" className="size-5 text-ink-muted transition-transform group-open:rotate-180" />
      </summary>
      <div className="pt-3">{children}</div>
    </details>
  );
}

function SheetSkeleton() {
  return (
    <div data-testid="room-sheet-skeleton" className="space-y-5">
      <p role="status" className="sr-only">
        Carico la scheda…
      </p>
      <div className="flex items-center gap-3">
        <Skeleton className="size-11 rounded-full" />
        <Skeleton className="h-5 flex-1" />
      </div>
      <Skeleton className="h-28" />
      <div className="grid grid-cols-3 gap-2">
        {[0, 1, 2].map((i) => (
          <Skeleton key={i} className="aspect-square rounded-xl" />
        ))}
      </div>
      <Skeleton className="h-20" />
      <Skeleton className="h-20" />
    </div>
  );
}

/** Photos and renders of the room: square thumbnails, each opens large. */
function RoomMedia({ label, assets }: { label: string; assets: readonly MediaAsset[] }) {
  const [shown, setShown] = useState<MediaAsset | null>(null);
  // The thumbnail that opened the viewer: the focus goes back to it (no Radix trigger to return to).
  const [opener, setOpener] = useState<HTMLButtonElement | null>(null);
  const name = (asset: MediaAsset, index: number) => `${asset.type === 'render' ? 'Render' : 'Foto'} ${index + 1} del ${label}`;
  const shownName = shown ? name(shown, assets.indexOf(shown)) : `Foto del ${label}`;

  return (
    <section aria-labelledby="room-sheet-media" className="space-y-3 border-t border-line pt-4">
      <h3 id="room-sheet-media" className={BLOCK_TITLE}>
        Foto e render
      </h3>
      {assets.length === 0 ? (
        <p className={EMPTY_LINE}>Le foto che invii in chat per il {label} compaiono qui.</p>
      ) : (
        <ul aria-label={`Foto e render del ${label}`} className="grid grid-cols-3 gap-2">
          {assets.map((asset, index) => (
            <li key={asset.id}>
              <button
                type="button"
                onClick={(event) => {
                  setOpener(event.currentTarget);
                  setShown(asset);
                }}
                className={cn(
                  'group relative block aspect-square w-full overflow-hidden rounded-xl border border-line bg-surface-muted',
                  'transition-transform active:scale-95',
                  'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                )}
              >
                {/* eslint-disable-next-line @next/next/no-img-element -- signed Storage URLs, not optimizable */}
                <img
                  src={asset.thumbnail ?? asset.url}
                  alt={name(asset, index)}
                  loading="lazy"
                  className="size-full object-cover transition-transform duration-300 group-hover:scale-105"
                />
                {asset.type === 'render' && <AiImageLabel className="absolute bottom-1.5 left-1.5 max-w-[calc(100%-0.75rem)]" />}
              </button>
            </li>
          ))}
        </ul>
      )}
      {/* A Radix dialog, not the chat lightbox: stacked over the sheet's own layer, Esc closes only it. */}
      <Dialog open={shown !== null} onOpenChange={(open) => !open && setShown(null)}>
        <DialogContent
          className="max-w-3xl p-3"
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            if (opener?.isConnected) opener.focus();
          }}
        >
          <DialogTitle className="sr-only">{shownName}</DialogTitle>
          <DialogDescription className="sr-only">Immagine a grandezza piena</DialogDescription>
          {shown && (
            // eslint-disable-next-line @next/next/no-img-element -- signed Storage URLs, not optimizable
            <img src={shown.url} alt={shownName} className="max-h-[80vh] w-full rounded-lg object-contain" />
          )}
          {shown?.type === 'render' && <AiImageLabel className="absolute left-5 top-5" />}
        </DialogContent>
      </Dialog>
    </section>
  );
}

function SheetContent({ projectId, sheet, assets }: { projectId: string; sheet: RoomSheetData; assets: readonly MediaAsset[] }) {
  const { room, section, works, precision, editable } = sheet;
  const Icon = ROOM_TYPE_ICONS[room.room_type];
  const voices = briefVoices(room.brief, new Set(section?.measures.map((m) => m.name)));

  return (
    <div className="space-y-4">
      <header className="flex items-start gap-3">
        <span className="inline-flex size-11 shrink-0 items-center justify-center rounded-full bg-primary-subtle text-primary-ink">
          <Icon aria-hidden="true" className="size-5" />
        </span>
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            {/* The title already says "Scheda Bagno": the type only when the name is another. */}
            {ROOM_TYPE_LABELS[room.room_type] !== room.label && (
              <p className="text-sm font-medium text-ink-muted">{ROOM_TYPE_LABELS[room.room_type]}</p>
            )}
            {room.archived && <StatusBadge tone="warning">Archiviata</StatusBadge>}
          </div>
          {room.summary && <p className="text-sm text-ink">{room.summary}</p>}
          {precision !== null && (
            <div className="pt-2">
              <PrecisionMeter precision={precision} canImprove={editable && section?.pending === true} />
            </div>
          )}
        </div>
      </header>

      {section && <SectionEditor projectId={projectId} section={section} editable={editable} />}

      <RoomMedia label={room.label} assets={assets} />

      <Collapsible title="Riepilogo della stanza" count={countLabel(voices.length, 'voce', 'voci')} testId="room-sheet-brief">
        {voices.length === 0 ? (
          <p className={EMPTY_LINE}>Quando racconti a SYD com&apos;è il {room.label}, misure e scelte compaiono qui.</p>
        ) : (
          <dl className="space-y-2">
            {voices.map((voice, index) => (
              <div key={index} className="grid grid-cols-[7rem_1fr] gap-2 text-sm">
                <dt className="text-ink-muted">{voice.label}</dt>
                <dd className="text-ink">
                  {voice.values.length === 1 ? (
                    voice.values[0]
                  ) : (
                    <ul className="list-disc space-y-1 pl-4">
                      {voice.values.map((value, i) => (
                        <li key={i}>{value}</li>
                      ))}
                    </ul>
                  )}
                </dd>
              </div>
            ))}
          </dl>
        )}
      </Collapsible>

      <Collapsible title="Lavori" count={countLabel(works.length, 'lavoro', 'lavori')} testId="room-sheet-works" defaultOpen={false}>
        {works.length === 0 ? (
          <p className={EMPTY_LINE}>I lavori compaiono qui quando SYD prepara la richiesta.</p>
        ) : (
          <ul className="divide-y divide-line">
            {works.map((work, index) => (
              <li key={index} className="flex items-baseline justify-between gap-3 py-2 text-sm">
                <span className="text-ink">{work.description}</span>
                <span className="shrink-0 tabular-nums text-ink-muted">
                  {formatMeasure(work.qty, displayUnit(work.unit))}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Collapsible>

    </div>
  );
}

/**
 * The sheet of one room (card-recap flow, PR C), with no tie to the chat: the chat opens it in its
 * side panel or drawer, the client area can draw it too. In task order: what is still to complete
 * (and each voice with "Modifica"), photos and renders, the summary of the brief, the works without
 * any price; the precision of the estimate sits in the header. Never an amount.
 */
export function RoomSheet({ projectId, roomId }: { projectId: string; roomId: string }) {
  const { data, isError, refetch, isFetching } = useRoomSheet(projectId, roomId);
  const { assets } = useHouseFiles(projectId);

  if (data) {
    const roomAssets = assets.filter(
      (asset) => asset.metadata?.roomId === roomId && (asset.type === 'image' || asset.type === 'render'),
    );
    return <SheetContent projectId={projectId} sheet={data} assets={roomAssets} />;
  }
  if (isError) {
    return (
      <div role="alert" className="space-y-3 rounded-2xl bg-danger-subtle p-4">
        <p className="text-sm text-danger-ink">Non riusciamo a leggere la scheda. Controlla la connessione e riprova.</p>
        <Button type="button" variant="secondary" className="h-11 md:h-9" disabled={isFetching} onClick={() => void refetch()}>
          Riprova
        </Button>
      </div>
    );
  }
  return <SheetSkeleton />;
}
