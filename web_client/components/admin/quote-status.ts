/** Italian labels + semantic StatusBadge tones for review and delivery states (admin console). */
import type { StatusBadgeTone } from '@/components/ui/status-badge';
import type { DeliveryRecordStatus, QuoteDeliveryStatus, QuoteStatus } from '@/types/quote';

export interface StatusMeta {
  label: string;
  tone: StatusBadgeTone;
}

export const QUOTE_STATUS_CHIP: Record<QuoteStatus, StatusMeta> = {
  draft: { label: 'Bozza non inviata', tone: 'neutral' },
  pending_review: { label: 'Da revisionare', tone: 'warning' },
  in_review: { label: 'In revisione', tone: 'info' },
  approved: { label: 'Approvato', tone: 'success' },
  sent: { label: 'Inviato', tone: 'success' },
  rejected: { label: 'Rifiutato', tone: 'danger' },
  deleted: { label: 'Eliminato', tone: 'neutral' },
};

export const DELIVERY_STATUS_CHIP: Record<QuoteDeliveryStatus | DeliveryRecordStatus, StatusMeta | null> = {
  none: null,
  queued: { label: 'Email in coda', tone: 'warning' },
  sent: { label: 'Email inviata', tone: 'info' },
  delivered: { label: 'Email consegnata', tone: 'success' },
  bounced: { label: 'Email rimbalzata', tone: 'danger' },
  complained: { label: 'Segnalata come spam', tone: 'danger' },
  failed: { label: 'Invio fallito', tone: 'danger' },
};

/** Inbox filters (tab → backend `status` query). */
export const INBOX_FILTERS = [
  { id: 'open', label: 'Da lavorare', status: 'open' },
  { id: 'approved', label: 'Approvati', status: 'approved' },
  { id: 'sent', label: 'Inviati', status: 'sent' },
  { id: 'rejected', label: 'Rifiutati', status: 'rejected' },
  { id: 'all', label: 'Tutti', status: undefined },
] as const;

export type InboxFilterId = (typeof INBOX_FILTERS)[number]['id'];

export function formatEuro(value: number): string {
  return value.toLocaleString('it-IT', { style: 'currency', currency: 'EUR' });
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleString('it-IT', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
}
