CREATE TABLE IF NOT EXISTS users (
    id text PRIMARY KEY,
    username text NOT NULL UNIQUE,
    password_hash text NOT NULL,
    role text NOT NULL CHECK (role IN ('consumer', 'owner', 'auditor')),
    display_name text NOT NULL
);

CREATE TABLE IF NOT EXISTS datasets (
    id text PRIMARY KEY,
    name text NOT NULL,
    layer text NOT NULL,
    sensitivity text NOT NULL CHECK (
        sensitivity IN ('public', 'internal', 'personal', 'restricted')
    ),
    description text NOT NULL,
    row_count_approx bigint NOT NULL CHECK (row_count_approx >= 0),
    last_updated date NOT NULL
);

CREATE TABLE IF NOT EXISTS dataset_owners (
    dataset_id text NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
    person_name text NOT NULL,
    PRIMARY KEY (dataset_id, person_name)
);

CREATE TABLE IF NOT EXISTS edges (
    source_id text NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
    target_id text NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
    PRIMARY KEY (source_id, target_id)
);

CREATE INDEX IF NOT EXISTS edges_source_id_idx ON edges (source_id);
CREATE INDEX IF NOT EXISTS edges_target_id_idx ON edges (target_id);

CREATE TABLE IF NOT EXISTS access_requests (
    id uuid PRIMARY KEY,
    dataset_id text NOT NULL REFERENCES datasets(id),
    consumer_id text NOT NULL REFERENCES users(id),
    purpose text NOT NULL CHECK (length(purpose) >= 20),
    requested_days integer NOT NULL CHECK (requested_days BETWEEN 1 AND 90),
    granted_days integer CHECK (
        granted_days IS NULL OR granted_days BETWEEN 1 AND requested_days
    ),
    status text NOT NULL CHECK (
        status IN ('pending', 'approved', 'denied', 'revoked', 'expired')
    ),
    decided_by text REFERENCES users(id),
    decided_at timestamptz,
    expires_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    CHECK (status NOT IN ('approved', 'revoked', 'expired') OR granted_days IS NOT NULL),
    CHECK (status NOT IN ('pending', 'denied') OR granted_days IS NULL)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id bigserial PRIMARY KEY,
    request_id uuid NOT NULL REFERENCES access_requests(id),
    actor_id text REFERENCES users(id),
    actor_label text NOT NULL,
    at timestamptz NOT NULL DEFAULT now(),
    from_state text CHECK (
        from_state IS NULL OR from_state IN ('pending', 'approved', 'denied', 'revoked', 'expired')
    ),
    to_state text NOT NULL CHECK (
        to_state IN ('pending', 'approved', 'denied', 'revoked', 'expired')
    ),
    reason text NOT NULL DEFAULT '',
    requested_days integer NOT NULL CHECK (requested_days BETWEEN 1 AND 90),
    granted_days integer CHECK (
        granted_days IS NULL OR granted_days BETWEEN 1 AND requested_days
    )
);

CREATE OR REPLACE FUNCTION prevent_audit_log_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only';
END;
$$;

DROP TRIGGER IF EXISTS audit_log_append_only ON audit_log;
CREATE TRIGGER audit_log_append_only
BEFORE UPDATE OR DELETE ON audit_log
FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation();

CREATE TABLE IF NOT EXISTS events (
    id bigserial PRIMARY KEY,
    user_id text NOT NULL REFERENCES users(id),
    request_id uuid NOT NULL REFERENCES access_requests(id),
    type text NOT NULL,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS events_user_replay_idx ON events (user_id, id);
CREATE INDEX IF NOT EXISTS events_request_id_idx ON events (request_id);
