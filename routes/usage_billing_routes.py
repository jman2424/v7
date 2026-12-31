"""Authenticated, tenant-scoped prepaid AI billing; Stripe owns payment status."""
from flask import Blueprint, abort, jsonify, request

from service.business_applications import ApplicationError
from routes import get_container
from routes.public_errors import validation_error
from service import subscriptions, usage_payments, usage_wallet
from service.security import management_user, authorized_tenant, is_platform_admin, require_permission

bp = Blueprint('usage_billing', __name__, url_prefix='/billing/usage-credit')


def _tenant(*, owner=False):
    user = management_user()
    require_permission('view_costs')
    if owner and not is_platform_admin(user) and 'business_owner' not in user.get('roles', []):
        abort(403, description='company_owner_required')
    tenant = authorized_tenant(request.args.get('tenant'))
    if not get_container().storage.tenant_exists(tenant):
        abort(404, description='unknown_tenant')
    return tenant, user


def _body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400, description='json_object_required')
    return data


def _page():
    value = request.args.get('page', '1')
    if not value.isascii() or not value.isdigit() or len(value)>7 or not 1<=int(value)<=1000000:
        abort(400, description='invalid_page')
    return int(value)


@bp.get('')
def credit_get():
    tenant, user = _tenant()
    page = _page()
    requests = usage_payments.checkout_requests(tenant)
    from service.ai_budget_store import settings as budget_settings
    recharge=bool(budget_settings(tenant)['recharge_enabled'])
    plan = subscriptions.configured_plan(tenant)
    included = 0 if subscriptions.complimentary_plan(tenant) or not plan else int(plan.get('included_ai_credit_pence') or 0)
    return jsonify(tenant=tenant, configured=usage_payments.payments_ready(), currency='GBP',
                   packs=usage_payments.packs(), vat_percent=subscriptions.vat_percent(),
                   wallet=usage_wallet.report(tenant, offset=(page-1)*20, limit=20), page=page,
                   policy={'mode':'prepaid', 'included_credit_pence':included, 'automatic_recharge':recharge},
                   internal=subscriptions.internal_business(tenant), checkout_requests=requests,
                   pending_checkouts=[row for row in requests if row['status'] in {'preparing','pending'}],
                   usage_reviews=usage_wallet.unconfirmed_usage(tenant) if is_platform_admin(user) else [])


@bp.post('/checkout')
def checkout_post():
    tenant, user = _tenant(owner=True)
    data = _body()
    try:
        result = usage_payments.checkout(tenant, user['email'], data.get('pack_id'), data.get('request_id'),
                                         get_container().settings.BASE_URL.rstrip('/'))
    except ApplicationError as exc:
        return jsonify(error=exc.code), exc.status
    except ValueError as exc:
        return validation_error(exc, 'usage_checkout_failed', public_messages=(
            'usage_live_payments_required', 'internal_business_has_no_customer_usage_charge',
            'business_awaiting_activation', 'invalid_usage_pack', 'invalid_usage_request_id',
            'trial_credit_ceiling',
            'stripe_setup_required', 'usage_request_mismatch', 'usage_checkout_requires_review',
            'stripe_response_invalid', 'usage_checkout_binding_mismatch', 'usage_checkout_mode_mismatch',
            'stripe_not_configured', 'stripe_request_failed', 'stripe_tax_rate_must_be_20_percent_exclusive',
        ))
    from routes.admin_api_routes import _audit
    _audit('billing.usage_checkout', tenant, after={'pack_id':result['pack_id'], 'reference':result['reference']})
    return jsonify(result)


@bp.get('/companies')
def companies_get():
    management_user(platform_only=True)
    require_permission('view_costs')
    from service.tenant_service import TenantService
    companies = TenantService(get_container().storage).list_tenants()
    search = request.args.get('search', '')[:100].casefold()
    page = _page()
    matches = [row for row in companies if search in (row['key']+' '+row['name']).casefold()]
    selected = matches[(page-1)*20:page*20]
    # A separate transaction for every exact company sets the private RLS scope.
    result = [{**row, 'wallet':usage_wallet.report(row['key'], limit=1),
               'internal':subscriptions.internal_business(row['key'])} for row in selected]
    return jsonify(companies=result, total=len(companies), matched=len(matches), page=page, has_next=len(matches)>page*20)


@bp.post('/adjust')
def adjustment_post():
    management_user(platform_only=True)
    tenant, user = _tenant(owner=True)
    data = _body()
    try:
        result = usage_wallet.adjust(tenant, data.get('amount_pence'), data.get('reason'), user['email'],
                                     request_id=usage_payments._request_id(data.get('request_id')))
    except ApplicationError as exc:
        return jsonify(error=exc.code), exc.status
    except ValueError as exc:
        return validation_error(exc, 'usage_adjustment_failed', public_messages=(
            'invalid_usage_request_id', 'invalid_credit_amount', 'adjustment_reason_required',
            'adjustment_request_mismatch', 'adjustment_exceeds_available_credit',
        ))
    if not result['duplicate']:
        from routes.admin_api_routes import _audit
        _audit('billing.usage_adjustment', tenant, after={'amount_pence':data['amount_pence'], 'reason':data['reason']})
    return jsonify(**result, wallet=usage_wallet.report(tenant))


@bp.post('/waive-unconfirmed')
def waive_unconfirmed_post():
    management_user(platform_only=True)
    tenant, user = _tenant(owner=True)
    data = _body()
    if data.get('platform_absorbs_provider_cost') is not True:
        return jsonify(error='usage_review_confirmation_required'), 400
    try:
        result = usage_wallet.waive_unconfirmed_usage(tenant,data.get('reference'),data.get('reason'),user['email'])
    except ApplicationError as exc:
        return jsonify(error=exc.code), exc.status
    except ValueError as exc:
        return validation_error(exc, 'usage_review_failed', public_messages=(
            'invalid_wallet_reference', 'unknown_usage_reservation', 'usage_review_reason_required',
            'usage_review_mismatch', 'usage_review_not_unconfirmed',
        ))
    if not result['duplicate']:
        from routes.admin_api_routes import _audit
        _audit('billing.usage_charge_waived',tenant,after={
            'reference':data['reference'],'reason':data['reason'],'provider_cost_status':'unknown',
            'client_charge_outcome':'waived_platform_absorbs_provider_cost'})
    return jsonify(**result,wallet=usage_wallet.report(tenant))
