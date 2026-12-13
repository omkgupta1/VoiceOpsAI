'use client';

/**
 * The building blocks every portal is made of.
 *
 * Colour comes from tones (CSS custom properties), never literal hex, so both
 * themes work for free. Motion comes from `motion/react`; everything respects
 * prefers-reduced-motion through the global CSS rule and motion's own defaults.
 */
import { AnimatePresence, motion, useInView, useMotionValue, useSpring } from 'motion/react';
import {
  AlertTriangle, Loader2, Monitor, Moon, PlaneTakeoff, Sun, X, type LucideIcon,
} from 'lucide-react';
import Link from 'next/link';
import {
  forwardRef, useEffect, useId, useRef, useState, type ButtonHTMLAttributes, type CSSProperties,
  type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes,
} from 'react';
import { useTheme, type ThemeChoice } from './providers';

// ---------------------------------------------------------------- tones

export type Tone = 'accent' | 'accent2' | 'ok' | 'warn' | 'bad' | 'info' | 'muted';

export function tone(t: Tone, fill = 0.12, border = 0.3): CSSProperties {
  return {
    color: `var(--color-${t})`,
    backgroundColor: `rgb(var(--${t}-rgb) / ${fill})`,
    borderColor: `rgb(var(--${t}-rgb) / ${border})`,
  };
}

export const ink = (t: Tone) => `var(--color-${t})`;

/** Every status in the system, mapped once to a colour. */
const STATUS: Record<string, Tone> = {
  // bookings
  CONFIRMED: 'ok', RESCHEDULED: 'info', CANCELLED: 'muted', COMPLETED: 'accent2',
  // flights
  ON_TIME: 'ok', SCHEDULED: 'info', DELAYED: 'warn', BOARDING: 'accent', DEPARTED: 'info',
  ARRIVED: 'ok', DIVERTED: 'bad',
  // refunds
  PENDING: 'warn', PROCESSING: 'info', REJECTED: 'bad', NOT_REQUESTED: 'muted',
  // tickets
  OPEN: 'accent', IN_PROGRESS: 'info', WAITING: 'warn', RESOLVED: 'ok', CLOSED: 'muted',
  // priorities and tiers
  URGENT: 'bad', HIGH: 'accent2', MEDIUM: 'warn', LOW: 'muted',
  PLATINUM: 'info', GOLD: 'warn', STANDARD: 'muted',
  // calls and jobs
  ESCALATED: 'warn', FAILED: 'bad', ABANDONED: 'muted', SUCCESS: 'ok', QUEUED: 'accent',
  RETRY_WAIT: 'warn', DEAD_LETTER: 'bad', NONE: 'muted', REQUESTED: 'warn',
  RETRYABLE: 'warn', PERMANENT: 'bad', UNKNOWN: 'muted',
  // roles
  ADMIN: 'bad', SUPERVISOR: 'accent', USER: 'info',
};

const LIVE = new Set(['IN_PROGRESS', 'PROCESSING', 'BOARDING', 'PENDING', 'OPEN', 'QUEUED']);

export function statusTone(value: string | null | undefined): Tone {
  return (value && STATUS[value]) || 'muted';
}

export function human(value: string): string {
  const words = value.replace(/[_-]+/g, ' ').toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function Badge({ value, t, label, dot = true }: {
  value?: string | null; t?: Tone; label?: string; dot?: boolean;
}) {
  if (!value && !label) return <span className="text-[var(--color-muted)]">—</span>;
  const resolved = t ?? statusTone(value);
  const live = value ? LIVE.has(value) : false;
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-[3px] text-[11px] font-semibold whitespace-nowrap"
      style={tone(resolved, 0.1, 0.28)}
    >
      {dot && (
        <span className="relative flex h-1.5 w-1.5">
          {live && <span className="absolute inline-flex h-full w-full animate-ping rounded-full opacity-60" style={{ background: ink(resolved) }} />}
          <span className="relative inline-flex h-1.5 w-1.5 rounded-full" style={{ background: ink(resolved) }} />
        </span>
      )}
      {label ?? human(value ?? '')}
    </span>
  );
}

// ---------------------------------------------------------------- buttons

type Variant = 'primary' | 'secondary' | 'ghost' | 'danger' | 'success' | 'soft';
type Size = 'sm' | 'md' | 'lg';

