/**
 * Client for the platform API.
 *
 * The dashboard talks only to the Node API on :3000 — never to the AI service
 * or the database directly. That keeps one place where authentication and RBAC
 * are enforced.
 *
 * The token lives in localStorage. That is the pragmatic choice for a dashboard
 * behind a login, and it has a real cost worth stating plainly: any script that
 * runs on this origin can read it, so an XSS becomes a stolen session. A
 * production deployment should move to an httpOnly cookie set by a server route,
 * which JavaScript cannot read at all.
 */

const API = process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:3000';
const TOKEN_KEY = 'voiceops.token';
const USER_KEY = 'voiceops.user';

export type Role = 'USER' | 'SUPERVISOR' | 'ADMIN';

export interface User {
  sub: string;
  email: string;
  name: string;
  role: Role;
  /** Set for customer logins: every query they make is scoped to it. */
  customerId?: string;
  permissions: string[];
}

/** Where each role lands after signing in. */
export const HOME: Record<Role, string> = { USER: '/my', SUPERVISOR: '/desk', ADMIN: '/admin' };

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

export const tokens = {
  get: () => (typeof window === 'undefined' ? null : localStorage.getItem(TOKEN_KEY)),
  getUser: (): User | null => {
    if (typeof window === 'undefined') return null;
    const raw = localStorage.getItem(USER_KEY);
    return raw ? (JSON.parse(raw) as User) : null;
  },
  set: (token: string, user: User) => {
    localStorage.setItem(TOKEN_KEY, token);
    localStorage.setItem(USER_KEY, JSON.stringify(user));
  },
  clear: () => {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
  },
};

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = tokens.get();
  const response = await fetch(`${API}${path}`, {
    ...init,
    headers: {
      ...(init.body && !(init.body instanceof FormData)
        ? { 'content-type': 'application/json' }
        : {}),
      ...(token ? { authorization: `Bearer ${token}` } : {}),
      ...init.headers,
    },
  });

  const body = await response.json().catch(() => ({}));

  if (!response.ok) {
    const error = (body as { error?: { code: string; message: string } }).error;
    // A 401 means the token is gone or expired. Clearing it here means the next
    // render sends the user to the login page instead of looping on failures.
    if (response.status === 401) tokens.clear();
    throw new ApiError(
      response.status,
      error?.code ?? `HTTP_${response.status}`,
      error?.message ?? 'Request failed',
    );
  }
  return body as T;
}

function qs(params: Record<string, string | number | boolean | undefined>): string {
  const query = new URLSearchParams(
    Object.entries(params)
      .filter(([, v]) => v !== undefined && v !== '' && v !== false)
      .map(([k, v]) => [k, String(v)]),
  );
  const text = query.toString();
  return text ? `?${text}` : '';
}

const post = (body?: unknown): RequestInit => ({
  method: 'POST', body: JSON.stringify(body ?? {}),
});

