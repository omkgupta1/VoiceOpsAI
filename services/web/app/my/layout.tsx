'use client';

import { BadgeIndianRupee, Headphones, History, Home, Plane, UserRound } from 'lucide-react';
import type { ReactNode } from 'react';
import { AppShell } from '@/components/shell';

export default function MyLayout({ children }: { children: ReactNode }) {
  return (
    <AppShell
      role="USER"
      groups={[
        { items: [
          { href: '/my', label: 'Home', icon: Home, exact: true },
          { href: '/my/trips', label: 'My trips', icon: Plane },
          { href: '/my/refunds', label: 'Refunds', icon: BadgeIndianRupee },
        ] },
        { title: 'Help', items: [
          { href: '/my/support', label: 'Talk to us', icon: Headphones },
          { href: '/my/history', label: 'Past conversations', icon: History },
          { href: '/my/profile', label: 'Profile', icon: UserRound },
        ] },
      ]}
    >
      {children}
    </AppShell>
  );
}
