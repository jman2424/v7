"""Stripe-backed subscription and invoice ledger, isolated by company."""
import json
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from urllib.parse import urlencode
from contextlib import contextmanager, closing
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from connectors.billing import BillingClient
from service import session_store, analytics_db, api_usage, plan_catalog
from service.plan_catalog import VAT_PERCENT, INTERVALS, vat_percent, get_plan, price_pence, public_plans

PRICES = {'platform': 40000, 'implementation': plan_catalog.SETUP_ASSISTANCE_PENCE, 'whatsapp': 20000}


# Store only a verifier; the private redemption code is never sent to the browser.
_PLATFORM_DISCOUNT_DIGEST = '5b88cf8922d8d9074123ded1c69cde02e49dc05106694f1bec8eb8b067c0603e'
_PLATFORM_CAMPAIGN = 'platform-recurring-half-v1'


def _discount_campaign(kind, code):
    if not isinstance(code, str) or len(code) > 100:
        raise ValueError('invalid_discount_code')
    if not code.strip():
        return ''
    digest = hashlib.sha256(code.strip().upper().encode()).hexdigest()
    from service import billing_promotions
    campaign = billing_promotions.CODE_DIGESTS.get(digest)
    if kind not in {'platform','implementation'}:
        raise ValueError('invalid_discount_code')
    if campaign:
        return campaign
    if hmac.compare_digest(digest, _PLATFORM_DISCOUNT_DIGEST):
        return _PLATFORM_CAMPAIGN
    raise ValueError('invalid_discount_code')


@contextmanager
def connection(tenant=None):
    if session_store._using_postgres():
        if tenant is None:
            raise ValueError('tenant_required')
        from psycopg.rows import dict_row
        with session_store.postgres_connection(tenant) as db:
            with db.cursor(row_factory=dict_row) as cursor:
                yield _PostgresBillingCursor(cursor)
        return
    with session_store.connection() as db:
        db.row_factory = sqlite3.Row
        db.execute('CREATE TABLE IF NOT EXISTS billing_discounts (tenant TEXT PRIMARY KEY, campaign TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS billing_contracts (tenant TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT UNIQUE NOT NULL, subscription TEXT, customer TEXT, status TEXT NOT NULL DEFAULT \'not_started\', next_due INTEGER, paused INTEGER NOT NULL DEFAULT 0, cancel_at_end INTEGER NOT NULL DEFAULT 0, checkout TEXT, checkout_url TEXT, checkout_expires INTEGER, implementation_paid INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(tenant,kind))')
        db.execute('CREATE TABLE IF NOT EXISTS billing_invoices (id TEXT PRIMARY KEY, tenant TEXT NOT NULL, kind TEXT NOT NULL, month TEXT NOT NULL, issued INTEGER NOT NULL, due INTEGER, total INTEGER NOT NULL, paid INTEGER NOT NULL, remaining INTEGER NOT NULL, status TEXT NOT NULL, lines TEXT NOT NULL, url TEXT)')
        db.execute('CREATE INDEX IF NOT EXISTS billing_invoice_tenant ON billing_invoices(tenant,issued)')
        db.execute('CREATE TABLE IF NOT EXISTS billing_api_charges (tenant TEXT NOT NULL, month TEXT NOT NULL, amount INTEGER NOT NULL, ref TEXT UNIQUE NOT NULL, checkout TEXT, checkout_url TEXT, checkout_expires INTEGER, PRIMARY KEY(tenant,month))')
        db.execute('CREATE TABLE IF NOT EXISTS billing_references (ref TEXT PRIMARY KEY, tenant TEXT NOT NULL, kind TEXT NOT NULL)')
        db.execute("CREATE TABLE IF NOT EXISTS billing_plan_state (tenant TEXT PRIMARY KEY, selected_plan TEXT NOT NULL, active_plan TEXT, setup_plan TEXT, whatsapp_paused INTEGER NOT NULL DEFAULT 0)")
        db.execute('CREATE TABLE IF NOT EXISTS billing_plan_choices (ref TEXT PRIMARY KEY, tenant TEXT NOT NULL, kind TEXT NOT NULL, plan_id TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS billing_interval_choices (ref TEXT PRIMARY KEY, tenant TEXT NOT NULL, billing_interval TEXT NOT NULL)')
        yield db


class _PostgresBillingCursor:
    """Adapt this module's fixed qmark queries to psycopg parameters."""

    def __init__(self, cursor):
        self.cursor = cursor

    def execute(self, statement, params=()):
        if statement.count('?') != len(params):
            raise RuntimeError('Invalid billing SQL parameters')
        return self.cursor.execute(statement.replace('?', '%s'), params)


def client():
    return BillingClient.from_env()


def configured():
    import os
    stripe = client()
    auto_tax = plan_catalog.stripe_automatic_tax_enabled()
    return bool(stripe.provider == 'stripe' and stripe.api_key and stripe.webhook_secret
                and (not _live_payments_required() or stripe.api_key.startswith(('sk_live_', 'rk_live_')))
                and (auto_tax or not vat_percent() or os.getenv('STRIPE_TAX_RATE_ID')))


def _live_payments_required():
    from flask import current_app, has_app_context
    if has_app_context():
        return current_app.container.settings.ENVIRONMENT == 'production' and not current_app.testing
    import os
    return os.getenv('ENVIRONMENT', 'development').strip().lower() == 'production'


def _verify_payment_environment(data):
    if _live_payments_required() and (not client().api_key.startswith(('sk_live_', 'rk_live_')) or data.get('livemode') is not True):
        raise ValueError('stripe_live_payments_required')


def internal_business(tenant):
    from flask import has_app_context, current_app
    if not has_app_context():
        return False
    settings = getattr(getattr(current_app, 'container', None), 'settings', None)
    if tenant != getattr(settings, 'PLATFORM_MARKETING_TENANT', ''):
        return False
    from service.tenant_access import activation
    return activation(tenant)['status'] == 'platform_internal'


def _complimentary(db, tenant):
    row = db.execute("SELECT kind FROM billing_contracts WHERE tenant=? AND kind='complimentary_scale' AND status='active'", (tenant,)).fetchone()
    return 'scale' if row else None


def complimentary_plan(tenant):
    with connection(tenant) as db:
        return _complimentary(db, tenant)


def grant_complimentary_scale(tenant, *, enabled=True):
    if enabled:
        from service.business_applications import require_eligible
        require_eligible(tenant)
    with connection(tenant) as db:
        if not enabled:
            db.execute("UPDATE billing_contracts SET status='revoked' WHERE tenant=? AND kind='complimentary_scale'", (tenant,))
            return None
        paid = db.execute("SELECT subscription FROM billing_contracts WHERE tenant=? AND kind='platform' AND subscription IS NOT NULL", (tenant,)).fetchone()
        if paid:
            raise ValueError('existing_stripe_subscription_requires_review')
        db.execute("INSERT INTO billing_contracts (tenant,kind,ref,status) VALUES (?, 'complimentary_scale', ?, 'active') ON CONFLICT(tenant,kind) DO UPDATE SET status='active'",
                   (tenant, 'grant:' + secrets.token_urlsafe(24)))
    return plan_state(tenant)


def plan_state(tenant):
    grant = complimentary_plan(tenant)
    if grant:
        return {'selected_plan':grant, 'active_plan':grant, 'setup_plan':grant,
                'whatsapp_paused':False, 'checkout_pending':False, 'checkout_expires':None}
    with connection(tenant) as db:
        row = db.execute('SELECT selected_plan,active_plan,setup_plan,whatsapp_paused FROM billing_plan_state WHERE tenant=?', (tenant,)).fetchone()
        if row:
            pending = db.execute("SELECT MAX(checkout_expires) expires FROM billing_contracts WHERE tenant=? AND kind IN ('platform','implementation') AND subscription IS NULL AND status!='paid' AND checkout_expires>?", (tenant,int(time.time()))).fetchone()
            return {**dict(row), 'checkout_pending':bool(pending['expires']), 'checkout_expires':pending['expires']}
    return None


def intervals_ready(db):
    """Yearly billing needs its binding table. Before that migration, all billing is monthly."""
    if not session_store._using_postgres():
        return True
    row = db.execute("SELECT to_regclass('v7_private.billing_interval_choices') IS NOT NULL AS ready").fetchone()
    return bool(row and row['ready'])


def bound_interval(db, tenant, ref):
    """The interval a checkout or plan change was created with; unbound means monthly."""
    if not intervals_ready(db):
        return 'month'
    row = db.execute('SELECT billing_interval FROM billing_interval_choices WHERE ref=? AND tenant=?', (ref, tenant)).fetchone()
    return row['billing_interval'] if row and row['billing_interval'] in INTERVALS else 'month'


def _interval_bound(db, tenant, ref):
    if not intervals_ready(db):
        return False
    return db.execute('SELECT 1 FROM billing_interval_choices WHERE ref=? AND tenant=?', (ref, tenant)).fetchone() is not None


def billing_interval(tenant):
    """How the current platform subscription is billed: 'month' or 'year'."""
    with connection(tenant) as db:
        row = db.execute("SELECT ref,subscription FROM billing_contracts WHERE tenant=? AND kind='platform'", (tenant,)).fetchone()
        if not row:
            return 'month'
        from service.billing_management import applied_interval
        return applied_interval(db, tenant, row['ref'], row['subscription'])


