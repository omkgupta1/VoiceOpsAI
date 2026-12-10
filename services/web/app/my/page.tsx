'use client';

import { motion } from 'motion/react';
import {
  ArrowRight, BadgeIndianRupee, CheckCircle2, CloudSun, Headphones, MessageSquareText, Plane, PlaneLanding,
  PlaneTakeoff, Ticket,
} from 'lucide-react';
import Link from 'next/link';
import { useMemo } from 'react';
import { num, useLoad } from '@/components/data';
import { BoardingPass, Countdown, RefundTracker } from '@/components/flight';
import { byDeparture, tripGroup } from '@/components/traveller';
import { Badge, Button, Card, Empty, ErrorNote, Mono, SectionTitle, Skeleton, StatTile, ago, money } from '@/components/ui';
import { api, tokens } from '@/lib/api';

function greeting(): string {
  const hour = Number(new Intl.DateTimeFormat('en-IN', { hour: 'numeric', hour12: false, timeZone: 'Asia/Kolkata' }).format(new Date()));
  return hour < 12 ? 'Good morning' : hour < 17 ? 'Good afternoon' : 'Good evening';
}

export default function MyHome() {
  const trips = useLoad(() => api.myTrips(), []);
  const refunds = useLoad(() => api.myRefunds(), []);
  const tickets = useLoad(() => api.myTickets(), []);
  const first = tokens.getUser()?.name.split(' ')[0] ?? '';

  const { upcoming, past, next } = useMemo(() => {
    const all = trips.data?.trips ?? [];
    const up = all.filter((t) => tripGroup(t) === 'upcoming').sort(byDeparture);
    return { upcoming: up, past: all.filter((t) => tripGroup(t) === 'past'), next: up[0] };
  }, [trips.data]);
  const openRefunds = (refunds.data?.refunds ?? []).filter((r) => r.status === 'PENDING' || r.status === 'PROCESSING');
  const refunded = (refunds.data?.refunds ?? []).filter((r) => r.status === 'COMPLETED').reduce((a, r) => a + num(r.amount), 0);

  return (
    <div>
      {/* Hero */}
      <Card className="relative mb-6 overflow-hidden p-0">
        <div className="grad-bg grad-animate absolute inset-0" />
        <div className="absolute inset-0 opacity-30" style={{ backgroundImage: 'radial-gradient(circle at 20% 20%, white 0, transparent 35%), radial-gradient(circle at 90% 80%, white 0, transparent 30%)' }} />
        {[0, 1, 2].map((i) => (
          <CloudSun key={i} size={40 + i * 16} className="cloud absolute text-white/25"
            style={{ top: `${15 + i * 25}%`, animationDuration: `${28 + i * 10}s`, animationDelay: `${-i * 9}s` }} />
        ))}
        <motion.div className="absolute top-8 right-10 text-white/90" animate={{ y: [0, -10, 0], rotate: [0, 3, 0] }} transition={{ duration: 5, repeat: Infinity }}>
          <Plane size={64} className="-rotate-12" />
        </motion.div>
        <div className="relative p-7 text-white sm:p-9">
          <p className="text-[13px] font-semibold opacity-90">{greeting()},</p>
          <h1 className="text-3xl font-extrabold tracking-tight sm:text-4xl">{first} ✈︎</h1>
          {next ? (
            <div className="mt-6 flex flex-wrap items-end gap-6">
              <div>
                <p className="text-[12px] font-bold tracking-[0.18em] uppercase opacity-80">Next flight · {next.flight_number}</p>
                <p className="mt-1 text-2xl font-extrabold">{next.origin_city ?? next.origin} → {next.destination_city ?? next.destination}</p>
              </div>
              <div className="text-[var(--color-ink)]"><Countdown to={next.scheduled_departure} /></div>
            </div>
          ) : (
            <p className="mt-3 max-w-md opacity-90">{trips.data ? 'No upcoming flights. Your past trips and refunds are all here.' : 'Loading your trips…'}</p>
          )}
          <div className="mt-6 flex flex-wrap gap-2">
            <Button href="/my/support" variant="secondary" icon={Headphones}>Talk to the agent</Button>
            <Button href="/my/trips" variant="ghost" className="text-white hover:bg-white/15 hover:text-white" iconRight={ArrowRight}>All trips</Button>
          </div>
        </div>
      </Card>

      {trips.error && <ErrorNote message={trips.error} />}

      <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-4">
        <StatTile label="Upcoming flights" value={trips.data ? upcoming.length : null} icon={PlaneTakeoff} t="accent" href="/my/trips" />
        <StatTile label="Trips flown" value={trips.data ? past.length : null} icon={PlaneLanding} t="info" delay={0.05} href="/my/trips" />
        <StatTile label="Refunds in progress" value={refunds.data ? openRefunds.length : null} icon={BadgeIndianRupee} t="warn" delay={0.1} href="/my/refunds" />
        <StatTile label="Refunded to you" value={refunds.data ? refunded : null} prefix="₹" icon={CheckCircle2} t="ok" delay={0.15} href="/my/refunds" />
      </div>

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-[minmax(0,1fr)_380px]">
        <div>
          <SectionTitle title="Coming up" subtitle="Your next few flights" icon={PlaneTakeoff}
            action={<Link href="/my/trips" className="text-[13px] font-semibold text-[var(--color-accent)] hover:underline">See all →</Link>} />
          {!trips.data ? <Skeleton rows={2} className="h-44" /> : upcoming.length === 0 ? (
            <Empty title="No flights booked">When you book, your boarding passes show up here.</Empty>
          ) : (
            <div className="space-y-4">
              {upcoming.slice(0, 3).map((trip, i) => (
                <Link key={trip.pnr} href={`/my/trips?pnr=${trip.pnr}`} className="block">
                  <BoardingPass trip={trip} delay={0.05 * i} highlight={i === 0} />
                </Link>
              ))}
            </div>
          )}
        </div>
        <div className="space-y-5">
          <Card delay={0.1} className="p-5">
            <SectionTitle title="Refund tracker" icon={BadgeIndianRupee}
              action={<Link href="/my/refunds" className="text-[13px] font-semibold text-[var(--color-accent)] hover:underline">All →</Link>} />
            {!refunds.data ? <Skeleton rows={1} className="h-24" /> : refunds.data.refunds.length === 0 ? (
              <p className="text-[var(--color-muted)]">No refunds. If you cancel a refundable fare, you can follow it here.</p>
            ) : (
              <div className="space-y-6">
                {refunds.data.refunds.slice(0, 2).map((r) => (
                  <div key={r.reference}>
                    <div className="mb-3 flex items-center justify-between">
                      <span><Mono className="font-bold">{r.reference}</Mono> <span className="text-[12px] text-[var(--color-muted)]">· {r.origin}→{r.destination}</span></span>
                      <span className="font-extrabold">{money(num(r.amount), r.currency)}</span>
                    </div>
                    <RefundTracker status={r.status} requestedAt={r.requested_at} processedAt={r.processed_at} note={r.decision_note} />
                  </div>
                ))}
              </div>
            )}
          </Card>
          <Card delay={0.15} className="p-5">
            <SectionTitle title="Your requests" subtitle="When the agent passed you to a person" icon={Ticket} />
            {!tickets.data ? <Skeleton rows={2} className="h-12" /> : tickets.data.tickets.length === 0 ? (
              <p className="text-[var(--color-muted)]">Nothing open. The agent sorted everything.</p>
            ) : (
              <ul className="space-y-3">
                {tickets.data.tickets.slice(0, 4).map((t) => (
                  <li key={t.reference} className="rounded-2xl border border-[var(--color-line)] p-3">
                    <div className="flex items-center justify-between gap-2">
                      <Mono className="font-bold text-[var(--color-accent)]">{t.reference}</Mono><Badge value={t.status} />
                    </div>
                    <p className="mt-1 text-[13px] font-semibold">{t.subject}</p>
                    <p className="text-[12px] text-[var(--color-muted)]">{t.resolution ?? (t.assignee ? `${t.assignee} is on it` : 'Waiting for a specialist')} · {ago(t.updated_at)}</p>
                  </li>
                ))}
              </ul>
            )}
          </Card>
          <Card delay={0.2} className="grad-soft p-5">
            <div className="flex items-start gap-3">
              <span className="grad-bg grid h-10 w-10 shrink-0 place-items-center rounded-xl text-white"><MessageSquareText size={18} /></span>
              <div>
                <p className="font-bold">Need to change something?</p>
                <p className="mt-0.5 text-[13px] text-[var(--color-muted)]">Cancellations and date changes go through the agent: it reads the change back and waits for your yes.</p>
                <Button href="/my/support" size="sm" className="mt-3" iconRight={ArrowRight}>Talk to us</Button>
              </div>
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}
