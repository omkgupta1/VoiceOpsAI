'use client';

import {
  AlertOctagon, BadgeIndianRupee, FileClock, Headphones, Inbox, Layers, LayoutDashboard, PhoneCall, ShieldCheck,
  UserRound, Users, Waypoints,
} from 'lucide-react';
import type { ReactNode } from 'react';
import { num, useLoad } from '@/components/data';
import { AppShell } from '@/components/shell';
import { api, tokens } from '@/lib/api';

export default function AdminLayout({ children }: { children: ReactNode }) {
  const { data } = useLoad(
    () => (tokens.getUser()?.role === 'ADMIN' ? api.overview() : Promise.resolve(null)),
    [], 15000,
  );
  const o = data?.overview;
  return (
    <AppShell
      role="ADMIN"
      groups={[
        { items: [{ href: '/admin', label: 'Overview', icon: LayoutDashboard, exact: true }] },
        { title: 'Operations', items: [
          { href: '/admin/refunds', label: 'Refunds', icon: BadgeIndianRupee, badge: o ? num(o.refunds_pending) : null },
          { href: '/admin/escalations', label: 'Escalations', icon: Inbox, badge: o ? num(o.tickets_open) : null },
          { href: '/admin/customers', label: 'Customers & bookings', icon: Users },
          { href: '/admin/calls', label: 'Call log', icon: PhoneCall },
        ] },
        { title: 'Logs', items: [
          { href: '/admin/audit', label: 'Audit log', icon: FileClock },
          { href: '/admin/traces', label: 'Traces', icon: Waypoints },
          { href: '/admin/queue', label: 'Job queue', icon: Layers, badge: o ? num(o.jobs_dead) : null },
          { href: '/admin/failures', label: 'Failures', icon: AlertOctagon },
        ] },
        { title: 'Settings', items: [
          { href: '/admin/users', label: 'Users & roles', icon: ShieldCheck },
          { href: '/admin/support', label: 'Support console', icon: Headphones },
          { href: '/admin/profile', label: 'Profile', icon: UserRound },
        ] },
      ]}
    >
      {children}
    </AppShell>
  );
}