def configured_plan(tenant):
    if internal_business(tenant):
        return None
    with connection(tenant) as db:
        grant = _complimentary(db, tenant)
        state = None if grant else db.execute('SELECT selected_plan,active_plan FROM billing_plan_state WHERE tenant=?', (tenant,)).fetchone()
    if grant:
        return get_plan(grant)
    return get_plan(state['active_plan'] or state['selected_plan']) if state else None


def select_plan(tenant, plan_id):
    plan = get_plan(plan_id)
    if internal_business(tenant):
        raise ValueError('internal_business_has_no_customer_subscription')
    with connection(tenant) as db:
        if not session_store._using_postgres():
            db.execute('BEGIN IMMEDIATE')
        row = db.execute("SELECT subscription,status,implementation_paid FROM billing_contracts WHERE tenant=? AND kind='platform'", (tenant,)).fetchone()
        state = db.execute('SELECT * FROM billing_plan_state WHERE tenant=?' + (' FOR UPDATE' if session_store._using_postgres() else ''), (tenant,)).fetchone()
        if row and row['subscription'] and row['status'] not in {'canceled','incomplete_expired'}:
            if not state or state['active_plan'] != plan_id:
                raise ValueError('existing_subscription_requires_review')
            return dict(state)
        if row and row['implementation_paid'] and not state:
            raise ValueError('existing_setup_requires_review')
        # Different setup/monthly checkout generations must never be sold for
        # different plans. Lock selection until the pending sessions are retired.
        pending = db.execute("SELECT 1 FROM billing_contracts WHERE tenant=? AND kind IN ('platform','implementation') AND subscription IS NULL AND status!='paid' AND checkout_expires>? LIMIT 1", (tenant,int(time.time()))).fetchone()
        if pending and (not state or state['selected_plan'] != plan_id):
            raise ValueError('cancel_pending_checkout_before_changing_plan')
        plan_catalog.require_purchasable(plan)
        db.execute('INSERT INTO billing_plan_state (tenant,selected_plan) VALUES (?,?) ON CONFLICT(tenant) DO UPDATE SET selected_plan=excluded.selected_plan', (tenant,plan['id']))
    return plan_state(tenant)


def cancel_pending_checkouts(tenant):
    released = []
    with connection(tenant) as db:
        if not session_store._using_postgres():
            db.execute('BEGIN IMMEDIATE')
        suffix = ' FOR UPDATE' if session_store._using_postgres() else ''
        db.execute('SELECT tenant FROM billing_plan_state WHERE tenant=?'+suffix, (tenant,)).fetchone()
        rows = db.execute("SELECT ref,checkout,checkout_expires FROM billing_contracts WHERE tenant=? AND kind IN ('platform','implementation') AND subscription IS NULL AND status!='paid'"+suffix, (tenant,)).fetchall()
        for row in rows:
            if not row['checkout']:
                if row['checkout_expires'] and row['checkout_expires'] > time.time():
                    raise ValueError('checkout_creation_in_progress')
                continue
            if not re.fullmatch(r'cs_[A-Za-z0-9_]+', row['checkout']):
                raise ValueError('stripe_response_invalid')
            previous = client().stripe_request('GET','/v1/checkout/sessions/'+row['checkout'])
            if previous.get('status') == 'complete':
                raise ValueError('payment_processing_refresh_soon')
            if previous.get('status') == 'open':
                expired = client().stripe_request('POST','/v1/checkout/sessions/'+row['checkout']+'/expire', idempotency_key='v7-expire-'+row['ref'])
                if expired.get('status') != 'expired':
                    raise ValueError('stripe_response_invalid')
            elif previous.get('status') != 'expired':
                raise ValueError('stripe_response_invalid')
            db.execute('UPDATE billing_contracts SET ref=?,checkout=NULL,checkout_url=NULL,checkout_expires=NULL WHERE ref=? AND tenant=?', (secrets.token_urlsafe(24),row['ref'],tenant))
            released.append(row['ref'])
    from service import referrals
    for ref in released:
        referrals.release(tenant, ref)
    return {'ok':True}


def _safe_url(value, host):
    from urllib.parse import urlsplit
    try:
        parsed = urlsplit(value or '')
        return value if parsed.scheme == 'https' and parsed.hostname == host and not parsed.username else None
    except ValueError:
        # Invalid provider netlocs can appear in parser messages. Preserve the
        # existing rejected-URL result instead of passing those details onward.
        return None


def _existing_contract(tenant, kind):
    """Read a billing contract without creating one."""
    with connection(tenant) as db:
        row = db.execute('SELECT * FROM billing_contracts WHERE tenant=? AND kind=?', (tenant, kind)).fetchone()
    return dict(row) if row else None


def _contract(tenant, kind):
    with connection(tenant) as db:
        contract_insert = ('INSERT INTO billing_contracts (tenant,kind,ref) VALUES (?,?,?) ON CONFLICT DO NOTHING'
                           if session_store._using_postgres() else
                           'INSERT OR IGNORE INTO billing_contracts (tenant,kind,ref) VALUES (?,?,?)')
        reference_insert = ('INSERT INTO billing_references SELECT ref,tenant,kind FROM billing_contracts '
                            'WHERE tenant=? AND kind=? ON CONFLICT DO NOTHING'
                            if session_store._using_postgres() else
                            'INSERT OR IGNORE INTO billing_references SELECT ref,tenant,kind FROM billing_contracts '
                            'WHERE tenant=? AND kind=?')
        db.execute(contract_insert, (tenant,kind,secrets.token_urlsafe(24)))
        db.execute(reference_insert,(tenant,kind))
        return dict(db.execute('SELECT * FROM billing_contracts WHERE tenant=? AND kind=?', (tenant,kind)).fetchone())


def _tax():
    import os
    if plan_catalog.stripe_automatic_tax_enabled():
        if not configured():
            raise ValueError('stripe_setup_required')
        return ''
    if not vat_percent():
        if not configured():
            raise ValueError('stripe_setup_required')
        return ''
    rate = os.getenv('STRIPE_TAX_RATE_ID', '')
    if not configured() or not re.fullmatch(r'txr_[A-Za-z0-9]+', rate):
        raise ValueError('stripe_setup_required')
    actual = client().stripe_request('GET','/v1/tax_rates/'+rate)
    if actual.get('active') is not True or actual.get('inclusive') is not False or Decimal(str(actual.get('percentage', -1))) != VAT_PERCENT:
        raise ValueError('stripe_tax_rate_must_be_20_percent_exclusive')
    return rate


def _apply_checkout_tax(data, *, has_customer, tax_rate, line_count=1, recurring=False):
    """Apply Stripe Automatic Tax when enabled, else preserve legacy manual/no-VAT behavior."""
    if plan_catalog.stripe_automatic_tax_enabled():
        data['automatic_tax[enabled]'] = 'true'
        data['billing_address_collection'] = 'required'
        data['tax_id_collection[enabled]'] = 'true'
        if has_customer:
            data['customer_update[address]'] = 'auto'
            data['customer_update[name]'] = 'auto'
        for index in range(line_count):
            data[f'line_items[{index}][price_data][product_data][tax_code]'] = plan_catalog.STRIPE_SAAS_TAX_CODE
        return
    data['automatic_tax[enabled]'] = 'false'
    if tax_rate:
        if recurring:
            data['subscription_data[default_tax_rates][0]'] = tax_rate
        for index in range(line_count):
            data[f'line_items[{index}][tax_rates][0]'] = tax_rate


def saved_campaign(tenant):
    from service import billing_promotions
    campaign = billing_promotions.state(tenant).get('campaign')
    return campaign if campaign in {_PLATFORM_CAMPAIGN, *billing_promotions.CAMPAIGNS} else ''


def _discount_coupon(stripe, key):
    coupon = stripe.stripe_request('POST','/v1/coupons',
        {'percent_off':50,'duration':'forever','name':'Business subscription discount'},
        idempotency_key='v7-discount-'+key)
    if not isinstance(coupon.get('id'),str) or not re.fullmatch(r'[A-Za-z0-9_-]+',coupon['id']) or coupon.get('percent_off') != 50 or coupon.get('duration') != 'forever' or coupon.get('valid') is not True:
        raise ValueError('stripe_discount_invalid')
    return coupon['id']


