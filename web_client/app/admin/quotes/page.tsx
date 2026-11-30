import { Suspense } from 'react';
import type { Metadata } from 'next';

import { InboxSkeleton, QuoteInbox } from '@/components/admin/QuoteInbox';

export const metadata: Metadata = { title: 'Preventivi | SYD Control' };

export default function AdminQuotesPage() {
  return (
    <Suspense fallback={<InboxSkeleton />}>
      <QuoteInbox />
    </Suspense>
  );
}
