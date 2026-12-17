-- Block TRUNCATE in addition to row-level UPDATE/DELETE on audit_log.
DROP TRIGGER IF EXISTS audit_log_no_truncate ON audit_log;
CREATE TRIGGER audit_log_no_truncate
BEFORE TRUNCATE ON audit_log
FOR EACH STATEMENT EXECUTE FUNCTION prevent_audit_log_mutation();

-- Create restricted backend runtime role with INSERT and SELECT only on audit_log.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
        CREATE ROLE app_user NOLOGIN;
    END IF;
END
$$;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM app_user;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM app_user;

GRANT USAGE ON SCHEMA public TO app_user;
GRANT SELECT ON users, datasets, dataset_owners, edges TO app_user;
GRANT SELECT, INSERT, UPDATE ON access_requests TO app_user;
GRANT SELECT, INSERT ON audit_log TO app_user;
GRANT USAGE, SELECT ON SEQUENCE audit_log_id_seq TO app_user;
GRANT SELECT, INSERT ON events TO app_user;
GRANT USAGE, SELECT ON SEQUENCE events_id_seq TO app_user;
