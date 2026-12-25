'use client';

/**
 * Talking to the agent: a browser call, a call to your phone, or typed chat.
 *
 * The same panel serves all three portals. What differs is what each person is
 * allowed to see afterwards: customers get plain language ("Looked up your
 * booking"), staff get the tool calls, arguments and timings.
 */
import { AnimatePresence, motion } from 'motion/react';
import {
  Bot, Check, CheckCircle2, Headphones, Keyboard, Loader2, MessageSquareText, Mic, Phone, PhoneCall as PhoneIcon,
  PhoneOff, Plane, SendHorizontal, Sparkles, TimerReset, TriangleAlert, UserRound, Wrench, X,
} from 'lucide-react';
import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  api, type FocusPreview, type PhoneCall, type PhoneStatus, type Role, type ToolCall, type Turn, type TurnResponse,
} from '@/lib/api';
import { RealtimeCall, type CallEvent } from '@/lib/realtime';
import { Badge, Button, Card, ErrorNote, Input, Mono, Tabs, tone } from './ui';

// ---------------------------------------------------------------- transcript

export interface Entry {
  who: 'you' | 'agent' | 'system';
  text: string;
  intent?: string | null;
  escalated?: boolean;
  awaiting?: boolean;
  tools?: ToolCall[];
  queued?: { job_id: string; tool: string }[];
  timings?: Record<string, number | null | undefined>;
  failed?: boolean;
}

/** Plain-language names for what the agent did, for customers. */
const TOOL_WORDS: Record<string, string> = {
  get_booking: 'Looked up your booking',
  check_flight_status: 'Checked the flight status',
  get_reschedule_options: 'Found other flights',
  check_refund_status: 'Checked the refund',
  check_airport_weather: 'Checked the weather',
  check_aircraft_position: 'Found the aircraft',
  cancel_booking: 'Cancelled the booking',
  reschedule_booking: 'Changed the booking',
  escalate_to_human: 'Passed you to a person',
  search_policy: 'Checked our policies',
};

export function turnsToEntries(turns: Turn[]): Entry[] {
  return turns.map((turn) => turn.speaker.toUpperCase() === 'CUSTOMER'
    ? { who: 'you' as const, text: turn.message }
    : turn.speaker.toUpperCase() === 'SYSTEM'
      ? { who: 'system' as const, text: turn.message }
      : {
        who: 'agent' as const,
        text: turn.message,
        intent: turn.intent,
        tools: turn.tool_calls ?? [],
        timings: { stt_ms: turn.stt_ms, llm_ms: turn.llm_ms, tts_ms: turn.tts_ms },
      });
}

