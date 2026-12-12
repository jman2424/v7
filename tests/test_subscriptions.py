import hashlib
import hmac
import json
import time
from unittest.mock import Mock

import pytest
from connectors.billing import BillingClient
from service import subscriptions
from tests.conftest import set_test_identity


def identity(client, role='platform_admin', tenant='EXAMPLE'):
    with client.session_transaction() as state:
        set_test_identity(client,state,{'id':'billing-test','roles':[role],'tenant':tenant})


@pytest.fixture
def stripe(monkeypatch):
    monkeypatch.setenv('V7_VAT_REGISTERED','true')
    monkeypatch.setenv('BILLING_PROVIDER','stripe')
    monkeypatch.setenv('STRIPE_API_KEY','test-api-key-not-real')
    monkeypatch.setenv('STRIPE_WEBHOOK_SECRET','test-webhook-secret-not-real')
    monkeypatch.setenv('STRIPE_TAX_RATE_ID','txr_test')
    request = Mock()
    monkeypatch.setattr(BillingClient,'stripe_request',request)
    return request


def signature(body):
    ts=str(int(time.time()))
    return 't='+ts+',v1='+hmac.new(b'test-webhook-secret-not-real',ts.encode()+b'.'+body,hashlib.sha256).hexdigest()


@pytest.mark.parametrize('kind',['platform','implementation'])
def test_unregistered_checkout_never_attaches_a_vat_rate(client,stripe,monkeypatch,kind):
    monkeypatch.setenv('V7_VAT_REGISTERED','false')
    monkeypatch.delenv('STRIPE_TAX_RATE_ID')
    identity(client,'business_owner')
    stripe.return_value={'id':'cs_no_vat','url':'https://checkout.stripe.com/c/pay/no-vat'}
    response=client.post('/billing/checkout',json={'kind':kind,'plan_id':'starter'})
    assert response.status_code==200, response.json
    stripe.assert_called_once()
    payload=stripe.call_args.args[2]
    assert not any('tax_rates' in key for key in payload)
    assert payload['automatic_tax[enabled]']=='false'
    assert payload['line_items[0][price_data][unit_amount]']==(9900 if kind=='platform' else 10000)
    assert client.get('/billing/subscription').json['vat_percent']==0


def test_production_subscriptions_reject_test_keys_before_checkout(client,stripe,monkeypatch):
    monkeypatch.setattr(subscriptions,'_live_payments_required',lambda:True)
    identity(client,'business_owner')
    assert not subscriptions.configured()
    assert client.post('/billing/checkout',json={'kind':'platform','plan_id':'starter'}).status_code==400
    stripe.assert_not_called()


@pytest.mark.parametrize('kind',['subscription','invoice'])
def test_test_provider_objects_cannot_activate_a_production_company(client,stripe,monkeypatch,kind):
    monkeypatch.setenv('STRIPE_API_KEY','sk_live_synthetic_test_only')
    monkeypatch.setattr(subscriptions,'_live_payments_required',lambda:True)
    stripe.return_value={'livemode':False}
    with pytest.raises(ValueError,match='stripe_live_payments_required'):
        (subscriptions.sync_subscription if kind=='subscription' else subscriptions.sync_invoice)('sub_test' if kind=='subscription' else 'in_test')
    assert subscriptions._contract('EXAMPLE','platform')['status']=='not_started'


def test_owner_billing_is_private_and_only_platform_lists_companies(client):
    assert client.get('/billing/subscription').status_code==401
    identity(client,'business_owner')
    assert client.get('/billing/subscription').status_code==200
    assert client.get('/billing/subscription?tenant=OTHER').status_code==403
    assert client.get('/billing/companies').status_code==403
    assert client.post('/billing/api-charge',json={'month':'2025-01','amount_pence':100}).status_code==403
    assert client.post('/billing/whatsapp?tenant=OTHER',json={'enabled':False}).status_code==403
    identity(client,'business_staff')
    assert client.get('/billing/subscription').status_code==403
    identity(client)
    report=client.get('/billing/companies').json
    assert report['companies'][0]['key']=='EXAMPLE'
    assert report['companies'][0]['contracts']==[]


