'use client';

/**
 * Screens supervisors and admins share: the escalation queue, a ticket, the
 * customer directory and the call log. Each takes `base` ("/desk" or
 * "/admin") so its links stay inside the portal it was opened from, and admin
 * extras (cancelling a booking) are switched on by a prop, never by guessing.
 */
import { AnimatePresence, motion } from 'motion/react';
import {
  ArrowLeft, ArrowUpRight, Ban, CheckCircle2, Clock3, Hand, Headphones, Inbox, Mail, MessageSquare,
  Phone, PhoneCall, Search, ShieldAlert, Sparkles, Ticket as TicketIcon, Undo2, UserRound, Users,
} from 'lucide-react';
import Link from 'next/link';
import { useMemo, useState } from 'react';
import { api, tokens, type CustomerBooking, type Ticket } from '@/lib/api';
import { BookingRow } from './flight';
import { num, useLoad } from './data';
import { useToast } from './providers';
import { Transcript, turnsToEntries } from './support';
import {
  Avatar, Badge, Button, Card, Empty, ErrorNote, Input, Modal, Mono, PageHeader, SectionTitle, Select,
  Skeleton, StatTile, Tabs, Textarea, ago, human, money, tone, when,
} from './ui';

// ---------------------------------------------------------------- tickets

type TicketFilter = 'ACTIVE' | 'mine' | 'OPEN' | 'RESOLVED' | 'all';

const CHANNEL_ICON = { phone: Phone, browser: Headphones, web: MessageSquare } as const;

function TicketCard({ ticket, base, index, me, onClaim, claiming }: {
  ticket: Ticket; base: string; index: number; me: string; onClaim: () => void; claiming: boolean;
}) {
  const Channel = CHANNEL_ICON[(ticket.channel ?? 'web') as keyof typeof CHANNEL_ICON] ?? MessageSquare;
  const mine = ticket.assigned_to === me;
  // Claimable: waiting, and either nobody's or already yours.
  const open = (ticket.status === 'OPEN' || ticket.status === 'WAITING') && (!ticket.assigned_to || mine);
  return (
    <motion.div
      layout
      initial={{ opacity: 0, y: 16 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, scale: 0.96 }}
      transition={{ delay: Math.min(index * 0.04, 0.4) }}
      className={`card lift relative overflow-hidden rounded-3xl p-5 ${mine ? 'grad-border' : ''}`}
    >
      {ticket.priority === 'URGENT' || ticket.priority === 'HIGH' ? (
        <span className="absolute top-0 left-0 h-full w-1" style={{ background: `var(--color-${ticket.priority === 'URGENT' ? 'bad' : 'accent2'})` }} />
      ) : null}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <Mono className="font-bold text-[var(--color-accent)]">{ticket.reference}</Mono>
            <Badge value={ticket.priority} />
            <Badge value={ticket.status} />
          </div>
          <Link href={`${base}/tickets/${ticket.id}`} className="mt-2 block text-[15px] font-bold hover:text-[var(--color-accent)]">
            {ticket.subject}
          </Link>
          {ticket.escalation_reason && (
            <p className="mt-1 line-clamp-2 text-[13px] text-[var(--color-muted)]">{ticket.escalation_reason}</p>
          )}
        </div>
        <div className="flex items-center gap-2">
          {open && (
            <Button size="sm" icon={Hand} loading={claiming} onClick={onClaim}>Claim</Button>
          )}
          <Button size="sm" variant="secondary" href={`${base}/tickets/${ticket.id}`} iconRight={ArrowUpRight}>Open</Button>
        </div>
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-[var(--color-line)] pt-3 text-[13px]">
        <span className="flex items-center gap-2">
          <Avatar name={ticket.customer_name ?? '?'} size={24} />
          <span className="font-semibold">{ticket.customer_name ?? 'Unknown caller'}</span>
          {ticket.customer_tier && <Badge value={ticket.customer_tier} dot={false} />}
        </span>
        <span className="flex items-center gap-1.5 text-[var(--color-muted)]"><Channel size={14} /> {ticket.channel ?? 'web'}</span>
        <span className="flex items-center gap-1.5 text-[var(--color-muted)]"><Clock3 size={14} /> {ago(ticket.created_at)}</span>
        <span className="ml-auto flex items-center gap-1.5 text-[var(--color-muted)]">
          <UserRound size={14} /> {ticket.assignee ? (mine ? 'You' : ticket.assignee) : 'Unassigned'}
        </span>
      </div>
    </motion.div>
  );
}

