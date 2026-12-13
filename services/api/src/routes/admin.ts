/**
 * The admin console: money, bookings, people and the logs.
 */
import type { FastifyInstance, FastifyReply } from 'fastify';
import { z } from 'zod';
import { requires, type TokenPayload } from '../auth/plugin.js';
import { ROLES } from '../auth/rbac.js';
import { config } from '../config.js';
import { audit } from '../lib/audit.js';
import { query, queryOne } from '../lib/db.js';
import { rejectIfNotUuid } from '../lib/ids.js';
import { enqueue, redis } from '../lib/queue.js';

const Decision = z.object({ note: z.string().trim().max(500).optional() });

const UserUpdate = z.object({
  role: z.enum(ROLES).optional(),
  is_active: z.boolean().optional(),
}).strict();

function fail(reply: FastifyReply, status: number, code: string, message: string) {
  return reply.code(status).send({ error: { code, message, retryable: status >= 500 } });
}

export async function adminRoutes(app: FastifyInstance): Promise<void> {
  // ---------- Overview ----------

  app.get('/api/admin/overview', { preHandler: requires('audit:read') }, async () => {
    const row = await queryOne(
      `SELECT
         (SELECT count(*) FROM refunds WHERE status IN ('PENDING', 'PROCESSING')) AS refunds_pending,
         (SELECT coalesce(sum(amount), 0) FROM refunds
           WHERE status IN ('PENDING', 'PROCESSING')) AS refunds_pending_amount,
         (SELECT count(*) FROM support_tickets
           WHERE status IN ('OPEN', 'IN_PROGRESS', 'WAITING')) AS tickets_open,
         (SELECT count(*) FROM calls WHERE started_at > now() - interval '24 hours') AS calls_24h,
         (SELECT count(*) FROM bookings WHERE status = 'CONFIRMED') AS bookings_confirmed,
         (SELECT count(*) FROM customers) AS customers,
         (SELECT count(*) FROM jobs WHERE status = 'DEAD_LETTER') AS jobs_dead,
         (SELECT count(*) FROM audit_log WHERE at > now() - interval '24 hours') AS audit_24h`,
    );
    return { overview: row };
  });

  // ---------- Refunds: every one waits for an admin ----------

  app.get('/api/refunds', { preHandler: requires('refunds:decide') }, async (request) => {
    const status = String((request.query as { status?: string }).status ?? '');
    const refunds = await query(
      `SELECT r.id, r.reference, r.amount, r.currency, r.status, r.requested_at,
              r.processed_at, r.decision_note, d.full_name AS decided_by,
              b.pnr, b.cabin, f.flight_number, f.origin, f.destination, f.scheduled_departure,
              cu.id AS customer_id, cu.full_name AS customer_name, cu.tier AS customer_tier
         FROM refunds r
         JOIN bookings b ON b.id = r.booking_id
         JOIN flights f ON f.id = b.flight_id
         JOIN customers cu ON cu.id = b.customer_id
         LEFT JOIN users d ON d.id = r.decided_by
        WHERE $1 = '' OR r.status::text = $1
        ORDER BY (r.status IN ('PENDING', 'PROCESSING')) DESC, r.requested_at DESC
        LIMIT 200`,
      [status],
    );
    return { refunds };
  });

  for (const decision of ['approve', 'reject'] as const) {
    app.post(`/api/refunds/:id/${decision}`, { preHandler: requires('refunds:decide') },
      async (request, reply) => {
        const user = request.user as TokenPayload;
        const { id } = request.params as { id: string };
        if (rejectIfNotUuid(id, 'id', reply)) return;
        const parsed = Decision.safeParse(request.body ?? {});
        if (!parsed.success) return fail(reply, 400, 'INVALID_BODY', 'note must be text');
        if (decision === 'reject' && !parsed.data.note) {
          return fail(reply, 400, 'INVALID_BODY', 'Say why the refund is rejected');
        }
        // Only an undecided refund can be decided; a double click is a no-op 409.
        const updated = await queryOne(
          `UPDATE refunds
              SET status = $2::refund_status, processed_at = now(), decided_by = $3,
                  decision_note = $4
            WHERE id = $1 AND status IN ('PENDING', 'PROCESSING')
            RETURNING id, reference, amount, currency, status`,
          [id, decision === 'approve' ? 'COMPLETED' : 'REJECTED', user.sub,
            parsed.data.note ?? null],
        );
        if (!updated) {
          const exists = await queryOne('SELECT status FROM refunds WHERE id = $1', [id]);
          return exists
            ? fail(reply, 409, 'REFUND_ALREADY_DECIDED', `This refund is already ${exists.status}`)
            : fail(reply, 404, 'REFUND_NOT_FOUND', 'No such refund');
        }
        await audit(request, decision === 'approve' ? 'refund.approved' : 'refund.rejected',
          { type: 'refund', id: updated.reference },
          { amount: updated.amount, currency: updated.currency, note: parsed.data.note });
        return { refund: updated };
      });
  }

  // ---------- Bookings: admins can cancel any, under the same rules ----------

  app.post('/api/bookings/:pnr/cancel', { preHandler: requires('bookings:cancel') },
    async (request, reply) => {
      const { pnr } = request.params as { pnr: string };
      if (!/^[A-Za-z0-9]{6}$/.test(pnr)) return fail(reply, 400, 'INVALID_PNR', 'Not a booking reference');
      // Through the flight service, so the cut-off before departure and the
      // refund rules are the same ones the agent is held to.
      let response: Response;
      try {
        response = await fetch(`${config.flightApiUrl}/v1/bookings/${pnr.toUpperCase()}/cancel`, {
          method: 'POST', signal: AbortSignal.timeout(15_000),
        });
      } catch (error: unknown) {
        return fail(reply, 503, 'FLIGHT_SERVICE_UNAVAILABLE', (error as Error).message);
      }
      const body = await response.json().catch(() => ({}));
      if (response.ok) {
        await audit(request, 'booking.cancelled', { type: 'booking', id: pnr.toUpperCase() },
          { refund: (body as { refund?: unknown }).refund ?? null });
      }
      return reply.code(response.status).send(body);
    });

  // ---------- People ----------

  app.get('/api/admin/users', { preHandler: requires('users:manage') }, async () => {
    const users = await query(
      `SELECT u.id, u.email, u.full_name, u.role, u.is_active, u.last_login_at, u.created_at,
              cu.full_name AS customer_name, cu.tier,
              (SELECT count(*) FROM bookings b WHERE b.customer_id = u.customer_id) AS bookings
         FROM users u LEFT JOIN customers cu ON cu.id = u.customer_id
        ORDER BY CASE u.role WHEN 'ADMIN' THEN 0 WHEN 'SUPERVISOR' THEN 1 ELSE 2 END,
                 u.full_name`,
    );
    return { users };
  });

  app.patch('/api/admin/users/:id', { preHandler: requires('users:manage') }, async (request, reply) => {
    const user = request.user as TokenPayload;
    const { id } = request.params as { id: string };
    if (rejectIfNotUuid(id, 'id', reply)) return;
    const parsed = UserUpdate.safeParse(request.body);
    if (!parsed.success) return fail(reply, 400, 'INVALID_BODY', parsed.error.issues[0]?.message ?? 'Invalid');
    if (config.demoMode) {
      // On the public demo one visitor could otherwise deactivate the admin
      // login, or demote it, for everyone else.
      return fail(reply, 403, 'DEMO_ACCOUNT_LOCKED',
        "Roles and access can't be changed on the public demo; every login is shared.");
    }
    if (id === user.sub) {
      // Locking yourself out (or demoting the last admin) is one click away otherwise.
      return fail(reply, 409, 'CANNOT_CHANGE_SELF', "You can't change your own role or status");
    }
    const target = await queryOne<{ customer_id: string | null }>(
      'SELECT customer_id FROM users WHERE id = $1', [id]);
    if (!target) return fail(reply, 404, 'USER_NOT_FOUND', 'No such user');
    if (parsed.data.role && (parsed.data.role === 'USER') !== Boolean(target.customer_id)) {
      // A customer login without a customer (or staff with one) would break scoping.
      return fail(reply, 409, 'ROLE_MISMATCH',
        'Customer logins stay customers, and staff logins stay staff');
    }
    const updated = await queryOne(
      `UPDATE users SET role = coalesce($2::user_role, role), is_active = coalesce($3, is_active)
        WHERE id = $1 RETURNING id, email, role, is_active`,
      [id, parsed.data.role ?? null, parsed.data.is_active ?? null],
    );
    await audit(request, 'user.updated', { type: 'user', id }, parsed.data);
    return { user: updated };
  });

  // ---------- The public demo: put the data back ----------
  //
  // The same job the worker runs nightly (scripts/demo_reset.py), on demand.
  // One reset per 10 minutes across everyone: every visitor can be an admin,
  // and a reset wipes what the others are in the middle of.

  app.post('/api/admin/demo/reset', { preHandler: requires('users:manage') }, async (request, reply) => {
    if (!config.demoMode) {
      return fail(reply, 409, 'NOT_A_DEMO', 'Demo reset is only available on the public demo');
    }
    const user = request.user as TokenPayload;
    const cooldown = `${config.queueNamespace}:demo-reset:cooldown`;
    const claimed = await redis.set(cooldown, user.email, 'EX', 600, 'NX');
    if (!claimed) {
      const wait = Math.max(1, Math.ceil((await redis.ttl(cooldown)) / 60));
      return reply.code(429).header('retry-after', String(wait * 60)).send({ error: {
        code: 'RATE_LIMITED',
        message: `The demo was reset recently. You can reset it again in ${wait} minute${wait === 1 ? '' : 's'}.`,
        retryable: true,
      } });
    }
    const { job } = await enqueue({
      jobType: 'reset_demo',
      priority: 'HIGH',
      maxAttempts: 2,
      payload: { requested_by: user.email },
    });
    await audit(request, 'demo.reset_requested', { type: 'job', id: job.id });
    return reply.code(202).send({ job_id: job.id });
  });

  // ---------- Logs: the audit trail and distributed traces ----------

  app.get('/api/admin/audit', { preHandler: requires('audit:read') }, async (request) => {
    const { action = '', source = '', q = '', limit = '100' } =
      request.query as Record<string, string | undefined>;
    const entries = await query(
      `SELECT id, at, actor_email, actor_role, action, target_type, target_id, details,
              source, ip
         FROM audit_log
        WHERE ($1 = '' OR action LIKE $1 || '%')
          AND ($2 = '' OR source = $2)
          AND ($3 = '' OR actor_email ILIKE '%' || $3 || '%' OR target_id ILIKE '%' || $3 || '%')
        ORDER BY at DESC LIMIT $4`,
      [action, source, q, Math.min(Math.max(Number(limit) || 100, 1), 500)],
    );
    return { entries };
  });

  // Jaeger's own API, proxied: the admin sees traces without Jaeger being
  // exposed, and only through a login that carries `audit:read`.
  app.get('/api/admin/traces', { preHandler: requires('audit:read') }, async (request, reply) => {
    const { service = 'api', limit = '30', lookback = '1h', operation = '' } =
      request.query as Record<string, string | undefined>;
    if (!/^[a-z-]{1,40}$/.test(service) || !/^\d{1,3}[mhd]$/.test(lookback)) {
      return fail(reply, 400, 'INVALID_QUERY', 'Bad service or lookback');
    }
    const params = new URLSearchParams({ service, limit: String(Math.min(Number(limit) || 30, 100)),
      lookback, ...(operation ? { operation } : {}) });
    try {
      const response = await fetch(`${config.jaegerUrl}/api/traces?${params}`,
        { signal: AbortSignal.timeout(10_000) });
      const body = await response.json() as { data?: JaegerTrace[] };
      return { traces: (body.data ?? []).map(summarise) };
    } catch (error: unknown) {
      return fail(reply, 503, 'TRACING_UNAVAILABLE', `Jaeger: ${(error as Error).message}`);
    }
  });

  app.get('/api/admin/traces/:id', { preHandler: requires('audit:read') }, async (request, reply) => {
    const { id } = request.params as { id: string };
    if (!/^[0-9a-f]{16,32}$/.test(id)) return fail(reply, 400, 'INVALID_ID', 'Not a trace id');
    try {
      const response = await fetch(`${config.jaegerUrl}/api/traces/${id}`,
        { signal: AbortSignal.timeout(10_000) });
      const body = await response.json() as { data?: JaegerTrace[] };
      const trace = body.data?.[0];
      if (!trace) return fail(reply, 404, 'TRACE_NOT_FOUND', 'No such trace (they expire)');
      return { trace: summarise(trace), spans: spans(trace) };
    } catch (error: unknown) {
      return fail(reply, 503, 'TRACING_UNAVAILABLE', `Jaeger: ${(error as Error).message}`);
    }
  });

  app.get('/api/admin/services', { preHandler: requires('audit:read') }, async (_request, reply) => {
    try {
      const response = await fetch(`${config.jaegerUrl}/api/services`,
        { signal: AbortSignal.timeout(5_000) });
      const body = await response.json() as { data?: string[] };
      return { services: (body.data ?? []).filter((s) => !s.startsWith('jaeger')).sort() };
    } catch (error: unknown) {
      return fail(reply, 503, 'TRACING_UNAVAILABLE', `Jaeger: ${(error as Error).message}`);
    }
  });
}