export const api = {
  login: (email: string, password: string) =>
    request<{ token: string; user: User }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),

  calls: (params: Record<string, string | number | undefined> = {}) => {
    const query = new URLSearchParams(
      Object.entries(params)
        .filter(([, v]) => v !== undefined && v !== '')
        .map(([k, v]) => [k, String(v)]),
    );
    return request<{ calls: Call[]; total: number }>(`/api/calls?${query}`);
  },

  call: (id: string) =>
    request<{ call: CallDetail; conversation: Turn[] | null; jobs: Job[] }>(`/api/calls/${id}`),

  escalate: (id: string, reason: string) =>
    request(`/api/calls/${id}/escalate`, { method: 'POST', body: JSON.stringify({ reason }) }),

  jobs: (params: Record<string, string | undefined> = {}) => {
    const query = new URLSearchParams(
      Object.entries(params).filter(([, v]) => v) as [string, string][],
    );
    return request<{ jobs: Job[]; live: QueueStats }>(`/api/jobs?${query}`);
  },

  job: (id: string) => request<{ job: Job; attempts: Attempt[] }>(`/api/jobs/${id}`),

  deadLetters: () => request<{ jobs: LiveJob[] }>('/api/jobs/dead-letters'),

  retryJob: (id: string) => request(`/api/jobs/${id}/retry`, { method: 'POST' }),

  queueAnalytics: () => request<{ live: QueueStats; history: QueueHistory[] }>('/api/analytics/queue'),

  callAnalytics: (days = 7) => request<CallAnalytics>(`/api/analytics/calls?days=${days}`),

  failureAnalytics: (days = 7) => request<FailureAnalytics>(`/api/analytics/failures?days=${days}`),

  /** `focusPnr` on a new conversation starts it about that booking. */
  voiceTurn: (message: string, callId?: string, focusPnr?: string | null) =>
    request<TurnResponse>('/api/voice/turn', {
      method: 'POST',
      body: JSON.stringify({ message, call_id: callId, ...(!callId && focusPnr ? { focus_pnr: focusPnr } : {}) }),
    }),

  /** What the agent will open with for a conversation about this booking. */
  focus: (pnr: string) => request<FocusPreview>(`/api/voice/focus/${encodeURIComponent(pnr)}`),

  voiceAudio: (audio: Blob, callId?: string) => {
    const form = new FormData();
    form.append('audio', audio, 'turn.webm');
    if (callId) form.append('call_id', callId);
    return request<TurnResponse>('/api/voice/turn/audio', { method: 'POST', body: form });
  },

  realtimeOffer: (sdp: string, type: string, focusPnr?: string | null) =>
    request<{ sdp: string; type: string; pc_id: string }>('/api/voice/realtime/offer', {
      method: 'POST',
      body: JSON.stringify({ sdp, type, ...(focusPnr ? { focus_pnr: focusPnr } : {}) }),
    }),

  phoneStatus: () => request<PhoneStatus>('/api/voice/phone/status'),

  phoneDial: (to: string, focusPnr?: string | null) =>
    request<PhoneCall>('/api/voice/phone/calls', {
      method: 'POST', body: JSON.stringify({ to, ...(focusPnr ? { focus_pnr: focusPnr } : {}) }),
    }),

  phoneCall: (id: string) => request<PhoneCall>(`/api/voice/phone/calls/${id}`),

  phoneHangUp: (id: string) =>
    request<PhoneCall>(`/api/voice/phone/calls/${id}/hangup`, { method: 'POST' }),

  // ---------- Me: everyone's profile, customers' trips ----------

  me: () => request<{ profile: Profile }>('/api/me'),
  updateMe: (patch: ProfilePatch) =>
    request<{ profile: Profile }>('/api/me', { method: 'PATCH', body: JSON.stringify(patch) }),
  changePassword: (current: string, next: string) =>
    request<{ ok: true }>('/api/me/password', post({ current, next })),
  myTrips: () => request<{ trips: Trip[] }>('/api/me/trips'),
  myRefunds: () => request<{ refunds: MyRefund[] }>('/api/me/refunds'),
  myCalls: () => request<{ calls: MyCall[] }>('/api/me/calls'),
  myCall: (id: string) => request<{ call: MyCall; conversation: Turn[] }>(`/api/me/calls/${id}`),
  myTickets: () => request<{ tickets: MyTicket[] }>('/api/me/tickets'),

  // ---------- Supervisors: tickets and customers ----------

  tickets: (params: { status?: string; mine?: boolean } = {}) =>
    request<{ tickets: Ticket[]; counts: Record<string, string> }>(`/api/tickets${qs(params)}`),
  ticket: (id: string) =>
    request<{ ticket: Ticket; conversation: Turn[]; bookings: CustomerBooking[] }>(`/api/tickets/${id}`),
  claimTicket: (id: string) => request<{ ticket: Ticket }>(`/api/tickets/${id}/claim`, post()),
  releaseTicket: (id: string) => request<{ ticket: Ticket }>(`/api/tickets/${id}/release`, post()),
  resolveTicket: (id: string, resolution: string) =>
    request<{ ticket: Ticket }>(`/api/tickets/${id}/resolve`, post({ resolution })),
  customers: (q = '') => request<{ customers: CustomerRow[] }>(`/api/customers${qs({ q })}`),
  customer: (id: string) => request<CustomerDetail>(`/api/customers/${id}`),

  // ---------- Admins ----------

  overview: () => request<{ overview: Overview }>('/api/admin/overview'),
  /** Public demo only: put the demo data back now (the nightly job, on demand). */
  demoReset: () => request<{ job_id: string }>('/api/admin/demo/reset', { method: 'POST' }),
  /** Public, no sign-in needed: is this the public demo, and its limits. */
  meta: () => request<Meta>('/api/meta'),
  refunds: (status = '') => request<{ refunds: AdminRefund[] }>(`/api/refunds${qs({ status })}`),
  approveRefund: (id: string, note?: string) =>
    request(`/api/refunds/${id}/approve`, post(note ? { note } : {})),
  rejectRefund: (id: string, note: string) => request(`/api/refunds/${id}/reject`, post({ note })),
  cancelBooking: (pnr: string) =>
    request<{ booking?: unknown; refund?: { reference: string; amount: number; status: string } | null }>(
      `/api/bookings/${pnr}/cancel`, post()),
  users: () => request<{ users: AdminUser[] }>('/api/admin/users'),
  updateUser: (id: string, patch: { role?: Role; is_active?: boolean }) =>
    request(`/api/admin/users/${id}`, { method: 'PATCH', body: JSON.stringify(patch) }),
  audit: (params: { action?: string; source?: string; q?: string; limit?: number } = {}) =>
    request<{ entries: AuditEntry[] }>(`/api/admin/audit${qs(params)}`),
  traces: (params: { service?: string; limit?: number; lookback?: string } = {}) =>
    request<{ traces: TraceSummary[] }>(`/api/admin/traces${qs(params)}`),
  trace: (id: string) => request<{ trace: TraceSummary; spans: Span[] }>(`/api/admin/traces/${id}`),
  services: () => request<{ services: string[] }>('/api/admin/services'),
};

