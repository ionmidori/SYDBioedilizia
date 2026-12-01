'use client';

import * as React from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import {
  ArrowLeft,
  Building2,
  Globe,
  Images,
  LogOut,
  Menu,
  MessageSquareQuote,
  Search,
  ShieldCheck,
  Tag,
  type LucideIcon,
} from 'lucide-react';

import { BrandLogo } from '@/components/brand/BrandLogo';
import { useAdminShell } from '@/components/admin/AdminShellContext';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { useAdminKpis } from '@/hooks/admin/use-admin';
import { useAuth } from '@/hooks/useAuth';
import {
  ADMIN_MOBILE_TABS,
  ADMIN_SECONDARY_NAV_ITEMS,
  isAdminRouteActive,
  type AdminNavRouteId,
} from '@/lib/admin/admin-nav';
import { confirmLeave } from '@/lib/admin/unsaved-guard';
import { cn } from '@/lib/utils';
import type { AdminMe } from '@/types/admin-quote';

const SECONDARY_ICONS: Partial<Record<AdminNavRouteId, LucideIcon>> = {
  testimonials: MessageSquareQuote,
  'price-book': Tag,
  company: Building2,
  portfolio: Images,
  gdpr: ShieldCheck,
};

function guardLink(event: React.MouseEvent<HTMLAnchorElement>) {
  if (!confirmLeave()) event.preventDefault();
}

export function AdminMobileHeader({ me }: { me: AdminMe }) {
  const pathname = usePathname() ?? '/admin';
  const { logout } = useAuth();
  const { setCommandOpen } = useAdminShell();
  const kpis = useAdminKpis('30d');

  const toWork = kpis.data
    ? (kpis.data.by_status.pending_review ?? 0) + (kpis.data.by_status.in_review ?? 0)
    : 0;
  const pendingReviews = kpis.data?.testimonials.pending ?? 0;

  const isQuoteDossier = pathname.startsWith('/admin/quotes/');
  const activeIndex = ADMIN_MOBILE_TABS.findIndex((tab) => isAdminRouteActive(pathname, tab.href, tab.exact));

  return (
    <header className="md:hidden sticky top-0 z-30 w-full bg-surface border-b border-line pt-[env(safe-area-inset-top)]">
      {/* Row 1: Brand mark (-> /) + quick search + Menu dropdown */}
      <div className="min-h-16 py-2 px-4 flex items-center justify-between gap-3">
        <Link
          href="/"
          onClick={guardLink}
          title="Torna al sito principale"
          aria-label="SYD Control — Torna al sito principale"
          className="flex items-center gap-2.5 min-w-0 rounded-lg focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring select-none touch-manipulation"
        >
          <BrandLogo variant="mark" className="h-9 w-auto shrink-0" decorative />
          <span className="text-sm font-semibold tracking-tight text-ink truncate">SYD Control</span>
        </Link>

        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={() => setCommandOpen(true)}
            aria-label="Apri ricerca rapida"
            className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-xl border border-line bg-canvas text-ink-muted hover:text-ink hover:bg-surface-muted transition-colors touch-manipulation select-none cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            <Search className="h-4 w-4" aria-hidden="true" />
          </button>

          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                className="inline-flex min-h-11 shrink-0 items-center gap-1.5 rounded-xl border border-line bg-canvas px-3 text-xs font-semibold text-ink hover:bg-surface-muted transition-colors touch-manipulation select-none cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
              >
                <Menu className="h-4 w-4 text-ink-muted" aria-hidden="true" />
                <span>Menu</span>
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-60">
              <DropdownMenuLabel className="font-normal">
                <p className="text-xs font-medium text-ink truncate">{me.email ?? 'Amministratore'}</p>
                <p className="text-[11px] text-ink-muted">{me.mfa ? 'MFA verificato' : 'MFA non attivo'}</p>
              </DropdownMenuLabel>
              <DropdownMenuSeparator />
              {ADMIN_SECONDARY_NAV_ITEMS.map((item) => {
                const Icon = SECONDARY_ICONS[item.id];
                const badgeCount = item.id === 'testimonials' ? pendingReviews : 0;
                return (
                  <DropdownMenuItem key={item.id} asChild>
                    <Link href={item.href} onClick={guardLink} className="flex items-center justify-between gap-2">
                      <span className="flex items-center gap-2">
                        {Icon && <Icon className="h-4 w-4" aria-hidden="true" />}
                        <span>{item.label}</span>
                      </span>
                      {badgeCount > 0 && (
                        <span className="rounded-full bg-warning-subtle px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-warning-ink">
                          {badgeCount}
                        </span>
                      )}
                    </Link>
                  </DropdownMenuItem>
                );
              })}
              <DropdownMenuSeparator />
              <DropdownMenuItem asChild>
                <Link href="/" onClick={guardLink} className="flex items-center gap-2">
                  <Globe className="h-4 w-4" aria-hidden="true" />
                  <span>Torna al sito</span>
                </Link>
              </DropdownMenuItem>
              <DropdownMenuItem
                onSelect={() => {
                  if (confirmLeave()) void logout();
                }}
                className="flex items-center gap-2 text-danger-ink focus:text-danger-ink"
              >
                <LogOut className="h-4 w-4" aria-hidden="true" />
                <span>Esci</span>
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>

      {/* Row 2: Mobile 1 Top Segmented Control (or Back link on Quote Dossier) */}
      <div className="px-4 pb-2.5">
        {isQuoteDossier ? (
          <Link
            href="/admin/quotes"
            onClick={guardLink}
            className="inline-flex min-h-11 items-center gap-1.5 rounded-xl px-2 text-sm font-medium text-primary-ink hover:bg-primary-subtle transition-colors touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            <span>Torna ai Preventivi</span>
          </Link>
        ) : (
          <nav
            aria-label="Sezioni principali mobile"
            className="relative grid grid-cols-2 rounded-xl bg-surface-muted p-1"
          >
            {activeIndex >= 0 && (
              <span
                aria-hidden="true"
                data-testid="admin-mobile-segmented-indicator"
                className="pointer-events-none absolute inset-y-1 left-1 w-[calc((100%-0.5rem)/2)] rounded-lg bg-surface border border-line/70 shadow-2xs transition-transform duration-200 ease-out motion-reduce:transition-none"
                style={{ transform: `translateX(${activeIndex * 100}%)` }}
              />
            )}
            {ADMIN_MOBILE_TABS.map((tab, index) => {
              const isActive = index === activeIndex;
              const count = tab.id === 'quotes' ? toWork : 0;
              return (
                <Link
                  key={tab.id}
                  href={tab.href}
                  onClick={guardLink}
                  aria-current={isActive ? 'page' : undefined}
                  className={cn(
                    'relative z-10 flex min-h-11 items-center justify-center gap-1 rounded-lg px-2 text-xs font-semibold transition-colors touch-manipulation select-none',
                    'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                    isActive ? 'text-ink' : 'text-ink-muted',
                  )}
                >
                  <span className="truncate">{tab.shortLabel}</span>
                  {count > 0 && (
                    <span className="text-[11px] font-medium text-ink-muted tabular-nums">{count}</span>
                  )}
                </Link>
              );
            })}
          </nav>
        )}
      </div>
    </header>
  );
}