def test_monthly_checkout_is_server_owned_and_excludes_implementation_and_addons(client,stripe):
    stripe.side_effect=[{'active':True,'inclusive':False,'percentage':20}, {'id':'cs_test_checkout','url':'https://checkout.stripe.com/c/pay/example','expires_at':int(time.time())+3600}]
    identity(client,'business_owner')
    response=client.post('/billing/checkout',json={'kind':'platform','amount':1,'tenant':'OTHER'})
    assert response.status_code==200
    args=stripe.call_args.args
    assert args[:2]==('POST','/v1/checkout/sessions')
    body=args[2]
    assert body['managed_payments[enabled]']=='false'
    assert body['metadata[tenant]']=='EXAMPLE'
    assert body['success_url'].endswith('/console/subscription?tenant=EXAMPLE&payment=processing')
    assert body['cancel_url'].endswith('/console/subscription?tenant=EXAMPLE')
    assert body['line_items[0][price_data][unit_amount]']==9900
    assert body['subscription_data[metadata][plan_id]']=='starter'
    assert not any(key.startswith('line_items[1]') for key in body)
    assert body['mode']=='subscription'
    assert body['line_items[0][price_data][recurring][interval]']=='month'
    assert 'line_items[1][price_data][recurring][interval]' not in body
    assert body['line_items[0][tax_rates][0]']=='txr_test'
    assert body['subscription_data[metadata][billing_ref]']
    assert client.get('/billing/subscription').json['totals']['paid']==0


def test_implementation_has_one_time_checkout_and_separate_paid_invoice(client,stripe):
    stripe.side_effect=[{'active':True,'inclusive':False,'percentage':20}, {'id':'cs_test_setup','url':'https://checkout.stripe.com/c/pay/setup'}]
    identity(client,'business_owner')
    assert client.post('/billing/checkout',json={'kind':'implementation','amount':1}).status_code==200
    body=stripe.call_args.args[2]
    assert body['mode']=='payment'
    assert body['line_items[0][price_data][unit_amount]']==10000
    assert not any('recurring' in key or key.startswith('subscription_data') for key in body)
    assert body['invoice_creation[enabled]']=='true'
    assert body['customer_creation']=='always'
    ref=body['invoice_creation[invoice_data][metadata][billing_ref]']
    invoice={'id':'in_setup','currency':'gbp','created':int(time.time()),'customer':'cus_setup',
             'metadata':{'tenant':'EXAMPLE','kind':'implementation','billing_ref':ref,'plan_id':'starter'},
             'total':17880,'amount_paid':17880,'amount_remaining':0,'status':'paid','lines':{'data':[]}}
    stripe.side_effect=None
    stripe.return_value=invoice
    event=json.dumps({'type':'invoice.paid','data':{'object':{'id':'in_setup'}}}).encode()
    for _ in range(2):
        assert client.post('/billing/stripe/webhook',data=event,headers={'Stripe-Signature':signature(event)},content_type='application/json').status_code==200
    report=client.get('/billing/subscription').json
    assert report['totals']['paid']==17880
    assert report['invoices'][0]['kind']=='implementation'
    assert subscriptions._contract('EXAMPLE','platform')['implementation_paid']==1
    assert subscriptions._contract('EXAMPLE','implementation')['status']=='paid'
    stripe.reset_mock()
    response=client.post('/billing/checkout',json={'kind':'implementation'})
    assert response.status_code==400
    assert response.json['error']=='implementation_already_paid'
    stripe.assert_not_called()
    stripe.side_effect=[{'active':True,'inclusive':False,'percentage':20}, {'id':'cs_test_plan','url':'https://checkout.stripe.com/c/pay/plan'}]
    assert client.post('/billing/checkout',json={'kind':'platform'}).status_code==200
    assert stripe.call_args.args[2]['customer']=='cus_setup'
    assert not any(key.startswith('line_items[1]') for key in stripe.call_args.args[2])


def test_old_open_combined_checkout_is_expired_before_new_monthly_checkout(client,stripe):
    contract=subscriptions._contract('EXAMPLE','platform')
    with subscriptions.connection() as db:
        db.execute("UPDATE billing_contracts SET checkout='cs_old' WHERE ref=?",(contract['ref'],))
    stripe.side_effect=[{'active':True,'inclusive':False,'percentage':20},
                        {'status':'open','url':'https://checkout.stripe.com/c/pay/old'},
                        {'status':'expired'}, {'id':'cs_new','url':'https://checkout.stripe.com/c/pay/new'}]
    identity(client,'business_owner')
    assert client.post('/billing/checkout',json={'kind':'platform'}).status_code==200
    assert stripe.call_args_list[2].args[:2]==('POST','/v1/checkout/sessions/cs_old/expire')
    assert stripe.call_args.args[2]['metadata[billing_ref]']!=contract['ref']
    assert not any(key.startswith('line_items[1]') for key in stripe.call_args.args[2])


