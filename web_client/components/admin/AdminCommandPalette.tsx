'use client';

import * as React from 'react';
import * as DialogPrimitive from '@radix-ui/react-dialog';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import {
  ArrowRight,
  Building2,
  FileText,
  Globe,
  Images,
  LayoutDashboard,
  MessageSquareQuote,
  RefreshCw,
  Search,
  ShieldCheck,
  Tag,
  type LucideIcon,
} from 'lucide-react';

import { useAdminShell } from '@/components/admin/AdminShellContext';
import { QUOTE_STATUS_CHIP, formatEuro } from '@/components/admin/quote-status';
import { Skeleton } from '@/components/ui/skeleton';
import { StatusBadge } from '@/components/ui/status-badge';
import { ADMIN_KEYS } from '@/hooks/admin/use-admin';
import { adminApi } from '@/lib/admin/admin-api';
import { ADMIN_NAV_ITEMS, type AdminNavRouteId } from '@/lib/admin/admin-nav';
import { confirmLeave } from '@/lib/admin/unsaved-guard';
import { cn } from '@/lib/utils';

const ROUTE_ICONS: Record<AdminNavRouteId, LucideIcon> = {
  overview: LayoutDashboard,
  quotes: FileText,
  testimonials: MessageSquareQuote,
  'price-book': Tag,
  company: Building2,
  portfolio: Images,
  gdpr: ShieldCheck,
};

interface PaletteEntry {
  id: string;
  group: 'sections' | 'actions' | 'quotes';
  label: string;
  subtitle?: string;
  badge?: { label: string; tone: 'danger' | 'warning' | 'success' | 'info' | 'neutral' };
  amount?: string;
  icon: LucideIcon;
  onSelect: () => void;
}

