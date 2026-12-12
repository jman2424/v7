"""Management JSON API under /admin/api used by the owner console (tenant data, leads, statistics, settings)."""
from __future__ import annotations

import logging
import hashlib
import re
import secrets
from typing import Any, Callable, Dict, List
from urllib.parse import quote, urlsplit
from html import escape

from flask import Blueprint, Response, abort, current_app, jsonify, request, session
from itsdangerous import BadSignature, URLSafeTimedSerializer
from jsonschema.exceptions import ValidationError

from connectors.web_widget import allowed_origins_from_branding, canonical_origin
from routes import get_container
from routes.public_errors import validation_error as _validation_failure
from routes.session_auth import clear_authenticated_session, is_authenticated_account_active
from routes.tenancy import is_platform_operator, require_admin_role, require_platform_operator, resolve_admin_tenant, user_roles
from service.sales_playbook import SalesPlaybookValidationError, load_sales_playbook, validate_sales_playbook
from service.audit import AuditService
from service.business_management import revision
from service.security import has_permission, management_user, require_permission
from service.website_knowledge import WebsiteImportError, import_website
from service.conversion_actions import (
    ActionError, list_action_requests, load_actions, validate_actions_config,
)

logger = logging.getLogger("ADMIN.API")
bp = Blueprint("admin_api", __name__, url_prefix="/admin/api")

# Preserve existing documented validation messages only when they match a
# reviewed literal. Parser/provider/storage exceptions must never become UI text.
_PUBLIC_WEBSITE_ERRORS = (
    'Enter a valid public HTTPS website URL in Business profile.',
    'Only public HTTPS websites on the standard port can be imported.',
    'Enter a valid public HTTPS website hostname.',
    'The imported pages must stay on the configured website host.',
    'Private and local website addresses cannot be imported.',
    'Enter a public website hostname, not an IP address.',
    'The configured website could not be reached.',
    'Private or non-public website addresses cannot be imported.',
    'No readable public pages were found. Check the website URL and try again.',
)
_PUBLIC_DESTINATION_ERRORS = _PUBLIC_WEBSITE_ERRORS + (
    'Use at most 30 website destinations.', 'Invalid website destination.',
    'Destination IDs must be unique.', 'Invalid destination label or purpose.',
    'Website destinations must not contain credentials.',
)
_PUBLIC_ACTION_ERRORS = (
    'A slot needs a valid ISO start time', 'A slot start time needs a timezone',
    'Expected consultation, quote and callback settings', 'Invalid consultation settings',
    'Invalid appointment management setting', 'Too many consultation slots',
    'Invalid consultation slot', 'Invalid or repeated slot ID',
    'Invalid consultation slot time', 'Invalid consultation slot label',
    'Invalid quote settings', 'Invalid callback settings',
    'Enter a public HTTPS team support link without query parameters.',
)


_PUBLIC_ACCOUNT_ERRORS = (
    'invalid_account_email', 'password_must_be_at_least_12_characters', 'account_already_exists',
    'invalid_account_id', 'account_payload_must_be_object', 'account_update_required',
    'invalid_account_active', 'account_not_found', 'staff_account_limit_reached',
    'invalid_account_roles', 'invalid_account_permissions',
)


@bp.get('/performance')
def api_performance():
    require_permission('analytics.read')
    from service.performance_metrics import snapshot
    return jsonify(snapshot(_tenant()))


@bp.before_request
def _require_admin_session() -> None:
    if not session.get("user"):
        abort(401, description="unauthorized")
    if not is_authenticated_account_active(_storage()):
        clear_authenticated_session()
        abort(401, description="unauthorized")
    require_admin_role()
    endpoint = (request.endpoint or "").rsplit(".", 1)[-1]
    permission = {
        "api_catalog_get": "offerings.read", "api_catalog_put": "offerings.write",
        "api_offers_get": "offers.read", "api_offers_put": "offers.write",
        "api_platform_promotions_get": "offers.read", "api_platform_promotions_put": "offers.write",
        "api_errors": "errors.read", "api_questions": "conversations.read",
        "api_conversations": "conversations.read", "api_leads": "customers.read",
        "api_lead_status_put": "customers.read", "api_action_requests_get": "customers.read",
        "api_accounts_get": "users.read", "api_integrations": "integrations.read",
        "api_whatsapp_qr": "integrations.read", "api_platform": "platform.read",
        "api_business_channels_get": "integrations.read", "api_business_email_setup_get": "integrations.read",
        "api_agent_modules_get": "integrations.read",
        "api_business_operations_get": "customers.read",
    }.get(endpoint)
    settings_endpoints = {
        "api_faq_get", "api_faq_put", "api_delivery_get", "api_delivery_put",
        "api_profile_get", "api_profile_put", "api_branches_get", "api_branches_put",
        "api_agent_settings_get", "api_agent_settings_put", "api_knowledge_review", "api_widget_get", "api_widget_put",
        "api_website_knowledge_get", "api_website_knowledge_import", "api_sales_actions_get",
        "api_website_destinations_get", "api_website_destinations_put",
        "api_sales_actions_put", "api_mode_set", "api_message_limits_get", "api_message_limits_put",
    }
    analytics_endpoints = {
        "api_insights", "api_statistics", "api_kpis", "api_timeseries", "api_sessions_timeseries",
        "api_channels", "api_intents", "api_fallbacks",
    }
    if endpoint in settings_endpoints:
        permission = "business_settings." + ("read" if request.method in {"GET", "HEAD"} else "write")
    elif endpoint in analytics_endpoints:
        permission = "analytics.read"
    if permission:
        require_permission(permission)
    if request.method in {'POST', 'PUT', 'PATCH', 'DELETE'} and request.path not in {'/admin/api/tenants'}:
        if not is_platform_operator():
            from service.tenant_access import require_active
            require_active(_tenant())
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        user = management_user()
        tenant = _tenant()
        AuditService().record(
            user=user["id"], role=user["roles"][0], ip=request.remote_addr or "",
            action="management.request", target=f"{tenant}/{endpoint}",
            extra={"tenant": tenant, "source": "API", "result": "attempted"},
        )


def _safe_import(name: str, fallback: Callable[..., Any]) -> Callable[..., Any]:
    """
    Always import analytics_db lazily so app boots even if analytics module is missing.
    """
    try:
        from service import analytics_db  # type: ignore

        fn = getattr(analytics_db, name, None)
        if callable(fn):
            return fn  # type: ignore[return-value]
        logger.warning("analytics_db.%s missing; using fallback", name)
        return fallback
    except Exception as e:
        logger.exception("Failed importing analytics_db.%s (%s); using fallback", name, e)
        return fallback


def _fb_dict(*args: Any, **kwargs: Any) -> Dict[str, Any]:
    return {}


def _fb_list(*args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
    return []


def _fb_bool(*args: Any, **kwargs: Any) -> bool:
    return False


# Canonical analytics functions (pulled from service/analytics_db.py)
get_kpis = _safe_import("get_kpis", _fb_dict)
get_sales_funnel = _safe_import("get_sales_funnel", _fb_dict)
get_timeseries = _safe_import("get_timeseries", _fb_list)
get_sessions_timeseries = _safe_import("get_sessions_timeseries", _fb_list)
get_channels_split = _safe_import("get_channels_split", _fb_dict)
get_top_intents = _safe_import("get_top_intents", _fb_list)
get_fallbacks = _safe_import("get_fallbacks", _fb_list)
get_errors = _safe_import("get_errors", _fb_list)
get_common_questions = _safe_import("get_common_questions", _fb_list)
get_leads = _safe_import("get_leads", _fb_list)
update_lead_status = _safe_import("update_lead_status", _fb_bool)

# NEW: per-day overview used by charts.js (overview chart)
get_overview_daily = _safe_import("get_overview_daily", _fb_list)

# Optional extras
get_channel_breakdown = _safe_import("get_channel_breakdown", _fb_dict)
get_whatsapp_store_share = _safe_import("get_whatsapp_store_share", _fb_list)


def _tenant() -> str:
    try:
        from routes import get_container

        c = get_container()
        return resolve_admin_tenant(
            request.args.get("tenant") or "",
            str(getattr(c.settings, "BUSINESS_KEY", "") or "default"),
        )
    except Exception:
        raise


def _int_arg(name: str, default: int, *, minimum: int = 1, maximum: int = 1000) -> int:
    try:
        value = int(request.args.get(name) or default)
    except (TypeError, ValueError):
        abort(400, description="invalid_query_parameter")
    if not minimum <= value <= maximum:
        abort(400, description="query_parameter_out_of_range")
    return value


def _storage():
    from routes import get_container

    c = get_container()
    return c.storage


def _invalidate_tenant(tenant: str) -> None:
    from routes import get_container

    get_container().invalidate_tenant(tenant)


def _audit(action: str, target: str, before: Any = None, after: Any = None) -> None:
    def safe_details(value):
        if not isinstance(value, dict):
            return None
        result = {key: value[key] for key in ("active", "password_reset", "error")
                  if isinstance(value.get(key), bool)}
        if isinstance(value.get("status"), str) and value["status"] in {"Open", "Contacted", "Qualified", "Won", "Lost"}:
            result["status"] = value["status"]
        roles = {"admin", "platform_admin", "business_owner", "business_staff"}
        if isinstance(value.get("role"), str) and value["role"] in roles:
            result["role"] = value["role"]
        for key, allowed in (("roles", roles), ("permissions", None)):
            if isinstance(value.get(key), list):
                if allowed is None:
                    from service.security import ALL_PERMISSIONS
                    allowed = ALL_PERMISSIONS
                result[key] = [item for item in value[key] if isinstance(item, str) and item in allowed]
        return result

    user = management_user()
    tenant = _tenant()
    AuditService().record(
        user=user["id"], role=user["roles"][0], ip=request.remote_addr or "",
        action=action, target=target, before=safe_details(before), after=safe_details(after),
        extra={"tenant": tenant, "source": "API", "result": "success"},
    )


@bp.errorhandler(OSError)
def management_storage_unavailable(error):
    logger.error("Management storage unavailable (%s)", type(error).__name__)
    return jsonify(error="Management storage temporarily unavailable"), 503


def _audited_json_write(storage, tenant, filename, payload, *, action, schema=None,
                        expected_revision=None, expected_website=None, extra=None):
    """Lock the current document and persist an audit record before replacing it."""
    with storage.write_lock(tenant):
        if expected_website is not None:
            current_profile = storage.read_json(tenant, "store_info.json")
            if not isinstance(current_profile, dict) or current_profile.get("website") != expected_website:
                abort(409, description="Business website changed. Import it again.")
        if (filename == "catalog.json" and isinstance(payload, dict)
                and "product_catalog" in payload and "categories" not in payload):
            schema = "catalog-sheet.schema.json"
        if schema:
            storage._validate_json(payload, storage._schema_path(schema))
        try:
            previous = storage.read_json(tenant, filename)
        except FileNotFoundError:
            previous = None
        before_revision = revision(previous)
        if expected_revision is not None and expected_revision != before_revision:
            abort(409, description="Business data changed. Reload it before saving.")
        user = management_user()
        audit = AuditService()
        common = {"user": user["id"], "role": user["roles"][0], "ip": request.remote_addr or "",
                  "action": action, "target": f"{tenant}/{filename}"}
        details = {"tenant": tenant, "source": "API", **(extra or {})}
        audit.record(**common, extra={**details, "result": "prepared",
                     "before_revision": before_revision, "after_revision": revision(payload)})
        snapshot = storage._write_json(tenant, filename, payload, schema=schema)
        audit.record(**common, extra={**details, "result": "success", "snapshot": snapshot})
        return snapshot


@bp.get("/tenants")
def api_tenants_get():
    from service.security import management_user
    user = management_user()
    if not is_platform_operator() and 'business_owner' not in user_roles():
        abort(403, description='company_owner_required')
    from service.tenant_service import TenantService
    tenants = TenantService(_storage()).list_tenants()
    if not is_platform_operator():
        from service.tenant_access import owned_tenants
        allowed = {user['tenant'], *owned_tenants(user)}
        tenants = [row for row in tenants if row['key'] in allowed]
    return jsonify({"tenants": tenants})


@bp.post("/tenants")
def api_tenants_post():
    from service.security import management_user
    user = management_user()
    if not is_platform_operator() and 'business_owner' not in user_roles():
        abort(403, description='company_owner_required')
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "tenant_payload_must_be_object"}), 400

    from service.tenant_service import TenantService

    try:
        created = TenantService(_storage()).create_tenant(data.get("key") or "", data.get("name") or "", owner=None if is_platform_operator() else user)
    except ValueError as exc:
        return _validation_failure(exc, 'invalid_business_details', public_messages=(
            'invalid_business_name', 'invalid_tenant', 'tenant_exists',
        ))
    _audit("tenant.create", created["key"], after=created)
    return jsonify({"ok": True, "tenant": created}), 201


