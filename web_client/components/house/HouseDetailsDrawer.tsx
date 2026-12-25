'use client';

import { AlertCircle } from 'lucide-react';
import ConstructionDetailsForm from '@/components/dashboard/ConstructionDetailsForm';
import { useDashboardDrawers } from '@/components/dashboard/DashboardDrawerContext';
import { ResponsiveDrawer } from '@/components/ui/responsive-drawer';
import { Skeleton } from '@/components/ui/skeleton';
import { useProject } from '@/hooks/use-project';

/**
 * Shared drawer hosting `ConstructionDetailsForm`, reachable from Overview, Sidebar,
 * Mobile Menu dropdown, or legacy `?view=house`.
 */
export function HouseDetailsDrawer({ chatId }: { chatId: string }) {
    const { houseDetailsOpen, closeAll } = useDashboardDrawers();
    const { data: project, isFetching } = useProject(houseDetailsOpen ? chatId : '');

    return (
        <ResponsiveDrawer
            open={houseDetailsOpen}
            onOpenChange={(nextOpen) => {
                if (!nextOpen) closeAll();
            }}
            title="Dettagli immobile"
            description="Aggiorna indirizzo, superficie, tipologia e note tecniche della tua casa."
            className="max-h-[90dvh] overflow-hidden sm:max-w-2xl"
        >
            <div className="max-h-[70dvh] overflow-y-auto overscroll-contain pr-1 pb-[calc(1.5rem+env(safe-area-inset-bottom))]">
                {/* First: a house that cannot be read again stays on screen, with what the client is writing
                    and the outcome of the save. */}
                {project ? (
                    <ConstructionDetailsForm
                        sessionId={chatId}
                        initialData={project.construction_details}
                    />
                ) : isFetching ? (
                    // Also a missing house, asked for again on opening: not an error until the answer.
                    <div className="space-y-4 py-2">
                        <Skeleton className="h-12 w-full rounded-xl" />
                        <Skeleton className="h-12 w-full rounded-xl" />
                        <Skeleton className="h-24 w-full rounded-xl" />
                    </div>
                ) : (
                    <div
                        role="alert"
                        className="flex items-center gap-3 rounded-2xl border border-danger/20 bg-danger-subtle p-4"
                    >
                        <AlertCircle aria-hidden="true" className="size-5 shrink-0 text-danger-ink" />
                        <p className="text-sm font-medium text-danger-ink">
                            Non riusciamo a leggere i dettagli della tua casa. Ricarica la pagina per riprovare.
                        </p>
                    </div>
                )}
            </div>
        </ResponsiveDrawer>
    );
}
