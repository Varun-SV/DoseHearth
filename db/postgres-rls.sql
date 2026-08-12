-- Optional PostgreSQL row-level-security hardening for the multi-household
-- profile.
--
-- DO NOT APPLY THIS YET.
--
-- These policies deny every row unless the connection has set
-- `app.household_id`. The server does not set it: household scoping is
-- currently enforced in the application layer, where every query filters on
-- `household_id` and the behaviour is covered by tests. Applying this file
-- against the current server would make each query return nothing.
--
-- It is kept because it records the intended defence in depth for the
-- multi-household and care-organization deployments described in
-- docs/threat-model.md. Turning it on requires three things first:
--
--   1. The request path issues `SET LOCAL app.household_id = <uuid>` on the
--      connection at the start of every transaction.
--   2. The runtime database role is separate from the migration role, and is
--      not the table owner or a BYPASSRLS role.
--   3. Isolation tests prove a second household cannot read the first.
--
-- The table list is derived from dosehearth.models. Keep the two in step: a
-- new household-scoped table that is missing here would be unprotected once
-- this file is in use.

DO $$
DECLARE
  target text;
BEGIN
  FOREACH target IN ARRAY ARRAY[
    'profiles', 'memberships', 'auth_sessions', 'account_profile_links',
    'profile_access_grants', 'medications', 'regimens', 'stock_lots',
    'dose_events', 'inventory_transactions', 'audit_events', 'ai_settings'
  ]
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', target);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', target);
    EXECUTE format(
      'CREATE POLICY household_isolation ON %I '
      'USING (household_id = nullif(current_setting(''app.household_id'', true), '''')::uuid) '
      'WITH CHECK (household_id = nullif(current_setting(''app.household_id'', true), '''')::uuid)',
      target
    );
  END LOOP;
END $$;

ALTER TABLE households ENABLE ROW LEVEL SECURITY;
ALTER TABLE households FORCE ROW LEVEL SECURITY;
CREATE POLICY household_self ON households
  USING (id = nullif(current_setting('app.household_id', true), '')::uuid)
  WITH CHECK (id = nullif(current_setting('app.household_id', true), '')::uuid);
