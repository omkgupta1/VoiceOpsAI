/**
 * Role-based access control.
 *
 * Permissions are listed per role in one table rather than checked as `if
 * (role === 'ADMIN' || role === 'SUPERVISOR')` at each call site. Scattered
 * role comparisons drift: someone adds an endpoint, copies the wrong condition,
 * and a CX agent can suddenly requeue jobs. A table can be read in full in a few
 * seconds and tested exhaustively, which `src/test/rbac.test.ts` does.
 *
 * Roles follow overview.md §21.
 */

export const ROLES = ['USER', 'SUPERVISOR', 'ADMIN'] as const;
export type Role = (typeof ROLES)[number];

/**
 * Three portals (Dec 2026). CX agents were folded into supervisors.
 *
 *   USER        a customer: their own trips, their own profile, the agent
 *   SUPERVISOR  people who pick up what the agent escalated
 *   ADMIN       everything, including money (refunds) and the logs
 */
export const PERMISSIONS = [
  'voice:use',          // talk to the agent
  'profile:update',     // change your own name, phone, password, preferences
  'trips:read',         // your own bookings, refunds, calls and tickets (customers)
  'calls:read',         // list and view everyone's calls
  'conversations:read', // read transcripts
  'calls:escalate',     // hand a call to a human
  'tickets:work',       // claim and resolve escalations
  'customers:read',     // look up any customer and their bookings
  'analytics:read',     // aggregate reporting
  'jobs:read',          // see the queue and job history
  'jobs:retry',         // requeue a dead-lettered job
  'failures:read',      // failure monitoring
  'refunds:decide',     // approve or reject refunds
  'bookings:cancel',    // cancel any booking from the admin console
  'audit:read',         // the audit log and distributed traces
  'users:manage',       // change roles, deactivate logins
  'config:manage',      // chaos controls, system configuration
] as const;
export type Permission = (typeof PERMISSIONS)[number];

const EVERYONE: Permission[] = ['voice:use', 'profile:update'];

const SUPERVISOR: Permission[] = [
  ...EVERYONE,
  'calls:read',
  'conversations:read',
  'calls:escalate',
  'tickets:work',
  'customers:read',
  'analytics:read',
];

export const ROLE_PERMISSIONS: Record<Role, readonly Permission[]> = {
  // `trips:read` is the customer's alone: staff have no trips of their own,
  // and read other people's through `customers:read`.
  USER: [...EVERYONE, 'trips:read'],
  SUPERVISOR,
  ADMIN: PERMISSIONS.filter((permission) => permission !== 'trips:read'),
};

export function can(role: Role, permission: Permission): boolean {
  return ROLE_PERMISSIONS[role]?.includes(permission) ?? false;
}
