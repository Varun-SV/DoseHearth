CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE households (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name text NOT NULL,
  default_locale text NOT NULL DEFAULT 'en',
  default_timezone text NOT NULL DEFAULT 'UTC',
  audit_level text NOT NULL DEFAULT 'standard' CHECK (audit_level IN ('minimum', 'standard', 'detailed')),
  push_relay_enabled boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE accounts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  login_name text NOT NULL UNIQUE,
  password_hash text,
  oidc_subject text UNIQUE,
  disabled_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (password_hash IS NOT NULL OR oidc_subject IS NOT NULL)
);

CREATE TABLE profiles (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  household_id uuid NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  profile_type text NOT NULL CHECK (profile_type IN ('adult', 'child', 'dependent_adult', 'pet')),
  display_name text NOT NULL,
  timezone text,
  locale text,
  archived_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE memberships (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  household_id uuid NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  role text NOT NULL CHECK (role IN ('manager', 'member', 'caregiver', 'guest')),
  permissions jsonb NOT NULL DEFAULT '{}'::jsonb,
  expires_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (household_id, account_id)
);

CREATE TABLE documents (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  household_id uuid NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  profile_id uuid NOT NULL REFERENCES profiles(id),
  document_type text NOT NULL,
  object_key text NOT NULL,
  media_type text NOT NULL,
  sha256 text NOT NULL,
  source_locale text,
  status text NOT NULL DEFAULT 'uploaded' CHECK (status IN ('uploaded', 'processing', 'needs_review', 'reviewed', 'failed')),
  captured_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (household_id, sha256)
);

CREATE TABLE extracted_fields (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  household_id uuid NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  document_id uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  field_path text NOT NULL,
  raw_value text,
  normalized_value jsonb,
  page_number integer,
  bounding_geometry jsonb,
  confidence numeric(5,4),
  provenance jsonb NOT NULL,
  review_state text NOT NULL DEFAULT 'unreviewed' CHECK (review_state IN ('unreviewed', 'confirmed', 'corrected', 'rejected')),
  reviewed_by uuid REFERENCES accounts(id),
  reviewed_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE medications (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  household_id uuid NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  exact_wording text NOT NULL,
  active_ingredient text,
  strength_value numeric,
  strength_unit text,
  dose_form text,
  identifiers jsonb NOT NULL DEFAULT '[]'::jsonb,
  custom_metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE prescription_versions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  household_id uuid NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  profile_id uuid NOT NULL REFERENCES profiles(id),
  source_document_id uuid REFERENCES documents(id),
  version_number integer NOT NULL,
  status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'superseded', 'stopped', 'rejected')),
  instructions_as_written text,
  structured_data jsonb NOT NULL,
  activated_by uuid REFERENCES accounts(id),
  activated_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (profile_id, version_number)
);

CREATE TABLE regimens (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  household_id uuid NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  prescription_version_id uuid NOT NULL REFERENCES prescription_versions(id),
  medication_id uuid NOT NULL REFERENCES medications(id),
  schedule_rule jsonb NOT NULL,
  allowed_actions jsonb NOT NULL,
  inventory_consumption jsonb,
  home_timezone text NOT NULL,
  timezone_behavior text NOT NULL CHECK (timezone_behavior IN ('home', 'travel_local', 'elapsed')),
  start_at timestamptz NOT NULL,
  end_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE stock_lots (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  household_id uuid NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  medication_id uuid NOT NULL REFERENCES medications(id),
  canonical_unit text NOT NULL,
  quantity numeric NOT NULL CHECK (quantity >= 0),
  packaging_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
  batch_number text,
  expires_on date,
  acquired_on date,
  location text,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE dose_events (
  id uuid PRIMARY KEY,
  household_id uuid NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  profile_id uuid NOT NULL REFERENCES profiles(id),
  regimen_id uuid NOT NULL REFERENCES regimens(id),
  occurrence_id uuid NOT NULL,
  action text NOT NULL,
  occurred_at timestamptz NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  device_id uuid NOT NULL,
  device_sequence bigint NOT NULL,
  details jsonb NOT NULL DEFAULT '{}'::jsonb,
  correction_of uuid REFERENCES dose_events(id),
  UNIQUE (household_id, device_id, device_sequence)
);

CREATE TABLE inventory_transactions (
  id uuid PRIMARY KEY,
  household_id uuid NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  stock_lot_id uuid NOT NULL REFERENCES stock_lots(id),
  dose_event_id uuid REFERENCES dose_events(id),
  transaction_type text NOT NULL CHECK (transaction_type IN ('purchase', 'consume', 'adjust', 'discard', 'expire', 'correction')),
  quantity_delta numeric NOT NULL,
  canonical_unit text NOT NULL,
  occurred_at timestamptz NOT NULL,
  details jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE share_grants (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  household_id uuid NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  token_hash text NOT NULL UNIQUE,
  scope jsonb NOT NULL,
  expires_at timestamptz NOT NULL,
  revoked_at timestamptz,
  created_by uuid NOT NULL REFERENCES accounts(id),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE audit_events (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  household_id uuid NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  actor_account_id uuid REFERENCES accounts(id),
  event_type text NOT NULL,
  target_type text,
  target_id uuid,
  security_mandatory boolean NOT NULL DEFAULT false,
  details jsonb NOT NULL DEFAULT '{}'::jsonb,
  occurred_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX profiles_household_idx ON profiles(household_id);
CREATE INDEX documents_household_profile_idx ON documents(household_id, profile_id);
CREATE INDEX prescriptions_household_profile_idx ON prescription_versions(household_id, profile_id);
CREATE INDEX dose_events_household_occurrence_idx ON dose_events(household_id, occurrence_id);
CREATE INDEX audit_events_household_time_idx ON audit_events(household_id, occurred_at DESC);

ALTER TABLE profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE memberships ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE extracted_fields ENABLE ROW LEVEL SECURITY;
ALTER TABLE medications ENABLE ROW LEVEL SECURITY;
ALTER TABLE prescription_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE regimens ENABLE ROW LEVEL SECURITY;
ALTER TABLE stock_lots ENABLE ROW LEVEL SECURITY;
ALTER TABLE dose_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE inventory_transactions ENABLE ROW LEVEL SECURITY;
ALTER TABLE share_grants ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY;

ALTER TABLE households ENABLE ROW LEVEL SECURITY;
ALTER TABLE households FORCE ROW LEVEL SECURITY;
CREATE POLICY household_self ON households
  USING (id = nullif(current_setting('app.household_id', true), '')::uuid)
  WITH CHECK (id = nullif(current_setting('app.household_id', true), '')::uuid);

DO $$
DECLARE
  table_name text;
BEGIN
  FOREACH table_name IN ARRAY ARRAY[
    'profiles', 'memberships', 'documents', 'extracted_fields', 'medications',
    'prescription_versions', 'regimens', 'stock_lots', 'dose_events',
    'inventory_transactions', 'share_grants', 'audit_events'
  ]
  LOOP
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', table_name);
    EXECUTE format(
      'CREATE POLICY household_isolation ON %I USING (household_id = nullif(current_setting(''app.household_id'', true), '''')::uuid) WITH CHECK (household_id = nullif(current_setting(''app.household_id'', true), '''')::uuid)',
      table_name
    );
  END LOOP;
END $$;
