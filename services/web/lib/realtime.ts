/**
 * A real-time call with the agent, over WebRTC.
 *
 * Plain browser WebRTC rather than Pipecat's client SDK: the server side needs
 * only an SDP offer (sent through the platform API, which checks the login) and
 * a data channel, and owning those ~100 lines keeps auth in our hands.
 *
 * Echo cancellation is what makes barge-in usable: without it the microphone
 * picks up the agent's voice from the speakers and the agent "interrupts"
 * itself. Browsers apply it to audio played from a WebRTC track, which is why
 * the agent's voice arrives as one rather than as files.
 */

import { api, type ToolCall } from './api';

export interface TurnSummary {
  user: string;
  reply: string;
  intent: string | null;
  escalated: boolean;
  awaiting_confirmation: boolean;
  // Same shape the AI service records for every turn (ToolInvocation.as_dict).
  tool_calls: ToolCall[];
  queued_jobs: { job_id: string; tool: string }[];
  flow: { id: string | null; state: string | null };
  timings: Record<string, number>;
}

export type CallEvent =
  | { kind: 'call'; callId: string }
  | { kind: 'greeting'; text: string }
  | { kind: 'heard'; text: string }
  | { kind: 'turn'; turn: TurnSummary }
  | { kind: 'readback_unheard'; bookings: string[] }
  | { kind: 'you_speaking'; speaking: boolean }
  | { kind: 'agent_speaking'; speaking: boolean }
  | { kind: 'ended'; reason?: string };

export class RealtimeCall {
  private pc: RTCPeerConnection | null = null;
  private mic: MediaStream | null = null;
  private speaker: HTMLAudioElement | null = null;

  constructor(
    private readonly onEvent: (event: CallEvent) => void,
    /** Start the call about this booking: the agent opens by asking about it. */
    private readonly focusPnr: string | null = null,
  ) {}

  async start(): Promise<void> {
    this.mic = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });

    // STUN tells the browser its own public address, so it can offer the agent
    // one it can actually reach once the agent runs on a cloud server rather
    // than this machine. Harmless locally: it just adds one more candidate.
    const pc = new RTCPeerConnection({ iceServers: [{ urls: 'stun:stun.l.google.com:19302' }] });
    this.pc = pc;

    // The server reads the first transceiver as the caller's audio.
    pc.addTransceiver(this.mic.getAudioTracks()[0], { direction: 'sendrecv' });

    this.speaker = new Audio();
    this.speaker.autoplay = true;
    pc.ontrack = (event) => {
      if (event.track.kind === 'audio' && this.speaker) {
        this.speaker.srcObject = event.streams[0] ?? new MediaStream([event.track]);
        void this.speaker.play().catch(() => {});
      }
    };

    const channel = pc.createDataChannel('chat');
    channel.onopen = () => {
      // Pipecat's client protocol (RTVI) waits for this before it reports.
      channel.send(JSON.stringify({
        label: 'rtvi-ai', type: 'client-ready', id: crypto.randomUUID(),
        data: { version: '1.0.0', about: { library: 'voiceops-dashboard' } },
      }));
    };
    channel.onmessage = (message) => this.handle(message.data);

    pc.onconnectionstatechange = () => {
      if (['failed', 'closed', 'disconnected'].includes(pc.connectionState)) {
        this.onEvent({ kind: 'ended', reason: pc.connectionState });
      }
    };

    await pc.setLocalDescription(await pc.createOffer());
    // Everything is on one machine (or one network), so the candidates are
    // gathered in milliseconds; sending them all in the offer saves the
    // trickle round trips.
    await waitForIceGathering(pc);
    const answer = await api.realtimeOffer(
      pc.localDescription!.sdp, pc.localDescription!.type, this.focusPnr);
    await pc.setRemoteDescription({ sdp: answer.sdp, type: answer.type as RTCSdpType });
  }

  stop(): void {
    this.pc?.close();
    this.mic?.getTracks().forEach((track) => track.stop());
    if (this.speaker) this.speaker.srcObject = null;
    this.pc = null;
    this.mic = null;
    this.onEvent({ kind: 'ended' });
  }

  get microphone(): MediaStream | null {
    return this.mic;
  }

  private handle(raw: string): void {
    let message: { type?: string; data?: Record<string, unknown> };
    try {
      message = JSON.parse(raw);
    } catch {
      return;
    }
    const data = message.data ?? {};
    switch (message.type) {
      case 'user-transcription':
        if (data.final !== false && data.text) this.onEvent({ kind: 'heard', text: String(data.text) });
        break;
      case 'user-started-speaking':
        this.onEvent({ kind: 'you_speaking', speaking: true });
        break;
      case 'user-stopped-speaking':
        this.onEvent({ kind: 'you_speaking', speaking: false });
        break;
      case 'bot-started-speaking':
        this.onEvent({ kind: 'agent_speaking', speaking: true });
        break;
      case 'bot-stopped-speaking':
        this.onEvent({ kind: 'agent_speaking', speaking: false });
        break;
      case 'server-message':
        if (data.type === 'call') this.onEvent({ kind: 'call', callId: String(data.call_id) });
        if (data.type === 'greeting') this.onEvent({ kind: 'greeting', text: String(data.text) });
        if (data.type === 'turn') this.onEvent({ kind: 'turn', turn: data as unknown as TurnSummary });
        if (data.type === 'readback_unheard') {
          this.onEvent({ kind: 'readback_unheard', bookings: (data.bookings as string[]) ?? [] });
        }
        break;
    }
  }
}

function waitForIceGathering(pc: RTCPeerConnection, timeoutMs = 2000): Promise<void> {
  if (pc.iceGatheringState === 'complete') return Promise.resolve();
  return new Promise((resolve) => {
    const done = () => {
      pc.removeEventListener('icegatheringstatechange', check);
      resolve();
    };
    const check = () => { if (pc.iceGatheringState === 'complete') done(); };
    pc.addEventListener('icegatheringstatechange', check);
    setTimeout(done, timeoutMs);
  });
}
