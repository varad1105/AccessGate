-- Enforce at most one active (pending or approved) request per consumer and dataset.
CREATE UNIQUE INDEX IF NOT EXISTS access_requests_active_unique_idx
    ON access_requests (consumer_id, dataset_id)
    WHERE status IN ('pending', 'approved');

CREATE INDEX IF NOT EXISTS access_requests_consumer_created_idx
    ON access_requests (consumer_id, created_at DESC);

CREATE INDEX IF NOT EXISTS access_requests_dataset_status_idx
    ON access_requests (dataset_id, status);

CREATE INDEX IF NOT EXISTS access_requests_status_expires_idx
    ON access_requests (status, expires_at)
    WHERE status = 'approved';

CREATE INDEX IF NOT EXISTS audit_log_request_id_id_idx
    ON audit_log (request_id, id DESC);
