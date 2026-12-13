'use client';

/**
 * Profile & settings, for every role. Customers additionally get their phone
 * number (it is how the agent recognises them on a call), travel preferences
 * and a membership card.
 */
import { motion } from 'motion/react';
import { KeyRound, Mail, Palette, Phone, Plane, Save, Settings2, ShieldCheck, UserRound } from 'lucide-react';
import { useEffect, useState } from 'react';
import { api, tokens, type Preferences, type Profile } from '@/lib/api';
import { useMeta } from '@/lib/meta';
import { useLoad } from './data';
import { useTheme, useToast, type ThemeChoice } from './providers';
import { Avatar, Badge, Button, Card, ErrorNote, Field, Input, PageHeader, SectionTitle, Segmented, Select, Skeleton, Switch, when } from './ui';

const TIER_LOOK: Record<string, { label: string; perks: string; bg: string }> = {
  PLATINUM: { label: 'Platinum', perks: 'Priority line · free changes · lounge access', bg: 'linear-gradient(135deg, #1e1b4b, #6d28d9 55%, #db2777)' },
  GOLD: { label: 'Gold', perks: 'Priority line · one free change a year', bg: 'linear-gradient(135deg, #92400e, #f59e0b 55%, #fb7185)' },
  STANDARD: { label: 'Blue', perks: 'Instant answers, any time of day', bg: 'linear-gradient(135deg, #be185d, #f43f5e 55%, #fb923c)' },
};

function MemberCard({ profile }: { profile: Profile }) {
  const look = TIER_LOOK[profile.tier ?? 'STANDARD'] ?? TIER_LOOK.STANDARD;
  return (
    <motion.div
      initial={{ opacity: 0, rotateX: 20, y: 20 }}
      animate={{ opacity: 1, rotateX: 0, y: 0 }}
      whileHover={{ rotateY: -6, rotateX: 4, scale: 1.02 }}
      transition={{ type: 'spring', stiffness: 200, damping: 20 }}
      style={{ background: look.bg, transformPerspective: 900 }}
      className="sheen relative aspect-[1.6] w-full max-w-sm overflow-hidden rounded-3xl p-6 text-white shadow-2xl"
    >
      <Plane size={160} className="absolute -right-10 -bottom-10 rotate-45 opacity-10" />
      <div className="flex items-start justify-between">
        <div>
          <p className="text-[11px] font-bold tracking-[0.25em] uppercase opacity-80">VoiceOps Miles</p>
          <p className="text-2xl font-extrabold">{look.label}</p>
        </div>
        <Plane size={26} className="-rotate-45" />
      </div>
      <div className="absolute inset-x-6 bottom-6">
        <p className="font-[family-name:var(--font-mono)] tracking-[0.2em] opacity-90">
          {(profile.customer_id ?? '').replace(/-/g, '').slice(0, 12).toUpperCase().match(/.{1,4}/g)?.join(' ')}
        </p>
        <div className="mt-2 flex items-end justify-between gap-3">
          <div>
            <p className="text-[10px] tracking-wider uppercase opacity-70">Member</p>
            <p className="font-bold">{profile.full_name}</p>
          </div>
          <div className="text-right">
            <p className="text-[10px] tracking-wider uppercase opacity-70">Since</p>
            <p className="font-bold">{profile.customer_since ? new Date(profile.customer_since).getFullYear() : '—'}</p>
          </div>
        </div>
      </div>
      <p className="absolute inset-x-6 top-[42%] text-[12px] opacity-85">{look.perks}</p>
    </motion.div>
  );
}