export function TicketBoard({ base, title = 'Escalation queue' }: { base: string; title?: string }) {
  const toast = useToast();
  const me = tokens.getUser()?.sub ?? '';
  const [filter, setFilter] = useState<TicketFilter>('ACTIVE');
  const [claiming, setClaiming] = useState<string | null>(null);
  const params = filter === 'mine' ? { mine: true } : filter === 'all' ? {} : { status: filter };
  const { data, error, loading, reload } = useLoad(() => api.tickets(params), [filter], 8000);
  const counts = data?.counts ?? {};
  const c = (k: string) => num(counts[k]);

  async function claim(ticket: Ticket) {
    setClaiming(ticket.id);
    try {
      await api.claimTicket(ticket.id);
      toast('ok', `Claimed ${ticket.reference}`, 'It is yours until you resolve or release it.');
      await reload();
    } catch (caught) {
      toast('bad', 'Could not claim', (caught as Error).message);
    } finally {
      setClaiming(null);
    }
  }

  return (
    <div>
      <PageHeader
        eyebrow="Human handoff"
        title={title}
        subtitle="Conversations the agent passed to a person. Claim one, read the call, fix it, resolve it with a note the customer will see."
      />
      <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-4">
        <StatTile label="Waiting for someone" value={data ? c('OPEN') + c('WAITING') : null} icon={Inbox} t="accent" delay={0} />
        <StatTile label="Being worked" value={data ? c('IN_PROGRESS') : null} icon={Headphones} t="info" delay={0.05} />
        <StatTile label="Resolved" value={data ? c('RESOLVED') : null} icon={CheckCircle2} t="ok" delay={0.1} />
        <StatTile label="All tickets" value={data ? Object.values(counts).reduce((a, b) => a + num(b), 0) : null} icon={TicketIcon} t="accent2" delay={0.15} />
      </div>
      <div className="mb-5">
        <Tabs
          id="ticket-filter"
          value={filter}
          onChange={setFilter}
          tabs={[
            { value: 'ACTIVE', label: 'Active', count: data ? c('OPEN') + c('WAITING') + c('IN_PROGRESS') : undefined },
            { value: 'mine', label: 'Mine' },
            { value: 'OPEN', label: 'Unclaimed', count: data ? c('OPEN') : undefined },
            { value: 'RESOLVED', label: 'Resolved' },
            { value: 'all', label: 'All' },
          ]}
        />
      </div>
      {error && <ErrorNote message={error} />}
      {loading && !data ? <Skeleton rows={4} className="h-32" /> : data?.tickets.length === 0 ? (
        <Empty title="Inbox zero" icon={Sparkles}>Nothing here. The agent is handling everything on its own.</Empty>
      ) : (
        <motion.div layout className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          <AnimatePresence mode="popLayout">
            {data?.tickets.map((ticket, i) => (
              <TicketCard key={ticket.id} ticket={ticket} base={base} index={i} me={me}
                onClaim={() => void claim(ticket)} claiming={claiming === ticket.id} />
            ))}
          </AnimatePresence>
        </motion.div>
      )}
    </div>
  );
}

