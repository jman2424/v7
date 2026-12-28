-- Live ringing notifications when a phone, web or WhatsApp customer asks for a real person.
BEGIN;
CREATE TABLE v7_private.live_ring_alerts (
 tenant TEXT NOT NULL REFERENCES v7_private.tenants(tenant) ON DELETE CASCADE,
 id TEXT NOT NULL,
 channel TEXT NOT NULL CHECK (channel IN ('phone','web','whatsapp')),
 caller TEXT NOT NULL DEFAULT '',
 summary TEXT NOT NULL DEFAULT '',
 dial_state TEXT NOT NULL DEFAULT 'dashboard_only'
   CHECK (dial_state IN ('ringing_team','ringing_backup','dashboard_only','connected','missed')),
 action_section TEXT NOT NULL DEFAULT 'conversations',
 reference TEXT NOT NULL DEFAULT '',
 status TEXT NOT NULL DEFAULT 'ringing' CHECK (status IN ('ringing','answered','dismissed')),
 created DOUBLE PRECISION NOT NULL,
 expires DOUBLE PRECISION NOT NULL,
 PRIMARY KEY (tenant, id)
);
CREATE INDEX live_ring_alerts_active_idx ON v7_private.live_ring_alerts (tenant, status, expires DESC);
ALTER TABLE v7_private.live_ring_alerts ENABLE ROW LEVEL SECURITY;
ALTER TABLE v7_private.live_ring_alerts FORCE ROW LEVEL SECURITY;
CREATE POLICY backend_access ON v7_private.live_ring_alerts TO v7_backend
 USING (tenant=current_setting('v7.tenant',true))
 WITH CHECK (tenant=current_setting('v7.tenant',true));
REVOKE ALL ON v7_private.live_ring_alerts FROM PUBLIC,anon,authenticated,service_role;
GRANT SELECT,INSERT,UPDATE,DELETE ON v7_private.live_ring_alerts TO v7_backend;
COMMIT;
