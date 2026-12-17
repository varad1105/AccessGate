-- Filter index for sensitivity and layer queries on GET /api/datasets.
CREATE INDEX IF NOT EXISTS datasets_sensitivity_layer_idx
    ON datasets (sensitivity, layer);

-- Prefer pg_trgm GIN indexes for case-insensitive substring ILIKE searches;
-- fall back to plain lowercase pattern indexes if pg_trgm cannot be enabled.
DO $$
BEGIN
    CREATE EXTENSION IF NOT EXISTS pg_trgm;
    CREATE INDEX IF NOT EXISTS datasets_name_trgm_idx
        ON datasets USING gin (name gin_trgm_ops);
    CREATE INDEX IF NOT EXISTS datasets_description_trgm_idx
        ON datasets USING gin (description gin_trgm_ops);
EXCEPTION
    WHEN insufficient_privilege OR undefined_file OR feature_not_supported OR undefined_object THEN
        CREATE INDEX IF NOT EXISTS datasets_name_lower_idx
            ON datasets (lower(name) text_pattern_ops);
        CREATE INDEX IF NOT EXISTS datasets_description_lower_idx
            ON datasets (lower(description) text_pattern_ops);
END
$$;