export function TicketView({ id, base }: { id: string; base: string }) {
  const toast = useToast();
  const me = tokens.getUser()?.sub ?? '';
  const { data, error, reload } = useLoad(() => api.ticket(id), [id]);
  const [busy, setBusy] = useState<string | null>(null);
  const [resolving, setResolving] = useState(false);
  const [note, setNote] = useState('');

  async function act(action: 'claim' | 'release' | 'resolve') {
    setBusy(action);
    try {
      if (action === 'claim') await api.claimTicket(id);
      if (action === 'release') await api.releaseTicket(id);
      if (action === 'resolve') await api.resolveTicket(id, note);
      toast('ok', action === 'claim' ? 'Ticket claimed' : action === 'release' ? 'Released back to the queue' : 'Ticket resolved',
        action === 'resolve' ? 'The customer can see your note in their portal.' : undefined);
      setResolving(false);
      setNote('');
      await reload();
    } catch (caught) {
      toast('bad', 'That did not work', (caught as Error).message);
    } finally {
      setBusy(null);
    }
  }

  if (error) return <ErrorNote message={error} />;
  if (!data) return <Skeleton rows={4} className="h-40" />;
  const { ticket, conversation, bookings } = data;
  const mine = ticket.assigned_to === me;
  const closed = ticket.status === 'RESOLVED' || ticket.status === 'CLOSED';
  const takenByOther = Boolean(ticket.assigned_to) && !mine;

  return (
    <div>
      <Link href={base === '/admin' ? '/admin/escalations' : base} className="mb-4 inline-flex items-center gap-1.5 text-[13px] font-semibold text-[var(--color-muted)] hover:text-[var(--color-accent)]">
        <ArrowLeft size={15} /> Back to the queue
      </Link>
      <PageHeader
        eyebrow={ticket.reference}
        title={ticket.subject}
        subtitle={<span className="flex flex-wrap items-center gap-2"><Badge value={ticket.status} /><Badge value={ticket.priority} /> opened {ago(ticket.created_at)}</span>}
        actions={!closed && (
          <>
            {(!ticket.assigned_to || (mine && ticket.status !== 'IN_PROGRESS')) && <Button icon={Hand} loading={busy === 'claim'} onClick={() => void act('claim')}>Claim</Button>}
            {mine && <Button variant="secondary" icon={Undo2} loading={busy === 'release'} onClick={() => void act('release')}>Release</Button>}
            {!takenByOther && <Button variant="success" icon={CheckCircle2} onClick={() => setResolving(true)}>Resolve</Button>}
          </>
        )}
      />
      {takenByOther && !closed && (
        <div className="mb-5 flex items-center gap-2 rounded-2xl border px-4 py-3" style={tone('info', 0.08, 0.25)}>
          <ShieldAlert size={16} /><span className="text-[var(--color-ink)]">{ticket.assignee} is working on this one.</span>
        </div>
      )}
      {ticket.resolution && (
        <Card className="mb-5 p-5" style={tone('ok', 0.06, 0.25)}>
          <p className="text-[12px] font-bold tracking-wider text-[var(--color-ok)] uppercase">Resolution · {ticket.assignee}</p>
          <p className="mt-1 text-[var(--color-ink)]">{ticket.resolution}</p>
        </Card>
      )}

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1fr)_360px]">
        <Card className="p-5">
          <SectionTitle title="The conversation" subtitle={ticket.escalation_reason ?? 'What the customer and agent said'} icon={MessageSquare} />
          {conversation.length ? <Transcript entries={turnsToEntries(conversation)} technical youLabel={ticket.customer_name ?? 'Customer'} />
            : <Empty title="No transcript">This ticket was opened without a call.</Empty>}
        </Card>
        <div className="space-y-5">
          <Card delay={0.05} className="p-5">
            <SectionTitle title="Customer" icon={UserRound} />
            <div className="flex items-center gap-3">
              <Avatar name={ticket.customer_name ?? '?'} size={46} />
              <div className="min-w-0">
                <p className="font-bold">{ticket.customer_name ?? 'Unknown'}</p>
                {ticket.customer_tier && <Badge value={ticket.customer_tier} />}
              </div>
            </div>
            <div className="mt-4 space-y-2 text-[13px]">
              {ticket.customer_phone && <p className="flex items-center gap-2"><Phone size={14} className="text-[var(--color-muted)]" /> <Mono>{ticket.customer_phone}</Mono></p>}
              {ticket.customer_email && <p className="flex items-center gap-2"><Mail size={14} className="text-[var(--color-muted)]" /> {ticket.customer_email}</p>}
            </div>
            {ticket.customer_id && (
              <Button variant="soft" size="sm" className="mt-4 w-full" href={`${base}/customers/${ticket.customer_id}`} iconRight={ArrowUpRight}>
                Full profile
              </Button>
            )}
            {ticket.call_id && (
              <Button variant="ghost" size="sm" className="mt-1 w-full" href={`${base}/calls/${ticket.call_id}`} icon={PhoneCall}>
                Call record
              </Button>
            )}
          </Card>
          <Card delay={0.1} className="p-5">
            <SectionTitle title="Bookings" subtitle={`${bookings.length} on this account`} icon={TicketIcon} />
            <div className="space-y-2">
              {bookings.slice(0, 8).map((b) => (
                <BookingRow key={b.pnr} pnr={b.pnr} flight={b.flight_number} from={b.origin} to={b.destination}
                  departs={b.scheduled_departure} status={b.status} refund={b.refund_status} />
              ))}
              {!bookings.length && <p className="text-[var(--color-muted)]">No bookings.</p>}
            </div>
          </Card>
        </div>
      </div>

      <Modal
        open={resolving}
        onClose={() => setResolving(false)}
        title={`Resolve ${ticket.reference}`}
        footer={<>
          <Button variant="ghost" onClick={() => setResolving(false)}>Cancel</Button>
          <Button variant="success" icon={CheckCircle2} loading={busy === 'resolve'} disabled={note.trim().length < 3} onClick={() => void act('resolve')}>
            Resolve ticket
          </Button>
        </>}
      >
        <p className="mb-3 text-[var(--color-muted)]">Say what you did. The customer sees this note in their portal.</p>
        <Textarea value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Rebooked on 6E 2134 tomorrow at 07:10 and waived the change fee." autoFocus />
      </Modal>
    </div>
  );
}

