'use client';

import { motion } from 'motion/react';
import { BadgeIndianRupee, CheckCircle2, Clock3, XCircle } from 'lucide-react';
import { num, useLoad } from '@/components/data';
import { RefundTracker } from '@/components/flight';
import { Badge, Card, Empty, ErrorNote, Mono, PageHeader, Skeleton, StatTile, money, when } from '@/components/ui';
import { api } from '@/lib/api';

export default function RefundsPage() {
  const { data, error } = useLoad(() => api.myRefunds(), [], 20000);
  const refunds = data?.refunds ?? [];
  const sum = (status: string[]) => refunds.filter((r) => status.includes(r.status)).reduce((a, r) => a + num(r.amount), 0);
  return (
    <div>
      <PageHeader eyebrow="Money back" title="Refunds"
        subtitle="Every refund is checked by our team before it is paid. Track each one here; it updates on its own." />
      {error && <ErrorNote message={error} />}
      <div className="mb-6 grid grid-cols-1 gap-4 sm:grid-cols-3">
        <StatTile label="Being reviewed" value={data ? sum(['PENDING', 'PROCESSING']) : null} prefix="₹" icon={Clock3} t="warn" />
        <StatTile label="Refunded" value={data ? sum(['COMPLETED']) : null} prefix="₹" icon={CheckCircle2} t="ok" delay={0.05} />
        <StatTile label="Not approved" value={data ? sum(['REJECTED']) : null} prefix="₹" icon={XCircle} t="bad" delay={0.1} />
      </div>
      {!data ? <Skeleton rows={3} className="h-40" /> : refunds.length === 0 ? (
        <Empty title="No refunds" icon={BadgeIndianRupee}>When you cancel a refundable fare, the refund appears here.</Empty>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {refunds.map((r, i) => (
            <Card key={r.reference} delay={Math.min(i * 0.05, 0.4)} className="p-5">
              <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex items-center gap-2"><Mono className="font-bold">{r.reference}</Mono><Badge value={r.status} /></div>
                  <p className="mt-1 text-[13px] text-[var(--color-muted)]">{r.flight_number} · {r.origin} → {r.destination} · PNR <Mono>{r.pnr}</Mono></p>
                  <p className="text-[12px] text-[var(--color-muted)]">Flight was {when(r.scheduled_departure, true)}</p>
                </div>
                <motion.p initial={{ scale: 0.8, opacity: 0 }} animate={{ scale: 1, opacity: 1 }} className="grad-text text-2xl font-extrabold">
                  {money(num(r.amount), r.currency)}
                </motion.p>
              </div>
              <RefundTracker status={r.status} requestedAt={r.requested_at} processedAt={r.processed_at} note={r.decision_note} />
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
