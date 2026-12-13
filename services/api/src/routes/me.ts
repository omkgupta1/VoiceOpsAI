/**
 * The signed-in person's own things: profile for everyone, trips for customers.
 *
 * Every query here is scoped by ids from the signed token (`sub`, `customerId`),
 * never by an id in the URL or body. There is no way to ask this file for
 * someone else's booking, because no route takes a customer id.
 */
import bcrypt from 'bcryptjs';
import type { FastifyInstance, FastifyReply } from 'fastify';
import { z } from 'zod';
import { requires, type TokenPayload } from '../auth/plugin.js';
import { ROLE_PERMISSIONS } from '../auth/rbac.js';
import { config } from '../config.js';
import { audit } from '../lib/audit.js';
import { query, queryOne } from '../lib/db.js';
import { rejectIfNotUuid } from '../lib/ids.js';

const Preferences = z.object({
  theme: z.enum(['light', 'dark', 'system']).optional(),
  seat: z.enum(['window', 'aisle', 'middle', 'none']).optional(),
  meal: z.enum(['veg', 'non-veg', 'vegan', 'jain', 'none']).optional(),
  language: z.enum(['en', 'hi']).optional(),
  notify_email: z.boolean().optional(),
  notify_sms: z.boolean().optional(),
}).strict();

const ProfileUpdate = z.object({
  full_name: z.string().trim().min(2).max(80).optional(),
  // Customers only: their contact number on the booking record.
  phone: z.string().trim().regex(/^\+[1-9]\d{7,14}$/, 'Use +<country code><number>').optional(),
  preferences: Preferences.optional(),
}).strict();

const PasswordChange = z.object({
  current: z.string().min(1),
  next: z.string().min(8, 'At least 8 characters').max(128),
});

function badRequest(reply: FastifyReply, message: string) {
  return reply.code(400).send({ error: { code: 'INVALID_BODY', message, retryable: false } });
}

/**
 * On the public demo every login is shared by every visitor. Anything that
 * would change the account for the next person (its password, the name staff
 * see, the phone number on file) is refused; preferences stay editable, and the
 * nightly reset puts those back too.
 */
function demoLocked(reply: FastifyReply, message: string) {
  return reply.code(403).send({ error: { code: 'DEMO_ACCOUNT_LOCKED', message, retryable: false } });
}

async function profile(user: TokenPayload) {
  const row = await queryOne(
    `SELECT u.id, u.email, u.full_name, u.role, u.preferences, u.last_login_at, u.created_at,
            c.id AS customer_id, c.phone, c.tier, c.created_at AS customer_since
       FROM users u LEFT JOIN customers c ON c.id = u.customer_id
      WHERE u.id = $1`,
    [user.sub],
  );
  return row && { ...row, permissions: ROLE_PERMISSIONS[user.role] };
}

