'use client';

import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { CheckCircle2, Download, History, Plus, Save, Search } from 'lucide-react';

import { SaveDialog } from '@/components/admin/SaveDialog';
import { HistoryPanel } from '@/components/admin/price-book/HistoryPanel';
import { PriceBookRow } from '@/components/admin/price-book/PriceBookRow';
import { Skeleton } from '@/components/ui/skeleton';
import { usePriceBook, useSavePriceBook } from '@/hooks/admin/use-admin';
import { useUnsavedGuard } from '@/hooks/admin/use-unsaved-guard';
import {
  categoriesOf,
  diffCounts,
  emptyItem,
  filterRows,
  firstProblem,
  hasIssues,
  itemsEqual,
  toCsv,
  validatePriceBook,
} from '@/lib/admin/price-book-logic';
import type { PriceBookItem } from '@/types/admin-price-book';

const PAGE_SIZE = 40;

/**
 * Unsaved edits, tied to the version they started from. `savedAs` is the ETag
 * the server returned for them: the draft stays on screen until the refetched
 * price book carries it, so a save never flashes the old prices.
 */
interface Draft {
  baseEtag: string;
  savedAs: string | null;
  items: PriceBookItem[];
}

export function PriceBookSkeleton() {
  return (
    <div role="status" aria-label="Caricamento" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-2">
          <Skeleton className="h-7 w-40 rounded-lg" />
          <Skeleton className="h-4 w-64 rounded" />
        </div>
        <div className="flex gap-2">
          <Skeleton className="h-11 w-28 rounded-xl" />
          <Skeleton className="h-11 w-32 rounded-xl" />
        </div>
      </div>
      <div className="flex flex-wrap gap-2">
        <Skeleton className="h-11 flex-1 min-w-[14rem] rounded-xl" />
        <Skeleton className="h-11 w-44 rounded-xl" />
        <Skeleton className="h-11 w-32 rounded-xl" />
      </div>
      {Array.from({ length: 5 }, (_, i) => (
        <Skeleton key={i} className="h-16 w-full rounded-2xl" />
      ))}
    </div>
  );
}

/**
 * The price list the AI quotes with. Every save is versioned (If-Match) and
 * recorded with who/when/why; prices reach new quotes within a minute.
 */