const SIZES: Record<Size, string> = {
  sm: 'h-8 px-3 text-[13px] gap-1.5 rounded-xl',
  md: 'h-10 px-4 gap-2 rounded-xl',
  lg: 'h-12 px-6 text-[15px] gap-2.5 rounded-2xl',
};

const VARIANTS: Record<Variant, { className: string; style?: CSSProperties }> = {
  primary: { className: 'shine text-white font-semibold grad-bg', style: { boxShadow: 'var(--shadow-glow)' } },
  secondary: { className: 'card font-semibold text-[var(--color-ink)] hover:border-[rgb(var(--accent-rgb)/0.5)]' },
  ghost: { className: 'font-medium text-[var(--color-muted)] hover:text-[var(--color-ink)] hover:bg-[var(--color-raised)]' },
  soft: { className: 'border font-semibold', style: tone('accent', 0.1, 0.25) },
  danger: { className: 'shine text-white font-semibold', style: { background: 'linear-gradient(135deg, #f43f5e, #e11d48)', boxShadow: '0 14px 30px -16px rgb(225 29 72 / 0.7)' } },
  success: { className: 'shine text-white font-semibold', style: { background: 'linear-gradient(135deg, #10b981, #059669)', boxShadow: '0 14px 30px -16px rgb(5 150 105 / 0.7)' } },
};

interface ButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>,
  'onDrag' | 'onDragStart' | 'onDragEnd' | 'onAnimationStart' | 'onAnimationEnd'> {
  variant?: Variant;
  size?: Size;
  icon?: LucideIcon;
  iconRight?: LucideIcon;
  loading?: boolean;
  href?: string;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = 'primary', size = 'md', icon: Icon, iconRight: IconRight, loading, href, children,
    className = '', style, disabled, ...rest },
  ref,
) {
  const look = VARIANTS[variant];
  const classes = `relative inline-flex select-none items-center justify-center transition-[background,border-color,color,opacity,box-shadow] duration-200 disabled:cursor-not-allowed disabled:opacity-50 ${SIZES[size]} ${look.className} ${className}`;
  const inner = (
    <>
      {loading ? <Loader2 size={size === 'sm' ? 14 : 16} className="animate-spin" />
        : Icon && <Icon size={size === 'sm' ? 14 : size === 'lg' ? 18 : 16} />}
      {children}
      {IconRight && !loading && <IconRight size={size === 'sm' ? 14 : 16} className="transition-transform group-hover:translate-x-0.5" />}
    </>
  );
  if (href) {
    return (
      <motion.span whileHover={{ y: -1 }} whileTap={{ scale: 0.96 }} className="inline-flex">
        <Link href={href} className={`group ${classes}`} style={{ ...look.style, ...style }}>{inner}</Link>
      </motion.span>
    );
  }
  return (
    <motion.button
      ref={ref}
      whileHover={disabled || loading ? undefined : { y: -1 }}
      whileTap={disabled || loading ? undefined : { scale: 0.96 }}
      transition={{ type: 'spring', stiffness: 500, damping: 30 }}
      className={`group ${classes}`}
      style={{ ...look.style, ...style }}
      disabled={disabled || loading}
      {...rest}
    >
      {inner}
    </motion.button>
  );
});

export function IconButton({ icon: Icon, label, onClick, active, className = '' }: {
  icon: LucideIcon; label: string; onClick?: () => void; active?: boolean; className?: string;
}) {
  return (
    <motion.button
      whileHover={{ scale: 1.08 }}
      whileTap={{ scale: 0.9 }}
      onClick={onClick}
      aria-label={label}
      title={label}
      className={`grid h-9 w-9 place-items-center rounded-xl transition-colors ${
        active ? 'text-[var(--color-accent)]' : 'text-[var(--color-muted)] hover:bg-[var(--color-raised)] hover:text-[var(--color-ink)]'
      } ${className}`}
      style={active ? tone('accent', 0.12, 0) : undefined}
    >
      <Icon size={17} />
    </motion.button>
  );
}

// ---------------------------------------------------------------- surfaces

export function Card({ children, className = '', hover = false, delay = 0, style, onClick }: {
  children: ReactNode; className?: string; hover?: boolean; delay?: number; style?: CSSProperties;
  onClick?: () => void;
}) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 14 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.45, delay, ease: [0.2, 0.8, 0.2, 1] }}
      className={`card rounded-3xl ${hover ? 'lift cursor-pointer' : ''} ${className}`}
      style={style}
      onClick={onClick}
    >
      {children}
    </motion.div>
  );
}

