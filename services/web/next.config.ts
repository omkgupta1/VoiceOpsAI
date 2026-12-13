import type { NextConfig } from 'next';

const config: NextConfig = {
  // Production images ship only the traced server files plus the handful of
  // node_modules they actually import (~150MB instead of ~600MB). No effect
  // on `next dev`.
  output: 'standalone',
  // No `x-powered-by: Next.js` header: it only tells a visitor what to probe.
  poweredByHeader: false,
  // The dashboard talks only to the platform API, which is the only public
  // entry point (ADR: the AI service stays internal).
  env: {
    NEXT_PUBLIC_API_URL: process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:3000',
  },
};

export default config;
