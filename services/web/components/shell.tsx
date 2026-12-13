'use client';

/**
 * The frame around every signed-in page: sidebar, top bar, and the role gate.
 *
 * Each portal passes its own navigation, so a customer never even sees a link
 * to a staff page. The gate is a convenience, not the security: the API checks
 * every request against the token's role, and a customer who types /admin into
 * the address bar gets bounced here *and* 403s from every endpoint it calls.
 */
import { AnimatePresence, motion } from 'motion/react';
import { ChevronDown, FlaskConical, LogOut, Menu, Plane, UserRound, X, type LucideIcon } from 'lucide-react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { HOME, tokens, type Role, type User } from '@/lib/api';
import { resetTime, useMeta } from '@/lib/meta';
import { Avatar, Badge, ThemeToggle } from './ui';

export interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
  /** Small count beside the label, e.g. open tickets. */
  badge?: number | null;
  /** Match only the exact path (for a portal's home). */
  exact?: boolean;
}

export interface NavGroup {
  title?: string;
  items: NavItem[];
}

const PORTAL: Record<Role, { name: string; tagline: string }> = {
  USER: { name: 'My Trips', tagline: 'Traveller portal' },
  SUPERVISOR: { name: 'Support Desk', tagline: 'Supervisor workspace' },
  ADMIN: { name: 'Control Tower', tagline: 'Administration' },
};

/** The signed-in user, or null while redirecting to where they belong. */
export function useSession(role: Role): User | null {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  useEffect(() => {
    const current = tokens.getUser();
    if (!current || !tokens.get()) {
      router.replace('/login');
      return;
    }
    // A stale token from before the role merge, or the wrong portal: go home.
    if (!(current.role in HOME)) {
      tokens.clear();
      router.replace('/login');
      return;
    }
    if (current.role !== role) {
      router.replace(HOME[current.role]);
      return;
    }
    setUser(current);
  }, [role, router]);
  return user;
}

export function signOut(router: ReturnType<typeof useRouter>) {
  tokens.clear();
  router.replace('/login');
}

export function Logo({ compact = false, light = false }: { compact?: boolean; light?: boolean }) {
  return (
    <span className="flex items-center gap-2.5">
      <motion.span
        whileHover={{ rotate: -18, scale: 1.08 }}
        className={`grid h-9 w-9 place-items-center rounded-xl text-white ${light ? 'bg-white/20 backdrop-blur' : 'grad-bg'}`}
        style={light ? undefined : { boxShadow: 'var(--shadow-glow)' }}
      >
        <Plane size={18} className="-rotate-45" />
      </motion.span>
      {!compact && (
        <span className="text-[17px] font-extrabold tracking-tight">
          Voice<span className={light ? 'opacity-80' : 'grad-text'}>Ops</span>
        </span>
      )}
    </span>
  );
}

function active(pathname: string, item: NavItem): boolean {
  return item.exact ? pathname === item.href : pathname === item.href || pathname.startsWith(`${item.href}/`);
}

