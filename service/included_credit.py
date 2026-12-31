"""Included monthly AI credit and the one-trial £1 ceiling, tied to billing periods."""
from __future__ import annotations

import time
from datetime import datetime, timezone

from service import plan_catalog, session_store, usage_wallet
from service.plan_catalog import TRIAL_AI_CREDIT_PENCE, TRIAL_DAYS, included_ai_credit_pence

NANO = usage_wallet.NANO_PER_PENNY
_SQLITE_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS billing_included_credit (
        tenant TEXT PRIMARY KEY, trial_used INTEGER NOT NULL DEFAULT 0 CHECK(trial_used IN (0,1)),
        trial_active INTEGER NOT NULL DEFAULT 0 CHECK(trial_active IN (0,1)),
        trial_remaining_nano_gbp BIGINT NOT NULL DEFAULT 0 CHECK(trial_remaining_nano_gbp>=0),
        included_remaining_nano_gbp BIGINT NOT NULL DEFAULT 0 CHECK(included_remaining_nano_gbp>=0),
        period_key TEXT NOT NULL DEFAULT '', updated_utc TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS billing_included_grants (
        tenant TEXT NOT NULL, grant_key TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('trial','included')),
        credit_nano_gbp BIGINT NOT NULL CHECK(credit_nano_gbp>0),
        reversed_nano_gbp BIGINT NOT NULL DEFAULT 0 CHECK(reversed_nano_gbp>=0),
        invoice_id TEXT NOT NULL DEFAULT '', payment_id TEXT NOT NULL DEFAULT '',
        created_utc TEXT NOT NULL, PRIMARY KEY (tenant, grant_key),
        CHECK(reversed_nano_gbp<=credit_nano_gbp))""",
)


def _now():
    return datetime.now(timezone.utc).isoformat()


def schema_ready(*, tenant=None, db=None):
    """True when included-credit tables exist. Missing PostgreSQL tables fail closed."""
    if not session_store._using_postgres():
        return True
    close = False
    ctx = None
    if db is None:
        if not isinstance(tenant, str) or not tenant:
            return False
        from service.subscriptions import connection
        ctx = connection(tenant)
        db = ctx.__enter__()
        close = True
    try:
        row = db.execute(
            "SELECT to_regclass('v7_private.billing_included_credit') IS NOT NULL "
            "AND to_regclass('v7_private.billing_included_grants') IS NOT NULL AS ready"
        ).fetchone()
        if row is None:
            return False
        value = row['ready'] if hasattr(row, 'keys') else row[0]
        return bool(value)
    except Exception:
        return False
    finally:
        if close and ctx is not None:
            ctx.__exit__(None, None, None)


def ensure_schema(db):
    if session_store._using_postgres():
        return schema_ready(db=db)
    for statement in _SQLITE_SCHEMA:
        db.execute(statement)
    return True


def _locked_state(db, tenant):
    if not ensure_schema(db):
        return None
    db.execute(
        "INSERT INTO billing_included_credit (tenant, updated_utc) VALUES (?,?) ON CONFLICT DO NOTHING",
        (tenant, _now()),
    )
    suffix = ' FOR UPDATE' if session_store._using_postgres() else ''
    row = db.execute('SELECT * FROM billing_included_credit WHERE tenant=?' + suffix, (tenant,)).fetchone()
    return dict(row) if row else None


def _save_state(db, state):
    db.execute(
        'UPDATE billing_included_credit SET trial_used=?, trial_active=?, trial_remaining_nano_gbp=?, '
        'included_remaining_nano_gbp=?, period_key=?, updated_utc=? WHERE tenant=?',
        (int(state['trial_used']), int(state['trial_active']), state['trial_remaining_nano_gbp'],
         state['included_remaining_nano_gbp'], state['period_key'], _now(), state['tenant']),
    )


def trial_eligible(tenant):
    """One trial per business: no previous platform subscription and no recorded trial."""
    from service import subscriptions
    if subscriptions.internal_business(tenant) or subscriptions.complimentary_plan(tenant):
        return False
    if not schema_ready(tenant=tenant):
        return False
    contract = subscriptions._existing_contract(tenant, 'platform') or {}
    if contract.get('subscription'):
        return False
    with subscriptions.connection(tenant) as db:
        if not ensure_schema(db):
            return False
        row = db.execute('SELECT trial_used FROM billing_included_credit WHERE tenant=?', (tenant,)).fetchone()
        if row and row['trial_used']:
            return False
        paid = db.execute(
            "SELECT 1 FROM billing_invoices WHERE tenant=? AND kind='platform' AND status='paid' LIMIT 1",
            (tenant,),
        ).fetchone()
        started = db.execute(
            "SELECT 1 FROM billing_contracts WHERE tenant=? AND kind='platform' AND subscription IS NOT NULL LIMIT 1",
            (tenant,),
        ).fetchone()
    return not paid and not started


def snapshot(tenant):
    """Public included-credit state for billing screens. Missing schema returns empty."""
    from service import subscriptions
    empty = {
        'ready': False, 'trial_eligible': False, 'trial_active': False, 'trial_days': TRIAL_DAYS,
        'trial_ai_credit_pence': TRIAL_AI_CREDIT_PENCE, 'trial_remaining_pence': 0,
        'included_remaining_pence': 0, 'included_ai_credit_pence': 0, 'period_key': '',
        'unused_included_rolls_over': False,
    }
    try:
        plan = subscriptions.configured_plan(tenant)
    except Exception:
        plan = None
    empty['included_ai_credit_pence'] = included_ai_credit_pence(plan) if plan else 0
    empty['trial_eligible'] = trial_eligible(tenant)
    if not schema_ready(tenant=tenant):
        return empty
    with subscriptions.connection(tenant) as db:
        if not ensure_schema(db):
            return empty
        row = db.execute('SELECT * FROM billing_included_credit WHERE tenant=?', (tenant,)).fetchone()
    if not row:
        empty['ready'] = True
        return empty
    return {
        'ready': True,
        'trial_eligible': trial_eligible(tenant),
        'trial_active': bool(row['trial_active']),
        'trial_days': TRIAL_DAYS,
        'trial_ai_credit_pence': TRIAL_AI_CREDIT_PENCE,
        'trial_remaining_pence': row['trial_remaining_nano_gbp'] / NANO,
        'included_remaining_pence': row['included_remaining_nano_gbp'] / NANO,
        'included_ai_credit_pence': included_ai_credit_pence(plan) if plan else 0,
        'period_key': row['period_key'],
        'unused_included_rolls_over': False,
    }


def trial_active(tenant):
    if not schema_ready(tenant=tenant):
        return False
    from service import subscriptions
    with subscriptions.connection(tenant) as db:
        if not ensure_schema(db):
            return False
        row = db.execute('SELECT trial_active FROM billing_included_credit WHERE tenant=?', (tenant,)).fetchone()
    return bool(row and row['trial_active'])


def spend_ceiling_nano(db, tenant, available_nano):
    """During a trial, spendable credit cannot exceed the remaining £1 grant."""
    if not ensure_schema(db):
        return available_nano
    state = _locked_state(db, tenant)
    if not state or not state['trial_active']:
        return available_nano
    return min(available_nano, state['trial_remaining_nano_gbp'])


def consume_usage(db, tenant, charged_nano):
    """Use trial or included credit before purchased credit. No-op without schema."""
    if charged_nano <= 0 or not ensure_schema(db):
        return
    state = _locked_state(db, tenant)
    if not state:
        return
    remaining = charged_nano
    if state['trial_active'] and state['trial_remaining_nano_gbp']:
        take = min(remaining, state['trial_remaining_nano_gbp'])
        state['trial_remaining_nano_gbp'] -= take
        remaining -= take
    if remaining and state['included_remaining_nano_gbp']:
        take = min(remaining, state['included_remaining_nano_gbp'])
        state['included_remaining_nano_gbp'] -= take
    _save_state(db, state)


def _grant_wallet(db, wallet, credit_nano, kind, key, invoice_id='', reason=''):
    existing = db.execute(
        'SELECT 1 FROM usage_wallet_entries WHERE tenant=? AND idempotency_key=?',
        (wallet['tenant'], key),
    ).fetchone()
    if existing:
        return False
    before = dict(wallet)
    wallet['balance_nano_gbp'] += credit_nano
    usage_wallet._repay_debt(wallet)
    usage_wallet._entry(
        db, before, wallet, kind, credit_nano, key, invoice_id=invoice_id, reason=reason,
        metadata={'credit_pence': credit_nano // NANO},
    )
    usage_wallet._refresh_pause(db, wallet)
    return True


def _expire_bucket(db, wallet, state, bucket, kind, key, reason):
    remaining = state[bucket]
    if remaining <= 0:
        state[bucket] = 0
        return
    available = wallet['balance_nano_gbp'] - wallet['reserved_nano_gbp']
    take = min(remaining, max(0, available))
    state[bucket] = 0
    if take <= 0:
        return
    existing = db.execute(
        'SELECT 1 FROM usage_wallet_entries WHERE tenant=? AND idempotency_key=?',
        (wallet['tenant'], key),
    ).fetchone()
    if existing:
        return
    before = dict(wallet)
    wallet['balance_nano_gbp'] -= take
    usage_wallet._entry(db, before, wallet, kind, -take, key, reason=reason)
    usage_wallet._refresh_pause(db, wallet)


def grant_trial(tenant, subscription_id):
    """Grant the £1 trial credit once. Safe to retry."""
    from service import subscriptions
    if not isinstance(subscription_id, str) or not subscription_id.startswith('sub_'):
        raise ValueError('invalid_subscription')
    if not schema_ready(tenant=tenant):
        return {'ok': False, 'reason': 'included_credit_schema_unavailable'}
    credit = TRIAL_AI_CREDIT_PENCE * NANO
    key = 'trial:' + tenant
    with usage_wallet._connection(tenant, write=True) as db:
        if not ensure_schema(db):
            return {'ok': False, 'reason': 'included_credit_schema_unavailable'}
        wallet = usage_wallet._locked_wallet(db, tenant)
        state = _locked_state(db, tenant)
        if state['trial_used'] and db.execute(
            'SELECT 1 FROM billing_included_grants WHERE tenant=? AND grant_key=?', (tenant, key)
        ).fetchone():
            return {'ok': True, 'duplicate': True}
        if state['trial_used']:
            return {'ok': False, 'reason': 'trial_already_used'}
        _grant_wallet(db, wallet, credit, 'trial_credit', 'grant:' + key, reason='trial')
        db.execute(
            'INSERT INTO billing_included_grants (tenant,grant_key,kind,credit_nano_gbp,invoice_id,payment_id,created_utc) '
            'VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING',
            (tenant, key, 'trial', credit, '', subscription_id, _now()),
        )
        state['trial_used'] = 1
        state['trial_active'] = 1
        state['trial_remaining_nano_gbp'] = credit
        _save_state(db, state)
        usage_wallet._save(db, wallet, observe=True)
    return {'ok': True, 'duplicate': False, 'credited_pence': TRIAL_AI_CREDIT_PENCE}


def grant_paid_period(tenant, invoice, plan, subscription_id):
    """Grant included credit for one successfully paid subscription invoice."""
    from service import subscriptions
    if subscriptions.internal_business(tenant) or subscriptions.complimentary_plan(tenant):
        return {'ok': False, 'reason': 'included_credit_not_applicable'}
    if not schema_ready(tenant=tenant):
        return {'ok': False, 'reason': 'included_credit_schema_unavailable'}
    invoice_id = invoice.get('id') if isinstance(invoice, dict) else None
    if not isinstance(invoice_id, str) or not invoice_id.startswith('in_'):
        raise ValueError('invalid_invoice')
    if invoice.get('status') != 'paid' or int(invoice.get('amount_paid') or 0) <= 0:
        return {'ok': False, 'reason': 'invoice_not_paid'}
    credit_pence = included_ai_credit_pence(plan)
    if credit_pence <= 0:
        return {'ok': False, 'reason': 'no_included_credit'}
    period_start = invoice.get('period_start') or invoice.get('created') or int(time.time())
    period_key = str(subscription_id) + ':' + str(period_start)
    grant_key = 'included:' + invoice_id
    credit = credit_pence * NANO
    with usage_wallet._connection(tenant, write=True) as db:
        if not ensure_schema(db):
            return {'ok': False, 'reason': 'included_credit_schema_unavailable'}
        wallet = usage_wallet._locked_wallet(db, tenant)
        state = _locked_state(db, tenant)
        existing = db.execute(
            'SELECT * FROM billing_included_grants WHERE tenant=? AND grant_key=?', (tenant, grant_key)
        ).fetchone()
        if existing:
            return {'ok': True, 'duplicate': True}
        if state['trial_active']:
            _expire_bucket(db, wallet, state, 'trial_remaining_nano_gbp', 'trial_expiry',
                           'expire:trial:' + tenant, 'trial_ended')
            state['trial_active'] = 0
        if state['period_key'] and state['period_key'] != period_key:
            _expire_bucket(db, wallet, state, 'included_remaining_nano_gbp', 'included_expiry',
                           'expire:included:' + state['period_key'], 'period_ended')
        _grant_wallet(db, wallet, credit, 'included_credit', 'grant:' + grant_key,
                      invoice_id=invoice_id, reason='paid_period')
        db.execute(
            'INSERT INTO billing_included_grants (tenant,grant_key,kind,credit_nano_gbp,invoice_id,payment_id,created_utc) '
            'VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING',
            (tenant, grant_key, 'included', credit, invoice_id, subscription_id or '', _now()),
        )
        state['included_remaining_nano_gbp'] = credit
        state['period_key'] = period_key
        _save_state(db, state)
        usage_wallet._save(db, wallet, observe=True)
    return {'ok': True, 'duplicate': False, 'credited_pence': credit_pence}


def expire_for_ended_subscription(tenant):
    """Remove unused trial or included credit when the subscription ends. Purchased credit stays."""
    if not schema_ready(tenant=tenant):
        return
    with usage_wallet._connection(tenant, write=True) as db:
        if not ensure_schema(db):
            return
        wallet = usage_wallet._locked_wallet(db, tenant)
        state = _locked_state(db, tenant)
        if state['trial_active'] or state['trial_remaining_nano_gbp']:
            _expire_bucket(db, wallet, state, 'trial_remaining_nano_gbp', 'trial_expiry',
                           'expire:trial:' + tenant, 'trial_cancelled')
            state['trial_active'] = 0
        if state['included_remaining_nano_gbp']:
            period = state['period_key'] or tenant
            _expire_bucket(db, wallet, state, 'included_remaining_nano_gbp', 'included_expiry',
                           'expire:included:' + period, 'subscription_ended')
        _save_state(db, state)
        usage_wallet._save(db, wallet, observe=True)


def reverse_invoice(tenant, invoice_id, refunded_pence, paid_pence, disputed=False):
    """Reverse included credit for a refunded or disputed subscription invoice."""
    if not schema_ready(tenant=tenant) or not isinstance(invoice_id, str) or not invoice_id.startswith('in_'):
        return
    if type(paid_pence) is not int or paid_pence <= 0:
        return
    refunded = paid_pence if disputed else max(0, min(int(refunded_pence or 0), paid_pence))
    grant_key = 'included:' + invoice_id
    with usage_wallet._connection(tenant, write=True) as db:
        if not ensure_schema(db):
            return
        wallet = usage_wallet._locked_wallet(db, tenant)
        state = _locked_state(db, tenant)
        grant = db.execute(
            'SELECT * FROM billing_included_grants WHERE tenant=? AND grant_key=?', (tenant, grant_key)
        ).fetchone()
        if not grant:
            return
        grant = dict(grant)
        target = grant['credit_nano_gbp'] if disputed or refunded >= paid_pence else (
            (grant['credit_nano_gbp'] * refunded + paid_pence - 1) // paid_pence)
        difference = target - grant['reversed_nano_gbp']
        if difference == 0 and not disputed:
            return
        before = dict(wallet)
        if difference > 0:
            take_included = min(difference, state['included_remaining_nano_gbp'])
            state['included_remaining_nano_gbp'] -= take_included
            available = wallet['balance_nano_gbp'] - wallet['reserved_nano_gbp']
            take = min(difference, max(0, available))
            wallet['balance_nano_gbp'] -= take
            wallet['debt_nano_gbp'] += difference - take
            usage_wallet._entry(
                db, before, wallet, 'included_refund', -difference,
                'reverse:' + grant_key + ':' + str(target), invoice_id=invoice_id,
                metadata={'refunded_pence': refunded, 'disputed': bool(disputed)},
            )
        elif difference < 0:
            wallet['balance_nano_gbp'] -= difference
            usage_wallet._repay_debt(wallet)
            state['included_remaining_nano_gbp'] += -difference
            usage_wallet._entry(
                db, before, wallet, 'included_refund_restored', -difference,
                'restore:' + grant_key + ':' + str(target), invoice_id=invoice_id,
            )
        db.execute(
            'UPDATE billing_included_grants SET reversed_nano_gbp=? WHERE tenant=? AND grant_key=?',
            (target, tenant, grant_key),
        )
        if disputed:
            wallet['pause_reason'] = 'financial_review_required'
        usage_wallet._refresh_pause(db, wallet)
        _save_state(db, state)
        usage_wallet._save(db, wallet, observe=True)


def catch_up_billing_credit(tenant):
    """Grant trial or included credit if a webhook was missed."""
    from service import subscriptions
    if not schema_ready(tenant=tenant):
        return
    contract = subscriptions._existing_contract(tenant, 'platform') or {}
    status = contract.get('status')
    if status == 'trialing' and contract.get('subscription'):
        grant_trial(tenant, contract['subscription'])
        return
    if status == 'active':
        catch_up_paid_period(tenant)


def catch_up_paid_period(tenant):
    """Grant included credit for the current paid period if a webhook was missed."""
    from service import subscriptions
    if not schema_ready(tenant=tenant):
        return
    contract = subscriptions._existing_contract(tenant, 'platform') or {}
    if contract.get('status') != 'active' or not contract.get('subscription'):
        return
    plan = subscriptions.configured_plan(tenant)
    if not plan:
        return
    with subscriptions.connection(tenant) as db:
        invoice = db.execute(
            "SELECT id, paid, issued, status FROM billing_invoices WHERE tenant=? AND kind='platform' "
            "AND status='paid' AND paid>0 ORDER BY issued DESC LIMIT 1",
            (tenant,),
        ).fetchone()
    if not invoice:
        return
    grant_paid_period(tenant, {
        'id': invoice['id'], 'status': 'paid', 'amount_paid': invoice['paid'],
        'period_start': invoice['issued'], 'created': invoice['issued'],
    }, plan, contract['subscription'])


def handle_reversal(event):
    """Reconcile included credit after a subscription refund or dispute."""
    import re
    from service import subscriptions
    event_type = event.get('type', '')
    if event_type not in {
        'charge.refunded', 'refund.created', 'refund.updated',
        'charge.dispute.created', 'charge.dispute.updated', 'charge.dispute.closed',
        'charge.dispute.funds_withdrawn', 'charge.dispute.funds_reinstated',
    }:
        return
    obj = event['data']['object']
    stripe = subscriptions.client()

    def identifier(value, prefix):
        if not isinstance(value, str) or not re.fullmatch(prefix + r'_[A-Za-z0-9]+', value):
            raise ValueError('invalid_included_credit_payment')
        return value

    if str(event_type).startswith('charge.dispute.'):
        dispute = stripe.stripe_request('GET', '/v1/disputes/' + identifier(obj.get('id'), 'dp'))
        subscriptions._verify_payment_environment(dispute)
        charge_id = identifier(dispute.get('charge'), 'ch')
        disputed = dispute.get('status') not in {'won', 'warning_closed'}
    elif str(event_type).startswith('refund.'):
        refund = stripe.stripe_request('GET', '/v1/refunds/' + identifier(obj.get('id'), 're'))
        subscriptions._verify_payment_environment(refund)
        charge_id = identifier(refund.get('charge'), 'ch')
        disputed = False
    else:
        charge_id = identifier(obj.get('id'), 'ch')
        disputed = False
    charge = stripe.stripe_request('GET', '/v1/charges/' + charge_id)
    subscriptions._verify_payment_environment(charge)
    payment_intent_id = charge.get('payment_intent')
    if not isinstance(payment_intent_id, str):
        return
    listing = stripe.stripe_request('GET', '/v1/invoice_payments', {
        'payment[type]': 'payment_intent', 'payment[payment_intent]': payment_intent_id,
        'status': 'paid', 'limit': 100,
    })
    if listing.get('has_more') is not False or not isinstance(listing.get('data'), list):
        raise ValueError('incomplete_invoice_payment_proof')
    for allocation in listing['data']:
        invoice_id = allocation.get('invoice')
        if not isinstance(invoice_id, str) or not invoice_id.startswith('in_'):
            continue
        invoice = stripe.stripe_request('GET', '/v1/invoices/' + invoice_id)
        subscriptions._verify_payment_environment(invoice)
        details = (invoice.get('parent') or {}).get('subscription_details') or {}
        metadata = details.get('metadata') or invoice.get('metadata') or {}
        if metadata.get('kind') != 'platform':
            continue
        tenant = metadata.get('tenant')
        if not isinstance(tenant, str):
            continue
        paid = int(invoice.get('amount_paid') or 0)
        refunded = int(charge.get('amount_refunded') or 0)
        reverse_invoice(tenant, invoice_id, refunded, paid, disputed=disputed or bool(charge.get('disputed')))


def handle_subscription_event(tenant, status):
    """Keep trial and included-credit state aligned with the platform subscription."""
    if status == 'trialing':
        from service import subscriptions
        contract = subscriptions._existing_contract(tenant, 'platform') or {}
        if contract.get('subscription'):
            grant_trial(tenant, contract['subscription'])
        return
    if status == 'active':
        catch_up_paid_period(tenant)
        return
    if status in {'canceled', 'incomplete_expired', 'unpaid'}:
        expire_for_ended_subscription(tenant)


def purchases_blocked(tenant):
    """Trial businesses cannot buy or recharge past the £1 ceiling."""
    return trial_active(tenant)
