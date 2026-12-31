"""Trial credit, included monthly credit and existing-contract price protection."""
import time

from service import included_credit, plan_catalog, subscriptions, tenant_access, usage_wallet
from tests.test_subscriptions import identity, stripe as stripe_fixture

stripe = stripe_fixture


def test_catalog_prices_channels_and_included_credit():
    starter = plan_catalog.get_plan('starter')
    business = plan_catalog.get_plan('business')
    scale = plan_catalog.get_plan('scale')
    assert (starter['monthly_pence'], business['monthly_pence'], scale['monthly_pence']) == (7900, 17900, 32900)
    assert starter['channels'] == ('web', 'whatsapp')
    assert starter['staff_takeover'] is False and business['staff_takeover'] is True
    assert (starter['included_ai_credit_pence'], business['included_ai_credit_pence'], scale['included_ai_credit_pence']) == (1000, 1000, 2000)
    assert plan_catalog.accepted_price_pence(starter, 'month') == {7900, 9900}


def test_new_checkout_starts_a_card_required_trial(client, stripe, monkeypatch):
    monkeypatch.setenv('V7_VAT_REGISTERED', 'false')
    identity(client, 'business_owner')
    stripe.return_value = {'id': 'cs_trial', 'url': 'https://checkout.stripe.com/c/pay/trial'}
    response = client.post('/billing/checkout', json={'kind': 'platform', 'plan_id': 'starter'})
    assert response.status_code == 200, response.json
    payload = stripe.call_args.args[2]
    assert payload['line_items[0][price_data][unit_amount]'] == 7900
    assert payload['payment_method_collection'] == 'always'
    assert payload['subscription_data[trial_period_days]'] == '14'
    assert payload['metadata[billing_version]'] == 'tiered_v2'


def test_trial_credit_is_granted_once_and_caps_spend(client):
    tenant_access.register('EXAMPLE')
    subscriptions.select_plan('EXAMPLE', 'starter')
    contract = subscriptions._contract('EXAMPLE', 'platform')
    with subscriptions.connection('EXAMPLE') as db:
        db.execute("UPDATE billing_plan_state SET active_plan='starter' WHERE tenant='EXAMPLE'")
        db.execute("UPDATE billing_contracts SET subscription='sub_trial', status='trialing', next_due=? WHERE tenant='EXAMPLE' AND kind='platform'",
                   (int(time.time()) + 86400,))
        db.execute("INSERT INTO billing_invoices VALUES ('in_trial','EXAMPLE','platform','2026-12',1,NULL,0,0,0,'paid','[]',NULL)")
    first = included_credit.grant_trial('EXAMPLE', 'sub_trial')
    second = included_credit.grant_trial('EXAMPLE', 'sub_trial')
    assert first['ok'] and not first.get('duplicate')
    assert second['ok'] and second.get('duplicate')
    report = usage_wallet.report('EXAMPLE')
    assert report['available_pence'] == 100
    from service import business_applications as applications
    with applications.database('EXAMPLE', write=True) as db:
        applications.schema(db)
        applications._execute(db, 'INSERT INTO business_applications (tenant,status,revision,details,contact_email,policy_version,created,updated) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING',
                              ('EXAMPLE', 'APPROVED', 1, '{}', 'owner@example.test', 'draft-2', 1, 1))
        applications._execute(db, "UPDATE business_applications SET status='APPROVED' WHERE tenant=?", ('EXAMPLE',))
    activation = tenant_access.activation('EXAMPLE')
    assert activation['active'] is True and activation['status'] == 'trialing'
    assert activation['trial_ends'] == activation['first_charge_at']
    assert included_credit.purchases_blocked('EXAMPLE')
    with usage_wallet._connection('EXAMPLE', write=True) as db:
        assert included_credit.spend_ceiling_nano(db, 'EXAMPLE', 500 * usage_wallet.NANO_PER_PENNY) == 100 * usage_wallet.NANO_PER_PENNY
    assert contract['ref']


