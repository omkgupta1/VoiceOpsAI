-- 0007: real flights from AirLabs alongside the seeded ones.
--
-- The flights table was only ever filled by scripts/seed.py: real airports and
-- airlines, but invented flight numbers and times. With an AirLabs key set, the
-- flight service syncs genuine departures on a few domestic routes instead (see
-- services/flight-mock/app/sync.py), and this migration gives those rows a home.
--
--   * `source` says where a row came from, so a status answer can be honest about
--     it and a reseed never has to guess which rows are real.
--   * `synced_at` says how fresh a real row is. A synced "ON_TIME" from six hours
--     ago is a different claim from one synced two minutes ago.
--
-- The existing UNIQUE (flight_number, scheduled_departure) is what makes the sync
-- an upsert: syncing the same window twice updates rows rather than duplicating.

ALTER TABLE flights
    ADD COLUMN source    text        NOT NULL DEFAULT 'seed',
    ADD COLUMN synced_at timestamptz,
    ADD CONSTRAINT flights_source_known CHECK (source IN ('seed', 'airlabs'));

-- Reschedule options and the sync's housekeeping both scan by route and time.
CREATE INDEX flights_route_departure_idx
    ON flights (origin, destination, scheduled_departure);

-- Calls made to paid-per-query third parties, per day and purpose.
--
-- AirLabs' free plan is 1,000 queries a month. Counting in Postgres rather than
-- in memory means a restart cannot forget what has been spent, and splitting by
-- purpose lets on-demand lookups be capped without starving the scheduled sync.
CREATE TABLE external_api_usage (
    provider text    NOT NULL,
    day      date    NOT NULL,
    purpose  text    NOT NULL,
    calls    integer NOT NULL DEFAULT 0,
    PRIMARY KEY (provider, day, purpose),
    CONSTRAINT external_api_usage_calls_non_negative CHECK (calls >= 0)
);
