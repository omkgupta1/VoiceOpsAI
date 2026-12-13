'use client';

/**
 * The admin's screens: money, people, and the logs.
 *
 * Charts follow one rule set: a single series is one hue (the brand accent)
 * with its value written in ink beside the bar; states (completed, escalated,
 * failed) use the reserved status colours and always carry a text label, so
 * nothing is read from colour alone. Every bar has a hover title.
 */
import { AnimatePresence, motion } from 'motion/react';
import {
  Activity, AlertOctagon, ArrowLeft, Ban, BadgeIndianRupee, CheckCircle2, ChevronRight, Clock3, FileClock,
  Filter, Gauge, Inbox, Layers, PhoneCall, RefreshCw, RotateCcw, Search, ShieldCheck, Skull, Ticket, Users,
  Waypoints, XCircle,
} from 'lucide-react';
import Link from 'next/link';
import { useMemo, useState } from 'react';
import {
  api, tokens, type AdminRefund, type AdminUser, type Attempt, type AuditEntry, type Job, type Role, type Span,
} from '@/lib/api';
import { resetTime, useMeta } from '@/lib/meta';
import { num, useLoad } from './data';
import { useToast } from './providers';
import {
  Avatar, Badge, Button, Card, Empty, ErrorNote, Input, Modal, Mono, PageHeader, SectionTitle, Select, Skeleton,
  StatTile, Switch, Tabs, Textarea, ago, human, money, tone, when, type Tone,
} from './ui';

// ---------------------------------------------------------------- tiny charts

