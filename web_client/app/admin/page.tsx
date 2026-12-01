import { Suspense } from 'react';
import type { Metadata } from 'next';

import { DashboardSkeleton } from '@/components/admin/dashboard/DashboardSkeleton';
import { KpiDashboard } from '@/components/admin/dashboard/KpiDashboard';

export const metadata: Metadata = { title: 'Panoramica | SYD Control' };

export default function AdminHome() {
  return (
    <Suspense fallback={<DashboardSkeleton />}>
      <KpiDashboard />
    </Suspense>
  );
}