@bp.get('/activation')
def api_activation_get():
    from service.tenant_access import activation
    from service.usage_wallet import report
    tenant = _tenant()
    result = activation(tenant)
    # Operational notifications contain no balances, charges or token history.
    # They use the same authenticated tenant resolution as the workspace.
    result['usage_credit_alerts'] = ([] if result['status'] == 'platform_internal'
                                      else report(tenant, include_costs=False)['alerts'])
    return jsonify(result)


@bp.get("/api-usage")
def api_usage_get():
    from service.api_usage import summary
    from service.usage_currency import cached_gbp_rate, gbp_rate

    from service.security import require_permission
    require_permission('view_costs')
    tenant = _tenant()
    scope = request.args.get("scope", "company")
    if scope not in {"company", "all"}:
        abort(400, description="invalid_usage_scope")
    if scope == "all":
        require_platform_operator()
    days = _int_arg("days", 30, maximum=90)
    container = get_container().for_tenant(tenant)
    result = summary(None if scope == "all" else tenant, days)
    exchange = gbp_rate() if result["totals"]["calls"] else cached_gbp_rate()
    for row in [result["totals"], *result["mode_totals"], *result["breakdown"]]:
        usd = row.pop("estimated_cost_usd")
        row["estimated_cost_gbp"] = (0.0 if usd == 0 else round(usd * exchange["rate"], 9)
                                     if usd is not None and exchange else None)
    result.update(currency="GBP", exchange_rate=exchange)
    from service import model_settings
    chosen_model = model_settings.selected(tenant,container.storage)
    brain = container.handler.h_v7.brain
    from service.ai_mode import tenant_mode
    mode = tenant_mode(container.overrides)
    result.update(scope=scope, tenant=tenant, configuration={
        "mode": mode.upper(),
        "planning_model": chosen_model or brain.config.model,
        "model_options": model_settings.options(),
        "can_change_model": bool((is_platform_operator() or user_roles() == {"business_owner"})
                                 and has_permission(management_user(), "models.write" if is_platform_operator()
                                                    else "business_settings.write")),
        "planning_enabled": mode == "v7" and brain.client is not None,
        "rewriting_model": chosen_model or container.rewriter._model,
        "rewriting_enabled": container.rewriter._client is not None,
    })
    return jsonify(result)


@bp.post("/test-agent")
def api_test_agent():
    """Use the real tenant agent with separate test memory and no sales activity."""
    tenant = _tenant()
    from service.tenant_access import require_active
    require_active(tenant)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="json_object_required"), 400
    message = data.get("message")
    if not isinstance(message, str) or not message.strip() or len(message) > 4000:
        return jsonify(error="message_must_be_1_to_4000_characters"), 400
    preview = data.get('preview', 'chat')
    if preview not in ('chat', 'phone'):
        return jsonify(error='invalid_preview'), 400
    signer = URLSafeTimedSerializer(current_app.secret_key, salt="console-agent-test-v1" if preview == "chat" else "console-phone-test-v1")
    owner = hashlib.sha256(session["_csrf"].encode()).hexdigest()
    token = data.get("conversation_token")
    if token:
        if not isinstance(token, str) or len(token) > 2048:
            return jsonify(error="invalid_test_conversation"), 403
        try:
            identity = signer.loads(token, max_age=3600)
        except BadSignature:
            return jsonify(error="test_conversation_expired"), 403
        if (not isinstance(identity, dict) or identity.get("tenant") != tenant
                or identity.get("owner") != owner or not isinstance(identity.get("id"), str)
                or not identity["id"].startswith("test_")):
            return jsonify(error="invalid_test_conversation"), 403
    else:
        identity = {"tenant": tenant, "owner": owner, "id": "test_" + secrets.token_urlsafe(24)}
        token = signer.dumps(identity)
    try:
        container = get_container().for_tenant(tenant)
    except ValueError:
        return jsonify(error="unknown_tenant"), 404
    from service.tester_limits import enforce
    limited = enforce(tenant, console=True)
    if limited is not None:
        return limited
    if preview == 'phone':
        from service import business_channels, channel_worker
        from service.ai_disclosure import phone_copy
        config = business_channels.settings(get_container().storage, tenant)['phone']
        language = config['language']
        if not data.get('conversation_token'):
            reply = phone_copy(language, 'automatic') + ' ' + phone_copy(language, 'question', handover=bool(config['handover_number']))
            return jsonify(reply=reply, language=language, conversation_token=token, actions=[])
        if identity.get('take_message'):
            return jsonify(reply=phone_copy(language, 'saved'), ended=True, conversation_token=token, actions=[])
        turn = identity.get('turn', 1)
        transfer = message.strip() == '0' and bool(config['handover_number'])
        if message.strip() in ('0', '9'):
            outcome = 'transfer' if transfer else 'message' if message.strip() == '0' else 'end'
        else:
            import time
            from service.business_operations import PHONE_REPLY_WINDOW
            started = time.monotonic()
            try:
                reply, routine = channel_worker._answer(get_container(), {'tenant':tenant, 'channel':'phone',
                    'conversation_id':identity['id'], 'payload':{'language':language}}, message.strip(), phone_preview=True)
            except Exception:
                routine = False
            if routine and time.monotonic() - started < PHONE_REPLY_WINDOW:
                end = turn >= 12
                reply += ' ' + phone_copy(language, 'end' if end else 'anything_else', handover=bool(config['handover_number']))
                return jsonify(reply=reply, ended=end, conversation_token=signer.dumps({**identity, 'turn':turn+1}), actions=[])
            outcome = 'transfer' if config.get('auto_transfer') and config['handover_number'] else 'followup'
        key = {'transfer':'connecting', 'message':'message', 'end':'goodbye', 'followup':'followup'}[outcome]
        if outcome == 'message':
            token = signer.dumps({**identity, 'take_message':True})
        return jsonify(reply=phone_copy(language, key, handover=outcome=='transfer'), outcome=outcome,
                       ended=outcome!='message', actions=[], conversation_token=token)
    try:
        result = container.handler.handle(message.strip(), tenant=tenant, session_id=identity["id"],
                                          channel="test", metadata={"source": "console_test"})
    except Exception:
        logger.exception("Agent test failed tenant=%s", tenant)
        _audit("agent.test", tenant, after={"error": True})
        return jsonify(error="agent_test_failed"), 503
    failed = not isinstance(result, dict) or result.get("intent") == "system_error"
    _audit("agent.test", tenant, after={"error": failed})
    if failed:
        return jsonify(error="agent_test_failed"), 503
    from routes.webchat_routes import _public_agent_payload
    from routes.webchat_routes import _public_action_payload
    return jsonify(reply=str(result.get("reply") or "Please rephrase your question."),
                   actions=_public_action_payload(result),
                   conversation_token=token, agent=_public_agent_payload(result))


def _may_manage_accounts() -> bool:
    return is_platform_operator() or "business_owner" in user_roles()


def _account_roles(data: Dict[str, Any]) -> List[str]:
    roles = data.get("roles")
    return roles if isinstance(roles, list) else []


@bp.get("/accounts")
def api_accounts_get():
    if not _may_manage_accounts():
        abort(403, description="account_management_forbidden")
    from service.account_service import AccountService

    return jsonify({"accounts": AccountService(_storage()).list_accounts(_tenant())})


@bp.get('/join-requests')
def api_join_requests():
    if not _may_manage_accounts():
        abort(403)
    from service.registration import pending
    return jsonify(requests=pending(_tenant()))


@bp.post('/join-requests/<request_id>')
def api_join_request_decision(request_id):
    if not _may_manage_accounts():
        abort(403)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get('decision') not in ('approve', 'reject'):
        return jsonify(error='Choose approve or reject.'), 400
    tenant = _tenant()
    from service.registration import decide
    try:
        decide(tenant, request_id, data['decision'] == 'approve', session['user']['email'])
    except ValueError as exc:
        return _validation_failure(exc, 'join_request_conflict', 409, (
            'Request not found or already processed.', 'An account already exists for this email in this company.',
        ))
    _audit('join_request.'+data['decision'],tenant,after={'request_id':request_id,'role':'business_staff'})
    return jsonify(ok=True)


@bp.post("/accounts")
def api_accounts_post():
    if not _may_manage_accounts():
        abort(403, description="account_management_forbidden")

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "account_payload_must_be_object"}), 400

    roles = _account_roles(data)
    if not is_platform_operator() and set(roles) != {"business_staff"}:
        abort(403, description="owner_can_only_create_staff")

    tenant = _tenant()
    from service.account_service import AccountService

    try:
        account = AccountService(_storage()).create_account(tenant, data)
    except ValueError as exc:
        return _validation_failure(exc, 'account_create_failed', public_messages=_PUBLIC_ACCOUNT_ERRORS)

    _audit("account.create", f"{tenant}/{account['id']}", after=account)
    return jsonify({"ok": True, "account": account}), 201