export async function meRoutes(app: FastifyInstance): Promise<void> {
  // ---------- Profile: everyone ----------

  app.get('/api/me', { preHandler: requires('profile:update') }, async (request) => {
    return { profile: await profile(request.user as TokenPayload) };
  });

  app.patch('/api/me', { preHandler: requires('profile:update') }, async (request, reply) => {
    const user = request.user as TokenPayload;
    const parsed = ProfileUpdate.safeParse(request.body);
    if (!parsed.success) return badRequest(reply, parsed.error.issues[0]?.message ?? 'Invalid');
    const { full_name, phone, preferences } = parsed.data;
    if (config.demoMode && (full_name !== undefined || phone !== undefined)) {
      return demoLocked(reply,
        "Demo accounts are shared, so the name and phone can't be changed. Preferences still save.");
    }

    if (phone !== undefined && !user.customerId) {
      return badRequest(reply, 'Only customers have a phone number on file');
    }
    if (full_name !== undefined || preferences !== undefined) {
      await query(
        `UPDATE users SET full_name = coalesce($2, full_name),
                          preferences = preferences || coalesce($3::jsonb, '{}'::jsonb)
          WHERE id = $1`,
        [user.sub, full_name ?? null, preferences ? JSON.stringify(preferences) : null],
      );
    }
    if (user.customerId && (full_name !== undefined || phone !== undefined)) {
      try {
        await query(
          `UPDATE customers SET full_name = coalesce($2, full_name), phone = coalesce($3, phone)
            WHERE id = $1`,
          [user.customerId, full_name ?? null, phone ?? null],
        );
      } catch (error: unknown) {
        if ((error as { code?: string }).code === '23505') {
          return reply.code(409).send({ error: {
            code: 'PHONE_IN_USE', message: 'That number is on another account', retryable: false } });
        }
        throw error;
      }
    }
    await audit(request, 'profile.updated', { type: 'user', id: user.sub },
      { fields: Object.keys(parsed.data) });
    return { profile: await profile(user) };
  });

  app.post('/api/me/password', { preHandler: requires('profile:update') }, async (request, reply) => {
    const user = request.user as TokenPayload;
    if (config.demoMode) {
      return demoLocked(reply, "Demo accounts share one password, so it can't be changed here.");
    }
    const parsed = PasswordChange.safeParse(request.body);
    if (!parsed.success) return badRequest(reply, parsed.error.issues[0]?.message ?? 'Invalid');
    const row = await queryOne<{ password_hash: string }>(
      'SELECT password_hash FROM users WHERE id = $1', [user.sub]);
    if (!row || !(await bcrypt.compare(parsed.data.current, row.password_hash))) {
      return reply.code(403).send({ error: {
        code: 'WRONG_PASSWORD', message: 'Your current password is incorrect', retryable: false } });
    }
    await query('UPDATE users SET password_hash = $2 WHERE id = $1',
      [user.sub, await bcrypt.hash(parsed.data.next, 10)]);
    await audit(request, 'profile.password_changed', { type: 'user', id: user.sub });
    return { ok: true };
  });

  // ---------- Trips: customers, their own only ----------

  app.get('/api/me/trips', { preHandler: requires('trips:read') }, async (request) => {
    const user = request.user as TokenPayload;
    const trips = await query(
      `SELECT b.pnr, b.status, b.seat, b.cabin, b.fare_amount, b.currency, b.is_refundable,
              b.booked_at, b.cancelled_at,
              f.flight_number, f.airline, al.name AS airline_name, f.origin, f.destination,
              o.city AS origin_city, d.city AS destination_city,
              f.scheduled_departure, f.scheduled_arrival, f.status AS flight_status,
              f.delay_minutes, f.gate, f.terminal, f.source,
              r.reference AS refund_reference, r.amount AS refund_amount,
              r.status AS refund_status, r.requested_at AS refund_requested_at,
              r.processed_at AS refund_processed_at, r.decision_note AS refund_note
         FROM bookings b
         JOIN flights f ON f.id = b.flight_id
         LEFT JOIN airports o ON o.iata = f.origin
         LEFT JOIN airports d ON d.iata = f.destination
         LEFT JOIN airlines al ON al.iata = f.airline
         LEFT JOIN LATERAL (SELECT * FROM refunds r WHERE r.booking_id = b.id
                             ORDER BY r.requested_at DESC LIMIT 1) r ON true
        WHERE b.customer_id = $1
        ORDER BY f.scheduled_departure DESC`,
      [user.customerId],
    );
    return { trips };
  });

  app.get('/api/me/refunds', { preHandler: requires('trips:read') }, async (request) => {
    const user = request.user as TokenPayload;
    const refunds = await query(
      `SELECT r.reference, r.amount, r.currency, r.status, r.requested_at, r.processed_at,
              r.decision_note, b.pnr, f.flight_number, f.origin, f.destination,
              f.scheduled_departure
         FROM refunds r JOIN bookings b ON b.id = r.booking_id
         JOIN flights f ON f.id = b.flight_id
        WHERE b.customer_id = $1
        ORDER BY r.requested_at DESC`,
      [user.customerId],
    );
    return { refunds };
  });

  app.get('/api/me/calls', { preHandler: requires('trips:read') }, async (request) => {
    const user = request.user as TokenPayload;
    const calls = await query(
      `SELECT c.id, c.status, c.channel, c.primary_intent, c.escalation_status,
              c.started_at, c.ended_at,
              (SELECT message FROM conversations v WHERE v.call_id = c.id AND v.speaker = 'CUSTOMER'
                ORDER BY turn_index LIMIT 1) AS first_message,
              (SELECT count(*) FROM conversations v WHERE v.call_id = c.id) AS turns
         FROM calls c
        WHERE c.customer_id = $1
        ORDER BY c.started_at DESC
        LIMIT 50`,
      [user.customerId],
    );
    return { calls };
  });

  app.get('/api/me/calls/:id', { preHandler: requires('trips:read') }, async (request, reply) => {
    const user = request.user as TokenPayload;
    const { id } = request.params as { id: string };
    if (rejectIfNotUuid(id, 'id', reply)) return;
    const call = await queryOne(
      `SELECT id, status, channel, primary_intent, escalation_status, started_at, ended_at
         FROM calls WHERE id = $1 AND customer_id = $2`,
      [id, user.customerId],
    );
    if (!call) {
      return reply.code(404).send({ error: {
        code: 'CALL_NOT_FOUND', message: 'No such call', retryable: false } });
    }
    const conversation = await query(
      `SELECT turn_index, speaker, message, intent, tool_calls, created_at
         FROM conversations WHERE call_id = $1 ORDER BY turn_index`,
      [id],
    );
    return { call, conversation };
  });

  app.get('/api/me/tickets', { preHandler: requires('trips:read') }, async (request) => {
    const user = request.user as TokenPayload;
    const tickets = await query(
      `SELECT t.reference, t.subject, t.status, t.priority, t.created_at, t.updated_at,
              t.resolved_at, t.resolution, t.call_id, s.full_name AS assignee
         FROM support_tickets t LEFT JOIN users s ON s.id = t.assigned_to
        WHERE t.customer_id = $1
        ORDER BY t.created_at DESC`,
      [user.customerId],
    );
    return { tickets };
  });
}
