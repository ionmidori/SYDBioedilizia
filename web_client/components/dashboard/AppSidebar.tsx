'use client';

import * as React from 'react';
import Link from 'next/link';
import NextImage from 'next/image';
import { usePathname, useRouter } from 'next/navigation';
import {
    Building2,
    ChevronsUpDown,
    FileText,
    Globe,
    Images,
    LayoutDashboard,
    LogOut,
    PanelLeftClose,
    PanelLeftOpen,
    User as UserIcon,
    type LucideIcon,
} from 'lucide-react';

import { BrandLogo } from '@/components/brand/BrandLogo';
import { useDashboardDrawers } from '@/components/dashboard/DashboardDrawerContext';
import { useSidebar } from '@/components/dashboard/SidebarProvider';
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuLabel,
    DropdownMenuSeparator,
    DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { useAuth } from '@/hooks/useAuth';
import { useChatContext } from '@/hooks/useChatContext';
import { useHouseFiles } from '@/hooks/useHouseFiles';
import { useHouseQuote, useQuoteHistory } from '@/hooks/use-house-quote';
import { useProject } from '@/hooks/use-project';
import { useQuotes } from '@/hooks/use-quotes';
import {
    DASHBOARD_NAV_ITEMS,
    countVisibleQuotes,
    hasActionableDraft,
    type DashboardRouteId,
} from '@/lib/dashboard-nav';
import { computeRoomReadiness } from '@/lib/house-readiness';
import { cn } from '@/lib/utils';

const NAV_ICONS: Record<DashboardRouteId, LucideIcon> = {
    overview: LayoutDashboard,
    gallery: Images,
    quotes: FileText,
};

function getInitials(displayName?: string | null, email?: string | null): string {
    if (displayName && displayName.trim().length > 0) {
        return displayName
            .trim()
            .split(/\s+/)
            .slice(0, 2)
            .map((part) => part[0]?.toUpperCase() ?? '')
            .join('');
    }
    if (email && email.length > 0) {
        return email[0].toUpperCase();
    }
    return 'U';
}