function Nav({ groups, onNavigate }: { groups: NavGroup[]; onNavigate?: () => void }) {
  const pathname = usePathname();
  return (
    <nav className="flex flex-col gap-5">
      {groups.map((group, g) => (
        <div key={group.title ?? g}>
          {group.title && (
            <p className="mb-1.5 px-3 text-[10px] font-bold uppercase tracking-[0.18em] text-[var(--color-muted)]">
              {group.title}
            </p>
          )}
          <ul className="flex flex-col gap-0.5">
            {group.items.map((item, i) => {
              const on = active(pathname, item);
              const Icon = item.icon;
              return (
                <motion.li
                  key={item.href}
                  initial={{ opacity: 0, x: -12 }}
                  animate={{ opacity: 1, x: 0 }}
                  transition={{ delay: 0.04 * (i + g * 3) }}
                >
                  <Link
                    href={item.href}
                    onClick={onNavigate}
                    className={`group relative flex items-center gap-3 rounded-xl px-3 py-2.5 text-[14px] font-semibold transition-colors ${
                      on ? 'text-[var(--color-ink)]' : 'text-[var(--color-muted)] hover:text-[var(--color-ink)]'
                    }`}
                  >
                    {on && (
                      <motion.span
                        layoutId="nav-active"
                        className="grad-soft absolute inset-0 rounded-xl border border-[rgb(var(--accent-rgb)/0.25)]"
                        transition={{ type: 'spring', stiffness: 420, damping: 34 }}
                      />
                    )}
                    {on && (
                      <motion.span
                        layoutId="nav-bar"
                        className="grad-bg absolute top-2 bottom-2 left-0 w-1 rounded-full"
                      />
                    )}
                    <Icon
                      size={18}
                      className={`relative transition-transform group-hover:scale-110 ${on ? 'text-[var(--color-accent)]' : ''}`}
                    />
                    <span className="relative flex-1">{item.label}</span>
                    {item.badge ? (
                      <motion.span
                        key={item.badge}
                        initial={{ scale: 0.4 }}
                        animate={{ scale: 1 }}
                        className="grad-bg relative rounded-full px-2 py-0.5 text-[11px] font-bold text-white"
                      >
                        {item.badge}
                      </motion.span>
                    ) : null}
                  </Link>
                </motion.li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );
}

function UserMenu({ user, profileHref }: { user: User; profileHref: string }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    window.addEventListener('mousedown', close);
    return () => window.removeEventListener('mousedown', close);
  }, [open]);
  return (
    <div ref={ref} className="relative">
      <motion.button
        whileTap={{ scale: 0.97 }}
        onClick={() => setOpen((o) => !o)}
        className="flex items-center gap-2.5 rounded-2xl py-1 pr-2 pl-1 transition-colors hover:bg-[var(--color-raised)]"
      >
        <Avatar name={user.name} size={34} />
        <span className="hidden text-left sm:block">
          <span className="block text-[13px] leading-tight font-bold">{user.name}</span>
          <span className="block text-[11px] leading-tight text-[var(--color-muted)]">{user.email}</span>
        </span>
        <motion.span animate={{ rotate: open ? 180 : 0 }}>
          <ChevronDown size={15} className="text-[var(--color-muted)]" />
        </motion.span>
      </motion.button>
      <AnimatePresence>
        {open && (
          <motion.div
            initial={{ opacity: 0, y: -8, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -8, scale: 0.96 }}
            transition={{ duration: 0.16 }}
            className="card absolute top-full right-0 z-40 mt-2 w-60 origin-top-right rounded-2xl p-2"
          >
            <div className="px-3 py-2">
              <p className="font-bold">{user.name}</p>
              <p className="truncate text-[12px] text-[var(--color-muted)]">{user.email}</p>
              <div className="mt-2"><Badge value={user.role} label={PORTAL[user.role].tagline} /></div>
            </div>
            <div className="my-1 h-px bg-[var(--color-line)]" />
            <Link
              href={profileHref}
              onClick={() => setOpen(false)}
              className="flex items-center gap-2.5 rounded-xl px-3 py-2 font-medium hover:bg-[var(--color-raised)]"
            >
              <UserRound size={16} /> Profile &amp; settings
            </Link>
            <button
              onClick={() => signOut(router)}
              className="flex w-full items-center gap-2.5 rounded-xl px-3 py-2 font-medium text-[var(--color-bad)] hover:bg-[rgb(var(--bad-rgb)/0.08)]"
            >
              <LogOut size={16} /> Sign out
            </button>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

export function AppShell({ role, groups, children }: {
  role: Role; groups: NavGroup[]; children: ReactNode;
}) {
  const user = useSession(role);
  const meta = useMeta();
  const router = useRouter();
  const pathname = usePathname();
  const [mobile, setMobile] = useState(false);
  const portal = PORTAL[role];
  const base = HOME[role];

  if (!user) {
    return (
      <div className="grid min-h-screen place-items-center">
        <motion.div animate={{ x: [-40, 40, -40] }} transition={{ duration: 2.4, repeat: Infinity, ease: 'easeInOut' }}>
          <Logo compact />
        </motion.div>
      </div>
    );
  }

  const sidebar = (
    <div className="flex h-full flex-col">
      <Link href={base} className="mb-2 px-2"><Logo /></Link>
      <p className="mb-6 px-2 text-[11px] font-semibold text-[var(--color-muted)]">{portal.tagline}</p>
      <div className="flex-1 overflow-y-auto pr-1"><Nav groups={groups} onNavigate={() => setMobile(false)} /></div>
      <div className="grad-soft mt-4 rounded-2xl border border-[rgb(var(--accent-rgb)/0.18)] p-3">
        <div className="flex items-center gap-2.5">
          <Avatar name={user.name} size={32} />
          <div className="min-w-0 flex-1">
            <p className="truncate text-[13px] font-bold">{user.name}</p>
            <p className="truncate text-[11px] text-[var(--color-muted)]">{portal.name}</p>
          </div>
          <motion.button
            whileHover={{ scale: 1.1, rotate: -8 }}
            whileTap={{ scale: 0.9 }}
            onClick={() => signOut(router)}
            title="Sign out"
            aria-label="Sign out"
            className="grid h-8 w-8 place-items-center rounded-lg text-[var(--color-muted)] hover:text-[var(--color-bad)]"
          >
            <LogOut size={15} />
          </motion.button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen lg:pl-72">
      <aside className="glass fixed inset-y-3 left-3 z-30 hidden w-66 rounded-3xl p-4 lg:block">{sidebar}</aside>

      <AnimatePresence>
        {mobile && (
          <motion.div className="fixed inset-0 z-50 lg:hidden" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
            <div className="absolute inset-0 bg-black/40 backdrop-blur-sm" onClick={() => setMobile(false)} />
            <motion.aside
              initial={{ x: '-100%' }}
              animate={{ x: 0 }}
              exit={{ x: '-100%' }}
              transition={{ type: 'spring', stiffness: 340, damping: 34 }}
              className="card absolute inset-y-0 left-0 w-72 rounded-r-3xl p-4"
            >
              <button onClick={() => setMobile(false)} className="absolute top-4 right-4 text-[var(--color-muted)]" aria-label="Close menu">
                <X size={18} />
              </button>
              {sidebar}
            </motion.aside>
          </motion.div>
        )}
      </AnimatePresence>

      <header className="glass sticky top-3 z-20 mx-3 mt-3 flex items-center gap-3 rounded-2xl px-3 py-2 lg:ml-0">
        <button onClick={() => setMobile(true)} className="grid h-9 w-9 place-items-center rounded-xl lg:hidden" aria-label="Open menu">
          <Menu size={18} />
        </button>
        <div className="lg:hidden"><Logo compact /></div>
        <div className="hidden items-center gap-2 text-[13px] font-semibold text-[var(--color-muted)] lg:flex">
          <span className="relative flex h-2 w-2">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[var(--color-ok)] opacity-60" />
            <span className="relative inline-flex h-2 w-2 rounded-full bg-[var(--color-ok)]" />
          </span>
          {portal.name} · all systems normal
        </div>
        <div className="ml-auto flex items-center gap-1">
          {meta?.demo_mode && (
            <span
              className="mr-1 flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-semibold"
              style={{ borderColor: 'rgb(var(--accent-rgb) / 0.25)', background: 'rgb(var(--accent-rgb) / 0.08)' }}
              title={`Every login here is shared. Data resets every night at ${resetTime(meta)}.`}
            >
              <FlaskConical size={12} className="text-[var(--color-accent)]" />
              <span>Public demo</span>
              <span className="hidden text-[var(--color-muted)] sm:inline">· resets nightly at {resetTime(meta)}</span>
            </span>
          )}
          <ThemeToggle />
          <UserMenu user={user} profileHref={`${base}/profile`} />
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-4 pt-7 pb-16 sm:px-6 lg:pr-8 lg:pl-3">
        <AnimatePresence mode="wait">
          <motion.div
            key={pathname}
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            transition={{ duration: 0.28, ease: [0.2, 0.8, 0.2, 1] }}
          >
            {children}
          </motion.div>
        </AnimatePresence>
      </main>
    </div>
  );
}
