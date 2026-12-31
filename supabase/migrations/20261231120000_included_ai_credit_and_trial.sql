-- Included monthly AI credit, one trial per business, and trial spend ceiling.
BEGIN;
CREATE TABLE v7_private.billing_included_credit (
  tenant TEXT PRIMARY KEY REFERENCES v7_private.tenants(tenant),
  trial_used INTEGER NOT NULL DEFAULT 0 CHECK(trial_used IN (0,1)),
  trial_active INTEGER NOT NULL DEFAULT 0 CHECK(trial_active IN (0,1)),
  trial_remaining_nano_gbp BIGINT NOT NULL DEFAULT 0 CHECK(trial_remaining_nano_gbp>=0),
  included_remaining_nano_gbp BIGINT NOT NULL DEFAULT 0 CHECK(included_remaining_nano_gbp>=0),
  period_key TEXT NOT NULL DEFAULT '',
  updated_utc TEXT NOT NULL
);
CREATE TABLE v7_private.billing_included_grants (
  tenant TEXT NOT NULL REFERENCES v7_private.billing_included_credit(tenant),
  grant_key TEXT NOT NULL,
  kind TEXT NOT NULL CHECK(kind IN ('trial','included')),
  credit_nano_gbp BIGINT NOT NULL CHECK(credit_nano_gbp>0),
  reversed_nano_gbp BIGINT NOT NULL DEFAULT 0 CHECK(reversed_nano_gbp>=0),
  invoice_id TEXT NOT NULL DEFAULT '',
  payment_id TEXT NOT NULL DEFAULT '',
  created_utc TEXT NOT NULL,
  PRIMARY KEY (tenant, grant_key),
  CHECK(reversed_nano_gbp<=credit_nano_gbp)
);
CREATE INDEX billing_included_grants_invoice ON v7_private.billing_included_grants(tenant, invoice_id);
DO $secure_tables$
DECLARE table_name TEXT; api_role TEXT;
BEGIN
  FOREACH table_name IN ARRAY ARRAY['billing_included_credit','billing_included_grants'] LOOP
    EXECUTE format('ALTER TABLE v7_private.%I ENABLE ROW LEVEL SECURITY', table_name);
    EXECUTE format('ALTER TABLE v7_private.%I FORCE ROW LEVEL SECURITY', table_name);
    EXECUTE format('CREATE POLICY backend_access ON v7_private.%I TO v7_backend USING (tenant=current_setting(''v7.tenant'',true)) WITH CHECK (tenant=current_setting(''v7.tenant'',true))', table_name);
    EXECUTE format('REVOKE ALL ON v7_private.%I FROM PUBLIC', table_name);
    FOREACH api_role IN ARRAY ARRAY['anon','authenticated','service_role'] LOOP
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=api_role) THEN
        EXECUTE format('REVOKE ALL ON v7_private.%I FROM %I', table_name, api_role);
      END IF;
    END LOOP;
    EXECUTE format('GRANT SELECT,INSERT,UPDATE,DELETE ON v7_private.%I TO v7_backend', table_name);
  END LOOP;
END
$secure_tables$;
COMMIT;
