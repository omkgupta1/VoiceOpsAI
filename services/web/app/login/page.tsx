'use client';

import { AnimatePresence, motion } from 'motion/react';
import { ArrowRight, Briefcase, Cloud, Headphones, KeyRound, Mail, Plane, ShieldCheck, Sparkles, UserRound } from 'lucide-react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import { Logo } from '@/components/shell';
import { Avatar, Button, Field, Input, Tabs, ThemeToggle, tone } from '@/components/ui';
import { ApiError, HOME, api, tokens } from '@/lib/api';

/** Lucide's plane, raw, so <animateMotion> can fly it along the route. */
const PLANE = 'M17.8 19.2 16 11l3.5-3.5C21 6 21.5 4 21 3c-1-.5-3 0-4.5 1.5L13 8 4.8 6.2c-.5-.1-.9.1-1.1.5l-.3.5c-.2.5-.1 1 .3 1.3L9 12l-2 3H4l-1 1 3 2 2 3 1-1v-3l3-2 3.5 5.3c.3.4.8.5 1.3.3l.5-.2c.4-.3.6-.7.5-1.2z';
const ROUTE = 'M -40 380 C 120 250, 240 340, 330 200 S 520 40, 660 20';

/** The seeded demo logins (scripts/demo_accounts.py). All share one password. */
const PASSWORD = 'voiceops123';

const TRAVELLERS: { email: string; name: string; flyer: string }[] = [
  { email: 'imran.khan@example.com', name: 'Imran Khan', flyer: 'Frequent flyer' },
  { email: 'aditya.bose@example.com', name: 'Aditya Bose', flyer: 'Frequent flyer' },
  { email: 'priya.nair@example.com', name: 'Priya Nair', flyer: 'Frequent flyer' },
  { email: 'karthik.menon@example.com', name: 'Karthik Menon', flyer: 'Regular' },
  { email: 'meera.joshi@example.com', name: 'Meera Joshi', flyer: 'Regular' },
  { email: 'rahul.verma@example.com', name: 'Rahul Verma', flyer: 'Regular' },
  { email: 'sneha.iyer@example.com', name: 'Sneha Iyer', flyer: 'Regular' },
  { email: 'nisha.gupta@example.com', name: 'Nisha Gupta', flyer: 'Occasional' },
  { email: 'kavya.reddy@example.com', name: 'Kavya Reddy', flyer: 'Occasional' },
  { email: 'ananya.sharma@example.com', name: 'Ananya Sharma', flyer: 'Occasional' },
  { email: 'vikram.singh@example.com', name: 'Vikram Singh', flyer: 'New' },
  { email: 'arjun.mehta@example.com', name: 'Arjun Mehta', flyer: 'New' },
];

const STAFF: { email: string; name: string; role: string; icon: typeof ShieldCheck }[] = [
  { email: 'admin@voiceops.ai', name: 'Om Gupta', role: 'Admin · everything, refunds, logs', icon: ShieldCheck },
  { email: 'supervisor@voiceops.ai', name: 'Divya Rao', role: 'Supervisor · escalation queue', icon: Headphones },
  { email: 'agent1@voiceops.ai', name: 'Rohan Das', role: 'Supervisor', icon: Headphones },
  { email: 'agent2@voiceops.ai', name: 'Fatima Sheikh', role: 'Supervisor', icon: Headphones },
];

