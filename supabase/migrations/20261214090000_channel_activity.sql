BEGIN;
CREATE TABLE IF NOT EXISTS v7_private.channel_activity (
 tenant TEXT NOT NULL REFERENCES v7_private.tenants(tenant) ON DELETE CASCADE, trace TEXT NOT NULL, channel TEXT NOT NULL, account TEXT NOT NULL,
 stage TEXT NOT NULL, reason TEXT NOT NULL, receipt TEXT NOT NULL,
 stamp DOUBLE PRECISION NOT NULL, elapsed INTEGER,
 PRIMARY KEY(tenant,trace,stage)
);
CREATE INDEX IF NOT EXISTS activity_stamp ON v7_private.channel_activity(tenant,stamp);
CREATE INDEX IF NOT EXISTS activity_receipt ON v7_private.channel_activity(tenant,receipt);
ALTER TABLE v7_private.channel_activity ENABLE ROW LEVEL SECURITY;
ALTER TABLE v7_private.channel_activity FORCE ROW LEVEL SECURITY;
CREATE POLICY backend_access ON v7_private.channel_activity TO v7_backend
    USING (tenant=current_setting('v7.tenant',true))
    WITH CHECK (tenant=current_setting('v7.tenant',true));
REVOKE ALL ON v7_private.channel_activity FROM PUBLIC,anon,authenticated,service_role;
GRANT SELECT,INSERT,UPDATE,DELETE ON v7_private.channel_activity TO v7_backend;
COMMIT;
