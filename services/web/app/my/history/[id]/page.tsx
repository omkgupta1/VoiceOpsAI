'use client';

import { ArrowLeft, MessageSquare } from 'lucide-react';
import Link from 'next/link';
import { use } from 'react';
import { useLoad } from '@/components/data';
import { Transcript, turnsToEntries } from '@/components/support';
import { Badge, Card, Empty, ErrorNote, PageHeader, Skeleton, human, when } from '@/components/ui';
import { api } from '@/lib/api';

export default function Conversation({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data, error } = useLoad(() => api.myCall(id), [id]);
  if (error) return <ErrorNote message={error} />;
  if (!data) return <Skeleton rows={4} className="h-20" />;
  return (
    <div>
      <Link href="/my/history" className="mb-4 inline-flex items-center gap-1.5 text-[13px] font-semibold text-[var(--color-muted)] hover:text-[var(--color-accent)]">
        <ArrowLeft size={15} /> Past conversations
      </Link>
      <PageHeader eyebrow={when(data.call.started_at, true)} title={data.call.primary_intent ? human(data.call.primary_intent) : 'Conversation'}
        subtitle={<span className="flex gap-2"><Badge value={data.call.status} />{data.call.escalation_status !== 'NONE' && <Badge value={data.call.escalation_status} label="Passed to our team" />}</span>} />
      <Card className="mx-auto max-w-3xl p-6">
        {data.conversation.length ? <Transcript entries={turnsToEntries(data.conversation)} />
          : <Empty title="Nothing was said" icon={MessageSquare} />}
      </Card>
    </div>
  );
}
