'use client';

import { useCallback, useEffect, useRef, useState, type DependencyList } from 'react';

/**
 * Load something from the API, with loading and error state, optionally
 * polling. Every page needs exactly this, so it lives in one place.
 *
 * `reload()` refetches without blanking what is on screen, so a refresh after
 * an action doesn't flash skeletons.
 */
export function useLoad<T>(
  fetcher: () => Promise<T>,
  deps: DependencyList,
  pollMs?: number,
): { data: T | null; error: string | null; loading: boolean; reload: () => Promise<void> } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const latest = useRef(fetcher);
  latest.current = fetcher;

  const reload = useCallback(async () => {
    try {
      setData(await latest.current());
      setError(null);
    } catch (caught) {
      setError((caught as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    setLoading(true);
    void reload();
    if (!pollMs) return;
    const timer = setInterval(() => void reload(), pollMs);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, pollMs, reload]);

  return { data, error, loading, reload };
}

export const num = (value: number | string | null | undefined): number => Number(value ?? 0);
