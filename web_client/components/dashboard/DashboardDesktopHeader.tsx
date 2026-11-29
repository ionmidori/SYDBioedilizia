'use client';

import * as React from 'react';
import { usePathname, useSearchParams } from 'next/navigation';
import { ChevronRight, MessageSquare, Upload } from 'lucide-react';
import { useDashboardDrawers } from '@/components/dashboard/DashboardDrawerContext';
import { useChatContext } from '@/hooks/useChatContext';
import { openChat } from '@/lib/chat-events';
import { resolveDashboardBreadcrumb } from '@/lib/dashboard-nav';

export function DashboardDesktopHeader() {
    const pathname = usePathname();
    const searchParams = useSearchParams();
    const { openUpload } = useDashboardDrawers();
    const { rooms } = useChatContext();

    const roomParam = searchParams.get('room');
    const activeRoomLabel = React.useMemo(() => {
        if (!roomParam) return null;
        if (roomParam === 'unfiled') return 'Senza stanza';
        return rooms.find((r) => r.room_id === roomParam)?.label ?? null;
    }, [roomParam, rooms]);

    const crumbs = React.useMemo(
        () => resolveDashboardBreadcrumb(pathname, activeRoomLabel),
        [pathname, activeRoomLabel],
    );

    return (
        <header className="hidden md:flex sticky top-0 z-30 h-[60px] shrink-0 items-center justify-between border-b border-line bg-surface/95 backdrop-blur-xs px-8">
            <nav aria-label="Breadcrumb" className="min-w-0">
                <ol className="flex items-center gap-1.5 text-sm">
                    {crumbs.map((crumb, index) => {
                        const isLast = index === crumbs.length - 1;
                        return (
                            <li key={`${crumb}-${index}`} className="flex items-center gap-1.5 min-w-0">
                                {index > 0 && (
                                    <ChevronRight
                                        className="h-3.5 w-3.5 shrink-0 text-ink-subtle"
                                        aria-hidden="true"
                                    />
                                )}
                                <span
                                    aria-current={isLast ? 'page' : undefined}
                                    className={
                                        isLast
                                            ? 'font-semibold text-ink truncate'
                                            : 'text-ink-muted truncate'
                                    }
                                >
                                    {crumb}
                                </span>
                            </li>
                        );
                    })}
                </ol>
            </nav>

            <div className="flex items-center gap-2.5 shrink-0">
                <button
                    type="button"
                    onClick={() => openUpload()}
                    className="inline-flex min-h-10 items-center gap-2 rounded-xl border border-line bg-canvas px-3.5 text-sm font-medium text-ink hover:bg-surface-muted transition-colors select-none touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary"
                >
                    <Upload className="h-4 w-4 text-ink-muted" aria-hidden="true" />
                    <span>Carica media</span>
                </button>
                <button
                    type="button"
                    onClick={() => openChat()}
                    className="inline-flex min-h-10 items-center gap-2 rounded-xl bg-primary px-3.5 text-sm font-medium text-on-primary hover:bg-primary-hover transition-colors select-none touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary"
                >
                    <MessageSquare className="h-4 w-4" aria-hidden="true" />
                    <span>Chiedi a SYD</span>
                </button>
            </div>
        </header>
    );
}