export function SectionTitle({ title, subtitle, action, icon: Icon }: {
  title: string; subtitle?: string; action?: ReactNode; icon?: LucideIcon;
}) {
  return (
    <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
      <div className="flex items-center gap-2.5">
        {Icon && (
          <span className="grid h-8 w-8 place-items-center rounded-xl" style={tone('accent', 0.12, 0)}>
            <Icon size={16} />
          </span>
        )}
        <div>
          <h2 className="text-base font-bold tracking-tight">{title}</h2>
          {subtitle && <p className="text-[13px] text-[var(--color-muted)]">{subtitle}</p>}
        </div>
      </div>
      {action}
    </div>
  );
}

export function PageHeader({ eyebrow, title, subtitle, actions }: {
  eyebrow?: string; title: ReactNode; subtitle?: ReactNode; actions?: ReactNode;
}) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.5, ease: [0.2, 0.8, 0.2, 1] }}
      className="mb-7 flex flex-wrap items-end justify-between gap-4"
    >
      <div>
        {eyebrow && (
          <p className="mb-1.5 text-[11px] font-bold uppercase tracking-[0.18em] text-[var(--color-accent)]">
            {eyebrow}
          </p>
        )}
        <h1 className="text-2xl font-extrabold tracking-tight sm:text-3xl">{title}</h1>
        {subtitle && <p className="mt-1.5 max-w-2xl text-[var(--color-muted)]">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </motion.div>
  );
}

// ---------------------------------------------------------------- numbers

/** Counts up to `value` once it scrolls into view. */
export function CountUp({ value, decimals = 0, prefix = '', suffix = '' }: {
  value: number; decimals?: number; prefix?: string; suffix?: string;
}) {
  const ref = useRef<HTMLSpanElement>(null);
  const inView = useInView(ref, { once: true });
  const motionValue = useMotionValue(0);
  const spring = useSpring(motionValue, { stiffness: 70, damping: 20 });
  const [shown, setShown] = useState(0);

  useEffect(() => { if (inView) motionValue.set(value); }, [inView, value, motionValue]);
  useEffect(() => spring.on('change', (latest) => setShown(latest)), [spring]);

  return (
    <span ref={ref} className="tnum">
      {prefix}{shown.toLocaleString('en-IN', { minimumFractionDigits: decimals, maximumFractionDigits: decimals })}{suffix}
    </span>
  );
}

export function StatTile({ label, value, icon: Icon, t = 'accent', hint, delay = 0, prefix, decimals, href }: {
  label: string; value: number | null | undefined; icon: LucideIcon; t?: Tone; hint?: string;
  delay?: number; prefix?: string; decimals?: number; href?: string;
}) {
  const body = (
    <Card hover={Boolean(href)} delay={delay} className="relative overflow-hidden p-5">
      <div className="absolute -top-10 -right-10 h-32 w-32 rounded-full opacity-60 blur-2xl"
        style={{ background: `rgb(var(--${t}-rgb) / 0.25)` }} />
      <div className="relative flex items-start justify-between">
        <p className="text-[13px] font-medium text-[var(--color-muted)]">{label}</p>
        <motion.span
          whileHover={{ rotate: -12, scale: 1.1 }}
          className="grid h-9 w-9 place-items-center rounded-xl"
          style={tone(t, 0.14, 0)}
        >
          <Icon size={17} />
        </motion.span>
      </div>
      <p className="relative mt-2 text-3xl font-extrabold tracking-tight">
        {value === null || value === undefined
          ? <span className="shimmer inline-block h-8 w-16 rounded-lg" />
          : <CountUp value={value} prefix={prefix} decimals={decimals} />}
      </p>
      {hint && <p className="relative mt-1 text-[12px] text-[var(--color-muted)]">{hint}</p>}
    </Card>
  );
  return href ? <Link href={href}>{body}</Link> : body;
}

// ---------------------------------------------------------------- tabs