/** One horizontal bar per row, one hue, value in ink at the end. */
export function BarList({ rows, unit = '', max }: {
  rows: { label: string; value: number; hint?: string; t?: Tone }[]; unit?: string; max?: number;
}) {
  const top = max ?? Math.max(...rows.map((r) => r.value), 1);
  if (!rows.length) return <p className="text-[var(--color-muted)]">Nothing in this window.</p>;
  return (
    <div className="space-y-3">
      {rows.map((row, i) => (
        <div key={row.label} title={`${row.label}: ${row.value.toLocaleString('en-IN')}${unit}${row.hint ? ` · ${row.hint}` : ''}`}>
          <div className="mb-1 flex items-baseline justify-between gap-3 text-[13px]">
            <span className="truncate font-medium">{row.label}</span>
            <span className="tnum shrink-0 font-semibold">
              {row.value.toLocaleString('en-IN')}{unit}
              {row.hint && <span className="ml-1.5 font-normal text-[var(--color-muted)]">{row.hint}</span>}
            </span>
          </div>
          <div className="h-2 overflow-hidden rounded-full bg-[var(--color-raised)]">
            <motion.div
              className="h-full rounded-full"
              style={{ background: row.t ? `var(--color-${row.t})` : 'var(--grad)' }}
              initial={{ width: 0 }}
              animate={{ width: `${Math.max((row.value / top) * 100, row.value ? 2 : 0)}%` }}
              transition={{ duration: 0.9, delay: 0.05 * i, ease: [0.2, 0.8, 0.2, 1] }}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

/** Parts of a whole as one segmented bar, with a labelled legend. */
export function SegmentBar({ parts }: { parts: { label: string; value: number; t: Tone }[] }) {
  const total = parts.reduce((a, p) => a + p.value, 0);
  return (
    <div>
      <div className="flex h-4 gap-[2px] overflow-hidden rounded-full bg-[var(--color-raised)]">
        {total > 0 && parts.filter((p) => p.value > 0).map((part, i) => (
          <motion.div
            key={part.label}
            title={`${part.label}: ${part.value} (${Math.round((part.value / total) * 100)}%)`}
            className="h-full first:rounded-l-full last:rounded-r-full"
            style={{ background: `var(--color-${part.t})` }}
            initial={{ width: 0 }}
            animate={{ width: `${(part.value / total) * 100}%` }}
            transition={{ duration: 0.9, delay: 0.08 * i, ease: [0.2, 0.8, 0.2, 1] }}
          />
        ))}
      </div>
      <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-3">
        {parts.map((part) => (
          <div key={part.label} className="flex items-center gap-2 text-[13px]">
            <span className="h-2.5 w-2.5 shrink-0 rounded-sm" style={{ background: `var(--color-${part.t})` }} />
            <span className="text-[var(--color-muted)]">{part.label}</span>
            <span className="tnum ml-auto font-semibold">{part.value}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- overview

const ACTION_ICON: Record<string, typeof Activity> = {
  refund: BadgeIndianRupee, booking: Ban, ticket: Ticket, auth: ShieldCheck, user: Users, profile: Users, job: Layers,
};

function AuditLine({ entry, index }: { entry: AuditEntry; index: number }) {
  const family = entry.action.split('.')[0];
  const Icon = ACTION_ICON[family] ?? Activity;
  const bad = entry.action.includes('failed') || entry.action.includes('rejected') || entry.action.includes('cancel');
  return (
    <motion.li
      initial={{ opacity: 0, x: -10 }}
      animate={{ opacity: 1, x: 0 }}
      transition={{ delay: Math.min(index * 0.03, 0.4) }}
      className="flex items-start gap-3 py-2.5"
    >
      <span className="mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-xl" style={tone(bad ? 'bad' : entry.source === 'voice' ? 'accent2' : 'accent', 0.12, 0)}>
        <Icon size={15} />
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-[13px]">
          <span className="font-semibold">{entry.actor_email ?? 'system'}</span>{' '}
          <span className="text-[var(--color-muted)]">{human(entry.action.replace('.', ' '))}</span>{' '}
          {entry.target_id && <Mono className="font-semibold">{entry.target_id.length > 20 ? entry.target_id.slice(0, 8) : entry.target_id}</Mono>}
        </p>
        <p className="text-[11px] text-[var(--color-muted)]">{ago(entry.at)} · via {entry.source}{entry.actor_role ? ` · ${entry.actor_role.toLowerCase()}` : ''}</p>
      </div>
    </motion.li>
  );
}

/**
 * Public demo only: put the demo data back now. Same job as the nightly reset.
 * Confirmed first, because it wipes what every other visitor is doing too.
 */
function DemoReset({ onDone }: { onDone: () => void }) {
  const meta = useMeta();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  if (!meta?.demo_mode) return null;

  async function reset() {
    setBusy(true);
    try {
      await api.demoReset();
      setOpen(false);
      toast('ok', 'Resetting the demo data', 'Fresh trips, refunds and tickets in a few seconds.');
      // The job takes a few seconds; refresh once it has had time to land.
      setTimeout(onDone, 6000);
    } catch (caught) {
      toast('bad', 'Could not reset the demo', (caught as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Button variant="secondary" icon={RotateCcw} onClick={() => setOpen(true)}>Reset demo data</Button>
      <Modal open={open} onClose={() => setOpen(false)} title="Reset the demo data?"
        footer={<>
          <Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
          <Button variant="danger" loading={busy} icon={RotateCcw} onClick={() => void reset()}>Reset now</Button>
        </>}>
        <div className="space-y-2 text-[var(--color-muted)]">
          <p>
            Every trip, refund, escalation and conversation goes back to how the demo starts. This is
            shared by everyone using the demo right now, not just you.
          </p>
          <p>It also happens automatically every night at {resetTime(meta)}, and can run once every 10 minutes.</p>
        </div>
      </Modal>
    </>
  );
}

export function AdminOverview() {
  const overview = useLoad(() => api.overview(), [], 15000);
  const calls = useLoad(() => api.callAnalytics(30), []);
  const pending = useLoad(() => api.refunds('PENDING'), [], 15000);
  const feed = useLoad(() => api.audit({ limit: 12 }), [], 8000);
  const o = overview.data?.overview;
  const name = tokens.getUser()?.name.split(' ')[0] ?? '';
  const t = calls.data?.totals;

  return (
    <div>
      <PageHeader eyebrow="Control tower" title={<>Good to see you, <span className="grad-text">{name}</span></>}
        subtitle="Refunds waiting on you, the escalation queue, and everything that happened in the last day."
        actions={<>
          <Button href="/admin/refunds" icon={BadgeIndianRupee}>Review refunds</Button>
          <Button variant="secondary" href="/admin/audit" icon={FileClock}>Audit log</Button>
          <DemoReset onDone={() => { overview.reload(); pending.reload(); feed.reload(); }} />
        </>} />
      {overview.error && <ErrorNote message={overview.error} />}
      <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-4">
        <StatTile label="Refunds awaiting approval" value={o ? num(o.refunds_pending) : null} icon={BadgeIndianRupee} t="accent" hint={o ? `${money(num(o.refunds_pending_amount))} on hold` : undefined} href="/admin/refunds" />
        <StatTile label="Open escalations" value={o ? num(o.tickets_open) : null} icon={Inbox} t="accent2" delay={0.05} href="/admin/escalations" />
        <StatTile label="Calls, last 24h" value={o ? num(o.calls_24h) : null} icon={PhoneCall} t="info" delay={0.1} href="/admin/calls" />
        <StatTile label="Dead-lettered jobs" value={o ? num(o.jobs_dead) : null} icon={Skull} t={o && num(o.jobs_dead) > 0 ? 'bad' : 'ok'} delay={0.15} href="/admin/queue" />
        <StatTile label="Customers" value={o ? num(o.customers) : null} icon={Users} t="accent" delay={0.2} href="/admin/customers" />
        <StatTile label="Confirmed bookings" value={o ? num(o.bookings_confirmed) : null} icon={Ticket} t="ok" delay={0.25} />
        <StatTile label="Audit events, 24h" value={o ? num(o.audit_24h) : null} icon={FileClock} t="info" delay={0.3} href="/admin/audit" />
        <StatTile label="Avg call length" value={t?.avg_duration_ms ? Math.round(t.avg_duration_ms / 1000) : calls.data ? 0 : null} icon={Clock3} t="accent2" delay={0.35} hint="seconds, last 30 days" />
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Card delay={0.1} className="p-5">
          <SectionTitle title="How calls ended" subtitle="Last 30 days" icon={PhoneCall} />
          {t ? <SegmentBar parts={[
            { label: 'Completed', value: t.successful, t: 'ok' },
            { label: 'Escalated', value: t.escalated, t: 'warn' },
            { label: 'Failed', value: t.failed, t: 'bad' },
            { label: 'Abandoned', value: t.abandoned, t: 'muted' },
            { label: 'In progress', value: t.in_progress, t: 'info' },
          ]} /> : <Skeleton rows={2} className="h-8" />}
          <div className="mt-6">
            <p className="mb-3 text-[12px] font-bold tracking-wider text-[var(--color-muted)] uppercase">Calls by intent</p>
            {calls.data ? <BarList rows={calls.data.by_intent.slice(0, 6).map((r) => ({
              label: human(r.intent), value: r.calls, hint: r.escalated ? `${r.escalated} escalated` : undefined,
            }))} /> : <Skeleton rows={4} className="h-6" />}
          </div>
        </Card>

        <Card delay={0.15} className="p-5">
          <SectionTitle title="Live activity" subtitle="Every action, from the portals and the voice agent" icon={Activity}
            action={<Link href="/admin/audit" className="text-[13px] font-semibold text-[var(--color-accent)] hover:underline">All →</Link>} />
          {feed.data ? (
            <ul className="divide-y divide-[var(--color-line)]">
              {feed.data.entries.map((e, i) => <AuditLine key={e.id} entry={e} index={i} />)}
            </ul>
          ) : <Skeleton rows={6} className="h-10" />}
        </Card>

        <Card delay={0.2} className="p-5 lg:col-span-2">
          <SectionTitle title="Refunds waiting on you" subtitle="Every refund needs an admin's approval before money moves" icon={BadgeIndianRupee}
            action={<Button size="sm" variant="secondary" href="/admin/refunds" iconRight={ChevronRight}>Open refund desk</Button>} />
          {pending.data?.refunds.length === 0 ? <Empty title="All caught up" icon={CheckCircle2}>No refunds are waiting.</Empty> : (
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
              {(pending.data?.refunds ?? []).slice(0, 6).map((r, i) => (
                <motion.div key={r.id} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.05 * i }}
                  className="rounded-2xl border border-[var(--color-line)] p-4">
                  <div className="flex items-center justify-between">
                    <Mono className="font-bold text-[var(--color-accent)]">{r.reference}</Mono>
                    <span className="text-lg font-extrabold">{money(num(r.amount), r.currency)}</span>
                  </div>
                  <p className="mt-1 text-[13px]"><span className="font-semibold">{r.customer_name}</span> · {r.origin} → {r.destination}</p>
                  <p className="text-[12px] text-[var(--color-muted)]">requested {ago(r.requested_at)}</p>
                </motion.div>
              ))}
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- refunds

type RefundTab = 'PENDING' | 'COMPLETED' | 'REJECTED' | '';

export function RefundDesk() {
  const toast = useToast();
  const [tab, setTab] = useState<RefundTab>('PENDING');
  const { data, error, loading, reload } = useLoad(() => api.refunds(tab), [tab]);
  const [deciding, setDeciding] = useState<{ refund: AdminRefund; approve: boolean } | null>(null);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const total = useMemo(() => (data?.refunds ?? []).reduce((a, r) => a + num(r.amount), 0), [data]);

  async function decide() {
    if (!deciding) return;
    setBusy(true);
    try {
      if (deciding.approve) await api.approveRefund(deciding.refund.id, note.trim() || undefined);
      else await api.rejectRefund(deciding.refund.id, note.trim());
      toast('ok', `${deciding.refund.reference} ${deciding.approve ? 'approved' : 'rejected'}`,
        deciding.approve ? `${money(num(deciding.refund.amount))} is on its way to ${deciding.refund.customer_name}.` : 'The customer will see your reason.');
      setDeciding(null);
      setNote('');
      await reload();
    } catch (caught) {
      toast('bad', 'Could not record the decision', (caught as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <PageHeader eyebrow="Money out" title="Refund desk"
        subtitle="Cancellations create a pending refund. Nothing is paid until an admin approves it here." />
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <Tabs id="refund-tabs" value={tab} onChange={setTab} tabs={[
          { value: 'PENDING', label: 'Awaiting approval', icon: Clock3 },
          { value: 'COMPLETED', label: 'Approved', icon: CheckCircle2 },
          { value: 'REJECTED', label: 'Rejected', icon: XCircle },
          { value: '', label: 'All' },
        ]} />
        {data && <p className="text-[13px] text-[var(--color-muted)]">{data.refunds.length} refunds · <span className="font-bold text-[var(--color-ink)]">{money(total)}</span></p>}
      </div>
      {error && <ErrorNote message={error} />}
      {loading && !data ? <Skeleton rows={5} className="h-20" /> : data?.refunds.length === 0 ? (
        <Empty title={tab === 'PENDING' ? 'Nothing to approve' : 'No refunds here'} icon={CheckCircle2}>
          {tab === 'PENDING' ? 'Every refund has a decision.' : 'Try another tab.'}
        </Empty>
      ) : (
        <div className="space-y-3">
          <AnimatePresence mode="popLayout">
            {data?.refunds.map((r, i) => (
              <motion.div key={r.id} layout initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, x: 60 }}
                transition={{ delay: Math.min(i * 0.03, 0.3) }}
                className="card lift flex flex-wrap items-center gap-4 rounded-3xl p-4 sm:p-5">
                <span className="grid h-12 w-12 shrink-0 place-items-center rounded-2xl" style={tone(r.status === 'REJECTED' ? 'bad' : r.status === 'COMPLETED' ? 'ok' : 'accent', 0.12, 0)}>
                  <BadgeIndianRupee size={22} />
                </span>
                <div className="min-w-44 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Mono className="font-bold">{r.reference}</Mono><Badge value={r.status} />
                  </div>
                  <p className="mt-0.5 text-[13px]">
                    <Link href={`/admin/customers/${r.customer_id}`} className="font-semibold hover:text-[var(--color-accent)]">{r.customer_name}</Link>
                    <span className="text-[var(--color-muted)]"> · {r.customer_tier.toLowerCase()} · PNR </span><Mono>{r.pnr}</Mono>
                  </p>
                  <p className="text-[12px] text-[var(--color-muted)]">{r.flight_number} {r.origin} → {r.destination} · flight {when(r.scheduled_departure)} · requested {ago(r.requested_at)}</p>
                  {r.decided_by && <p className="mt-1 text-[12px] text-[var(--color-muted)]">Decided by {r.decided_by}{r.decision_note ? `: “${r.decision_note}”` : ''}</p>}
                </div>
                <p className="text-2xl font-extrabold">{money(num(r.amount), r.currency)}</p>
                {(r.status === 'PENDING' || r.status === 'PROCESSING') && (
                  <div className="flex gap-2">
                    <Button variant="secondary" icon={XCircle} onClick={() => { setNote(''); setDeciding({ refund: r, approve: false }); }}>Reject</Button>
                    <Button variant="success" icon={CheckCircle2} onClick={() => { setNote(''); setDeciding({ refund: r, approve: true }); }}>Approve</Button>
                  </div>
                )}
              </motion.div>
            ))}
          </AnimatePresence>
        </div>
      )}

      <Modal open={Boolean(deciding)} onClose={() => setDeciding(null)}
        title={deciding ? `${deciding.approve ? 'Approve' : 'Reject'} ${deciding.refund.reference}` : ''}
        footer={<>
          <Button variant="ghost" onClick={() => setDeciding(null)}>Cancel</Button>
          <Button variant={deciding?.approve ? 'success' : 'danger'} loading={busy}
            disabled={!deciding?.approve && note.trim().length < 3} onClick={() => void decide()}
            icon={deciding?.approve ? CheckCircle2 : XCircle}>
            {deciding?.approve ? `Pay ${money(num(deciding.refund.amount))}` : 'Reject refund'}
          </Button>
        </>}>
        {deciding && (
          <div className="space-y-3">
            <p className="text-[var(--color-muted)]">
              {deciding.approve
                ? `Refund ${money(num(deciding.refund.amount))} to ${deciding.refund.customer_name}. A note is optional.`
                : `Tell ${deciding.refund.customer_name} why. They see this in their portal.`}
            </p>
            <Textarea value={note} onChange={(e) => setNote(e.target.value)} autoFocus
              placeholder={deciding.approve ? 'Optional note' : 'e.g. Non-refundable fare: the fare rules were accepted at booking.'} />
          </div>
        )}
      </Modal>
    </div>
  );
}

// ---------------------------------------------------------------- audit

const ACTION_FILTERS = ['', 'refund', 'booking', 'ticket', 'auth', 'user', 'profile', 'job'];

export function AuditLog() {
  const [action, setAction] = useState('');
  const [source, setSource] = useState('');
  const [q, setQ] = useState('');
  const [search, setSearch] = useState('');
  const [open, setOpen] = useState<AuditEntry | null>(null);
  const { data, error, loading } = useLoad(() => api.audit({ action, source, q: search, limit: 200 }), [action, source, search], 6000);
  return (
    <div>
      <PageHeader eyebrow="Who did what" title="Audit log"
        subtitle="Every sign-in, refund decision, cancellation, ticket move and role change, from the portals and from the voice agent. Refreshes every 6 seconds." />
      <Card className="mb-5 p-4">
        <form onSubmit={(e) => { e.preventDefault(); setSearch(q.trim()); }} className="flex flex-wrap items-end gap-3">
          <div className="min-w-56 flex-1"><Input icon={Search} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Email or target (PNR, RF…, ticket)" /></div>
          <Select value={action} onChange={(e) => setAction(e.target.value)} className="w-40">
            {ACTION_FILTERS.map((a) => <option key={a} value={a}>{a ? human(a) : 'All actions'}</option>)}
          </Select>
          <Select value={source} onChange={(e) => setSource(e.target.value)} className="w-36">
            <option value="">All sources</option><option value="api">Portal</option><option value="voice">Voice agent</option>
          </Select>
          <Button type="submit" icon={Filter}>Apply</Button>
        </form>
      </Card>
      {error && <ErrorNote message={error} />}
      {loading && !data ? <Skeleton rows={8} className="h-12" /> : (
        <Card className="overflow-hidden p-0">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-[13px]">
              <thead className="border-b border-[var(--color-line)] bg-[var(--color-raised)] text-[11px] font-bold tracking-wider text-[var(--color-muted)] uppercase">
                <tr>{['When', 'Who', 'Action', 'Target', 'Source', 'IP'].map((h) => <th key={h} className="px-4 py-3">{h}</th>)}</tr>
              </thead>
              <tbody>
                {data?.entries.map((e) => (
                  <tr key={e.id} onClick={() => setOpen(e)} className="cursor-pointer border-b border-[var(--color-line)] transition-colors last:border-0 hover:bg-[var(--color-raised)]">
                    <td className="px-4 py-2.5 whitespace-nowrap text-[var(--color-muted)]" title={e.at}>{when(e.at)}</td>
                    <td className="px-4 py-2.5"><span className="font-semibold">{e.actor_email ?? 'system'}</span>{e.actor_role && <span className="ml-1.5 text-[11px] text-[var(--color-muted)]">{e.actor_role.toLowerCase()}</span>}</td>
                    <td className="px-4 py-2.5"><Mono className="font-semibold">{e.action}</Mono></td>
                    <td className="px-4 py-2.5">{e.target_id ? <Mono>{e.target_type}:{e.target_id.length > 20 ? e.target_id.slice(0, 8) : e.target_id}</Mono> : '—'}</td>
                    <td className="px-4 py-2.5"><Badge value={e.source} label={e.source === 'voice' ? 'Voice agent' : 'Portal'} t={e.source === 'voice' ? 'accent2' : 'info'} /></td>
                    <td className="px-4 py-2.5"><Mono className="text-[var(--color-muted)]">{e.ip ?? '—'}</Mono></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data?.entries.length === 0 && <div className="p-6"><Empty title="No matching events" icon={FileClock} /></div>}
        </Card>
      )}
      <Modal open={Boolean(open)} onClose={() => setOpen(null)} title={open?.action ?? ''} wide>
        {open && (
          <div className="space-y-3 text-[13px]">
            <p><span className="text-[var(--color-muted)]">At</span> {when(open.at, true)} · <span className="text-[var(--color-muted)]">by</span> {open.actor_email ?? 'system'} ({open.actor_role ?? '—'}) · via {open.source}</p>
            <pre className="max-h-80 overflow-auto rounded-2xl bg-[var(--color-raised)] p-4 font-[family-name:var(--font-mono)] text-[12px]">{JSON.stringify(open.details, null, 2)}</pre>
          </div>
        )}
      </Modal>
    </div>
  );
}

// ---------------------------------------------------------------- traces

const LOOKBACKS = ['15m', '1h', '6h', '24h', '7d'];

export function TraceList() {
  const services = useLoad(() => api.services(), []);
  const [service, setService] = useState('api');
  const [lookback, setLookback] = useState('1h');
  const { data, error, loading, reload } = useLoad(() => api.traces({ service, lookback, limit: 40 }), [service, lookback]);
  // CORS preflights are noise here: every cross-origin call makes one.
  const traces = (data?.traces ?? []).filter((t) => !t.root.startsWith('OPTIONS'));
  const slowest = Math.max(...traces.map((t) => t.duration_ms), 1);
  return (
    <div>
      <PageHeader eyebrow="Distributed tracing" title="Traces"
        subtitle="One request followed across the API, the AI service, the MCP tools server and the flight service: where the time went, and where it broke."
        actions={<Button variant="secondary" icon={RefreshCw} onClick={() => void reload()}>Refresh</Button>} />
      <div className="mb-5 flex flex-wrap gap-3">
        <Select value={service} onChange={(e) => setService(e.target.value)} className="w-48">
          {(services.data?.services ?? ['api']).map((s) => <option key={s} value={s}>{s}</option>)}
        </Select>
        <Tabs id="lookback" value={lookback} onChange={setLookback} tabs={LOOKBACKS.map((l) => ({ value: l, label: l }))} />
      </div>
      {(error || services.error) && <ErrorNote message={error ?? services.error ?? ''} />}
      {loading && !data ? <Skeleton rows={8} className="h-14" /> : traces.length === 0 ? (
        <Empty title="No traces in this window" icon={Waypoints}>Use the app for a moment, or widen the window.</Empty>
      ) : (
        <div className="space-y-2">
          {traces.map((t, i) => (
            <motion.div key={t.id} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: Math.min(i * 0.02, 0.3) }}>
              <Link href={`/admin/traces/${t.id}`} className="card lift flex flex-wrap items-center gap-4 rounded-2xl px-4 py-3">
                <span className="grid h-9 w-9 place-items-center rounded-xl" style={tone(t.error ? 'bad' : 'accent', 0.12, 0)}>
                  {t.error ? <AlertOctagon size={16} /> : <Waypoints size={16} />}
                </span>
                <div className="min-w-48 flex-1">
                  <p className="font-semibold">{t.root}</p>
                  <p className="text-[12px] text-[var(--color-muted)]">{ago(t.started_at)} · {t.spans} spans · {t.services.join(' → ')}</p>
                </div>
                <div className="w-40" title={`${t.duration_ms} ms`}>
                  <div className="h-1.5 overflow-hidden rounded-full bg-[var(--color-raised)]">
                    <motion.div className="h-full rounded-full" style={{ background: t.error ? 'var(--color-bad)' : 'var(--grad)' }}
                      initial={{ width: 0 }} animate={{ width: `${Math.max((t.duration_ms / slowest) * 100, 2)}%` }} transition={{ duration: 0.8 }} />
                  </div>
                </div>
                <span className="tnum w-20 text-right font-bold">{t.duration_ms.toLocaleString('en-IN')} ms</span>
              </Link>
            </motion.div>
          ))}
        </div>
      )}
    </div>
  );
}

/** A waterfall: each span a bar at its offset, indented under its parent. */
export function TraceView({ id }: { id: string }) {
  const { data, error } = useLoad(() => api.trace(id), [id]);
  const rows = useMemo(() => {
    if (!data) return [];
    const depth = new Map<string, number>();
    return data.spans.map((s: Span) => {
      const d = s.parent && depth.has(s.parent) ? depth.get(s.parent)! + 1 : 0;
      depth.set(s.id, d);
      return { ...s, depth: d };
    });
  }, [data]);
  const services = [...new Set(rows.map((r) => r.service))];
  const SERVICE_TONES: Tone[] = ['accent', 'info', 'accent2', 'ok', 'warn'];
  const colour = (s: string) => SERVICE_TONES[services.indexOf(s) % SERVICE_TONES.length];

  if (error) return <ErrorNote message={error} />;
  if (!data) return <Skeleton rows={8} className="h-8" />;
  const total = Math.max(data.trace.duration_ms, 1);
  return (
    <div>
      <Link href="/admin/traces" className="mb-4 inline-flex items-center gap-1.5 text-[13px] font-semibold text-[var(--color-muted)] hover:text-[var(--color-accent)]">
        <ArrowLeft size={15} /> Traces
      </Link>
      <PageHeader eyebrow={`Trace ${id.slice(0, 12)}`} title={data.trace.root}
        subtitle={`${data.trace.duration_ms.toLocaleString('en-IN')} ms · ${data.trace.spans} spans · ${when(data.trace.started_at, true)}`} />
      <Card className="p-5">
        <div className="mb-4 flex flex-wrap gap-3">
          {services.map((s) => (
            <span key={s} className="flex items-center gap-1.5 text-[13px]">
              <span className="h-2.5 w-2.5 rounded-sm" style={{ background: `var(--color-${colour(s)})` }} />{s}
            </span>
          ))}
        </div>
        <div className="space-y-1">
          {rows.map((s, i) => (
            <div key={s.id} className="grid grid-cols-[minmax(180px,38%)_1fr_70px] items-center gap-3 rounded-lg px-2 py-1 hover:bg-[var(--color-raised)]"
              title={`${s.service} · ${s.name} · starts +${s.offset_ms} ms · ${s.duration_ms} ms`}>
              <p className="truncate text-[12px]" style={{ paddingLeft: s.depth * 14 }}>
                {s.error && <AlertOctagon size={12} className="mr-1 inline text-[var(--color-bad)]" />}
                <span className="text-[var(--color-muted)]">{s.service}</span> {s.name}
              </p>
              <div className="relative h-4">
                <motion.div className="absolute top-0 h-full rounded"
                  style={{ left: `${(s.offset_ms / total) * 100}%`, background: s.error ? 'var(--color-bad)' : `var(--color-${colour(s.service)})` }}
                  initial={{ width: 0 }} animate={{ width: `max(${(s.duration_ms / total) * 100}%, 3px)` }}
                  transition={{ duration: 0.6, delay: Math.min(i * 0.02, 0.5) }} />
              </div>
              <span className="tnum text-right text-[12px] font-semibold">{s.duration_ms} ms</span>
            </div>
          ))}
        </div>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------- users

export function UserAdmin() {
  const toast = useToast();
  const me = tokens.getUser()?.sub;
  const [tab, setTab] = useState<'staff' | 'customers'>('staff');
  const { data, error, loading, reload } = useLoad(() => api.users(), []);
  const [saving, setSaving] = useState<string | null>(null);
  const users = (data?.users ?? []).filter((u) => (tab === 'staff') === (u.role !== 'USER'));

  async function update(user: AdminUser, patch: { role?: Role; is_active?: boolean }) {
    setSaving(user.id);
    try {
      await api.updateUser(user.id, patch);
      toast('ok', `Updated ${user.full_name}`, patch.role ? `Now ${human(patch.role)}.` : patch.is_active ? 'Can sign in again.' : 'Signed out and blocked.');
      await reload();
    } catch (caught) {
      toast('bad', 'Could not update', (caught as Error).message);
    } finally {
      setSaving(null);
    }
  }

  return (
    <div>
      <PageHeader eyebrow="Access" title="Users & roles"
        subtitle="Promote staff between supervisor and admin, or switch an account off. You can't change your own account, so there is always an admin left." />
      <div className="mb-5">
        <Tabs id="user-tabs" value={tab} onChange={setTab} tabs={[
          { value: 'staff', label: 'Staff', count: data?.users.filter((u) => u.role !== 'USER').length },
          { value: 'customers', label: 'Customer logins', count: data?.users.filter((u) => u.role === 'USER').length },
        ]} />
      </div>
      {error && <ErrorNote message={error} />}
      {loading && !data ? <Skeleton rows={6} className="h-16" /> : (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {users.map((u, i) => (
            <Card key={u.id} delay={Math.min(i * 0.03, 0.3)} className={`p-4 ${u.is_active ? '' : 'opacity-60'}`}>
              <div className="flex items-center gap-3">
                <Avatar name={u.full_name} size={42} />
                <div className="min-w-0 flex-1">
                  <p className="truncate font-bold">{u.full_name} {u.id === me && <span className="text-[12px] font-semibold text-[var(--color-accent)]">(you)</span>}</p>
                  <p className="truncate text-[12px] text-[var(--color-muted)]">{u.email} · last in {ago(u.last_login_at)}</p>
                </div>
                {u.role === 'USER' ? <Badge value={u.tier ?? 'STANDARD'} label={`${num(u.bookings)} trips`} t="info" /> : (
                  <Select value={u.role} disabled={u.id === me || saving === u.id} onChange={(e) => void update(u, { role: e.target.value as Role })} className="w-36 py-1.5">
                    <option value="SUPERVISOR">Supervisor</option><option value="ADMIN">Admin</option>
                  </Select>
                )}
              </div>
              <div className="mt-2 border-t border-[var(--color-line)] pt-1">
                <Switch checked={u.is_active} label={u.is_active ? 'Can sign in' : 'Switched off'}
                  onChange={(value) => { if (u.id !== me) void update(u, { is_active: value }); }} />
              </div>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- queue & failures

export function QueueMonitor() {
  const toast = useToast();
  const jobs = useLoad(() => Promise.all([api.jobs({ limit: '40' }), api.deadLetters()]), [], 3000);
  const [selected, setSelected] = useState<{ job: Job; attempts: Attempt[] } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const live = jobs.data?.[0].live;

  async function requeue(id: string) {
    setBusy(id);
    try {
      await api.retryJob(id);
      toast('ok', 'Requeued', 'The attempt count was reset.');
      await jobs.reload();
    } catch (caught) {
      toast('bad', 'Could not requeue', (caught as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function inspect(id: string) {
    try { setSelected(await api.job(id)); } catch (caught) { toast('bad', 'Could not load the job', (caught as Error).message); }
  }

  const worst = Math.max(...(selected?.attempts ?? []).map((a) => a.backoff_ms ?? 0), 1);
  return (
    <div>
      <PageHeader eyebrow="Background work" title="Job queue"
        subtitle="Cancellations, reschedules and notifications that run after the call. Retries back off; what keeps failing lands in dead letters for a person." />
      {jobs.error && <ErrorNote message={jobs.error} />}
      <div className="mb-6 grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-6">
        <StatTile label="High priority" value={live ? live.ready.HIGH ?? 0 : null} icon={Gauge} t="bad" />
        <StatTile label="Medium" value={live ? live.ready.MEDIUM ?? 0 : null} icon={Gauge} t="warn" delay={0.03} />
        <StatTile label="Low" value={live ? live.ready.LOW ?? 0 : null} icon={Gauge} t="muted" delay={0.06} />
        <StatTile label="Backing off" value={live ? live.scheduled : null} icon={Clock3} t="warn" delay={0.09} />
        <StatTile label="Running" value={live ? live.processing : null} icon={Activity} t="info" delay={0.12} />
        <StatTile label="Dead letters" value={live ? live.dead_letter : null} icon={Skull} t={live?.dead_letter ? 'bad' : 'ok'} delay={0.15} />
      </div>

      {(jobs.data?.[1].jobs.length ?? 0) > 0 && (
        <Card className="mb-5 p-5" style={tone('bad', 0.04, 0.25)}>
          <SectionTitle title={`Dead letters (${jobs.data![1].jobs.length})`} subtitle="Automation gave up. Fix the cause before requeueing, or they will exhaust again." icon={Skull} />
          <div className="space-y-2">
            {jobs.data![1].jobs.map((job) => (
              <div key={job.id} className="flex flex-wrap items-center gap-3 rounded-2xl border border-[var(--color-line)] bg-[var(--color-panel)] px-4 py-2.5">
                <button onClick={() => void inspect(job.id)} className="font-[family-name:var(--font-mono)] text-[12px] font-bold text-[var(--color-accent)] hover:underline">{job.id.slice(0, 8)}</button>
                <Mono>{job.job_type}</Mono><Badge value={job.priority} />
                <span className="text-[13px] text-[var(--color-muted)]">{job.attempt} attempts · {job.last_error_code}</span>
                <Button size="sm" variant="secondary" className="ml-auto" icon={RotateCcw} loading={busy === job.id} onClick={() => void requeue(job.id)}>Requeue</Button>
              </div>
            ))}
          </div>
        </Card>
      )}

      <Card className="overflow-hidden p-0">
        <div className="px-5 pt-5"><SectionTitle title="Recent jobs" subtitle="Live, every 3 seconds" icon={Layers} /></div>
        {!jobs.data ? <div className="p-5"><Skeleton rows={6} className="h-10" /></div> : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-[13px]">
              <thead className="border-y border-[var(--color-line)] bg-[var(--color-raised)] text-[11px] font-bold tracking-wider text-[var(--color-muted)] uppercase">
                <tr>{['Job', 'Type', 'Priority', 'Status', 'Attempts', 'Created'].map((h) => <th key={h} className="px-4 py-3">{h}</th>)}</tr>
              </thead>
              <tbody>
                {jobs.data[0].jobs.map((job) => (
                  <tr key={job.id} className="border-b border-[var(--color-line)] last:border-0 hover:bg-[var(--color-raised)]">
                    <td className="px-4 py-2.5"><button onClick={() => void inspect(job.id)} className="font-[family-name:var(--font-mono)] text-[12px] font-bold text-[var(--color-accent)] hover:underline">{job.id.slice(0, 8)}</button></td>
                    <td className="px-4 py-2.5"><Mono>{job.job_type}</Mono></td>
                    <td className="px-4 py-2.5"><Badge value={job.priority} /></td>
                    <td className="px-4 py-2.5"><Badge value={job.status} /></td>
                    <td className="tnum px-4 py-2.5">{job.attempt_count}/{job.max_attempts}</td>
                    <td className="px-4 py-2.5 text-[var(--color-muted)]">{ago(job.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Modal open={Boolean(selected)} onClose={() => setSelected(null)} title={`Attempts · ${selected?.job.id.slice(0, 8) ?? ''}`} wide>
        {selected && (
          <div className="space-y-2">
            {selected.attempts.map((a) => (
              <div key={a.attempt_number} className="grid grid-cols-[30px_110px_minmax(0,1fr)_80px] items-center gap-3 rounded-xl border border-[var(--color-line)] px-3 py-2 text-[13px]"
                title={`Waited ${a.backoff_ms ?? 0} ms before this attempt`}>
                <span className="tnum font-bold">#{a.attempt_number}</span>
                <Badge value={a.status} />
                <div>
                  <div className="h-1.5 overflow-hidden rounded-full bg-[var(--color-raised)]">
                    <motion.div className="h-full rounded-full" style={{ background: 'var(--color-warn)' }} initial={{ width: 0 }} animate={{ width: `${((a.backoff_ms ?? 0) / worst) * 100}%` }} />
                  </div>
                  <p className="mt-1 truncate text-[11px] text-[var(--color-muted)]">{a.error_type ?? 'ok'}{a.error_message ? `: ${a.error_message}` : ''}</p>
                </div>
                <span className="tnum text-right text-[12px]">{a.backoff_ms ? `${(a.backoff_ms / 1000).toFixed(1)}s wait` : '—'}</span>
              </div>
            ))}
          </div>
        )}
      </Modal>
    </div>
  );
}

export function FailureBoard() {
  const [days, setDays] = useState('7');
  const { data, error } = useLoad(() => api.failureAnalytics(Number(days)), [days]);
  const retryRate = data?.retries.total_attempts ? Math.round((data.retries.retries / data.retries.total_attempts) * 100) : 0;
  return (
    <div>
      <PageHeader eyebrow="Reliability" title="Failures"
        subtitle="Where errors come from, and whether they were worth retrying."
        actions={<Tabs id="fail-days" value={days} onChange={setDays} tabs={['1', '7', '30', '90'].map((d) => ({ value: d, label: `${d}d` }))} />} />
      {error && <ErrorNote message={error} />}
      <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-4">
        <StatTile label="Retry rate" value={data ? retryRate : null} icon={RotateCcw} t={retryRate > 30 ? 'warn' : 'accent'} hint="% of attempts that were retries" />
        <StatTile label="Avg backoff" value={data ? Number(((data.retries.avg_backoff_ms ?? 0) / 1000).toFixed(1)) : null} decimals={1} icon={Clock3} t="accent2" delay={0.05} hint="seconds before a retry" />
        <StatTile label="Retrying now" value={data ? data.open.retrying : null} icon={Activity} t="warn" delay={0.1} />
        <StatTile label="Dead lettered" value={data ? data.open.dead_letter : null} icon={Skull} t={data?.open.dead_letter ? 'bad' : 'ok'} delay={0.15} />
      </div>
      <Card className="p-5">
        <SectionTitle title="Failures by service" subtitle="Occurrences in the window" icon={AlertOctagon} />
        {data ? <BarList rows={data.by_service.map((r) => ({
          label: `${r.service} · ${r.error_type}`, value: r.occurrences,
          hint: `${r.error_class.toLowerCase()} · ${ago(r.last_seen)}`,
        }))} /> : <Skeleton rows={4} className="h-8" />}
      </Card>
    </div>
  );
}
