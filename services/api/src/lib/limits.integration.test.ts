/**
 * The public demo's usage limits, against a real Redis.
 *
 * Each test uses its own random key, so runs never see each other's counters.
 */
import { randomUUID } from 'node:crypto';
import type { FastifyReply } from 'fastify';
import { afterAll, describe, expect, it } from 'vitest';
import { hit, limited } from './limits.js';
import { redis } from './queue.js';

afterAll(() => redis.disconnect());

/** Just enough of a Fastify reply to see what `limited` sent. */
function fakeReply() {
  const sent: { status?: number; headers: Record<string, string>; body?: unknown } = { headers: {} };
  const reply = {
    code(status: number) { sent.status = status; return reply; },
    header(name: string, value: string) { sent.headers[name] = value; return reply; },
    send(body: unknown) { sent.body = body; return reply; },
  };
  return { reply: reply as unknown as FastifyReply, sent };
}

describe('usage limits', () => {
  it('allows up to the limit, then refuses', async () => {
    const key = `test:${randomUUID()}`;
    const results = [];
    for (let i = 0; i < 4; i += 1) results.push(await hit(key, 3, 60));
    expect(results.map((r) => r.allowed)).toEqual([true, true, true, false]);
    expect(results[3]?.retryAfterSec).toBeGreaterThan(0);
    expect(results[3]?.retryAfterSec).toBeLessThanOrEqual(60);
  });

  it('counts each key separately', async () => {
    const a = `test:${randomUUID()}`;
    const b = `test:${randomUUID()}`;
    await hit(a, 1, 60);
    expect((await hit(a, 1, 60)).allowed).toBe(false);
    expect((await hit(b, 1, 60)).allowed).toBe(true);
  });

  it('answers 429 in the standard error envelope, with Retry-After', async () => {
    const key = `test:${randomUUID()}`;
    const first = fakeReply();
    expect(await limited(first.reply, key, 1, 3600, 'messages')).toBe(false);
    const second = fakeReply();
    expect(await limited(second.reply, key, 1, 3600, 'messages')).toBe(true);
    expect(second.sent.status).toBe(429);
    expect(Number(second.sent.headers['retry-after'])).toBeGreaterThan(0);
    expect(second.sent.body).toMatchObject({
      error: { code: 'RATE_LIMITED', retryable: true },
    });
    expect(JSON.stringify(second.sent.body)).toContain('1 messages an hour');
  });

  it('is off when no limit is configured', async () => {
    const key = `test:${randomUUID()}`;
    for (let i = 0; i < 20; i += 1) {
      const { reply } = fakeReply();
      expect(await limited(reply, key, 0, 60, 'anything')).toBe(false);
    }
  });
});
