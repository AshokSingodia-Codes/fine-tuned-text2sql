-- Least-privilege read-only PostgreSQL role template for Text-to-SQL Assistant.
-- Replace <CHANGE_ME_STRONG_PASSWORD> and <TARGET_DB> / <TARGET_SCHEMA> before running.
-- Never commit real passwords to version control.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 't2s_readonly') THEN
        CREATE ROLE t2s_readonly WITH LOGIN PASSWORD '<CHANGE_ME_STRONG_PASSWORD>'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION;
    END IF;
END
$$;

-- Tighten public defaults and explicitly revoke risky server-side capabilities
REVOKE ALL ON DATABASE <TARGET_DB> FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE pg_read_server_files, pg_write_server_files, pg_execute_server_program FROM t2s_readonly;

-- Allow connection + read-only schema usage
GRANT CONNECT ON DATABASE <TARGET_DB> TO t2s_readonly;
GRANT USAGE ON SCHEMA public TO t2s_readonly;

-- Grant strictly SELECT on existing tables (and future tables via ALTER DEFAULT PRIVILEGES)
GRANT SELECT ON ALL TABLES IN SCHEMA public TO t2s_readonly;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO t2s_readonly;

-- Explicitly revoke all write/DDL/execution privileges
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON ALL TABLES IN SCHEMA public FROM t2s_readonly;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM t2s_readonly;

-- Recommended per-role execution timeout safety net (ms)
ALTER ROLE t2s_readonly SET default_transaction_read_only = on;
ALTER ROLE t2s_readonly SET statement_timeout = '3000ms';