// ---------- Jaeger's trace format, reduced to what a person reads ----------

interface JaegerSpan {
  spanID: string;
  operationName: string;
  startTime: number;
  duration: number;
  processID: string;
  references?: { refType: string; spanID: string }[];
  tags?: { key: string; value: unknown }[];
}

interface JaegerTrace {
  traceID: string;
  spans: JaegerSpan[];
  processes: Record<string, { serviceName: string }>;
}

function summarise(trace: JaegerTrace) {
  const root = trace.spans.reduce((a, b) => (a.startTime <= b.startTime ? a : b));
  const end = Math.max(...trace.spans.map((s) => s.startTime + s.duration));
  const errored = trace.spans.some((s) => s.tags?.some(
    (t) => (t.key === 'error' && t.value === true) || (t.key === 'otel.status_code' && t.value === 'ERROR')));
  return {
    id: trace.traceID,
    root: describe(root),
    service: trace.processes[root.processID]?.serviceName,
    started_at: new Date(root.startTime / 1000).toISOString(),
    duration_ms: Math.round((end - root.startTime) / 1000),
    spans: trace.spans.length,
    services: [...new Set(Object.values(trace.processes).map((p) => p.serviceName))],
    error: errored,
  };
}

/** "POST /api/voice/turn" rather than Jaeger's bare "POST" for an HTTP span. */
function describe(span: JaegerSpan): string {
  const tag = (key: string) => span.tags?.find((t) => t.key === key)?.value;
  const route = tag('http.route') ?? tag('url.path') ?? tag('http.target');
  return route && !span.operationName.includes(String(route))
    ? `${span.operationName} ${String(route)}` : span.operationName;
}

function spans(trace: JaegerTrace) {
  const start = Math.min(...trace.spans.map((s) => s.startTime));
  return trace.spans
    .sort((a, b) => a.startTime - b.startTime)
    .map((s) => ({
      id: s.spanID,
      parent: s.references?.find((r) => r.refType === 'CHILD_OF')?.spanID ?? null,
      name: describe(s),
      service: trace.processes[s.processID]?.serviceName,
      offset_ms: Math.round((s.startTime - start) / 1000),
      duration_ms: Math.round(s.duration / 1000),
      error: Boolean(s.tags?.some((t) => (t.key === 'error' && t.value === true)
        || (t.key === 'otel.status_code' && t.value === 'ERROR'))),
    }));
}
