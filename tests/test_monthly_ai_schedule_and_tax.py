"""Tests for monthly scheduled AI credit payments and opt-in Stripe Automatic Tax."""
import hashlib
import hmac
import json
import time
from unittest.mock import Mock

import pytest

from connectors.billing import BillingClient
from service import plan_catalog, subscriptions, usage_wallet, usage_payments
from tests.conftest import set_test_identity


def _login(client, role='business_owner', tenant='EXAMPLE'):
    with client.session_transaction() as state:
        set_test_identity(client, state, {'id': 'owner-1', 'email': 'owner@example.test', 'roles': [role], 'tenant': tenant})


def _sign(body: bytes) -> str:
    ts = str(int(time.time()))
    sig = hmac.new(b'test-webhook-secret-not-real', ts.encode() + b'.' + body, hashlib.sha256).hexdigest()
    return f't={ts},v1={sig}'


@pytest.fixture
def stripe_mock(monkeypatch):
    monkeypatch.setenv('V7_VAT_REGISTERED', 'false')
    monkeypatch.setenv('V7_STRIPE_AUTOMATIC_TAX', 'false')
    monkeypatch.setenv('BILLING_PROVIDER', 'stripe')
    monkeypatch.setenv('STRIPE_API_KEY', 'sk_test_synthetic_only')
    monkeypatch.setenv('STRIPE_WEBHOOK_SECRET', 'test-webhook-secret-not-real')
    monkeypatch.delenv('STRIPE_TAX_RATE_ID', raising=False)
    req = Mock()
    monkeypatch.setattr(BillingClient, 'stripe_request', req)
    return req


def _allocation(invoice, refunded=0):
    pi = 'pi_' + invoice['id'][3:]
    charge = {'id': 'ch_' + invoice['id'][3:], 'currency': 'gbp', 'livemode': False,
              'paid': True, 'disputed': False, 'amount_captured': 1000, 'amount_refunded': refunded,
              'payment_intent': pi}
    return {'invoice': invoice['id'], 'status': 'paid', 'amount_paid': 1000,
            'payment': {'type': 'payment_intent', 'payment_intent': {
                'id': pi, 'status': 'succeeded', 'currency': 'gbp', 'livemode': False,
                'latest_charge': charge}}}


def test_monthly_ai_schedule_checkout_validates_role_and_pack(client, stripe_mock):
    assert client.post('/billing/ai-budget/schedule', json={'pack_id': 'gbp_10'}).status_code == 401
    _login(client, role='business_staff')
    assert client.post('/billing/ai-budget/schedule', json={'pack_id': 'gbp_10'}).status_code == 403
    _login(client, role='business_owner')
    assert client.post('/billing/ai-budget/schedule', json={'pack_id': 'gbp_5'}).status_code == 400
    assert client.post('/billing/ai-budget/schedule', json={'pack_id': 'gbp_999'}).status_code == 400
    stripe_mock.assert_not_called()


@pytest.mark.parametrize(('pack', 'pence'), [('gbp_10', 1000), ('gbp_25', 2500), ('gbp_50', 5000)])
def test_owner_checkout_separate_monthly_pack(client, stripe_mock, pack, pence):
    _login(client, role='business_owner')
    stripe_mock.return_value = {'id': 'cs_monthly', 'url': 'https://checkout.stripe.com/c/pay/monthly',
                                'expires_at': int(time.time()) + 3600}
    assert client.post('/billing/ai-budget/schedule', json={'pack_id': pack}).status_code == 200
    payload = stripe_mock.call_args.args[2]
    assert payload['subscription_data[metadata][kind]'] == 'ai_monthly'
    assert payload['line_items[0][price_data][unit_amount]'] == pence
    assert usage_wallet.report('EXAMPLE')['balance_nano_gbp'] == 0