@bp.put("/accounts/<string:account_id>")
def api_accounts_put(account_id: str):
    if not _may_manage_accounts():
        abort(403, description="account_management_forbidden")
    if not account_id or len(account_id) > 256:
        return jsonify({"error": "invalid_account_id"}), 400

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "account_payload_must_be_object"}), 400

    tenant = _tenant()
    from service.account_service import AccountService

    accounts = AccountService(_storage())
    existing = accounts.get_account(tenant, account_id)
    if existing is None:
        return jsonify({"error": "account_not_found"}), 404
    if not is_platform_operator() and set(existing.get("roles") or []) != {"business_staff"}:
        abort(403, description="owner_can_only_manage_staff")

    if 'restore_owner_access' in data:
        if not is_platform_operator():
            abort(403, description='platform_admin_required')
        if data['restore_owner_access'] is not True or existing.get('roles') != ['business_owner']:
            return jsonify(error='owner_restore_requires_owner_account'), 400
        from service.security import OWNER_PERMISSIONS
        data = {**data, 'permissions': sorted(OWNER_PERMISSIONS)}

    try:
        account = accounts.update_account(tenant, account_id, data)
    except ValueError as exc:
        return _validation_failure(exc, 'account_update_failed', public_messages=_PUBLIC_ACCOUNT_ERRORS)

    _audit(
        "account.update",
        f"{tenant}/{account_id}",
        before={"active": existing.get("active") is not False},
        after={"active": account["active"], "permissions": account['permissions'], "password_reset": bool(str(data.get("password") or ""))},
    )
    return jsonify({"ok": True, "account": account})


@bp.get("/catalog")
def api_catalog_get():
    return jsonify(_storage().read_json(_tenant(), "catalog.json"))


@bp.put("/catalog")
def api_catalog_put():
    import math
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "catalog_must_be_object"}), 400

    tenant = _tenant()
    before = _storage().read_json(tenant, "catalog.json")
    from service.product_metrics import record_inventory
    # Quantity is optional, but when supplied it is the source of availability.
    if isinstance(data.get('categories'), list):
        skus = []
        for category in data['categories']:
            if not isinstance(category, dict) or not isinstance(category.get('items'), list):
                continue
            for item in category['items']:
                if not isinstance(item, dict):
                    continue
                skus.append(item.get('sku'))
                quantity = item.get('stock_quantity')
                for key in ('stock_quantity', 'low_stock_threshold'):
                    value = item.get(key)
                    if isinstance(value, float) and not math.isfinite(value):
                        return jsonify(error='Stock quantities must be finite numbers.'), 400
                if isinstance(quantity, (int, float)) and not isinstance(quantity, bool):
                    item['in_stock'] = quantity > 0
        if len(skus) != len(set(str(sku) for sku in skus)):
            return jsonify(error='Product references must be unique within the company.'), 400
    try:
        snap = _audited_json_write(_storage(), tenant, "catalog.json", data,
                                  action="catalog.update", schema="catalog.schema.json",
                                  expected_revision=revision(before))
    except ValidationError as exc:
        return jsonify({"error": "invalid_catalog", "detail": exc.message}), 400
    _invalidate_tenant(tenant)
    record_inventory(tenant, before, data)
    return jsonify({"ok": True, "snapshot": snap})


@bp.get("/faq")
def api_faq_get():
    return jsonify(_storage().read_json(_tenant(), "faq.json"))


@bp.put("/faq")
def api_faq_put():
    data = request.get_json(silent=True)
    if not isinstance(data, list):
        return jsonify({"error": "faq_must_be_array"}), 400

    tenant = _tenant()
    before = _storage().read_json(tenant, "faq.json")
    try:
        snap = _audited_json_write(_storage(), tenant, "faq.json", data, action="faq.update",
                                  schema="faq.schema.json", expected_revision=revision(before))
    except ValidationError as exc:
        return jsonify({"error": "invalid_faq", "detail": exc.message}), 400
    _invalidate_tenant(tenant)
    return jsonify({"ok": True, "snapshot": snap})


@bp.get("/offers")
def api_offers_get():
    try:
        offers = _storage().read_json(_tenant(), "offers.json")
    except FileNotFoundError:
        # Existing tenants created before offers support get a clean empty list.
        offers = []
    return jsonify(offers if isinstance(offers, list) else [])


def _platform_promotions_report():
    from service import platform_promotions, referrals
    tenant = _tenant()
    raw = platform_promotions.document(_storage(), tenant)
    settings = platform_promotions.validate(raw) if raw is not None else platform_promotions.DEFAULTS.copy()
    settings['setup_enabled'] = False
    response = jsonify(available=True, settings=settings, revision=revision(raw),
                       referral=referrals.public_offer(tenant), campaign_code='MHIGHSTREET')
    response.headers['Cache-Control'] = 'no-store'
    return response


@bp.get('/platform-promotions')
def api_platform_promotions_get():
    require_platform_operator()
    from service.subscriptions import internal_business
    if not internal_business(_tenant()):
        return jsonify(available=False)
    try:
        return _platform_promotions_report()
    except (OSError, RuntimeError, ValueError):
        return jsonify(error='platform_promotions_unavailable'), 503


@bp.put('/platform-promotions')
def api_platform_promotions_put():
    require_platform_operator()
    from service import platform_promotions
    from service.subscriptions import internal_business
    if not internal_business(_tenant()):
        abort(404)
    body = request.get_json(silent=True)
    if (not isinstance(body, dict) or set(body) != {'settings', 'revision'}
            or not isinstance(body.get('revision'), str)
            or not re.fullmatch(r'[a-f0-9]{64}', body['revision'])):
        return jsonify(error='invalid_platform_promotions'), 400
    try:
        settings = platform_promotions.validate(body['settings'], allow_legacy=False)
    except ValueError:
        return jsonify(error='invalid_platform_promotions'), 400
    if settings['setup_enabled']:
        return jsonify(error='setup_campaign_retired'), 400
    _audited_json_write(_storage(), _tenant(), platform_promotions.FILENAME, settings,
                        action='platform_promotions.update', expected_revision=body['revision'])
    request.environ.pop('v7.platform_promotions', None)
    return _platform_promotions_report()


@bp.put("/offers")
def api_offers_put():
    data = request.get_json(silent=True)
    if not isinstance(data, list):
        return jsonify({"error": "offers_must_be_array"}), 400

    from retrieval.offer_store import OfferStore

    try:
        OfferStore.validate(data)
    except ValueError as exc:
        return _validation_failure(exc, 'invalid_offer', public_messages=(
            'offers_must_be_array', 'Maximum 50 current offers and 500 total offers including history.',
            'invalid_offer_id', 'duplicate_offer_id', 'invalid_offer_deal_type',
            'Choose eligible catalogue references for the buy-one-get-one deal.',
            'Enter a positive minimum spend and valid discount, with at most two decimal places.',
            'Enter a positive signup discount, with at most two decimal places and no more than 100 percent.',
            'invalid_offer_start_date', 'invalid_offer_end_date', 'offer_end_before_start',
            'invalid_offer_product_skus', 'duplicate_offer_product_sku',
        ))

    tenant = _tenant()
    storage = _storage()
    try:
        before = storage.read_json(tenant, "offers.json")
    except FileNotFoundError:
        before = []
    try:
        snap = _audited_json_write(storage, tenant, "offers.json", data, action="offers.update",
                                  schema="offers.schema.json")
    except ValidationError as exc:
        return jsonify({"error": "invalid_offers", "detail": exc.message}), 400
    _invalidate_tenant(tenant)
    return jsonify({"ok": True, "snapshot": snap})


@bp.get("/delivery")
def api_delivery_get():
    return jsonify(_storage().read_json(_tenant(), "delivery.json"))


@bp.put("/delivery")
def api_delivery_put():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "delivery_must_be_object"}), 400

    tenant = _tenant()
    before = _storage().read_json(tenant, "delivery.json")
    try:
        snap = _audited_json_write(_storage(), tenant, "delivery.json", data, action="delivery.update",
                                  schema="delivery.schema.json", expected_revision=revision(before))
    except ValidationError as exc:
        return jsonify({"error": "invalid_delivery", "detail": exc.message}), 400
    _invalidate_tenant(tenant)
    return jsonify({"ok": True, "snapshot": snap})


@bp.get("/profile")
def api_profile_get():
    return jsonify(_storage().read_json(_tenant(), "store_info.json"))


@bp.put("/profile")
def api_profile_put():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "profile_must_be_object"}), 400

    tenant = _tenant()
    before = _storage().read_json(tenant, "store_info.json")
    try:
        snap = _audited_json_write(_storage(), tenant, "store_info.json", data, action="profile.update",
                                  schema="store_info.schema.json", expected_revision=revision(before))
    except ValidationError as exc:
        return jsonify({"error": "invalid_profile", "detail": exc.message}), 400
    _invalidate_tenant(tenant)
    return jsonify({"ok": True, "snapshot": snap})


@bp.get("/branches")
def api_branches_get():
    return jsonify(_storage().read_json(_tenant(), "branches.json"))


@bp.put("/branches")
def api_branches_put():
    data = request.get_json(silent=True)
    if not isinstance(data, list):
        return jsonify({"error": "branches_must_be_array"}), 400

    tenant = _tenant()
    before = _storage().read_json(tenant, "branches.json")
    try:
        snap = _audited_json_write(_storage(), tenant, "branches.json", data, action="branches.update",
                                  schema="branches.schema.json", expected_revision=revision(before))
    except ValidationError as exc:
        return jsonify({"error": "invalid_branches", "detail": exc.message}), 400
    except ValueError as exc:
        if str(exc) == 'location_limit_reached':
            return jsonify(error='location_limit_reached'), 409
        raise
    _invalidate_tenant(tenant)
    return jsonify({"ok": True, "snapshot": snap})


_TONE_STYLES = {"friendly", "professional", "concise"}


def _agent_settings_payload(overrides: Any) -> Dict[str, Any]:
    data = overrides if isinstance(overrides, dict) else {}
    tone = data.get("tone") if isinstance(data.get("tone"), dict) else {}
    style = str(tone.get("style") or "friendly").strip().lower()
    if style not in _TONE_STYLES:
        style = "friendly"
    try:
        max_sentences = int(tone.get("max_sentences") or 2)
    except (TypeError, ValueError):
        max_sentences = 2
    max_sentences = min(max(max_sentences, 1), 4)
    return {
        "tone": {"style": style, "max_sentences": max_sentences},
        "playbook": load_sales_playbook(data),
    }