export function Tabs<T extends string>({ tabs, value, onChange, id }: {
  tabs: { value: T; label: string; count?: number; badge?: string; icon?: LucideIcon }[];
  value: T; onChange: (value: T) => void; id?: string;
}) {
  const fallback = useId();
  const layoutId = `tab-${id ?? fallback}`;
  return (
    <div className="glass inline-flex flex-wrap gap-1 rounded-2xl p-1">
      {tabs.map((tab) => {
        const active = tab.value === value;
        const Icon = tab.icon;
        return (
          <button
            key={tab.value}
            onClick={() => onChange(tab.value)}
            className={`relative flex items-center gap-1.5 rounded-xl px-3 py-1.5 text-[13px] font-semibold whitespace-nowrap transition-colors sm:px-3.5 ${
              active ? 'text-white' : 'text-[var(--color-muted)] hover:text-[var(--color-ink)]'
            }`}
          >
            {active && (
              <motion.span layoutId={layoutId} className="grad-bg absolute inset-0 rounded-xl"
                style={{ boxShadow: 'var(--shadow-glow)' }}
                transition={{ type: 'spring', stiffness: 400, damping: 32 }} />
            )}
            <span className="relative flex items-center gap-1.5">
              {/* Icons give way on narrow screens so a row of tabs stays one row. */}
              {Icon && <Icon size={14} className="hidden sm:block" />}
              {tab.label}
              {tab.badge && (
                <span className={`rounded-full px-1.5 text-[9px] font-bold tracking-wide uppercase ${
                  active ? 'bg-white/25' : 'bg-[rgb(var(--accent-rgb)/0.12)] text-[var(--color-accent)]'}`}>
                  {tab.badge}
                </span>
              )}
              {tab.count !== undefined && (
                <span className={`rounded-full px-1.5 text-[10px] ${active ? 'bg-white/25' : 'bg-[var(--color-raised)]'}`}>
                  {tab.count}
                </span>
              )}
            </span>
          </button>
        );
      })}
    </div>
  );
}

// ---------------------------------------------------------------- forms

export function Field({ label, hint, children, error }: {
  label: string; hint?: string; children: ReactNode; error?: string | null;
}) {
  return (
    <label className="block">
      <span className="text-[12px] font-semibold text-[var(--color-muted)]">{label}</span>
      <div className="mt-1.5">{children}</div>
      {error ? <span className="mt-1 block text-[12px] text-[var(--color-bad)]">{error}</span>
        : hint && <span className="mt-1 block text-[12px] text-[var(--color-muted)]">{hint}</span>}
    </label>
  );
}

const INPUT = 'w-full rounded-xl border border-[var(--color-line)] bg-[var(--color-panel)] px-3.5 py-2.5 outline-none transition focus:border-[var(--color-accent)] focus:shadow-[0_0_0_4px_rgb(var(--accent-rgb)/0.12)] disabled:opacity-60';

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement> & { icon?: LucideIcon }>(
  function Input({ className = '', icon: Icon, ...rest }, ref) {
    if (!Icon) return <input ref={ref} className={`${INPUT} ${className}`} {...rest} />;
    return (
      <div className="relative">
        <Icon size={16} className="pointer-events-none absolute top-1/2 left-3.5 -translate-y-1/2 text-[var(--color-muted)]" />
        <input ref={ref} className={`${INPUT} pl-10 ${className}`} {...rest} />
      </div>
    );
  },
);

export function Select({ className = '', children, ...rest }: SelectHTMLAttributes<HTMLSelectElement>) {
  // A width in className replaces the default full width rather than fighting it.
  const base = /(^|\s)w-/.test(className) ? INPUT.replace('w-full ', '') : INPUT;
  return <select className={`${base} cursor-pointer ${className}`} {...rest}>{children}</select>;
}

export function Textarea({ className = '', ...rest }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea className={`${INPUT} min-h-24 resize-y ${className}`} {...rest} />;
}

export function Switch({ checked, onChange, label }: {
  checked: boolean; onChange: (value: boolean) => void; label: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      onClick={() => onChange(!checked)}
      className="flex w-full items-center justify-between gap-4 rounded-xl px-1 py-2 text-left"
    >
      <span className="font-medium">{label}</span>
      <span className={`relative h-6 w-11 shrink-0 rounded-full transition-colors ${checked ? 'grad-bg' : 'bg-[var(--color-line)]'}`}>
        <motion.span
          layout
          transition={{ type: 'spring', stiffness: 600, damping: 34 }}
          className="absolute top-0.5 h-5 w-5 rounded-full bg-white shadow"
          style={{ left: checked ? 22 : 2 }}
        />
      </span>
    </button>
  );
}

