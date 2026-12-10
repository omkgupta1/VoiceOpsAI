/**
 * The supervisors' queue: conversations the agent handed to a person.
 *
 * A ticket is opened when the agent escalates (AI service) or a person does
 * (`POST /api/calls/:id/escalate`). Supervisors claim one, read the call and
 * the customer's bookings, and resolve it with a note the customer can see.
 */
import type { FastifyInstance } from 'fastify';
import { z } from 'zod';
import { requires, type TokenPayload } from '../auth/plugin.js';
import { audit } from '../lib/audit.js';
import { query, queryOne } from '../lib/db.js';
import { rejectIfNotUuid } from '../lib/ids.js';

const ListQuery = z.object({
  status: z.enum(['OPEN', 'IN_PROGRESS', 'WAITING', 'RESOLVED', 'CLOSED', 'ACTIVE']).optional(),
  mine: z.coerce.boolean().optional(),
});

const TICKET_SELECT = `
  SELECT t.id, t.reference, t.subject, t.description, t.status, t.priority, t.resolution,
         t.created_at, t.updated_at, t.resolved_at, t.call_id,
         t.assigned_to, s.full_name AS assignee,
         cu.id AS customer_id, cu.full_name AS customer_name, cu.phone AS customer_phone,
         cu.email AS customer_email, cu.tier AS customer_tier,
         c.channel, c.primary_intent, c.escalation_reason
    FROM support_tickets t
    LEFT JOIN users s ON s.id = t.assigned_to
    LEFT JOIN customers cu ON cu.id = t.customer_id
    LEFT JOIN calls c ON c.id = t.call_id`;

function notFound(reply: import('fastify').FastifyReply) {
  return reply.code(404).send({ error: {
    code: 'TICKET_NOT_FOUND', message: 'No such ticket', retryable: false } });
}

