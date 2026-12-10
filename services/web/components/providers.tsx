'use client';

/**
 * App-wide state that isn't data: the theme, and toasts.
 */
import { AnimatePresence, motion } from 'motion/react';
import { CheckCircle2, Info, XCircle } from 'lucide-react';
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';

// ---------------------------------------------------------------- theme

export type ThemeChoice = 'light' | 'dark' | 'system';

interface ThemeState {
  choice: ThemeChoice;
  resolved: 'light' | 'dark';
  setChoice: (choice: ThemeChoice) => void;
}

const ThemeContext = createContext<ThemeState | null>(null);
const THEME_KEY = 'voiceops.theme';

function systemDark(): boolean {
  return typeof window !== 'undefined' && window.matchMedia('(prefers-color-scheme: dark)').matches;
}

function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [choice, setChoiceState] = useState<ThemeChoice>('system');
  const [resolved, setResolved] = useState<'light' | 'dark'>('light');

  useEffect(() => {
    setChoiceState((localStorage.getItem(THEME_KEY) as ThemeChoice | null) ?? 'system');
  }, []);

  useEffect(() => {
    const apply = () => {
      const next = choice === 'system' ? (systemDark() ? 'dark' : 'light') : choice;
      document.documentElement.dataset.theme = next;
      setResolved(next);
    };
    apply();
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    media.addEventListener('change', apply);
    return () => media.removeEventListener('change', apply);
  }, [choice]);

  const setChoice = useCallback((next: ThemeChoice) => {
    localStorage.setItem(THEME_KEY, next);
    setChoiceState(next);
  }, []);

  const value = useMemo(() => ({ choice, resolved, setChoice }), [choice, resolved, setChoice]);
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeState {
  const value = useContext(ThemeContext);
  if (!value) throw new Error('useTheme outside Providers');
  return value;
}

// ---------------------------------------------------------------- toasts

type ToastTone = 'ok' | 'bad' | 'info';
interface Toast { id: number; tone: ToastTone; title: string; detail?: string }

const ToastContext = createContext<(tone: ToastTone, title: string, detail?: string) => void>(
  () => {},
);

const TOAST_ICON = { ok: CheckCircle2, bad: XCircle, info: Info };
const TOAST_COLOR = { ok: 'var(--color-ok)', bad: 'var(--color-bad)', info: 'var(--color-accent)' };

function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);

  const push = useCallback((tone: ToastTone, title: string, detail?: string) => {
    const id = Date.now() + Math.random();
    setToasts((current) => [...current.slice(-3), { id, tone, title, detail }]);
    setTimeout(() => setToasts((current) => current.filter((t) => t.id !== id)), 4200);
  }, []);

  return (
    <ToastContext.Provider value={push}>
      {children}
      <div className="pointer-events-none fixed right-4 bottom-4 z-[100] flex w-[min(380px,calc(100vw-2rem))] flex-col gap-2">
        <AnimatePresence initial={false}>
          {toasts.map((toast) => {
            const Icon = TOAST_ICON[toast.tone];
            return (
              <motion.div
                key={toast.id}
                layout
                initial={{ opacity: 0, y: 24, scale: 0.94 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, x: 60, transition: { duration: 0.2 } }}
                transition={{ type: 'spring', stiffness: 420, damping: 30 }}
                className="glass pointer-events-auto flex items-start gap-3 rounded-2xl p-3.5 shadow-xl"
              >
                <Icon size={18} style={{ color: TOAST_COLOR[toast.tone] }} className="mt-0.5 shrink-0" />
                <div className="min-w-0">
                  <p className="font-semibold">{toast.title}</p>
                  {toast.detail && <p className="mt-0.5 text-[13px] text-[var(--color-muted)]">{toast.detail}</p>}
                </div>
              </motion.div>
            );
          })}
        </AnimatePresence>
      </div>
    </ToastContext.Provider>
  );
}

export function useToast() {
  return useContext(ToastContext);
}

export function Providers({ children }: { children: React.ReactNode }) {
  return (
    <ThemeProvider>
      <ToastProvider>{children}</ToastProvider>
    </ThemeProvider>
  );
}