// ---------- Portal shapes. Postgres counts and money arrive as strings. ----------

type Num = number | string;

export interface Preferences {
  theme?: 'light' | 'dark' | 'system';
  seat?: 'window' | 'aisle' | 'middle' | 'none';
  meal?: 'veg' | 'non-veg' | 'vegan' | 'jain' | 'none';
  language?: 'en' | 'hi';
  notify_email?: boolean;
  notify_sms?: boolean;
}

export interface Profile {
  id: string;
  email: string;
  full_name: string;
  role: Role;
  preferences: Preferences;
  last_login_at: string | null;
  created_at: string;
  customer_id: string | null;
  phone: string | null;
  tier: string | null;
  customer_since: string | null;
  permissions: string[];
}

export interface ProfilePatch {
  full_name?: string;
  phone?: string;
  preferences?: Preferences;
}

export interface Trip {
  pnr: string;
  status: string;
  seat: string | null;
  cabin: string;
  fare_amount: Num;
  currency: string;
  is_refundable: boolean;
  booked_at: string;
  cancelled_at: string | null;
  flight_number: string;
  airline: string;
  airline_name: string | null;
  origin: string;
  destination: string;
  origin_city: string | null;
  destination_city: string | null;
  scheduled_departure: string;
  scheduled_arrival: string;
  flight_status: string;
  delay_minutes: number | null;
  gate: string | null;
  terminal: string | null;
  source: string | null;
  refund_reference: string | null;
  refund_amount: Num | null;
  refund_status: string | null;
  refund_requested_at: string | null;
  refund_processed_at: string | null;
  refund_note: string | null;
}

