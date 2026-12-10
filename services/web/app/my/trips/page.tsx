'use client';

import { CalendarClock, Headphones, MapPin, Plane, PlaneLanding, PlaneTakeoff, Search, XCircle } from 'lucide-react';
import { motion } from 'motion/react';
import { useEffect, useMemo, useState } from 'react';
import { num, useLoad } from '@/components/data';
import { BoardingPass, RefundTracker, RouteLine } from '@/components/flight';
import { byDeparture, tripGroup, type TripGroup } from '@/components/traveller';
import { Badge, Button, Drawer, Empty, ErrorNote, Input, Mono, PageHeader, Skeleton, Tabs, money, time, when } from '@/components/ui';
import { api, type Trip } from '@/lib/api';

export default function TripsPage() {
  const { data, error } = useLoad(() => api.myTrips(), []);
  const [tab, setTab] = useState<TripGroup>('upcoming');
  const [q, setQ] = useState('');
  const [open, setOpen] = useState<Trip | null>(null);

  const groups = useMemo(() => {
    const all = data?.trips ?? [];
    const g: Record<TripGroup, Trip[]> = { upcoming: [], past: [], cancelled: [] };
    for (const t of all) g[tripGroup(t)].push(t);
    g.upcoming.sort(byDeparture);
    return g;
  }, [data]);

  // Arriving from the home page with ?pnr=… opens that trip.
  useEffect(() => {
    if (!data) return;
    const pnr = new URLSearchParams(window.location.search).get('pnr');
    const trip = pnr ? data.trips.find((t) => t.pnr === pnr) : undefined;
    if (trip) { setTab(tripGroup(trip)); setOpen(trip); }
  }, [data]);

  const needle = q.trim().toLowerCase();
  const shown = groups[tab].filter((t) => !needle || [t.pnr, t.flight_number, t.origin, t.destination, t.origin_city, t.destination_city]
    .some((v) => v?.toLowerCase().includes(needle)));

  return (
    <div>
      <PageHeader eyebrow="Your bookings" title="My trips"
        subtitle="Every flight on your account. To cancel or change one, talk to the agent: it can only touch bookings that are yours." />
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <Tabs id="trip-tabs" value={tab} onChange={setTab} tabs={[
          { value: 'upcoming', label: 'Upcoming', icon: PlaneTakeoff, count: data ? groups.upcoming.length : undefined },
          { value: 'past', label: 'Past', icon: PlaneLanding, count: data ? groups.past.length : undefined },
          { value: 'cancelled', label: 'Cancelled', icon: XCircle, count: data ? groups.cancelled.length : undefined },
        ]} />
        <div className="w-full sm:w-72"><Input icon={Search} value={q} onChange={(e) => setQ(e.target.value)} placeholder="PNR, flight or city" /></div>
      </div>
      {error && <ErrorNote message={error} />}
      {!data ? <Skeleton rows={3} className="h-44" /> : shown.length === 0 ? (
        <Empty title={needle ? 'No trips match' : tab === 'upcoming' ? 'No upcoming flights' : tab === 'past' ? 'No past trips yet' : 'Nothing cancelled'} />
      ) : (
        <motion.div layout className="space-y-4">
          {shown.map((trip, i) => (
            <BoardingPass key={trip.pnr} trip={trip} delay={Math.min(i * 0.04, 0.4)} onClick={() => setOpen(trip)} />
          ))}
        </motion.div>
      )}

      <Drawer open={Boolean(open)} onClose={() => setOpen(null)} title={open ? <span>Booking <Mono className="text-base font-bold">{open.pnr}</Mono></span> : ''}>
        {open && (
          <div className="space-y-6">
            <div className="grad-bg grad-animate rounded-3xl p-5 text-white">
              <p className="text-[12px] font-bold tracking-[0.18em] uppercase opacity-85">{open.airline_name ?? open.airline} · {open.flight_number}</p>
              <div className="mt-3 [&_p]:text-white"><RouteLine from={open.origin} to={open.destination} fromCity={open.origin_city} toCity={open.destination_city} size="lg" still={open.status === 'CANCELLED'} /></div>
              <div className="mt-4 flex flex-wrap gap-1.5"><Badge value={open.status} />{open.flight_status && <Badge value={open.flight_status} />}</div>
            </div>
            <dl className="grid grid-cols-2 gap-4">
              {([
                [CalendarClock, 'Departs', when(open.scheduled_departure, true)],
                [CalendarClock, 'Arrives', time(open.scheduled_arrival)],
                [MapPin, 'Gate · Terminal', `${open.gate ?? '—'} · ${open.terminal ?? '—'}`],
                [Plane, 'Seat · Cabin', `${open.seat ?? '—'} · ${open.cabin.toLowerCase()}`],
                [Plane, 'Fare', money(num(open.fare_amount), open.currency)],
                [Plane, 'Fare type', open.is_refundable ? 'Refundable' : 'Non-refundable'],
              ] as const).map(([Icon, label, value]) => (
                <div key={label} className="rounded-2xl bg-[var(--color-raised)] p-3">
                  <dt className="flex items-center gap-1.5 text-[11px] font-bold tracking-wider text-[var(--color-muted)] uppercase"><Icon size={12} /> {label}</dt>
                  <dd className="mt-1 font-bold">{value}</dd>
                </div>
              ))}
            </dl>
            {open.delay_minutes ? <p className="rounded-2xl border border-[rgb(var(--warn-rgb)/0.3)] bg-[rgb(var(--warn-rgb)/0.08)] px-4 py-3 font-semibold">Running {open.delay_minutes} minutes late.</p> : null}
            {open.refund_status && open.refund_status !== 'NOT_REQUESTED' && (
              <div>
                <p className="mb-4 font-bold">Refund <Mono>{open.refund_reference}</Mono> · {money(num(open.refund_amount), open.currency)}</p>
                <RefundTracker status={open.refund_status} requestedAt={open.refund_requested_at} processedAt={open.refund_processed_at} note={open.refund_note} />
              </div>
            )}
            <p className="text-[12px] text-[var(--color-muted)]">Booked {when(open.booked_at, true)}{open.cancelled_at ? ` · cancelled ${when(open.cancelled_at, true)}` : ''}</p>
            <div className="grad-soft rounded-3xl p-5">
              <p className="font-bold">{tripGroup(open) === 'upcoming' ? 'Want to change or cancel?' : 'A question about this trip?'}</p>
              <p className="mt-1 text-[13px] text-[var(--color-muted)]">
                The agent starts with this booking already in hand. It checks that's the one you mean,
                so you don't need to read out the reference, and it only changes anything after your yes.
              </p>
              <Button href={`/my/support?pnr=${open.pnr}`} className="mt-3" icon={Headphones}>Talk to the agent about this flight</Button>
            </div>
          </div>
        )}
      </Drawer>
    </div>
  );
}