def test_new_monthly_invoice_does_not_mark_implementation_paid(client,stripe):
    contract=subscriptions._contract('EXAMPLE','platform')
    sub={'metadata':{'tenant':'EXAMPLE','kind':'platform','billing_ref':contract['ref']},'status':'active','items':{'data':[]}}
    invoice={'id':'in_monthly','currency':'gbp','created':int(time.time()),'subscription':'sub_new','total':48000,'amount_paid':48000,'amount_remaining':0,'status':'paid','billing_reason':'subscription_create','lines':{'data':[{'description':'V7 monthly subscription','amount':40000}]}}
    stripe.side_effect=lambda method,path,*a,**k: invoice if path.startswith('/v1/invoices/') else sub
    subscriptions.sync_invoice('in_monthly')
    assert subscriptions._contract('EXAMPLE','platform')['implementation_paid']==0


def test_optional_whatsapp_checkout_requires_platform_and_charges_only_addon(client,stripe):
    identity(client,'business_owner')
    assert client.post('/billing/checkout',json={'kind':'whatsapp'}).status_code==400
    stripe.assert_not_called()
    with subscriptions.connection() as db:
        db.execute("UPDATE billing_contracts SET status='active' WHERE tenant='EXAMPLE' AND kind='platform'")
    stripe.side_effect=[{'active':True,'inclusive':False,'percentage':20}, {'id':'cs_wa','url':'https://checkout.stripe.com/c/pay/wa'}]
    assert client.post('/billing/checkout',json={'kind':'whatsapp'}).status_code==200
    body=stripe.call_args.args[2]
    assert body['mode']=='subscription'
    assert body['line_items[0][price_data][unit_amount]']==20000
    assert body['line_items[0][price_data][recurring][interval]']=='month'
    assert not any(key.startswith('line_items[1]') for key in body)


def test_bad_or_missing_stripe_signature_fails_closed(client,monkeypatch):
    monkeypatch.delenv('STRIPE_WEBHOOK_SECRET',raising=False)
    assert client.post('/billing/stripe/webhook',json={}).status_code==403
    monkeypatch.setenv('STRIPE_WEBHOOK_SECRET','test-webhook-secret-not-real')
    assert client.post('/billing/stripe/webhook',json={},headers={'Stripe-Signature':'t=1,v1=wrong'}).status_code==403
    connector=BillingClient.from_env()
    body=b'{}'
    assert connector.verify_webhook({'Stripe-Signature':signature(body)+',v1=oldkey'},body)
    assert not connector.verify_webhook({'Stripe-Signature':signature(body)},b'{"changed":true}')
    assert not connector.verify_webhook({'Stripe-Signature':'t=nan,v1=wrong'},body)


def test_verified_invoice_is_idempotent_and_totals_do_not_double_count(client,stripe):
    contract=subscriptions._contract('EXAMPLE','platform')
    sub={'metadata':{'tenant':'EXAMPLE','kind':'platform','billing_ref':contract['ref']},'customer':'cus_test','status':'active','items':{'data':[{'current_period_end':int(time.time())+86400}]}}
    invoice={'id':'in_test','currency':'gbp','created':int(time.time()),'parent':{'subscription_details':{'subscription':'sub_test'}},'total':72000,'amount_paid':72000,'amount_remaining':0,'status':'paid','billing_reason':'subscription_create','lines':{'data':[{'description':'V7 subscription','amount':40000},{'description':'V7 implementation','amount':20000}]}}
    stripe.side_effect=lambda method,path,*a,**k: invoice if path.startswith('/v1/invoices/') else sub
    body=json.dumps({'type':'invoice.paid','data':{'object':{'id':'in_test'}}}).encode()
    for _ in range(2):
        assert client.post('/billing/stripe/webhook',data=body,content_type='application/json',headers={'Stripe-Signature':signature(body)}).status_code==200
    identity(client)
    report=client.get('/billing/subscription').json
    assert report['totals']=={'paid':72000,'due':0,'approved_api_due':0}
    assert len(report['invoices'])==1
    assert report['contracts'][0]['implementation_paid']==1
    invoice.update(status='open',amount_paid=0,amount_remaining=72000)
    subscriptions.sync_invoice('in_test')
    assert client.get('/billing/subscription').json['totals']=={'paid':72000,'due':0,'approved_api_due':0}


