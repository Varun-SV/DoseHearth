#!/bin/sh
set -eu

: "${POSTGRES_USER:?POSTGRES_USER is required}"
: "${POSTGRES_DB:?POSTGRES_DB is required}"
: "${DOSEHEARTH_RUNTIME_DATABASE_USER:?runtime database user is required}"
: "${DOSEHEARTH_RUNTIME_DATABASE_PASSWORD:?runtime database password is required}"
: "${DOSEHEARTH_MIGRATION_DATABASE_USER:?migration database user is required}"
: "${DOSEHEARTH_MIGRATION_DATABASE_PASSWORD:?migration database password is required}"
: "${DOSEHEARTH_BACKUP_DATABASE_USER:?backup database user is required}"
: "${DOSEHEARTH_BACKUP_DATABASE_PASSWORD:?backup database password is required}"
: "${DOSEHEARTH_RESTORE_DATABASE_USER:?restore database user is required}"
: "${DOSEHEARTH_RESTORE_DATABASE_PASSWORD:?restore database password is required}"

psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --set=ON_ERROR_STOP=1 \
  --set=database_name="$POSTGRES_DB" \
  --set=admin_user="$POSTGRES_USER" \
  --set=runtime_user="$DOSEHEARTH_RUNTIME_DATABASE_USER" \
  --set=runtime_password="$DOSEHEARTH_RUNTIME_DATABASE_PASSWORD" \
  --set=migration_user="$DOSEHEARTH_MIGRATION_DATABASE_USER" \
  --set=migration_password="$DOSEHEARTH_MIGRATION_DATABASE_PASSWORD" \
  --set=backup_user="$DOSEHEARTH_BACKUP_DATABASE_USER" \
  --set=backup_password="$DOSEHEARTH_BACKUP_DATABASE_PASSWORD" \
  --set=restore_user="$DOSEHEARTH_RESTORE_DATABASE_USER" \
  --set=restore_password="$DOSEHEARTH_RESTORE_DATABASE_PASSWORD" <<'SQL'
SELECT format(
  'CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS',
  :'runtime_user', :'runtime_password'
) WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'runtime_user') \gexec
SELECT format(
  'ALTER ROLE %I WITH LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS',
  :'runtime_user', :'runtime_password'
) \gexec

SELECT format(
  'CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT BYPASSRLS',
  :'migration_user', :'migration_password'
) WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'migration_user') \gexec
SELECT format(
  'ALTER ROLE %I WITH LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE INHERIT BYPASSRLS',
  :'migration_user', :'migration_password'
) \gexec

SELECT format(
  'CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT BYPASSRLS',
  :'backup_user', :'backup_password'
) WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'backup_user') \gexec
SELECT format(
  'ALTER ROLE %I WITH LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT BYPASSRLS',
  :'backup_user', :'backup_password'
) \gexec

SELECT format(
  'CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER CREATEDB NOCREATEROLE NOINHERIT BYPASSRLS',
  :'restore_user', :'restore_password'
) WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'restore_user') \gexec
SELECT format(
  'ALTER ROLE %I WITH LOGIN PASSWORD %L NOSUPERUSER CREATEDB NOCREATEROLE NOINHERIT BYPASSRLS',
  :'restore_user', :'restore_password'
) \gexec

-- On a fresh volume there is nothing to reassign yet. On a volume carried
-- over from before this role split existed, every table is still owned by
-- the admin bootstrap user this script connects as: the migration role
-- could not even read alembic_version, let alone ALTER an existing table,
-- without owning it (a plain GRANT does not cover schema-changing DDL).
-- Idempotent: once ownership has moved to the migration role, this is a
-- no-op on every later run.
SELECT format('REASSIGN OWNED BY %I TO %I', :'admin_user', :'migration_user') \gexec

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SELECT format(
  'GRANT CONNECT ON DATABASE %I TO %I, %I, %I, %I',
  :'database_name', :'runtime_user', :'migration_user', :'backup_user', :'restore_user'
) \gexec
SELECT format('GRANT USAGE ON SCHEMA public TO %I', :'runtime_user') \gexec
SELECT format('GRANT USAGE, CREATE ON SCHEMA public TO %I', :'migration_user') \gexec
SELECT format('GRANT USAGE ON SCHEMA public TO %I', :'backup_user') \gexec

SELECT format(
  'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
  'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO %I',
  :'migration_user', :'runtime_user'
) \gexec
SELECT format(
  'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
  'GRANT USAGE, SELECT ON SEQUENCES TO %I',
  :'migration_user', :'runtime_user'
) \gexec
SELECT format(
  'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT SELECT ON TABLES TO %I',
  :'migration_user', :'backup_user'
) \gexec

-- ALTER DEFAULT PRIVILEGES only reaches objects the migration role creates
-- from here on. Tables it just inherited via REASSIGN OWNED BY above need
-- the same grants applied explicitly so the runtime and backup roles are
-- not left unable to read or write data that already existed.
SELECT format(
  'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO %I',
  :'runtime_user'
) \gexec
SELECT format(
  'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO %I',
  :'runtime_user'
) \gexec
SELECT format('GRANT SELECT ON ALL TABLES IN SCHEMA public TO %I', :'backup_user') \gexec
SQL
