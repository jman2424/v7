"""Admin API routes for business channels, email setup, channel routing, and queued operations."""
from __future__ import annotations

from datetime import datetime, timezone
import logging
import re
import sqlite3

from flask import Blueprint, abort, jsonify, request

from routes import get_container
from routes.public_errors import validation_error as _validation_failure
from routes.tenancy import require_platform_operator
from service.business_management import revision
from service.security import require_permission

logger = logging.getLogger("ADMIN.API")


def register_channel_routes(
    bp: Blueprint,
    *,
    tenant_fn,
    storage_fn,
    require_channel_owner_fn,
    audited_json_write_fn,
    audit_operation_fn=None,
) -> None:
    """Attach business-channel and operations endpoints onto the shared authenticated admin_api blueprint."""

    def _call_audit_operation(tenant, operation_id, action, result):
        from routes import admin_api_routes as _api
        fn = getattr(_api, '_audit_operation', audit_operation_fn)
        return fn(tenant, operation_id, action, result)

    @bp.route('/channel-connections', methods=['GET', 'POST'])
    def api_channel_connections():
        require_channel_owner_fn()
        require_permission('integrations.read')
        from service import owner_connections
        tenant = tenant_fn()
        try:
            if request.method == 'POST':
                require_permission('business_settings.write')
                value = owner_connections.change(get_container(), tenant, request.get_json(silent=True))
            else:
                value = owner_connections.summary(get_container(), tenant, request.args.get('channel', ''))
        except owner_connections.SetupError as exc:
            code = str(exc)
            return jsonify(error=code), (409 if code in {'connection_changed', 'route_in_use'} else 400)
        except (TypeError, ValueError):
            return jsonify(error='invalid_connection'), 400
        except (RuntimeError, OSError, sqlite3.Error):
            return jsonify(error='connection_unavailable'), 503
        response = jsonify(value)
        response.headers['Cache-Control'] = 'no-store'
        return response

    @bp.get('/business-channels')
    def api_business_channels_get():
        require_channel_owner_fn()
        from service import channel_controls
        from service.business_channels import readiness
        tenant = tenant_fn()
        # One read shows every channel's state, so the overview stays well inside the rate limit.
        delivery = {name: channel_controls.read(storage_fn(), tenant, name)['mode'] for name in channel_controls.CHANNELS}
        # Use the exact base against which the inbound signatures are verified.
        from service.whatsapp_configuration import public_origin
        origin = public_origin(get_container().settings)
        setup = {name: f'{origin}/channels/phone/{name}' for name in ('incoming', 'status')} if origin else {}
        response = jsonify(**readiness(get_container(), tenant), delivery=delivery, phone_setup=setup)
        response.headers['Cache-Control'] = 'no-store'
        return response

    @bp.get('/business-email-setup')
    def api_business_email_setup_get():
        require_channel_owner_fn()
        from service.business_email_setup import status
        response = jsonify(status(get_container(), tenant_fn()))
        response.headers['Cache-Control'] = 'no-store'
        return response

    @bp.put('/business-email-setup')
    def api_business_email_setup_put():
        require_channel_owner_fn()
        require_permission('integrations.read')
        require_permission('business_settings.write')
        from service import business_email_setup as setup, business_channels as channels
        data = request.get_json(silent=True)
        if (not isinstance(data, dict) or set(data) != {'settings', 'revision'}
                or not isinstance(data['revision'], str)):
            return jsonify(error='invalid_email_setup'), 400
        tenant, storage = tenant_fn(), storage_fn()
        try:
            from service.owner_connections import indexed
            if indexed(tenant, 'email'):
                return jsonify(error='disconnect_owner_route_first'), 409
            value = setup.validate(data['settings'])
            recipients = channels.readiness(get_container(), tenant)['channels']['email']['sending_addresses']
            if channels.settings(storage, tenant)['email']['enabled'] and value['address'] not in recipients:
                return jsonify(error='email_setup_disable_before_change'), 409
        except ValueError:
            return jsonify(error='invalid_email_setup'), 400
        audited_json_write_fn(storage, tenant, setup.FILENAME, value, action='business.email.setup',
                              expected_revision=data['revision'])
        return jsonify(ok=True, **setup.status(get_container(), tenant))

    @bp.put('/business-channels')
    def api_business_channels_put():
        require_channel_owner_fn()
        require_permission('business_settings.write')
        require_permission('integrations.read')
        from service import business_channels as channels
        data = request.get_json(silent=True)
        if (not isinstance(data, dict) or set(data) not in ({'settings'}, {'settings', 'revision'})
                or ('revision' in data and not isinstance(data['revision'], str))):
            return jsonify(error='invalid_channel_settings'), 400
        tenant, storage = tenant_fn(), storage_fn()
        try:
            value = channels.validate(data['settings'])
            ready = channels.readiness(get_container(), tenant)
            # Older clients omit the revision. Still guard against changes
            # between the checks below and the audited write.
            expected = data.get('revision', ready['revision'])
            if expected != ready['revision']:
                return jsonify(error='channel_settings_changed'), 409
            # A connection outage must not prevent an owner from switching handling off.
            previous = ready['settings']
            if value['phone']['draco'] is None:  # An older page does not know this setting.
                value['phone']['draco'] = previous['phone']['draco']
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
        audited_json_write_fn(storage, tenant, channels.FILENAME, value, action='business.channels.update',
                              expected_revision=expected)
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
        tenant = tenant_fn()
        storage = storage_fn()
        from service import agent_modules
        raw = agent_modules.document(storage, tenant)
        if raw is not None:
            try:
                config = agent_modules.validate(raw)
            except ValueError:
                return jsonify(error='invalid_module_configuration'), 409
            for channel, granted in value.items():
                config['modules'][channel]['granted'] = granted
            audited_json_write_fn(storage, tenant, agent_modules.FILENAME, config,
                                  action='business.channels.grant', expected_revision=revision(raw))
        else:
            audited_json_write_fn(storage, tenant, channels.GRANTS_FILE, value, action='business.channels.grant')
        return jsonify(ok=True, grants=value)

    @bp.get('/channel-routes')
    def api_channel_routes_get():
        """Platform administrators only: the numbers and addresses assigned to this business."""
        require_platform_operator()
        require_permission('integrations.read')
        from service import channel_routes
        tenant, storage = tenant_fn(), storage_fn()
        try:
            raw = storage.read_json(tenant, channel_routes.FILENAME)
        except FileNotFoundError:
            raw = None
        try:
            routes = channel_routes.validate_public(raw)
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
        tenant, storage = tenant_fn(), storage_fn()
        try:
            value = channel_routes.validate(data['routes'])
        except ValueError:
            return jsonify(error='invalid_channel_routes'), 400
        try:
            previous = channel_routes.stored_document(storage.read_json(tenant, channel_routes.FILENAME))
        except FileNotFoundError:
            previous = {}
        except ValueError:
            return jsonify(error='invalid_channel_routes'), 409
        if previous.get('_owner'):
            from service.owner_connections import KINDS
            if any(previous[KINDS[name]] != value[KINDS[name]] for name in previous['_owner']):
                return jsonify(error='disconnect_owner_route_first'), 409
            value['_owner'] = previous['_owner']
        taken = channel_routes.conflicts(tenant, value)
        if taken:
            return jsonify(error='route_assigned_elsewhere', recipients=taken), 409
        audited_json_write_fn(storage, tenant, channel_routes.FILENAME, value, action='business.channels.routes',
                              expected_revision=data['revision'])
        channel_routes.invalidate()
        return jsonify(ok=True, routes=channel_routes.validate_public(value), revision=revision(value))

    @bp.get('/business-operations')
    def api_business_operations_get():
        require_channel_owner_fn()
        from service.business_operations import listing
        if request.args.get('view') in ('phone_quality', 'phone_provider'):
            require_permission('integrations.read')
            from service import phone_quality
            load = phone_quality.report if request.args['view'] == 'phone_quality' else phone_quality.provider_sample
            response = jsonify(load(tenant_fn()))
            response.headers['Cache-Control'] = 'private, no-store'
            return response
        if request.args.get('view') == 'activity':
            from service import channel_activity
            day = request.args.get('day')
            try:
                start = datetime.strptime(day, '%Y-%m-%d').replace(tzinfo=timezone.utc).timestamp() if day else None
            except ValueError:
                abort(400)
            require_permission('integrations.read')
            from service.business_channels import readiness
            from service.whatsapp_configuration import setup_status
            tenant = tenant_fn()
            container = get_container()
            selected = request.args.get('channel', '')
            configured = {}
            if selected in ('phone', 'email'):
                configured[selected] = readiness(container, tenant)['channels'][selected]['configured']
            elif selected == 'whatsapp':
                providers = setup_status(container, tenant)['providers']
                configured[selected] = any(p.get('configured') for p in providers.values())
            response = jsonify(traces=channel_activity.listing(tenant, selected, start, request.args.get('status', '')),
                               configured=configured)
            response.headers['Cache-Control'] = 'no-store'
            return response
        review = request.args.get('review')
        if review not in (None, 'email', 'phone'):
            return jsonify(error='invalid_review_channel'), 400
        try:
            rows = listing(tenant_fn(), review=review)
        except (RuntimeError, sqlite3.OperationalError) as exc:
            logger.error('Channel storage unavailable (%s)', type(exc).__name__)
            return jsonify(error='channel_storage_unavailable'), 503
        response = jsonify(operations=rows)
        response.headers['Cache-Control'] = 'no-store'
        return response

    @bp.post('/business-operations/<operation_id>/decision')
    def api_business_operations_decision(operation_id):
        require_channel_owner_fn()
        require_permission('customers.read')
        require_permission('business_settings.write')
        from service import business_operations as operations, business_channels as channels, channel_worker
        if not re.fullmatch(r'[a-f0-9]{32}', operation_id):
            return jsonify(error='invalid_operation_id'), 400
        data = request.get_json(silent=True)
        if (not isinstance(data, dict) or set(data) - {'decision', 'version', 'reply'}
                or not isinstance(data.get('decision'), str) or data['decision'] not in {'approve', 'reject', 'complete'}
                or type(data.get('version')) is not int or data['version'] < 1
                or (data.get('reply') is not None and (not isinstance(data['reply'], str)
                    or len(data['reply']) > 6000 or '\x00' in data['reply']))):
            return jsonify(error='invalid_operation_decision'), 400
        tenant = tenant_fn()
        try:
            job = operations.get(tenant, operation_id)
            if job is None:
                abort(404)
            if job['conversation_id'] == 'platform-support':
                abort(403)
            if data.get('decision') == 'approve' and not channels.active(storage_fn(), tenant, job['channel']):
                return jsonify(error='channel_disabled'), 409
            # Audit the authorised instruction before mutating the queue. An audit
            # storage failure must not leave a reply approved for background sending.
            _call_audit_operation(tenant, operation_id, 'business.operation.decision', data['decision'])
            outcome = operations.decide(tenant, operation_id, data.get('version'), data.get('decision'), reply=data.get('reply'))
        except LookupError:
            abort(404)
        except ValueError as exc:
            return _validation_failure(exc, 'operation_changed', 409)
        channel_worker.wake()
        return jsonify(ok=True, operation=outcome)

    @bp.post('/business-operations/<operation_id>/action')
    def api_business_operations_action(operation_id):
        require_channel_owner_fn()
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
        tenant = tenant_fn()
        # Stable key and frozen payload protect against double clicks, timeouts and
        # forged customer-supplied action IDs. This endpoint never sends a reply.
        try:
            existing = operations.get(tenant, operation_id)
            if existing is None:
                abort(404)
            if existing['conversation_id'] == 'platform-support':
                abort(403)
            _call_audit_operation(tenant, operation_id, 'business.operation.action', 'approved')
            job = operations.begin_action(tenant, operation_id, data['version'], data['action'])
        except LookupError:
            abort(404)
        except ValueError as exc:
            return _validation_failure(exc, 'operation_changed', 409)
        try:
            outcome = submit_action(storage_fn(), tenant,
                {**data['action'], 'idempotency_key': 'operation-' + job['id']},
                'operation-' + job['id'], conversation_id=job['conversation_id'])
            label = 'Appointment confirmed' if outcome['status'] == 'confirmed' else 'Request recorded for the team'
            saved = operations.finish(tenant, job['id'], job['lease'], 'completed',
                reply=label + '. Reference: ' + outcome['reference'], provider_id=outcome['reference'])
            if not saved:
                return jsonify(error='action_outcome_needs_reconciliation'), 409
        except ActionError as exc:
            operations.finish(tenant, job['id'], job['lease'], 'needs_review', reply=job['reply'], error_code=exc.code)
            return jsonify(error=exc.code), exc.status
        except Exception:
            operations.finish(tenant, job['id'], job['lease'], 'uncertain', reply=job['reply'], error_code='action_outcome_unknown')
            return jsonify(error='action_outcome_unknown'), 503
        _call_audit_operation(tenant, operation_id, 'business.operation.action', outcome['status'])
        return jsonify(ok=True, outcome=outcome, operation=operations.get(tenant, job['id']))

    @bp.get('/live-ring')
    def api_live_ring_get():
        from service.security import has_permission, management_user
        from service import live_ring
        user = management_user()
        if not (has_permission(user, 'conversations.read') or has_permission(user, 'business_settings.read')):
            abort(403)
        response = jsonify(alerts=live_ring.active(tenant_fn()))
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @bp.post('/live-ring/<alert_id>/ack')
    def api_live_ring_ack(alert_id):
        from service.security import has_permission, management_user
        from service import live_ring
        user = management_user()
        if not (has_permission(user, 'conversations.read') or has_permission(user, 'business_settings.write')):
            abort(403)
        if not re.fullmatch(r'[a-f0-9]{32}', alert_id):
            return jsonify(error='invalid_alert_id'), 400
        data = request.get_json(silent=True)
        if (not isinstance(data, dict) or set(data) != {'status'}
                or data.get('status') not in {'answered', 'dismissed'}):
            return jsonify(error='invalid_ring_ack'), 400
        updated = live_ring.acknowledge(tenant_fn(), alert_id, data['status'])
        if updated is None:
            abort(404)
        response = jsonify(ok=True, alert=updated)
        response.headers['Cache-Control'] = 'private, no-store'
        return response
