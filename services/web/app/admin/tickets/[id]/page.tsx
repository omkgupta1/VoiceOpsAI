'use client';

import { use } from 'react';
import { TicketView } from '@/components/staff';

export default function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <TicketView id={id} base="/admin" />;
}