@bp.get("/agent-settings")
def api_agent_settings_get():
    overrides = _storage().read_json(_tenant(), "overrides.json")
    return jsonify(_agent_settings_payload(overrides))


@bp.get('/knowledge-review')
def api_knowledge_review():
    require_permission('offerings.read')
    from service.knowledge_review import review
    tenant = _tenant()
    try:
        response = jsonify(tenant=tenant, **review(_storage(), tenant))
        response.headers['Cache-Control'] = 'no-store'
        return response
    except (OSError, ValueError, TypeError):
        # Do not return file paths, raw documents or provider/customer data.
        return jsonify(error='knowledge_review_unavailable'), 503, {'Cache-Control': 'no-store'}


@bp.put("/agent-settings")
def api_agent_settings_put():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "agent_settings_must_be_object"}), 400

    tone = data.get("tone") if isinstance(data, dict) else None
    if not isinstance(tone, dict):
        return jsonify({"error": "tone_must_be_object"}), 400

    style = str(tone.get("style") or "").strip().lower()
    if style not in _TONE_STYLES:
        return jsonify({"error": "invalid_tone_style"}), 400
    try:
        max_sentences = int(tone.get("max_sentences") or 2)
    except (TypeError, ValueError):
        return jsonify({"error": "invalid_max_sentences"}), 400
    if not 1 <= max_sentences <= 4:
        return jsonify({"error": "invalid_max_sentences"}), 400

    tenant = _tenant()
    storage = _storage()
    before = storage.read_json(tenant, "overrides.json")
    overrides = dict(before) if isinstance(before, dict) else {}
    if "playbook" in data:
        try:
            playbook = validate_sales_playbook(data.get("playbook"))
        except SalesPlaybookValidationError as exc:
            return _validation_failure(exc, 'invalid_sales_playbook', public_messages=(
                'sales_playbook_must_be_object', 'unsupported_sales_playbook_fields',
                'qualification_questions_must_be_list', 'qualification_question_must_be_string',
                'qualification_question_too_long', 'too_many_qualification_questions',
                'value_propositions_must_be_list', 'value_proposition_must_be_string',
                'value_proposition_too_long', 'too_many_value_propositions',
                'business_model_must_be_string', 'invalid_business_model',
                'fulfilment_mode_must_be_string', 'invalid_fulfilment_mode',
                'customer_type_must_be_string', 'invalid_customer_type',
                'response_guidance_must_be_string', 'response_guidance_too_long',
                'business_focus_must_be_string', 'business_focus_too_long',
                'ideal_customer_must_be_string', 'ideal_customer_too_long',
                'offering_type_must_be_string', 'invalid_offering_type',
                'primary_goal_must_be_string', 'invalid_primary_goal',
                'handoff_message_must_be_string', 'handoff_message_too_long',
            ))
    else:
        playbook = load_sales_playbook(overrides)

    overrides["tone"] = {"style": style, "max_sentences": max_sentences}
    overrides["sales_playbook"] = playbook
    snapshot = _audited_json_write(storage, tenant, "overrides.json", overrides,
                                  action="agent_settings.update", expected_revision=revision(before))
    _invalidate_tenant(tenant)
    return jsonify({"ok": True, "snapshot": snapshot, **_agent_settings_payload(overrides)})


def _clean_widget_text(value: Any, field: str, maximum: int) -> str:
    cleaned = str(value or "").strip()
    if len(cleaned) > maximum:
        abort(400, description=f"{field}_too_long")
    return cleaned


def _clean_widget_avatar(value: Any) -> str:
    avatar = _clean_widget_text(value, "avatar", 500)
    if not avatar:
        return ""
    if avatar.startswith("/"):
        return avatar
    if not avatar.startswith("https://"):
        abort(400, description="avatar_must_be_https_or_relative")
    return avatar


_WIDGET_STYLES = {"midnight", "daylight", "minimal", "editorial", "neon", "warm", "glass", "studio", "soft", "bold"}
_WIDGET_CUSTOM_COLORS = ("background_color", "surface_color", "text_color", "bubble_color")


def _clean_assistant_name(value: Any) -> str:
    if not isinstance(value, str):
        abort(400, description="invalid_assistant_name")
    name = value.strip()
    if len(name) > 80 or any(ord(character) < 32 for character in name):
        abort(400, description="invalid_assistant_name")
    return name or "Sales Assistant"


def _valid_widget_logo(value: str) -> bool:
    if not value:
        return True
    if len(value) > 500 or any(character.isspace() or ord(character) < 32 for character in value) or "\\" in value:
        return False
    if value.startswith("/"):
        return not value.startswith("//")
    try:
        parsed = urlsplit(value)
        return bool(parsed.scheme == "https" and parsed.hostname and parsed.username is None
                    and parsed.password is None and parsed.port != 0 and not parsed.fragment)
    except ValueError:
        return False


def _clean_widget_logo(value: Any) -> str:
    if value is not None and not isinstance(value, str):
        abort(400, description="invalid_company_logo_url")
    logo = (value or "").strip()
    if not _valid_widget_logo(logo):
        abort(400, description="company_logo_must_be_https_or_relative")
    return logo


def _clean_widget_style(value: Any) -> str:
    if not isinstance(value, str) or value not in _WIDGET_STYLES:
        abort(400, description="invalid_widget_style")
    return value


def _clean_widget_accent(value: Any) -> str:
    if value is None or value == "":
        return "#3EEA8C"
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value.strip()):
        abort(400, description="invalid_widget_accent")
    return value.strip().upper()


def _clean_widget_custom_color(value: Any, field: str) -> str:
    if value == "":
        return ""
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value.strip()):
        abort(400, description=f"invalid_widget_{field}")
    return value.strip().upper()


def _clean_widget_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        abort(400, description="invalid_widget_dynamic_theme")
    return value


def _public_widget_color(value: Any, default: str = "") -> str:
    return value.strip().upper() if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value.strip()) else default


def _widget_preview_theme(branding: Dict[str, Any]) -> Dict[str, str]:
    theme = branding.get("theme")
    if not isinstance(theme, dict):
        return {}
    preview: Dict[str, str] = {}
    for field in ("primary_color", "secondary_color", "text_color", "accent_color"):
        color = theme.get(field)
        if isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?", color):
            preview[field] = ("#" + "".join(character * 2 for character in color[1:]) if len(color) == 4 else color).upper()
    font = theme.get("font_family")
    if isinstance(font, str) and len(font) <= 120 and re.fullmatch(r"[\w\s,.'\"\-]+", font, flags=re.ASCII):
        preview["font_family"] = font
    return preview


def _clean_allowed_origins(value: Any) -> List[str]:
    if not isinstance(value, list):
        abort(400, description="allowed_origins_must_be_array")
    if len(value) > 20:
        abort(400, description="too_many_allowed_origins")

    origins: List[str] = []
    for raw in value:
        origin = canonical_origin(str(raw or ""))
        if not origin:
            abort(400, description="invalid_allowed_origin")
        try:
            parsed = urlsplit(origin)
            port = parsed.port
        except ValueError:
            abort(400, description="invalid_allowed_origin")
        if not parsed.hostname or parsed.username or parsed.password or port == 0:
            abort(400, description="invalid_allowed_origin")
        if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            abort(400, description="allowed_origin_requires_https")
        if origin not in origins:
            origins.append(origin)
    return origins


def _widget_response(tenant: str, branding: Dict[str, Any]) -> Dict[str, Any]:
    widget = branding.get("widget") or {}
    widget = widget if isinstance(widget, dict) else {}
    assistant_name = widget.get("assistant_name") or widget.get("chat_title") or "Sales Assistant"
    if not isinstance(assistant_name, str) or len(assistant_name) > 80 or any(ord(character) < 32 for character in assistant_name):
        assistant_name = "Sales Assistant"
    logo = widget.get("company_logo_url")
    logo = logo if isinstance(logo, str) and _valid_widget_logo(logo) else ""
    stored_style = widget.get("style")
    style = stored_style if isinstance(stored_style, str) and stored_style in _WIDGET_STYLES else "midnight"
    frame_radius = {"midnight": 16, "daylight": 12, "minimal": 3, "editorial": 2,
                    "neon": 16, "warm": 24, "glass": 18, "studio": 12, "soft": 24, "bold": 10}[style]
    script_url = f"{request.url_root.rstrip('/')}/widget.js?tenant={quote(tenant)}"
    chat_url = f"{request.url_root.rstrip('/')}/chat_ui?tenant={quote(tenant)}"
    from service import subscriptions as _subs
    raw_dyn = widget.get("dynamic_theme")
    dynamic_theme = raw_dyn if isinstance(raw_dyn, bool) else bool(_subs.internal_business(tenant))
    return {
        "tenant": tenant,
        "preview_theme": _widget_preview_theme(branding),
        "widget": {
            "chat_title": str(widget.get("chat_title") or "Sales assistant"),
            "greeting": str(widget.get("greeting") or "Hi! How can I help you today?"),
            "avatar": str(widget.get("avatar") or ""),
            "assistant_name": assistant_name,
            "company_logo_url": logo,
            "style": style,
            "accent_color": _public_widget_color(widget.get("accent_color"), "#3EEA8C"),
            "dynamic_theme": dynamic_theme,
            **{field: _public_widget_color(widget.get(field)) for field in _WIDGET_CUSTOM_COLORS},
            "allowed_origins": allowed_origins_from_branding(branding),
        },
        "embed": {
            "script_url": script_url,
            "snippet": f'<script src="{escape(script_url, quote=True)}" async></script>',
            "chat_url": chat_url,
            "iframe_snippet": (
                f'<iframe src="{escape(chat_url + "&embed=panel", quote=True)}" '
                f'title="{escape(assistant_name, quote=True)}" width="100%" height="640" '
                f'style="max-width:100%;border:0;border-radius:{frame_radius}px" loading="lazy" '
                'allow="microphone" sandbox="allow-scripts allow-forms allow-same-origin allow-popups allow-popups-to-escape-sandbox"></iframe>'
            ),
        },
    }


@bp.get("/widget")
def api_widget_get():
    tenant = _tenant()
    branding = _storage().read_json(tenant, "branding.json")
    if not isinstance(branding, dict):
        branding = {}
    return jsonify(_widget_response(tenant, branding))


@bp.get("/website-knowledge")
def api_website_knowledge_get():
    tenant = _tenant()
    try:
        knowledge = _storage().read_json(tenant, "website_knowledge.json")
    except FileNotFoundError:
        knowledge = {}
    pages = knowledge.get("pages", []) if isinstance(knowledge, dict) else []
    from service.website_knowledge import current_website_knowledge
    profile = _storage().read_json(tenant, 'store_info.json')
    current = current_website_knowledge(knowledge, profile.get('website') if isinstance(profile, dict) else None)
    from service import data_sources
    host = data_sources.website_address(_storage(), tenant)[1]
    return jsonify(source_url=knowledge.get("source_url", "") if isinstance(knowledge, dict) else "",
                   fetched_at=knowledge.get("fetched_at", "") if isinstance(knowledge, dict) else "",
                   page_count=len(pages) if isinstance(pages, list) else 0,
                   source_current=bool(current), permission=bool(data_sources.website_source(tenant, host)))


