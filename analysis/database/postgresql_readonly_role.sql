-- Template for the future PostgreSQL-backed read-only data API.
-- Run as a database administrator after replacing the placeholders.
-- Never commit a password to this file or invoke it against production as-is.

BEGIN;

CREATE ROLE fusion_api_ro
    LOGIN
    NOSUPERUSER
    NOCREATEDB
    NOCREATEROLE
    NOINHERIT
    NOREPLICATION
    NOBYPASSRLS;

ALTER ROLE fusion_api_ro SET default_transaction_read_only = on;
ALTER ROLE fusion_api_ro SET statement_timeout = '30s';
ALTER ROLE fusion_api_ro SET lock_timeout = '5s';
ALTER ROLE fusion_api_ro SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE fusion_api_ro SET search_path = fusion_agent_api, pg_catalog;

-- Replace fusion_database with the actual database name.
GRANT CONNECT ON DATABASE fusion_database TO fusion_api_ro;
GRANT USAGE ON SCHEMA fusion_agent_api TO fusion_api_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA fusion_agent_api TO fusion_api_ro;

ALTER DEFAULT PRIVILEGES IN SCHEMA fusion_agent_api
    GRANT SELECT ON TABLES TO fusion_api_ro;

-- The role intentionally receives no CREATE, INSERT, UPDATE, DELETE, TRUNCATE,
-- REFERENCES, TRIGGER, TEMPORARY, function EXECUTE, or base-schema privileges.

COMMIT;
