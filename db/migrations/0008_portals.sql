-- 0008: three portals (customer, supervisor, admin).
--
-- Until now `users` were staff only, and customers never logged in anywhere:
-- they were people on the phone. The customer portal changes that, so:
--
--   * A login can belong to a customer (`users.customer_id`). That link is the
--     whole basis of "you can only see and change your own bookings": the API
--     reads it from the login, never from anything the browser sends.
--   * CX agents are folded into supervisors: three roles, three portals. The
--     enum value stays (Postgres can't drop one cheaply); nothing uses it.
--   * Every call records who started it, so a customer sees their own calls and
--     can't continue someone else's.
--   * Refunds wait for an admin's decision, which is recorded.
--   * Escalations become tickets in the supervisors' queue (`support_tickets`
--     already existed; it gains a resolution).
--   * An audit log: every action a person takes, for the admin.

ALTER TABLE users
    ADD COLUMN customer_id uuid UNIQUE REFERENCES customers (id) ON DELETE SET NULL,
    -- Profile settings the portal lets you change (theme, seat, meal, notifications).
    ADD COLUMN preferences jsonb NOT NULL DEFAULT '{}'::jsonb;

UPDATE users SET role = 'SUPERVISOR' WHERE role = 'CX_AGENT';

ALTER TABLE calls
    ADD COLUMN started_by uuid REFERENCES users (id) ON DELETE SET NULL;

CREATE INDEX calls_started_by_idx ON calls (started_by, started_at DESC);

ALTER TABLE refunds
    ADD COLUMN decided_by    uuid REFERENCES users (id) ON DELETE SET NULL,
    ADD COLUMN decision_note text;

ALTER TABLE support_tickets
    ADD COLUMN resolution text;

CREATE TABLE audit_log (
    id          bigserial   PRIMARY KEY,
    at          timestamptz NOT NULL DEFAULT now(),
    -- Who did it. Kept as text too, so the entry survives the user being deleted.
    actor_id    uuid        REFERENCES users (id) ON DELETE SET NULL,
    actor_email text,
    actor_role  text,
    -- e.g. auth.login, refund.approved, booking.cancelled, ticket.claimed
    action      text        NOT NULL,
    target_type text,
    target_id   text,
    details     jsonb       NOT NULL DEFAULT '{}'::jsonb,
    -- api (a button), voice (the agent did it in a conversation), system
    source      text        NOT NULL DEFAULT 'api',
    ip          text
);

CREATE INDEX audit_log_at_idx     ON audit_log (at DESC);
CREATE INDEX audit_log_action_idx ON audit_log (action, at DESC);
CREATE INDEX audit_log_actor_idx  ON audit_log (actor_id, at DESC);
