'use client';

import { motion, useScroll, useTransform } from 'motion/react';
import {
  ArrowRight, BadgeIndianRupee, Bot, CalendarClock, CheckCircle2, CloudSun, FileClock, Headphones, Lock,
  MessageSquareText, Mic, Phone, Plane, ShieldCheck, Sparkles, UserRound, Users, Waypoints,
} from 'lucide-react';
import Link from 'next/link';
import { useRef } from 'react';
import { RouteLine } from '@/components/flight';
import { Logo } from '@/components/shell';
import { Badge, Button, CountUp, ThemeToggle, tone } from '@/components/ui';

/** Lucide's plane, as raw SVG so <animateMotion> can fly it along a path. */
const PLANE = 'M17.8 19.2 16 11l3.5-3.5C21 6 21.5 4 21 3c-1-.5-3 0-4.5 1.5L13 8 4.8 6.2c-.5-.1-.9.1-1.1.5l-.3.5c-.2.5-.1 1 .3 1.3L9 12l-2 3H4l-1 1 3 2 2 3 1-1v-3l3-2 3.5 5.3c.3.4.8.5 1.3.3l.5-.2c.4-.3.6-.7.5-1.2z';
const ARC = 'M 40 330 C 180 120, 420 60, 660 210';

const FEATURES = [
  { icon: Mic, title: 'Talks like a person', text: 'Real-time voice with barge-in: interrupt it mid-sentence and it stops to listen.' },
  { icon: Phone, title: 'Rings your phone', text: 'Prefer a normal call? The agent dials you and the transcript lands in your portal.' },
  { icon: Lock, title: 'Only your bookings', text: 'Every lookup is scoped to the signed-in traveller, down to the database query.' },
  { icon: CheckCircle2, title: 'Reads it back first', text: 'Cancellations and changes need a spoken yes, bound to a signed, expiring token.' },
  { icon: Headphones, title: 'A human when needed', text: 'Escalations become tickets in a supervisor queue, with the full conversation attached.' },
  { icon: FileClock, title: 'Everything on record', text: 'An audit trail and distributed traces for every refund, cancellation and sign-in.' },
];

const STEPS = [
  { icon: MessageSquareText, title: 'Ask', text: '“Is my Delhi flight on time? If not, move me to the evening one.”' },
  { icon: Bot, title: 'The agent acts', text: 'It checks live flight data, finds options and reads the change back to you.' },
  { icon: BadgeIndianRupee, title: 'Done, or handed over', text: 'Confirmed on your yes; refunds go to an admin; anything else goes to a person.' },
];

const PORTALS = [
  { icon: UserRound, who: 'Travellers', title: 'My Trips', points: ['Boarding passes and live status', 'Refund tracker', 'Voice, phone or chat support', 'Profile and travel preferences'], t: 'accent' as const },
  { icon: Users, who: 'Supervisors', title: 'Support Desk', points: ['Escalation queue with claim and resolve', 'Full transcripts with tool calls', 'Customer lookup by name, phone or PNR', 'Call log'], t: 'info' as const },
  { icon: ShieldCheck, who: 'Admins', title: 'Control Tower', points: ['Approve or reject every refund', 'Cancel any booking', 'Audit log and traces', 'Users, roles and the job queue'], t: 'accent2' as const },
];