def test_new_api_charge_approvals_cannot_duplicate_prepaid_processing_charges(client):
    identity(client)
    assert client.post('/billing/api-charge',json={'month':'2099-01','amount_pence':100}).status_code==400
    assert client.post('/billing/api-charge',json={'month':'2025-01','amount_pence':True}).status_code==400
    response = client.post('/billing/api-charge',json={'month':'2025-01','amount_pence':100})
    assert response.status_code==400
    assert response.json['error']=='prepaid_usage_requires_topup'


def test_previously_approved_historic_api_charge_remains_payable(client,stripe):
    with subscriptions.connection('EXAMPLE') as db:
        db.execute('INSERT INTO billing_api_charges (tenant,month,amount,ref) VALUES (?,?,?,?)',
                   ('EXAMPLE','2025-01',100,'historic_api_ref'))
    stripe.side_effect=[{'active':True,'inclusive':False,'percentage':20},
                        {'id':'cs_historic','url':'https://checkout.stripe.com/c/pay/historic'}]
    identity(client,'business_owner')
    response=client.post('/billing/checkout',json={'kind':'api','month':'2025-01'})
    assert response.status_code==200, response.json
    assert stripe.call_args.args[2]['mode']=='payment'
    assert stripe.call_args.args[2]['line_items[0][price_data][unit_amount]']==100


def test_whatsapp_deactivation_stops_agent_before_it_runs(client,stripe,monkeypatch):
    contract=subscriptions._contract('EXAMPLE','whatsapp')
    with subscriptions.connection() as db:
        db.execute("UPDATE billing_contracts SET subscription='sub_test',status='active',next_due=? WHERE ref=?",(int(time.time())+86400,contract['ref']))
    stripe.return_value={'metadata':{'tenant':'EXAMPLE','kind':'whatsapp','billing_ref':contract['ref']},'customer':'cus_test','status':'active','cancel_at_period_end':True,'items':{'data':[{'current_period_end':int(time.time())+86400}]}}
    identity(client,'business_owner')
    assert client.post('/billing/whatsapp',json={'enabled':False}).status_code==200
    assert stripe.call_args_list[0].args[2]=={'cancel_at_period_end':'true'}
    assert not subscriptions.whatsapp_enabled('EXAMPLE')
    from routes import whatsapp_routes
    handler=Mock()
    monkeypatch.setattr(whatsapp_routes,'_reply',handler)
    assert whatsapp_routes._process(client.application.container,{},'cloud')==''
    handler.assert_not_called()


def test_csrf_cannot_be_skipped_for_checkout(client):
    identity(client,'business_owner')
    assert client.post('/billing/checkout',json={'kind':'platform'},headers={'X-CSRF-Token':'wrong'}).status_code==403

@pytest.fixture
def private_discount(monkeypatch):
    code = 'PRIVATE-TEST-DISCOUNT'
    monkeypatch.setattr(subscriptions,'_PLATFORM_DISCOUNT_DIGEST',hashlib.sha256(code.encode()).hexdigest())
    return code


def discount_stripe(method,path,data=None,**kwargs):
    if path.startswith('/v1/tax_rates/'):
        return {'active':True,'inclusive':False,'percentage':20}
    if path == '/v1/coupons':
        return {'id':'coupon_test','percent_off':50,'duration':'forever','valid':True}
    if path == '/v1/checkout/sessions':
        return {'id':'cs_discount','url':'https://checkout.stripe.com/c/pay/discount'}
    raise AssertionError('Unexpected Stripe request: '+path)


def test_discount_is_saved_and_applies_to_implementation_and_every_platform_renewal(client,stripe,private_discount):
    identity(client,'business_owner')
    response = client.post('/billing/discount',json={'code':private_discount.lower()})
    assert response.status_code == 200
    assert response.json == {'ok':True,'discount_percent':50}
    stripe.assert_not_called()
    stripe.side_effect = discount_stripe
    for kind in ['implementation','platform']:
        response = client.post('/billing/checkout',json={'kind':kind})
        assert response.status_code == 200, response.json
        body = stripe.call_args.args[2]
        assert body['discounts[0][coupon]'] == 'coupon_test'
        assert body['line_items[0][price_data][unit_amount]'] == (9900 if kind=='platform' else 10000)
        assert body['mode'] == ('payment' if kind=='implementation' else 'subscription')
        assert private_discount not in json.dumps(body)
        coupon = [call for call in stripe.call_args_list if call.args[1]=='/v1/coupons'][-1]
        assert coupon.args[2]['percent_off'] == 50
        assert coupon.args[2]['duration'] == 'forever'
    report = client.get('/billing/subscription').json
    assert report['discount_percent'] == 50
    assert private_discount not in json.dumps(report)
    assert subscriptions.saved_campaign('OTHER') == ''


