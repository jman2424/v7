-- Staff takeover of web chat and WhatsApp. staff_takeovers says who holds a
-- conversation (channel '*' holds every chat of the business) and when a WhatsApp
-- customer last wrote. staff_messages holds staff replies for about two days, for
-- delivery to open web chats and duplicate protection; the lasting copy is in events.
BEGIN;
CREATE TABLE v7_private.staff_takeovers (
 tenant TEXT NOT NULL REFERENCES v7_private.tenants(tenant) ON DELETE CASCADE,
 channel TEXT NOT NULL CHECK (channel IN ('web','whatsapp','*')), session_id TEXT NOT NULL,
 mode TEXT NOT NULL DEFAULT '' CHECK (mode IN ('','human','ai')),
 holder TEXT NOT NULL DEFAULT '', holder_name TEXT NOT NULL DEFAULT '',
 claims INTEGER NOT NULL DEFAULT 0,
 started DOUBLE PRECISION NOT NULL DEFAULT 0, active DOUBLE PRECISION NOT NULL DEFAULT 0,
 ended DOUBLE PRECISION NOT NULL DEFAULT 0, inbound DOUBLE PRECISION NOT NULL DEFAULT 0,
 seen DOUBLE PRECISION NOT NULL DEFAULT 0, route TEXT NOT NULL DEFAULT '',
 PRIMARY KEY(tenant,channel,session_id)
);
CREATE TABLE v7_private.staff_messages (
 tenant TEXT NOT NULL REFERENCES v7_private.tenants(tenant) ON DELETE CASCADE,
 channel TEXT NOT NULL CHECK (channel IN ('web','whatsapp')), session_id TEXT NOT NULL,
 seq INTEGER NOT NULL, request_id TEXT NOT NULL, actor TEXT NOT NULL,
 body TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 4000),
 state TEXT NOT NULL CHECK (state IN ('sending','sent','failed','uncertain')),
 created DOUBLE PRECISION NOT NULL,
 PRIMARY KEY(tenant,channel,session_id,seq), UNIQUE(tenant,request_id)
);
ALTER TABLE v7_private.staff_takeovers ENABLE ROW LEVEL SECURITY;
ALTER TABLE v7_private.staff_takeovers FORCE ROW LEVEL SECURITY;
CREATE POLICY backend_access ON v7_private.staff_takeovers TO v7_backend
 USING (tenant=current_setting('v7.tenant',true))
 WITH CHECK (tenant=current_setting('v7.tenant',true));
REVOKE ALL ON v7_private.staff_takeovers FROM PUBLIC,anon,authenticated,service_role;
GRANT SELECT,INSERT,UPDATE,DELETE ON v7_private.staff_takeovers TO v7_backend;
ALTER TABLE v7_private.staff_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE v7_private.staff_messages FORCE ROW LEVEL SECURITY;
CREATE POLICY backend_access ON v7_private.staff_messages TO v7_backend
 USING (tenant=current_setting('v7.tenant',true))
 WITH CHECK (tenant=current_setting('v7.tenant',true));
REVOKE ALL ON v7_private.staff_messages FROM PUBLIC,anon,authenticated,service_role;
GRANT SELECT,INSERT,UPDATE,DELETE ON v7_private.staff_messages TO v7_backend;
COMMIT;
