"""Included AI credit and trial billing on native restricted PostgreSQL."""
import logging
import secrets
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

from service import included_credit, plan_catalog, session_store, subscriptions, usage_wallet
from service.storage_readiness import validate_postgres_storage


_MIGRATION = (
    Path(__file__).resolve().parents[1]
    / 'supabase/migrations/20261231120000_included_ai_credit_and_trial.sql'
)


@pytest.fixture
def stripe_plan_provider(pg_runtime, monkeypatch):
    monkeypatch.setenv('BILLING_PROVIDER', 'stripe')
    monkeypatch.setenv('STRIPE_API_KEY', 'native-test-placeholder')
    monkeypatch.setenv('STRIPE_WEBHOOK_SECRET', 'native-test-placeholder')
    monkeypatch.setenv('STRIPE_TAX_RATE_ID', 'txr_native')
    monkeypatch.setenv('V7_VAT_REGISTERED', 'false')
    provider = Mock()
    provider.provider = 'stripe'
    provider.api_key = 'native-test-placeholder'
    provider.webhook_secret = 'native-test-placeholder'

    def request(method, path, data=None, **kwargs):
        if path == '/v1/tax_rates/txr_native':
            return {'active': True, 'inclusive': False, 'percentage': 20}
        if method == 'POST' and path == '/v1/checkout/sessions':
            return {'id': 'cs_' + secrets.token_hex(8), 'url': 'https://checkout.stripe.com/c/pay/native',
                    'expires_at': int(time.time()) + 3600}
        raise AssertionError('Unexpected provider operation')

    provider.stripe_request.side_effect = request
    monkeypatch.setattr(subscriptions, 'client', lambda: provider)
    return provider


def _restore_included_credit_tables(admin):
    admin.execute('DROP TABLE IF EXISTS v7_private.billing_included_grants CASCADE')
    admin.execute('DROP TABLE IF EXISTS v7_private.billing_included_credit CASCADE')
    admin.execute(_MIGRATION.read_text(encoding='utf-8-sig'), prepare=False)


def test_native_schema_ready_accepts_an_open_connection(pg_runtime):
    tenant = pg_runtime['tenant']
    assert included_credit.schema_ready(tenant=tenant)
    with subscriptions.connection(tenant) as db:
        # The production bug passed this connection as the tenant argument.
        assert included_credit.schema_ready(db=db)
        assert included_credit.ensure_schema(db)
    assert included_credit.trial_eligible(tenant)


def test_native_trial_grant_caps_spend_and_consumes_usage(pg_runtime):
    tenant = pg_runtime['tenant']
    subscriptions.select_plan(tenant, 'starter')
    subscriptions._contract(tenant, 'platform')
    with subscriptions.connection(tenant) as db:
        db.execute("UPDATE billing_plan_state SET active_plan='starter' WHERE tenant=?", (tenant,))
        db.execute(
            "UPDATE billing_contracts SET subscription='sub_trial', status='trialing', next_due=? "
            "WHERE tenant=? AND kind='platform'",
            (int(time.time()) + 86400, tenant),
        )
    granted = included_credit.grant_trial(tenant, 'sub_trial')
    again = included_credit.grant_trial(tenant, 'sub_trial')
    assert granted['ok'] and not granted.get('duplicate')
    assert again['ok'] and again.get('duplicate')
    assert usage_wallet.report(tenant)['available_pence'] == 100
    charged = 25 * usage_wallet.NANO_PER_PENNY
    with usage_wallet._connection(tenant, write=True) as db:
        assert included_credit.spend_ceiling_nano(db, tenant, 500 * usage_wallet.NANO_PER_PENNY) == 100 * usage_wallet.NANO_PER_PENNY
        included_credit.consume_usage(db, tenant, charged)
        assert included_credit.spend_ceiling_nano(db, tenant, 500 * usage_wallet.NANO_PER_PENNY) == 75 * usage_wallet.NANO_PER_PENNY
    snapshot = included_credit.snapshot(tenant)
    assert snapshot['ready'] is True
    assert snapshot['trial_active'] is True
    assert snapshot['trial_remaining_pence'] == 75
    assert included_credit.trial_eligible(tenant) is False
    assert included_credit.snapshot(pg_runtime['other'])['trial_remaining_pence'] == 0