export interface MyRefund {
  reference: string;
  amount: Num;
  currency: string;
  status: string;
  requested_at: string;
  processed_at: string | null;
  decision_note: string | null;
  pnr: string;
  flight_number: string;
  origin: string;
  destination: string;
  scheduled_departure: string;
}

export interface MyCall {
  id: string;
  status: string;
  channel: string;
  primary_intent: string | null;
  escalation_status: string;
  started_at: string;
  ended_at: string | null;
  first_message?: string | null;
  turns?: Num;
}

export interface MyTicket {
  reference: string;
  subject: string;
  status: string;
  priority: string;
  created_at: string;
  updated_at: string;
  resolved_at: string | null;
  resolution: string | null;
  call_id: string | null;
  assignee: string | null;
}

export interface Ticket extends MyTicket {
  id: string;
  description: string | null;
  assigned_to: string | null;
  customer_id: string | null;
  customer_name: string | null;
  customer_phone: string | null;
  customer_email: string | null;
  customer_tier: string | null;
  channel: string | null;
  primary_intent: string | null;
  escalation_reason: string | null;
}

export interface CustomerBooking {
  pnr: string;
  status: string;
  cabin: string;
  seat?: string | null;
  fare_amount: Num;
  currency: string;
  is_refundable?: boolean;
  flight_number: string;
  origin: string;
  destination: string;
  scheduled_departure: string;
  flight_status: string;
  refund_reference?: string | null;
  refund_status: string | null;
  refund_amount?: Num | null;
}

export interface CustomerRow {
  id: string;
  full_name: string;
  phone: string;
  email: string | null;
  tier: string;
  created_at: string;
  bookings: Num;
  upcoming: Num;
  open_tickets: Num;
}

export interface CustomerDetail {
  customer: CustomerRow & { login_email: string | null; last_login_at: string | null };
  bookings: CustomerBooking[];
  calls: MyCall[];
  tickets: { id: string; reference: string; subject: string; status: string; priority: string; created_at: string }[];
}

export interface Overview {
  refunds_pending: Num;
  refunds_pending_amount: Num;
  tickets_open: Num;
  calls_24h: Num;
  bookings_confirmed: Num;
  customers: Num;
  jobs_dead: Num;
  audit_24h: Num;
}

export interface AdminRefund {
  id: string;
  reference: string;
  amount: Num;
  currency: string;
  status: string;
  requested_at: string;
  processed_at: string | null;
  decision_note: string | null;
  decided_by: string | null;
  pnr: string;
  cabin: string;
  flight_number: string;
  origin: string;
  destination: string;
  scheduled_departure: string;
  customer_id: string;
  customer_name: string;
  customer_tier: string;
}

export interface AdminUser {
  id: string;
  email: string;
  full_name: string;
  role: Role;
  is_active: boolean;
  last_login_at: string | null;
  created_at: string;
  customer_name: string | null;
  tier: string | null;
  bookings: Num;
}

export interface AuditEntry {
  id: string;
  at: string;
  actor_email: string | null;
  actor_role: string | null;
  action: string;
  target_type: string | null;
  target_id: string | null;
  details: Record<string, unknown>;
  source: string;
  ip: string | null;
}

export interface TraceSummary {
  id: string;
  root: string;
  service: string;
  started_at: string;
  duration_ms: number;
  spans: number;
  services: string[];
  error: boolean;
}

export interface Span {
  id: string;
  parent: string | null;
  name: string;
  service: string;
  offset_ms: number;
  duration_ms: number;
  error: boolean;
}

export interface FocusPreview {
  pnr: string;
  opener: string;
  flight_number: string;
  airline: string;
  origin: string;
  destination: string;
  origin_city: string;
  destination_city: string;
  departs: string;
  status: string;
}

