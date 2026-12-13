-- Record-level access labels in PostgreSQL (plan R1, D-71; Track A's RFC-K1-v1.1 §3.1).
-- One row per K1 record of a release, copied from Track A's verified `security_metadata.jsonl` (k1-security/1).
-- Deny by default: a record with no row here is visible to no role. Labels belong to one release: deleting the
-- release (a reload, --replaces) deletes its labels, so the store never serves a release with another's labels.
-- Loaded and checked by platform/load_security.py, which applies this file; safe to run again.

CREATE TABLE IF NOT EXISTS k1_security_sources (
    release            text PRIMARY KEY REFERENCES k1_releases ON DELETE CASCADE,
    sidecars_manifest  jsonb NOT NULL,                   -- sidecars-manifest.json as verified
    security_sha256    char(64) NOT NULL,                -- SHA-256 of security_metadata.jsonl
    rows               integer NOT NULL CHECK (rows >= 0),
    loaded_at          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS k1_security (
    security_id    bigserial PRIMARY KEY,
    release        text NOT NULL REFERENCES k1_security_sources ON DELETE CASCADE,
    record_type    text NOT NULL CHECK (record_type IN ('file', 'page', 'parent', 'table', 'form', 'chunk')),
    file_id        text NOT NULL,
    record_id      text,                                 -- null for page rows
    page           integer,                              -- set for page rows
    sensitivity    text NOT NULL,                        -- tier: technical_standard, operational_internal, ...
    allowed_roles  text[] NOT NULL,
    whole_document_roles text[],                         -- file rows: the roles of the file's most restrictive record
    decision       text NOT NULL,                        -- signal, inherited or baseline
    record         jsonb NOT NULL,                       -- the whole k1-security/1 row
    CHECK ((record_type = 'page') = (page IS NOT NULL AND record_id IS NULL))
);

CREATE UNIQUE INDEX IF NOT EXISTS k1_security_key
    ON k1_security (release, record_type, file_id, record_id, page) NULLS NOT DISTINCT;
CREATE INDEX IF NOT EXISTS k1_security_record ON k1_security (record_type, record_id);
CREATE INDEX IF NOT EXISTS k1_security_roles ON k1_security USING gin (allowed_roles);

-- Retrieval for role :role (filter before ranking, RFC §3 point 2):
--   SELECT c.* FROM chunks c JOIN k1_security s ON s.record_type = 'chunk' AND s.record_id = c.chunk_id
--   WHERE :role = ANY (s.allowed_roles)
