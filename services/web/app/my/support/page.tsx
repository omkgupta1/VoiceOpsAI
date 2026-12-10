'use client';

import { useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import { SupportPanel } from '@/components/support';
import { PageHeader } from '@/components/ui';

export default function MySupport() {
  const router = useRouter();
  // ?pnr=… when the customer came from a trip's "Talk to the agent". Read in an
  // effect (not useSearchParams) so the page can still be prerendered.
  const [pnr, setPnr] = useState<string | null>(null);
  useEffect(() => {
    setPnr(new URLSearchParams(window.location.search).get('pnr'));
  }, []);

  return (
    <div>
      <PageHeader eyebrow="24 × 7" title="Talk to us"
        subtitle="Ask about your flights, cancel or change a booking, or check a refund. The agent only sees your bookings, and passes you to a person when it can't help." />
      <SupportPanel
        role="USER"
        historyHref={(id) => `/my/history/${id}`}
        focusPnr={pnr}
        onClearFocus={() => { setPnr(null); router.replace('/my/support'); }}
      />
    </div>
  );
}