export function Transcript({ entries, technical = false, youLabel = 'You', thinking = false }: {
  entries: Entry[]; technical?: boolean; youLabel?: string; thinking?: boolean;
}) {
  return (
    <div className="space-y-3">
      <AnimatePresence initial={false}>
        {entries.map((entry, index) => {
          if (entry.who === 'system') {
            return (
              <motion.div
                key={index}
                layout
                initial={{ opacity: 0, scale: 0.96 }}
                animate={{ opacity: 1, scale: 1 }}
                className="mx-auto flex max-w-lg items-start gap-2 rounded-2xl border px-3.5 py-2 text-[13px]"
                style={tone('warn', 0.08, 0.26)}
              >
                <TriangleAlert size={14} className="mt-0.5 shrink-0" />
                <span className="text-[var(--color-ink)]">{entry.text}</span>
              </motion.div>
            );
          }
          const you = entry.who === 'you';
          return (
            <motion.div
              key={index}
              layout
              initial={{ opacity: 0, y: 12, x: you ? 20 : -20 }}
              animate={{ opacity: 1, y: 0, x: 0 }}
              transition={{ type: 'spring', stiffness: 380, damping: 32 }}
              className={`flex gap-2.5 ${you ? 'flex-row-reverse' : ''}`}
            >
              <span
                className={`grid h-8 w-8 shrink-0 place-items-center rounded-full ${you ? '' : 'grad-bg text-white'}`}
                style={you ? tone('accent2', 0.15, 0) : { boxShadow: 'var(--shadow-glow)' }}
              >
                {you ? <UserRound size={15} /> : <Bot size={15} />}
              </span>
              <div className={`max-w-[80%] ${you ? 'items-end text-right' : ''} flex flex-col`}>
                <span className="mb-1 px-1 text-[11px] font-semibold text-[var(--color-muted)]">
                  {you ? youLabel : 'VoiceOps agent'}
                </span>
                <div
                  className={`rounded-2xl px-4 py-2.5 text-left leading-relaxed ${
                    you ? 'grad-bg rounded-tr-md text-white' : 'card rounded-tl-md'
                  }`}
                  style={entry.failed ? tone('bad', 0.1, 0.3) : undefined}
                >
                  {entry.text}
                </div>
                {(entry.intent || entry.escalated || entry.awaiting) && (
                  <div className="mt-1.5 flex flex-wrap gap-1.5 px-1">
                    {technical && entry.intent && <Badge value={entry.intent} t="accent2" dot={false} />}
                    {entry.awaiting && <Badge value="AWAITING" label="Waiting for your yes" t="warn" />}
                    {entry.escalated && <Badge value="ESCALATED" label="Passed to a person" />}
                  </div>
                )}
                <Citations tools={entry.tools ?? []} />
                {entry.tools && entry.tools.length > 0 && (
                  technical ? <ToolList tools={entry.tools} queued={entry.queued} timings={entry.timings} />
                    : <FriendlyTools tools={entry.tools} />
                )}
              </div>
            </motion.div>
          );
        })}
      </AnimatePresence>
      {thinking && (
        <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="flex items-center gap-2.5">
          <span className="grad-bg grid h-8 w-8 place-items-center rounded-full text-white"><Bot size={15} /></span>
          <div className="card flex gap-1 rounded-2xl rounded-tl-md px-4 py-3.5">
            {[0, 1, 2].map((i) => (
              <motion.span
                key={i}
                className="h-2 w-2 rounded-full bg-[var(--color-accent)]"
                animate={{ y: [0, -5, 0], opacity: [0.4, 1, 0.4] }}
                transition={{ duration: 0.9, repeat: Infinity, delay: i * 0.15 }}
              />
            ))}
          </div>
        </motion.div>
      )}
    </div>
  );
}

/** The exact policy text behind an answer, so nobody has to take the agent's word for it. */
function Citations({ tools }: { tools: ToolCall[] }) {
  const cited = tools.flatMap((t) => t.citations ?? []);
  if (!cited.length) return null;
  return (
    <div className="mt-1.5 w-full space-y-1.5">
      {cited.map((c, i) => (
        <figure key={i} className="rounded-xl border px-3 py-2 text-left" style={tone('info', 0.07, 0.22)}>
          <figcaption className="text-[11px] font-bold">
            {c.policy} · <Mono>{c.section}</Mono> {c.title}
          </figcaption>
          <blockquote className="mt-0.5 text-[12px] leading-relaxed text-[var(--color-ink)]">“{c.quote}”</blockquote>
        </figure>
      ))}
    </div>
  );
}

function FriendlyTools({ tools }: { tools: ToolCall[] }) {
  const done = tools.filter((t) => t.ok && TOOL_WORDS[t.name]);
  if (!done.length) return null;
  return (
    <div className="mt-1.5 flex flex-wrap gap-1.5 px-1">
      {[...new Set(done.map((t) => TOOL_WORDS[t.name]))].map((label) => (
        <span key={label} className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold" style={tone('ok', 0.1, 0)}>
          <CheckCircle2 size={11} /> {label}
        </span>
      ))}
    </div>
  );
}

