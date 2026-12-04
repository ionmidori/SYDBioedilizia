'use client';

import { useState, type ReactNode } from 'react';
import { Plus, Search, Trash2 } from 'lucide-react';

import { formatEuro } from '@/components/admin/quote-status';
import {
  emptyManualItem,
  groupByRoom,
  isChangedLine,
  type ItemErrors,
  lineTotal,
  type RoomGroup,
} from '@/lib/admin/quote-math';
import { cn } from '@/lib/utils';
import { GENERAL_ROOM_ID, type QuoteItem, type QuoteRoom } from '@/types/quote';

import { DossierDisclosure } from './DossierDisclosure';

export interface QuoteItemsEditorProps {
  items: QuoteItem[];
  /** The saved version, to highlight what the admin changed. */
  saved: QuoteItem[];
  errors: Map<number, ItemErrors>;
  readOnly: boolean;
  onChange: (items: QuoteItem[]) => void;
  /** Opens the price book search; when absent the button is not shown. */
  onPickFromPriceBook?: () => void;
  /** Sections of a multi-room quote: lines are shown and added room by room. */
  rooms?: QuoteRoom[];
  /** Prefix for hierarchical numbering (default "4" -> "4.1", "4.1.1"). */
  sectionPrefix?: string;
  /** Optional controlled room/item expansion state from useDossierOutline. */
  openRooms?: ReadonlySet<string>;
  onRoomOpenChange?: (roomId: string, open: boolean) => void;
  openItems?: ReadonlySet<number>;
  onItemOpenChange?: (index: number, open: boolean) => void;
  /** When true, omits the outer card chrome because DossierView wraps it in DossierDisclosure. */
  embedded?: boolean;
}

const FIELD =
  'w-full rounded-lg bg-surface border border-line px-2.5 py-1.5 text-base md:text-sm focus:outline-hidden focus:border-primary disabled:opacity-60 disabled:cursor-not-allowed';

const NO_ROOMS: QuoteRoom[] = [];

/** A number field that can be emptied while typing (NaN = invalid, flagged on save). */
function toNumber(raw: string): number {
  return raw.trim() === '' ? Number.NaN : Number(raw);
}

function toggleSet<T>(prev: ReadonlySet<T>, key: T, open: boolean): Set<T> {
  const next = new Set(prev);
  if (open) {
    next.add(key);
  } else {
    next.delete(key);
  }
  return next;
}

