'use client';

import * as React from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { ArrowRight, ChevronRight, Search } from 'lucide-react';

import { useAdminShell } from '@/components/admin/AdminShellContext';
import { useAdminKpis } from '@/hooks/admin/use-admin';
import { resolveAdminBreadcrumb } from '@/lib/admin/admin-nav';
import { confirmLeave } from '@/lib/admin/unsaved-guard';

export function AdminDesktopHeader() {
  const pathname = usePathname() ?? '/admin';
  const { collapsed, setCommandOpen, breadcrumbLabel } = useAdminShell();
  const kpis = useAdminKpis('30d');

  const crumbs = resolveAdminBreadcrumb(pathname, breadcrumbLabel);
  const toWork = kpis.data
    ? (kpis.data.by_status.pending_review ?? 0) + (kpis.data.by_status.in_review ?? 0)
    : 0;
  const onQuotes = pathname.startsWith('/admin/quotes');

  return (
    <header className="hidden md:flex sticky top-0 z-20 h-[60px] shrink-0 items-center justify-between gap-4 border-b border-line bg-surface px-6">
      <nav aria-label="Breadcrumb" className="flex items-center gap-1.5 text-sm min-w-0">
        {crumbs.map((crumb, index) => {
          const isLast = index === crumbs.length - 1;
          return (
            <React.Fragment key={`${crumb}-${index}`}>
              {index > 0 && <ChevronRight className="h-3.5 w-3.5 shrink-0 text-ink-subtle" aria-hidden="true" />}
              <span
                className={
                  isLast ? 'font-semibold text-ink truncate' : 'text-ink-muted truncate'
                }
                aria-current={isLast ? 'page' : undefined}
              >
                {crumb}
              </span>
            </React.Fragment>
          );
        })}
      </nav>

      <div className="flex items-center gap-2 shrink-0">
        {collapsed && (
          <button
            type="button"
            onClick={() => setCommandOpen(true)}
            className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-line bg-canvas px-3 text-xs font-medium text-ink-muted hover:text-ink hover:bg-surface-muted transition-colors select-none touch-manipulation cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            <Search className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Cerca</span>
            <kbd className="rounded border border-line bg-surface px-1 py-0.5 text-[10px] tabular-nums">⌘K</kbd>
          </button>
        )}

        {!onQuotes && toWork > 0 && (
          <Link
            href="/admin/quotes?status=open"
            onClick={(event) => {
              if (!confirmLeave()) event.preventDefault();
            }}
            className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-primary px-3.5 text-xs font-semibold text-on-primary hover:bg-primary-hover transition-colors select-none touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            <span>Lavora coda</span>
            <span className="rounded-md bg-primary-hover px-1.5 py-0.5 tabular-nums">{toWork}</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        )}
      </div>
    </header>
  );
}