def test_native_paid_period_grants_included_credit_once(pg_runtime):
    tenant = pg_runtime['tenant']
    subscriptions.select_plan(tenant, 'starter')
    subscriptions._contract(tenant, 'platform')
    with subscriptions.connection(tenant) as db:
        db.execute("UPDATE billing_plan_state SET active_plan='starter' WHERE tenant=?", (tenant,))
        db.execute(
            "UPDATE billing_contracts SET subscription='sub_paid', status='active', next_due=? "
            "WHERE tenant=? AND kind='platform'",
            (int(time.time()) + 86400, tenant),
        )
    plan = plan_catalog.get_plan('starter')
    invoice = {'id': 'in_paid_one', 'status': 'paid', 'amount_paid': 7900, 'period_start': 100, 'created': 100}
    first = included_credit.grant_paid_period(tenant, invoice, plan, 'sub_paid')
    again = included_credit.grant_paid_period(tenant, invoice, plan, 'sub_paid')
    assert first['credited_pence'] == 1000 and again.get('duplicate')
    assert usage_wallet.report(tenant)['available_pence'] == 1000
    assert included_credit.snapshot(tenant)['included_remaining_pence'] == 1000
    charged = 200 * usage_wallet.NANO_PER_PENNY
    with usage_wallet._connection(tenant, write=True) as db:
        included_credit.consume_usage(db, tenant, charged)
    assert included_credit.snapshot(tenant)['included_remaining_pence'] == 800


def test_native_checkout_starts_a_trial_when_schema_is_ready(pg_runtime, stripe_plan_provider):
    tenant = pg_runtime['tenant']
    result = subscriptions.checkout(tenant, 'native@example.test', 'platform', 'https://example.test', plan_id='starter')
    assert result['url'].startswith('https://checkout.stripe.com/')
    body = stripe_plan_provider.stripe_request.call_args.args[2]
    assert body['subscription_data[trial_period_days]'] == str(plan_catalog.TRIAL_DAYS)
    assert body['payment_method_collection'] == 'always'
    assert body['metadata[trial]'] == '1'
    contract = subscriptions._contract(tenant, 'platform')
    assert not contract.get('subscription')


def test_native_startup_and_checkout_fail_closed_without_included_credit_tables(
        pg_runtime, stripe_plan_provider, caplog):
    tenant = pg_runtime['tenant']
    admin = pg_runtime['admin']
    dropped = False
    try:
        admin.execute('DROP TABLE IF EXISTS v7_private.billing_included_grants CASCADE')
        admin.execute('DROP TABLE IF EXISTS v7_private.billing_included_credit CASCADE')
        dropped = True
        with caplog.at_level(logging.ERROR, logger='service.storage_readiness'):
            validate_postgres_storage(tenant)
        assert 'billing_included_credit' in caplog.text
        assert 'trial_billing_unavailable' in caplog.text
        from app import create_app
        app = create_app({
            'TESTING': True, 'BUSINESS_KEY': tenant, 'MODE': 'V7',
            'SECRET_KEY': 'native-included-credit-secret-with-32-chars',
        })
        assert app.test_client().get('/health').status_code == 200
        assert included_credit.schema_ready(tenant=tenant) is False
        with subscriptions.connection(tenant) as db:
            assert included_credit.ensure_schema(db) is False
        assert included_credit.trial_eligible(tenant) is False
        with pytest.raises(ValueError, match='^trial_billing_unavailable$'):
            subscriptions.checkout(tenant, 'native@example.test', 'platform', 'https://example.test', plan_id='starter')
        checkout_calls = [
            call for call in stripe_plan_provider.stripe_request.call_args_list
            if call.args[1] == '/v1/checkout/sessions'
        ]
        assert checkout_calls == []
        contract = subscriptions._existing_contract(tenant, 'platform') or {}
        assert not contract.get('subscription')
        assert contract.get('status') in {None, 'not_started'}
        with session_store.postgres_connection(tenant) as db:
            assert db.execute(
                "SELECT to_regclass('v7_private.billing_included_credit')"
            ).fetchone()[0] is None
    finally:
        if dropped:
            _restore_included_credit_tables(admin)
        validate_postgres_storage(tenant)
        assert included_credit.schema_ready(tenant=tenant)
