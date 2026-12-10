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
import type { FastifyInstance, FastifyRequest } from 'fastify';
import { config } from '../config.js';
import { requires, type TokenPayload } from '../auth/plugin.js';

const AI = config.aiServiceUrl.replace(/\/$/, '');

async function forward(
  request: FastifyRequest,
  path: string,
  init: { body: string | Buffer; contentType: string; method?: 'POST' | 'PATCH' },
): Promise<{ status: number; body: unknown }> {
  const user = request.user as TokenPayload;
  try {
    const response = await fetch(`${AI}${path}`, {
      method: init.method ?? 'POST',
      headers: {
        'content-type': init.contentType,
        // Carried through so a turn in the AI service's logs can be tied back to
        // the operator who made it.
        'x-voiceops-user': user.sub,
        'x-voiceops-role': user.role,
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

  app.post('/api/voice/turn', { preHandler: requires('voice:use') }, async (request, reply) => {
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
    const { status, body } = await forward(request, '/v1/realtime/offer', {
      body: JSON.stringify(offer),
      contentType: 'application/json',
    });
    const pcId = (body as { pc_id?: string } | null)?.pc_id;
    if (status === 200 && pcId) {
      if (realtimeOwners.size >= MAX_TRACKED_CALLS) {
        // Oldest first: Map iterates in insertion order.
        realtimeOwners.delete(realtimeOwners.keys().next().value as string);
      }
      realtimeOwners.set(pcId, user.sub);
    }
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
}