def redeem_discount(tenant, code):
    campaign = _discount_campaign('platform', code)
    if not campaign:
        raise ValueError('invalid_discount_code')
    from service import billing_promotions
    if campaign in billing_promotions.CAMPAIGNS:
        billing_promotions.redeem(tenant, campaign)
        return {'ok': True, 'discount_percent': 0, **billing_promotions.preview(tenant)}
    if saved_campaign(tenant) in billing_promotions.CAMPAIGNS:
        raise ValueError('discount_does_not_stack')
    contract = _contract(tenant,'platform')
    if contract.get('subscription'):
        sync_subscription(contract['subscription'])
        contract = _contract(tenant,'platform')
        if contract['status'] not in {'canceled','incomplete_expired'}:
            stripe = client()
            coupon = _discount_coupon(stripe, contract['ref']+'-renewal')
            # Discount future invoices without creating a proration charge/refund.
            result = stripe.stripe_request('POST','/v1/subscriptions/'+contract['subscription'],
                {'discounts[0][coupon]':coupon,'proration_behavior':'none',
                 'metadata[discount_campaign]':campaign},
                idempotency_key='v7-discount-renewal-'+contract['ref'])
            if result.get('id') != contract['subscription'] or (result.get('metadata') or {}).get('discount_campaign') != campaign:
                raise ValueError('stripe_discount_invalid')
    with connection(tenant) as db:
        billing_promotions._lock(db, tenant)
        if billing_promotions.state(tenant, db).get('campaign') in billing_promotions.CAMPAIGNS:
            raise ValueError('discount_does_not_stack')
        db.execute('INSERT INTO billing_discounts VALUES (?,?) ON CONFLICT(tenant) DO UPDATE SET campaign=excluded.campaign',(tenant,campaign))
    return {'ok':True,'discount_percent':50}


def checkout(tenant, email, kind, base_url, month='', discount_code='', plan_id=None, interval='month'):
    from service import business_applications as applications
    applications.require_eligible(tenant)
    application = applications.get(tenant)
    if not isinstance(kind,str) or kind not in {'platform','implementation','whatsapp','api'} or not isinstance(month,str):
        raise ValueError('invalid_billing_item')
    if kind == 'implementation':
        from service.platform_promotions import public_flags
        if not public_flags()['assistance_enabled']:
            raise ValueError('setup_assistance_paused')
    if interval not in INTERVALS or (interval != 'month' and kind != 'platform'):
        raise ValueError('invalid_billing_interval')
    if interval != 'month':
        if not plan_catalog.interval_offered(interval):
            raise ValueError('yearly_billing_unavailable')
        with connection(tenant) as db:
            if not intervals_ready(db):
                raise ValueError('yearly_billing_unavailable')
    plan = None
    if kind in {'platform','implementation'}:
        state = plan_state(tenant)
        contract = _contract(tenant,'platform')
        # Existing financial contracts retain their agreed legacy prices.
        legacy = bool(not state and (contract['subscription'] or contract['implementation_paid'] or contract['status'] != 'not_started' or contract['checkout']))
        if application and not legacy and plan_id is None and not state:
            raise ValueError('invalid_subscription_plan')
        if plan_id is not None or state or not legacy:
            chosen = plan_id if plan_id is not None else state['selected_plan'] if state else 'starter'
            plan = get_plan(chosen)
            if kind == 'platform':
                plan_catalog.require_purchasable(plan)
            select_plan(tenant, chosen)
    elif plan_id is not None:
        raise ValueError('plan_not_applicable_to_billing_item')
    if interval != 'month' and not plan:
        raise ValueError('invalid_billing_interval')
    if kind == 'whatsapp' and configured_plan(tenant):
        raise ValueError('whatsapp_included_in_subscription')
    if kind == 'api' and configured_plan(tenant):
        raise ValueError('extra_usage_charges_disabled')
    entered_campaign = _discount_campaign(kind, discount_code)
    if entered_campaign:
        redeem_discount(tenant, discount_code)
    campaign = saved_campaign(tenant) if kind in {'platform','implementation'} else ''
    from service import billing_promotions
    campaign_terms = billing_promotions.terms(tenant, campaign, kind)
    if campaign in billing_promotions.CAMPAIGNS and not campaign_terms:
        campaign = ''
    if interval == 'year' and campaign in billing_promotions.CAMPAIGNS:
        # One-off offers are sized for a first month, never a whole year.
        raise ValueError('first_month_offer_monthly_only')
    if kind=='implementation' and campaign:
        from service import referrals
        # The joining business's free assistance is stronger than the campaign.
        # Keep the campaign on its subscription, without stacking coupons.
        if referrals.has_stronger_reward(tenant,kind,campaign_terms['percent'] if campaign_terms else 50):
            campaign = ''
    one_time = kind in {'implementation','api'}
    if kind=='implementation' and (_contract(tenant,'platform')['implementation_paid'] or _contract(tenant,kind)['status']=='paid'):
        raise ValueError('implementation_already_paid')
    if kind=='whatsapp' and _contract(tenant,'platform')['status']!='active':
        raise ValueError('active_platform_subscription_required')
    stripe = client()
    if kind == 'api':
        with connection(tenant) as db:
            row = db.execute('SELECT * FROM billing_api_charges WHERE tenant=? AND month=?', (tenant,month)).fetchone()
        if not row:
            raise ValueError('api_charge_not_approved')
        contract = dict(row)
    else:
        contract = _contract(tenant,kind)
        if contract['subscription']:
            sync_subscription(contract['subscription'])
            contract = _contract(tenant,kind)
            if contract['status'] not in {'canceled','incomplete_expired'}:
                raise ValueError('subscription_already_exists')
            with connection(tenant) as db:
                db.execute('UPDATE billing_contracts SET ref=?,subscription=NULL,checkout=NULL,checkout_url=NULL,checkout_expires=NULL WHERE ref=?', (secrets.token_urlsafe(24),contract['ref']))
            contract = _contract(tenant,kind)
    reserved_ref = None
    if plan:
        _contract(tenant,kind)
        with connection(tenant) as db:
            if not session_store._using_postgres():
                db.execute('BEGIN IMMEDIATE')
            state = db.execute('SELECT selected_plan FROM billing_plan_state WHERE tenant=?'+(' FOR UPDATE' if session_store._using_postgres() else ''), (tenant,)).fetchone()
            if not state or state['selected_plan'] != plan['id']:
                raise ValueError('checkout_plan_changed_refresh')
            current = db.execute('SELECT ref,checkout,subscription FROM billing_contracts WHERE tenant=? AND kind=?', (tenant,kind)).fetchone()
            if not current['checkout'] and not current['subscription']:
                reserved_ref = current['ref']
                db.execute('UPDATE billing_contracts SET checkout_expires=? WHERE ref=? AND checkout_expires IS NULL', (int(time.time())+3600,reserved_ref))
    try:
        tax = _tax()
    except Exception:
        if reserved_ref:
            with connection(tenant) as db:
                if not session_store._using_postgres():
                    db.execute('BEGIN IMMEDIATE')
                db.execute('SELECT tenant FROM billing_plan_state WHERE tenant=?'+(' FOR UPDATE' if session_store._using_postgres() else ''), (tenant,)).fetchone()
                # Another request may already be creating this same generation.
                # Its immutable choice keeps the reservation until Stripe expires it.
                bound = db.execute('SELECT 1 FROM billing_plan_choices WHERE ref=? AND tenant=?', (reserved_ref,tenant)).fetchone()
                if not bound:
                    db.execute('UPDATE billing_contracts SET checkout_expires=NULL WHERE ref=? AND checkout IS NULL', (reserved_ref,))
        raise
    if contract.get('checkout'):
        previous = stripe.stripe_request('GET','/v1/checkout/sessions/'+contract['checkout'])
        if previous.get('status') == 'open':
            previous_metadata = previous.get('metadata') or {}
            expected_version = plan_catalog.CHECKOUT_BILLING_VERSION if plan else 'separate_implementation'
            outdated_assistance = kind == 'implementation' and previous_metadata.get('setup_offer') != 'optional_v1'
            if outdated_assistance or (kind=='platform' and previous_metadata.get('billing_version')!=expected_version) or (kind in {'platform','implementation'} and (previous_metadata.get('discount_campaign','') != campaign or previous_metadata.get('plan_id','') != (plan['id'] if plan else '') or (kind=='platform' and previous_metadata.get('billing_interval','month') != interval))):
                # Retire old combined checkouts before replacing them with the monthly plan.
                expired = stripe.stripe_request('POST','/v1/checkout/sessions/'+contract['checkout']+'/expire')
                if expired.get('status') != 'expired':
                    raise ValueError('stripe_response_invalid')
            else:
                applications.recover_payment_binding(tenant, contract['ref'], kind, contract['checkout'])
                return {'url':_safe_url(previous.get('url'),'checkout.stripe.com')}
        if previous.get('status') == 'complete':
            raise ValueError('payment_processing_refresh_soon')
        if previous.get('status') not in {'open','expired'}:
            raise ValueError('stripe_response_invalid')
        from service import referrals
        referrals.release(tenant, contract['ref'])
        # Serialize the new generation; simultaneous requests use one Stripe idempotency key.
        with connection(tenant) as db:
            table = 'billing_api_charges' if kind == 'api' else 'billing_contracts'
            db.execute(f'UPDATE {table} SET ref=?,checkout=NULL,checkout_url=NULL,checkout_expires=NULL WHERE ref=?', (secrets.token_urlsafe(24),contract['ref']))
            row = db.execute(f'SELECT * FROM {table} WHERE tenant=? AND '+('month=?' if kind=='api' else 'kind=?'),(tenant,month if kind=='api' else kind)).fetchone()
            contract = dict(row)
    # Bind each checkout generation to the server-owned plan; provider metadata
    # cannot grant a different tier, and old callbacks cannot change a new plan.
    with connection(tenant) as db:
        choice = db.execute('SELECT plan_id FROM billing_plan_choices WHERE ref=? AND tenant=?', (contract['ref'],tenant)).fetchone()
        if (choice and (not plan or choice['plan_id'] != plan['id'])) or (kind == 'platform' and (choice or _interval_bound(db, tenant, contract['ref'])) and bound_interval(db, tenant, contract['ref']) != interval):
            fresh = secrets.token_urlsafe(24)
            db.execute('UPDATE billing_contracts SET ref=?,checkout=NULL,checkout_url=NULL,checkout_expires=NULL WHERE ref=? AND tenant=?', (fresh,contract['ref'],tenant))
            contract = dict(db.execute('SELECT * FROM billing_contracts WHERE tenant=? AND kind=?', (tenant,kind)).fetchone())
    with connection(tenant) as db:
        if plan:
            if not session_store._using_postgres():
                db.execute('BEGIN IMMEDIATE')
            state = db.execute('SELECT selected_plan FROM billing_plan_state WHERE tenant=?'+(' FOR UPDATE' if session_store._using_postgres() else ''), (tenant,)).fetchone()
            if not state or state['selected_plan'] != plan['id']:
                raise ValueError('checkout_plan_changed_refresh')
        table = 'billing_api_charges' if kind=='api' else 'billing_contracts'
        db.execute(f'UPDATE {table} SET checkout_expires=? WHERE ref=? AND checkout_expires IS NULL',(int(time.time())+3600,contract['ref']))
        contract['checkout_expires'] = db.execute(f'SELECT checkout_expires FROM {table} WHERE ref=?',(contract['ref'],)).fetchone()['checkout_expires']
        reference_insert = ('INSERT INTO billing_references VALUES (?,?,?) ON CONFLICT DO NOTHING'
                            if session_store._using_postgres() else
                            'INSERT OR IGNORE INTO billing_references VALUES (?,?,?)')
        db.execute(reference_insert,(contract['ref'],tenant,kind))
        if plan:
            db.execute('INSERT INTO billing_plan_choices (ref,tenant,kind,plan_id) VALUES (?,?,?,?) ON CONFLICT DO NOTHING', (contract['ref'],tenant,kind,plan['id']))
            bound = db.execute('SELECT plan_id FROM billing_plan_choices WHERE ref=? AND tenant=?', (contract['ref'],tenant)).fetchone()
            if not bound or bound['plan_id'] != plan['id']:
                raise ValueError('checkout_plan_changed_refresh')
            if kind == 'platform' and interval != 'month':
                db.execute('INSERT INTO billing_interval_choices (ref,tenant,billing_interval) VALUES (?,?,?) ON CONFLICT DO NOTHING',
                           (contract['ref'],tenant,interval))
            if kind == 'platform' and bound_interval(db, tenant, contract['ref']) != interval:
                raise ValueError('checkout_plan_changed_refresh')
    ref = contract['ref']
    return_url = base_url+'/console/subscription?'+urlencode({'tenant':tenant})
    purpose = 'subscription' if kind == 'platform' else ('setup_assistance' if kind == 'implementation' else kind)
    data = {'mode':'payment' if one_time else 'subscription','success_url':return_url+'&payment=processing','cancel_url':return_url,
            'managed_payments[enabled]':'false',
            'client_reference_id':tenant,'metadata[tenant]':tenant,'metadata[kind]':kind,'metadata[billing_ref]':ref,
            'metadata[purpose]':purpose,
            'metadata[billing_version]': plan_catalog.CHECKOUT_BILLING_VERSION if plan else 'separate_implementation',
            }
    if plan:
        data['metadata[plan_id]'] = plan['id']
    if kind == 'implementation':
        data['metadata[setup_offer]'] = 'optional_v1'
    if kind == 'platform' and plan:
        data['metadata[billing_interval]'] = interval
    customer = contract.get('customer') or (_contract(tenant,'platform').get('customer') if kind!='platform' else None)
    if not customer and kind=='platform':
        customer = _contract(tenant,'implementation').get('customer')
    if customer:
        data['customer'] = customer
    elif one_time:
        data['customer_creation'] = 'always'
    # Stripe collects billing contact details; they do not depend on which admin opened checkout.
    meta_prefix = 'invoice_creation[invoice_data][metadata]' if one_time else 'subscription_data[metadata]'
    for key, value in {'tenant':tenant,'kind':kind,'billing_ref':ref,'month':month,'purpose':purpose}.items():
        data[f'{meta_prefix}[{key}]'] = value
    if plan:
        data[f'{meta_prefix}[plan_id]'] = plan['id']
    if kind == 'platform' and plan:
        data[f'{meta_prefix}[billing_interval]'] = interval
    if one_time:
        data['invoice_creation[enabled]'] = 'true'
    amount = contract['amount'] if kind=='api' else (price_pence(plan, interval) if kind=='platform' else plan['setup_pence']) if plan else PRICES[kind]
    items = [(kind, amount, not one_time)]
    for index, (item,amount,recurring) in enumerate(items):
        prefix = f'line_items[{index}]'
        name = {'platform':'V7 monthly subscription','implementation':'V7 assistance (one time, optional)','whatsapp':'V7 WhatsApp monthly add-on','api':'V7 API usage '+month}[item]
        if plan:
            name = 'V7 '+plan['name']+(' setup assistance (one time, optional)' if one_time else ' yearly subscription' if interval=='year' else ' monthly subscription')
        data.update({prefix+'[quantity]':1,prefix+'[price_data][currency]':'gbp',prefix+'[price_data][unit_amount]':amount,
                     prefix+'[price_data][tax_behavior]':'exclusive',prefix+'[price_data][product_data][name]':name})
        if recurring:
            data[prefix+'[price_data][recurring][interval]'] = interval
    if kind == 'platform' and plan:
        from service.included_credit import schema_ready, trial_eligible
        if not schema_ready(tenant=tenant):
            raise ValueError('trial_billing_unavailable')
        if trial_eligible(tenant):
            data['payment_method_collection'] = 'always'
            data['subscription_data[trial_period_days]'] = str(plan_catalog.TRIAL_DAYS)
            data['metadata[trial]'] = '1'
            data['subscription_data[metadata][trial]'] = '1'
    _apply_checkout_tax(data, has_customer=bool(customer), tax_rate=tax, line_count=len(items), recurring=not one_time)
    if campaign:
        data['discounts[0][coupon]'] = (billing_promotions.coupon(stripe, tenant, campaign, kind, ref)
                                      if campaign in billing_promotions.CAMPAIGNS else _discount_coupon(stripe, ref))
        data['metadata[discount_campaign]'] = campaign
        data[f'{meta_prefix}[discount_campaign]'] = campaign
    elif kind in {'platform','implementation'}:
        from service import referrals
        # Referral rewards are one-off percentages sized for a month.
        reward = None if interval == 'year' else referrals.reserve(tenant,kind,ref)
        if reward:
            data['discounts[0][coupon]'] = referrals.coupon(stripe,tenant,reward)
            data['metadata[referral_reward]'] = reward['id']
    applications.reserve_payment(tenant, ref, kind)
    result = stripe.stripe_request('POST','/v1/checkout/sessions',data,idempotency_key='v7-checkout-'+ref)
    url = _safe_url(result.get('url'),'checkout.stripe.com')
    if not url or not re.fullmatch(r'cs_[A-Za-z0-9_]+', result.get('id','')):
        raise ValueError('stripe_response_invalid')
    with connection(tenant) as db:
        table = 'billing_api_charges' if kind=='api' else 'billing_contracts'
        db.execute(f'UPDATE {table} SET checkout=?,checkout_url=?,checkout_expires=? WHERE ref=?', (result['id'],url,result.get('expires_at'),ref))
    applications.bind_payment(tenant, ref, result['id'])
    return {'url':url}


