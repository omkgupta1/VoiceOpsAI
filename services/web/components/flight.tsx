'use client';

/**
 * Things that look like travel: boarding passes, a route with a plane on it,
 * a departure countdown and a refund tracker.
 */
import { motion } from 'motion/react';
import { Check, Clock, Plane, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import type { Trip } from '@/lib/api';
import { Badge, Mono, money, time, tone, when } from './ui';

/** DEL - - - ✈ - - - BOM, with the plane flying across on loop. */
export function RouteLine({ from, to, fromCity, toCity, size = 'md', still = false }: {
  from: string; to: string; fromCity?: string | null; toCity?: string | null;
  size?: 'sm' | 'md' | 'lg'; still?: boolean;
}) {
  const code = size === 'lg' ? 'text-4xl' : size === 'md' ? 'text-2xl' : 'text-lg';
  return (
    <div className="flex items-center gap-3">
      <div className="min-w-0">
        <p className={`${code} font-extrabold tracking-tight`}>{from}</p>
        {fromCity && <p className="truncate text-[12px] text-[var(--color-muted)]">{fromCity}</p>}
      </div>
      <div className="relative mx-1 flex h-6 flex-1 items-center">
        <svg className="absolute inset-x-0 top-1/2 h-1 w-full -translate-y-1/2 overflow-visible" preserveAspectRatio="none">
          <line x1="0" y1="2" x2="100%" y2="2" stroke="rgb(var(--accent-rgb) / 0.45)" strokeWidth="2" className={still ? '' : 'draw'} strokeDasharray="6 8" />
        </svg>
        <span className="absolute left-0 h-2 w-2 rounded-full border-2 border-[var(--color-accent)] bg-[var(--color-panel)]" />
        <span className="absolute right-0 h-2 w-2 rounded-full bg-[var(--color-accent)]" />
        <motion.span
          className="absolute grid h-6 w-6 place-items-center rounded-full text-white grad-bg"
          style={{ boxShadow: 'var(--shadow-glow)' }}
          initial={{ left: still ? 'calc(50% - 12px)' : '0%' }}
          animate={still ? undefined : { left: ['0%', 'calc(100% - 24px)'] }}
          transition={still ? undefined : { duration: 4.5, repeat: Infinity, ease: 'easeInOut', repeatType: 'reverse' }}
        >
          <Plane size={13} className="rotate-45" />
        </motion.span>
      </div>
      <div className="min-w-0 text-right">
        <p className={`${code} font-extrabold tracking-tight`}>{to}</p>
        {toCity && <p className="truncate text-[12px] text-[var(--color-muted)]">{toCity}</p>}
      </div>
    </div>
  );
}

function hoursBetween(a: string, b: string): string {
  const minutes = Math.max(0, Math.round((new Date(b).getTime() - new Date(a).getTime()) / 60000));
  return `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, '0')}m`;
}

/** A trip as a boarding pass: stub on the left, route on the right. */
export function BoardingPass({ trip, onClick, delay = 0, highlight = false }: {
  trip: Trip; onClick?: () => void; delay?: number; highlight?: boolean;
}) {
  const cancelled = trip.status === 'CANCELLED';
  return (
    <motion.button
      type="button"
      onClick={onClick}
      initial={{ opacity: 0, y: 16 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay, duration: 0.45, ease: [0.2, 0.8, 0.2, 1] }}
      whileHover={{ y: -4 }}
      whileTap={{ scale: 0.99 }}
      className={`card group relative flex w-full overflow-hidden rounded-3xl text-left ${highlight ? 'grad-border' : ''} ${cancelled ? 'opacity-75' : ''}`}
    >
      {/* Stub */}
      <div className={`relative flex w-28 shrink-0 flex-col justify-between p-4 text-white sm:w-36 ${cancelled ? 'bg-[var(--color-muted)]' : 'grad-bg grad-animate'}`}>
        <div>
          <p className="text-[10px] font-bold tracking-[0.2em] uppercase opacity-80">Flight</p>
          <p className="text-xl font-extrabold">{trip.flight_number}</p>
          <p className="truncate text-[11px] opacity-90">{trip.airline_name ?? trip.airline}</p>
        </div>
        <div>
          <p className="text-[10px] font-bold tracking-[0.2em] uppercase opacity-80">PNR</p>
          <p className="font-[family-name:var(--font-mono)] text-[15px] font-bold tracking-wider">{trip.pnr}</p>
        </div>
        <Plane size={70} className="absolute -right-5 -bottom-4 rotate-45 opacity-15 transition-transform duration-500 group-hover:translate-x-2 group-hover:-translate-y-2" />
      </div>

      {/* Perforation */}
      <div className="relative w-0">
        <span className="absolute -top-3 -left-3 h-6 w-6 rounded-full bg-[var(--color-ground)]" />
        <span className="absolute -bottom-3 -left-3 h-6 w-6 rounded-full bg-[var(--color-ground)]" />
      </div>

      <div className="min-w-0 flex-1 border-l-2 border-dashed border-[var(--color-line)] p-4 sm:p-5">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <p className="text-[12px] font-semibold text-[var(--color-muted)]">{when(trip.scheduled_departure, true)}</p>
          <div className="flex flex-wrap gap-1.5">
            <Badge value={trip.status} />
            {!cancelled && trip.flight_status !== 'SCHEDULED' && <Badge value={trip.flight_status} />}
            {trip.refund_status && trip.refund_status !== 'NOT_REQUESTED' && (
              <Badge value={trip.refund_status} label={`Refund ${trip.refund_status.toLowerCase()}`} />
            )}
          </div>
        </div>
        <RouteLine from={trip.origin} to={trip.destination} fromCity={trip.origin_city} toCity={trip.destination_city} still={cancelled} />
        <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-5">
          <Detail label="Departs" value={time(trip.scheduled_departure)} />
          <Detail label="Arrives" value={time(trip.scheduled_arrival)} />
          <Detail label="Duration" value={hoursBetween(trip.scheduled_departure, trip.scheduled_arrival)} />
          <Detail label="Seat · Cabin" value={`${trip.seat ?? '—'} · ${trip.cabin.charAt(0)}${trip.cabin.slice(1).toLowerCase()}`} />
          <Detail label="Gate · Term." value={`${trip.gate ?? '—'} · ${trip.terminal ?? '—'}`} />
        </div>
      </div>
    </motion.button>
  );
}

function Detail({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="text-[10px] font-bold tracking-[0.14em] text-[var(--color-muted)] uppercase">{label}</p>
      <p className="mt-0.5 font-bold">{value}</p>
    </div>
  );
}

/** Days, hours, minutes and seconds to a departure, ticking. */
export function Countdown({ to }: { to: string }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const left = Math.max(0, new Date(to).getTime() - now);
  const parts = [
    { label: 'days', value: Math.floor(left / 86_400_000) },
    { label: 'hrs', value: Math.floor(left / 3_600_000) % 24 },
    { label: 'min', value: Math.floor(left / 60_000) % 60 },
    { label: 'sec', value: Math.floor(left / 1000) % 60 },
  ];
  return (
    <div className="flex gap-2">
      {parts.map((part) => (
        <div key={part.label} className="glass min-w-14 rounded-2xl px-2.5 py-2 text-center">
          <motion.p
            key={part.value}
            initial={{ y: -8, opacity: 0 }}
            animate={{ y: 0, opacity: 1 }}
            className="tnum text-xl font-extrabold"
          >
            {String(part.value).padStart(2, '0')}
          </motion.p>
          <p className="text-[10px] font-bold tracking-wider text-[var(--color-muted)] uppercase">{part.label}</p>
        </div>
      ))}
    </div>
  );
}

/** Requested → Admin review → Refunded (or Rejected). */
export function RefundTracker({ status, requestedAt, processedAt, note }: {
  status: string; requestedAt?: string | null; processedAt?: string | null; note?: string | null;
}) {
  const rejected = status === 'REJECTED';
  const done = status === 'COMPLETED';
  const steps = [
    { label: 'Requested', sub: requestedAt ? when(requestedAt) : null, reached: true },
    { label: 'Under review', sub: done || rejected ? 'Reviewed by an admin' : 'An admin is checking it', reached: true },
    {
      label: rejected ? 'Rejected' : 'Refunded',
      sub: processedAt ? when(processedAt) : 'Usually 5–7 working days',
      reached: done || rejected,
    },
  ];
  const progress = done || rejected ? 100 : 50;
  const end = rejected ? 'bad' : 'ok';
  return (
    <div>
      <div className="relative mx-4 mb-3 h-1.5 rounded-full bg-[var(--color-line)]">
        <motion.div
          className="absolute inset-y-0 left-0 rounded-full"
          style={{ background: rejected ? 'var(--color-bad)' : 'var(--grad)' }}
          initial={{ width: 0 }}
          animate={{ width: `${progress}%` }}
          transition={{ duration: 1.1, ease: [0.2, 0.8, 0.2, 1] }}
        />
        {steps.map((step, i) => {
          const last = i === steps.length - 1;
          // The review step is "in progress" until an admin decides.
          const current = i === 1 && progress === 50;
          return (
            <motion.span
              key={step.label}
              initial={{ scale: 0 }}
              animate={{ scale: 1 }}
              transition={{ delay: 0.25 + i * 0.25, type: 'spring', stiffness: 500, damping: 22 }}
              className="absolute top-1/2 grid h-6 w-6 -translate-x-1/2 -translate-y-1/2 place-items-center rounded-full border-2 text-white"
              style={{
                left: `${i * 50}%`,
                ...(step.reached
                  ? last ? { background: `var(--color-${end})`, borderColor: `var(--color-${end})` }
                    : { background: 'var(--color-accent)', borderColor: 'var(--color-accent)' }
                  : { background: 'var(--color-panel)', borderColor: 'var(--color-line)' }),
              }}
            >
              {last && rejected ? <X size={12} />
                : current ? <Clock size={11} />
                  : step.reached ? <Check size={12} /> : <Clock size={11} className="text-[var(--color-muted)]" />}
              {current && <span className="halo absolute inset-0 rounded-full" />}
            </motion.span>
          );
        })}
      </div>
      <div className="mt-5 grid grid-cols-3 gap-2 text-center">
        {steps.map((step, i) => (
          <div key={step.label} className={i === 0 ? 'text-left' : i === 2 ? 'text-right' : ''}>
            <p className={`text-[13px] font-bold ${step.reached ? '' : 'text-[var(--color-muted)]'}`}>{step.label}</p>
            {step.sub && <p className="text-[11px] text-[var(--color-muted)]">{step.sub}</p>}
          </div>
        ))}
      </div>
      {note && (
        <p className="mt-3 rounded-xl border px-3 py-2 text-[13px]" style={tone(rejected ? 'bad' : 'ok', 0.06, 0.2)}>
          <span className="font-semibold">Note from our team:</span> <span className="text-[var(--color-ink)]">{note}</span>
        </p>
      )}
    </div>
  );
}

/** A compact one-line booking, for staff tables and lists. */
export function BookingRow({ pnr, flight, from, to, departs, status, fare, currency, refund, action }: {
  pnr: string; flight: string; from: string; to: string; departs: string; status: string;
  fare?: number | string; currency?: string; refund?: string | null; action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-2xl border border-[var(--color-line)] px-4 py-3 transition-colors hover:border-[rgb(var(--accent-rgb)/0.4)]">
      <Mono className="rounded-lg bg-[var(--color-raised)] px-2 py-1 font-bold">{pnr}</Mono>
      <div className="min-w-32">
        <p className="font-bold">{from} <Plane size={12} className="inline rotate-45 text-[var(--color-accent)]" /> {to}</p>
        <p className="text-[12px] text-[var(--color-muted)]">{flight} · {when(departs)}</p>
      </div>
      {fare !== undefined && <p className="tnum font-semibold">{money(Number(fare), currency)}</p>}
      <div className="ml-auto flex flex-wrap items-center gap-1.5">
        <Badge value={status} />
        {refund && refund !== 'NOT_REQUESTED' && <Badge value={refund} label={`Refund ${refund.toLowerCase()}`} />}
        {action}
      </div>
    </div>
  );
}