@bp.get('/website-destinations')
def api_website_destinations_get():
    from service.security import require_permission
    require_permission('business_settings.read')
    from service.website_destinations import load
    try:
        return jsonify(destinations=load(_storage(), _tenant()))
    except ValueError:
        return jsonify(error='Website destinations need correction.'), 422


@bp.put('/website-destinations')
def api_website_destinations_put():
    from service.security import require_permission
    require_permission('business_settings.write')
    from service.website_destinations import validate, FILENAME
    if not (is_platform_operator() or 'business_owner' in user_roles()):
        abort(403)
    try:
        destinations = validate(request.get_json(silent=True))
    except ValueError as exc:
        return _validation_failure(exc, 'invalid_website_destinations', public_messages=_PUBLIC_DESTINATION_ERRORS)
    tenant = _tenant()
    _audited_json_write(_storage(), tenant, FILENAME, destinations, action='website.destinations.update')
    _invalidate_tenant(tenant)
    return jsonify(ok=True, destinations=destinations)


@bp.post("/website-knowledge/import")
def api_website_knowledge_import():
    tenant = _tenant()
    storage = _storage()
    if not storage.tenant_exists(tenant):
        abort(404)
    profile = storage.read_json(tenant, "store_info.json")
    website = profile.get("website") if isinstance(profile, dict) else None
    import time
    from service import data_sources, sync_store
    try:
        # A website is read only under the owner's recorded permission for that address.
        permission = data_sources.website_source(tenant, data_sources.website_address(storage, tenant)[1])
        if website and permission is None:
            from service.website_knowledge import _validate_public_https_url
            _validate_public_https_url(website)
            return jsonify(error='website_permission_required'), 409
        knowledge, _dropped = data_sources.clean_website(import_website(website or ""))
    except WebsiteImportError as exc:
        return _validation_failure(exc, 'website_import_failed', 422, _PUBLIC_WEBSITE_ERRORS)
    # A fetch runs outside the write lock; the source must still be current.
    _audited_json_write(storage, tenant, "website_knowledge.json", knowledge,
                        action="website.knowledge.import", expected_website=website,
                        extra={"page_count": len(knowledge["pages"])})
    _invalidate_tenant(tenant)
    sync_store.update_source(tenant, permission['id'], status='connected', last_success=time.time(),
                             last_attempt=time.time(), last_error='')
    return jsonify(source_url=knowledge["source_url"], fetched_at=knowledge["fetched_at"],
                   page_count=len(knowledge["pages"]), source_current=True)


@bp.get("/sales-actions")
def api_sales_actions_get():
    if not (is_platform_operator() or "business_owner" in user_roles()):
        abort(403)
    try:
        settings = load_actions(_storage(), _tenant())
    except ActionError as exc:
        return jsonify(error=exc.code), exc.status
    response = jsonify(settings)
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.put("/sales-actions")
def api_sales_actions_put():
    if not (is_platform_operator() or "business_owner" in user_roles()):
        abort(403)
    data = request.get_json(silent=True)
    try:
        settings = validate_actions_config(data)
    except ValueError as exc:
        return _validation_failure(exc, 'invalid_sales_actions', public_messages=_PUBLIC_ACTION_ERRORS)
    tenant = _tenant()
    storage = _storage()
    _audited_json_write(storage, tenant, "sales_actions.json", settings,
                        action="sales.actions.update")
    _invalidate_tenant(tenant)
    return jsonify(ok=True, settings=settings)


@bp.get("/action-requests")
def api_action_requests_get():
    if not (is_platform_operator() or "business_owner" in user_roles()):
        abort(403)
    limit = _int_arg("limit", 50, maximum=100)
    response = jsonify(requests=list_action_requests(_tenant(), limit))
    response.headers["Cache-Control"] = "no-store"
    return response


def _require_channel_owner():
    if not (is_platform_operator() or 'business_owner' in user_roles()):
        abort(403)


@bp.get('/agent-modules')
def api_agent_modules_get():
    _require_channel_owner()
    from service.agent_modules import snapshot
    try:
        response = jsonify(snapshot(get_container(), _tenant()))
    except ValueError:
        return jsonify(error='invalid_module_configuration'), 409
    response.headers['Cache-Control'] = 'no-store'
    return response


@bp.put('/agent-modules')
def api_agent_modules_put():
    _require_channel_owner()
    require_permission('business_settings.write')
    require_permission('integrations.read')
    return _save_agent_modules(grants=False)


@bp.put('/agent-modules/grants')
def api_agent_module_grants_put():
    require_platform_operator()
    require_permission('business_settings.write')
    return _save_agent_modules(grants=True)


def _save_agent_modules(*, grants):
    from service import agent_modules
    data = request.get_json(silent=True)
    field = 'grants' if grants else 'enabled'
    if not isinstance(data, dict) or set(data) != {'revision', field} or not isinstance(data['revision'], str):
        return jsonify(error='invalid_module_settings'), 400
    tenant, storage = _tenant(), _storage()
    try:
        prepare = agent_modules.update_grants if grants else agent_modules.update_enabled
        value = prepare(storage, tenant, data[field])
    except PermissionError:
        return jsonify(error='module_not_granted'), 403
    except ValueError as exc:
        if exc.args == ('module_policy_not_initialized',):
            return jsonify(error='module_policy_not_initialized'), 409
        return _validation_failure(exc, 'invalid_module_settings')
    _audited_json_write(storage, tenant, agent_modules.FILENAME, value,
                        action='agent.modules.grants' if grants else 'agent.modules.settings',
                        expected_revision=data['revision'])
    return jsonify(ok=True, **agent_modules.snapshot(get_container(), tenant))


def _audit_operation(tenant, operation_id, action, result):
    user = management_user()
    AuditService().record(user=user['id'], role=user['roles'][0], ip=request.remote_addr or '',
        action=action, target=f'{tenant}/{operation_id}',
        extra={'tenant': tenant, 'source': 'API', 'result': result})


@bp.get('/business-channels')
def api_business_channels_get():
    _require_channel_owner()
    from service.business_channels import readiness
    response = jsonify(readiness(get_container(), _tenant()))
    response.headers['Cache-Control'] = 'no-store'
    return response


@bp.get('/business-email-setup')
def api_business_email_setup_get():
    _require_channel_owner()
    from service.business_email_setup import status
    response = jsonify(status(get_container(), _tenant()))
    response.headers['Cache-Control'] = 'no-store'
    return response


@bp.put('/business-email-setup')
def api_business_email_setup_put():
    _require_channel_owner()
    require_permission('integrations.read')
    require_permission('business_settings.write')
    from service import business_email_setup as setup, business_channels as channels
    data = request.get_json(silent=True)
    if (not isinstance(data, dict) or set(data) != {'settings', 'revision'}
            or not isinstance(data['revision'], str)):
        return jsonify(error='invalid_email_setup'), 400
    tenant, storage = _tenant(), _storage()
    try:
        value = setup.validate(data['settings'])
        recipients = channels.readiness(get_container(), tenant)['channels']['email']['sending_addresses']
        if channels.settings(storage, tenant)['email']['enabled'] and value['address'] not in recipients:
            return jsonify(error='email_setup_disable_before_change'), 409
    except ValueError:
        return jsonify(error='invalid_email_setup'), 400
    _audited_json_write(storage, tenant, setup.FILENAME, value, action='business.email.setup',
                        expected_revision=data['revision'])
    return jsonify(ok=True, **setup.status(get_container(), tenant))


@bp.put('/business-channels')
def api_business_channels_put():
    _require_channel_owner()
    require_permission('business_settings.write')
    require_permission('integrations.read')
    from service import business_channels as channels
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) != {'settings'}:
        return jsonify(error='invalid_channel_settings'), 400
    tenant, storage = _tenant(), _storage()
    try:
        value = channels.validate(data['settings'])
        ready = channels.readiness(get_container(), tenant)
        # A connection outage must not prevent an owner from switching handling off.
        previous = ready['settings']
        disabling_only = any(previous[key]['enabled'] and not row['enabled'] for key, row in value.items()) and all(
            row == previous[key] or row == {**previous[key], 'enabled': False} for key, row in value.items()
        )
        if not disabling_only:
            for channel, config in value.items():
                if config['enabled'] and not ready['channels'][channel]['in_plan']:
                    return jsonify(error='channel_not_in_plan'), 403
                if config['enabled'] and not ready['grants'][channel]:
                    return jsonify(error='channel_not_granted'), 403
                if config['enabled'] and not (ready['channels'][channel]['configured'] and ready['worker_enabled']):
                    return jsonify(error='channel_connection_required'), 409
                if channel == 'email':
                    from service import business_email_setup as setup
                    email_setup = setup.status(get_container(), tenant)
                    if config['enabled'] and not email_setup['can_enable']:
                        return jsonify(error='email_setup_verification_required'), 409
                    if config['provider_cleanup'] != 'keep' and not ready['channels']['email']['provider_cleanup_available']:
                        return jsonify(error='email_cleanup_not_supported'), 409
    except ValueError as exc:
        return _validation_failure(exc, 'invalid_channel_settings')
    _audited_json_write(storage, tenant, channels.FILENAME, value, action='business.channels.update')
    return jsonify(ok=True, **channels.readiness(get_container(), tenant))


@bp.put('/business-channel-grants')
def api_business_channel_grants_put():
    require_platform_operator()
    require_permission('business_settings.write')
    from service import business_channels as channels
    try:
        value = channels.validate_grants(request.get_json(silent=True))
    except ValueError as exc:
        return _validation_failure(exc, 'invalid_channel_grants')
    tenant = _tenant()
    storage = _storage()
    from service import agent_modules
    raw = agent_modules.document(storage, tenant)
    if raw is not None:
        try:
            config = agent_modules.validate(raw)
        except ValueError:
            return jsonify(error='invalid_module_configuration'), 409
        for channel, granted in value.items():
            config['modules'][channel]['granted'] = granted
        _audited_json_write(storage, tenant, agent_modules.FILENAME, config,
                            action='business.channels.grant', expected_revision=revision(raw))
    else:
        _audited_json_write(storage, tenant, channels.GRANTS_FILE, value, action='business.channels.grant')
    return jsonify(ok=True, grants=value)