def test_discount_rejects_invalid_codes_staff_and_other_tenants(client,stripe,private_discount):
    identity(client,'business_owner')
    for code in ['WRONG',None,{},'', 'x'*101]:
        assert client.post('/billing/discount',json={'code':code}).status_code == 400
    assert client.post('/billing/discount?tenant=OTHER',json={'code':private_discount}).status_code == 403
    identity(client,'business_staff')
    assert client.post('/billing/discount',json={'code':private_discount}).status_code == 403
    stripe.assert_not_called()
    assert subscriptions.saved_campaign('EXAMPLE') == ''


def test_discount_updates_existing_subscription_without_proration(client,stripe,private_discount):
    identity(client,'business_owner')
    contract = subscriptions._contract('EXAMPLE','platform')
    with subscriptions.connection() as db:
        db.execute("UPDATE billing_contracts SET subscription='sub_test',status='active' WHERE tenant='EXAMPLE' AND kind='platform'")
    metadata = {'tenant':'EXAMPLE','kind':'platform','billing_ref':contract['ref']}
    def response(method,path,data=None,**kwargs):
        if path == '/v1/subscriptions/sub_test':
            return {'id':'sub_test','status':'active','customer':'cus_test','metadata':{**metadata,**({'discount_campaign':subscriptions._PLATFORM_CAMPAIGN} if method=='POST' else {})}}
        return discount_stripe(method,path,data,**kwargs)
    stripe.side_effect = response
    assert client.post('/billing/discount',json={'code':private_discount}).status_code == 200
    update = stripe.call_args.args
    assert update[:2] == ('POST','/v1/subscriptions/sub_test')
    assert update[2]['proration_behavior'] == 'none'
    assert update[2]['discounts[0][coupon]'] == 'coupon_test'
    assert subscriptions.saved_campaign('EXAMPLE')


@pytest.mark.parametrize('kind',['platform','implementation'])
def test_saved_discount_replaces_open_full_price_checkout(client,stripe,private_discount,kind):
    identity(client,'business_owner')
    assert client.post('/billing/discount',json={'code':private_discount}).status_code == 200
    subscriptions._contract('EXAMPLE',kind)
    with subscriptions.connection() as db:
        db.execute("UPDATE billing_contracts SET checkout='cs_old' WHERE tenant='EXAMPLE' AND kind=?",(kind,))
    def response(method,path,data=None,**kwargs):
        if path == '/v1/checkout/sessions/cs_old':
            return {'status':'open','metadata':{'billing_version':'separate_implementation'},'url':'https://checkout.stripe.com/c/pay/old'}
        if path.endswith('/expire'): return {'status':'expired'}
        return discount_stripe(method,path,data,**kwargs)
    stripe.side_effect = response
    assert client.post('/billing/checkout',json={'kind':kind}).status_code == 200
    assert any(call.args[:2]==('POST','/v1/checkout/sessions/cs_old/expire') for call in stripe.call_args_list)
    assert stripe.call_args.args[2]['discounts[0][coupon]'] == 'coupon_test'


def test_discount_does_not_extend_to_whatsapp_or_invalid_stripe_coupon(client,stripe,private_discount):
    identity(client,'business_owner')
    assert client.post('/billing/discount',json={'code':private_discount}).status_code == 200
    with subscriptions.connection() as db:
        db.execute("UPDATE billing_contracts SET status='active' WHERE tenant='EXAMPLE' AND kind='platform'")
    stripe.side_effect = discount_stripe
    assert client.post('/billing/checkout',json={'kind':'whatsapp'}).status_code == 200
    assert 'discounts[0][coupon]' not in stripe.call_args.args[2]
    stripe.reset_mock()
    stripe.side_effect = [discount_stripe('GET','/v1/tax_rates/txr_test'),{'id':'bad','percent_off':50,'duration':'once','valid':True}]
    response = client.post('/billing/checkout',json={'kind':'implementation'})
    assert response.status_code == 400 and response.json['error'] == 'stripe_discount_invalid'
    assert not any(call.args[1]=='/v1/checkout/sessions' for call in stripe.call_args_list)

