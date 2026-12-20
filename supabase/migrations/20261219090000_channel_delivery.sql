BEGIN;
CREATE TABLE v7_private.channel_address_rules (
 tenant TEXT NOT NULL REFERENCES v7_private.tenants(tenant) ON DELETE CASCADE,
 channel TEXT NOT NULL, contact TEXT NOT NULL, reason TEXT NOT NULL, stamp DOUBLE PRECISION NOT NULL,
 PRIMARY KEY(tenant,channel,contact)
);
ALTER TABLE v7_private.channel_address_rules ENABLE ROW LEVEL SECURITY;
ALTER TABLE v7_private.channel_address_rules FORCE ROW LEVEL SECURITY;
CREATE POLICY backend_access ON v7_private.channel_address_rules TO v7_backend
 USING (tenant=current_setting('v7.tenant',true))
 WITH CHECK (tenant=current_setting('v7.tenant',true));
REVOKE ALL ON v7_private.channel_address_rules FROM PUBLIC,anon,authenticated,service_role;
GRANT SELECT,INSERT,UPDATE,DELETE ON v7_private.channel_address_rules TO v7_backend;
CREATE TABLE v7_private.channel_feedback (
 tenant TEXT NOT NULL REFERENCES v7_private.tenants(tenant) ON DELETE CASCADE,
 channel TEXT NOT NULL, receipt TEXT NOT NULL, status TEXT NOT NULL, stamp DOUBLE PRECISION NOT NULL,
 contact TEXT NOT NULL DEFAULT '', PRIMARY KEY(tenant,channel,receipt,status)
);
ALTER TABLE v7_private.channel_feedback ENABLE ROW LEVEL SECURITY;
ALTER TABLE v7_private.channel_feedback FORCE ROW LEVEL SECURITY;
CREATE POLICY backend_access ON v7_private.channel_feedback TO v7_backend
 USING (tenant=current_setting('v7.tenant',true))
 WITH CHECK (tenant=current_setting('v7.tenant',true));
REVOKE ALL ON v7_private.channel_feedback FROM PUBLIC,anon,authenticated,service_role;
GRANT SELECT,INSERT,UPDATE,DELETE ON v7_private.channel_feedback TO v7_backend;
CREATE INDEX channel_feedback_time ON v7_private.channel_feedback(tenant,stamp);
COMMIT;
