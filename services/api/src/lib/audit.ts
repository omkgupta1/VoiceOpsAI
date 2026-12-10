/**
 * The audit log: every action a person takes, for the admin.
 *
 * Written after the action succeeds and never allowed to fail it: a logging
 * hiccup must not undo a refund that already happened. A failed write is logged
 * loudly instead, since a silently missing audit line is the worse outcome.
 */
import type { FastifyRequest } from 'fastify';
import type { TokenPayload } from '../auth/plugin.js';
import { query } from './db.js';

export async function audit(
  request: FastifyRequest,
  action: string,
  target?: { type: string; id: string },
  details: Record<string, unknown> = {},
  actor?: Pick<TokenPayload, 'sub' | 'email' | 'role'>,
): Promise<void> {
  const who = actor ?? (request.user as TokenPayload | undefined);
  try {
    await query(
      `INSERT INTO audit_log (actor_id, actor_email, actor_role, action, target_type,
                              target_id, details, source, ip)
       VALUES ($1, $2, $3, $4, $5, $6, $7, 'api', $8)`,
      [who?.sub || null, who?.email ?? null, who?.role || null, action,
        target?.type ?? null, target?.id ?? null, JSON.stringify(details), request.ip],
    );
  } catch (error: unknown) {
    request.log.error({ err: error, action }, 'audit write failed');
  }
}
