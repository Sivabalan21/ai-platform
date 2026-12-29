-- Runs once, when the Postgres volume is first created.
CREATE EXTENSION IF NOT EXISTS vector;

-- The API connects as this role. Superusers and BYPASSRLS roles skip row-level security,
-- which would switch off tenant isolation. The password is a local-only placeholder.
CREATE ROLE app_user LOGIN PASSWORD 'app_password' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
GRANT CONNECT ON DATABASE platform TO app_user;
GRANT USAGE ON SCHEMA public TO app_user;
