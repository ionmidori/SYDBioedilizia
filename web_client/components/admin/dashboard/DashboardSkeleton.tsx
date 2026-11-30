'use client';

import { Skeleton } from '@/components/ui/skeleton';

/** Structural loading placeholder matching the SYD Control Overview layout (zero CLS). */
export function DashboardSkeleton() {
  return (
    <div
      role="status"
      aria-label="Caricamento"
      data-testid="dashboard-skeleton"
      className="space-y-6"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-2">
          <Skeleton className="h-7 w-40 rounded-lg" />
          <Skeleton className="h-4 w-56 rounded-md" />
        </div>
        <div className="flex items-center gap-2">
          <Skeleton className="h-11 w-56 rounded-xl" />
          <Skeleton className="h-11 w-28 rounded-xl" />
        </div>
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        {Array.from({ length: 4 }, (_, i) => (
          <div key={i} className="rounded-2xl border border-line bg-surface p-4 space-y-2.5">
            <Skeleton className="h-3.5 w-24 rounded" />
            <Skeleton className="h-8 w-28 rounded-lg" />
            <Skeleton className="h-3.5 w-32 rounded" />
          </div>
        ))}
      </div>

      <div className="grid lg:grid-cols-12 gap-4">
        <div className="lg:col-span-7 rounded-2xl border border-line bg-surface p-5 space-y-4">
          <div className="flex items-center justify-between">
            <Skeleton className="h-5 w-48 rounded" />
            <Skeleton className="h-11 w-36 rounded-xl" />
          </div>
          <Skeleton className="h-56 w-full rounded-xl" />
        </div>
        <div className="lg:col-span-5 rounded-2xl border border-line bg-surface p-5 space-y-3">
          <Skeleton className="h-5 w-36 rounded" />
          <Skeleton className="h-8 w-full rounded-lg" />
          <Skeleton className="h-8 w-full rounded-lg" />
          <Skeleton className="h-8 w-full rounded-lg" />
          <Skeleton className="h-8 w-full rounded-lg" />
        </div>
      </div>

      <div className="grid lg:grid-cols-12 gap-4">
        <div className="lg:col-span-8 rounded-2xl border border-line bg-surface p-5 space-y-3">
          <Skeleton className="h-5 w-52 rounded" />
          <Skeleton className="h-16 w-full rounded-xl" />
          <Skeleton className="h-16 w-full rounded-xl" />
          <Skeleton className="h-16 w-full rounded-xl" />
        </div>
        <div className="lg:col-span-4 rounded-2xl border border-line bg-surface p-5 space-y-3">
          <Skeleton className="h-5 w-40 rounded" />
          <Skeleton className="h-10 w-full rounded-lg" />
          <Skeleton className="h-10 w-full rounded-lg" />
          <Skeleton className="h-10 w-full rounded-lg" />
        </div>
      </div>
    </div>
  );
}