def test_reconciliation_is_tenant_scoped_and_never_creates_credit(client, stripe_mock):
    _login(client)
    with subscriptions.connection('EXAMPLE') as db:
        db.execute("INSERT INTO billing_invoices VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   ('in_lost', 'EXAMPLE', 'ai_monthly', '2026-01', 100, None, 1000, 1000, 0, 'paid', '[]', None))
    assert usage_payments.reconciliation_summary('EXAMPLE')['monthly'] == 1
    assert usage_payments.reconciliation_summary('OTHER')['monthly'] == 0
    assert usage_wallet.report('EXAMPLE')['balance_nano_gbp'] == 0
    stripe_mock.assert_not_called()
    usage_wallet.apply_payment('EXAMPLE', 'ai-monthly:in_lost', 'ai-monthly:in_lost',
                               1000, 1000, invoice_id='in_lost')
    assert usage_payments.reconciliation_summary('EXAMPLE')['monthly'] == 0


def test_daily_comparison_is_idempotent_and_does_not_call_stripe(client, stripe_mock):
    from service import ai_budget_store, ai_budget_worker
    for _ in range(2):
        ai_budget_worker.audit_settlement('EXAMPLE')
    with ai_budget_store.connection('EXAMPLE') as db:
        events = db.execute("SELECT details FROM ai_budget_events WHERE tenant=? AND kind='settlement_check'",
                            ('EXAMPLE',)).fetchall()
    assert len(events) == 1
    assert json.loads(events[0]['details']) == dict(monthly=0, manual=0, automatic=0, disputes=0)
    stripe_mock.assert_not_called()


def test_unconfirmed_monthly_checkout_cannot_switch_pack(client, stripe_mock):
    _login(client)
    path = '/billing/ai-budget/schedule'
    stripe_mock.side_effect = ValueError('stripe_response_invalid')
    assert client.post(path, json={'pack_id': 'gbp_10'}).status_code == 409
    first_key = stripe_mock.call_args.kwargs['idempotency_key']
    stripe_mock.side_effect = None
    stripe_mock.return_value = {'id': 'cs_retry', 'url': 'https://checkout.stripe.com/c/pay/retry',
                                'expires_at': int(time.time()) + 3600}
    blocked = client.post(path, json={'pack_id': 'gbp_25'})
    assert blocked.status_code == 409
    assert blocked.json == {'error': 'budget_monthly_checkout_pending'}
    assert stripe_mock.call_count == 1
    assert client.post(path, json={'pack_id': 'gbp_10'}).status_code == 200
    assert stripe_mock.call_args.kwargs['idempotency_key'] == first_key


def test_replacing_ended_schedule_clears_old_renewal(client, stripe_mock, monkeypatch):
    _login(client)
    contract = subscriptions._contract('EXAMPLE', 'ai_monthly')
    with subscriptions.connection('EXAMPLE') as db:
        db.execute("UPDATE billing_contracts SET status='canceled',subscription='sub_old',"
                   "cancel_at_end=1,next_due=123 WHERE ref=?", (contract['ref'],))
    monkeypatch.setattr(subscriptions, 'sync_subscription', lambda _: None)
    stripe_mock.return_value = {'id': 'cs_restart', 'url': 'https://checkout.stripe.com/c/pay/restart',
                                'expires_at': int(time.time()) + 3600}
    assert client.post('/billing/ai-budget/schedule', json={'pack_id': 'gbp_25'}).status_code == 200
    new = subscriptions._contract('EXAMPLE', 'ai_monthly')
    assert new['ref'] != contract['ref']
    assert new['status'] == 'not_started' and not new['cancel_at_end']
    assert new['next_due'] is None and new['subscription'] is None


def test_monthly_ai_schedule_checkout_webhook_credits_idempotently_and_renews(client, stripe_mock):
    _login(client, role='business_owner')
    stripe_mock.return_value = {
        'id': 'cs_ai_month_1',
        'url': 'https://checkout.stripe.com/c/pay/ai_month_1',
        'expires_at': int(time.time()) + 3600,
    }
    resp = client.post('/billing/ai-budget/schedule', json={'pack_id': 'gbp_10'})
    assert resp.status_code == 200, resp.json
    assert resp.json['url'] == 'https://checkout.stripe.com/c/pay/ai_month_1'
    method, path, payload = stripe_mock.call_args.args
    assert (method, path) == ('POST', '/v1/checkout/sessions')
    assert payload['mode'] == 'subscription'
    assert payload['metadata[kind]'] == 'ai_monthly'
    assert payload['metadata[purpose]'] == 'ai_credit'
    assert payload['metadata[ai_pack_id]'] == 'gbp_10'
    assert payload['subscription_data[metadata][kind]'] == 'ai_monthly'
    assert payload['subscription_data[metadata][ai_pack_id]'] == 'gbp_10'
    assert payload['line_items[0][price_data][unit_amount]'] == 1000
    assert payload['line_items[0][price_data][recurring][interval]'] == 'month'
    assert payload['automatic_tax[enabled]'] == 'false'

    ref = payload['metadata[billing_ref]']
    now = int(time.time())
    sub_obj = {
        'id': 'sub_aimonthly1',
        'customer': 'cus_example1',
        'status': 'active',
        'livemode': False,
        'cancel_at_period_end': False,
        'metadata': {'tenant': 'EXAMPLE', 'kind': 'ai_monthly', 'billing_ref': ref, 'ai_pack_id': 'gbp_10', 'purpose': 'ai_credit'},
        'items': {'data': [{'id': 'si_ai1', 'current_period_end': now + 30 * 86400, 'price': {'product': 'prod_ai1'}}]},
    }
    inv1 = {
        'id': 'in_aimonth1', 'customer': 'cus_example1',
        'currency': 'gbp',
        'livemode': False,
        'status': 'paid',
        'created': now,
        'period_start': now,
        'subtotal_excluding_tax': 1000,
        'total': 1000,
        'amount_paid': 1000,
        'amount_remaining': 0,
        'parent': {'type': 'subscription_details', 'subscription_details': {
            'subscription': 'sub_aimonthly1', 'metadata': sub_obj['metadata']}},
        'hosted_invoice_url': 'https://invoice.stripe.com/i/aimonth1',
        'lines': {'data': [{'description': 'V7 monthly scheduled AI processing credit (£10/month)', 'amount': 1000}]},
    }
    inv2 = {
        **inv1,
        'id': 'in_aimonth2',
        'created': now + 30 * 86400,
        'period_start': now + 30 * 86400,
        'hosted_invoice_url': 'https://invoice.stripe.com/i/aimonth2',
    }

    def fake_stripe(m, p, *args, **kwargs):
        if p == '/v1/invoice_payments':
            invoice = {i['id']: i for i in (inv1, inv2)}[args[0]['invoice']]
            return {'data': [_allocation(invoice)], 'has_more': False}
        if m == 'GET' and p == '/v1/invoices/in_aimonth1':
            return inv1
        if m == 'GET' and p == '/v1/invoices/in_aimonth2':
            return inv2
        if m == 'GET' and p == '/v1/subscriptions/sub_aimonthly1':
            return sub_obj
        raise AssertionError(f'Unexpected Stripe call: {m} {p}')

    stripe_mock.side_effect = fake_stripe

    completed = json.dumps({'type': 'checkout.session.completed', 'data': {'object': {
        'id': 'cs_ai_month_1', 'subscription': sub_obj['id'], 'invoice': None}}}).encode()
    assert client.post('/billing/stripe/webhook', data=completed, headers={'Stripe-Signature': _sign(completed)}).status_code == 200
    assert usage_wallet.report('EXAMPLE')['balance_nano_gbp'] == 0

    for field, wrong_value in [('id', 'in_other'), ('customer', 'cus_unrelated'),
                               ('amount_remaining', 100), ('total', 1200)]:
        original = inv1[field]
        inv1[field] = wrong_value
        with pytest.raises(ValueError, match='monthly_ai_invoice_'):
            subscriptions.sync_invoice('in_aimonth1')
        inv1[field] = original
        assert usage_wallet.report('EXAMPLE')['balance_nano_gbp'] == 0

    # Deliver month 1 invoice.paid twice — must credit £10 exactly once.
    event1 = json.dumps({'id': 'evt_1', 'type': 'invoice.paid', 'data': {'object': {'id': 'in_aimonth1'}}}).encode()
    assert client.post('/billing/stripe/webhook', data=event1, headers={'Stripe-Signature': _sign(event1)}).status_code == 200
    assert client.post('/billing/stripe/webhook', data=event1, headers={'Stripe-Signature': _sign(event1)}).status_code == 200
    assert usage_wallet.report('EXAMPLE')['balance_nano_gbp'] == 1000 * usage_wallet.NANO_PER_PENNY

    # Deliver month 2 renewal invoice.paid — must credit another £10 (£20 total).
    event2 = json.dumps({'id': 'evt_2', 'type': 'invoice.paid', 'data': {'object': {'id': 'in_aimonth2'}}}).encode()
    assert client.post('/billing/stripe/webhook', data=event2, headers={'Stripe-Signature': _sign(event2)}).status_code == 200
    assert usage_wallet.report('EXAMPLE')['balance_nano_gbp'] == 2000 * usage_wallet.NANO_PER_PENNY

    budget = client.get('/billing/ai-budget').json
    assert budget['monthly_schedule']['enabled'] is True
    assert budget['monthly_schedule']['pack_id'] == 'gbp_10'
    assert budget['monthly_schedule']['credit_pence'] == 1000
    assert budget['monthly_schedule']['cancel_at_end'] is False

    sub_report = client.get('/billing/subscription').json
    assert budget['monthly_schedule']['next_due'] == now + 30 * 86400
    assert {i['id'] for i in sub_report['invoices'] if i['kind'] == 'ai_monthly'} == {inv1['id'], inv2['id']}
    assert sub_report['monthly_ai_schedule']['enabled'] is True
    assert sub_report['monthly_ai_schedule']['credit_pence'] == 1000


def test_monthly_ai_schedule_blocks_spoofed_pack_and_subtotal_mismatch(client, stripe_mock):
    _login(client, role='business_owner')
    stripe_mock.return_value = {
        'id': 'cs_ai_spoof',
        'url': 'https://checkout.stripe.com/c/pay/ai_spoof',
        'expires_at': int(time.time()) + 3600,
    }
    resp = client.post('/billing/ai-budget/schedule', json={'pack_id': 'gbp_10'})
    assert resp.status_code == 200
    ref = stripe_mock.call_args.args[2]['metadata[billing_ref]']
    now = int(time.time())

    # Attempt 1: Spoofed metadata ai_pack_id=gbp_50 when server bound gbp_10.
    stripe_mock.side_effect = lambda m, p, *a, **k: {
        'id': 'sub_spoof',
        'customer': 'cus_1',
        'status': 'active',
        'livemode': False,
        'cancel_at_period_end': False,
        'metadata': {'tenant': 'EXAMPLE', 'kind': 'ai_monthly', 'billing_ref': ref, 'ai_pack_id': 'gbp_50'},
        'items': {'data': [{'current_period_end': now + 86400}]},
    }
    with pytest.raises(ValueError, match='unknown_billing_plan'):
        subscriptions.sync_subscription('sub_spoof')

    # Attempt 2: Invoice subtotal (500p) doesn't match bound gbp_10 (1000p).
    def fake_mismatch(m, p, *a, **k):
        if p == '/v1/subscriptions/sub_spoof':
            return {
                'id': 'sub_spoof',
                'customer': 'cus_1',
                'status': 'active',
                'livemode': False,
                'cancel_at_period_end': False,
                'metadata': {'tenant': 'EXAMPLE', 'kind': 'ai_monthly', 'billing_ref': ref, 'ai_pack_id': 'gbp_10'},
                'items': {'data': [{'current_period_end': now + 86400}]},
            }
        return {
            'id': 'in_mismatch', 'customer': 'cus_1',
            'currency': 'gbp',
            'livemode': False,
            'status': 'paid',
            'created': now,
            'subtotal_excluding_tax': 500,
            'total': 500,
            'amount_paid': 500,
            'amount_remaining': 0,
            'subscription': 'sub_spoof',
            'lines': {'data': [{'description': 'V7 monthly scheduled AI processing credit', 'amount': 500}]},
        }

    stripe_mock.side_effect = fake_mismatch
    with pytest.raises(ValueError, match='monthly_ai_invoice_amount_mismatch'):
        subscriptions.sync_invoice('in_mismatch')
    assert usage_wallet.report('EXAMPLE')['balance_nano_gbp'] == 0


def test_monthly_ai_schedule_update_cancel_reactivate_and_refund_reconcile(client, stripe_mock):
    _login(client, role='business_owner')
    stripe_mock.return_value = {
        'id': 'cs_ai_manage',
        'url': 'https://checkout.stripe.com/c/pay/ai_manage',
        'expires_at': int(time.time()) + 3600,
    }
    assert client.post('/billing/ai-budget/schedule', json={'pack_id': 'gbp_10'}).status_code == 200
    ref = stripe_mock.call_args.args[2]['metadata[billing_ref]']
    now = int(time.time())
    state = {'pack_id': 'gbp_10', 'cancel_at_period_end': False}

    def fake_stripe(m, p, data=None, **kwargs):
        if m == 'GET' and p == '/v1/subscriptions/sub_manage':
            return {
                'id': 'sub_manage',
                'customer': 'cus_m',
                'status': 'active',
                'livemode': False,
                'cancel_at_period_end': state['cancel_at_period_end'],
                'metadata': {'tenant': 'EXAMPLE', 'kind': 'ai_monthly', 'billing_ref': ref, 'ai_pack_id': state['pack_id']},
                'items': {'data': [{'id': 'si_m', 'current_period_end': now + 86400, 'price': {'product': 'prod_m'}}]},
            }
        if m == 'POST' and p == '/v1/subscriptions/sub_manage':
            if 'cancel_at_period_end' in (data or {}):
                state['cancel_at_period_end'] = data['cancel_at_period_end'] == 'true'
            if 'metadata[ai_pack_id]' in (data or {}):
                state['pack_id'] = data['metadata[ai_pack_id]']
            return {'id': 'sub_manage'}
        if m == 'GET' and p == '/v1/invoices/in_manage1':
            return {
                'id': 'in_manage1', 'customer': 'cus_m',
                'currency': 'gbp',
                'livemode': False,
                'status': 'paid',
                'created': now,
                'subtotal_excluding_tax': 1000,
                'total': 1000,
                'amount_paid': 1000,
                'amount_remaining': 0,
                'parent': {'type': 'subscription_details', 'subscription_details': {'subscription': 'sub_manage',
                    'metadata': {'tenant':'EXAMPLE', 'kind':'ai_monthly','billing_ref':ref,'ai_pack_id':'gbp_10'}}},
                'lines': {'data': [{'description': 'V7 monthly scheduled AI processing credit (£10/month)', 'amount': 1000}]},
            }
        if p == '/v1/invoice_payments':
            if data.get('invoice'):
                assert data['invoice'] == 'in_manage1'
                allocation = _allocation({'id': 'in_manage1'}, state.get('refunded', 0))
            else:
                assert data['payment[payment_intent]'] == 'pi_manage1'
                allocation = {'invoice': 'in_manage1', 'payment': {'type':'payment_intent', 'payment_intent':'pi_manage1'}}
            return {'data': [allocation], 'has_more': False}
        if m == 'GET' and p == '/v1/charges/ch_manage1':
            return {
                'id': 'ch_manage1',
                'payment_intent': 'pi_manage1',
                'amount_refunded': 1000,
                'disputed': False,
            }
        if m == 'GET' and p == '/v1/payment_intents/pi_manage1':
            return {
                'id': 'pi_manage1',
                'metadata': {},
            }
        raise AssertionError(f'Unexpected Stripe call: {m} {p}')

    stripe_mock.side_effect = fake_stripe
    subscriptions.sync_invoice('in_manage1')
    assert usage_wallet.report('EXAMPLE')['balance_nano_gbp'] == 1000 * usage_wallet.NANO_PER_PENNY

    # Cancel renewal at period end.
    cancelled = client.post('/billing/ai-budget/schedule/cancel', json={})
    assert cancelled.status_code == 200
    assert cancelled.json['schedule']['cancel_at_end'] is True

    assert usage_wallet.report('EXAMPLE')['balance_nano_gbp'] == 1000 * usage_wallet.NANO_PER_PENNY

    # Reactivate renewal.
    resumed = client.post('/billing/ai-budget/schedule/reactivate', json={})
    assert resumed.status_code == 200
    assert resumed.json['schedule']['cancel_at_end'] is False

    # Upgrade schedule from £10/mo to £25/mo without mid-month proration.
    upgraded = client.post('/billing/ai-budget/schedule', json={'pack_id': 'gbp_25'})
    assert upgraded.status_code == 200
    assert upgraded.json['updated'] is True
    assert upgraded.json['schedule']['pack_id'] == 'gbp_25'
    assert upgraded.json['schedule']['credit_pence'] == 2500

    # Refunding the month-1 charge reconciles usage_wallet back to 0.
    state['refunded'] = 250
    refund_evt = json.dumps({'id': 'evt_ref', 'type': 'charge.refunded', 'data': {'object': {'id': 'ch_manage1'}}}).encode()
    assert client.post('/billing/stripe/webhook', data=refund_evt, headers={'Stripe-Signature': _sign(refund_evt)}).status_code == 200
    assert usage_wallet.report('EXAMPLE')['balance_nano_gbp'] == 750 * usage_wallet.NANO_PER_PENNY
    state['refunded'] = 1000
    for _ in range(2):
        assert client.post('/billing/stripe/webhook', data=refund_evt, headers={'Stripe-Signature': _sign(refund_evt)}).status_code == 200
    assert usage_wallet.report('EXAMPLE')['balance_nano_gbp'] == 0


def test_stripe_automatic_tax_opt_in_configures_checkouts_cleanly(client, stripe_mock, monkeypatch):
    monkeypatch.setenv('V7_STRIPE_AUTOMATIC_TAX', 'true')
    monkeypatch.setenv('V7_VAT_REGISTERED', 'true')
    _login(client, role='business_owner')

    # Automatic tax removes the requirement for a manual STRIPE_TAX_RATE_ID.
    assert subscriptions.configured() is True

    stripe_mock.return_value = {
        'id': 'cs_autotax_1',
        'url': 'https://checkout.stripe.com/c/pay/autotax_1',
        'expires_at': int(time.time()) + 3600,
    }
    res = client.post('/billing/checkout', json={'kind': 'platform', 'plan_id': 'starter'})
    assert res.status_code == 200, res.json
    payload = stripe_mock.call_args.args[2]
    assert payload['automatic_tax[enabled]'] == 'true'
    assert payload['billing_address_collection'] == 'required'
    assert payload['tax_id_collection[enabled]'] == 'true'
    assert payload['line_items[0][price_data][product_data][tax_code]'] == plan_catalog.STRIPE_SAAS_TAX_CODE
    assert not any('tax_rates' in key for key in payload)

    # Monthly scheduled AI credit checkout also enables Stripe Automatic Tax + customer_update when customer saved.
    with subscriptions.connection('EXAMPLE') as db:
        db.execute("UPDATE billing_contracts SET customer='cus_existing_1' WHERE tenant='EXAMPLE' AND kind='platform'")
    res_ai = client.post('/billing/ai-budget/schedule', json={'pack_id': 'gbp_10'})
    assert res_ai.status_code == 200, res_ai.json
    ai_payload = stripe_mock.call_args.args[2]
    assert ai_payload['automatic_tax[enabled]'] == 'true'
    assert ai_payload['tax_id_collection[enabled]'] == 'true'
    assert ai_payload['customer'] == 'cus_existing_1'
    assert ai_payload['customer_update[address]'] == 'auto'
    assert ai_payload['customer_update[name]'] == 'auto'
    assert ai_payload['line_items[0][price_data][product_data][tax_code]'] == plan_catalog.STRIPE_SAAS_TAX_CODE
    assert not any('tax_rates' in key for key in ai_payload)


def test_public_pricing_displays_plus_10_ai_credit_for_every_plan(client):
    html = client.get('/pricing').get_data(as_text=True)
    assert '+ £10 / month AI credit' in html
    assert '£109 / month total with scheduled £10 AI credit' in html
    assert '£209 / month total with scheduled £10 AI credit' in html
    assert '£359 / month total with scheduled £10 AI credit' in html
    assert 'monthly scheduled ai credit' in html.lower()
