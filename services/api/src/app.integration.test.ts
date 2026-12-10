/**
 * The API, driven through its real request lifecycle.
 *
 * `app.inject()` runs a request through auth, RBAC, routing and the error
 * handler in-process — no port, no server to race against. Testing an HTTP API
 * by starting a server and hoping to connect in time is the usual source of
 * flaky CI.
 *
 * Needs Postgres and Redis (seeded). CI provides both as service containers;
 * locally, `make up && make migrate && make seed`.
 */
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import type { FastifyInstance } from 'fastify';
import { buildApp } from './app.js';
import { pool } from './lib/db.js';
import { redis } from './lib/queue.js';

let app: FastifyInstance;

/** Signing in for real, rather than minting a token, tests the thing users do. */
async function get(url: string, email: string) {
  return app.inject({
    method: 'GET', url, headers: { authorization: `Bearer ${await tokenFor(email)}` },
  });
}

async function tokenFor(email: string): Promise<string> {
  const response = await app.inject({
    method: 'POST',
    url: '/api/auth/login',
    payload: { email, password: 'voiceops123' },
  });
  expect(response.statusCode, `login failed for ${email}: ${response.body}`).toBe(200);
  return response.json().token;
}

beforeAll(async () => {
  app = await buildApp();
});

afterAll(async () => {
  await app.close();
  await pool.end();
  redis.disconnect();
});

describe('health', () => {
  it('reports both datastores', async () => {
    const body = (await app.inject({ method: 'GET', url: '/health' })).json();

    expect(body.status).toBe('ok');
    expect(body.database).toBe('up');
    expect(body.queue).toBeTypeOf('object');
  });
});

describe('authentication', () => {
  it('issues a token with the role and its permissions', async () => {
    const response = await app.inject({
      method: 'POST',
      url: '/api/auth/login',
      payload: { email: 'supervisor@voiceops.ai', password: 'voiceops123' },
    });

    expect(response.statusCode).toBe(200);
    const body = response.json();
    expect(body.token).toBeTruthy();
    expect(body.user.role).toBe('SUPERVISOR');
    expect(body.user.permissions).toContain('tickets:work');
    expect(body.user.permissions).not.toContain('jobs:retry');
  });

  it('refuses a wrong password without saying which half was wrong', async () => {
    const response = await app.inject({
      method: 'POST',
      url: '/api/auth/login',
      payload: { email: 'supervisor@voiceops.ai', password: 'not-the-password' },
    });

    expect(response.statusCode).toBe(401);
    // Naming the wrong half turns a login form into an account enumerator.
    // The generic message ("email or password is incorrect") is what we want,
    // so the assertion has to name the leaks rather than match a substring of
    // the good message — which the first version of this test did, and failed.
    const message = response.json().error.message.toLowerCase();
    expect(message).not.toContain('no such user');
    expect(message).not.toContain('unknown email');
    expect(message).not.toContain('wrong password');
    expect(message).toContain('email or password');
  });

  it('refuses an unknown account with the same status as a wrong password', async () => {
    const response = await app.inject({
      method: 'POST',
      url: '/api/auth/login',
      payload: { email: 'nobody@voiceops.ai', password: 'voiceops123' },
    });

    expect(response.statusCode).toBe(401);
  });

  it('rejects a request with no token', async () => {
    expect((await app.inject({ method: 'GET', url: '/api/calls' })).statusCode).toBe(401);
  });

  it('rejects a forged token', async () => {
    const response = await app.inject({
      method: 'GET',
      url: '/api/calls',
      headers: { authorization: 'Bearer not.a.real.token' },
    });

    expect(response.statusCode).toBe(401);
  });
});

describe('RBAC is enforced at the HTTP layer, not just in the table', () => {
  it('lets an admin read the queue', async () => {
    const response = await get('/api/jobs', 'admin@voiceops.ai');
    expect(response.statusCode).toBe(200);
    expect(response.json().jobs).toBeInstanceOf(Array);
  });

  it('refuses a supervisor the queue, refunds and the audit log', async () => {
    // The dashboard hides these; this asserts the API would refuse anyway.
    // A UI-only restriction is a suggestion.
    for (const url of ['/api/jobs', '/api/refunds', '/api/admin/audit']) {
      expect((await get(url, 'supervisor@voiceops.ai')).statusCode, url).toBe(403);
    }
  });

  it('lets a supervisor work escalations and read calls', async () => {
    expect((await get('/api/tickets', 'agent1@voiceops.ai')).statusCode).toBe(200);
    expect((await get('/api/calls', 'agent1@voiceops.ai')).statusCode).toBe(200);
  });

  it('refuses a customer every staff page', async () => {
    for (const url of ['/api/calls', '/api/tickets', '/api/customers', '/api/refunds', '/api/jobs']) {
      expect((await get(url, 'imran.khan@example.com')).statusCode, url).toBe(403);
    }
  });
});