@bp.get('/channel-routes')
def api_channel_routes_get():
    """Platform administrators only: the numbers and addresses assigned to this business."""
    require_platform_operator()
    require_permission('integrations.read')
    from service import channel_routes
    tenant, storage = _tenant(), _storage()
    try:
        raw = storage.read_json(tenant, channel_routes.FILENAME)
    except FileNotFoundError:
        raw = None
    try:
        routes = channel_routes.validate(raw) if raw is not None else channel_routes.document(storage, tenant)
    except ValueError:
        return jsonify(error='invalid_channel_routes'), 409
    response = jsonify(routes=routes, revision=revision(raw))
    response.headers['Cache-Control'] = 'no-store'
    return response


@bp.put('/channel-routes')
def api_channel_routes_put():
    """Assign numbers and addresses; one already used by another business is refused."""
    require_platform_operator()
    require_permission('business_settings.write')
    from service import channel_routes
    data = request.get_json(silent=True)
    if (not isinstance(data, dict) or set(data) != {'routes', 'revision'}
            or not isinstance(data['revision'], str)):
        return jsonify(error='invalid_channel_routes'), 400
    tenant, storage = _tenant(), _storage()
    try:
        value = channel_routes.validate(data['routes'])
    except ValueError:
        return jsonify(error='invalid_channel_routes'), 400
    taken = channel_routes.conflicts(tenant, value)
    if taken:
        return jsonify(error='route_assigned_elsewhere', recipients=taken), 409
    _audited_json_write(storage, tenant, channel_routes.FILENAME, value, action='business.channels.routes',
                        expected_revision=data['revision'])
    channel_routes.invalidate()
    return jsonify(ok=True, routes=value, revision=revision(value))


@bp.get('/business-operations')
def api_business_operations_get():
    _require_channel_owner()
    from service.business_operations import listing
    import sqlite3
    try:
        review = request.args.get('review')
        if review is not None and review not in ('email', 'phone'):
            return jsonify(error='invalid_channel'), 400
        rows = listing(_tenant(), review=review) if review else listing(_tenant())
    except (RuntimeError, sqlite3.OperationalError) as exc:
        logger.error('Channel storage unavailable (%s)', type(exc).__name__)
        return jsonify(error='channel_storage_unavailable'), 503
    response = jsonify(operations=rows)
    response.headers['Cache-Control'] = 'no-store'
    return response


@bp.post('/business-operations/<operation_id>/decision')
def api_business_operations_decision(operation_id):
    _require_channel_owner()
    require_permission('customers.read')
    require_permission('business_settings.write')
    from service import business_operations as operations, business_channels as channels, channel_worker
    if not re.fullmatch(r'[a-f0-9]{32}', operation_id):
        return jsonify(error='invalid_operation_id'), 400
    data = request.get_json(silent=True)
    if (not isinstance(data, dict) or set(data) - {'decision', 'version', 'reply'}
            or not isinstance(data.get('decision'), str) or data['decision'] not in {'approve', 'reject', 'complete', 'take_over', 'resume'}
            or type(data.get('version')) is not int or data['version'] < 1
            or (data.get('reply') is not None and (not isinstance(data['reply'], str)
                or len(data['reply']) > 6000 or '\x00' in data['reply']))):
        return jsonify(error='invalid_operation_decision'), 400
    tenant = _tenant()
    try:
        job = operations.get(tenant, operation_id)
        if job is None:
            abort(404)
        if job['conversation_id'] == 'platform-support':
            abort(403)
        if data.get('decision') == 'approve' and not channels.active(_storage(), tenant, job['channel']):
            return jsonify(error='channel_disabled'), 409
        # Audit the authorised instruction before mutating the queue. An audit
        # storage failure must not leave a reply approved for background sending.
        _audit_operation(tenant, operation_id, 'business.operation.decision', data['decision'])
        if data['decision'] in {'take_over', 'resume'}:
            outcome = operations.set_thread_review(tenant, operation_id, data['version'], data['decision'] == 'take_over')
        else:
            outcome = operations.decide(tenant, operation_id, data.get('version'), data.get('decision'), reply=data.get('reply'))
    except LookupError:
        abort(404)
    except ValueError as exc:
        return _validation_failure(exc, 'operation_changed', 409)
    channel_worker.wake()
    return jsonify(ok=True, operation=outcome)


@bp.post('/business-operations/<operation_id>/action')
def api_business_operations_action(operation_id):
    _require_channel_owner()
    require_permission('customers.read')
    require_permission('business_settings.write')
    from service import business_operations as operations
    from service.conversion_actions import submit_action, ActionError
    if not re.fullmatch(r'[a-f0-9]{32}', operation_id):
        return jsonify(error='invalid_operation_id'), 400
    data = request.get_json(silent=True)
    if (not isinstance(data, dict) or set(data) != {'version', 'action'}
            or type(data.get('version')) is not int or data['version'] < 1
            or not isinstance(data['action'], dict)
            or set(data['action']) - {'action', 'name', 'contact', 'details', 'slot_id', 'consent'}
            or not isinstance(data['action'].get('action'), str)
            or data['action']['action'] not in {'consultation', 'quote', 'callback'}
            or data['action'].get('consent') is not True):
        return jsonify(error='invalid_operation_action'), 400
    tenant = _tenant()
    # Stable key and frozen payload protect against double clicks, timeouts and
    # forged customer-supplied action IDs. This endpoint never sends a reply.
    try:
        _audit_operation(tenant, operation_id, 'business.operation.action', 'approved')
        job = operations.begin_action(tenant, operation_id, data['version'], data['action'])
    except LookupError:
        abort(404)
    except ValueError as exc:
        return _validation_failure(exc, 'operation_changed', 409)
    try:
        outcome = submit_action(_storage(), tenant,
            {**data['action'], 'idempotency_key': 'operation-'+job['id']},
            'operation-'+job['id'], conversation_id=job['conversation_id'])
        label = 'Appointment confirmed' if outcome['status'] == 'confirmed' else 'Request recorded for the team'
        saved = operations.finish(tenant, job['id'], job['lease'], 'completed',
            reply=label+'. Reference: '+outcome['reference'], provider_id=outcome['reference'])
        if not saved:
            return jsonify(error='action_outcome_needs_reconciliation'), 409
    except ActionError as exc:
        operations.finish(tenant, job['id'], job['lease'], 'needs_review', reply=job['reply'], error_code=exc.code)
        return jsonify(error=exc.code), exc.status
    except Exception:
        operations.finish(tenant, job['id'], job['lease'], 'uncertain', reply=job['reply'], error_code='action_outcome_unknown')
        return jsonify(error='action_outcome_unknown'), 503
    _audit_operation(tenant, operation_id, 'business.operation.action', outcome['status'])
    return jsonify(ok=True, outcome=outcome, operation=operations.get(tenant, job['id']))


@bp.put("/widget")
def api_widget_put():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "widget_payload_must_be_object"}), 400

    tenant = _tenant()
    storage = _storage()
    before = storage.read_json(tenant, "branding.json")
    branding = dict(before) if isinstance(before, dict) else {}
    existing = branding.get("widget") or {}
    existing = dict(existing) if isinstance(existing, dict) else {}

    widget = {
        **existing,
        "chat_title": _clean_widget_text(data.get("chat_title"), "chat_title", 80) or "Sales assistant",
        "greeting": _clean_widget_text(data.get("greeting"), "greeting", 240) or "Hi! How can I help you today?",
        "avatar": _clean_widget_avatar(data.get("avatar")),
        "assistant_name": _clean_assistant_name(
            data.get("assistant_name", existing.get("assistant_name") or existing.get("chat_title") or "Sales Assistant")
        ),
        "company_logo_url": _clean_widget_logo(data.get("company_logo_url", existing.get("company_logo_url", ""))),
        "style": _clean_widget_style(data.get("style", existing.get("style", "midnight"))),
        "accent_color": _clean_widget_accent(data.get("accent_color", existing.get("accent_color"))),
        "dynamic_theme": _clean_widget_bool(data.get("dynamic_theme"), bool(existing.get("dynamic_theme", False))),
        **{field: _clean_widget_custom_color(data.get(field, existing.get(field, "")), field)
           for field in _WIDGET_CUSTOM_COLORS},
        "allowed_origins": _clean_allowed_origins(data.get("allowed_origins", [])),
    }
    branding["widget"] = widget
    snapshot = _audited_json_write(storage, tenant, "branding.json", branding,
                                  action="widget.update", expected_revision=revision(before))
    _invalidate_tenant(tenant)
    return jsonify({"ok": True, "snapshot": snapshot, **_widget_response(tenant, branding)})


@bp.post("/mode")
def api_mode_set():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "mode_payload_must_be_object"}), 400
    mode = str(data.get("mode") or "").strip().upper()
    if mode not in {"V5", "V6", "V7", "AIV7", "AIV7_FLAGSHIP"}:
        return jsonify({"error": "invalid_mode"}), 400

    tenant = _tenant()
    storage = _storage()
    before = storage.read_json(tenant, "overrides.json")
    overrides = dict(before) if isinstance(before, dict) else {}
    ai = overrides.get("ai")
    ai = dict(ai) if isinstance(ai, dict) else {}
    normalized_mode = "v7" if mode.startswith("AIV7") else mode.lower()
    ai["mode"] = normalized_mode
    overrides["ai"] = ai
    _audited_json_write(storage, tenant, "overrides.json", overrides,
                        action="agent.mode.update", expected_revision=revision(before))
    _invalidate_tenant(tenant)
    return jsonify({"ok": True, "mode": normalized_mode})