function ToolList({ tools, queued, timings }: {
  tools: ToolCall[]; queued?: { job_id: string; tool: string }[];
  timings?: Record<string, number | null | undefined>;
}) {
  const times = Object.entries(timings ?? {}).filter(([, v]) => v);
  return (
    <div className="mt-2 w-full space-y-1">
      {tools.map((tool, i) => {
        const t = tool.ok ? 'ok' : tool.error_code === 'CONFIRMATION_REQUIRED' ? 'warn' : 'bad';
        return (
          <motion.div
            key={i}
            initial={{ opacity: 0, x: -8 }}
            animate={{ opacity: 1, x: 0 }}
            transition={{ delay: 0.08 * i }}
            className="flex items-center gap-2 rounded-xl border px-2.5 py-1.5 text-left"
            style={tone(t, 0.07, 0.22)}
          >
            <Wrench size={12} className="shrink-0" />
            <Mono className="truncate text-[var(--color-ink)]">{tool.name}({JSON.stringify(tool.arguments)})</Mono>
            <Mono className="ml-auto whitespace-nowrap">{tool.ok ? 'ok' : tool.error_code} · {tool.duration_ms}ms</Mono>
          </motion.div>
        );
      })}
      {queued?.map((job) => (
        <div key={job.job_id} className="flex items-center gap-2 rounded-xl border px-2.5 py-1.5" style={tone('info', 0.07, 0.22)}>
          <TimerReset size={12} /> <Mono>queued {job.tool} · job {job.job_id.slice(0, 8)}</Mono>
        </div>
      ))}
      {times.length > 0 && (
        <p className="tnum px-1 text-left text-[11px] text-[var(--color-muted)]">
          {times.map(([k, v]) => `${k.replace('_ms', '')} ${v}ms`).join(' · ')}
        </p>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- the orb

type LiveState = 'idle' | 'connecting' | 'listening' | 'you' | 'agent';

const ORB_TEXT: Record<LiveState, string> = {
  idle: 'Tap to start a call',
  connecting: 'Connecting…',
  listening: 'Your turn: just speak',
  you: 'Listening to you…',
  agent: 'Agent speaking. Talk to interrupt',
};

function Orb({ state, level, onClick, disabled }: {
  state: LiveState; level: number; onClick: () => void; disabled?: boolean;
}) {
  const on = state !== 'idle';
  return (
    <div className="relative grid place-items-center py-6">
      {on && [0, 1, 2].map((i) => (
        <motion.span
          key={i}
          className="absolute h-40 w-40 rounded-full border-2 border-[rgb(var(--accent-rgb)/0.4)]"
          initial={{ scale: 1, opacity: 0.6 }}
          animate={{ scale: 1.9, opacity: 0 }}
          transition={{ duration: 2.4, repeat: Infinity, delay: i * 0.8, ease: 'easeOut' }}
        />
      ))}
      <motion.button
        onClick={onClick}
        disabled={disabled}
        whileHover={disabled ? undefined : { scale: 1.05 }}
        whileTap={disabled ? undefined : { scale: 0.94 }}
        animate={{ scale: state === 'you' ? 1 + level * 0.25 : state === 'agent' ? [1, 1.06, 1] : 1 }}
        transition={state === 'agent' ? { duration: 1.2, repeat: Infinity } : { type: 'spring', stiffness: 300, damping: 20 }}
        className={`relative grid h-40 w-40 place-items-center rounded-full text-white disabled:opacity-50 ${
          state === 'you' ? '' : 'grad-bg grad-animate'
        }`}
        style={{
          boxShadow: on ? '0 0 80px -10px rgb(236 72 153 / 0.8)' : 'var(--shadow-glow)',
          ...(state === 'you' ? { background: 'linear-gradient(135deg, #f43f5e, #fb923c)' } : {}),
        }}
        aria-label={on ? 'Hang up' : 'Start call'}
      >
        <AnimatePresence mode="wait">
          <motion.span
            key={on ? 'on' : 'off'}
            initial={{ scale: 0.4, opacity: 0, rotate: -40 }}
            animate={{ scale: 1, opacity: 1, rotate: 0 }}
            exit={{ scale: 0.4, opacity: 0, rotate: 40 }}
          >
            {state === 'connecting' ? <Loader2 size={46} className="animate-spin" />
              : on ? <PhoneOff size={46} /> : <Mic size={46} />}
          </motion.span>
        </AnimatePresence>
      </motion.button>
      <div className="mt-6 flex h-8 items-end gap-1">
        {Array.from({ length: 24 }, (_, i) => (
          <motion.span
            key={i}
            className="w-1.5 rounded-full"
            style={{ background: 'var(--grad)' }}
            animate={{
              height: state === 'you' ? 6 + level * 26 * (0.4 + Math.abs(Math.sin(i * 1.7)))
                : state === 'agent' ? [6, 10 + (i % 5) * 4, 6]
                  : 6,
              opacity: on ? 1 : 0.3,
            }}
            transition={state === 'agent'
              ? { duration: 0.6 + (i % 4) * 0.1, repeat: Infinity, delay: i * 0.03 }
              : { duration: 0.08 }}
          />
        ))}
      </div>
      <AnimatePresence mode="wait">
        <motion.p
          key={state}
          initial={{ opacity: 0, y: 6 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -6 }}
          className="mt-3 font-semibold"
        >
          {ORB_TEXT[state]}
        </motion.p>
      </AnimatePresence>
    </div>
  );
}

// ---------------------------------------------------------------- the panel

type Mode = 'call' | 'phone' | 'chat';

const PHONE_OUTCOMES: Record<string, string> = {
  'no-answer': 'Nobody answered.',
  busy: 'The line was busy.',
  canceled: 'Call cancelled before it was answered.',
  failed: 'The call could not be connected.',
  no_audio: 'The call connected but its audio never reached the agent. Is `make tunnel` running?',
  dial_failed: 'The call could not be placed.',
};

const PROMPTS: Record<Role, string[]> = {
  USER: ['What bookings do I have?', 'Is my next flight on time?', "What's the status of my refund?"],
  SUPERVISOR: ['Is flight 6E597 delayed?', "What's the weather at DEL?", 'Look up booking UYO57P'],
  ADMIN: ['Is flight 6E597 delayed?', "What's the weather at BOM?", 'Look up booking UYO57P'],
};

export function SupportPanel({ role, historyHref, focusPnr = null, onClearFocus }: {
  role: Role;
  /** Where to read a finished call: the customer's history or the staff call view. */
  historyHref: (callId: string) => string;
  /**
   * Set when the customer came from a trip's "Talk to the agent". New
   * conversations then start about that booking: the agent already has it and
   * opens by asking whether that's what this is about.
   */
  focusPnr?: string | null;
  onClearFocus?: () => void;
}) {
  const technical = role !== 'USER';
  const [mode, setMode] = useState<Mode>('call');
  const [entries, setEntries] = useState<Entry[]>([]);
  const [callId, setCallId] = useState<string | undefined>();
  const [error, setError] = useState<string | null>(null);
  const [live, setLive] = useState<LiveState>('idle');
  const [level, setLevel] = useState(0);
  const [busy, setBusy] = useState(false);
  const [typed, setTyped] = useState('');
  const [phone, setPhone] = useState<PhoneStatus | null>(null);
  const [number, setNumber] = useState('');
  const [phoneCall, setPhoneCall] = useState<PhoneCall | null>(null);
  const call = useRef<RealtimeCall | null>(null);
  const audioCtx = useRef<AudioContext | null>(null);
  const meter = useRef(0);
  const bottom = useRef<HTMLDivElement>(null);
  const [preview, setPreview] = useState<FocusPreview | null>(null);
  const phoneBusy = phoneCall !== null && phoneCall.state !== 'ended';
  const locked = live !== 'idle' || phoneBusy || busy;

  useEffect(() => () => {
    call.current?.stop();
    void audioCtx.current?.close();
    cancelAnimationFrame(meter.current);
  }, []);

  // The booking this conversation is about, as the agent will put it. A PNR
  // that isn't the customer's comes back 404: then there's simply no focus.
  useEffect(() => {
    if (!focusPnr) { setPreview(null); return; }
    let live = true;
    api.focus(focusPnr).then((p) => { if (live) setPreview(p); })
      .catch(() => { if (live) { setPreview(null); onClearFocus?.(); } });
    return () => { live = false; };
  }, [focusPnr]); // eslint-disable-line react-hooks/exhaustive-deps

  // Scroll the conversation box only. scrollIntoView would also scroll the
  // page, so every reply made the whole screen jump.
  useEffect(() => {
    const box = bottom.current?.parentElement;
    if (box) box.scrollTo({ top: box.scrollHeight, behavior: 'smooth' });
  }, [entries, busy]);

  // ---------- browser call ----------

  const onEvent = useCallback((event: CallEvent) => {
    switch (event.kind) {
      case 'call': setCallId(event.callId); break;
      case 'greeting': setEntries((c) => [...c, { who: 'agent', text: event.text }]); break;
      case 'heard': setEntries((c) => [...c, { who: 'you', text: event.text }]); break;
      case 'turn':
        setEntries((c) => [...c, {
          who: 'agent', text: event.turn.reply, intent: event.turn.intent,
          escalated: event.turn.escalated, awaiting: event.turn.awaiting_confirmation,
          tools: event.turn.tool_calls, queued: event.turn.queued_jobs, timings: event.turn.timings,
        }]);
        break;
      case 'readback_unheard':
        setEntries((c) => [...c, {
          who: 'system',
          text: `You interrupted the read-back of ${event.bookings.join(', ')}, so it doesn't count as confirmed yet.`,
        }]);
        break;
      case 'you_speaking': setLive(event.speaking ? 'you' : 'listening'); break;
      case 'agent_speaking': setLive(event.speaking ? 'agent' : 'listening'); break;
      case 'ended':
        call.current = null;
        setLive('idle');
        cancelAnimationFrame(meter.current);
        setLevel(0);
        break;
    }
  }, []);

  function startMeter(source: MediaStream) {
    const context = audioCtx.current ?? new AudioContext();
    audioCtx.current = context;
    const analyser = context.createAnalyser();
    analyser.fftSize = 512;
    context.createMediaStreamSource(source).connect(analyser);
    const samples = new Uint8Array(analyser.frequencyBinCount);
    const tick = () => {
      analyser.getByteTimeDomainData(samples);
      let peak = 0;
      for (const sample of samples) peak = Math.max(peak, Math.abs(sample - 128));
      setLevel(Math.min(peak / 60, 1));
      meter.current = requestAnimationFrame(tick);
    };
    tick();
  }

  async function toggleCall() {
    if (live !== 'idle') { call.current?.stop(); return; }
    setError(null);
    setEntries([]);
    setCallId(undefined);
    setLive('connecting');
    const next = new RealtimeCall(onEvent, preview?.pnr ?? null);
    call.current = next;
    try {
      await next.start();
      setLive('listening');
      if (next.microphone) startMeter(next.microphone);
    } catch (caught) {
      next.stop();
      setError(`Could not start the call: ${(caught as Error).message}`);
    }
  }

  // ---------- call my phone ----------

  // Asked up front, not when the tab opens: the tab itself says "Soon" when
  // this deployment has no phone line yet.
  useEffect(() => {
    api.phoneStatus().then(setPhone).catch((caught) => setPhone({ enabled: false, reason: (caught as Error).message }));
  }, []);

  useEffect(() => {
    if (mode !== 'phone') return;
    setNumber((n) => n || localStorage.getItem('voiceops.phone') || '');
  }, [mode]);

  useEffect(() => {
    if (!phoneCall || phoneCall.state === 'ended') return;
    const id = phoneCall.call_id;
    const timer = setInterval(async () => {
      try {
        // Nothing streams to the browser on a phone call (the audio is on the
        // phone), so the transcript is read back from the saved turns.
        const [state, turns] = await Promise.all([
          api.phoneCall(id),
          technical ? api.call(id).then((d) => d.conversation ?? []) : api.myCall(id).then((d) => d.conversation),
        ]);
        const next = turnsToEntries(turns);
        if (state.state === 'ended' && state.outcome && PHONE_OUTCOMES[state.outcome]) {
          next.push({ who: 'system', text: PHONE_OUTCOMES[state.outcome] });
        }
        setEntries(next);
        setPhoneCall(state);
      } catch (caught) {
        // The call row appears a moment after dialling; a 404 then is normal.
        if ((caught as { status?: number }).status !== 404) {
          setError(`Lost track of the phone call: ${(caught as Error).message}`);
          setPhoneCall(null);
        }
      }
    }, 1500);
    return () => clearInterval(timer);
  }, [phoneCall?.call_id, phoneCall?.state, technical]); // eslint-disable-line react-hooks/exhaustive-deps

  async function dial() {
    setError(null);
    setEntries([]);
    const to = number.trim();
    localStorage.setItem('voiceops.phone', to);
    try {
      const placed = await api.phoneDial(to, preview?.pnr ?? null);
      setPhoneCall(placed);
      setCallId(placed.call_id);
    } catch (caught) {
      setError(`Could not ring that number: ${(caught as Error).message}`);
    }
  }

  async function hangUpPhone() {
    if (!phoneCall) return;
    try { setPhoneCall(await api.phoneHangUp(phoneCall.call_id)); } catch (caught) {
      setError(`Could not hang up: ${(caught as Error).message}`);
    }
  }

  // ---------- typed chat ----------

  async function send(text: string) {
    if (!text.trim() || busy) return;
    setBusy(true);
    setError(null);
    // The first message of a chat about a booking: the agent's question (shown
    // already) becomes part of the conversation, as the server records it.
    const opening = !callId && preview && entries.length === 0
      ? [{ who: 'agent' as const, text: preview.opener }] : [];
    setEntries((c) => [...opening, ...c, { who: 'you', text }]);
    try {
      const turn: TurnResponse = await api.voiceTurn(text, callId, preview?.pnr);
      setCallId(turn.call_id);
      setEntries((c) => [...c, {
        who: 'agent', text: turn.reply, intent: turn.intent, escalated: turn.escalated,
        awaiting: turn.awaiting_confirmation, tools: turn.tool_calls, queued: turn.queued_jobs,
        timings: turn.timings,
      }]);
    } catch (caught) {
      setEntries((c) => [...c, { who: 'agent', text: (caught as Error).message, failed: true }]);
    } finally {
      setBusy(false);
    }
  }

  function newChat() {
    setEntries([]);
    setCallId(undefined);
    setError(null);
  }

  // In chat, the agent's question about the booking is on screen before the
  // customer types anything, with one-tap answers.
  const asking = mode === 'chat' && Boolean(preview) && !callId && entries.length === 0;
  const display: Entry[] = asking && preview ? [{ who: 'agent', text: preview.opener }] : entries;

  const modes = [
    { value: 'call' as const, label: 'Voice call', icon: Headphones },
    // "Phone" + a Soon badge is as wide as "Call my phone" alone, so the three
    // tabs stay on one row.
    phone?.coming_soon
      ? { value: 'phone' as const, label: 'Phone', icon: PhoneIcon, badge: 'Soon' }
      : { value: 'phone' as const, label: 'Call my phone', icon: PhoneIcon },
    { value: 'chat' as const, label: 'Chat', icon: Keyboard },
  ];

  return (
    <div>
    <AnimatePresence>
      {preview && (
        <motion.div
          initial={{ opacity: 0, y: -10, height: 0 }}
          animate={{ opacity: 1, y: 0, height: 'auto' }}
          exit={{ opacity: 0, y: -10, height: 0 }}
          className="overflow-hidden"
        >
          <div className="grad-border mb-5 flex flex-wrap items-center gap-4 rounded-3xl p-4 sm:p-5">
            <motion.span
              animate={{ rotate: [0, -8, 0], y: [0, -3, 0] }}
              transition={{ duration: 3, repeat: Infinity }}
              className="grad-bg grid h-12 w-12 shrink-0 place-items-center rounded-2xl text-white"
              style={{ boxShadow: 'var(--shadow-glow)' }}
            >
              <Plane size={22} className="-rotate-45" />
            </motion.span>
            {/* A floor on the text's width, so on a phone the button wraps below
                instead of squeezing the text into a one-word column. */}
            <div className="min-w-[13rem] flex-1">
              <p className="text-[11px] font-bold tracking-[0.16em] text-[var(--color-accent)] uppercase">
                About this flight · <span className="font-[family-name:var(--font-mono)]">{preview.pnr}</span>
              </p>
              <p className="mt-0.5 text-[15px] font-bold">
                {preview.airline} {preview.flight_number} · {preview.origin_city} → {preview.destination_city}
              </p>
              <p className="text-[12px] text-[var(--color-muted)]">
                {preview.departs} · the agent already has this booking and will check it's the one you mean.
              </p>
            </div>
            <Button size="sm" variant="secondary" icon={X} disabled={locked}
              onClick={() => { newChat(); onClearFocus?.(); }}>
              Not about this flight
            </Button>
          </div>
        </motion.div>
      )}
    </AnimatePresence>
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,420px)_minmax(0,1fr)]">
      <Card className="relative overflow-hidden p-6">
        <div className="absolute inset-x-0 top-0 h-48" style={{ background: 'linear-gradient(180deg, rgb(var(--accent-rgb) / 0.14), transparent)' }} />
        <div className="relative">
          <div className="pointer-events-auto mb-2 flex justify-center">
            <div className={locked ? 'pointer-events-none opacity-60' : ''}>
              <Tabs id="support-mode" tabs={modes} value={mode} onChange={(m) => { setMode(m); newChat(); }} />
            </div>
          </div>

          <AnimatePresence mode="wait">
            <motion.div
              key={mode}
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -10 }}
              transition={{ duration: 0.2 }}
            >
              {mode === 'call' && (
                <>
                  <Orb state={live} level={level} onClick={() => void toggleCall()} disabled={live === 'connecting'} />
                  <p className="text-center text-[13px] text-[var(--color-muted)]">
                    Talk naturally. The agent answers when you pause and stops if you talk over it.
                    Headphones help.
                  </p>
                </>
              )}

              {mode === 'phone' && (
                <div className="py-6">
                  <motion.div
                    className="mx-auto mb-5 grid h-24 w-24 place-items-center rounded-full grad-bg text-white"
                    animate={phoneCall?.state === 'ringing' ? { rotate: [0, -14, 14, -14, 14, 0] } : {}}
                    transition={{ duration: 0.8, repeat: Infinity, repeatDelay: 0.6 }}
                    style={{ boxShadow: 'var(--shadow-glow)' }}
                  >
                    <Phone size={38} />
                  </motion.div>
                  {phone?.coming_soon ? (
                    <div className="mx-auto max-w-sm text-center">
                      <p className="text-[15px] font-bold">Calling your phone is coming soon</p>
                      <p className="mt-1.5 text-[13px] text-[var(--color-muted)]">
                        The agent will ring your mobile and talk to you there. Until then, try a{' '}
                        <button className="font-semibold text-[var(--color-accent)] hover:underline" onClick={() => { setMode('call'); newChat(); }}>
                          voice call
                        </button>{' '}in your browser, or{' '}
                        <button className="font-semibold text-[var(--color-accent)] hover:underline" onClick={() => { setMode('chat'); newChat(); }}>
                          chat
                        </button>.
                      </p>
                    </div>
                  ) : phone && !phone.enabled ? (
                    <p className="rounded-2xl border px-4 py-3 text-center text-[13px]" style={tone('warn', 0.08, 0.25)}>
                      <span className="text-[var(--color-ink)]">Phone calls are off right now. {phone.reason}</span>
                    </p>
                  ) : (
                    <div className="space-y-3">
                      <Input
                        icon={Phone}
                        value={number}
                        onChange={(e) => setNumber(e.target.value)}
                        disabled={phoneBusy}
                        placeholder="+91 98765 43210"
                        inputMode="tel"
                        className="font-[family-name:var(--font-mono)]"
                      />
                      <Button
                        className="w-full"
                        size="lg"
                        variant={phoneBusy ? 'danger' : 'primary'}
                        icon={phoneBusy ? PhoneOff : PhoneIcon}
                        disabled={!phone || (!phoneBusy && !number.trim())}
                        onClick={() => void (phoneBusy ? hangUpPhone() : dial())}
                      >
                        {!phoneBusy ? 'Call my phone' : phoneCall?.state === 'in_call' ? 'Hang up' : 'Cancel'}
                      </Button>
                      <p className="text-center text-[12px] text-[var(--color-muted)]">
                        {phoneCall?.state === 'dialling' ? 'Placing the call…'
                          : phoneCall?.state === 'ringing' ? 'Ringing: pick up your phone'
                            : phoneCall?.state === 'in_call' ? 'On the phone with the agent. The transcript follows here.'
                              : `We ring you and the agent picks up. Allowed numbers: ${phone?.numbers?.join(', ') || '—'}.`}
                      </p>
                    </div>
                  )}
                </div>
              )}

              {mode === 'chat' && (
                <div className="py-6 text-center">
                  <motion.div
                    className="mx-auto mb-4 grid h-24 w-24 place-items-center rounded-full grad-bg text-white"
                    animate={{ y: [0, -6, 0] }}
                    transition={{ duration: 3, repeat: Infinity, ease: 'easeInOut' }}
                    style={{ boxShadow: 'var(--shadow-glow)' }}
                  >
                    <MessageSquareText size={38} />
                  </motion.div>
                  <p className="font-bold">Rather type?</p>
                  <p className="mt-1 text-[13px] text-[var(--color-muted)]">
                    Same agent, same rules: it reads back any change and waits for your yes.
                  </p>
                  {entries.length > 0 && (
                    <Button variant="secondary" size="sm" className="mt-4" icon={Sparkles} onClick={newChat} disabled={busy}>
                      New conversation
                    </Button>
                  )}
                </div>
              )}
            </motion.div>
          </AnimatePresence>
        </div>
      </Card>

      <Card delay={0.08} className="flex min-h-[520px] flex-col p-0">
        <div className="flex items-center justify-between gap-3 border-b border-[var(--color-line)] px-5 py-3.5">
          <div className="flex items-center gap-2">
            <Bot size={17} className="text-[var(--color-accent)]" />
            <p className="font-bold">Conversation</p>
          </div>
          {callId && (
            <Link href={historyHref(callId)} className="text-[12px] font-semibold text-[var(--color-accent)] hover:underline">
              Open in history →
            </Link>
          )}
        </div>
        <div className="flex-1 overflow-y-auto px-5 py-5" style={{ maxHeight: 560 }}>
          {error && <ErrorNote message={error} />}
          {display.length === 0 && !busy ? (
            <div className="grid h-full place-items-center py-10 text-center">
              <div>
                <p className="text-[var(--color-muted)]">
                  {mode === 'chat' ? 'Start with one of these, or type below.' : 'The conversation will appear here as you talk.'}
                </p>
                {mode === 'chat' && (
                  <div className="mt-4 flex flex-wrap justify-center gap-2">
                    {PROMPTS[role].map((prompt, i) => (
                      <motion.button
                        key={prompt}
                        initial={{ opacity: 0, y: 8 }}
                        animate={{ opacity: 1, y: 0 }}
                        transition={{ delay: 0.1 + i * 0.08 }}
                        whileHover={{ y: -2, scale: 1.03 }}
                        whileTap={{ scale: 0.96 }}
                        onClick={() => void send(prompt)}
                        className="rounded-full border px-3.5 py-1.5 text-[13px] font-semibold"
                        style={tone('accent', 0.08, 0.28)}
                      >
                        {prompt}
                      </motion.button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ) : (
            <>
              <Transcript entries={display} technical={technical} thinking={busy} />
              {asking && (
                <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.3 }}
                  className="mt-4 flex flex-wrap gap-2 pl-10">
                  <Button size="sm" icon={Check} onClick={() => void send('Yes, it is about this flight.')}>Yes, this flight</Button>
                  <Button size="sm" variant="secondary" onClick={() => void send("No, it's about something else.")}>No, something else</Button>
                </motion.div>
              )}
            </>
          )}
          <div ref={bottom} />
        </div>
        {mode === 'chat' && (
          <form
            onSubmit={(e) => { e.preventDefault(); const text = typed.trim(); setTyped(''); void send(text); }}
            className="flex gap-2 border-t border-[var(--color-line)] p-3"
          >
            <Input value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="Ask about a flight, booking or refund…" className="flex-1" />
            <Button type="submit" icon={SendHorizontal} disabled={busy || !typed.trim()} loading={busy}>Send</Button>
          </form>
        )}
      </Card>
    </div>
    </div>
  );
}

