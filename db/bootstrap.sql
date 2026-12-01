-- Idempotent bootstrap: roles, databases, extensions, schema privileges.
-- Run as the superuser: psql -v owner_password=... -v app_password=... -f bootstrap.sql
\set ON_ERROR_STOP on

-- Owner role: LOGIN, owns the databases and runs migrations
SELECT format('CREATE ROLE openflow_owner LOGIN PASSWORD %L', :'owner_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'openflow_owner')
\gexec

-- App role: LOGIN, never bypasses RLS, never owns tables
SELECT format('CREATE ROLE openflow_app LOGIN NOBYPASSRLS PASSWORD %L', :'app_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'openflow_app')
\gexec

-- Databases (CREATE DATABASE cannot run inside a DO block); encoding and locale
-- are explicit so the result does not depend on template1 or the host environment
SELECT 'CREATE DATABASE openflow OWNER openflow_owner ENCODING ''UTF8'' TEMPLATE template0 LOCALE_PROVIDER builtin LOCALE ''C.UTF-8'''
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'openflow')
\gexec

SELECT 'CREATE DATABASE openflow_test OWNER openflow_owner ENCODING ''UTF8'' TEMPLATE template0 LOCALE_PROVIDER builtin LOCALE ''C.UTF-8'''
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'openflow_test')
\gexec

-- Per-database setup: citext and a locked-down public schema
\connect openflow
CREATE EXTENSION IF NOT EXISTS citext;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

\connect openflow_test
CREATE EXTENSION IF NOT EXISTS citext;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