export async function ticketRoutes(app: FastifyInstance): Promise<void> {
  app.get('/api/tickets', { preHandler: requires('tickets:work') }, async (request, reply) => {
    const user = request.user as TokenPayload;
    const parsed = ListQuery.safeParse(request.query);
    if (!parsed.success) {
      return reply.code(400).send({ error: {
        code: 'INVALID_QUERY', message: parsed.error.message, retryable: false } });
    }
    const where: string[] = [];
    const params: unknown[] = [];
    if (parsed.data.status === 'ACTIVE') {
      where.push(`t.status IN ('OPEN', 'IN_PROGRESS', 'WAITING')`);
    } else if (parsed.data.status) {
      params.push(parsed.data.status); where.push(`t.status = $${params.length}`);
    }
    if (parsed.data.mine) { params.push(user.sub); where.push(`t.assigned_to = $${params.length}`); }
    const tickets = await query(
      `${TICKET_SELECT} ${where.length ? `WHERE ${where.join(' AND ')}` : ''}
        ORDER BY (t.status IN ('RESOLVED', 'CLOSED')),
                 CASE t.priority WHEN 'URGENT' THEN 0 WHEN 'HIGH' THEN 1
                                 WHEN 'MEDIUM' THEN 2 ELSE 3 END,
                 t.created_at DESC
        LIMIT 200`,
      params,
    );
    const counts = await query(
      `SELECT status, count(*) AS count FROM support_tickets GROUP BY status`);
    return { tickets, counts: Object.fromEntries(counts.map((c) => [c.status, c.count])) };
  });

  app.get('/api/tickets/:id', { preHandler: requires('tickets:work') }, async (request, reply) => {
    const { id } = request.params as { id: string };
    if (rejectIfNotUuid(id, 'id', reply)) return;
    const ticket = await queryOne(`${TICKET_SELECT} WHERE t.id = $1`, [id]);
    if (!ticket) return notFound(reply);
    const conversation = ticket.call_id ? await query(
      `SELECT turn_index, speaker, message, intent, tool_calls, created_at
         FROM conversations WHERE call_id = $1 ORDER BY turn_index`,
      [ticket.call_id],
    ) : [];
    const bookings = ticket.customer_id ? await query(
      `SELECT b.pnr, b.status, b.cabin, b.fare_amount, b.currency, f.flight_number,
              f.origin, f.destination, f.scheduled_departure, f.status AS flight_status,
              r.status AS refund_status
         FROM bookings b JOIN flights f ON f.id = b.flight_id
         LEFT JOIN LATERAL (SELECT status FROM refunds WHERE booking_id = b.id
                             ORDER BY requested_at DESC LIMIT 1) r ON true
        WHERE b.customer_id = $1 ORDER BY f.scheduled_departure DESC LIMIT 20`,
      [ticket.customer_id],
    ) : [];
    return { ticket, conversation, bookings };
  });

  async function transition(
    request: import('fastify').FastifyRequest,
    reply: import('fastify').FastifyReply,
    action: 'claim' | 'release' | 'resolve',
  ) {
    const user = request.user as TokenPayload;
    const { id } = request.params as { id: string };
    if (rejectIfNotUuid(id, 'id', reply)) return;
    const resolution = (request.body as { resolution?: unknown } | null)?.resolution;
    if (action === 'resolve' && (typeof resolution !== 'string' || resolution.trim().length < 3)) {
      return reply.code(400).send({ error: {
        code: 'INVALID_BODY', message: 'Say how it was resolved', retryable: false } });
    }
    const sql = {
      // Claiming someone else's ticket is allowed only if it's still unclaimed.
      claim: `UPDATE support_tickets SET assigned_to = $2, status = 'IN_PROGRESS'
               WHERE id = $1 AND status IN ('OPEN', 'WAITING')
                 AND (assigned_to IS NULL OR assigned_to = $2) RETURNING id`,
      release: `UPDATE support_tickets SET assigned_to = NULL, status = 'OPEN'
                 WHERE id = $1 AND assigned_to = $2 AND status = 'IN_PROGRESS' RETURNING id`,
      resolve: `UPDATE support_tickets SET status = 'RESOLVED', resolved_at = now(),
                       resolution = $3, assigned_to = coalesce(assigned_to, $2)
                 WHERE id = $1 AND status NOT IN ('RESOLVED', 'CLOSED')
                   AND (assigned_to IS NULL OR assigned_to = $2) RETURNING id, call_id`,
    }[action];
    const params = action === 'resolve' ? [id, user.sub, (resolution as string).trim()] : [id, user.sub];
    const updated = await queryOne<{ id: string; call_id?: string }>(sql, params);
    if (!updated) {
      const exists = await queryOne('SELECT 1 FROM support_tickets WHERE id = $1', [id]);
      if (!exists) return notFound(reply);
      return reply.code(409).send({ error: {
        code: 'TICKET_NOT_AVAILABLE',
        message: 'Someone else has it, or it is already closed',
        retryable: false } });
    }
    if (action === 'resolve' && updated.call_id) {
      await query(`UPDATE calls SET escalation_status = 'RESOLVED' WHERE id = $1`, [updated.call_id]);
    }
    await audit(request, `ticket.${action === 'claim' ? 'claimed' : action === 'release'
      ? 'released' : 'resolved'}`, { type: 'ticket', id },
    action === 'resolve' ? { resolution } : {});
    return { ticket: await queryOne(`${TICKET_SELECT} WHERE t.id = $1`, [id]) };
  }

  app.post('/api/tickets/:id/claim', { preHandler: requires('tickets:work') },
    (request, reply) => transition(request, reply, 'claim'));
  app.post('/api/tickets/:id/release', { preHandler: requires('tickets:work') },
    (request, reply) => transition(request, reply, 'release'));
  app.post('/api/tickets/:id/resolve', { preHandler: requires('tickets:work') },
    (request, reply) => transition(request, reply, 'resolve'));

  // ---------- Customer lookup (supervisors and admins) ----------

  app.get('/api/customers', { preHandler: requires('customers:read') }, async (request) => {
    const q = String((request.query as { q?: string }).q ?? '').trim();
    const customers = await query(
      `SELECT cu.id, cu.full_name, cu.phone, cu.email, cu.tier, cu.created_at,
              count(b.*) AS bookings,
              count(b.*) FILTER (WHERE b.status = 'CONFIRMED') AS upcoming,
              (SELECT count(*) FROM support_tickets t WHERE t.customer_id = cu.id
                 AND t.status IN ('OPEN', 'IN_PROGRESS', 'WAITING')) AS open_tickets
         FROM customers cu LEFT JOIN bookings b ON b.customer_id = cu.id
        WHERE $1 = '' OR cu.full_name ILIKE '%' || $1 || '%' OR cu.email ILIKE '%' || $1 || '%'
           OR cu.phone LIKE '%' || $1 || '%'
           OR EXISTS (SELECT 1 FROM bookings x WHERE x.customer_id = cu.id AND x.pnr = upper($1))
        GROUP BY cu.id ORDER BY cu.full_name LIMIT 100`,
      [q],
    );
    return { customers };
  });

  app.get('/api/customers/:id', { preHandler: requires('customers:read') }, async (request, reply) => {
    const { id } = request.params as { id: string };
    if (rejectIfNotUuid(id, 'id', reply)) return;
    const customer = await queryOne(
      `SELECT cu.*, u.email AS login_email, u.last_login_at
         FROM customers cu LEFT JOIN users u ON u.customer_id = cu.id WHERE cu.id = $1`, [id]);
    if (!customer) {
      return reply.code(404).send({ error: {
        code: 'CUSTOMER_NOT_FOUND', message: 'No such customer', retryable: false } });
    }
    const [bookings, calls, tickets] = await Promise.all([
      query(
        `SELECT b.pnr, b.status, b.cabin, b.seat, b.fare_amount, b.currency, b.is_refundable,
                f.flight_number, f.origin, f.destination, f.scheduled_departure,
                f.status AS flight_status, r.reference AS refund_reference,
                r.status AS refund_status, r.amount AS refund_amount
           FROM bookings b JOIN flights f ON f.id = b.flight_id
           LEFT JOIN LATERAL (SELECT * FROM refunds WHERE booking_id = b.id
                               ORDER BY requested_at DESC LIMIT 1) r ON true
          WHERE b.customer_id = $1 ORDER BY f.scheduled_departure DESC`, [id]),
      query(
        `SELECT id, status, channel, primary_intent, escalation_status, started_at
           FROM calls WHERE customer_id = $1 ORDER BY started_at DESC LIMIT 20`, [id]),
      query(
        `SELECT id, reference, subject, status, priority, created_at
           FROM support_tickets WHERE customer_id = $1 ORDER BY created_at DESC`, [id]),
    ]);
    return { customer, bookings, calls, tickets };
  });
}