// ---------------------------------------------------------------- customers

export function CustomerList({ base }: { base: string }) {
  const [q, setQ] = useState('');
  const [search, setSearch] = useState('');
  const { data, error, loading } = useLoad(() => api.customers(search), [search]);
  return (
    <div>
      <PageHeader eyebrow="Directory" title="Customers" subtitle="Search by name, email, phone or a booking reference." />
      <form onSubmit={(e) => { e.preventDefault(); setSearch(q.trim()); }} className="mb-6 flex max-w-xl gap-2">
        <Input icon={Search} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Priya, +9198…, or a PNR like UYO57P" className="flex-1" />
        <Button type="submit" icon={Search}>Search</Button>
      </form>
      {error && <ErrorNote message={error} />}
      {loading && !data ? <Skeleton rows={6} className="h-20" /> : data?.customers.length === 0 ? (
        <Empty title="No one matches" icon={Users}>Try part of a name or the full booking reference.</Empty>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {data?.customers.map((cu, i) => (
            <Link key={cu.id} href={`${base}/customers/${cu.id}`}>
              <Card hover delay={Math.min(i * 0.03, 0.3)} className="p-5">
                <div className="flex items-center gap-3">
                  <Avatar name={cu.full_name} size={44} />
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-bold">{cu.full_name}</p>
                    <p className="truncate text-[12px] text-[var(--color-muted)]">{cu.email ?? cu.phone}</p>
                  </div>
                  <Badge value={cu.tier} dot={false} />
                </div>
                <div className="mt-4 grid grid-cols-3 gap-2 text-center">
                  {[['Bookings', cu.bookings], ['Upcoming', cu.upcoming], ['Open tickets', cu.open_tickets]].map(([label, value]) => (
                    <div key={label as string} className="rounded-xl bg-[var(--color-raised)] py-2">
                      <p className="text-lg font-extrabold">{num(value as string)}</p>
                      <p className="text-[10px] font-semibold text-[var(--color-muted)] uppercase">{label}</p>
                    </div>
                  ))}
                </div>
              </Card>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}

export function CustomerView({ id, base, canCancel = false }: { id: string; base: string; canCancel?: boolean }) {
  const toast = useToast();
  const { data, error, reload } = useLoad(() => api.customer(id), [id]);
  const [tab, setTab] = useState<'bookings' | 'calls' | 'tickets'>('bookings');
  const [cancelling, setCancelling] = useState<CustomerBooking | null>(null);
  const [busy, setBusy] = useState(false);

  async function cancel() {
    if (!cancelling) return;
    setBusy(true);
    try {
      const result = await api.cancelBooking(cancelling.pnr);
      toast('ok', `Cancelled ${cancelling.pnr}`,
        result.refund ? `Refund ${result.refund.reference} for ${money(Number(result.refund.amount))} is waiting for approval.` : 'No refund was due on this fare.');
      setCancelling(null);
      await reload();
    } catch (caught) {
      toast('bad', 'Could not cancel', (caught as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (error) return <ErrorNote message={error} />;
  if (!data) return <Skeleton rows={4} className="h-32" />;
  const { customer, bookings, calls, tickets } = data;

  return (
    <div>
      <Link href={`${base}/customers`} className="mb-4 inline-flex items-center gap-1.5 text-[13px] font-semibold text-[var(--color-muted)] hover:text-[var(--color-accent)]">
        <ArrowLeft size={15} /> Customers
      </Link>
      <Card className="relative mb-6 overflow-hidden p-6">
        <div className="grad-bg grad-animate absolute inset-x-0 top-0 h-24 opacity-90" />
        <div className="relative flex flex-wrap items-end gap-5 pt-10">
          <div className="rounded-full border-4 border-[var(--color-panel)]"><Avatar name={customer.full_name} size={84} /></div>
          <div className="min-w-0 flex-1">
            <h1 className="text-2xl font-extrabold">{customer.full_name}</h1>
            <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] text-[var(--color-muted)]">
              <span className="flex items-center gap-1.5"><Phone size={13} /> <Mono>{customer.phone}</Mono></span>
              {(customer.login_email ?? customer.email) && <span className="flex items-center gap-1.5"><Mail size={13} /> {customer.login_email ?? customer.email}</span>}
              <span>Last sign-in {ago(customer.last_login_at)}</span>
            </div>
          </div>
          <Badge value={customer.tier} />
        </div>
      </Card>
      <div className="mb-5">
        <Tabs id="customer-tabs" value={tab} onChange={setTab} tabs={[
          { value: 'bookings', label: 'Bookings', count: bookings.length },
          { value: 'calls', label: 'Calls', count: calls.length },
          { value: 'tickets', label: 'Tickets', count: tickets.length },
        ]} />
      </div>
      <AnimatePresence mode="wait">
        <motion.div key={tab} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }} className="space-y-2">
          {tab === 'bookings' && bookings.map((b) => (
            <BookingRow key={b.pnr} pnr={b.pnr} flight={b.flight_number} from={b.origin} to={b.destination}
              departs={b.scheduled_departure} status={b.status} fare={b.fare_amount} currency={b.currency} refund={b.refund_status}
              action={canCancel && b.status === 'CONFIRMED' && new Date(b.scheduled_departure) > new Date() ? (
                <Button size="sm" variant="danger" icon={Ban} onClick={() => setCancelling(b)}>Cancel</Button>
              ) : undefined} />
          ))}
          {tab === 'calls' && (calls.length ? calls.map((call) => (
            <Link key={call.id} href={`${base}/calls/${call.id}`} className="flex flex-wrap items-center gap-3 rounded-2xl border border-[var(--color-line)] px-4 py-3 transition-colors hover:border-[rgb(var(--accent-rgb)/0.4)]">
              <PhoneCall size={16} className="text-[var(--color-accent)]" />
              <Mono>{call.id.slice(0, 8)}</Mono>
              <span className="font-semibold">{call.primary_intent ? human(call.primary_intent) : 'Conversation'}</span>
              <span className="text-[var(--color-muted)]">{call.channel} · {when(call.started_at)}</span>
              <span className="ml-auto flex gap-1.5"><Badge value={call.status} />{call.escalation_status !== 'NONE' && <Badge value={call.escalation_status} />}</span>
            </Link>
          )) : <Empty title="No calls yet" icon={PhoneCall} />)}
          {tab === 'tickets' && (tickets.length ? tickets.map((t) => (
            <Link key={t.id} href={`${base}/tickets/${t.id}`} className="flex flex-wrap items-center gap-3 rounded-2xl border border-[var(--color-line)] px-4 py-3 transition-colors hover:border-[rgb(var(--accent-rgb)/0.4)]">
              <Mono className="font-bold text-[var(--color-accent)]">{t.reference}</Mono>
              <span className="font-semibold">{t.subject}</span>
              <span className="ml-auto flex gap-1.5"><Badge value={t.priority} /><Badge value={t.status} /></span>
            </Link>
          )) : <Empty title="No tickets" icon={TicketIcon} />)}
        </motion.div>
      </AnimatePresence>

      <Modal open={Boolean(cancelling)} onClose={() => setCancelling(null)} title={`Cancel ${cancelling?.pnr ?? ''}?`}
        footer={<>
          <Button variant="ghost" onClick={() => setCancelling(null)}>Keep booking</Button>
          <Button variant="danger" icon={Ban} loading={busy} onClick={() => void cancel()}>Cancel booking</Button>
        </>}>
        {cancelling && (
          <div className="space-y-3">
            <BookingRow pnr={cancelling.pnr} flight={cancelling.flight_number} from={cancelling.origin} to={cancelling.destination}
              departs={cancelling.scheduled_departure} status={cancelling.status} fare={cancelling.fare_amount} currency={cancelling.currency} />
            <p className="text-[var(--color-muted)]">
              This goes through the same rules as the voice agent: the departure cut-off applies, and any refund is
              created as <b>pending</b> for an admin to approve. It is recorded in the audit log under your name.
            </p>
          </div>
        )}
      </Modal>
    </div>
  );
}

// ---------------------------------------------------------------- calls

const CALL_STATUSES = ['', 'COMPLETED', 'IN_PROGRESS', 'ESCALATED', 'FAILED', 'ABANDONED'];

export function CallList({ base }: { base: string }) {
  const [status, setStatus] = useState('');
  const { data, error, loading } = useLoad(() => api.calls({ status, limit: 60 }), [status], 10000);
  return (
    <div>
      <PageHeader eyebrow="Every conversation" title="Call log" subtitle={data ? `${data.total} calls on record` : undefined}
        actions={
          <Select value={status} onChange={(e) => setStatus(e.target.value)} className="w-48">
            {CALL_STATUSES.map((s) => <option key={s} value={s}>{s ? human(s) : 'All statuses'}</option>)}
          </Select>
        } />
      {error && <ErrorNote message={error} />}
      {loading && !data ? <Skeleton rows={8} className="h-14" /> : (
        <Card className="overflow-hidden p-0">
          <div className="overflow-x-auto">
            <table className="w-full text-left">
              <thead className="border-b border-[var(--color-line)] bg-[var(--color-raised)] text-[11px] font-bold tracking-wider text-[var(--color-muted)] uppercase">
                <tr>{['Call', 'Customer', 'Intent', 'Channel', 'Status', 'Turns', 'Started'].map((h) => <th key={h} className="px-4 py-3">{h}</th>)}</tr>
              </thead>
              <tbody>
                {data?.calls.map((call, i) => (
                  <motion.tr key={call.id} initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: Math.min(i * 0.015, 0.3) }}
                    className="border-b border-[var(--color-line)] transition-colors last:border-0 hover:bg-[var(--color-raised)]">
                    <td className="px-4 py-3"><Link href={`${base}/calls/${call.id}`} className="font-[family-name:var(--font-mono)] text-[12px] font-bold text-[var(--color-accent)] hover:underline">{call.id.slice(0, 8)}</Link></td>
                    <td className="px-4 py-3 font-semibold">{call.customer_name ?? <span className="text-[var(--color-muted)]">—</span>}</td>
                    <td className="px-4 py-3">{call.primary_intent ? human(call.primary_intent) : '—'}</td>
                    <td className="px-4 py-3 text-[var(--color-muted)]">{call.channel}</td>
                    <td className="px-4 py-3"><span className="flex gap-1.5"><Badge value={call.status} />{call.escalation_status !== 'NONE' && <Badge value={call.escalation_status} />}</span></td>
                    <td className="tnum px-4 py-3">{call.turns}</td>
                    <td className="px-4 py-3 text-[var(--color-muted)]">{ago(call.started_at)}</td>
                  </motion.tr>
                ))}
              </tbody>
            </table>
          </div>
          {data?.calls.length === 0 && <div className="p-6"><Empty title="No calls">Nothing matches that filter.</Empty></div>}
        </Card>
      )}
    </div>
  );
}

export function CallView({ id, base }: { id: string; base: string }) {
  const toast = useToast();
  const { data, error, reload } = useLoad(() => api.call(id), [id]);
  const [busy, setBusy] = useState(false);
  const canEscalate = tokens.getUser()?.permissions.includes('calls:escalate') ?? false;
  const entries = useMemo(() => turnsToEntries(data?.conversation ?? []), [data]);

  async function escalate() {
    setBusy(true);
    try {
      await api.escalate(id, 'Escalated from the dashboard');
      toast('ok', 'Escalated', 'A ticket is now in the supervisor queue.');
      await reload();
    } catch (caught) {
      toast('bad', 'Could not escalate', (caught as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (error) return <ErrorNote message={error} />;
  if (!data) return <Skeleton rows={4} className="h-40" />;
  const { call, jobs } = data;
  const seconds = call.duration_ms ? Math.round(call.duration_ms / 1000) : null;

  return (
    <div>
      <Link href={`${base}/calls`} className="mb-4 inline-flex items-center gap-1.5 text-[13px] font-semibold text-[var(--color-muted)] hover:text-[var(--color-accent)]">
        <ArrowLeft size={15} /> Call log
      </Link>
      <PageHeader eyebrow={`Call ${call.id.slice(0, 8)}`} title={call.primary_intent ? human(call.primary_intent) : 'Conversation'}
        subtitle={<span className="flex flex-wrap items-center gap-2"><Badge value={call.status} />{call.escalation_status !== 'NONE' && <Badge value={call.escalation_status} />} {call.channel} · {when(call.started_at, true)}</span>}
        actions={canEscalate && call.escalation_status === 'NONE' && (
          <Button variant="soft" icon={ArrowUpRight} loading={busy} onClick={() => void escalate()}>Escalate to a person</Button>
        )} />
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1fr)_320px]">
        <Card className="p-5">
          <SectionTitle title="Transcript" subtitle={`${entries.length} turns · tool calls and timings shown`} icon={MessageSquare} />
          {entries.length ? <Transcript entries={entries} technical youLabel={call.customer_name ?? 'Caller'} />
            : <Empty title="Nothing said">The call ended before anyone spoke.</Empty>}
        </Card>
        <div className="space-y-5">
          <Card delay={0.05} className="p-5">
            <SectionTitle title="Details" icon={PhoneCall} />
            <dl className="space-y-2.5 text-[13px]">
              {([
                ['Customer', call.customer_name ?? 'Not identified'],
                ['Phone', call.customer_phone ?? '—'],
                ['Channel', call.channel],
                ['Duration', seconds !== null ? `${Math.floor(seconds / 60)}m ${seconds % 60}s` : '—'],
                ['Flow', call.flow_id ?? '—'],
              ] as const).map(([k, v]) => (
                <div key={k} className="flex justify-between gap-3"><dt className="text-[var(--color-muted)]">{k}</dt><dd className="text-right font-semibold">{v}</dd></div>
              ))}
            </dl>
            {call.escalation_reason && <p className="mt-4 rounded-xl border px-3 py-2 text-[13px]" style={tone('warn', 0.07, 0.22)}><span className="text-[var(--color-ink)]">{call.escalation_reason}</span></p>}
            {call.summary && <p className="mt-4 text-[13px] text-[var(--color-muted)]">{call.summary}</p>}
          </Card>
          {jobs.length > 0 && (
            <Card delay={0.1} className="p-5">
              <SectionTitle title="Background jobs" icon={Clock3} />
              <div className="space-y-2">
                {jobs.map((job) => (
                  <div key={job.id} className="flex items-center gap-2 rounded-xl border border-[var(--color-line)] px-3 py-2">
                    <Mono>{job.job_type}</Mono>
                    <span className="ml-auto"><Badge value={job.status} /></span>
                  </div>
                ))}
              </div>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