export function QuoteItemsEditor({
  items,
  saved,
  errors,
  readOnly,
  onChange,
  onPickFromPriceBook,
  rooms = NO_ROOMS,
  sectionPrefix = '4',
  openRooms: controlledOpenRooms,
  onRoomOpenChange,
  openItems: controlledOpenItems,
  onItemOpenChange,
  embedded = false,
}: QuoteItemsEditorProps) {
  const [localOpenRooms, setLocalOpenRooms] = useState<ReadonlySet<string>>(
    () => new Set<string>(),
  );
  const [localOpenItems, setLocalOpenItems] = useState<ReadonlySet<number>>(
    () => new Set<number>(),
  );

  const openRooms = controlledOpenRooms ?? localOpenRooms;
  const openItems = controlledOpenItems ?? localOpenItems;

  const setRoomOpen = (roomId: string, open: boolean) => {
    if (onRoomOpenChange) {
      onRoomOpenChange(roomId, open);
    } else {
      setLocalOpenRooms((prev) => toggleSet(prev, roomId, open));
    }
  };

  const setItemOpen = (index: number, open: boolean) => {
    if (onItemOpenChange) {
      onItemOpenChange(index, open);
    } else {
      setLocalOpenItems((prev) => toggleSet(prev, index, open));
    }
  };

  // A new price or unit is the team's own: the line no longer comes from the prezzario.
  const update = (index: number, patch: Partial<QuoteItem>) => {
    const repriced = 'unit_price' in patch || 'unit' in patch;
    onChange(
      items.map((item, i) =>
        i === index ? { ...item, ...patch, ...(repriced && item.price_source ? { price_source: null } : {}) } : item,
      ),
    );
  };

  const remove = (index: number) => onChange(items.filter((_, i) => i !== index));

  const addManual = (roomId?: string) => {
    const nextIndex = items.length;
    onChange([...items, emptyManualItem(items, roomId)]);
    if (roomId) {
      setRoomOpen(roomId, true);
    }
    setItemOpen(nextIndex, true);
  };

  const groups = groupByRoom(items, rooms);
  const sections = groups.map((group) => group.room);
  const isControlledRooms = controlledOpenRooms !== undefined;
  const isControlledItems = controlledOpenItems !== undefined;

  const renderRow = (index: number, indexLabel: string) => {
    const lineErrors = errors.get(index);
    const isExpanded = isControlledItems
      ? openItems.has(index)
      : openItems.has(index) || Boolean(lineErrors);
    return (
      <ItemRow
        key={`${items[index].sku}-${index}`}
        item={items[index]}
        index={index}
        indexLabel={indexLabel}
        headingLevel={groups.length > 0 ? 'h4' : 'h3'}
        open={isExpanded}
        onOpenChange={(nextOpen) => setItemOpen(index, nextOpen)}
        changed={isChangedLine(items[index], saved, index)}
        lineErrors={lineErrors}
        readOnly={readOnly}
        sections={sections}
        onUpdate={(patch) => update(index, patch)}
        onRemove={() => remove(index)}
      />
    );
  };

  const body = (
    <>
      {embedded && !readOnly && groups.length === 0 && (
        <div className="flex justify-end">
          <button
            type="button"
            onClick={() => addManual()}
            data-testid="add-item"
            className="inline-flex min-h-11 items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-sm touch-manipulation select-none hover:bg-surface cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            <Plus className="h-4 w-4" aria-hidden /> Voce manuale
          </button>
        </div>
      )}

      {groups.length > 0 ? (
        <div className="space-y-3">
          {groups.map((group, groupIdx) => {
            const roomNumber = `${sectionPrefix}.${groupIdx + 1}`;
            const hasRoomError = group.indices.some((idx) => errors.has(idx));
            const isRoomExpanded = isControlledRooms
              ? openRooms.has(group.room.room_id)
              : openRooms.has(group.room.room_id) || hasRoomError;
            return (
              <RoomSection
                key={group.room.room_id}
                group={group}
                indexLabel={roomNumber}
                open={isRoomExpanded}
                onOpenChange={(nextOpen) => setRoomOpen(group.room.room_id, nextOpen)}
                hasError={hasRoomError}
                readOnly={readOnly}
                onAdd={() => addManual(group.room.room_id)}
              >
                {group.indices.map((itemIdx, pos) =>
                  renderRow(itemIdx, `${roomNumber}.${pos + 1}`),
                )}
              </RoomSection>
            );
          })}
        </div>
      ) : items.length === 0 ? (
        <p className="py-6 text-center text-sm text-ink-muted" data-testid="items-empty">
          Nessuna voce. {readOnly ? '' : 'Aggiungine una per poter approvare.'}
        </p>
      ) : (
        <ul className="space-y-2">
          {items.map((_, index) => renderRow(index, `${sectionPrefix}.${index + 1}`))}
        </ul>
      )}
    </>
  );

  if (embedded) {
    return (
      <div className="space-y-3" data-testid="items-editor">
        {body}
      </div>
    );
  }

  return (
    <section
      className="bg-surface shadow-1 rounded-2xl p-4 border border-line space-y-3"
      data-testid="items-editor"
    >
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-primary-ink">
          Voci del preventivo <span className="text-ink-subtle tabular-nums">({items.length})</span>
        </h2>
        {!readOnly && (
          <div className="flex flex-wrap gap-2">
            {onPickFromPriceBook && (
              <button
                type="button"
                onClick={onPickFromPriceBook}
                data-testid="add-from-price-book"
                className="inline-flex min-h-11 items-center gap-1.5 px-3 py-1.5 rounded-lg bg-primary-subtle border border-primary/25 text-primary-ink hover:bg-primary hover:text-on-primary transition-colors text-sm touch-manipulation select-none cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
              >
                <Search className="w-4 h-4" aria-hidden /> Dal listino
              </button>
            )}
            {groups.length === 0 && (
              <button
                type="button"
                onClick={() => addManual()}
                data-testid="add-item"
                className="inline-flex min-h-11 items-center gap-1.5 px-3 py-1.5 rounded-lg border border-line text-sm hover:bg-surface touch-manipulation select-none cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
              >
                <Plus className="w-4 h-4" aria-hidden /> Voce manuale
              </button>
            )}
          </div>
        )}
      </div>
      {body}
    </section>
  );
}