export interface PhoneStatus {
  enabled: boolean;
  /** Not set up on this deployment yet (the public demo): shown as "coming soon". */
  coming_soon?: boolean;
  reason?: string;
  /** Masked, e.g. +91•••••1234. */
  numbers?: string[];
}

export interface PhoneCall {
  call_id: string;
  state: 'dialling' | 'ringing' | 'in_call' | 'ended';
  /** How it ended: completed, no-answer, busy, canceled, failed, no_audio, dial_failed. */
  outcome: string | null;
  to: string;
}

// ---------- Shapes returned by the API ----------

export interface Call {
  id: string;
  status: string;
  primary_intent: string | null;
  flow_id: string | null;
  escalation_status: string;
  started_at: string;
  ended_at: string | null;
  duration_ms: number | null;
  channel: string;
  customer_name: string | null;
  customer_phone: string | null;
  turns: number;
}

export interface CallDetail extends Call {
  escalation_reason: string | null;
  summary: string | null;
  metadata: Record<string, unknown>;
  customer_email: string | null;
}

export interface Turn {
  turn_index: number;
  speaker: string;
  message: string;
  intent: string | null;
  confidence: number | null;
  tool_calls: ToolCall[];
  stt_ms: number | null;
  llm_ms: number | null;
  tts_ms: number | null;
  providers: Record<string, string>;
  created_at: string;
}

export interface ToolCall {
  name: string;
  arguments: Record<string, unknown>;
  ok: boolean;
  duration_ms: number;
  error_code: string | null;
  error_message: string | null;
  /** The policy sections an answer rests on (search_policy only). */
  citations?: Citation[];
}

export interface Citation {
  section: string;
  title: string;
  policy: string;
  quote: string;
}

export interface Job {
  id: string;
  call_id: string | null;
  job_type: string;
  priority: string;
  status: string;
  attempt_count: number;
  max_attempts: number;
  last_error: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface LiveJob {
  id: string;
  job_type: string;
  priority: string;
  status: string;
  attempt: number;
  last_error: string | null;
  last_error_code: string | null;
}

export interface Attempt {
  attempt_number: number;
  status: string;
  worker_id: string | null;
  duration_ms: number | null;
  error_class: string | null;
  error_type: string | null;
  error_message: string | null;
  backoff_ms: number | null;
  finished_at: string | null;
}

export interface QueueStats {
  ready: Record<string, number>;
  ready_total: number;
  scheduled: number;
  processing: number;
  dead_letter: number;
  counters: Record<string, number>;
}

export interface QueueHistory {
  status: string;
  priority: string;
  jobs: number;
}

export interface CallAnalytics {
  window_days: number;
  totals: {
    total: number; successful: number; escalated: number;
    failed: number; abandoned: number; in_progress: number; avg_duration_ms: number | null;
  };
  by_intent: { intent: string; calls: number; escalated: number }[];
  latency: {
    avg_stt_ms: number | null; avg_llm_ms: number | null;
    avg_tts_ms: number | null; p95_llm_ms: number | null;
  };
}

export interface FailureAnalytics {
  window_days: number;
  by_service: {
    service: string; error_class: string; error_type: string;
    occurrences: number; last_seen: string;
  }[];
  retries: {
    total_attempts: number; retries: number;
    avg_backoff_ms: number | null; worst_attempt_count: number | null;
  };
  open: { open: number; retrying: number; dead_letter: number };
}

export interface TurnResponse {
  call_id: string;
  transcript?: string;
  reply: string;
  intent: string | null;
  escalated: boolean;
  tool_calls: ToolCall[];
  timings: Record<string, number>;
  providers: Record<string, string>;
  awaiting_confirmation: boolean;
  flow: { id: string; state: string };
  queued_jobs: { job_id: string; tool: string }[];
  audio?: { mime_type: string; base64: string; audio_ms: number } | null;
}

export interface Meta {
  demo_mode: boolean;
  demo_reset_hour_ist: number;
  limits: { messages_per_hour: number; calls_per_hour: number };
}
