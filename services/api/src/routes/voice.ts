/**
 * Proxy to the AI service.
 *
 * The AI service is never exposed publicly. It holds the confirmation gate
 * (ADR 0004), and an internet-reachable turn endpoint would be a way around
 * authentication entirely — anyone who could reach it could cancel bookings.
 * Everything goes through here, where a token is checked first.
 *
 * Audio is forwarded as an opaque body rather than parsed and rebuilt. Decoding
 * a multipart upload only to re-encode it would waste memory on every turn and
 * risk corrupting the audio in the round trip, for no gain: this layer has no
 * business looking inside the recording.
 */
import type { FastifyInstance, FastifyReply, FastifyRequest } from 'fastify';
import { config } from '../config.js';
import { limited } from '../lib/limits.js';
import { requires, type TokenPayload } from '../auth/plugin.js';

const AI = config.aiServiceUrl.replace(/\/$/, '');

async function forward(
  request: FastifyRequest,
  path: string,
  init: { body?: string | Buffer; contentType?: string; method?: 'GET' | 'POST' | 'PATCH' },
): Promise<{ status: number; body: unknown }> {
  const user = request.user as TokenPayload;
  try {
    const response = await fetch(`${AI}${path}`, {
      method: init.method ?? 'POST',
      headers: {
        ...(init.contentType ? { 'content-type': init.contentType } : {}),
        // Carried through so a turn in the AI service's logs can be tied back to
        // the operator who made it.
        'x-voiceops-user': user.sub,
        'x-voiceops-role': user.role,
        // Which customer the conversation is for. From the token the API
        // signed, never from the request: this is what limits a customer to
        // their own bookings, all the way down to the flight service.
        ...(user.customerId ? { 'x-voiceops-customer': user.customerId } : {}),
      },
      body: init.body,
      signal: AbortSignal.timeout(180_000),
    });
    return { status: response.status, body: await response.json() };
  } catch (error: unknown) {
    // The AI service being down is transient, and saying so lets the caller
    // (and, later, the retry engine) treat it as such.
    return {
      status: 503,
      body: {
        error: {
          code: 'AI_SERVICE_UNAVAILABLE',
          message: `Could not reach the AI service: ${(error as Error).message}`,
          retryable: true,
        },
      },
    };
  }
}

/**
 * Which operator owns each real-time call's peer connection.
 *
 * WebRTC signalling is two requests (the offer, then trickled ICE candidates)
 * and a later renegotiation can name an existing connection by `pc_id`. Without
 * this, any user with `voice:use` who learned a `pc_id` could renegotiate
 * someone else's call. In memory: one API instance, and a lost entry only means
 * that one call cannot renegotiate. Several instances would need this in Redis.
 */
const realtimeOwners = new Map<string, string>();
const MAX_TRACKED_CALLS = 1000;

/**
 * Which operator started each phone call, so only they can watch or hang it up.
 * Same trade-offs as `realtimeOwners`.
 */
const phoneOwners = new Map<string, string>();

function remember(owners: Map<string, string>, key: string, owner: string) {
  if (owners.size >= MAX_TRACKED_CALLS) {
    // Oldest first: Map iterates in insertion order.
    owners.delete(owners.keys().next().value as string);
  }
  owners.set(key, owner);
}

function forbidden(reply: import('fastify').FastifyReply) {
  return reply.code(403).send({
    error: { code: 'NOT_YOUR_CALL', message: 'That call belongs to someone else', retryable: false },
  });
}

