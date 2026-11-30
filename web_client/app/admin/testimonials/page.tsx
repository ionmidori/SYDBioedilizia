import { Suspense } from 'react';
import type { Metadata } from 'next';

import { TestimonialModeration, TestimonialsSkeleton } from '@/components/admin/testimonials/TestimonialModeration';

export const metadata: Metadata = { title: 'Recensioni | SYD Control' };

export default function AdminTestimonialsPage() {
  return (
    <Suspense fallback={<TestimonialsSkeleton />}>
      <TestimonialModeration />
    </Suspense>
  );
}