export function AppSidebar({ className, ...props }: React.ComponentProps<'aside'>) {
    const pathname = usePathname();
    const router = useRouter();
    const { logout, user } = useAuth();
    const { state, open, toggleSidebar } = useSidebar();
    const { openRoom, openHouseDetails } = useDashboardDrawers();
    const { userChatId, rooms } = useChatContext();
    const { assets } = useHouseFiles(userChatId);
    const { data: houseQuote } = useHouseQuote(userChatId);
    const { data: history } = useQuoteHistory(userChatId, Boolean(houseQuote?.sent_at));
    const { data: quotes = [] } = useQuotes();
    const { data: project } = useProject(userChatId ?? '');

    const visibleQuotesCount = React.useMemo(
        () => countVisibleQuotes(userChatId, houseQuote, quotes),
        [userChatId, houseQuote, quotes],
    );

    const draftPending = React.useMemo(
        () => hasActionableDraft(houseQuote, history),
        [houseQuote, history],
    );

    const readinessList = React.useMemo(
        () => computeRoomReadiness(rooms, assets, houseQuote),
        [rooms, assets, houseQuote],
    );

    const handleLogout = React.useCallback(async () => {
        try {
            await logout();
            router.push('/');
        } catch (error) {
            console.error('Logout failed:', error);
        }
    }, [logout, router]);

    const handleRoomClick = React.useCallback(
        (roomId: string) => {
            if (pathname === '/dashboard/gallery') {
                router.push(`/dashboard/gallery?room=${encodeURIComponent(roomId)}`);
                return;
            }
            openRoom(roomId);
        },
        [pathname, router, openRoom],
    );

    if (!user) return null;

    const collapsed = !open;
    const street = project?.construction_details?.address?.street?.trim();
    const footage = project?.construction_details?.footage_sqm;
    const houseSubtitle =
        street && footage
            ? `${street} · ${footage} m²`
            : street || (footage ? `${footage} m²` : 'La tua casa');
    const initials = getInitials(user.displayName, user.email);

    return (
        <aside
            data-state={state}
            aria-label="Navigazione area clienti"
            className={cn(
                'hidden md:flex flex-col shrink-0 sticky top-0 h-[100dvh] bg-surface border-r border-line text-ink z-30 transition-[width] duration-200 ease-out motion-reduce:transition-none',
                collapsed ? 'w-[72px]' : 'w-60',
                className,
            )}
            {...props}
        >
            {/* Brand + House context + Collapse button */}
            <div
                className={cn(
                    'flex items-center border-b border-line min-h-[68px] py-2.5 shrink-0',
                    collapsed ? 'justify-center px-2' : 'justify-between px-4 gap-2',
                )}
            >
                {!collapsed && (
                    <Link
                        href="/"
                        title="Torna al sito principale"
                        aria-label="SYD Bioedilizia — Torna al sito principale"
                        className="flex flex-col items-start min-w-0 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary rounded-lg"
                    >
                        <BrandLogo variant="mark" className="h-9 w-auto shrink-0" decorative />
                        <span className="mt-1 text-xs text-ink-muted truncate max-w-full leading-tight">
                            {houseSubtitle}
                        </span>
                    </Link>
                )}

                <button
                    type="button"
                    onClick={toggleSidebar}
                    aria-label={collapsed ? 'Espandi barra laterale' : 'Comprimi barra laterale'}
                    title={collapsed ? 'Espandi barra laterale' : 'Comprimi barra laterale'}
                    className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-ink-muted hover:text-ink hover:bg-surface-muted transition-colors select-none touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary"
                >
                    {collapsed ? (
                        <PanelLeftOpen className="h-4 w-4" aria-hidden="true" />
                    ) : (
                        <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
                    )}
                </button>
            </div>

            {/* Primary navigation + detected rooms */}
            <div className="flex-1 overflow-y-auto overflow-x-hidden px-3 py-4 space-y-6">
                <nav aria-label="Sezioni principali" className="space-y-1">
                    {DASHBOARD_NAV_ITEMS.map((item) => {
                        const Icon = NAV_ICONS[item.id];
                        const isActive = pathname === item.href;
                        const badgeCount =
                            item.id === 'gallery'
                                ? assets.length
                                : item.id === 'quotes'
                                    ? visibleQuotesCount
                                    : null;
                        const showDraftDot = item.id === 'quotes' && draftPending;

                        return (
                            <Link
                                key={item.id}
                                href={item.href}
                                aria-current={isActive ? 'page' : undefined}
                                title={collapsed ? item.label : undefined}
                                className={cn(
                                    'relative flex items-center gap-2.5 rounded-xl px-2.5 min-h-10 text-sm font-medium transition-colors select-none touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary',
                                    collapsed ? 'justify-center px-0' : 'justify-between',
                                    isActive
                                        ? 'bg-primary-subtle text-primary-ink'
                                        : 'text-ink-muted hover:text-ink hover:bg-surface-muted',
                                )}
                            >
                                <span className="flex items-center gap-2.5 min-w-0">
                                    <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                                    {!collapsed && <span className="truncate">{item.label}</span>}
                                </span>

                                {!collapsed && (badgeCount !== null || showDraftDot) && (
                                    <span className="flex items-center gap-1.5 shrink-0">
                                        {showDraftDot && (
                                            <>
                                                <span
                                                    data-testid="sidebar-draft-indicator"
                                                    aria-hidden="true"
                                                    className="h-2 w-2 rounded-full bg-accent"
                                                />
                                                <span className="sr-only">(bozza pronta da inviare)</span>
                                            </>
                                        )}
                                        {badgeCount !== null && badgeCount > 0 && (
                                            <span className="inline-flex min-w-5 items-center justify-center rounded-md bg-canvas px-1.5 py-0.5 text-xs font-medium text-ink-muted tabular-nums">
                                                {badgeCount}
                                            </span>
                                        )}
                                    </span>
                                )}

                                {collapsed && showDraftDot && (
                                    <>
                                        <span
                                            data-testid="sidebar-draft-indicator"
                                            aria-hidden="true"
                                            className="absolute right-2 top-2 h-2 w-2 rounded-full bg-accent"
                                        />
                                        <span className="sr-only">(bozza pronta da inviare)</span>
                                    </>
                                )}
                            </Link>
                        );
                    })}

                    <button
                        type="button"
                        onClick={openHouseDetails}
                        title={collapsed ? 'Dettagli immobile' : undefined}
                        className={cn(
                            'w-full flex items-center gap-2.5 rounded-xl px-2.5 min-h-10 text-sm font-medium text-ink-muted hover:text-ink hover:bg-surface-muted transition-colors select-none touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary',
                            collapsed ? 'justify-center px-0' : 'justify-start',
                        )}
                    >
                        <Building2 className="h-4 w-4 shrink-0" aria-hidden="true" />
                        {!collapsed && <span className="truncate">Dettagli immobile</span>}
                    </button>
                </nav>

                {/* Detected rooms list */}
                {!collapsed && readinessList.length > 0 && (
                    <div className="space-y-1.5">
                        <p className="px-2.5 text-xs font-medium text-ink-subtle">
                            Stanze rilevate
                        </p>
                        <ul className="space-y-0.5">
                            {readinessList.map((room) => (
                                <li key={room.room_id}>
                                    <button
                                        type="button"
                                        onClick={() => handleRoomClick(room.room_id)}
                                        className="w-full flex items-center justify-between gap-2 rounded-lg px-2.5 min-h-9 text-left text-sm text-ink-muted hover:text-ink hover:bg-surface-muted transition-colors select-none touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary"
                                    >
                                        <span className="truncate">{room.label}</span>
                                        <span
                                            className={cn(
                                                'h-2 w-2 shrink-0 rounded-full',
                                                room.readinessPercent >= 75
                                                    ? 'bg-success'
                                                    : room.readinessPercent >= 50
                                                        ? 'bg-warning'
                                                        : 'bg-line',
                                            )}
                                            aria-hidden="true"
                                        />
                                    </button>
                                </li>
                            ))}
                        </ul>
                    </div>
                )}
            </div>

            {/* Bottom Account Dropdown */}
            <div className="border-t border-line p-3 shrink-0">
                <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                        <button
                            type="button"
                            className={cn(
                                'w-full flex items-center gap-2.5 rounded-xl p-2 text-left hover:bg-surface-muted transition-colors select-none touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary',
                                collapsed ? 'justify-center' : 'justify-between',
                            )}
                            aria-label={user.displayName || user.email || 'Account'}
                        >
                            <span className="flex items-center gap-2.5 min-w-0">
                                {user.photoURL ? (
                                    <NextImage
                                        src={user.photoURL}
                                        alt={user.displayName || 'Account'}
                                        width={32}
                                        height={32}
                                        // Avatar: no optimizer (old Google photo URLs match no remotePattern).
                                        unoptimized
                                        className="h-8 w-8 rounded-full border border-line shrink-0 object-cover"
                                    />
                                ) : (
                                    <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-line bg-primary-subtle text-xs font-semibold text-primary-ink">
                                        {initials}
                                    </span>
                                )}
                                {!collapsed && (
                                    <span className="min-w-0">
                                        <span className="block text-sm font-medium text-ink truncate leading-tight">
                                            {user.displayName || 'Utente'}
                                        </span>
                                        <span className="block text-xs text-ink-muted truncate leading-tight">
                                            {user.email || ''}
                                        </span>
                                    </span>
                                )}
                            </span>
                            {!collapsed && (
                                <ChevronsUpDown
                                    className="h-4 w-4 shrink-0 text-ink-subtle"
                                    aria-hidden="true"
                                />
                            )}
                        </button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent side="top" align="start" className="w-56">
                        <DropdownMenuLabel className="font-normal">
                            <p className="text-sm font-medium text-ink truncate">
                                {user.displayName || 'Utente'}
                            </p>
                            {user.email && (
                                <p className="text-xs text-ink-muted truncate">{user.email}</p>
                            )}
                        </DropdownMenuLabel>
                        <DropdownMenuSeparator />
                        <DropdownMenuItem asChild>
                            <Link href="/dashboard/profile" className="flex items-center gap-2">
                                <UserIcon className="h-4 w-4" aria-hidden="true" />
                                <span>Profilo e Sicurezza</span>
                            </Link>
                        </DropdownMenuItem>
                        <DropdownMenuItem
                            onSelect={openHouseDetails}
                            className="flex items-center gap-2"
                        >
                            <Building2 className="h-4 w-4" aria-hidden="true" />
                            <span>Dettagli immobile</span>
                        </DropdownMenuItem>
                        <DropdownMenuItem asChild>
                            <Link href="/" className="flex items-center gap-2">
                                <Globe className="h-4 w-4" aria-hidden="true" />
                                <span>Torna al sito</span>
                            </Link>
                        </DropdownMenuItem>
                        <DropdownMenuSeparator />
                        <DropdownMenuItem
                            onSelect={() => void handleLogout()}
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