describe('a customer sees only their own things', () => {
  it('lists exactly their own trips', async () => {
    const response = await get('/api/me/trips', 'imran.khan@example.com');
    expect(response.statusCode).toBe(200);
    const trips = response.json().trips as { pnr: string }[];
    const own = await pool.query(
      `SELECT b.pnr FROM bookings b JOIN customers c ON c.id = b.customer_id
        WHERE c.email = 'imran.khan@example.com'`,
    );
    expect(trips.map((t) => t.pnr).sort()).toEqual(own.rows.map((r) => r.pnr).sort());
    expect(trips.length).toBeGreaterThan(0);
  });

  it("can't open someone else's call", async () => {
    const theirs = await pool.query(
      `SELECT c.id FROM calls c JOIN customers cu ON cu.id = c.customer_id
        WHERE cu.email <> 'imran.khan@example.com' LIMIT 1`,
    );
    expect(theirs.rows.length).toBe(1);
    const response = await get(`/api/me/calls/${theirs.rows[0].id}`, 'imran.khan@example.com');
    expect(response.statusCode).toBe(404); // not 403: ids can't be probed
  });

  it("can't change fields that aren't theirs to change", async () => {
    const response = await app.inject({
      method: 'PATCH', url: '/api/me',
      headers: { authorization: `Bearer ${await tokenFor('imran.khan@example.com')}` },
      payload: { role: 'ADMIN' },
    });
    expect(response.statusCode).toBe(400);
  });

  it('carries the customer in the login, and staff carry none', async () => {
    const login = async (email: string) => (await app.inject({
      method: 'POST', url: '/api/auth/login', payload: { email, password: 'voiceops123' },
    })).json().user;
    expect((await login('imran.khan@example.com')).customerId).toMatch(/^[0-9a-f-]{36}$/);
    expect((await login('admin@voiceops.ai')).customerId).toBeNull();
  });
});

describe('refund decisions', () => {
  it('can only be made once', async () => {
    const pending = await pool.query(
      `SELECT id FROM refunds WHERE status IN ('PENDING', 'PROCESSING') LIMIT 1`);
    expect(pending.rows.length).toBe(1);
    const decide = async () => app.inject({
      method: 'POST', url: `/api/refunds/${pending.rows[0].id}/approve`,
      headers: { authorization: `Bearer ${await tokenFor('admin@voiceops.ai')}` },
      payload: { note: 'integration test' },
    });
    expect((await decide()).statusCode).toBe(200);
    expect((await decide()).statusCode).toBe(409);
    const logged = await pool.query(
      `SELECT 1 FROM audit_log WHERE action = 'refund.approved' AND details->>'note' = 'integration test'`);
    expect(logged.rows.length).toBeGreaterThan(0);
  });
});

describe('the error envelope', () => {
  it('is the same shape for a 404 as for anything else', async () => {
    const body = (await app.inject({ method: 'GET', url: '/nope' })).json();

    expect(body.error).toMatchObject({
      code: 'NOT_FOUND',
      retryable: false,
    });
    expect(body.error.message).toBeTypeOf('string');
  });

  it('marks a client error as not retryable', async () => {
    const response = await app.inject({
      method: 'GET',
      url: '/api/calls/not-a-uuid',
      headers: { authorization: `Bearer ${await tokenFor('supervisor@voiceops.ai')}` },
    });

    // Found by this test: the raw param went straight into `WHERE id = $1`
    // against a uuid column, so Postgres threw and it left as a 500 marked
    // RETRYABLE — a permanently malformed request that the retry engine would
    // then retry with backoff until the attempt cap ran out.
    expect(response.statusCode).toBe(400);
    expect(response.json().error.code).toBe('INVALID_IDENTIFIER');
    expect(response.json().error.retryable).toBe(false);
  });

  it('rejects a malformed job id the same way', async () => {
    const response = await app.inject({
      method: 'GET',
      url: '/api/jobs/not-a-uuid',
      headers: { authorization: `Bearer ${await tokenFor('admin@voiceops.ai')}` },
    });

    expect(response.statusCode).toBe(400);
    expect(response.json().error.retryable).toBe(false);
  });
});

describe('observability', () => {
  it('serves Prometheus metrics', async () => {
    const response = await app.inject({ method: 'GET', url: '/metrics' });

    expect(response.statusCode).toBe(200);
    expect(response.body).toContain('voiceops_api_requests_total');
  });

  it('does not fall over when there is no active span', async () => {
    // `inject` never opens a socket, so the HTTP instrumentation creates no
    // server span and there is no trace id to attach. That is a property of
    // in-process injection, not a bug — the header is asserted against a real
    // socket by `make test-trace`, which fails if it is missing.
    const response = await app.inject({ method: 'GET', url: '/health' });

    expect(response.statusCode).toBe(200);
    expect(response.headers['x-trace-id']).toBeUndefined();
  });
});
