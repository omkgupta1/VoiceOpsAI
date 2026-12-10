'use client';

import { use } from 'react';
import { CustomerView } from '@/components/staff';

export default function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <CustomerView id={id} base="/admin" canCancel />;
}