function RoomSection({
  group,
  indexLabel,
  open,
  onOpenChange,
  hasError,
  readOnly,
  onAdd,
  children,
}: {
  group: RoomGroup;
  indexLabel: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  hasError: boolean;
  readOnly: boolean;
  onAdd: () => void;
  children: ReactNode;
}) {
  const { room, indices, subtotal } = group;
  const countLabel = indices.length === 1 ? '1 voce' : `${indices.length} voci`;

  return (
    <DossierDisclosure
      level="group"
      headingLevel="h3"
      indexLabel={indexLabel}
      title={room.room_label}
      open={open}
      onOpenChange={onOpenChange}
      testId="room-section"
      ariaLabel={`Stanza ${room.room_label}`}
      highlight={hasError ? 'danger' : 'none'}
      summary={
        <span className="inline-flex items-center gap-2 tabular-nums">
          <span className="hidden sm:inline text-ink-muted">{countLabel} ·</span>
          <span data-testid={`room-subtotal-${room.room_id}`} className="font-semibold text-ink">
            {formatEuro(subtotal)}
          </span>
        </span>
      }
      actions={
        !readOnly ? (
          <button
            type="button"
            onClick={onAdd}
            data-testid={`add-item-${room.room_id}`}
            aria-label={`Aggiungi una voce manuale a ${room.room_label}`}
            className="inline-flex min-h-11 items-center gap-1 px-2.5 py-1 rounded-lg border border-line bg-surface text-xs font-medium text-ink hover:bg-surface-muted touch-manipulation select-none cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            <Plus className="w-3.5 h-3.5" aria-hidden /> Voce
          </button>
        ) : undefined
      }
    >
      {indices.length === 0 ? (
        <p className="py-2 text-xs text-ink-muted">Nessuna voce in questa stanza.</p>
      ) : (
        <ul className="space-y-2">{children}</ul>
      )}
    </DossierDisclosure>
  );
}