export function ProfilePage() {
  const toast = useToast();
  const { setChoice } = useTheme();
  const { data, error } = useLoad(() => api.me(), []);
  // On the public demo every login is shared: name, phone and password are
  // locked (the API refuses them too), preferences still save.
  const locked = Boolean(useMeta()?.demo_mode);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [name, setName] = useState('');
  const [phone, setPhone] = useState('');
  const [prefs, setPrefs] = useState<Preferences>({});
  const [saving, setSaving] = useState(false);
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [changing, setChanging] = useState(false);

  useEffect(() => {
    if (!data) return;
    setProfile(data.profile);
    setName(data.profile.full_name);
    setPhone(data.profile.phone ?? '');
    setPrefs(data.profile.preferences ?? {});
  }, [data]);

  if (error) return <ErrorNote message={error} />;
  if (!profile) return <Skeleton rows={3} className="h-48" />;
  const customer = Boolean(profile.customer_id);

  async function save() {
    if (!profile) return;
    setSaving(true);
    try {
      const patch = {
        ...(name.trim() !== profile.full_name ? { full_name: name.trim() } : {}),
        ...(customer && phone.trim() && phone.trim() !== profile.phone ? { phone: phone.replace(/\s+/g, '') } : {}),
        preferences: prefs,
      };
      const { profile: updated } = await api.updateMe(patch);
      setProfile(updated);
      // Keep the name in the header in step without signing in again.
      const user = tokens.getUser();
      const token = tokens.get();
      if (user && token) tokens.set(token, { ...user, name: updated.full_name });
      if (prefs.theme) setChoice(prefs.theme as ThemeChoice);
      toast('ok', 'Saved', 'Your profile is up to date.');
    } catch (caught) {
      toast('bad', 'Could not save', (caught as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function changePassword() {
    setChanging(true);
    try {
      await api.changePassword(current, next);
      setCurrent('');
      setNext('');
      toast('ok', 'Password changed', 'Use the new one next time you sign in.');
    } catch (caught) {
      toast('bad', 'Password not changed', (caught as Error).message);
    } finally {
      setChanging(false);
    }
  }

  const set = <K extends keyof Preferences>(key: K, value: Preferences[K]) => setPrefs((p) => ({ ...p, [key]: value }));

  return (
    <div>
      <PageHeader eyebrow="Account" title="Profile & settings" subtitle="How we know you, how we reach you, and how the portal looks." />
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1fr)_380px]">
        <div className="space-y-5">
          <Card className="p-6">
            <SectionTitle title="About you" icon={UserRound} />
            <div className="mb-5 flex items-center gap-4">
              <Avatar name={name || profile.full_name} size={64} />
              <div>
                <p className="text-lg font-bold">{profile.full_name}</p>
                <p className="flex items-center gap-1.5 text-[13px] text-[var(--color-muted)]"><Mail size={13} /> {profile.email}</p>
                <div className="mt-1.5 flex gap-1.5"><Badge value={profile.role} />{profile.tier && <Badge value={profile.tier} />}</div>
              </div>
            </div>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <Field label="Full name"><Input value={name} onChange={(e) => setName(e.target.value)} icon={UserRound} disabled={locked} /></Field>
              {customer && (
                <Field label="Phone number" hint="The agent recognises you by this number on a call.">
                  <Input value={phone} onChange={(e) => setPhone(e.target.value)} icon={Phone} placeholder="+919876543210" inputMode="tel" disabled={locked} />
                </Field>
              )}
            </div>
            {locked && (
              <p className="mt-3 text-[12px] text-[var(--color-muted)]">
                This is a shared demo account, so its name and phone can&apos;t be changed. Your travel preferences still save.
              </p>
            )}
          </Card>

          {customer && (
            <Card delay={0.05} className="p-6">
              <SectionTitle title="Travel preferences" subtitle="Used when the agent rebooks you" icon={Plane} />
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <Field label="Seat">
                  <Segmented value={prefs.seat ?? 'none'} onChange={(v) => set('seat', v)} options={[
                    { value: 'window', label: 'Window' }, { value: 'aisle', label: 'Aisle' }, { value: 'none', label: 'Any' },
                  ]} />
                </Field>
                <Field label="Meal">
                  <Select value={prefs.meal ?? 'none'} onChange={(e) => set('meal', e.target.value as Preferences['meal'])}>
                    <option value="none">No preference</option><option value="veg">Vegetarian</option>
                    <option value="non-veg">Non-vegetarian</option><option value="vegan">Vegan</option><option value="jain">Jain</option>
                  </Select>
                </Field>
                <Field label="Language">
                  <Segmented value={prefs.language ?? 'en'} onChange={(v) => set('language', v)} options={[
                    { value: 'en', label: 'English' }, { value: 'hi', label: 'हिन्दी' },
                  ]} />
                </Field>
              </div>
              <div className="mt-4 divide-y divide-[var(--color-line)] border-t border-[var(--color-line)] pt-2">
                <Switch label="Email me about changes to my trips" checked={prefs.notify_email ?? true} onChange={(v) => set('notify_email', v)} />
                <Switch label="Text me gate changes and delays" checked={prefs.notify_sms ?? true} onChange={(v) => set('notify_sms', v)} />
              </div>
            </Card>
          )}

          <Card delay={0.1} className="p-6">
            <SectionTitle title="Appearance" icon={Palette} />
            <Segmented value={prefs.theme ?? 'system'} onChange={(v) => { set('theme', v); setChoice(v); }} options={[
              { value: 'light', label: 'Light' }, { value: 'dark', label: 'Dark' }, { value: 'system', label: 'Match device' },
            ]} />
          </Card>

          <div className="flex justify-end">
            <Button size="lg" icon={Save} loading={saving} onClick={() => void save()}>Save changes</Button>
          </div>
        </div>

        <div className="space-y-5">
          {customer && <MemberCard profile={profile} />}
          <Card delay={0.1} className="p-6">
            <SectionTitle title="Password" icon={KeyRound} />
            {locked ? (
              <p className="text-[13px] text-[var(--color-muted)]">
                Demo accounts share one password (<span className="font-semibold text-[var(--color-ink)]">voiceops123</span>),
                so it can&apos;t be changed here.
              </p>
            ) : (
            <div className="space-y-3">
              <Field label="Current password"><Input type="password" value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" /></Field>
              <Field label="New password" hint="At least 8 characters"><Input type="password" value={next} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" /></Field>
              <Button className="w-full" variant="secondary" icon={ShieldCheck} loading={changing} disabled={!current || next.length < 8} onClick={() => void changePassword()}>
                Change password
              </Button>
            </div>
            )}
          </Card>
          <Card delay={0.15} className="p-6">
            <SectionTitle title="Account" icon={Settings2} />
            <dl className="space-y-2 text-[13px]">
              <div className="flex justify-between"><dt className="text-[var(--color-muted)]">Created</dt><dd className="font-semibold">{when(profile.created_at, true)}</dd></div>
              <div className="flex justify-between"><dt className="text-[var(--color-muted)]">Last sign-in</dt><dd className="font-semibold">{when(profile.last_login_at, true)}</dd></div>
              <div className="flex justify-between"><dt className="text-[var(--color-muted)]">Permissions</dt><dd className="font-semibold">{profile.permissions.length}</dd></div>
            </dl>
          </Card>
        </div>
      </div>
    </div>
  );
}
