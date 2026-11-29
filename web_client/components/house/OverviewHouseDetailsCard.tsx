'use client';

import { Pencil } from 'lucide-react';
import { useDashboardDrawers } from '@/components/dashboard/DashboardDrawerContext';
import { Skeleton } from '@/components/ui/skeleton';
import type { ProjectDetails, PropertyType } from '@/types/projects';

const PROPERTY_TYPE_LABELS: Record<PropertyType, string> = {
    apartment: 'Appartamento',
    villa: 'Villa',
    commercial: 'Locale commerciale',
};

export interface OverviewHouseDetailsCardProps {
    details: ProjectDetails | undefined;
    isLoading?: boolean;
}

export function OverviewHouseDetailsCard({ details, isLoading = false }: OverviewHouseDetailsCardProps) {
    const { openHouseDetails } = useDashboardDrawers();

    if (isLoading) {
        return (
            <section
                aria-busy="true"
                aria-label="Caricamento dettagli immobile"
                className="space-y-4 rounded-2xl border border-line bg-surface p-5"
            >
                <Skeleton className="h-6 w-40 rounded-lg" />
                <div className="grid grid-cols-2 gap-4">
                    <Skeleton className="h-10 w-full rounded-lg" />
                    <Skeleton className="h-10 w-full rounded-lg" />
                    <Skeleton className="h-10 w-full rounded-lg" />
                    <Skeleton className="h-10 w-full rounded-lg" />
                </div>
            </section>
        );
    }

    const addressText = details?.address?.street
        ? [details.address.street, details.address.city].filter(Boolean).join(', ')
        : 'Da compilare';
    const footageText =
        typeof details?.footage_sqm === 'number' && details.footage_sqm > 0
            ? `${details.footage_sqm} m²`
            : 'Da compilare';
    const typeText = details?.property_type
        ? PROPERTY_TYPE_LABELS[details.property_type]
        : 'Da compilare';
    const budgetText =
        typeof details?.budget_cap === 'number' && details.budget_cap > 0
            ? details.budget_cap.toLocaleString('it-IT', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 })
            : 'Da compilare';

    const items = [
        { label: 'Indirizzo', value: addressText },
        { label: 'Superficie', value: footageText, tabular: true },
        { label: 'Tipologia', value: typeText },
        { label: 'Budget indicativo', value: budgetText, tabular: true },
    ];

    return (
        <section
            aria-labelledby="heading-dettagli-immobile"
            className="space-y-4 rounded-2xl border border-line bg-surface p-5"
        >
            <div className="flex items-center justify-between gap-3">
                <h2 id="heading-dettagli-immobile" className="font-serif text-lg font-bold text-ink">
                    Dettagli immobile
                </h2>
                <button
                    type="button"
                    onClick={openHouseDetails}
                    className="inline-flex min-h-10 cursor-pointer select-none items-center gap-1.5 rounded-xl border border-line bg-canvas px-3 text-xs font-semibold text-ink transition-colors hover:bg-surface-muted touch-manipulation focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
                >
                    <Pencil aria-hidden="true" className="size-3.5 text-primary-ink" />
                    Modifica dettagli
                </button>
            </div>

            <dl className="grid grid-cols-2 gap-x-4 gap-y-3.5">
                {items.map((item) => (
                    <div key={item.label} className="min-w-0">
                        <dt className="text-xs text-ink-muted">{item.label}</dt>
                        <dd
                            className={`mt-0.5 truncate text-sm font-semibold text-ink ${
                                item.tabular ? 'tabular-nums' : ''
                            }`}
                        >
                            {item.value}
                        </dd>
                    </div>
                ))}
            </dl>
        </section>
    );
}