@bp.get("/insights")
def api_insights():
    """
    Single endpoint the dashboard uses.

    Contract (used by dashboard/static/js/charts.js):
      - kpis
      - message_volume
      - sessions_per_bucket
      - channels_total
      - top_intents
      - fallbacks
      - overview_daily
    """
    tenant = _tenant()
    minutes = _int_arg("minutes", 1440, maximum=525600)
    bucket = _int_arg("bucket", 60, maximum=1440)
    top = _int_arg("top", 10, maximum=100)
    limit = _int_arg("limit", 50, maximum=200)

    # KPIs
    kpis = get_kpis(tenant=tenant, minutes=minutes)
    sales_funnel = get_sales_funnel(tenant=tenant, minutes=minutes)

    if request.args.get('summary') == 'home':
        # No chart series, raw questions, logs or billing history on initial load.
        from service.business_operations import channel_counts
        from service.webhook_inbox import delivery_counts
        user = management_user()
        summary = {
            'tenant': tenant, 'window_minutes': minutes, 'kpis': kpis, 'sales_funnel': sales_funnel,
            'channel_breakdown': get_channel_breakdown(tenant=tenant, minutes=minutes),
            'sessions_by_channel': _safe_import("get_sessions_by_channel", _fb_dict)(tenant=tenant, minutes=minutes),
            'home_channel_counts': channel_counts(tenant, minutes),
            'whatsapp_delivery': delivery_counts(tenant, minutes),
            'top_intents': get_top_intents(tenant=tenant, minutes=minutes, top=top),
            'leads': get_leads(tenant=tenant, limit=limit) if has_permission(user, "customers.read") else [],
        }
        if has_permission(user, 'view_costs'):
            from service.usage_payments import reconciliation_summary
            summary['reconciliation'] = reconciliation_summary(tenant)
        return jsonify(summary)

    # Timeseries
    msg_series = get_timeseries(tenant=tenant, minutes=minutes, bucket_minutes=bucket)
    sess_series = get_sessions_timeseries(tenant=tenant, minutes=minutes, bucket_minutes=bucket)

    # Breakdowns
    channels = get_channels_split(tenant=tenant, minutes=minutes)
    intents = get_top_intents(tenant=tenant, minutes=minutes, top=top)
    fallbacks = get_fallbacks(tenant=tenant, minutes=minutes, top=top)
    user = management_user()
    errors = get_errors(tenant=tenant, minutes=minutes, top=top) if has_permission(user, "errors.read") else []
    questions = get_common_questions(tenant=tenant, minutes=minutes, top=top) if has_permission(user, "conversations.read") else []
    leads = get_leads(tenant=tenant, limit=limit) if has_permission(user, "customers.read") else []

    # Overview daily series (powers the "overview" chart)
    overview_daily = get_overview_daily(tenant=tenant, minutes=minutes, limit_days=45)

    # Optional extras (safe if not implemented)
    ch_breakdown = get_channel_breakdown(tenant=tenant, minutes=minutes)
    wa_share = get_whatsapp_store_share(tenant=tenant, minutes=minutes, limit=12)

    channels_total = [{"label": ch, "count": v.get("total", 0)} for ch, v in (channels or {}).items()]

    payload = {
        "tenant": tenant,
        "window_minutes": minutes,
        "bucket_minutes": bucket,
        "kpis": kpis,
        "sales_funnel": sales_funnel,
        "message_volume": msg_series,
        "sessions_per_bucket": sess_series,
        "sessions_by_channel": _safe_import("get_sessions_by_channel", _fb_dict)(tenant=tenant, minutes=minutes),
        "channels": channels,
        "channels_total": channels_total,
        "channel_breakdown": ch_breakdown,
        "whatsapp_store_share": wa_share,
        "top_intents": intents,
        "fallbacks": fallbacks,
        "errors": errors,
        "common_questions": questions,
        "leads": leads,
        "overview_daily": overview_daily,
    }
    if request.args.get('home_channels') == '1':
        from service.business_operations import channel_counts
        payload['home_channel_counts'] = channel_counts(tenant, minutes)
    if has_permission(user,'view_costs'):
        from service.ai_budget import customer_report
        budget=customer_report(tenant)
        payload['ai_budget']={key:budget[key] for key in ('available_pence','monthly_spent_pence','used_pence','month')}
        payload['ai_budget']['recent_automatic_recharges']=[item for item in budget['automatic_recharge']['attempts'] if item['status']=='succeeded'][:3]
    return jsonify(payload)


@bp.get("/statistics")
def api_statistics():
    from service.statistics import get_statistics

    tenant = _tenant()
    days = _int_arg("days", 30, maximum=365)
    channel = request.args.get("channel", "all")
    if channel not in {"all", "web", "whatsapp"}:
        return jsonify(error="invalid_statistics_channel"), 400
    documents = _storage().read_json_many(tenant, ("offers.json", "catalog.json"))
    if "catalog.json" not in documents:
        raise FileNotFoundError("catalog.json")
    offers = documents.get("offers.json", [])
    response = jsonify(get_statistics(tenant=tenant, days=days, channel=channel, offers=offers,
                                      catalog=documents["catalog.json"]))
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.post('/recorded-sales')
def api_record_sale():
    from service.product_metrics import record_sale
    if not is_platform_operator() and 'business_owner' not in user_roles():
        abort(403, description='company_owner_required')
    tenant = _tenant()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error='Enter a sale record.'), 400
    try:
        result = record_sale(tenant, data, _storage().read_json(tenant, 'catalog.json'))
    except ValueError as exc:
        return _validation_failure(exc, 'sale_record_failed', public_messages=(
            'Invalid sale reference. Reload and try again.',
            'Choose a product from this company’s catalogue.',
            'Enter a past sale date, positive quantity (up to 3 decimals) and GBP total (up to 2 decimals).',
            'Choose web, WhatsApp or offline sales.',
            'This sale reference was already used. Refresh before recording another sale.',
        ))
    _audit('sale.record', f"{tenant}/{result['id']}")
    return jsonify(result), 200


@bp.post('/recorded-sales/<sale_id>/void')
def api_void_sale(sale_id):
    from service.product_metrics import void_sale
    if not is_platform_operator() and 'business_owner' not in user_roles():
        abort(403, description='company_owner_required')
    tenant = _tenant()
    if not void_sale(tenant, sale_id):
        abort(404)
    _audit('sale.void', f'{tenant}/{sale_id}')
    return jsonify(ok=True)


@bp.get("/kpis")
def api_kpis():
    minutes = _int_arg("minutes", 1440, maximum=525600)
    return jsonify(get_kpis(tenant=_tenant(), minutes=minutes))


@bp.get("/timeseries")
def api_timeseries():
    minutes = _int_arg("minutes", 1440, maximum=525600)
    bucket = _int_arg("bucket", 60, maximum=1440)
    return jsonify(get_timeseries(tenant=_tenant(), minutes=minutes, bucket_minutes=bucket))


@bp.get("/sessions_timeseries")
def api_sessions_timeseries():
    minutes = _int_arg("minutes", 1440, maximum=525600)
    bucket = _int_arg("bucket", 60, maximum=1440)
    return jsonify(get_sessions_timeseries(tenant=_tenant(), minutes=minutes, bucket_minutes=bucket))


@bp.get("/channels")
def api_channels():
    minutes = _int_arg("minutes", 1440, maximum=525600)
    return jsonify(get_channels_split(tenant=_tenant(), minutes=minutes))


@bp.get("/intents")
def api_intents():
    minutes = _int_arg("minutes", 1440, maximum=525600)
    top = _int_arg("top", 10, maximum=100)
    return jsonify(get_top_intents(tenant=_tenant(), minutes=minutes, top=top))


@bp.get("/fallbacks")
def api_fallbacks():
    minutes = _int_arg("minutes", 1440, maximum=525600)
    top = _int_arg("top", 10, maximum=100)
    return jsonify(get_fallbacks(tenant=_tenant(), minutes=minutes, top=top))


@bp.get("/errors")
def api_errors():
    minutes = _int_arg("minutes", 1440, maximum=525600)
    top = _int_arg("top", 10, maximum=100)
    return jsonify(get_errors(tenant=_tenant(), minutes=minutes, top=top))


@bp.get("/questions")
def api_questions():
    minutes = _int_arg("minutes", 1440, maximum=525600)
    top = _int_arg("top", 10, maximum=100)
    return jsonify(get_common_questions(tenant=_tenant(), minutes=minutes, top=top))


@bp.get("/leads")
def api_leads():
    limit = _int_arg("limit", 50, maximum=200)
    return jsonify(get_leads(tenant=_tenant(), limit=limit, query=request.args.get('q', '')[:150],
                             lead_id=request.args.get('lead_id', '')[:256]))


_LEAD_STATUSES = {"Open", "Contacted", "Qualified", "Won", "Lost"}


@bp.put("/leads/<string:lead_id>")
def api_lead_status_put(lead_id: str):
    data = request.get_json(silent=True)
    status = str(data.get("status") or "").strip() if isinstance(data, dict) else ""
    if status not in _LEAD_STATUSES:
        return jsonify({"error": "invalid_lead_status"}), 400
    if not lead_id or len(lead_id) > 256:
        return jsonify({"error": "invalid_lead_id"}), 400

    tenant = _tenant()
    if not update_lead_status(tenant=tenant, lead_id=lead_id, status=status):
        return jsonify({"error": "lead_not_found"}), 404
    _audit("lead.status", f"{tenant}/lead-status", after={"status": status})
    return jsonify({"ok": True, "status": status})

@bp.get("/conversations")
def api_conversations():
    from service.analytics_db import _conn, _ensure_ready, _since, _norm_tenant, search_terms
    from service import session_store
    from service.conversation_views import conversation_message
    tenant = _norm_tenant(_tenant())
    since = None if request.args.get("period") == "all" else _since(_int_arg("minutes", 1440, maximum=43200))
    try:
        before = int(request.args.get("before", "9223372036854775807"))
    except ValueError:
        abort(400)
    if not 1 <= before <= 9223372036854775807:
        abort(400)
    channel = request.args.get('channel', '').strip().lower()
    if len(channel) > 50:
        abort(400)
    terms = search_terms(request.args.get('q', '')[:150])
    postgres = session_store._using_postgres()
    mark = '%s' if postgres else '?'
    schema = 'v7_private.' if postgres else ''
    filters = [f'm.id < {mark}']
    args = [tenant, before]
    if since:
        filters.append(f'm.ts_utc >= {mark}')
        args.append(since)
    if channel:
        filters.append(f'LOWER(m.channel) = {mark}')
        args.append(channel)
    contacts = bool(terms) and has_permission(management_user(), 'customers.read')
    for term in terms:
        predicate = f"LOWER(COALESCE(m.text,'') || ' ' || m.channel || ' ' || CAST(m.ts_utc AS TEXT)) LIKE {mark} ESCAPE '!'"
        args.append(term)
        if contacts:
            # Build the matching identifier sets once per term, including on SQLite.
            # A correlated lookup would scan every tenant contact for each message.
            matched = (f"FROM {schema}leads WHERE tenant={mark} AND "
                       f"LOWER(COALESCE(name,'') || ' ' || COALESCE(phone,'')) LIKE {mark} ESCAPE '!'")
            predicate += (f" OR m.lead_id IN (SELECT lead_id {matched} AND lead_id NOT IN ('','unknown'))"
                          f" OR m.session_id IN (SELECT last_session_id {matched} "
                          "AND last_session_id NOT IN ('','unknown'))")
            args.extend([tenant, term, tenant, term])
        filters.append('(' + predicate + ')')
    # Keep public message numbers scoped to this business across searches and pages.
    sql = (f"WITH tenant_messages AS (SELECT ROW_NUMBER() OVER (ORDER BY id) AS id, ts_utc, "
           f"channel,event_type,text,session_id,lead_id FROM {schema}events WHERE tenant={mark} "
           "AND event_type IN ('msg_in','msg_out','navigation_click')) "
           "SELECT m.id,m.ts_utc,m.channel,m.event_type,m.text,m.session_id FROM tenant_messages m WHERE "
           + ' AND '.join(filters) + " ORDER BY m.id DESC LIMIT 51")
    _ensure_ready()
    if postgres:
        from psycopg.rows import dict_row
        with session_store.postgres_connection(tenant) as db, db.cursor(row_factory=dict_row) as cursor:
            rows = cursor.execute(sql, args).fetchall()
    else:
        with _conn() as db:
            rows = db.execute(sql, args).fetchall()
    return jsonify(messages=[conversation_message(row, tenant, current_app.secret_key) for row in rows[:50]],
                   has_more=len(rows) > 50, next_before=rows[49]["id"] if len(rows) > 50 else None)