/** A row of options with a sliding highlight. */
export function Segmented<T extends string>({ options, value, onChange }: {
  options: { value: T; label: string }[]; value: T; onChange: (v: T) => void;
}) {
  const id = useId();
  return (
    <div className="flex flex-wrap gap-1 rounded-xl border border-[var(--color-line)] bg-[var(--color-raised)] p-1">
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          onClick={() => onChange(option.value)}
          className={`relative flex-1 rounded-lg px-3 py-1.5 text-[13px] font-semibold transition-colors ${
            value === option.value ? 'text-[var(--color-ink)]' : 'text-[var(--color-muted)]'
          }`}
        >
          {value === option.value && (
            <motion.span layoutId={`seg-${id}`} className="card absolute inset-0 rounded-lg"
              transition={{ type: 'spring', stiffness: 500, damping: 34 }} />
          )}
          <span className="relative">{option.label}</span>
        </button>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------- overlays

export function Modal({ open, onClose, title, children, footer, wide }: {
  open: boolean; onClose: () => void; title: string; children: ReactNode; footer?: ReactNode;
  wide?: boolean;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  return (
    <AnimatePresence>
      {open && (
        <motion.div className="fixed inset-0 z-50 grid place-items-center p-4"
          initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
          <div className="absolute inset-0 bg-black/40 backdrop-blur-sm" onClick={onClose} />
          <motion.div
            role="dialog"
            aria-modal
            initial={{ opacity: 0, y: 30, scale: 0.95 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 20, scale: 0.97 }}
            transition={{ type: 'spring', stiffness: 380, damping: 30 }}
            className={`card relative w-full ${wide ? 'max-w-2xl' : 'max-w-md'} rounded-3xl p-6`}
          >
            <div className="mb-4 flex items-center justify-between gap-4">
              <h3 className="text-lg font-bold">{title}</h3>
              <IconButton icon={X} label="Close" onClick={onClose} />
            </div>
            {children}
            {footer && <div className="mt-6 flex justify-end gap-2">{footer}</div>}
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

export function Drawer({ open, onClose, title, children }: {
  open: boolean; onClose: () => void; title: ReactNode; children: ReactNode;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);
  return (
    <AnimatePresence>
      {open && (
        <motion.div className="fixed inset-0 z-50" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
          <div className="absolute inset-0 bg-black/40 backdrop-blur-sm" onClick={onClose} />
          <motion.aside
            initial={{ x: '100%' }}
            animate={{ x: 0 }}
            exit={{ x: '100%' }}
            transition={{ type: 'spring', stiffness: 320, damping: 34 }}
            className="card absolute top-0 right-0 h-full w-full max-w-lg overflow-y-auto rounded-l-3xl p-6"
          >
            <div className="mb-5 flex items-center justify-between gap-4">
              <div className="text-lg font-bold">{title}</div>
              <IconButton icon={X} label="Close" onClick={onClose} />
            </div>
            {children}
          </motion.aside>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

// ---------------------------------------------------------------- states

export function Skeleton({ rows = 3, className = 'h-16' }: { rows?: number; className?: string }) {
  return (
    <div className="space-y-3">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className={`shimmer rounded-2xl ${className}`} style={{ opacity: 1 - i * 0.15 }} />
      ))}
    </div>
  );
}

export function Empty({ title, children, icon: Icon = PlaneTakeoff, action }: {
  title: string; children?: ReactNode; icon?: LucideIcon; action?: ReactNode;
}) {
  return (
    <motion.div
      initial={{ opacity: 0, scale: 0.96 }}
      animate={{ opacity: 1, scale: 1 }}
      className="flex flex-col items-center justify-center rounded-3xl border border-dashed border-[var(--color-line)] px-6 py-14 text-center"
    >
      <motion.span
        animate={{ y: [0, -8, 0], rotate: [0, -6, 0] }}
        transition={{ duration: 3.2, repeat: Infinity, ease: 'easeInOut' }}
        className="grid h-14 w-14 place-items-center rounded-2xl"
        style={tone('accent', 0.12, 0)}
      >
        <Icon size={26} />
      </motion.span>
      <p className="mt-4 font-bold">{title}</p>
      {children && <p className="mt-1 max-w-sm text-[var(--color-muted)]">{children}</p>}
      {action && <div className="mt-5">{action}</div>}
    </motion.div>
  );
}

export function ErrorNote({ message }: { message: string }) {
  return (
    <motion.div
      initial={{ opacity: 0, y: -6 }}
      animate={{ opacity: 1, y: 0 }}
      className="mb-4 flex items-start gap-2.5 rounded-2xl border px-4 py-3"
      style={tone('bad', 0.08, 0.3)}
    >
      <AlertTriangle size={16} className="mt-0.5 shrink-0" />
      <span className="text-[var(--color-ink)]">{message}</span>
    </motion.div>
  );
}

// ---------------------------------------------------------------- people

export function Avatar({ name, size = 36 }: { name: string; size?: number }) {
  const initials = name.split(' ').map((p) => p[0]).slice(0, 2).join('').toUpperCase();
  return (
    <span
      className="grad-bg grid shrink-0 place-items-center rounded-full font-bold text-white"
      style={{ width: size, height: size, fontSize: size * 0.36, boxShadow: '0 6px 16px -8px rgb(236 72 153 / 0.8)' }}
    >
      {initials}
    </span>
  );
}

// ---------------------------------------------------------------- theme

const THEMES: { value: ThemeChoice; icon: LucideIcon; label: string }[] = [
  { value: 'light', icon: Sun, label: 'Light' },
  { value: 'dark', icon: Moon, label: 'Dark' },
  { value: 'system', icon: Monitor, label: 'System' },
];

/** One button that cycles light → dark → system, with the icon spinning between. */
export function ThemeToggle() {
  const { choice, setChoice } = useTheme();
  const index = THEMES.findIndex((t) => t.value === choice);
  const current = THEMES[index === -1 ? 2 : index];
  const next = THEMES[(THEMES.indexOf(current) + 1) % THEMES.length];
  const Icon = current.icon;
  return (
    <motion.button
      whileHover={{ scale: 1.08 }}
      whileTap={{ scale: 0.9 }}
      onClick={() => setChoice(next.value)}
      aria-label={`Theme: ${current.label}. Switch to ${next.label}`}
      title={`Theme: ${current.label}`}
      className="grid h-9 w-9 place-items-center overflow-hidden rounded-xl text-[var(--color-muted)] hover:bg-[var(--color-raised)] hover:text-[var(--color-ink)]"
    >
      <AnimatePresence mode="wait" initial={false}>
        <motion.span
          key={current.value}
          initial={{ y: -18, rotate: -90, opacity: 0 }}
          animate={{ y: 0, rotate: 0, opacity: 1 }}
          exit={{ y: 18, rotate: 90, opacity: 0 }}
          transition={{ duration: 0.25 }}
        >
          <Icon size={17} />
        </motion.span>
      </AnimatePresence>
    </motion.button>
  );
}

// ---------------------------------------------------------------- formatting

export function money(amount: number | null | undefined, currency = 'INR'): string {
  if (amount === null || amount === undefined) return '—';
  return new Intl.NumberFormat('en-IN', { style: 'currency', currency, maximumFractionDigits: 0 })
    .format(amount);
}

/** "Thu 12 Dec, 08:40" in India time: every flight here is domestic. */
export function when(iso: string | null | undefined, withYear = false): string {
  if (!iso) return '—';
  return new Intl.DateTimeFormat('en-IN', {
    weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
    hour12: false, timeZone: 'Asia/Kolkata', ...(withYear ? { year: 'numeric' } : {}),
  }).format(new Date(iso));
}

export function time(iso: string | null | undefined): string {
  if (!iso) return '—';
  return new Intl.DateTimeFormat('en-IN', {
    hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'Asia/Kolkata',
  }).format(new Date(iso));
}

export function ago(iso: string | null | undefined): string {
  if (!iso) return '—';
  const seconds = Math.round((Date.now() - new Date(iso).getTime()) / 1000);
  const future = seconds < 0;
  const s = Math.abs(seconds);
  const text = s < 60 ? `${s}s` : s < 3600 ? `${Math.round(s / 60)}m`
    : s < 86400 ? `${Math.round(s / 3600)}h` : `${Math.round(s / 86400)}d`;
  return future ? `in ${text}` : `${text} ago`;
}

export function Mono({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <span className={`font-[family-name:var(--font-mono)] text-[12px] ${className}`}>{children}</span>;
}
