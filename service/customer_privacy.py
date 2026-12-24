"""Owner-operated export and erasure of one end customer's saved records."""
from __future__ import annotations

from typing import Any

from service import analytics_db, session_store
from service.analytics_db import get_leads
from service.conversation_memory import ConversationMemory


def export_customer(container, tenant: str, lead_id: str) -> dict[str, Any] | None:
    """Return the saved records for one tenant lead, or None if it is missing."""
    lead = _analytics_lead(tenant, lead_id)
    if lead is None:
        return None
    session_id = lead.get("last_session_id") or ""
    crm = container.crm.find_by_session(tenant, session_id) if session_id else None
    return {
        "tenant": tenant,
        "lead": lead,
        "crm": crm,
        "messages": _messages(tenant, lead_id, session_id),
        "action_requests": _action_requests(tenant, lead, crm),
    }


def erase_customer(container, tenant: str, lead_id: str) -> bool:
    """Delete one tenant lead and the conversation records tied to it."""
    exported = export_customer(container, tenant, lead_id)
    if exported is None:
        return False
    session_id = exported["lead"].get("last_session_id") or ""
    crm = exported.get("crm") or {}
    _delete_messages(tenant, lead_id, session_id)
    if session_id:
        from service.staff_takeover import erase
        erase(tenant, session_id)
    _delete_analytics_lead(tenant, lead_id)
    if crm.get("id"):
        container.crm.delete_lead(tenant, crm["id"])
    if session_id:
        ConversationMemory(container.storage, tenant).clear(session_id)
        stripped = session_id.split(":", 1)[-1]
        if stripped != session_id:
            ConversationMemory(container.storage, tenant).clear(stripped)
    _delete_action_requests(tenant, exported["lead"], crm)
    return True


def _analytics_lead(tenant: str, lead_id: str) -> dict[str, Any] | None:
    rows = get_leads(tenant=tenant, limit=1, lead_id=lead_id)
    return rows[0] if rows else None


def _messages(tenant: str, lead_id: str, session_id: str) -> list[dict[str, Any]]:
    analytics_db._ensure_ready()
    tenant_n = analytics_db._norm_tenant(tenant)
    if analytics_db._using_postgres():
        with session_store.postgres_connection(tenant_n) as con:
            rows = analytics_db._pg_rows(
                con,
                "SELECT ts_utc, channel, session_id, event_type, intent, text, lead_id "
                "FROM v7_private.events WHERE tenant=%s AND (lead_id=%s OR session_id=%s) "
                "ORDER BY ts_utc",
                (tenant_n, lead_id, session_id or lead_id),
            )
        return rows
    with analytics_db._conn() as con:
        rows = con.execute(
            "SELECT ts_utc, channel, session_id, event_type, intent, text, lead_id "
            "FROM events WHERE tenant=? AND (lead_id=? OR session_id=?) ORDER BY ts_utc",
            (tenant_n, lead_id, session_id or lead_id),
        ).fetchall()
    return [dict(row) for row in rows]


def _delete_messages(tenant: str, lead_id: str, session_id: str) -> None:
    analytics_db._ensure_ready()
    tenant_n = analytics_db._norm_tenant(tenant)
    if analytics_db._using_postgres():
        with session_store.postgres_connection(tenant_n) as con:
            con.execute(
                "DELETE FROM v7_private.events WHERE tenant=%s AND (lead_id=%s OR session_id=%s)",
                (tenant_n, lead_id, session_id or lead_id),
            )
        return
    with analytics_db._conn() as con:
        con.execute(
            "DELETE FROM events WHERE tenant=? AND (lead_id=? OR session_id=?)",
            (tenant_n, lead_id, session_id or lead_id),
        )


def _delete_analytics_lead(tenant: str, lead_id: str) -> None:
    analytics_db._ensure_ready()
    tenant_n = analytics_db._norm_tenant(tenant)
    if analytics_db._using_postgres():
        with session_store.postgres_connection(tenant_n) as con:
            con.execute(
                "DELETE FROM v7_private.leads WHERE tenant=%s AND lead_id=%s",
                (tenant_n, lead_id),
            )
        return
    with analytics_db._conn() as con:
        con.execute("DELETE FROM leads WHERE tenant=? AND lead_id=?", (tenant_n, lead_id))


def _contacts(lead: dict[str, Any], crm: dict[str, Any] | None) -> set[str]:
    values = {lead.get("phone"), lead.get("name"), (crm or {}).get("phone"), (crm or {}).get("email")}
    return {str(value).strip().lower() for value in values if isinstance(value, str) and value.strip()}


def _action_requests(tenant: str, lead: dict[str, Any], crm: dict[str, Any] | None) -> list[dict[str, Any]]:
    from service.conversion_actions import list_action_requests
    contacts = _contacts(lead, crm)
    if not contacts:
        return []
    return [
        row for row in list_action_requests(tenant, limit=200)
        if str(row.get("contact") or "").strip().lower() in contacts
        or str(row.get("name") or "").strip().lower() in contacts
    ]


def _delete_action_requests(tenant: str, lead: dict[str, Any], crm: dict[str, Any] | None) -> None:
    matches = _action_requests(tenant, lead, crm)
    if not matches:
        return
    references = [row["reference"] for row in matches if row.get("reference")]
    if session_store._using_postgres():
        with session_store.postgres_connection(tenant) as db:
            for reference in references:
                db.execute(
                    "DELETE FROM v7_private.sales_action_requests WHERE tenant=%s AND reference=%s",
                    (tenant, reference),
                )
        return
    from service.conversion_actions import _database
    db = _database()
    try:
        for reference in references:
            db.execute(
                "DELETE FROM sales_action_requests WHERE tenant=? AND reference=?",
                (tenant, reference),
            )
        db.commit()
    finally:
        db.close()