@bp.get("/integrations")
def api_integrations():
    import os
    from service.whatsapp_configuration import setup_status
    tenant = _tenant()
    c = get_container()
    whatsapp = setup_status(c, tenant, include_costs=has_permission(management_user(), "view_costs"))
    response = jsonify(
        tenant=tenant, whatsapp_assigned=any(provider["recipients"] for provider in whatsapp["providers"].values()),
        meta_configured=whatsapp["providers"]["meta"]["configured"],
        twilio_configured=whatsapp["providers"]["twilio"]["configured"],
        ai_configured=bool(os.getenv("OPENAI_API_KEY")),
        whatsapp=whatsapp,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.post("/whatsapp-qr")
def api_whatsapp_qr():
    from service.whatsapp_qr import create_whatsapp_qr

    tenant = _tenant()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Enter a WhatsApp number and optional message."), 400
    try:
        result = create_whatsapp_qr(data.get("phone"), data.get("message", ""))
    except ValueError as exc:
        return _validation_failure(exc, 'whatsapp_qr_failed', public_messages=(
            'Enter the full WhatsApp number with its country code.',
            'Use an international number, for example +44 7700 900123; omit the local leading zero.',
            'The optional message must be plain text of 160 characters or fewer.',
        ))
    _audit("whatsapp.qr.create", f"{tenant}/whatsapp-qr")
    response = jsonify(tenant=tenant, **result)
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/platform")
def api_platform():
    require_platform_operator()
    from service.platform_overview import get_platform_overview
    return jsonify(get_platform_overview(get_container(), minutes=_int_arg("minutes", 1440, maximum=43200),
                                         page=_int_arg("page", 1, maximum=100000)))


def _message_limits_payload(values):
    from service import customer_message_limits as message_limits
    return {'limits': values, 'default': message_limits.DEFAULT_LIMIT,
            'minimum': message_limits.MIN_LIMIT, 'maximum': message_limits.MAX_LIMIT}


@bp.get('/message-limits')
def api_message_limits_get():
    """How many messages one customer may send per day by website chat and WhatsApp (None: unlimited)."""
    from service import customer_message_limits as message_limits
    try:
        values = message_limits.limits(_tenant())
    except Exception as exc:
        logger.error('Message limits unavailable (%s)', type(exc).__name__)
        return jsonify(error='message_limits_unavailable'), 503
    response = jsonify(_message_limits_payload(values))
    response.headers['Cache-Control'] = 'no-store'
    return response


@bp.put('/message-limits')
def api_message_limits_put():
    """Set one channel's daily limit per customer for this business only."""
    from service import customer_message_limits as message_limits
    data = request.get_json(silent=True)
    if (not isinstance(data, dict) or set(data) != {'channel', 'limit'}
            or data['channel'] not in message_limits.CHANNELS):
        return jsonify(error='invalid_message_limit'), 400
    tenant = _tenant()
    try:
        values = message_limits.save(tenant, data['channel'], data['limit'], management_user()['id'])
    except ValueError as exc:
        return _validation_failure(exc, 'invalid_message_limit',
                                   public_messages=('invalid_message_limit', 'message_limits_unavailable'))
    _audit('business.message_limit_changed', tenant + ':' + data['channel'])
    return jsonify(_message_limits_payload(values))


@bp.get('/service-controls')
def api_service_controls_get():
    """This business's AI pauses, and anything the platform has suspended."""
    if not has_permission(management_user(), 'service.pause'):
        require_permission('business_settings.read')
    from service import service_controls
    try:
        state = service_controls.business_state(_tenant())
    except Exception as exc:
        logger.error('Service controls unavailable (%s)', type(exc).__name__)
        return jsonify(error='service_controls_unavailable'), 503
    user = management_user()
    response = jsonify(**state, can_pause=has_permission(user, 'service.pause'))
    response.headers['Cache-Control'] = 'no-store'
    return response


@bp.put('/service-controls')
def api_service_controls_put():
    """Pause or resume all AI, or one channel, for this business only."""
    require_permission('service.pause')
    from service import service_controls
    data = request.get_json(silent=True)
    if (not isinstance(data, dict) or set(data) != {'scope', 'paused'} or type(data['paused']) is not bool
            or data['scope'] not in ('all', *service_controls.CHANNELS)):
        return jsonify(error='invalid_service_control'), 400
    tenant = _tenant()
    scope = service_controls.key('business', tenant, None if data['scope'] == 'all' else data['scope'])
    try:
        service_controls.set_control(scope, data['paused'], management_user()['id'])
    except ValueError as exc:
        return _validation_failure(exc, 'invalid_service_control',
                                   public_messages=('invalid_service_control', 'service_controls_unavailable'))
    _audit('business.ai_paused' if data['paused'] else 'business.ai_resumed', tenant + ':' + data['scope'],
           after={'active': not data['paused']})
    return jsonify(**service_controls.business_state(tenant), can_pause=True)


@bp.get('/platform/service-controls')
def api_platform_service_controls_get():
    """Platform administrators only: every active kill switch."""
    require_platform_operator()
    require_permission('platform.read')
    from service import service_controls
    try:
        rows = service_controls.platform_state()
    except Exception as exc:
        logger.error('Service controls unavailable (%s)', type(exc).__name__)
        return jsonify(error='service_controls_unavailable'), 503
    response = jsonify(controls=rows, channels=list(service_controls.CHANNELS))
    response.headers['Cache-Control'] = 'no-store'
    return response


@bp.put('/platform/service-controls')
def api_platform_service_controls_put():
    """Suspend or restore the whole platform, one channel, one business, or one channel of one business."""
    require_platform_operator()
    require_permission('platform.read')
    require_permission('business_settings.write')
    from service import service_controls
    data = request.get_json(silent=True)
    if (not isinstance(data, dict) or set(data) != {'tenant', 'channel', 'paused', 'reason'}
            or type(data['paused']) is not bool or not isinstance(data['reason'], str)
            or (data['tenant'] is not None and not isinstance(data['tenant'], str))
            or (data['channel'] is not None and data['channel'] not in service_controls.CHANNELS)):
        return jsonify(error='invalid_service_control'), 400
    reason = data['reason'].strip()
    if data['paused'] and not 5 <= len(reason) <= 500:
        return jsonify(error='service_control_reason_required'), 400
    tenant = data['tenant'] if data['tenant'] is None else _platform_target(data['tenant'])
    if data['tenant'] is not None and tenant is None:
        return jsonify(error='unknown_tenant'), 404
    try:
        scope = service_controls.key('platform', tenant, data['channel'])
        service_controls.set_control(scope, data['paused'], management_user()['id'], reason)
    except ValueError as exc:
        return _validation_failure(exc, 'invalid_service_control',
                                   public_messages=('invalid_service_control', 'service_controls_unavailable'))
    _incident_audit('platform.service_suspended' if data['paused'] else 'platform.service_restored', scope, reason)
    return jsonify(controls=service_controls.platform_state(), channels=list(service_controls.CHANNELS))


def _platform_target(tenant: str) -> str | None:
    """The stored spelling of a business key, or None if there is no such business.

    Controls match keys exactly, so a differently-cased alias accepted by a
    case-insensitive filesystem must never become a control that matches nothing.
    """
    try:
        key = _storage().canonical_tenant_key(tenant)
        return key if _storage().tenant_exists(key) else None
    except ValueError:
        return None


def _incident_audit(action: str, target: str, reason: str, **details: Any) -> None:
    """Platform emergency actions keep their written reason in the audit log."""
    user = management_user()
    AuditService().record(user=user["id"], role=user["roles"][0], ip=request.remote_addr or "", action=action,
                          target=target, extra={"source": "API", "result": "success", "reason": reason[:500], **details})


@bp.post('/platform/revoke-access')
def api_platform_revoke_access():
    """Emergency: sign out one business, or every business, everywhere at once."""
    require_platform_operator()
    require_permission('platform.read')
    require_permission('business_settings.write')
    from service.incident_response import revoke_business_access
    data = request.get_json(silent=True)
    if (not isinstance(data, dict) or set(data) != {'tenant', 'reason'} or not isinstance(data['reason'], str)
            or (data['tenant'] is not None and not isinstance(data['tenant'], str))):
        return jsonify(error='invalid_revocation'), 400
    if not 5 <= len(data['reason'].strip()) <= 500:
        return jsonify(error='revocation_reason_required'), 400
    tenant = data['tenant'] if data['tenant'] is None else _platform_target(data['tenant'])
    if data['tenant'] is not None and tenant is None:
        return jsonify(error='unknown_tenant'), 404
    try:
        counts = revoke_business_access(tenant)
    except ValueError:
        return jsonify(error='invalid_revocation'), 400
    _incident_audit('platform.access_revoked', tenant or 'all_businesses', data['reason'].strip(), **counts)
    return jsonify(ok=True, **counts)


@bp.get('/platform/retention')
def api_platform_retention_get():
    """Platform administrators only: ended businesses, their 30 days, and those awaiting review."""
    require_platform_operator()
    require_permission('platform.read')
    from service.business_retention import RETENTION_SECONDS, review_queue
    response = jsonify(**review_queue(), retention_days=RETENTION_SECONDS // 86400)
    response.headers['Cache-Control'] = 'no-store'
    return response


@bp.put('/platform/retention')
def api_platform_retention_put():
    """Record a review decision. Deleting a business's data is not automated."""
    require_platform_operator()
    require_permission('platform.read')
    require_permission('business_settings.write')
    from service import business_retention
    data = request.get_json(silent=True)
    if (not isinstance(data, dict) or set(data) != {'tenant', 'decision'} or not isinstance(data['tenant'], str)
            or data['decision'] not in business_retention.DECISIONS):
        return jsonify(error='invalid_retention_decision'), 400
    try:
        business_retention.decide(data['tenant'], data['decision'], management_user()['id'])
    except ValueError as exc:
        return _validation_failure(exc, 'invalid_retention_decision', public_messages=(
            'invalid_retention_decision', 'retention_unavailable', 'unknown_retention_record'))
    _audit('platform.retention_decision', data['tenant'])
    return jsonify(**business_retention.review_queue(), retention_days=business_retention.RETENTION_SECONDS // 86400)