def test_paid_period_grants_included_credit_once_and_does_not_roll_over(client):
    subscriptions.select_plan('EXAMPLE', 'starter')
    with subscriptions.connection('EXAMPLE') as db:
        db.execute("UPDATE billing_plan_state SET active_plan='starter' WHERE tenant='EXAMPLE'")
        db.execute("UPDATE billing_contracts SET subscription='sub_paid', status='active', next_due=? WHERE tenant='EXAMPLE' AND kind='platform'",
                   (int(time.time()) + 86400,))
    plan = plan_catalog.get_plan('starter')
    invoice = {'id': 'in_paid_one', 'status': 'paid', 'amount_paid': 7900, 'period_start': 100, 'created': 100}
    first = included_credit.grant_paid_period('EXAMPLE', invoice, plan, 'sub_paid')
    again = included_credit.grant_paid_period('EXAMPLE', invoice, plan, 'sub_paid')
    assert first['credited_pence'] == 1000 and again.get('duplicate')
    usage_wallet.apply_payment('EXAMPLE', 'topup-1', 'pi_topup', 500, 500)
    second = {'id': 'in_paid_two', 'status': 'paid', 'amount_paid': 7900, 'period_start': 200, 'created': 200}
    included_credit.grant_paid_period('EXAMPLE', second, plan, 'sub_paid')
    after = usage_wallet.report('EXAMPLE')
    # Unused included credit from the previous period expired; purchased £5 remains plus the new £10.
    assert after['available_pence'] == 1500
    assert included_credit.snapshot('EXAMPLE')['included_remaining_pence'] == 1000


def test_existing_paid_period_is_caught_up_without_changing_the_invoice(client):
    subscriptions.select_plan('EXAMPLE', 'starter')
    subscriptions._contract('EXAMPLE', 'platform')
    with subscriptions.connection('EXAMPLE') as db:
        db.execute("UPDATE billing_plan_state SET active_plan='starter' WHERE tenant='EXAMPLE'")
        db.execute("UPDATE billing_contracts SET subscription='sub_existing', status='active', next_due=? WHERE tenant='EXAMPLE' AND kind='platform'",
                   (int(time.time()) + 86400,))
        db.execute("INSERT INTO billing_invoices VALUES ('in_existing','EXAMPLE','platform','2026-12',1,NULL,9900,9900,0,'paid','[]',NULL)")
    included_credit.catch_up_billing_credit('EXAMPLE')
    included_credit.catch_up_billing_credit('EXAMPLE')
    report = usage_wallet.report('EXAMPLE')
    assert report['available_pence'] == 1000
    assert included_credit.snapshot('EXAMPLE')['included_remaining_pence'] == 1000


def test_repeat_trial_is_refused_after_a_subscription_existed(client):
    subscriptions.select_plan('EXAMPLE', 'starter')
    included_credit.grant_trial('EXAMPLE', 'sub_once')
    with subscriptions.connection('EXAMPLE') as db:
        db.execute("UPDATE billing_contracts SET subscription='sub_once', status='canceled' WHERE tenant='EXAMPLE' AND kind='platform'")
    assert not included_credit.trial_eligible('EXAMPLE')


def test_new_business_is_trial_eligible_and_schema_ready_uses_keywords(client):
    subscriptions.select_plan('EXAMPLE', 'starter')
    assert included_credit.schema_ready(tenant='EXAMPLE')
    with subscriptions.connection('EXAMPLE') as db:
        assert included_credit.schema_ready(db=db)
        assert included_credit.ensure_schema(db)
    assert included_credit.trial_eligible('EXAMPLE')


def test_trial_usage_is_consumed_before_purchased_credit(client):
    subscriptions.select_plan('EXAMPLE', 'starter')
    included_credit.grant_trial('EXAMPLE', 'sub_consume')
    charged = 40 * usage_wallet.NANO_PER_PENNY
    with usage_wallet._connection('EXAMPLE', write=True) as db:
        included_credit.consume_usage(db, 'EXAMPLE', charged)
        assert included_credit.spend_ceiling_nano(db, 'EXAMPLE', 500 * usage_wallet.NANO_PER_PENNY) == 60 * usage_wallet.NANO_PER_PENNY
    snapshot = included_credit.snapshot('EXAMPLE')
    assert snapshot['trial_remaining_pence'] == 60
    assert snapshot['trial_active'] is True


def test_checkout_fails_closed_when_included_credit_schema_is_unavailable(client, stripe, monkeypatch):
    monkeypatch.setenv('V7_VAT_REGISTERED', 'false')
    identity(client, 'business_owner')
    monkeypatch.setattr(included_credit, 'schema_ready', lambda **kwargs: False)
    stripe.return_value = {'id': 'cs_blocked', 'url': 'https://checkout.stripe.com/c/pay/blocked'}
    response = client.post('/billing/checkout', json={'kind': 'platform', 'plan_id': 'starter'})
    assert response.status_code == 400
    assert response.json['error'] == 'trial_billing_unavailable'
    assert not any(call.args[1] == '/v1/checkout/sessions' for call in stripe.call_args_list)
    contract = subscriptions._existing_contract('EXAMPLE', 'platform') or {}
    assert not contract.get('subscription')
