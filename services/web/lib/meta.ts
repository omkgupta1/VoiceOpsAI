'use client';

/**
 * Whether this deployment is the public demo, fetched once per page load and
 * shared by every component that asks (banner, admin reset button, profile).
 *
 * Fetched at runtime rather than baked in at build time, so one web image
 * behaves correctly wherever it runs: the API decides (DEMO_MODE).
 */
import { useEffect, useState } from 'react';
import { api, type Meta } from './api';

let cached: Promise<Meta | null> | null = null;

function load(): Promise<Meta | null> {
  // A failure means "not the demo": nothing extra is shown, nothing breaks.
  cached ??= api.meta().catch(() => null);
  return cached;
}

export function useMeta(): Meta | null {
  const [meta, setMeta] = useState<Meta | null>(null);
  useEffect(() => {
    let live = true;
    void load().then((value) => { if (live) setMeta(value); });
    return () => { live = false; };
  }, []);
  return meta;
}

/** "3:00 IST" */
export function resetTime(meta: Meta): string {
  return `${meta.demo_reset_hour_ist}:00 IST`;
}