def test_failed_existing_subscription_update_does_not_claim_discount_saved(client,stripe,private_discount):
    identity(client,'business_owner')
    contract = subscriptions._contract('EXAMPLE','platform')
    with subscriptions.connection() as db:
        db.execute("UPDATE billing_contracts SET subscription='sub_test',status='active' WHERE tenant='EXAMPLE' AND kind='platform'")
    def response(method,path,data=None,**kwargs):
        if path == '/v1/subscriptions/sub_test':
            if method == 'POST': raise ValueError('stripe_request_failed')
            return {'id':'sub_test','status':'active','metadata':{'tenant':'EXAMPLE','kind':'platform','billing_ref':contract['ref']}}
        return discount_stripe(method,path,data,**kwargs)
    stripe.side_effect = response
    assert client.post('/billing/discount',json={'code':private_discount}).status_code == 400
    assert subscriptions.saved_campaign('EXAMPLE') == ''


def test_complimentary_scale_is_admin_only_and_not_a_payment(client):
    identity(client, 'business_owner')
    body = {'plan_id':'scale', 'reason':'Owner development workspace'}
    assert client.post('/billing/complimentary-plan', json=body).status_code == 403
    identity(client)
    result = client.post('/billing/complimentary-plan', json=body)
    assert result.status_code == 200
    assert result.json['plan_state']['active_plan'] == 'scale'
    assert subscriptions.configured_plan('EXAMPLE')['id'] == 'scale'
    assert subscriptions.complimentary_plan('OTHER') is None
    report = subscriptions.report('EXAMPLE', include_api=False)
    assert report['complimentary'] is True
    assert report['totals']['paid'] == 0
    assert report['invoices'] == []
    assert client.post('/billing/complimentary-plan', json=body).status_code == 200
    with subscriptions.connection('EXAMPLE') as db:
        assert db.execute("SELECT COUNT(*) n FROM billing_contracts WHERE tenant=? AND kind='complimentary_scale'",('EXAMPLE',)).fetchone()['n'] == 1


def test_complimentary_scale_does_not_replace_stripe_subscription(client):
    identity(client)
    with subscriptions.connection('EXAMPLE') as db:
        db.execute("INSERT INTO billing_contracts (tenant,kind,ref,subscription,status) VALUES (?,?,?,?,?)", ('EXAMPLE','platform','test-ref','sub_existing','active'))
    response = client.post('/billing/complimentary-plan',json={'plan_id':'scale','reason':'Owner development workspace'})
    assert response.status_code == 400
    assert subscriptions.complimentary_plan('EXAMPLE') is None


def test_complimentary_grant_can_be_revoked_without_touching_invoices(client):
    identity(client)
    body={'plan_id':'scale','reason':'Owner development workspace'}
    assert client.post('/billing/complimentary-plan',json=body).status_code == 200
    assert client.post('/billing/complimentary-plan',json={**body,'enabled':False}).status_code == 200
    assert subscriptions.complimentary_plan('EXAMPLE') is None
    with subscriptions.connection('EXAMPLE') as db:
        assert db.execute("SELECT COUNT(*) n FROM billing_invoices WHERE tenant=?",('EXAMPLE',)).fetchone()['n'] == 0


def test_complimentary_whatsapp_respects_prior_pause_and_requires_an_active_grant(client, stripe):
    identity(client)
    with subscriptions.connection('EXAMPLE') as db:
        db.execute("INSERT INTO billing_plan_state (tenant,selected_plan,active_plan,whatsapp_paused) "
                   "VALUES ('EXAMPLE','scale','scale',1)")
    subscriptions.grant_complimentary_scale('EXAMPLE')
    assert not subscriptions.whatsapp_enabled('EXAMPLE')
    assert client.post('/billing/whatsapp', json={'enabled': True}).status_code == 200
    assert subscriptions.whatsapp_enabled('EXAMPLE')
    subscriptions.grant_complimentary_scale('EXAMPLE', enabled=False)
    assert not subscriptions.whatsapp_enabled('EXAMPLE')
    stripe.assert_not_called()
