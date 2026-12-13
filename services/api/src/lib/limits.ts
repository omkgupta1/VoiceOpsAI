/**
 * Usage limits for the public demo, counted in Redis.
 *
 * Fixed windows (one counter per key per window), not sliding ones: a visitor
 * could squeeze in up to twice the limit across a window boundary, and for
 * "don't let one person burn the shared Groq quota" that's fine. In exchange
 * it's two Redis commands per request and trivially explainable in the 429.
 *
 * Counters live in Redis rather than process memory so a limit holds across
 * API restarts (and across replicas, if there were more than one).
 */
import type { FastifyReply } from 'fastify';
import { config } from '../config.js';
import { redis } from './queue.js';

export interface Hit {
  allowed: boolean;
  count: number;
  retryAfterSec: number;
}

export async function hit(key: string, limit: number, windowSec: number): Promise<Hit> {
  const now = Math.floor(Date.now() / 1000);
  const window = Math.floor(now / windowSec);
  const redisKey = `${config.queueNamespace}:limit:${key}:${window}`;
  const retryAfterSec = (window + 1) * windowSec - now;
  try {
    const results = await redis.multi().incr(redisKey).expire(redisKey, windowSec + 5).exec();
    const count = Number(results?.[0]?.[1] ?? 0);
    return { allowed: count <= limit, count, retryAfterSec };
  } catch {
    // Redis down: let the request through. A limit exists to protect a quota,
    // and refusing every login because the counter is unavailable would turn a
    // Redis blip into a full outage.
    return { allowed: true, count: 0, retryAfterSec: 0 };
  }
}

function inWords(seconds: number): string {
  if (seconds < 90) return `${Math.max(1, seconds)} seconds`;
  return `${Math.ceil(seconds / 60)} minutes`;
}

/**
 * Count one use of `key`. Returns true (and has already replied 429) when the
 * caller is over the limit, so routes read as `if (await limited(...)) return;`.
 */
export async function limited(
  reply: FastifyReply,
  key: string,
  limit: number,
  windowSec: number,
  what: string,
): Promise<boolean> {
  if (limit <= 0) return false; // not configured: no limit
  const result = await hit(key, limit, windowSec);
  if (result.allowed) return false;
  const per = windowSec === 3600 ? 'an hour' : windowSec === 60 ? 'a minute' : `per ${windowSec}s`;
  reply
    .code(429)
    .header('retry-after', String(result.retryAfterSec))
    .send({
      error: {
        code: 'RATE_LIMITED',
        message: `You've reached the demo limit of ${limit} ${what} ${per}. `
          + `Try again in ${inWords(result.retryAfterSec)}.`,
        retryable: true,
      },
    });
  return true;
}
