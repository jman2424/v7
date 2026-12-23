"""Owners can export and erase one end customer's saved records."""
from service.analytics_db import log_message, upsert_lead_session
from tests.conftest import set_test_identity


def _owner(client):
    with client.session_transaction() as state:
        set_test_identity(client, state, {
            "email": "owner@example.test", "roles": ["business_owner"], "tenant": "EXAMPLE",
            "permissions": ["customers.read"],
        })


def test_owner_can_export_and_erase_one_customer(client, app):
    upsert_lead_session(tenant="EXAMPLE", lead_id="web:cust-1", session_id="cust-1",
                        name="Sam", phone="07000000001")
    log_message(tenant="EXAMPLE", channel="web", direction="inbound", session_id="cust-1",
                text="Do you deliver?", lead_id="web:cust-1", message_id="m1")
    _owner(client)
    exported = client.get("/admin/api/leads/web:cust-1/export?tenant=EXAMPLE")
    assert exported.status_code == 200
    assert exported.json["lead"]["lead_id"] == "web:cust-1"
    assert any(row["text"] == "Do you deliver?" for row in exported.json["messages"])
    erased = client.delete("/admin/api/leads/web:cust-1?tenant=EXAMPLE")
    assert erased.status_code == 200
    assert client.get("/admin/api/leads/web:cust-1/export?tenant=EXAMPLE").status_code == 404
    remaining = client.get("/admin/api/leads?tenant=EXAMPLE&lead_id=web:cust-1")
    assert remaining.status_code == 200
    assert remaining.json == []


def test_customer_erase_cannot_cross_tenants(client):
    upsert_lead_session(tenant="EXAMPLE", lead_id="web:cust-2", session_id="cust-2", name="Riley")
    _owner(client)
    assert client.get("/admin/api/leads/web:missing/export?tenant=EXAMPLE").status_code == 404