def _confirmed_plan(db, metadata, identity):
    if identity['kind'] == 'ai_monthly':
        choice = db.execute("SELECT plan_id FROM billing_plan_choices WHERE ref=? AND tenant=? AND kind='ai_monthly'",
                            (metadata.get('billing_ref', ''), identity['tenant'])).fetchone()
        pack_id = metadata.get('ai_pack_id', '')
        if not choice or choice['plan_id'] not in plan_catalog.MONTHLY_AI_PACKS or pack_id != choice['plan_id']:
            raise ValueError('unknown_billing_plan')
        return None
    choice = db.execute('SELECT plan_id FROM billing_plan_choices WHERE ref=? AND tenant=? AND kind=?', (metadata.get('billing_ref',''),identity['tenant'],identity['kind'])).fetchone()
    if choice:
        if metadata.get('plan_id') != choice['plan_id']:
            raise ValueError('unknown_billing_plan')
        return get_plan(choice['plan_id'])
    if metadata.get('plan_id'):
        raise ValueError('unknown_billing_plan')
    return None


def _fulfill_monthly_ai_invoice(identity, invoice):
    """Idempotently credit usage_wallet after a verified paid monthly AI credit invoice."""
    tenant = identity['tenant']
    invoice_id = invoice['id']
    with connection(tenant) as db:
        choice = db.execute("SELECT plan_id FROM billing_plan_choices WHERE ref=? AND tenant=? AND kind='ai_monthly'",
                            (identity['billing_ref'], tenant)).fetchone()
    if not choice or choice['plan_id'] not in plan_catalog.MONTHLY_AI_PACKS:
        raise ValueError('unknown_monthly_ai_pack')
    pack_id = choice['plan_id']
    # The invoice snapshot retains the purchased pack after a later plan change.
    snapshot = ((invoice.get('parent') or {}).get('subscription_details') or {}).get('metadata') or {}
    if snapshot:
        if (snapshot.get('tenant') != tenant or snapshot.get('billing_ref') != identity['billing_ref']
                or snapshot.get('kind') != 'ai_monthly' or snapshot.get('ai_pack_id') not in plan_catalog.MONTHLY_AI_PACKS):
            raise ValueError('unknown_monthly_ai_pack')
        pack_id = snapshot['ai_pack_id']
    credit_pence = plan_catalog.MONTHLY_AI_PACKS[pack_id]
    raw_lines = (invoice.get('lines') or {}).get('data') or []
    if isinstance(invoice.get('subtotal_excluding_tax'), int):
        net_pence = int(invoice['subtotal_excluding_tax'])
    elif isinstance(invoice.get('subtotal'), int):
        net_pence = int(invoice['subtotal'])
    else:
        net_pence = sum(int(line.get('amount', 0)) for line in raw_lines)
    paid_pence = int(invoice.get('amount_paid', 0))
    # Schedules started before all-in pricing keep renewing at the credit's face value.
    allowed = {credit_pence} | {plan_catalog.ai_credit_price(credit_pence, percentage)['subtotal_pence']
                                for percentage in (0, plan_catalog.VAT_PERCENT)}
    if net_pence not in allowed or paid_pence < net_pence:
        raise ValueError('monthly_ai_invoice_amount_mismatch')
    from service import usage_wallet
    receipt = _safe_url(invoice.get('hosted_invoice_url'), 'invoice.stripe.com') or ''
    from service.usage_payments import monthly_payment_state
    refunded, disputed, states = monthly_payment_state(invoice)
    payment_ref = 'ai-monthly:' + invoice_id
    usage_wallet.apply_payment(
        tenant,
        payment_ref,
        payment_ref,
        credit_pence,
        paid_pence,
        invoice_id=invoice_id,
        receipt_url=receipt,
        refunded_pence=refunded, disputed=disputed, dispute_states=states,
        metadata={'kind': 'ai_monthly', 'pack_id': pack_id, 'billing_ref': identity['billing_ref']},
    )


