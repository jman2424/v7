"""Liveness (/health), readiness (/ready) and an authenticated /version summary."""
from __future__ import annotations

import time

from flask import Blueprint, current_app, jsonify, request

from service.security import authorized_tenant, require_permission

bp = Blueprint("health", __name__)

# The host probes /ready every few seconds and a catalogue read transfers the whole
# document. The database itself is still checked on every probe.
_CATALOG_CHECK_SECONDS = 300

@bp.get("/health")
def health():
    # lightweight liveness
    return "ok", 200, {"Content-Type": "text/plain; charset=utf-8"}

@bp.get("/version")
def version():
    require_permission("health.read")
    tenant = authorized_tenant(request.args.get("tenant"))
    from service.ai_mode import tenant_mode
    container = getattr(current_app, "container")
    info = {
        "mode": tenant_mode(container.for_tenant(tenant).overrides).upper(),
        "tenant": tenant,
    }
    return jsonify(info)

@bp.get("/ready")
def ready():
    # you can add deeper checks (catalog loaded, etc.)
    try:
        c = getattr(current_app, "container")
        checked = current_app.extensions.get("v7_catalog_checked")
        if checked is None or time.monotonic() - checked >= _CATALOG_CHECK_SECONDS:
            if hasattr(c.catalog, "count_items"):
                c.catalog.count_items()
            # Recorded only on success, so a failing catalogue is retried every probe.
            current_app.extensions["v7_catalog_checked"] = time.monotonic()
        from service import session_store
        if session_store._using_postgres():
            with session_store.postgres_connection() as db:
                db.execute("SELECT 1").fetchone()
        else:
            with session_store.connection() as db:
                db.execute("SELECT 1").fetchone()
        return jsonify({"ready": True}), 200
    except Exception:
        current_app.logger.exception("Readiness check failed")
        return jsonify({"ready": False}), 503