export function PriceBookEditor() {
  const router = useRouter();
  const pathname = usePathname() ?? '/admin/price-book';
  const searchParams = useSearchParams();
  const urlQuery = searchParams.get('q') ?? '';
  const urlCategory = searchParams.get('category') ?? '';

  const book = usePriceBook();
  const save = useSavePriceBook();
  const categoryListId = useId();

  const urlKey = `${urlCategory}|${urlQuery}`;
  const [prevUrlKey, setPrevUrlKey] = useState(urlKey);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [query, setQuery] = useState(urlQuery);
  const [category, setCategory] = useState(urlCategory);
  const [page, setPage] = useState(0);
  const [openIndex, setOpenIndex] = useState<number | null>(null);
  const [showErrors, setShowErrors] = useState(false);
  const [saveOpen, setSaveOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  // CSS selector to focus after the next render (a new row, the first bad field…).
  const focusAfterRender = useRef<string | null>(null);

  if (urlKey !== prevUrlKey) {
    setPrevUrlKey(urlKey);
    if (query.trim() !== urlQuery) setQuery(urlQuery);
    setCategory(urlCategory);
  }

  const syncFiltersUrl = (nextCategory: string, nextQuery: string) => {
    const params = new URLSearchParams();
    if (nextCategory) params.set('category', nextCategory);
    if (nextQuery.trim()) params.set('q', nextQuery.trim());
    const qs = params.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  };

  const saved = useMemo(() => book.data?.items ?? [], [book.data]);
  const etag = book.data?.etag ?? '';
  const activeDraft = draft && draft.savedAs && draft.savedAs === etag ? null : draft;
  const awaitingRefresh = !!activeDraft?.savedAs && book.isFetching;
  const items = activeDraft?.items ?? saved;
  const dirty = activeDraft !== null && !itemsEqual(activeDraft.items, saved);

  // Closing the tab, reloading or using the console menu asks first while edits are unsaved.
  useUnsavedGuard('price-book', dirty);
  useEffect(() => {
    const selector = focusAfterRender.current;
    if (!selector) return;
    focusAfterRender.current = null;
    const target = document.querySelector<HTMLElement>(selector);
    target?.focus();
    target?.scrollIntoView?.({ block: 'center' });
  });

  const issues = useMemo(() => validatePriceBook(items), [items]);
  const rows = useMemo(() => filterRows(items, query, category), [items, query, category]);
  const categories = useMemo(() => categoriesOf(items), [items]);
  const savedBySku = useMemo(() => new Map(saved.map((i) => [i.sku, i])), [saved]);

  if (book.isPending) {
    return <PriceBookSkeleton />;
  }
  if (book.isError) {
    return (
      <div role="alert" className="py-10 text-center text-sm text-danger-ink">
        Impossibile caricare il listino. Riprova tra poco.
      </div>
    );
  }

  const stale = activeDraft !== null && !awaitingRefresh && activeDraft.baseEtag !== etag;
  const busy = awaitingRefresh || save.isPending;
  const counts = diffCounts(saved, items);
  const pageCount = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const currentPage = Math.min(page, pageCount - 1);
  const visible = rows.slice(currentPage * PAGE_SIZE, (currentPage + 1) * PAGE_SIZE);

  const edit = (next: PriceBookItem[]) => {
    setNotice(null);
    // Built on the version the server returned for the previous save, if its refetch has not arrived yet.
    setDraft({ baseEtag: activeDraft?.savedAs ?? activeDraft?.baseEtag ?? etag, savedAs: null, items: next });
  };

  const reload = () => {
    setDraft(null);
    setShowErrors(false);
    setOpenIndex(null);
    setNotice(null);
    save.reset();
    void book.refetch();
  };

  const jumpToProblem = () => {
    const problem = firstProblem(issues);
    if (!problem) return;
    // Clear the filters so the line is on screen, go to its page, open its details if the error is there.
    setQuery('');
    setCategory('');
    syncFiltersUrl('', '');
    setPage(Math.floor(problem.index / PAGE_SIZE));
    if (problem.inDetails) setOpenIndex(problem.index);
    focusAfterRender.current = '[data-testid="pb-row"] [aria-invalid="true"]';
  };

  const startSave = () => {
    if (hasIssues(issues)) {
      setShowErrors(true);
      jumpToProblem();
      return;
    }
    setSaveOpen(true);
  };

  const confirmSave = (reason: string | null) => {
    if (!activeDraft || stale) return;
    save.mutate(
      { etag, body: { items: activeDraft.items, reason } },
      {
        onSuccess: (result) => {
          setDraft((prev) => (prev ? { ...prev, savedAs: result.etag } : prev));
          setSaveOpen(false);
          setShowErrors(false);
          setNotice(
            `Listino salvato (versione ${result.version}): ${result.added} aggiunte, ${result.changed} modificate, ${result.removed} rimosse.`,
          );
        },
      },
    );
  };

  const exportCsv = () => {
    // The saved version, under its version number: an export is never mistaken for the live list
    // when it holds unsaved edits.
    const url = URL.createObjectURL(new Blob([`﻿${toCsv(saved)}`], { type: 'text/csv;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `listino-syd-v${book.data.version}.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  };

  const markOf = (item: PriceBookItem): 'new' | 'changed' | null => {
    const original = savedBySku.get(item.sku);
    if (!original) return 'new';
    return itemsEqual([original], [item]) ? null : 'changed';
  };

  const ignored = book.data.ignored_document;
  const assemblyProblems = book.data.assembly_problems ?? [];
  const changes = counts.added + counts.changed + counts.removed;

  return (
    <section className="space-y-5" aria-labelledby="pb-title" data-testid="price-book">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 id="pb-title" className="text-2xl font-semibold">
            Listino prezzi
          </h1>
          <p className="text-sm text-ink-muted">
            {items.length} voci · versione {book.data.version}
            {book.data.source === 'seed' ? ' (listino di base, mai modificato)' : ''}. È il listino con cui
            l&apos;assistente prepara i preventivi.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setHistoryOpen((v) => !v)}
            aria-pressed={historyOpen}
            className="inline-flex min-h-11 items-center gap-1.5 px-3.5 rounded-xl border border-line text-sm hover:bg-surface transition-colors select-none touch-manipulation cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            <History className="w-4 h-4" aria-hidden="true" /> Storico
          </button>
          <button
            type="button"
            onClick={exportCsv}
            data-testid="pb-export"
            className="inline-flex min-h-11 items-center gap-1.5 px-3.5 rounded-xl border border-line text-sm hover:bg-surface transition-colors select-none touch-manipulation cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            <Download className="w-4 h-4" aria-hidden="true" /> Esporta CSV{dirty ? ' (versione salvata)' : ''}
          </button>
        </div>
      </div>

      {ignored && (
        <p role="status" data-testid="pb-ignored" className="rounded-xl border border-warning/30 bg-warning-subtle px-4 py-3 text-sm text-warning-ink">
          Nel database c&apos;era un listino salvato da un altro strumento, senza versione: non viene usato. Qui vedi il
          listino di base; modifica una voce e salva per sostituirlo.
        </p>
      )}
      {book.data.assembly_library_ok === false && (
        <p role="status" data-testid="pb-assembly-library-broken" className="rounded-xl border border-warning/30 bg-warning-subtle px-4 py-3 text-sm text-warning-ink">
          La libreria dei pacchetti di lavorazioni non è stata caricata: i preventivi AI vengono preparati senza
          pacchetti e il salvataggio non può proteggerne le voci. Avvisa lo sviluppo.
        </p>
      )}
      {assemblyProblems.length > 0 && (
        <div role="status" data-testid="pb-assembly-problems" className="rounded-xl border border-warning/30 bg-warning-subtle px-4 py-3 text-sm text-warning-ink">
          <p>
            Alcune voci usate dai pacchetti di lavorazioni mancano o hanno un&apos;unità diversa: i preventivi AI le
            scartano. Ripristinale o avvisa lo sviluppo.
          </p>
          <ul className="mt-2 list-disc pl-5">
            {assemblyProblems.map((p) => (
              <li key={p.sku}>
                {p.sku} — {p.kind === 'missing' ? 'mancante' : `unità attesa ${p.expected_unit}, trovata ${p.actual_unit ?? '—'}`}{' '}
                — {p.assemblies.join(', ')}
              </li>
            ))}
          </ul>
        </div>
      )}
      {notice && (
        <p role="status" data-testid="notice" className="flex items-center gap-2 rounded-xl border border-success/30 bg-success-subtle px-4 py-3 text-sm text-success-ink">
          <CheckCircle2 className="w-4 h-4 shrink-0" aria-hidden /> {notice}
        </p>
      )}
      {stale && (
        <div role="alert" data-testid="stale-banner" className="flex flex-wrap items-center gap-3 rounded-xl border border-warning/30 bg-warning-subtle px-4 py-3 text-sm text-warning-ink">
          <span className="flex-1 min-w-[12rem]">
            Il listino è stato modificato da un altro admin: le tue modifiche non salvate partono da una versione
            precedente.
          </span>
          <button
            type="button"
            onClick={reload}
            className="min-h-11 px-3 rounded-xl border border-warning/40 hover:bg-warning-subtle transition-colors select-none touch-manipulation cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            Scarta le mie modifiche e ricarica
          </button>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <div className="relative flex-1 min-w-[14rem] sm:max-w-sm">
          <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-ink-subtle" aria-hidden />
          <label htmlFor="pb-search" className="sr-only">
            Cerca nel listino
          </label>
          <input
            id="pb-search"
            value={query}
            onChange={(e) => {
              const next = e.target.value;
              setQuery(next);
              setPage(0);
              syncFiltersUrl(category, next);
            }}
            placeholder="Cerca per SKU, descrizione, categoria…"
            data-testid="pb-search"
            className="w-full min-h-11 pl-9 pr-3 py-2 rounded-xl bg-surface border border-line text-base md:text-sm focus:outline-hidden focus:ring-2 focus:ring-ring"
          />
        </div>
        <label className="sr-only" htmlFor="pb-category">
          Filtra per categoria
        </label>
        <select
          id="pb-category"
          value={category}
          onChange={(e) => {
            const next = e.target.value;
            setCategory(next);
            setPage(0);
            syncFiltersUrl(next, query);
          }}
          className="min-h-11 px-3 py-2 rounded-xl bg-surface border border-line text-base md:text-sm focus:outline-hidden focus:ring-2 focus:ring-ring"
        >
          <option value="">Tutte le categorie</option>
          {categories.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={() => {
            const next = [emptyItem(items), ...items];
            edit(next);
            setQuery('');
            setCategory('');
            syncFiltersUrl('', '');
            setPage(0);
            setOpenIndex(0);
            focusAfterRender.current = '[data-testid="pb-sku-0"]';
          }}
          disabled={busy}
          data-testid="pb-add"
          className="inline-flex min-h-11 items-center gap-1.5 px-3.5 rounded-xl border border-line text-sm hover:bg-surface transition-colors select-none touch-manipulation disabled:opacity-50 cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
        >
          <Plus className="w-4 h-4" aria-hidden="true" /> Aggiungi voce
        </button>
        <div className="ml-auto flex items-center gap-2">
          {dirty && (
            <button
              type="button"
              onClick={reload}
              disabled={busy}
              data-testid="pb-discard"
              className="min-h-11 px-3.5 rounded-xl border border-line text-sm hover:bg-surface transition-colors select-none touch-manipulation disabled:opacity-50 cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
            >
              Annulla modifiche
            </button>
          )}
          <button
            type="button"
            onClick={startSave}
            disabled={!dirty || stale || busy}
            data-testid="pb-save"
            className="inline-flex min-h-11 items-center gap-1.5 px-4 rounded-xl bg-primary hover:bg-primary-hover text-on-primary transition-colors text-sm font-medium select-none touch-manipulation disabled:opacity-50 cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            <Save className="w-4 h-4" aria-hidden="true" />
            Salva{dirty ? ` (${changes})` : ''}
          </button>
        </div>
      </div>

      {showErrors && hasIssues(issues) && (
        <div role="alert" data-testid="pb-issues" className="rounded-xl border border-danger/30 bg-danger-subtle px-4 py-3 text-sm text-danger-ink">
          Correggi i campi evidenziati prima di salvare ({issues.rows.size} voci con problemi).{' '}
          {issues.rows.size > 0 && (
            <button type="button" onClick={jumpToProblem} className="underline cursor-pointer" data-testid="pb-jump">
              Vai alla prima
            </button>
          )}
          {issues.list.map((message) => (
            <p key={message}>{message}</p>
          ))}
        </div>
      )}

      <datalist id={categoryListId}>
        {categories.map((c) => (
          <option key={c} value={c} />
        ))}
      </datalist>

      {rows.length === 0 ? (
        <p className="py-12 text-center text-sm text-ink-muted" data-testid="pb-empty">
          Nessuna voce corrisponde alla ricerca.
        </p>
      ) : (
        <fieldset disabled={busy} className="contents" aria-label="Voci del listino">
        <ul className="space-y-2">
          {visible.map(({ item, index }) => (
            <PriceBookRow
              key={index}
              index={index}
              item={item}
              errors={showErrors ? issues.rows.get(index) : undefined}
              mark={markOf(item)}
              open={openIndex === index}
              categoryListId={categoryListId}
              onChange={(patch) => edit(items.map((it, i) => (i === index ? { ...it, ...patch } : it)))}
              onToggle={() => setOpenIndex(openIndex === index ? null : index)}
              onRemove={() => {
                edit(items.filter((_, i) => i !== index));
                setOpenIndex(null);
                focusAfterRender.current = '[data-testid="pb-add"]';
              }}
            />
          ))}
        </ul>
        </fieldset>
      )}

      {pageCount > 1 && (
        <nav aria-label="Pagine del listino" className="flex items-center justify-center gap-3 text-sm">
          <button
            type="button"
            onClick={() => setPage(currentPage - 1)}
            disabled={currentPage === 0}
            className="min-h-11 px-3.5 rounded-xl border border-line hover:bg-surface transition-colors select-none touch-manipulation disabled:opacity-40 cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            Precedente
          </button>
          <span className="tabular-nums text-ink-muted">
            {currentPage + 1} / {pageCount}
          </span>
          <button
            type="button"
            onClick={() => setPage(currentPage + 1)}
            disabled={currentPage >= pageCount - 1}
            className="min-h-11 px-3.5 rounded-xl border border-line hover:bg-surface transition-colors select-none touch-manipulation disabled:opacity-40 cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            Successiva
          </button>
        </nav>
      )}

      {historyOpen && <HistoryPanel />}

      <SaveDialog
        open={saveOpen}
        onOpenChange={(open) => {
          setSaveOpen(open);
          if (!open) save.reset();
        }}
        title="Salvare il listino?"
        description="L'assistente userà i nuovi prezzi dai prossimi preventivi (entro un minuto su tutti i server). Ogni versione resta nello storico."
        summary={
          <dl className="grid grid-cols-3 gap-3 text-center" data-testid="save-counts">
            <Count label="Aggiunte" value={counts.added} tone="text-success-ink" />
            <Count label="Modificate" value={counts.changed} tone="text-warning-ink" />
            <Count label="Rimosse" value={counts.removed} tone="text-danger-ink" />
          </dl>
        }
        confirmLabel="Salva listino"
        reasonPlaceholder="Es. Aggiornamento prezzi 2026"
        pending={save.isPending}
        error={save.error}
        onConfirm={confirmSave}
        onReload={() => {
          setSaveOpen(false);
          reload();
        }}
      />
    </section>
  );
}

function Count({ label, value, tone }: { label: string; value: number; tone: string }) {
  return (
    <div className="rounded-xl border border-line py-2 flex flex-col-reverse">
      <dt className="text-xs text-ink-muted">{label}</dt>
      <dd className={`text-2xl font-semibold tabular-nums ${tone}`}>{value}</dd>
    </div>
  );
}
