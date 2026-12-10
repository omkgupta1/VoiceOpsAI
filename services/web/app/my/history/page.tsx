'use client';

import { motion } from 'motion/react';
import { ChevronRight, Headphones, MessageSquare, Phone, Ticket } from 'lucide-react';
import Link from 'next/link';
import { num, useLoad } from '@/components/data';
import { Badge, Card, Empty, ErrorNote, Mono, PageHeader, SectionTitle, Skeleton, ago, human, when } from '@/components/ui';
import { api } from '@/lib/api';

const ICON = { phone: Phone, browser: Headphones } as const;

export default function HistoryPage() {
  // A call that ended before anyone spoke has nothing to read: leave it out.
  const calls = useLoad(() => api.myCalls().then((d) => ({ calls: d.calls.filter((c) => num(c.turns) > 0) })), []);
  const tickets = useLoad(() => api.myTickets(), []);
  return (
    <div>
      <PageHeader eyebrow="Your conversations" title="Past conversations" subtitle="Everything you asked the agent, and any request it passed to our team." />
      {(calls.error || tickets.error) && <ErrorNote message={calls.error ?? tickets.error ?? ''} />}
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-[minmax(0,1fr)_380px]">
        <div>
          <SectionTitle title="Conversations" icon={MessageSquare} />
          {!calls.data ? <Skeleton rows={5} className="h-16" /> : calls.data.calls.length === 0 ? (
            <Empty title="No conversations yet" icon={MessageSquare}>Say hello from “Talk to us”.</Empty>
          ) : (
            <div className="space-y-2">
              {calls.data.calls.map((c, i) => {
                const Icon = ICON[c.channel as keyof typeof ICON] ?? MessageSquare;
                return (
                  <motion.div key={c.id} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: Math.min(i * 0.03, 0.3) }}>
                    <Link href={`/my/history/${c.id}`} className="card lift group flex items-center gap-4 rounded-2xl px-4 py-3">
                      <span className="grad-bg grid h-10 w-10 shrink-0 place-items-center rounded-xl text-white"><Icon size={17} /></span>
                      <div className="min-w-0 flex-1">
                        <p className="truncate font-semibold">{c.first_message ? `“${c.first_message}”` : c.primary_intent ? human(c.primary_intent) : 'Conversation'}</p>
                        <p className="text-[12px] text-[var(--color-muted)]">{when(c.started_at)} · {num(c.turns)} messages · {c.channel}</p>
                      </div>
                      {c.escalation_status !== 'NONE' && <Badge value={c.escalation_status} label="With our team" />}
                      <ChevronRight size={18} className="text-[var(--color-muted)] transition-transform group-hover:translate-x-1" />
                    </Link>
                  </motion.div>
                );
              })}
            </div>
          )}
        </div>
        <Card delay={0.1} className="h-fit p-5">
          <SectionTitle title="Requests to our team" icon={Ticket} />
          {!tickets.data ? <Skeleton rows={3} className="h-14" /> : tickets.data.tickets.length === 0 ? (
            <p className="text-[var(--color-muted)]">None. Every question was answered by the agent.</p>
          ) : (
            <ul className="space-y-3">
              {tickets.data.tickets.map((t) => (
                <li key={t.reference} className="rounded-2xl border border-[var(--color-line)] p-3">
                  <div className="flex items-center justify-between gap-2"><Mono className="font-bold text-[var(--color-accent)]">{t.reference}</Mono><Badge value={t.status} /></div>
                  <p className="mt-1 text-[13px] font-semibold">{t.subject}</p>
                  {t.resolution ? (
                    <p className="mt-2 rounded-xl bg-[rgb(var(--ok-rgb)/0.08)] px-3 py-2 text-[13px]"><span className="font-semibold">{t.assignee ?? 'Our team'}:</span> {t.resolution}</p>
                  ) : (
                    <p className="text-[12px] text-[var(--color-muted)]">{t.assignee ? `${t.assignee} is working on it` : 'Waiting for a specialist'} · opened {ago(t.created_at)}</p>
                  )}
                  {t.call_id && <Link href={`/my/history/${t.call_id}`} className="mt-2 inline-block text-[12px] font-semibold text-[var(--color-accent)] hover:underline">Read the conversation →</Link>}
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  );
}