export async function voiceRoutes(app: FastifyInstance): Promise<void> {
  // Keep multipart bodies as raw bytes so they can be passed straight through.
  app.addContentTypeParser(
    'multipart/form-data',
    { parseAs: 'buffer' },
    (_request, body, done) => done(null, body),
  );

  // Chat and audio turns share one budget: both are a model call (or several)
  // on the shared Groq key.
  const turnLimit = (request: FastifyRequest, reply: FastifyReply) => limited(
    reply, `turns:${(request.user as TokenPayload).sub}`, config.limits.turnsPerHour, 3600, 'messages');

  app.post('/api/voice/turn', { preHandler: requires('voice:use') }, async (request, reply) => {
    if (await turnLimit(request, reply)) return reply;
    const { status, body } = await forward(request, '/v1/turn', {
      body: JSON.stringify(request.body ?? {}),
      contentType: 'application/json',
    });
    return reply.code(status).send(body);
  });

  app.post('/api/voice/turn/audio', { preHandler: requires('voice:use') }, async (request, reply) => {
    const contentType = request.headers['content-type'];
    if (!contentType?.startsWith('multipart/form-data')) {
      return reply.code(400).send({
        error: {
          code: 'INVALID_CONTENT_TYPE',
          message: 'Audio turns must be multipart/form-data',
          retryable: false,
        },
      });
    }
    if (await turnLimit(request, reply)) return reply;
    const { status, body } = await forward(request, '/v1/turn/audio', {
      body: request.body as Buffer,
      contentType,
    });
    return reply.code(status).send(body);
  });

  // ---- Real-time calls (WebRTC signalling; the audio itself is peer to peer) ----

  app.post('/api/voice/realtime/offer', { preHandler: requires('voice:use') }, async (request, reply) => {
    const user = request.user as TokenPayload;
    const offer = (request.body ?? {}) as { pc_id?: string };
    if (offer.pc_id && realtimeOwners.get(offer.pc_id) !== user.sub) {
      return forbidden(reply);
    }
    // A new call, not a renegotiation of one already running.
    if (!offer.pc_id
        && await limited(reply, `calls:${user.sub}`, config.limits.callsPerHour, 3600, 'voice calls')) {
      return reply;
    }
    const { status, body } = await forward(request, '/v1/realtime/offer', {
      body: JSON.stringify(offer),
      contentType: 'application/json',
    });
    const pcId = (body as { pc_id?: string } | null)?.pc_id;
    if (status === 200 && pcId) remember(realtimeOwners, pcId, user.sub);
    return reply.code(status).send(body);
  });

  app.patch('/api/voice/realtime/offer', { preHandler: requires('voice:use') }, async (request, reply) => {
    const user = request.user as TokenPayload;
    const patch = (request.body ?? {}) as { pc_id?: string };
    if (!patch.pc_id || realtimeOwners.get(patch.pc_id) !== user.sub) {
      return forbidden(reply);
    }
    const { status, body } = await forward(request, '/v1/realtime/offer', {
      body: JSON.stringify(patch),
      contentType: 'application/json',
      method: 'PATCH',
    });
    return reply.code(status).send(body);
  });

  // ---- A conversation started from one booking ----

  // What the agent will open with if the customer starts from this booking.
  // The AI service checks the booking is theirs; anyone else's is a 404.
  app.get('/api/voice/focus/:pnr', { preHandler: requires('voice:use') }, async (request, reply) => {
    const { pnr } = request.params as { pnr: string };
    if (!/^[A-Za-z0-9]{6}$/.test(pnr)) {
      return reply.code(400).send({
        error: { code: 'INVALID_PNR', message: 'Not a booking reference', retryable: false },
      });
    }
    const { status, body } = await forward(request, `/v1/focus/${pnr.toUpperCase()}`, { method: 'GET' });
    return reply.code(status).send(body);
  });

  // ---- Phone calls: the agent rings a verified number through Twilio ----

  app.get('/api/voice/phone/status', { preHandler: requires('voice:use') }, async (request, reply) => {
    const { status, body } = await forward(request, '/v1/phone/status', { method: 'GET' });
    return reply.code(status).send(body);
  });

  app.post('/api/voice/phone/calls', { preHandler: requires('voice:use') }, async (request, reply) => {
    const user = request.user as TokenPayload;
    const { to, focus_pnr } = (request.body ?? {}) as { to?: unknown; focus_pnr?: unknown };
    if (typeof to !== 'string' || !to.trim()) {
      return reply.code(400).send({
        error: { code: 'INVALID_NUMBER', message: 'Say which number to ring', retryable: false },
      });
    }
    const { status, body } = await forward(request, '/v1/phone/calls', {
      body: JSON.stringify({ to, ...(typeof focus_pnr === 'string' ? { focus_pnr } : {}) }),
      contentType: 'application/json',
    });
    const callId = (body as { call_id?: string } | null)?.call_id;
    if (status === 200 && callId) remember(phoneOwners, callId, user.sub);
    return reply.code(status).send(body);
  });

  app.get('/api/voice/phone/calls/:id', { preHandler: requires('voice:use') }, async (request, reply) => {
    const user = request.user as TokenPayload;
    const { id } = request.params as { id: string };
    if (phoneOwners.get(id) !== user.sub) return forbidden(reply);
    const { status, body } = await forward(request, `/v1/phone/calls/${encodeURIComponent(id)}`, {
      method: 'GET',
    });
    return reply.code(status).send(body);
  });

  app.post('/api/voice/phone/calls/:id/hangup', { preHandler: requires('voice:use') }, async (request, reply) => {
    const user = request.user as TokenPayload;
    const { id } = request.params as { id: string };
    if (phoneOwners.get(id) !== user.sub) return forbidden(reply);
    const { status, body } = await forward(
      request, `/v1/phone/calls/${encodeURIComponent(id)}/hangup`, { method: 'POST' },
    );
    return reply.code(status).send(body);
  });
}