def monthly_ai_schedule(tenant):
    """Current monthly scheduled AI credit subscription state for a business."""
    percentage = vat_percent()
    packs = [
        {'id': pack_id, **plan_catalog.ai_credit_price(pence, percentage)}
        for pack_id, pence in plan_catalog.MONTHLY_AI_PACKS.items()
    ]
    with connection(tenant) as db:
        row = db.execute("SELECT * FROM billing_contracts WHERE tenant=? AND kind='ai_monthly'", (tenant,)).fetchone()
        choice = None
        if row:
            choice = db.execute("SELECT plan_id FROM billing_plan_choices WHERE ref=? AND tenant=? AND kind='ai_monthly'",
                                (row['ref'], tenant)).fetchone()
    pack_id = choice['plan_id'] if choice and choice['plan_id'] in plan_catalog.MONTHLY_AI_PACKS else ''
    status = row['status'] if row else 'not_started'
    active = bool(row and row['subscription'] and status in {'active', 'trialing'})
    return {
        'enabled': active,
        'status': status,
        'pack_id': pack_id,
        'credit_pence': plan_catalog.MONTHLY_AI_PACKS.get(pack_id, 0),
        'next_due': row['next_due'] if row else None,
        'cancel_at_end': bool(row['cancel_at_end']) if row else False,
        'checkout_pending': bool(row and not row['subscription'] and row['checkout'] and (row['checkout_expires'] or 0) > time.time()),
        'automatic_tax': plan_catalog.stripe_automatic_tax_enabled(),
        'packs': packs,
    }