function CommandPaletteBody({ onClose }: { onClose: () => void }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [query, setQuery] = React.useState('');
  const [debounced, setDebounced] = React.useState('');
  const [activeIndex, setActiveIndex] = React.useState(0);

  React.useEffect(() => {
    const trimmed = query.trim();
    if (trimmed.length < 2) return;
    const timer = window.setTimeout(() => setDebounced(trimmed), 300);
    return () => window.clearTimeout(timer);
  }, [query]);

  const effectiveDebounced = query.trim().length >= 2 ? debounced : '';

  const quoteSearch = useQuery({
    queryKey: ['admin', 'command-quotes', effectiveDebounced],
    queryFn: () => adminApi.listQuotes({ q: effectiveDebounced, limit: 6 }),
    enabled: effectiveDebounced.length >= 2,
    staleTime: 15 * 1000,
    retry: false,
  });

  const navigate = React.useCallback(
    (href: string) => {
      if (!confirmLeave()) return;
      onClose();
      router.push(href);
    },
    [onClose, router],
  );

  const normalized = query.trim().toLowerCase();

  const entries = React.useMemo<PaletteEntry[]>(() => {
    const list: PaletteEntry[] = [];

    for (const item of ADMIN_NAV_ITEMS) {
      const haystack = `${item.label} ${item.shortLabel} ${item.keywords.join(' ')}`.toLowerCase();
      if (!normalized || haystack.includes(normalized)) {
        list.push({
          id: `nav-${item.id}`,
          group: 'sections',
          label: item.label,
          subtitle: item.href,
          icon: ROUTE_ICONS[item.id],
          onSelect: () => navigate(item.href),
        });
      }
    }

    const actions: Array<{ id: string; label: string; keywords: string; icon: LucideIcon; run: () => void }> = [
      {
        id: 'act-open-queue',
        label: 'Apri coda preventivi da lavorare',
        keywords: 'coda da lavorare open preventivi sla',
        icon: ArrowRight,
        run: () => navigate('/admin/quotes?status=open'),
      },
      {
        id: 'act-refresh-kpis',
        label: 'Aggiorna KPI e contatori',
        keywords: 'aggiorna refresh kpi dati dashboard',
        icon: RefreshCw,
        run: () => {
          void queryClient.invalidateQueries({ queryKey: ADMIN_KEYS.kpisRoot });
          onClose();
        },
      },
      {
        id: 'act-home',
        label: 'Torna al sito principale',
        keywords: 'home sito principale esci pubblica',
        icon: Globe,
        run: () => navigate('/'),
      },
    ];

    for (const act of actions) {
      if (!normalized || `${act.label} ${act.keywords}`.toLowerCase().includes(normalized)) {
        list.push({
          id: act.id,
          group: 'actions',
          label: act.label,
          icon: act.icon,
          onSelect: act.run,
        });
      }
    }

    if (effectiveDebounced.length >= 2 && quoteSearch.data?.items) {
      for (const row of quoteSearch.data.items) {
        const chip = QUOTE_STATUS_CHIP[row.status];
        list.push({
          id: `quote-${row.project_id}`,
          group: 'quotes',
          label: row.quote_number || row.project_id,
          subtitle: row.client_display_name || 'Cliente senza nome',
          badge: chip,
          amount: formatEuro(row.grand_total),
          icon: FileText,
          onSelect: () => navigate(`/admin/quotes/${encodeURIComponent(row.project_id)}`),
        });
      }
    }

    return list;
  }, [normalized, effectiveDebounced, quoteSearch.data, navigate, onClose, queryClient]);

  const safeActiveIndex = entries.length === 0 ? 0 : Math.min(activeIndex, entries.length - 1);
  const activeOptionId = entries[safeActiveIndex] ? `admin-cmd-opt-${entries[safeActiveIndex].id}` : undefined;

  const handleKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setActiveIndex((idx) => (entries.length === 0 ? 0 : (idx + 1) % entries.length));
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActiveIndex((idx) => (entries.length === 0 ? 0 : (idx - 1 + entries.length) % entries.length));
    } else if (event.key === 'Enter' && entries[safeActiveIndex]) {
      event.preventDefault();
      entries[safeActiveIndex].onSelect();
    }
  };

  const sectionEntries = entries.filter((e) => e.group === 'sections');
  const actionEntries = entries.filter((e) => e.group === 'actions');
  const quoteEntries = entries.filter((e) => e.group === 'quotes');

  const renderGroup = (groupId: string, title: string, items: PaletteEntry[]) => {
    if (items.length === 0) return null;
    const labelId = `admin-cmd-group-${groupId}`;
    return (
      <div role="group" aria-labelledby={labelId} className="py-1.5">
        <p id={labelId} className="px-3 pb-1 text-xs font-medium text-ink-subtle select-none">
          {title}
        </p>
        {items.map((item) => {
          const flatIndex = entries.indexOf(item);
          const isSelected = flatIndex === safeActiveIndex;
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              id={`admin-cmd-opt-${item.id}`}
              type="button"
              role="option"
              aria-selected={isSelected}
              onMouseEnter={() => setActiveIndex(flatIndex)}
              onClick={item.onSelect}
              className={cn(
                'w-full flex items-center justify-between gap-3 rounded-xl px-3 min-h-11 text-left text-sm transition-colors select-none touch-manipulation cursor-pointer',
                'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                isSelected ? 'bg-primary-subtle text-primary-ink' : 'text-ink hover:bg-surface-muted',
              )}
            >
              <span className="flex items-center gap-2.5 min-w-0">
                <Icon className="h-4 w-4 shrink-0 text-ink-muted" aria-hidden="true" />
                <span className="min-w-0">
                  <span className="block font-medium truncate">{item.label}</span>
                  {item.subtitle && <span className="block text-xs text-ink-muted truncate">{item.subtitle}</span>}
                </span>
              </span>
              <span className="flex items-center gap-2 shrink-0">
                {item.badge && <StatusBadge tone={item.badge.tone}>{item.badge.label}</StatusBadge>}
                {item.amount && (
                  <span className="text-xs font-semibold tabular-nums text-ink">{item.amount}</span>
                )}
              </span>
            </button>
          );
        })}
      </div>
    );
  };

  return (
    <div className="flex flex-col max-h-[min(75vh,520px)]">
      <div className="flex items-center gap-2.5 border-b border-line px-4 py-3">
        <Search className="h-4 w-4 shrink-0 text-ink-muted" aria-hidden="true" />
        <input
          type="text"
          role="combobox"
          aria-expanded="true"
          aria-controls="admin-command-listbox"
          aria-activedescendant={activeOptionId}
          aria-label="Cerca sezione o preventivo"
          autoFocus
          value={query}
          onChange={(event) => {
            const next = event.target.value;
            setQuery(next);
            if (next.trim().length < 2) setDebounced('');
            setActiveIndex(0);
          }}
          onKeyDown={handleKeyDown}
          placeholder="Vai a una sezione o cerca preventivo (es. PRV-2026-…)"
          className="w-full bg-transparent text-base md:text-sm text-ink placeholder:text-ink-subtle focus:outline-hidden"
        />
        <kbd className="hidden sm:inline-block rounded-md border border-line bg-surface-muted px-1.5 py-0.5 text-[11px] font-medium text-ink-subtle">
          ESC
        </kbd>
      </div>

      <div
        id="admin-command-listbox"
        role="listbox"
        aria-label="Risultati ricerca rapida"
        className="flex-1 overflow-y-auto overscroll-contain p-2"
      >
        {renderGroup('sections', 'Sezioni', sectionEntries)}
        {renderGroup('actions', 'Azioni rapide', actionEntries)}

        {effectiveDebounced.length >= 2 && quoteSearch.isPending && (
          <div className="px-3 py-2 space-y-2" aria-label="Ricerca preventivi in corso">
            <Skeleton className="h-10 w-full rounded-xl" />
            <Skeleton className="h-10 w-full rounded-xl" />
          </div>
        )}

        {renderGroup('quotes', 'Preventivi trovati', quoteEntries)}

        {entries.length === 0 && !quoteSearch.isPending && (
          <p className="px-3 py-8 text-center text-sm text-ink-muted">
            Nessun risultato per &ldquo;{query.trim()}&rdquo;.
          </p>
        )}
      </div>
    </div>
  );
}

/**
 * Global keyboard-triggered command palette (`Cmd/Ctrl+K`).
 * Zero open/close transition duration per Emil Kowalski high-frequency keyboard action rule.
 */
export function AdminCommandPalette() {
  const { commandOpen, setCommandOpen } = useAdminShell();

  return (
    <DialogPrimitive.Root open={commandOpen} onOpenChange={setCommandOpen}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-ink/40" />
        <DialogPrimitive.Content
          aria-label="Ricerca rapida SYD Control"
          aria-describedby={undefined}
          className="fixed left-1/2 top-[14vh] z-50 w-[calc(100%-2rem)] max-w-xl -translate-x-1/2 rounded-2xl border border-line bg-surface text-ink shadow-3 outline-hidden"
        >
          <DialogPrimitive.Title className="sr-only">Ricerca rapida SYD Control</DialogPrimitive.Title>
          {commandOpen && <CommandPaletteBody onClose={() => setCommandOpen(false)} />}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