function ItemRow({
  item,
  index,
  indexLabel,
  headingLevel,
  open,
  onOpenChange,
  changed,
  lineErrors,
  readOnly,
  sections,
  onUpdate,
  onRemove,
}: {
  item: QuoteItem;
  index: number;
  indexLabel: string;
  headingLevel: 'h3' | 'h4';
  open: boolean;
  onOpenChange: (open: boolean) => void;
  changed: boolean;
  lineErrors: ItemErrors | undefined;
  readOnly: boolean;
  /** Rooms the line can be moved to (empty: a quote without rooms). */
  sections: QuoteRoom[];
  onUpdate: (patch: Partial<QuoteItem>) => void;
  onRemove: () => void;
}) {
  const qtyDisplay = Number.isFinite(item.qty) ? `${item.qty} ${item.unit}`.trim() : item.unit;
  const totalFormatted = formatEuro(lineTotal(item));

  return (
    <li data-testid="items-row" data-changed={changed || undefined}>
      <DossierDisclosure
        level="item"
        headingLevel={headingLevel}
        indexLabel={indexLabel}
        title={item.description.trim() || 'Nuova voce'}
        open={open}
        onOpenChange={onOpenChange}
        highlight={lineErrors ? 'danger' : changed ? 'warning' : 'none'}
        summary={
          <span className="inline-flex items-center gap-2 tabular-nums">
            {changed && <span className="text-[11px] font-medium text-warning-ink">modificata</span>}
            {item.price_source && (
              <span
                title={item.price_source}
                className="rounded-full bg-info-subtle px-2 py-0.5 text-[11px] font-medium text-info-ink"
              >
                Prezzario
              </span>
            )}
            {qtyDisplay && <span className="hidden sm:inline text-ink-muted">{qtyDisplay} ·</span>}
            <span className="font-semibold text-ink">{totalFormatted}</span>
          </span>
        }
      >
        <div className="space-y-2">
          <div className="grid grid-cols-2 md:grid-cols-12 gap-2 items-start">
            <label className="col-span-2 md:col-span-5 space-y-1">
              <span className="text-[11px] text-ink-muted">Descrizione</span>
              <input
                value={item.description}
                disabled={readOnly}
                onChange={(e) => onUpdate({ description: e.target.value })}
                aria-invalid={!!lineErrors?.description}
                data-testid={`item-description-${index}`}
                className={FIELD}
              />
              {lineErrors?.description && <FieldError text={lineErrors.description} />}
            </label>
            <label className="space-y-1 md:col-span-1">
              <span className="text-[11px] text-ink-muted">Unità</span>
              <input
                value={item.unit}
                disabled={readOnly}
                onChange={(e) => onUpdate({ unit: e.target.value })}
                aria-invalid={!!lineErrors?.unit}
                className={FIELD}
              />
            </label>
            <label className="space-y-1 md:col-span-2">
              <span className="text-[11px] text-ink-muted">Quantità</span>
              <input
                type="number"
                inputMode="decimal"
                step="any"
                min={0}
                value={Number.isFinite(item.qty) ? item.qty : ''}
                disabled={readOnly}
                onChange={(e) => onUpdate({ qty: toNumber(e.target.value) })}
                aria-invalid={!!lineErrors?.qty}
                data-testid={`item-qty-${index}`}
                className={cn(FIELD, 'tabular-nums')}
              />
              {lineErrors?.qty && <FieldError text={lineErrors.qty} />}
            </label>
            <label className="space-y-1 md:col-span-2">
              <span className="text-[11px] text-ink-muted">Prezzo unitario (€)</span>
              <input
                type="number"
                inputMode="decimal"
                step="any"
                min={0}
                value={Number.isFinite(item.unit_price) ? item.unit_price : ''}
                disabled={readOnly}
                onChange={(e) => onUpdate({ unit_price: toNumber(e.target.value) })}
                aria-invalid={!!lineErrors?.unit_price}
                data-testid={`item-price-${index}`}
                className={cn(FIELD, 'tabular-nums')}
              />
              {lineErrors?.unit_price && <FieldError text={lineErrors.unit_price} />}
            </label>
            <div className="col-span-2 md:col-span-2 flex items-end justify-between md:justify-end gap-2 md:h-full">
              <div className="text-right">
                <span className="block text-[11px] text-ink-muted">Totale</span>
                <span className="font-semibold tabular-nums" data-testid={`item-total-${index}`}>
                  {totalFormatted}
                </span>
              </div>
              {!readOnly && (
                <button
                  type="button"
                  aria-label={`Rimuovi la voce ${item.description || item.sku}`}
                  onClick={onRemove}
                  className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-lg text-ink-muted hover:text-danger-ink hover:bg-danger-subtle touch-manipulation select-none cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <Trash2 className="w-4 h-4" aria-hidden />
                </button>
              )}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-ink-muted">
            <span className="tabular-nums">{item.sku}</span>
            {changed && <span className="text-warning-ink">modificata</span>}
            {!changed && item.manual_override && <span>voce manuale</span>}
            {item.price_source && <span className="text-info-ink">{item.price_source}</span>}
            {sections.length > 1 && !readOnly && (
              <label className="ml-auto inline-flex items-center gap-1.5">
                <span>Stanza</span>
                <select
                  value={
                    item.room_id && sections.some((s) => s.room_id === item.room_id)
                      ? item.room_id
                      : GENERAL_ROOM_ID
                  }
                  onChange={(e) => onUpdate({ room_id: e.target.value })}
                  data-testid={`item-room-${index}`}
                  className="rounded-md bg-surface border border-line px-1.5 py-0.5 text-base md:text-xs text-ink cursor-pointer"
                >
                  {sections.map((s) => (
                    <option key={s.room_id} value={s.room_id}>
                      {s.room_label}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>
          {item.ai_reasoning && (
            <details className="text-xs text-ink-muted">
              <summary className="cursor-pointer">Perché l&apos;AI l&apos;ha proposta</summary>
              <p className="mt-1">{item.ai_reasoning}</p>
            </details>
          )}
        </div>
      </DossierDisclosure>
    </li>
  );
}

function FieldError({ text }: { text: string }) {
  return (
    <span role="alert" className="block text-[11px] text-danger-ink">
      {text}
    </span>
  );
}
