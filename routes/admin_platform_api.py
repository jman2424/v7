"""Admin API routes for platform overview, message limits, service kill switches, and retention."""
from __future__ import annotations

import logging
from typing import Any

from flask import Blueprint, jsonify, request

from routes import get_container
from routes.public_errors import validation_error as _validation_failure
from routes.tenancy import require_platform_operator
from service.audit import AuditService
from service.security import has_permission, management_user, require_permission

logger = logging.getLogger("ADMIN.API")


def _message_limits_payload(values):
    from service import customer_message_limits as message_limits
    return {'limits': values, 'default': message_limits.DEFAULT_LIMIT,
            'minimum': message_limits.MIN_LIMIT, 'maximum': message_limits.MAX_LIMIT}


def register_platform_routes(
    bp: Blueprint,
    *,
    tenant_fn,
    storage_fn,
    int_arg_fn,
    audit_fn,
) -> None:
    """Attach platform oversight, service control, emergency revocation, and retention endpoints onto admin_api."""

    def _platform_target(tenant: str) -> str | None:
        try:
            key = storage_fn().canonical_tenant_key(tenant)
            return key if storage_fn().tenant_exists(key) else None
        except ValueError:
            return None

    def _incident_audit(action: str, target: str, reason: str, **details: Any) -> None:
        user = management_user()
        AuditService().record(user=user["id"], role=user["roles"][0], ip=request.remote_addr or "", action=action,
                              target=target, extra={"source": "API", "result": "success", "reason": reason[:500], **details})

    @bp.get("/schema-readiness")
    def api_schema_readiness():
        """Platform administrators only: later migration objects, present or missing."""
        require_platform_operator()
        from service.schema_readiness import inspect
        response = jsonify(inspect())
        response.headers['Cache-Control'] = 'no-store'
        return response

    @bp.post("/platform/test-email")
    def api_platform_test_email():
        """Platform administrators only: send one fixed test message to their own address."""
        require_platform_operator()
        from service import platform_test_email
        user = management_user()
        data = request.get_json(silent=True)
        if data is None:
            data = {}
        if not isinstance(data, dict) or set(data) - {'csrf_token'}:
            return jsonify(ok=False, error='invalid_test_email_request'), 400
        if any(request.args.get(name) for name in ('email', 'to', 'recipient')):
            return jsonify(ok=False, error='invalid_test_email_request'), 400
        email = platform_test_email.admin_email(user)
        if not email:
            AuditService().record(
                user=user['id'], role=user['roles'][0], ip=request.remote_addr or '',
                action='platform.test_email', target=user['id'],
                extra={'source': 'API', 'result': 'missing_email'},
            )
            return jsonify(ok=False, error='platform_admin_email_missing'), 400
        if not platform_test_email.allow(user['id']):
            AuditService().record(
                user=user['id'], role=user['roles'][0], ip=request.remote_addr or '',
                action='platform.test_email', target=user['id'],
                extra={'source': 'API', 'result': 'rate_limited'},
            )
            return jsonify(ok=False, error='test_email_rate_limited'), 429
        try:
            platform_test_email.send(email)
        except Exception as exc:
            error_class = type(exc).__name__
            logger.error('Platform test email failed error_class=%s', error_class)
            AuditService().record(
                user=user['id'], role=user['roles'][0], ip=request.remote_addr or '',
                action='platform.test_email', target=user['id'],
                extra={'source': 'API', 'result': 'failed', 'error_class': error_class},
            )
            return jsonify(ok=False, result='failed', error_class=error_class), 502
        AuditService().record(
            user=user['id'], role=user['roles'][0], ip=request.remote_addr or '',
            action='platform.test_email', target=user['id'],
            extra={'source': 'API', 'result': 'sent'},
        )
        response = jsonify(ok=True, result='sent')
        response.headers['Cache-Control'] = 'no-store'
        return response

    @bp.get("/platform")
    def api_platform():
        require_platform_operator()
        from service.platform_overview import get_platform_overview
        return jsonify(get_platform_overview(get_container(), minutes=int_arg_fn("minutes", 1440, maximum=43200),
                                             page=int_arg_fn("page", 1, maximum=100000)))

    @bp.get('/message-limits')
    def api_message_limits_get():
        """How many messages one customer may send per day by website chat and WhatsApp (None: unlimited)."""
        from service import customer_message_limits as message_limits
        try:
            values = message_limits.limits(tenant_fn())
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
        tenant = tenant_fn()
        try:
            values = message_limits.save(tenant, data['channel'], data['limit'], management_user()['id'])
        except ValueError as exc:
            return _validation_failure(exc, 'invalid_message_limit',
                                       public_messages=('invalid_message_limit', 'message_limits_unavailable'))
        audit_fn('business.message_limit_changed', tenant + ':' + data['channel'])
        return jsonify(_message_limits_payload(values))

    @bp.get('/service-controls')
    def api_service_controls_get():
        """This business's AI pauses, and anything the platform has suspended."""
        if not has_permission(management_user(), 'service.pause'):
            require_permission('business_settings.read')
        from service import service_controls
        try:
            state = service_controls.business_state(tenant_fn())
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
        tenant = tenant_fn()
        scope = service_controls.key('business', tenant, None if data['scope'] == 'all' else data['scope'])
        try:
            service_controls.set_control(scope, data['paused'], management_user()['id'])
        except ValueError as exc:
            return _validation_failure(exc, 'invalid_service_control',
                                       public_messages=('invalid_service_control', 'service_controls_unavailable'))
        audit_fn('business.ai_paused' if data['paused'] else 'business.ai_resumed', tenant + ':' + data['scope'],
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
        audit_fn('platform.retention_decision', data['tenant'])
        return jsonify(**business_retention.review_queue(), retention_days=business_retention.RETENTION_SECONDS // 86400)
