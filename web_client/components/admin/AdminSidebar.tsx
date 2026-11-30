'use client';

import * as React from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import {
  ArrowUpRight,
  Building2,
  ChevronsUpDown,
  FileText,
  Globe,
  Images,
  LayoutDashboard,
  LogOut,
  MessageSquareQuote,
  PanelLeftClose,
  PanelLeftOpen,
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
import { StatusBadge } from '@/components/ui/status-badge';
import { useAdminKpis } from '@/hooks/admin/use-admin';
import { useAuth } from '@/hooks/useAuth';
import { ADMIN_NAV_GROUPS, isAdminRouteActive, type AdminNavRouteId } from '@/lib/admin/admin-nav';
import { confirmLeave } from '@/lib/admin/unsaved-guard';
import { cn } from '@/lib/utils';
import type { AdminMe } from '@/types/admin-quote';

const NAV_ICONS: Record<AdminNavRouteId, LucideIcon> = {
  overview: LayoutDashboard,
  quotes: FileText,
  testimonials: MessageSquareQuote,
  'price-book': Tag,
  company: Building2,
  portfolio: Images,
  gdpr: ShieldCheck,
};

function guardLink(event: React.MouseEvent<HTMLAnchorElement>) {
  if (!confirmLeave()) event.preventDefault();
}

function getInitials(email?: string | null): string {
  if (!email) return 'A';
  return email.trim().slice(0, 2).toUpperCase();
}

export function AdminSidebar({ me }: { me: AdminMe }) {
  const pathname = usePathname() ?? '/admin';
  const { logout } = useAuth();
  const { collapsed, toggleCollapsed, setCommandOpen } = useAdminShell();
  const kpis = useAdminKpis('30d');

  // Silently default to zero when KPIs are loading or unavailable — never block navigation.
  const toWork = kpis.data
    ? (kpis.data.by_status.pending_review ?? 0) + (kpis.data.by_status.in_review ?? 0)
    : 0;
  const pendingReviews = kpis.data?.testimonials.pending ?? 0;
  const gdprAlert = (kpis.data?.gdpr_health.incomplete_erasure_jobs ?? 0) > 0;

  return (
    <aside
      data-state={collapsed ? 'collapsed' : 'expanded'}
      aria-label="Navigazione SYD Control"
      className={cn(
        'hidden md:flex flex-col shrink-0 sticky top-0 h-[100dvh] bg-surface border-r border-line text-ink z-30',
        'transition-[width] duration-200 ease-out motion-reduce:transition-none',
        collapsed ? 'w-[72px]' : 'w-60',
      )}
    >
      {/* Brand header — clicking SYD Control returns to homepage `/` with unsaved guard */}
      <div
        className={cn(
          'flex items-center border-b border-line min-h-[68px] py-2.5 shrink-0',
          collapsed ? 'flex-col justify-center gap-1 px-2' : 'justify-between px-4 gap-2',
        )}
      >
        <Link
          href="/"
          onClick={guardLink}
          title="Torna al sito principale"
          aria-label="SYD Control — Torna al sito principale"
          className={cn(
            'flex items-center gap-2.5 min-w-0 rounded-lg focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring select-none touch-manipulation',
            collapsed ? 'justify-center p-1' : 'py-0.5',
          )}
        >
          <BrandLogo variant="mark" className="h-9 w-auto shrink-0" decorative />
          {!collapsed && (
            <span className="min-w-0">
              <span className="block text-sm font-semibold tracking-tight text-ink truncate leading-tight">
                SYD Control
              </span>
              <span className="inline-flex items-center gap-0.5 text-xs text-ink-muted leading-tight">
                Torna al sito
                <ArrowUpRight className="w-3 h-3 shrink-0" aria-hidden="true" />
              </span>
            </span>
          )}
        </Link>

        <button
          type="button"
          onClick={toggleCollapsed}
          aria-label={collapsed ? 'Espandi barra laterale' : 'Comprimi barra laterale'}
          title={collapsed ? 'Espandi barra laterale (Ctrl+B)' : 'Comprimi barra laterale (Ctrl+B)'}
          className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-xl text-ink-muted hover:text-ink hover:bg-surface-muted transition-colors select-none touch-manipulation cursor-pointer focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
        >
          {collapsed ? (
            <PanelLeftOpen className="h-4 w-4" aria-hidden="true" />
          ) : (
            <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
          )}
        </button>
      </div>

      {/* Command Palette trigger */}
      <div className="px-3 pt-3 shrink-0">
        <button
          type="button"
          onClick={() => setCommandOpen(true)}
          aria-label="Apri ricerca rapida"
          title="Cerca o vai a… (Ctrl+K)"
          className={cn(
            'w-full flex items-center gap-2 rounded-xl border border-line bg-canvas min-h-11 px-3 text-sm text-ink-muted',
            'hover:text-ink hover:bg-surface-muted transition-colors select-none touch-manipulation cursor-pointer',
            'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
            collapsed ? 'justify-center px-0' : 'justify-between',
          )}
        >
          <span className="flex items-center gap-2 min-w-0">
            <Search className="h-4 w-4 shrink-0" aria-hidden="true" />
            {!collapsed && <span className="truncate">Cerca o vai a…</span>}
          </span>
          {!collapsed && (
            <kbd className="rounded-md border border-line bg-surface px-1.5 py-0.5 text-[11px] font-medium text-ink-subtle tabular-nums">
              ⌘K
            </kbd>
          )}
        </button>
      </div>

      {/* Primary & secondary navigation groups */}
      <div className="flex-1 overflow-y-auto overflow-x-hidden px-3 py-4">
        <nav aria-label="Sezioni della console" className="space-y-5">
          {ADMIN_NAV_GROUPS.map((group) => (
            <div key={group.id} className="space-y-1">
              {!collapsed && (
                <p className="px-2.5 pb-1 text-xs font-medium text-ink-subtle select-none">{group.label}</p>
              )}
              {group.items.map((item) => {
                const Icon = NAV_ICONS[item.id];
                const active = isAdminRouteActive(pathname, item.href, item.exact);
                const badgeCount =
                  item.id === 'quotes' ? toWork : item.id === 'testimonials' ? pendingReviews : 0;
                const showGdprAlert = item.id === 'gdpr' && gdprAlert;

                return (
                  <Link
                    key={item.id}
                    href={item.href}
                    onClick={guardLink}
                    aria-current={active ? 'page' : undefined}
                    title={collapsed ? item.label : undefined}
                    className={cn(
                      'relative flex items-center gap-2.5 rounded-xl px-2.5 min-h-11 text-sm font-medium transition-colors select-none touch-manipulation',
                      'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                      collapsed ? 'justify-center px-0' : 'justify-between',
                      active
                        ? 'bg-primary-subtle text-primary-ink'
                        : 'text-ink-muted hover:text-ink hover:bg-surface-muted',
                    )}
                  >
                    <span className="flex items-center gap-2.5 min-w-0">
                      <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                      {!collapsed && <span className="truncate">{item.label}</span>}
                    </span>

                    {!collapsed && badgeCount > 0 && (
                      <span
                        data-testid={`sidebar-badge-${item.id}`}
                        className={cn(
                          'inline-flex min-w-6 items-center justify-center rounded-md px-1.5 py-0.5 text-xs font-semibold tabular-nums',
                          active ? 'bg-surface text-primary-ink' : 'bg-canvas text-ink-muted',
                        )}
                      >
                        {badgeCount}
                      </span>
                    )}

                    {collapsed && badgeCount > 0 && (
                      <span
                        data-testid={`sidebar-badge-${item.id}`}
                        aria-hidden="true"
                        className="absolute right-2 top-2 h-2 w-2 rounded-full bg-primary"
                      />
                    )}

                    {showGdprAlert && (
                      <>
                        <span
                          data-testid="sidebar-gdpr-alert"
                          aria-hidden="true"
                          className={cn(
                            'h-2 w-2 rounded-full bg-warning shrink-0',
                            collapsed && 'absolute right-2 top-2',
                          )}
                        />
                        <span className="sr-only">(cancellazioni GDPR incomplete)</span>
                      </>
                    )}
                  </Link>
                );
              })}
            </div>
          ))}
        </nav>
      </div>

      {/* Footer Account Dropdown */}
      <div className="border-t border-line p-3 shrink-0">
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              aria-label={me.email ?? 'Account amministratore'}
              className={cn(
                'w-full flex items-center gap-2.5 rounded-xl p-2 min-h-11 text-left hover:bg-surface-muted transition-colors select-none touch-manipulation cursor-pointer',
                'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
                collapsed ? 'justify-center' : 'justify-between',
              )}
            >
              <span className="flex items-center gap-2.5 min-w-0">
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-line bg-primary-subtle text-xs font-semibold text-primary-ink">
                  {getInitials(me.email)}
                </span>
                {!collapsed && (
                  <span className="min-w-0">
                    <span
                      data-testid="admin-email"
                      className="block text-xs font-medium text-ink truncate leading-tight"
                    >
                      {me.email ?? 'Admin'}
                    </span>
                    <span className="block text-[11px] text-ink-muted leading-tight mt-0.5">
                      {me.mfa ? 'MFA attivo' : 'MFA non attivo'}
                    </span>
                  </span>
                )}
              </span>
              {!collapsed && <ChevronsUpDown className="h-4 w-4 shrink-0 text-ink-subtle" aria-hidden="true" />}
              {collapsed && (
                <span data-testid="admin-email" className="sr-only">
                  {me.email ?? 'Admin'}
                </span>
              )}
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent side="top" align="start" className="w-60">
            <DropdownMenuLabel className="font-normal space-y-1.5">
              <p className="text-sm font-medium text-ink truncate">{me.email ?? 'Amministratore'}</p>
              <StatusBadge tone={me.mfa ? 'success' : 'warning'}>
                {me.mfa ? 'MFA verificato' : 'MFA non attivo'}
              </StatusBadge>
            </DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuItem asChild>
              <Link href="/" onClick={guardLink} className="flex items-center gap-2">
                <Globe className="h-4 w-4" aria-hidden="true" />
                <span>Torna al sito</span>
              </Link>
            </DropdownMenuItem>
            <DropdownMenuSeparator />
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
    </aside>
  );
}