def checkout_monthly_ai(tenant, email, pack_id, base_url):
    """Start or update a monthly scheduled AI credit Stripe subscription (£10, £25 or £50/month)."""
    from service import business_applications as applications
    applications.require_eligible(tenant)
    if internal_business(tenant):
        raise ValueError('internal_business_has_no_customer_subscription')
    from service.included_credit import purchases_blocked
    if purchases_blocked(tenant):
        raise ValueError('trial_credit_ceiling')
    if not isinstance(pack_id, str) or pack_id not in plan_catalog.MONTHLY_AI_PACKS:
        raise ValueError('invalid_usage_pack')
    tax = _tax()
    credit_pence = plan_catalog.MONTHLY_AI_PACKS[pack_id]
    price_pence = plan_catalog.ai_credit_price(credit_pence)['subtotal_pence']
    stripe = client()
    contract = _contract(tenant, 'ai_monthly')
    if contract['subscription']:
        sync_subscription(contract['subscription'])
        contract = _contract(tenant, 'ai_monthly')
        if contract['status'] in {'active', 'trialing'}:
            with connection(tenant) as db:
                bound = db.execute("SELECT plan_id FROM billing_plan_choices WHERE ref=? AND tenant=? AND kind='ai_monthly'",
                                   (contract['ref'], tenant)).fetchone()
            current_pack = bound['plan_id'] if bound else ''
            if current_pack == pack_id:
                if contract['cancel_at_end']:
                    stripe.stripe_request(
                        'POST',
                        '/v1/subscriptions/' + contract['subscription'],
                        {'cancel_at_period_end': 'false'},
                        idempotency_key='v7-ai-monthly-reactivate-' + contract['ref'] + '-' + str(int(time.time()) // 30),
                    )
                    sync_subscription(contract['subscription'])
                return {'ok': True, 'reactivated': True, 'schedule': monthly_ai_schedule(tenant)}
            sub = stripe.stripe_request('GET', '/v1/subscriptions/' + contract['subscription'])
            _verify_payment_environment(sub)
            items = (sub.get('items') or {}).get('data') or []
            if len(items) != 1 or not isinstance(items[0].get('id'), str):
                raise ValueError('stripe_response_invalid')
            item_id = items[0]['id']
            product_id = ((items[0].get('price') or {}).get('product') or '')
            if not isinstance(product_id, str) or not product_id.startswith('prod_'):
                raise ValueError('stripe_response_invalid')
            update_payload = {
                'items[0][id]': item_id,
                'items[0][price_data][currency]': 'gbp',
                'items[0][price_data][unit_amount]': price_pence,
                'items[0][price_data][tax_behavior]': 'exclusive',
                'items[0][price_data][product]': product_id,
                'items[0][price_data][recurring][interval]': 'month',
                'proration_behavior': 'none',
                'cancel_at_period_end': 'false',
                'metadata[ai_pack_id]': pack_id,
            }
            stripe.stripe_request(
                'POST',
                '/v1/subscriptions/' + contract['subscription'],
                update_payload,
                idempotency_key='v7-ai-monthly-update-' + contract['ref'] + '-' + pack_id + '-' + str(int(time.time()) // 30),
            )
            with connection(tenant) as db:
                db.execute("UPDATE billing_plan_choices SET plan_id=? WHERE ref=? AND tenant=? AND kind='ai_monthly'",
                           (pack_id, contract['ref'], tenant))
            sync_subscription(contract['subscription'])
            return {'ok': True, 'updated': True, 'schedule': monthly_ai_schedule(tenant)}
        if contract['status'] not in {'canceled', 'incomplete_expired'}:
            raise ValueError('subscription_already_exists')
        with connection(tenant) as db:
            db.execute("UPDATE billing_contracts SET ref=?,subscription=NULL,checkout=NULL,checkout_url=NULL,checkout_expires=NULL,status='not_started',next_due=NULL,cancel_at_end=0 WHERE ref=? AND kind='ai_monthly'",
                       (secrets.token_urlsafe(24), contract['ref']))
        contract = _contract(tenant, 'ai_monthly')

    if contract.get('checkout'):
        previous = stripe.stripe_request('GET', '/v1/checkout/sessions/' + contract['checkout'])
        if previous.get('status') == 'open':
            prev_meta = previous.get('metadata') or {}
            if prev_meta.get('ai_pack_id') == pack_id:
                applications.recover_payment_binding(tenant, contract['ref'], 'ai_monthly', contract['checkout'])
                return {'url': _safe_url(previous.get('url'), 'checkout.stripe.com')}
            expired = stripe.stripe_request('POST', '/v1/checkout/sessions/' + contract['checkout'] + '/expire')
            if expired.get('status') != 'expired':
                raise ValueError('stripe_response_invalid')
        elif previous.get('status') == 'complete':
            raise ValueError('payment_processing_refresh_soon')
        elif previous.get('status') != 'expired':
            raise ValueError('stripe_response_invalid')
        with connection(tenant) as db:
            db.execute("UPDATE billing_contracts SET ref=?,checkout=NULL,checkout_url=NULL,checkout_expires=NULL WHERE ref=?",
                       (secrets.token_urlsafe(24), contract['ref']))
        contract = _contract(tenant, 'ai_monthly')

    with connection(tenant) as db:
        # Serialize pack selection. Stripe may already have created a session
        # even when its response has not yet reached (or been saved by) V7.
        postgres = session_store._using_postgres()
        if not postgres:
            db.execute('BEGIN IMMEDIATE')
        current = db.execute(
            "SELECT * FROM billing_contracts WHERE tenant=? AND kind='ai_monthly'"
            + (" FOR UPDATE" if postgres else ""), (tenant,),
        ).fetchone()
        if not current or current['ref'] != contract['ref'] or current['subscription'] or current['checkout']:
            raise ValueError('payment_processing_refresh_soon')
        contract = dict(current)
        choice = db.execute("SELECT plan_id FROM billing_plan_choices WHERE ref=? AND tenant=? AND kind='ai_monthly'",
                            (contract['ref'], tenant)).fetchone()
        if choice and choice['plan_id'] != pack_id:
            if (contract['checkout_expires'] or 0) > time.time():
                raise ValueError('payment_processing_refresh_soon')
            fresh = secrets.token_urlsafe(24)
            db.execute("UPDATE billing_contracts SET ref=?,checkout=NULL,checkout_url=NULL,checkout_expires=NULL WHERE ref=? AND tenant=?",
                       (fresh, contract['ref'], tenant))
            contract = dict(db.execute("SELECT * FROM billing_contracts WHERE tenant=? AND kind='ai_monthly'", (tenant,)).fetchone())
        db.execute("UPDATE billing_contracts SET checkout_expires=? WHERE ref=? AND checkout_expires IS NULL",
                   (int(time.time()) + 86400, contract['ref']))
        reference_insert = ('INSERT INTO billing_references VALUES (?,?,?) ON CONFLICT DO NOTHING'
                            if session_store._using_postgres() else
                            'INSERT OR IGNORE INTO billing_references VALUES (?,?,?)')
        db.execute(reference_insert, (contract['ref'], tenant, 'ai_monthly'))
        db.execute("INSERT INTO billing_plan_choices (ref,tenant,kind,plan_id) VALUES (?,?,?,?) ON CONFLICT DO NOTHING",
                   (contract['ref'], tenant, 'ai_monthly', pack_id))

    ref = contract['ref']
    return_url = base_url.rstrip('/') + '/console/budget?' + urlencode({'tenant': tenant})
    label_gbp = credit_pence // 100
    data = {
        'mode': 'subscription',
        'success_url': return_url + '&schedule=processing',
        'cancel_url': return_url,
        'managed_payments[enabled]': 'false',
        'client_reference_id': tenant,
        'metadata[tenant]': tenant,
        'metadata[kind]': 'ai_monthly',
        'metadata[billing_ref]': ref,
        'metadata[ai_pack_id]': pack_id,
        'metadata[purpose]': 'ai_credit',
        'subscription_data[metadata][tenant]': tenant,
        'subscription_data[metadata][kind]': 'ai_monthly',
        'subscription_data[metadata][billing_ref]': ref,
        'subscription_data[metadata][ai_pack_id]': pack_id,
        'subscription_data[metadata][purpose]': 'ai_credit',
        'line_items[0][quantity]': 1,
        'line_items[0][price_data][currency]': 'gbp',
        'line_items[0][price_data][unit_amount]': price_pence,
        'line_items[0][price_data][tax_behavior]': 'exclusive',
        'line_items[0][price_data][recurring][interval]': 'month',
        'line_items[0][price_data][product_data][name]': f'V7 monthly scheduled AI processing credit (£{label_gbp}/month)',
        'line_items[0][price_data][product_data][description]': f'Adds £{label_gbp} to your V7 AI balance each month.',
    }
    customer = (contract.get('customer')
                or _contract(tenant, 'platform').get('customer')
                or _contract(tenant, 'implementation').get('customer'))
    if customer:
        data['customer'] = customer
    _apply_checkout_tax(data, has_customer=bool(customer), tax_rate=tax, line_count=1, recurring=True)
    applications.reserve_payment(tenant, ref, 'ai_monthly')
    result = stripe.stripe_request('POST', '/v1/checkout/sessions', data, idempotency_key='v7-ai-monthly-' + ref)
    url = _safe_url(result.get('url'), 'checkout.stripe.com')
    if not url or not re.fullmatch(r'cs_[A-Za-z0-9_]+', result.get('id', '')):
        raise ValueError('stripe_response_invalid')
    with connection(tenant) as db:
        db.execute("UPDATE billing_contracts SET checkout=?,checkout_url=?,checkout_expires=? WHERE ref=?",
                   (result['id'], url, result.get('expires_at'), ref))
    applications.bind_payment(tenant, ref, result['id'])
    return {'url': url}


def manage_monthly_ai(tenant, *, cancel_at_end):
    """Pause (cancel at period end) or resume the monthly scheduled AI credit subscription."""
    if not cancel_at_end:
        from service.business_applications import require_eligible
        require_eligible(tenant)
    if not configured():
        raise ValueError('stripe_setup_required')
    contract = _contract(tenant, 'ai_monthly')
    if not contract.get('subscription') or contract['status'] not in {'active', 'trialing', 'past_due'}:
        raise ValueError('monthly_ai_schedule_not_active')
    client().stripe_request(
        'POST',
        '/v1/subscriptions/' + contract['subscription'],
        {'cancel_at_period_end': 'true' if cancel_at_end else 'false'},
        idempotency_key='v7-ai-monthly-cancel-' + contract['ref'] + '-' + str(cancel_at_end) + '-' + str(int(time.time()) // 30),
    )
    sync_subscription(contract['subscription'])
    return {'ok': True, 'schedule': monthly_ai_schedule(tenant)}


def sync_subscription(subscription_id):
    from service import business_applications as applications
    if not re.fullmatch(r'sub_[A-Za-z0-9]+',subscription_id):
        raise ValueError('invalid_subscription')
    data = client().stripe_request('GET','/v1/subscriptions/'+subscription_id)
    _verify_payment_environment(data)
    metadata = data.get('metadata') or {}
    tenant = metadata.get('tenant')
    if not isinstance(tenant, str) or not session_store._TENANT_KEY.fullmatch(tenant):
        raise ValueError('unknown_billing_reference')
    current_subscription = False
    with connection(tenant) as db:
        from service.billing_management import locked_subscription
        data = locked_subscription(db, tenant, subscription_id, data)
        metadata = data.get('metadata') or {}
        row = db.execute('SELECT tenant,kind FROM billing_references WHERE ref=?', (metadata.get('billing_ref',''),)).fetchone()
        if not row or row['tenant'] != metadata.get('tenant') or row['kind'] != metadata.get('kind'):
            raise ValueError('unknown_billing_reference')
        applications.verify_payment(tenant, metadata['billing_ref'], row['kind'],
                                    db=db.cursor.connection if session_store._using_postgres() else db)
        plan = _confirmed_plan(db, metadata, row)
        if plan and row['kind'] == 'platform':
            from service.billing_management import confirmed_plan
            plan = confirmed_plan(db, tenant, metadata['billing_ref'], subscription_id, data, plan)
        periods = [item.get('current_period_end') for item in data.get('items',{}).get('data',[]) if item.get('current_period_end')]
        db.execute('UPDATE billing_contracts SET subscription=?,customer=?,status=?,next_due=?,cancel_at_end=? WHERE ref=?',
                   (subscription_id,data.get('customer'),data.get('status','unknown'),min(periods) if periods else None,int(bool(data.get('cancel_at_period_end'))),metadata['billing_ref']))
        if row['kind'] == 'platform':
            current = db.execute("SELECT ref FROM billing_contracts WHERE tenant=? AND kind='platform'", (tenant,)).fetchone()
            if current and current['ref'] == metadata['billing_ref']:
                status = str(data.get('status', 'unknown'))
                # Trialing subscriptions activate the chosen plan before the first charge.
                if plan and status in {'active', 'trialing'}:
                    db.execute('UPDATE billing_plan_state SET active_plan=?,selected_plan=? WHERE tenant=?', (plan['id'],plan['id'],tenant))
                from service import payment_recovery
                payment_recovery.observe(db, tenant, subscription_id, status)
                current_subscription = True
    if row['kind'] == 'platform':
        from service import billing_promotions
        billing_promotions.mark_subscription_started(tenant, metadata['billing_ref'])
    if row['kind'] == 'platform' and current_subscription:
        # After the billing transaction: retention lives in the platform-level store.
        from service import business_retention
        try:
            business_retention.observe(tenant, str(data.get('status', 'unknown')), data.get('ended_at'))
        except Exception as exc:
            from service.chat_diagnostics import emit
            emit('chat_optional_failure', phase='business_retention', error_type=type(exc).__name__)
        try:
            from service.included_credit import handle_subscription_event
            handle_subscription_event(tenant, str(data.get('status', 'unknown')))
        except Exception as exc:
            from service.chat_diagnostics import emit
            emit('chat_optional_failure', phase='included_credit', error_type=type(exc).__name__)
    identity = {**dict(row), 'billing_ref': metadata['billing_ref']}
    if row['kind'] == 'ai_monthly':
        identity['customer'] = data.get('customer')
    return identity


def sync_invoice(invoice_id):
    from service import business_applications as applications
    if not re.fullmatch(r'in_[A-Za-z0-9]+',invoice_id):
        raise ValueError('invalid_invoice')
    invoice = client().stripe_request('GET','/v1/invoices/'+invoice_id,{'expand[0]':'discounts'})
    _verify_payment_environment(invoice)
    if invoice.get('currency') != 'gbp':
        raise ValueError('unsupported_invoice_currency')
    parent = (invoice.get('parent') or {}).get('subscription_details') or {}
    subscription_id = parent.get('subscription') or invoice.get('subscription')
    if subscription_id:
        identity = sync_subscription(subscription_id)
        if identity['kind'] == 'ai_monthly':
            if (invoice.get('id') != invoice_id or not identity.get('customer')
                    or invoice.get('customer') != identity['customer']):
                raise ValueError('monthly_ai_invoice_identity_mismatch')
            if invoice.get('status') == 'paid' and (
                invoice.get('amount_remaining') != 0 or invoice.get('amount_paid') != invoice.get('total')
            ):
                raise ValueError('monthly_ai_invoice_amount_mismatch')
        month = datetime.fromtimestamp(invoice.get('period_start') or invoice['created'],timezone.utc).strftime('%Y-%m')
    else:
        metadata = invoice.get('metadata') or {}
        tenant = metadata.get('tenant')
        if not isinstance(tenant, str) or not session_store._TENANT_KEY.fullmatch(tenant):
            raise ValueError('unknown_billing_reference')
        with connection(tenant) as db:
            row = db.execute("SELECT tenant,kind FROM billing_references WHERE ref=? AND kind IN ('api','implementation')", (metadata.get('billing_ref',''),)).fetchone()
            if not row or row['tenant']!=metadata.get('tenant') or row['kind']!=metadata.get('kind'):
                raise ValueError('unknown_billing_reference')
            plan = _confirmed_plan(db, metadata, row)
        identity = {**dict(row),'billing_ref':metadata['billing_ref']}
        month = metadata.get('month') if row['kind']=='api' else datetime.fromtimestamp(invoice['created'],timezone.utc).strftime('%Y-%m')
    applications.verify_payment(identity['tenant'], identity['billing_ref'], identity['kind'])
    lines = [{'description':str(line.get('description') or '')[:300], 'amount':line.get('amount',0)} for line in invoice.get('lines',{}).get('data',[])]
    with connection(identity['tenant']) as db:
        db.execute("INSERT INTO billing_invoices VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET total=excluded.total,paid=excluded.paid,remaining=excluded.remaining,status=excluded.status,lines=excluded.lines,url=excluded.url WHERE billing_invoices.status!='paid' OR excluded.status='paid'",
                   (invoice_id,identity['tenant'],identity['kind'],month,invoice['created'],invoice.get('due_date'),invoice['total'],invoice['amount_paid'],invoice['amount_remaining'],invoice['status'],json.dumps(lines),_safe_url(invoice.get('hosted_invoice_url'),'invoice.stripe.com')))
        legacy_implementation = identity['kind']=='platform' and invoice.get('billing_reason')=='subscription_create' and any('V7 implementation' in line['description'] for line in lines)
        if invoice.get('status')=='paid' and (identity['kind']=='implementation' or legacy_implementation):
            if identity['kind']=='implementation':
                current = db.execute("SELECT ref FROM billing_contracts WHERE tenant=? AND kind='implementation'", (identity['tenant'],)).fetchone()
                tiered = db.execute('SELECT 1 FROM billing_plan_state WHERE tenant=?', (identity['tenant'],)).fetchone()
                if tiered and (not plan or not current or current['ref'] != metadata['billing_ref']):
                    return
                db.execute("UPDATE billing_contracts SET status='paid',customer=? WHERE tenant=? AND kind='implementation'",(invoice.get('customer'),identity['tenant']))
                if plan:
                    db.execute('UPDATE billing_plan_state SET setup_plan=? WHERE tenant=?', (plan['id'],identity['tenant']))
            db.execute('UPDATE billing_contracts SET implementation_paid=1 WHERE tenant=? AND kind=\'platform\'',(identity['tenant'],))
    from service import referrals
    verified_invoice = {**invoice,'id':invoice_id}
    referrals.consumed_payment(identity['tenant'],identity['kind'],identity['billing_ref'],verified_invoice)
    referrals.qualified_payment(identity['tenant'],identity['kind'],verified_invoice)
    if invoice.get('status') == 'paid' and (invoice.get('amount_paid', 0) > 0
            or identity['kind'] == 'implementation' and invoice.get('total') == 0 and invoice.get('amount_remaining') == 0):
        if identity['kind'] == 'ai_monthly' and invoice.get('amount_paid', 0) > 0:
            _fulfill_monthly_ai_invoice(identity, verified_invoice)
        if identity['kind'] == 'platform' and invoice.get('amount_paid', 0) > 0:
            try:
                from service.included_credit import grant_paid_period
                plan = configured_plan(identity['tenant'])
                subscription_id = ((invoice.get('parent') or {}).get('subscription_details') or {}).get('subscription') or invoice.get('subscription')
                if plan:
                    grant_paid_period(identity['tenant'], verified_invoice, plan, subscription_id or '')
            except Exception as exc:
                from service.chat_diagnostics import emit
                emit('chat_optional_failure', phase='included_credit_grant', error_type=type(exc).__name__)
        applications.settle_payment(identity['tenant'], identity['billing_ref'])


def sync_zero_setup_checkout(checkout_id):
    """Fulfil a verified free assistance order even when Stripe created no invoice.

    Free Checkout orders have no PaymentIntent. A redirect or event metadata
    alone cannot waive a fee: retrieve the canonical session and match its
    zero total, coupon, immutable plan choice and current billing generation.
    """
    if not isinstance(checkout_id,str) or not re.fullmatch(r'cs_[A-Za-z0-9_]+',checkout_id):
        raise ValueError('invalid_checkout')
    data = client().stripe_request('GET','/v1/checkout/sessions/'+checkout_id)
    _verify_payment_environment(data)
    metadata = data.get('metadata') or {}
    if metadata.get('kind') != 'implementation' or data.get('amount_total') != 0:
        return
    if (data.get('id')!=checkout_id or data.get('mode')!='payment'
            or data.get('status')!='complete' or data.get('payment_status')!='no_payment_required'
            or data.get('currency')!='gbp'):
        raise ValueError('invalid_zero_setup_checkout')
    tenant = metadata.get('tenant')
    if not isinstance(tenant,str) or not session_store._TENANT_KEY.fullmatch(tenant):
        raise ValueError('unknown_billing_reference')
    from service import referrals
    from service import business_applications as applications
    applications.verify_payment(tenant, metadata.get('billing_ref'), 'implementation')
    coupons = referrals._coupon_ids(data.get('discounts') or [])
    with connection(tenant) as db:
        if not session_store._using_postgres():
            db.execute('BEGIN IMMEDIATE')
        row = db.execute("SELECT * FROM billing_contracts WHERE tenant=? AND kind='implementation'"+(' FOR UPDATE' if session_store._using_postgres() else ''),(tenant,)).fetchone()
        if not row or row['ref']!=metadata.get('billing_ref') or row['checkout']!=checkout_id:
            raise ValueError('unknown_billing_reference')
        plan = _confirmed_plan(db,metadata,{'tenant':tenant,'kind':'implementation'})
        subtotal = plan['setup_pence'] if plan else PRICES['implementation']
        accepted_subtotals = {subtotal}
        if not metadata.get('setup_offer'):
            # Accept in-flight free offers created before the flat price.
            historical = {'starter': 14900, 'business': 29900, 'scale': 59900}
            accepted_subtotals.add(historical[plan['id']] if plan else 20000)
        if not isinstance(data.get('amount_subtotal'), int) or data['amount_subtotal'] not in accepted_subtotals:
            raise ValueError('invalid_zero_setup_checkout')
        from service import billing_promotions
        promotion = billing_promotions.verifies_free_setup(db, tenant, metadata, coupons)
        reward = None
        if not promotion:
            reward = db.execute("SELECT id,coupon FROM referral_rewards WHERE tenant=? AND kind='implementation' AND billing_ref=? AND percent=100 AND status IN ('reserved','used')",
                                (tenant,row['ref'])).fetchone()
            if not reward or metadata.get('referral_reward')!=reward['id'] or coupons!={reward['coupon']}:
                raise ValueError('invalid_zero_setup_checkout')
        db.execute("UPDATE billing_contracts SET status='paid',customer=? WHERE tenant=? AND kind='implementation'",(data.get('customer'),tenant))
        db.execute("UPDATE billing_contracts SET implementation_paid=1 WHERE tenant=? AND kind='platform'",(tenant,))
        if plan:
            db.execute('UPDATE billing_plan_state SET setup_plan=? WHERE tenant=?',(plan['id'],tenant))
        # Preserve the provider checkout ID as the proof; do not invent an
        # invoice, cash payment, or a qualifying subscription payment.
        if reward:
            db.execute("UPDATE referral_rewards SET status='used',invoice=? WHERE tenant=? AND id=? AND status='reserved'",(checkout_id,tenant,reward['id']))
    applications.settle_payment(tenant, metadata['billing_ref'])


def change_whatsapp(tenant, enabled):
    if enabled:
        from service.business_applications import require_eligible
        require_eligible(tenant)
    if configured_plan(tenant):
        with connection(tenant) as db:
            db.execute('UPDATE billing_plan_state SET whatsapp_paused=? WHERE tenant=?', (int(not enabled),tenant))
        return
    contract = _contract(tenant,'whatsapp')
    if not contract['subscription']:
        raise ValueError('whatsapp_subscription_required')
    # Stop future renewals on deactivation; no surprise prorations or refunds.
    client().stripe_request('POST','/v1/subscriptions/'+contract['subscription'],{'cancel_at_period_end':'false' if enabled else 'true'},
                            idempotency_key='v7-wa-'+contract['ref']+'-'+str(enabled)+'-'+str(int(time.time())//30))
    sync_subscription(contract['subscription'])
    with connection(tenant) as db:
        db.execute("UPDATE billing_contracts SET paused=? WHERE tenant=? AND kind='whatsapp'",(int(not enabled),tenant))


def portal(tenant, base_url):
    from service.business_applications import require_eligible
    require_eligible(tenant)
    customer = _contract(tenant,'platform').get('customer')
    if not customer:
        raise ValueError('subscription_required')
    result = client().stripe_request('POST','/v1/billing_portal/sessions',{'customer':customer,'return_url':base_url+'/console/subscription?'+urlencode({'tenant':tenant})})
    url = _safe_url(result.get('url'),'billing.stripe.com')
    if not url:
        raise ValueError('stripe_response_invalid')
    return {'url':url}


def whatsapp_enabled(tenant):
    state = plan_state(tenant)
    if internal_business(tenant):
        # The platform's own complimentary workspace has no Stripe contract.
        return bool(
            state and state['active_plan'] and not state['whatsapp_paused']
            and 'whatsapp' in get_plan(state['active_plan'])['channels']
        )
    if complimentary_plan(tenant):
        # Complimentary Scale is an operator grant, not a Stripe platform contract.
        return bool(
            state and state['active_plan'] and not state['whatsapp_paused']
            and 'whatsapp' in get_plan(state['active_plan'])['channels']
        )
    if state:
        with connection(tenant) as db:
            base = db.execute("SELECT status,next_due FROM billing_contracts WHERE tenant=? AND kind='platform'", (tenant,)).fetchone()
        if not state['active_plan'] or 'whatsapp' not in get_plan(state['active_plan'])['channels'] or state['whatsapp_paused'] or not base:
            return False
        if base['status'] in {'active', 'trialing'}:
            return (base['next_due'] or 0) > time.time()
        from service import payment_recovery
        if base['status'] in payment_recovery.FAILED_STATUSES:
            from service.tenant_access import activation
            return activation(tenant).get('status') == 'payment_recovery'
        return False
    with connection(tenant) as db:
        row = db.execute("SELECT paused,status,next_due FROM billing_contracts WHERE tenant=? AND kind='whatsapp'",(tenant,)).fetchone()
    # Enforce purchased access when a billing contract exists. Preserve legacy integrations until migrated.
    return (not configured() if row is None else not row['paused'] and row['status'] in {'active','trialing'} and (row['next_due'] or 0)>time.time())


def approve_api_charge(tenant, month, amount):
    # Central AI now debits prepaid credit at request time. Existing approved
    # historic charges remain payable; never create a second bill for new usage.
    raise ValueError('prepaid_usage_requires_topup')


def usage_months(tenant):
    if session_store._using_postgres():
        with connection(tenant) as db:
            rows = db.execute(
                'SELECT LEFT(ts_utc,7) AS "month", COUNT(*) calls, SUM(cost_nano_usd) cost, '
                "SUM(CASE WHEN cost_nano_usd IS NULL THEN 1 ELSE 0 END) unpriced "
                'FROM api_usage WHERE tenant=? GROUP BY "month" ORDER BY "month" DESC LIMIT 24',
                (tenant,),
            ).fetchall()
    else:
        with closing(analytics_db._conn()) as db:
            api_usage._schema(db)
            rows = db.execute("SELECT substr(ts_utc,1,7) month,COUNT(*) calls,SUM(cost_nano_usd) cost,SUM(cost_nano_usd IS NULL) unpriced FROM api_usage WHERE tenant=? GROUP BY month ORDER BY month DESC LIMIT 24",(tenant.upper(),)).fetchall()
    from service.usage_currency import gbp_rate, rate_is_current
    rate = gbp_rate() if rows else None
    if rate is not None:
        rate = dict(rate)
        rate["stale"] = not rate_is_current(rate)
    return [{'month':row['month'],'calls':row['calls'],'unpriced':row['unpriced'],
             'estimated_pence':int((Decimal(row['cost'])*Decimal(str(rate['rate']))/Decimal(10_000_000)).quantize(Decimal('1'),rounding=ROUND_HALF_UP)) if rate and row['cost'] is not None and not row['unpriced'] else None} for row in rows],rate


def included_credit_snapshot(tenant):
    from service.included_credit import snapshot, catch_up_billing_credit
    try:
        catch_up_billing_credit(tenant)
    except Exception:
        pass
    return snapshot(tenant)


def _contracted_monthly_pence(tenant):
    """Last recorded platform invoice total, so existing contracts keep their billed price."""
    try:
        with connection(tenant) as db:
            row = db.execute(
                "SELECT paid, total FROM billing_invoices WHERE tenant=? AND kind='platform' AND status='paid' AND paid>0 "
                "ORDER BY issued DESC LIMIT 1",
                (tenant,),
            ).fetchone()
    except Exception:
        return None
    if not row:
        return None
    amount = row['paid'] or row['total']
    return int(amount) if amount else None


def report(tenant, include_api=True):
    from service.platform_promotions import public_flags
    with connection(tenant) as db:
        contracts = [dict(row) for row in db.execute('SELECT kind,status,next_due,paused,cancel_at_end,implementation_paid FROM billing_contracts WHERE tenant=?',(tenant,))]
        invoices = [dict(row) for row in db.execute('SELECT * FROM billing_invoices WHERE tenant=? ORDER BY issued DESC LIMIT 120',(tenant,))]
        approved = [dict(row) for row in db.execute('SELECT month,amount FROM billing_api_charges WHERE tenant=? ORDER BY month DESC LIMIT 24',(tenant,))]
        totals = dict(db.execute("SELECT COALESCE(SUM(paid),0) paid,COALESCE(SUM(CASE WHEN status='open' THEN remaining ELSE 0 END),0) due FROM billing_invoices WHERE tenant=?",(tenant,)).fetchone())
        totals['approved_api_due'] = db.execute("SELECT COALESCE(SUM((amount*?+50)/100),0) AS due FROM billing_api_charges a WHERE tenant=? AND NOT EXISTS (SELECT 1 FROM billing_invoices i WHERE i.tenant=a.tenant AND i.kind='api' AND i.month=a.month)",(100+vat_percent(),tenant)).fetchone()['due']
    for invoice in invoices:
        invoice['lines'] = json.loads(invoice['lines'])
    if include_api:
        usage, rate = usage_months(tenant)
    else:
        invoices = [row for row in invoices if row['kind']!='api']
        with connection(tenant) as db:
            totals = dict(db.execute("SELECT COALESCE(SUM(paid),0) paid,COALESCE(SUM(CASE WHEN status='open' THEN remaining ELSE 0 END),0) due FROM billing_invoices WHERE tenant=? AND kind!='api'", (tenant,)).fetchone())
        totals['approved_api_due'] = 0
        usage, rate, approved = [], None, []
    from service import plan_usage
    state = plan_state(tenant)
    from service import referrals
    from service.billing_management import summary as management_summary
    from service import billing_promotions
    return {'tenant':tenant, **billing_promotions.preview(tenant), 'referral_setup_percent':referrals.setup_preview_percent(tenant),'discount_percent':50 if saved_campaign(tenant) == _PLATFORM_CAMPAIGN else 0,'configured':configured(),'prices':PRICES,'vat_percent':vat_percent(),'contracts':contracts,'invoices':invoices,'totals':totals,'usage':usage,'exchange_rate':rate,'approved_api_charges':approved,'whatsapp_enabled':whatsapp_enabled(tenant),
            'plans':public_plans(), 'setup_assistance_pence':plan_catalog.SETUP_ASSISTANCE_PENCE, 'setup_assistance_available':public_flags()['assistance_enabled'], 'plan_state':state, 'billing_interval':billing_interval(tenant), 'yearly_offered':plan_catalog.YEARLY_OFFERED, 'pricing_version':'tiered_v1' if state else 'legacy',
            'internal':internal_business(tenant), 'complimentary':bool(complimentary_plan(tenant)), 'management':management_summary(tenant), 'allowance':plan_usage.report(tenant, include_costs=include_api), 'monthly_ai_schedule':monthly_ai_schedule(tenant), 'automatic_tax':plan_catalog.stripe_automatic_tax_enabled(),
            'included_credit': included_credit_snapshot(tenant),
            'contracted_monthly_pence': _contracted_monthly_pence(tenant)}
