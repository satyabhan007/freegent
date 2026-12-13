-- Freegent quota / cost-control schema (PostgreSQL).
-- Mirrors plan.md section 8: providers, credentials, models, quotas, requests,
-- reservations.  Zero spend is enforced in the data model: requests.api_cost
-- is constrained to 0.
--
-- Run once against an empty database.

BEGIN;

-- --------------------------------------------------------------------------
-- Enumerations as CHECK constraints (avoids CREATE TYPE migration churn).
-- --------------------------------------------------------------------------
-- access_type : local | free_api | free_tier | paid
-- status      : draft | approved | blocked
-- unit        : rpm | tpm | rpd | tpd | cloud_credits | neurons

CREATE TABLE IF NOT EXISTS providers (
    id                 text        PRIMARY KEY,
    name               text        NOT NULL,
    access_type        text        NOT NULL DEFAULT 'free_tier'
        CHECK (access_type IN ('local', 'free_api', 'free_tier', 'paid')),
    status             text        NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'approved', 'blocked')),
    terms_reviewed_at  timestamptz,
    pricing_verified_at timestamptz,
    free_quota         jsonb,                 -- {rpm,tpm,rpd,tpd,cloud_credits,neurons}
    reset_tz           text,                   -- IANA tz, e.g. 'Asia/Kolkata'
    data_retention     text,                   -- none | ephemeral | local | 30d | ...
    capabilities       jsonb,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS providers_status_idx ON providers (status);

-- Credentials never store the secret itself, only a reference (env var name or
-- secret-manager path).
CREATE TABLE IF NOT EXISTS credentials (
    id           text        PRIMARY KEY,
    provider_id  text        NOT NULL REFERENCES providers (id) ON DELETE CASCADE,
    secret_ref   text        NOT NULL,
    owner        text,
    status       text        NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'blocked', 'expired')),
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (provider_id, secret_ref)
);

CREATE INDEX IF NOT EXISTS credentials_provider_idx ON credentials (provider_id);
CREATE INDEX IF NOT EXISTS credentials_status_idx ON credentials (status);

CREATE TABLE IF NOT EXISTS models (
    id                  text        PRIMARY KEY,
    provider_id         text        NOT NULL REFERENCES providers (id) ON DELETE CASCADE,
    upstream_id         text        NOT NULL,          -- provider-side model name
    capabilities        jsonb,                          -- {tasks, features, context_window}
    context_window      integer     CHECK (context_window IS NULL OR context_window > 0),
    -- NULL means unknown price. Both must be 0 for a zero-cost model.
    price_per_1k_input  numeric(12, 6)
        CHECK (price_per_1k_input IS NULL OR price_per_1k_input >= 0),
    price_per_1k_output numeric(12, 6)
        CHECK (price_per_1k_output IS NULL OR price_per_1k_output >= 0),
    pricing_verified_at timestamptz,
    status              text        NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'approved', 'blocked')),
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (provider_id, upstream_id)
);

CREATE INDEX IF NOT EXISTS models_provider_idx ON models (provider_id);
CREATE INDEX IF NOT EXISTS models_status_idx ON models (status);

-- One row per independent quota dimension.  `remaining` is the authoritative
-- local counter reconciled with provider responses.
CREATE TABLE IF NOT EXISTS quotas (
    id          bigserial    PRIMARY KEY,
    provider_id text         NOT NULL REFERENCES providers (id) ON DELETE CASCADE,
    account_id  text         NOT NULL,
    unit        text         NOT NULL
        CHECK (unit IN ('rpm', 'tpm', 'rpd', 'tpd', 'cloud_credits', 'neurons')),
    "limit"     numeric      NOT NULL CHECK ("limit" >= 0),
    period      text         NOT NULL
        CHECK (period IN ('minute', 'day', 'billing_cycle', 'manual')),
    reset_at    timestamptz,
    remaining   numeric      NOT NULL DEFAULT 0,
    created_at  timestamptz  NOT NULL DEFAULT now(),
    updated_at  timestamptz  NOT NULL DEFAULT now(),
    UNIQUE (provider_id, account_id, unit, period)
);

CREATE INDEX IF NOT EXISTS quotas_provider_idx ON quotas (provider_id);
CREATE INDEX IF NOT EXISTS quotas_reset_idx ON quotas (reset_at);

CREATE TABLE IF NOT EXISTS requests (
    id            bigserial    PRIMARY KEY,
    request_uid   text         NOT NULL UNIQUE,       -- idempotency key / request id
    task_type     text,
    profile       text
        CHECK (profile IS NULL OR profile IN
               ('fast', 'balanced', 'coding', 'reasoning', 'long-context', 'sensitive-local')),
    privacy_level text,
    provider_id   text         REFERENCES providers (id) ON DELETE SET NULL,
    model_id      text         REFERENCES models (id) ON DELETE SET NULL,
    credential_id text         REFERENCES credentials (id) ON DELETE SET NULL,
    input_tokens  integer      NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
    output_tokens integer      NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
    status        text         NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'ok', 'error', 'blocked', 'cached',
                          'capacity_exhausted', 'zero_cost_violation')),
    http_status   integer,
    -- Hard invariant: no billable API cost is ever recorded. The gateway must
    -- reject paid routes before this point.
    api_cost      numeric(12, 6) NOT NULL DEFAULT 0 CHECK (api_cost = 0),
    latency_ms    integer,
    cache_hit     boolean      NOT NULL DEFAULT false,
    created_at    timestamptz  NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS requests_created_idx ON requests (created_at);
CREATE INDEX IF NOT EXISTS requests_provider_idx ON requests (provider_id);
CREATE INDEX IF NOT EXISTS requests_model_idx ON requests (model_id);
CREATE INDEX IF NOT EXISTS requests_task_idx ON requests (task_type);
CREATE INDEX IF NOT EXISTS requests_status_idx ON requests (status);

-- Reservations hold quota atomically before a request runs; commit reconciles
-- against actual usage, release returns the reservation, expiry is swept.
CREATE TABLE IF NOT EXISTS reservations (
    id          text        PRIMARY KEY,             -- matches ledger reservation id
    quota_id    bigint      NOT NULL REFERENCES quotas (id) ON DELETE CASCADE,
    request_id  bigint      REFERENCES requests (id) ON DELETE SET NULL,
    amount      jsonb       NOT NULL,                -- {dimension: amount}
    actual      jsonb,
    status      text        NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'committed', 'released', 'expired')),
    expires_at  timestamptz,
    created_at  timestamptz NOT NULL DEFAULT now(),
    committed_at timestamptz,
    released_at  timestamptz
);

CREATE INDEX IF NOT EXISTS reservations_quota_idx ON reservations (quota_id);
CREATE INDEX IF NOT EXISTS reservations_status_idx ON reservations (status);
CREATE INDEX IF NOT EXISTS reservations_expiry_idx ON reservations (expires_at);

-- --------------------------------------------------------------------------
-- updated_at maintenance
-- --------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS trigger AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS providers_updated_at ON providers;
CREATE TRIGGER providers_updated_at
    BEFORE UPDATE ON providers
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS credentials_updated_at ON credentials;
CREATE TRIGGER credentials_updated_at
    BEFORE UPDATE ON credentials
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS models_updated_at ON models;
CREATE TRIGGER models_updated_at
    BEFORE UPDATE ON models
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS quotas_updated_at ON quotas;
CREATE TRIGGER quotas_updated_at
    BEFORE UPDATE ON quotas
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

COMMIT;