export default function LoginPage() {
  const router = useRouter();
  const [who, setWho] = useState<'travellers' | 'staff'>('travellers');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  // Already signed in: straight to your portal.
  useEffect(() => {
    const user = tokens.getUser();
    if (user && tokens.get() && user.role in HOME) router.replace(HOME[user.role]);
  }, [router]);

  async function signIn(address: string, secret: string) {
    setBusy(address);
    setError(null);
    try {
      const { token, user } = await api.login(address, secret);
      tokens.set(token, user);
      router.replace(HOME[user.role] ?? '/');
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'Could not sign in. Is the API running?');
      setBusy(null);
    }
  }

  return (
    <main className="grid grid-cols-1 min-h-screen lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
      {/* Left: the brand side */}
      {/* Sticky and exactly one screen tall: the headline stays in view however
          long the account list on the right makes the page. */}
      <section className="grad-bg grad-animate relative hidden overflow-hidden p-12 text-white lg:sticky lg:top-0 lg:flex lg:h-screen lg:flex-col">
        <Link href="/" className="relative z-10"><Logo light /></Link>
        {/* "slice" crops instead of stretching, so the plane keeps its shape and
            flies exactly on the dashed route (both share the SVG's coordinates). */}
        <svg className="absolute inset-0 h-full w-full" viewBox="0 0 600 800" preserveAspectRatio="xMidYMid slice" aria-hidden>
          <path id="login-route" d={ROUTE} stroke="white" strokeOpacity="0.45" strokeWidth="2.5" fill="none" className="draw" />
          <g>
            <animateMotion dur="11s" repeatCount="indefinite" rotate="auto" path={ROUTE} />
            <g transform="translate(-18 -18) scale(1.5) rotate(45 12 12)">
              <path d={PLANE} fill="white" stroke="rgb(236 72 153)" strokeWidth="1" strokeLinejoin="round" />
            </g>
          </g>
        </svg>
        {[0, 1, 2].map((i) => (
          <Cloud key={i} size={70 + i * 30} strokeWidth={1.2} className="cloud absolute fill-white/15 text-white/30"
            style={{ top: `${12 + i * 20}%`, animationDuration: `${34 + i * 10}s`, animationDelay: `${-i * 11}s` }} />
        ))}
        <div className="relative z-10 mt-auto max-w-md">
          <motion.h1 initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} className="text-4xl leading-tight font-extrabold">
            Flight support that picks up on the first ring.
          </motion.h1>
          <motion.p initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.1 }} className="mt-4 text-lg opacity-90">
            Travellers talk to an AI agent that can check, cancel and rebook. When it can&apos;t help, a person picks it up, and every action is on the record.
          </motion.p>
          <div className="mt-8 flex gap-6 text-[13px] font-semibold opacity-90">
            <span className="flex items-center gap-2"><Sparkles size={16} /> Voice, phone &amp; chat</span>
            <span className="flex items-center gap-2"><ShieldCheck size={16} /> Only your bookings</span>
          </div>
        </div>
      </section>

      {/* Right: the form */}
      <section className="relative flex flex-col px-6 py-8 sm:px-12">
        <div className="flex items-center justify-between">
          <Link href="/" className="lg:invisible"><Logo /></Link>
          <ThemeToggle />
        </div>
        <div className="mx-auto my-auto w-full max-w-md py-10">
          <motion.div initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }}>
            <h2 className="text-3xl font-extrabold tracking-tight">Welcome aboard</h2>
            <p className="mt-1 text-[var(--color-muted)]">Sign in, or jump straight in with a demo account.</p>
          </motion.div>

          <form onSubmit={(e) => { e.preventDefault(); void signIn(email.trim(), password); }} className="mt-7 space-y-4">
            <Field label="Email"><Input icon={Mail} type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" autoComplete="username" required /></Field>
            <Field label="Password"><Input icon={KeyRound} type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="••••••••" autoComplete="current-password" required /></Field>
            <AnimatePresence>
              {error && (
                <motion.p initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: 'auto' }} exit={{ opacity: 0, height: 0 }}
                  className="rounded-xl border px-3.5 py-2.5 text-[13px]" style={tone('bad', 0.08, 0.3)}>
                  <span className="text-[var(--color-ink)]">{error}</span>
                </motion.p>
              )}
            </AnimatePresence>
            <Button type="submit" size="lg" className="w-full" iconRight={ArrowRight} loading={busy === email.trim()}>Sign in</Button>
          </form>

          <div className="my-7 flex items-center gap-3 text-[12px] font-semibold text-[var(--color-muted)]">
            <span className="h-px flex-1 bg-[var(--color-line)]" /> DEMO ACCOUNTS · password {PASSWORD} <span className="h-px flex-1 bg-[var(--color-line)]" />
          </div>

          <div className="mb-4 flex justify-center">
            <Tabs id="who" value={who} onChange={setWho} tabs={[
              { value: 'travellers', label: 'Travellers', icon: UserRound, count: TRAVELLERS.length },
              { value: 'staff', label: 'Staff', icon: Briefcase, count: STAFF.length },
            ]} />
          </div>

          <AnimatePresence mode="wait">
            <motion.div key={who} initial={{ opacity: 0, x: 20 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: -20 }} transition={{ duration: 0.2 }}
              className="grid grid-cols-1 max-h-80 gap-2 overflow-y-auto pr-1 sm:grid-cols-2">
              {(who === 'travellers' ? TRAVELLERS.map((t) => ({ ...t, sub: t.flyer })) : STAFF.map((s) => ({ ...s, sub: s.role }))).map((account, i) => (
                <motion.button
                  key={account.email}
                  type="button"
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: i * 0.025 }}
                  whileHover={{ y: -2 }}
                  whileTap={{ scale: 0.97 }}
                  disabled={Boolean(busy)}
                  onClick={() => { setEmail(account.email); setPassword(PASSWORD); void signIn(account.email, PASSWORD); }}
                  className="card group flex items-center gap-2.5 rounded-2xl p-2.5 text-left transition-colors hover:border-[rgb(var(--accent-rgb)/0.5)] disabled:opacity-60"
                >
                  <Avatar name={account.name} size={34} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13px] font-bold">{account.name}</span>
                    <span className="block truncate text-[11px] text-[var(--color-muted)]">{account.sub}</span>
                  </span>
                  {busy === account.email
                    ? <motion.span animate={{ x: [0, 6, 0] }} transition={{ repeat: Infinity, duration: 0.6 }}><Plane size={15} className="text-[var(--color-accent)]" /></motion.span>
                    : <ArrowRight size={15} className="text-[var(--color-muted)] opacity-0 transition-all group-hover:translate-x-0.5 group-hover:opacity-100" />}
                </motion.button>
              ))}
            </motion.div>
          </AnimatePresence>
        </div>
      </section>
    </main>
  );
}
