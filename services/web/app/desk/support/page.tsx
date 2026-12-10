'use client';

import { SupportPanel } from '@/components/support';
import { PageHeader } from '@/components/ui';

export default function Page() {
  return (
    <div>
      <PageHeader eyebrow="Talk to the agent" title="Support console" subtitle="Try the agent the way a customer would. Staff see every tool call, argument and timing." />
      <SupportPanel role="SUPERVISOR" historyHref={(id) => `/desk/calls/${id}`} />
    </div>
  );
}