function Hero() {
  const ref = useRef<HTMLDivElement>(null);
  const { scrollYProgress } = useScroll({ target: ref, offset: ['start start', 'end start'] });
  const lift = useTransform(scrollYProgress, [0, 1], [0, -120]);
  const fade = useTransform(scrollYProgress, [0, 0.8], [1, 0]);

  return (
    <section ref={ref} className="relative overflow-hidden pt-10 pb-24 sm:pt-16">
      <div className="mx-auto grid grid-cols-1 max-w-7xl items-center gap-12 px-6 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
        <motion.div style={{ y: lift, opacity: fade }}>
          <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}
            className="glass inline-flex items-center gap-2 rounded-full px-3 py-1.5 text-[13px] font-semibold">
            <span className="grad-bg grid h-5 w-5 place-items-center rounded-full text-white"><Sparkles size={11} /></span>
            AI voice support for airlines
          </motion.div>
          <motion.h1 initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.08 }}
            className="mt-5 text-5xl leading-[1.05] font-extrabold tracking-tight sm:text-6xl">
            Your flight questions,<br /><span className="grad-text grad-animate">answered in seconds.</span>
          </motion.h1>
          <motion.p initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.16 }}
            className="mt-5 max-w-xl text-lg text-[var(--color-muted)]">
            VoiceOps is a support agent you can talk to. It checks flights, cancels and rebooks, tracks refunds,
            and hands you to a person when it should. No hold music.
          </motion.p>
          <motion.div initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.24 }} className="mt-8 flex flex-wrap gap-3">
            <Button href="/login" size="lg" iconRight={ArrowRight}>Try the demo</Button>
            <Button href="#portals" size="lg" variant="secondary">See the portals</Button>
          </motion.div>
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: 0.4 }}
            className="mt-8 flex flex-wrap gap-5 text-[13px] font-semibold text-[var(--color-muted)]">
            {['12 demo travellers', 'Live AirLabs flight data', 'Light & dark'].map((t) => (
              <span key={t} className="flex items-center gap-1.5"><CheckCircle2 size={15} className="text-[var(--color-ok)]" /> {t}</span>
            ))}
          </motion.div>
        </motion.div>

        {/* The scene: a flight arc with a plane on it, and the product floating over it */}
        <motion.div initial={{ opacity: 0, scale: 0.94 }} animate={{ opacity: 1, scale: 1 }} transition={{ duration: 0.7, delay: 0.1 }}
          className="relative h-[460px] overflow-hidden">
          <div className="grad-soft absolute inset-6 rounded-[40px]" />
          {[0, 1, 2].map((i) => (
            <CloudSun key={i} size={44 + i * 18} className="cloud absolute text-[rgb(var(--accent-rgb)/0.25)]"
              style={{ top: `${10 + i * 28}%`, animationDuration: `${26 + i * 9}s`, animationDelay: `${-i * 8}s` }} />
          ))}
          <svg viewBox="0 0 700 400" className="absolute inset-0 h-full w-full" aria-hidden>
            <defs>
              <linearGradient id="arc" x1="0" x2="1">
                <stop offset="0" stopColor="#ec4899" /><stop offset="0.5" stopColor="#f43f5e" /><stop offset="1" stopColor="#fb923c" />
              </linearGradient>
            </defs>
            <path d={ARC} stroke="url(#arc)" strokeWidth="3" fill="none" className="draw" strokeLinecap="round" />
            <circle cx="40" cy="330" r="8" fill="#ec4899" /><circle cx="40" cy="330" r="16" fill="#ec4899" opacity="0.2" className="halo" />
            <circle cx="660" cy="210" r="8" fill="#fb923c" />
            <text x="22" y="368" className="fill-[var(--color-ink)] text-[22px] font-extrabold">DEL</text>
            <text x="640" y="250" className="fill-[var(--color-ink)] text-[22px] font-extrabold">BOM</text>
            <g>
              <animateMotion dur="7s" repeatCount="indefinite" rotate="auto" path={ARC} />
              <g transform="translate(-18 -18) scale(1.5) rotate(45 12 12)">
                <path d={PLANE} fill="#db2777" stroke="white" strokeWidth="1" strokeLinejoin="round" />
              </g>
            </g>
          </svg>

          <motion.div className="card absolute top-4 right-2 w-64 rounded-3xl p-4"
            animate={{ y: [0, -10, 0] }} transition={{ duration: 6, repeat: Infinity, ease: 'easeInOut' }}>
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-bold tracking-widest text-[var(--color-muted)] uppercase">6E 2134</span>
              <Badge value="ON_TIME" />
            </div>
            <div className="mt-3"><RouteLine from="DEL" to="BOM" size="sm" /></div>
            <div className="mt-3 flex justify-between text-[12px]"><span>Gate <b>32B</b></span><span>Seat <b>14A</b></span><span>08:40</span></div>
          </motion.div>

          <motion.div className="absolute bottom-6 left-[34%] max-w-[260px] space-y-2"
            animate={{ y: [0, 8, 0] }} transition={{ duration: 7, repeat: Infinity, ease: 'easeInOut', delay: 1 }}>
            <div className="grad-bg ml-auto w-fit rounded-2xl rounded-br-md px-4 py-2 text-[13px] text-white shadow-lg">Can I move to the evening flight?</div>
            <div className="card flex gap-2 rounded-2xl rounded-bl-md px-4 py-2.5 text-[13px]">
              <Bot size={16} className="mt-0.5 shrink-0 text-[var(--color-accent)]" />
              <span>There&apos;s a 19:15 with seats. That&apos;s booking <b>UYO57P</b> to 19:15 tomorrow. Shall I go ahead?</span>
            </div>
          </motion.div>

          <motion.div className="glass absolute top-10 left-8 flex items-center gap-3 rounded-2xl px-4 py-3"
            animate={{ scale: [1, 1.04, 1] }} transition={{ duration: 2.4, repeat: Infinity }}>
            <span className="grad-bg relative grid h-10 w-10 place-items-center rounded-full text-white">
              <Mic size={18} /><span className="halo absolute inset-0 rounded-full" />
            </span>
            <span className="flex h-6 items-end gap-0.5">
              {Array.from({ length: 10 }, (_, i) => (
                <motion.span key={i} className="w-1 rounded-full bg-[var(--color-accent)]"
                  animate={{ height: [4, 8 + (i % 4) * 5, 4] }} transition={{ duration: 0.7 + (i % 3) * 0.15, repeat: Infinity, delay: i * 0.05 }} />
              ))}
            </span>
          </motion.div>
        </motion.div>
      </div>
    </section>
  );
}

