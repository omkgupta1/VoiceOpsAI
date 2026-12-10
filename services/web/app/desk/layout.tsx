'use client';

import { Headphones, Inbox, PhoneCall, UserRound, Users } from 'lucide-react';
import type { ReactNode } from 'react';
import { num, useLoad } from '@/components/data';
import { AppShell } from '@/components/shell';
import { api, tokens } from '@/lib/api';

export default function DeskLayout({ children }: { children: ReactNode }) {
  // The badge on "Queue": tickets nobody has claimed yet.
  const { data } = useLoad(
    () => (tokens.getUser()?.role === 'SUPERVISOR' ? api.tickets({ status: 'OPEN' }) : Promise.resolve(null)),
    [], 15000,
  );
  const open = data ? num(data.counts.OPEN) + num(data.counts.WAITING) : null;
  return (
    <AppShell
      role="SUPERVISOR"
      groups={[
        { title: 'Work', items: [
          { href: '/desk', label: 'Queue', icon: Inbox, exact: true, badge: open },
          { href: '/desk/customers', label: 'Customers', icon: Users },
          { href: '/desk/calls', label: 'Call log', icon: PhoneCall },
        ] },
        { title: 'Tools', items: [
          { href: '/desk/support', label: 'Support console', icon: Headphones },
          { href: '/desk/profile', label: 'Profile', icon: UserRound },
        ] },
      ]}
    >
      {children}
    </AppShell>
  );
}
