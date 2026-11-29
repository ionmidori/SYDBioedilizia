'use client';

import * as React from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import {
    ArrowLeft,
    Building2,
    Globe,
    LogOut,
    Menu,
    Upload,
    User as UserIcon,
} from 'lucide-react';
import { BrandLogo } from '@/components/brand/BrandLogo';
import { useDashboardDrawers } from '@/components/dashboard/DashboardDrawerContext';
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuSeparator,
    DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { useAuth } from '@/hooks/useAuth';
import { useChatContext } from '@/hooks/useChatContext';
import { useHouseFiles } from '@/hooks/useHouseFiles';
import { useHouseQuote } from '@/hooks/use-house-quote';
import { useProject } from '@/hooks/use-project';
import { useQuotes } from '@/hooks/use-quotes';
import { MOBILE_SEGMENTED_TABS, countVisibleQuotes } from '@/lib/dashboard-nav';
import { cn } from '@/lib/utils';

export function DashboardHeader() {
    const pathname = usePathname();
    const router = useRouter();
    const { logout } = useAuth();
    const { openHouseDetails, openUpload } = useDashboardDrawers();
    const { userChatId } = useChatContext();
    const { assets } = useHouseFiles(userChatId);
    const { data: houseQuote } = useHouseQuote(userChatId);
    const { data: quotes = [] } = useQuotes();
    const { data: project } = useProject(userChatId ?? '');

    const visibleQuotesCount = React.useMemo(
        () => countVisibleQuotes(userChatId, houseQuote, quotes),
        [userChatId, houseQuote, quotes],
    );

    const handleLogout = React.useCallback(async () => {
        try {
            await logout();
            router.push('/');
        } catch (error) {
            console.error('Logout failed:', error);
        }
    }, [logout, router]);

    const normalizedPath = pathname.replace(/\/+$/, '') || '/dashboard';
    const isProfile = normalizedPath === '/dashboard/profile';
    const activeIndex = Math.max(
        0,
        MOBILE_SEGMENTED_TABS.findIndex((tab) => tab.href === normalizedPath),
    );

    const street = project?.construction_details?.address?.street?.trim();
    const footage = project?.construction_details?.footage_sqm;
    const houseSubtitle =
        street && footage
            ? `${street} · ${footage} m²`
            : street || (footage ? `${footage} m²` : 'La tua casa');

    return (
        <header className="md:hidden sticky top-0 z-30 w-full bg-surface border-b border-line pt-[env(safe-area-inset-top)]">
            {/* Row 1: Brand mark + house context + Radix Menu dropdown */}
            <div className="h-14 px-4 flex items-center justify-between gap-2">
                <Link
                    href="/dashboard"
                    className="flex items-center gap-2.5 min-w-0 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary rounded-lg"
                >
                    <BrandLogo variant="mark" className="h-7 w-7 shrink-0" />
                    <div className="min-w-0">
                        <p className="text-sm font-semibold text-ink truncate leading-tight">
                            Area Clienti
                        </p>
                        <p className="text-xs text-ink-muted truncate leading-tight">
                            {houseSubtitle}
                        </p>
                    </div>
                </Link>

                <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                        <button
                            type="button"
                            className="inline-flex min-h-11 shrink-0 items-center gap-1.5 rounded-xl border border-line bg-canvas px-3 text-xs font-semibold text-ink hover:bg-surface-muted transition-colors touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary"
                        >
                            <Menu className="h-4 w-4 text-ink-muted" aria-hidden="true" />
                            <span>Menu</span>
                        </button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end" className="w-56">
                        <DropdownMenuItem
                            onSelect={openHouseDetails}
                            className="flex items-center gap-2"
                        >
                            <Building2 className="h-4 w-4" aria-hidden="true" />
                            <span>Dettagli immobile</span>
                        </DropdownMenuItem>
                        <DropdownMenuItem
                            onSelect={() => openUpload()}
                            className="flex items-center gap-2"
                        >
                            <Upload className="h-4 w-4" aria-hidden="true" />
                            <span>Carica media</span>
                        </DropdownMenuItem>
                        <DropdownMenuItem asChild>
                            <Link href="/dashboard/profile" className="flex items-center gap-2">
                                <UserIcon className="h-4 w-4" aria-hidden="true" />
                                <span>Profilo e Sicurezza</span>
                            </Link>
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

            {/* Row 2: 3-item Top Segmented Control (or Back link on /dashboard/profile) */}
            <div className="px-4 pb-2.5">
                {isProfile ? (
                    <Link
                        href="/dashboard"
                        className="inline-flex min-h-11 items-center gap-1.5 rounded-xl px-2 text-sm font-medium text-primary-ink hover:bg-primary-subtle transition-colors touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary"
                    >
                        <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                        <span>Torna alla Panoramica</span>
                    </Link>
                ) : (
                    <nav
                        aria-label="Sezioni area clienti"
                        className="relative grid grid-cols-3 rounded-xl bg-surface-muted p-1"
                    >
                        <span
                            aria-hidden="true"
                            data-testid="mobile-segmented-indicator"
                            className="pointer-events-none absolute inset-y-1 left-1 w-[calc((100%-0.5rem)/3)] rounded-lg bg-surface border border-line/70 shadow-2xs transition-transform duration-200 ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none"
                            style={{ transform: `translateX(${activeIndex * 100}%)` }}
                        />
                        {MOBILE_SEGMENTED_TABS.map((tab, index) => {
                            const isActive = index === activeIndex;
                            const count =
                                tab.id === 'gallery'
                                    ? assets.length
                                    : tab.id === 'quotes'
                                      ? visibleQuotesCount
                                      : null;

                            return (
                                <Link
                                    key={tab.id}
                                    href={tab.href}
                                    aria-current={isActive ? 'page' : undefined}
                                    className={cn(
                                        'relative z-10 flex min-h-11 items-center justify-center gap-1 rounded-lg px-2 text-xs font-semibold transition-colors touch-manipulation select-none focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary',
                                        isActive ? 'text-ink' : 'text-ink-muted',
                                    )}
                                >
                                    <span className="truncate">{tab.shortLabel}</span>
                                    {count !== null && count > 0 && (
                                        <span className="text-[11px] font-medium text-ink-subtle tabular-nums">
                                            {count}
                                        </span>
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