function Reveal({ children, delay = 0, className = '' }: { children: React.ReactNode; delay?: number; className?: string }) {
  return (
    <motion.div initial={{ opacity: 0, y: 28 }} whileInView={{ opacity: 1, y: 0 }} viewport={{ once: true, margin: '-60px' }}
      transition={{ duration: 0.6, delay, ease: [0.2, 0.8, 0.2, 1] }} className={className}>
      {children}
    </motion.div>
  );
}

export default function Landing() {
  return (
    <div className="overflow-x-hidden">
      <header className="sticky top-3 z-30 mx-auto max-w-7xl px-4">
        <nav className="glass flex items-center gap-4 rounded-2xl px-4 py-2.5">
          <Link href="/"><Logo /></Link>
          <div className="ml-6 hidden gap-1 text-[14px] font-semibold text-[var(--color-muted)] md:flex">
            {[['Features', '#features'], ['How it works', '#how'], ['Portals', '#portals']].map(([label, href]) => (
              <a key={href} href={href} className="rounded-xl px-3 py-1.5 transition-colors hover:bg-[var(--color-raised)] hover:text-[var(--color-ink)]">{label}</a>
            ))}
          </div>
          <div className="ml-auto flex items-center gap-2">
            <ThemeToggle />
            <Button href="/login" variant="ghost" size="sm">Sign in</Button>
            <Button href="/login" size="sm" iconRight={ArrowRight}>Try demo</Button>
          </div>
        </nav>
      </header>

      <Hero />

      {/* Numbers */}
      <section className="mx-auto max-w-6xl px-6">
        <Reveal>
          <div className="glass grid grid-cols-2 gap-6 rounded-3xl px-8 py-8 text-center md:grid-cols-4">
            {[
              { value: 9, suffix: '', label: 'tools the agent can use' },
              { value: 3, suffix: '', label: 'portals, one per role' },
              { value: 60, suffix: 's', label: 'life of a confirmation token' },
              { value: 24, suffix: '×7', label: 'answers, any hour' },
            ].map((s) => (
              <div key={s.label}>
                <p className="grad-text text-4xl font-extrabold"><CountUp value={s.value} suffix={s.suffix} /></p>
                <p className="mt-1 text-[13px] font-semibold text-[var(--color-muted)]">{s.label}</p>
              </div>
            ))}
          </div>
        </Reveal>
      </section>

      {/* Features */}
      <section id="features" className="mx-auto max-w-7xl scroll-mt-24 px-6 py-24">
        <Reveal className="mx-auto mb-14 max-w-2xl text-center">
          <p className="text-[12px] font-bold tracking-[0.2em] text-[var(--color-accent)] uppercase">Why it works</p>
          <h2 className="mt-2 text-4xl font-extrabold tracking-tight">Support that is fast <span className="grad-text">and</span> careful</h2>
        </Reveal>
        <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
          {FEATURES.map((f, i) => (
            <Reveal key={f.title} delay={i * 0.06}>
              <motion.div whileHover={{ y: -6 }} className="card group h-full rounded-3xl p-6">
                <motion.span whileHover={{ rotate: -10, scale: 1.1 }} className="grad-bg grid h-12 w-12 place-items-center rounded-2xl text-white" style={{ boxShadow: 'var(--shadow-glow)' }}>
                  <f.icon size={22} />
                </motion.span>
                <h3 className="mt-5 text-lg font-bold">{f.title}</h3>
                <p className="mt-1.5 text-[var(--color-muted)]">{f.text}</p>
              </motion.div>
            </Reveal>
          ))}
        </div>
      </section>

      {/* How it works */}
      <section id="how" className="grad-soft scroll-mt-24 py-24">
        <div className="mx-auto max-w-6xl px-6">
          <Reveal className="mb-14 text-center">
            <p className="text-[12px] font-bold tracking-[0.2em] text-[var(--color-accent)] uppercase">How it works</p>
            <h2 className="mt-2 text-4xl font-extrabold tracking-tight">From question to done</h2>
          </Reveal>
          <div className="relative grid grid-cols-1 gap-8 md:grid-cols-3">
            <svg className="absolute top-10 right-[16%] left-[16%] hidden h-2 md:block" preserveAspectRatio="none" viewBox="0 0 100 2" aria-hidden>
              <line x1="0" y1="1" x2="100" y2="1" stroke="rgb(var(--accent-rgb) / 0.5)" strokeWidth="0.6" className="draw" />
            </svg>
            {STEPS.map((s, i) => (
              <Reveal key={s.title} delay={i * 0.12} className="relative text-center">
                <motion.div whileHover={{ scale: 1.08 }} className="card relative mx-auto grid h-20 w-20 place-items-center rounded-full">
                  <s.icon size={30} className="text-[var(--color-accent)]" />
                  <span className="grad-bg absolute -top-1 -right-1 grid h-7 w-7 place-items-center rounded-full text-[13px] font-bold text-white">{i + 1}</span>
                </motion.div>
                <h3 className="mt-5 text-lg font-bold">{s.title}</h3>
                <p className="mx-auto mt-1.5 max-w-xs text-[var(--color-muted)]">{s.text}</p>
              </Reveal>
            ))}
          </div>
        </div>
      </section>

      {/* Portals */}
      <section id="portals" className="mx-auto max-w-7xl scroll-mt-24 px-6 py-24">
        <Reveal className="mx-auto mb-14 max-w-2xl text-center">
          <p className="text-[12px] font-bold tracking-[0.2em] text-[var(--color-accent)] uppercase">Three portals</p>
          <h2 className="mt-2 text-4xl font-extrabold tracking-tight">Everyone sees exactly their part</h2>
          <p className="mt-3 text-[var(--color-muted)]">Travellers see their own trips. Supervisors work the queue. Admins approve money and read the logs.</p>
        </Reveal>
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
          {PORTALS.map((p, i) => (
            <Reveal key={p.who} delay={i * 0.1}>
              <motion.div whileHover={{ y: -8 }} className={`card relative h-full overflow-hidden rounded-3xl p-7 ${i === 0 ? 'grad-border' : ''}`}>
                <div className="absolute -top-16 -right-16 h-44 w-44 rounded-full blur-3xl" style={{ background: `rgb(var(--${p.t}-rgb) / 0.25)` }} />
                <span className="relative grid h-12 w-12 place-items-center rounded-2xl" style={tone(p.t, 0.14, 0)}><p.icon size={22} /></span>
                <p className="relative mt-5 text-[12px] font-bold tracking-[0.18em] text-[var(--color-muted)] uppercase">{p.who}</p>
                <h3 className="relative text-2xl font-extrabold">{p.title}</h3>
                <ul className="relative mt-5 space-y-2.5">
                  {p.points.map((pt) => (
                    <li key={pt} className="flex items-start gap-2.5"><CheckCircle2 size={17} className="mt-0.5 shrink-0" style={{ color: `var(--color-${p.t})` }} />{pt}</li>
                  ))}
                </ul>
                <Button href="/login" variant={i === 0 ? 'primary' : 'secondary'} className="relative mt-7" iconRight={ArrowRight}>Try as {p.who.toLowerCase().replace(/s$/, '')}</Button>
              </motion.div>
            </Reveal>
          ))}
        </div>
      </section>

      {/* CTA */}
      <section className="mx-auto max-w-6xl px-6 pb-24">
        <Reveal>
          <div className="grad-bg grad-animate relative overflow-hidden rounded-[36px] px-8 py-14 text-center text-white">
            <motion.div className="absolute top-6 left-8 opacity-30" animate={{ x: [0, 600], y: [0, -40] }} transition={{ duration: 12, repeat: Infinity, ease: 'linear' }}>
              <Plane size={40} />
            </motion.div>
            <h2 className="text-4xl font-extrabold tracking-tight">Ready for take-off?</h2>
            <p className="mx-auto mt-3 max-w-xl text-lg opacity-90">Sign in as any of twelve travellers, a supervisor or the admin. No sign-up, one click.</p>
            <div className="mt-8 flex justify-center gap-3">
              <Button href="/login" size="lg" variant="secondary" iconRight={ArrowRight}>Open the demo</Button>
            </div>
          </div>
        </Reveal>
      </section>

      <footer className="border-t border-[var(--color-line)]">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-8 text-[13px] text-[var(--color-muted)]">
          <Logo />
          <span className="flex items-center gap-4">
            <span className="flex items-center gap-1.5"><CalendarClock size={14} /> Live flight data from AirLabs</span>
            <span className="flex items-center gap-1.5"><Waypoints size={14} /> Traced end to end</span>
          </span>
          <span>© {new Date().getFullYear()} VoiceOps · a demo project</span>
        </div>
      </footer>
    </div>
  );
}
