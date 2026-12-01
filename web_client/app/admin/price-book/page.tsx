import { Suspense } from 'react';
import type { Metadata } from 'next';

import { PriceBookEditor, PriceBookSkeleton } from '@/components/admin/price-book/PriceBookEditor';

export const metadata: Metadata = { title: 'Listino prezzi | SYD Control' };

export default function AdminPriceBookPage() {
  return (
    <Suspense fallback={<PriceBookSkeleton />}>
      <PriceBookEditor />
    </Suspense>
  );
}
