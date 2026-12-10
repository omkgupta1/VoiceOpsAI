'use client';

import { use } from 'react';
import { CallView } from '@/components/staff';

export default function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <CallView id={id} base="/admin" />;
}
