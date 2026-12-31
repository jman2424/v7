"""Live platform policy is public, current and scoped to the marketing tenant."""
import json
from dataclasses import replace
from types import SimpleNamespace

from service import platform_offer_knowledge, referrals, subscriptions


def test_setup_scope_and_codes_override_old_installation_promises_for_platform_only(client, monkeypatch):
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'VERTEX')
    assert platform_offer_knowledge.public_setup_policy('OTHER') is None
    policy = platform_offer_knowledge.public_setup_policy('VERTEX')
    assert policy['answer_complete'] is True
    assert 'owner install guides' in policy['answer']
    assert 'not included as a done-for-you implementation service' in policy['answer']
    assert 'SETUP' not in policy['answer'] and 'MHIGHSTREET' not in policy['answer']
    assert 'do not stack or cover AI credit' in policy['answer']
    from service.grounded_statements import statement_catalog
    statements = statement_catalog({'policy:platform_setup': policy})
    assert statements['policy:platform_setup:answer']['text'] == policy['answer']


def test_personal_advice_is_not_replaced_by_the_tariff_shortcut():
    for question in ['Compare your plans and recommend one for my business.',
                     'What plan should I choose based on price and features?',
                     'Help me choose between Starter and Business pricing plans.',
                     'Which pricing plan is best for my limited budget?']:
        assert platform_offer_knowledge.automatic_plan_answer(question, {'enabled': True}) is None


def test_plan_reasoning_uses_current_enforced_entitlements_without_legacy_quotas(monkeypatch):
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'MARKETING')
    assert platform_offer_knowledge.public_plan_context('OTHER') is None
    context = platform_offer_knowledge.public_plan_context('MARKETING')
    from service.plan_catalog import public_plans
    for actual, expected in zip(context['plans'], public_plans()):
        assert actual['locations'] == expected['locations']
        assert actual['staff_accounts'] == expected['staff_accounts']
        assert actual['analytics'] == expected['analytics']
    assert 'website_conversations' not in json.dumps(context)
    assert 'whatsapp_messages' not in json.dumps(context)
    assert 'included AI credit' in context['usage'].lower() or 'Each paid month includes AI credit' in context['usage']
    from service.grounded_money import monetary_claims_supported
    evidence = [{'name': 'Fictional platform', 'subscription_plans': context}]
    # Limits are not a bag of price amounts. Prices keep their own catalogue
    # sources and protected commercial terms.
    assert not monetary_claims_supported('Starter costs GBP 99 per month plus GBP 149 setup.', evidence)
    assert not monetary_claims_supported('Scale costs GBP 99 per month.', evidence)


def test_platform_plan_comparison_uses_billing_catalogue_and_keeps_context(client, monkeypatch):
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'VERTEX')
    with client.application.app_context():
        knowledge = platform_offer_knowledge.public_knowledge('VERTEX')
        answer = platform_offer_knowledge.automatic_plan_answer('Compare Starter and Business pricing plans', knowledge)
        assert 'Starter: £79.00/month, billed monthly, plus £100.00 optional one-time assistance' in answer
        assert 'Business: £179.00/month, billed monthly, plus £100.00 optional one-time assistance' in answer
        assert 'year' not in answer
        assert '5 staff accounts' in answer and 'Each paid month includes AI credit' in answer
        assert 'available' not in answer and 'Scale:' not in answer
        followup = platform_offer_knowledge.automatic_plan_answer('Which one allows five staff?', knowledge,
            [{'role': 'user', 'content': 'Compare Starter and Business pricing plans'}])
        assert 'Business:' in followup and '5 staff accounts' in followup
        for question in ['green means good', 'how do I setup V7?', 'How do I setup my Business plan?', 'cancel my plan', 'how does referral pricing work?']:
            assert platform_offer_knowledge.automatic_plan_answer(question, knowledge) is None
        assert platform_offer_knowledge.automatic_plan_answer('What should staff do to install the widget?', knowledge,
            [{'role': 'user', 'content': 'Compare Starter and Business pricing plans'}]) is None
        assert platform_offer_knowledge.automatic_plan_answer('Which one allows five staff?', knowledge) is None
        assert platform_offer_knowledge.automatic_plan_answer('Compare Starter and Business pricing plans', None) is None


def test_platform_pricing_cannot_fall_into_retail_compare_or_model(client, monkeypatch):
    from handlers.handler_v7 import MessageHandlerV7
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'VERTEX')
    with client.application.app_context():
        handler = MessageHandlerV7(SimpleNamespace())
        handler.tenant_key = 'VERTEX'
        def unexpected(*args, **kwargs):
            raise AssertionError('Current platform plans should not depend on model availability')
        monkeypatch.setattr(handler, '_grounded_answer', unexpected)
        result = handler.handle('Compare Starter and Business pricing plans', SimpleNamespace(tenant='VERTEX', channel='web'), {})
        assert result['facts']['source'] == 'current_platform_plans'
        assert '£79.00/month' in result['reply'] and '£100.00 optional one-time assistance' in result['reply']
        monkeypatch.setattr(client.application.container, 'settings',
            replace(client.application.container.settings, BASE_URL='https://example.com'))
        handler.website_destinations = [{'id': 'owner-pricing', 'label': 'Compare plans',
            'url': 'https://example.com/#pricing', 'purpose': 'Compare plans', 'enabled': True}]
        result = handler.handle('Compare Starter and Business pricing plans', SimpleNamespace(tenant='VERTEX', channel='web'), {})
        assert result['actions'][0]['url'] == 'https://example.com/#pricing'
        assert result['actions'][0]['label'] == 'Compare plans'
        handler.website_destinations[0]['enabled'] = False
        result = handler.handle('Compare Starter and Business pricing plans', SimpleNamespace(tenant='VERTEX', channel='web'), {})
        assert not result.get('actions')


def test_routine_plan_answers_do_not_volunteer_zero_vat_status(client, monkeypatch):
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'VERTEX')
    monkeypatch.setenv('V7_VAT_REGISTERED', 'false')
    with client.application.app_context():
        knowledge = platform_offer_knowledge.public_knowledge('VERTEX')
        for question in ['Compare Starter and Business pricing plans', 'How much does the Starter plan cost?']:
            answer = platform_offer_knowledge.automatic_plan_answer(question, knowledge)
            assert '£79.00/month' in answer
            assert 'VAT' not in answer
        asked = platform_offer_knowledge.automatic_plan_answer('Compare Starter and Business pricing including VAT', knowledge)
        assert 'No VAT is added to the published prices.' in asked
        assert 'not VAT-registered' not in asked
        monkeypatch.setenv('V7_VAT_REGISTERED', 'true')
        registered = platform_offer_knowledge.automatic_plan_answer('Compare Starter and Business pricing plans', knowledge)
        assert 'VAT is charged at 20%' in registered


def test_other_businesses_never_receive_platform_referral_rules(client,monkeypatch):
    monkeypatch.setattr(subscriptions,'internal_business',lambda tenant:tenant=='VERTEX')
    assert platform_offer_knowledge.public_knowledge('EXAMPLE') is None
    assert platform_offer_knowledge.public_destinations('EXAMPLE',[])==[]
    with client.application.app_context():
        knowledge=platform_offer_knowledge.public_knowledge('VERTEX')
    assert knowledge['joining_setup_percent']==50
    assert all(row['referred_setup']=='£50.00' for row in knowledge['prices'])
    assert knowledge['prices'][0]['referred_first_month']=='£63.20'
    encoded=json.dumps(knowledge)
    assert 'owner_hash' not in encoded and 'qualifying_invoice' not in encoded


def test_live_pause_and_saved_knowledge_fallback_reflect_current_terms(client,monkeypatch):
    monkeypatch.setattr(subscriptions,'internal_business',lambda tenant:True)
    with client.application.app_context():
        knowledge=platform_offer_knowledge.public_knowledge('VERTEX')
        text=platform_offer_knowledge.automatic_offer_answer('How does your referral work?',knowledge)
        assert '50% off unpaid assistance' in text and '20%' in text
        referrals.set_program('VERTEX',False,'')
        knowledge=platform_offer_knowledge.public_knowledge('VERTEX')
        assert 'paused' in platform_offer_knowledge.automatic_offer_answer('referrals',knowledge)
        assert platform_offer_knowledge.automatic_offer_answer('Do you deliver lamps?',knowledge) is None


def test_automatic_referral_policy_not_catalogue_shortcut(client,monkeypatch):
    from handlers.handler_v7 import MessageHandlerV7
    monkeypatch.delenv('OPENAI_API_KEY',raising=False)
    handler=MessageHandlerV7(SimpleNamespace())
    monkeypatch.setattr(handler,'_grounded_answer',lambda *args,**kwargs:None)
    monkeypatch.setattr(platform_offer_knowledge,'public_knowledge',lambda tenant:{'enabled':1,'percent':40,'joining_setup_percent':100,'sponsor_setup_percent':40})
    reply=handler.handle('Tell me about referrals',SimpleNamespace(tenant='VERTEX',channel='web'),{})
    assert reply['intent']=='faq' and 'no assistance fee (£0)' in reply['reply']


def test_contact_handoff_is_recorded_before_ai_prose(client,monkeypatch):
    from handlers.handler_v7 import MessageHandlerV7
    monkeypatch.delenv('OPENAI_API_KEY',raising=False)
    handler=MessageHandlerV7(SimpleNamespace())
    def unexpected(*args,**kwargs):
        raise AssertionError('Handoff must not be intercepted by a model answer')
    monkeypatch.setattr(handler,'_grounded_answer',unexpected)
    reply=handler.handle('Talk to a human',SimpleNamespace(tenant='EXAMPLE',channel='web'),{})
    assert reply['intent']=='human_handoff'
    reply=handler.handle('contact@example.test',SimpleNamespace(tenant='EXAMPLE',channel='web'),{'sales_agent':{'stage':'handoff'}})
    assert reply['intent']=='handoff_contact_captured'
    assert reply['entities']['email']=='contact@example.test'


def test_platform_navigation_respects_disabled_owner_links(client,monkeypatch):
    monkeypatch.setattr(subscriptions,'internal_business',lambda tenant:True)
    with client.application.app_context():
        monkeypatch.setattr(client.application.container,'settings',replace(client.application.container.settings,BASE_URL='https://example.com'))
        configured=[{'id':'platform_referrals','url':'https://example.com/console/account#business-referrals','enabled':False}]
        destinations=platform_offer_knowledge.public_destinations('VERTEX',configured)
    assert not any(row['id']=='platform_referrals' for row in destinations)
    assert any(row['id']=='platform_plan_starter' for row in destinations)


def test_handler_passes_public_playbook_and_preserves_verified_task_state(monkeypatch):
    from handlers.handler_v7 import MessageHandlerV7
    from service import grounded_conversation
    monkeypatch.delenv('OPENAI_API_KEY',raising=False)
    handler=MessageHandlerV7(SimpleNamespace(rewriter=SimpleNamespace(_client=object(),_model='test-model')))
    seen={}
    def answer(*args,**kwargs):
        seen.update(kwargs['agent_context'])
        kwargs['agent_state'].update({'_validated_grounded':True,'stage':'convert','next_action':'open_destination'})
        return 'Open the selected service to review your next step.'
    monkeypatch.setattr(grounded_conversation,'answer',answer)
    previous={'selected_offering_id':'product:starter','requirements':['one location']}
    response=handler._grounded_answer('Choose that one',{'sales_agent':previous})
    assert seen['previous_agent']==previous
    assert seen['playbook']['primary_goal']==handler.sales_playbook['primary_goal']
    assert response['agent']['stage']=='convert'


def test_selected_product_beyond_catalogue_preview_remains_available(monkeypatch):
    from handlers.handler_v7 import MessageHandlerV7
    from retrieval.catalog_store import CatalogStore
    from service import grounded_conversation
    monkeypatch.delenv('OPENAI_API_KEY',raising=False)
    catalog=CatalogStore(catalog={'categories':[{'id':'services','name':'Services','items':[
        {'sku':f'package-{index}','name':f'Package {index}','price':index+1} for index in range(70)
    ]}]})
    handler=MessageHandlerV7(SimpleNamespace(catalog=catalog,rewriter=SimpleNamespace(_client=object(),_model='test-model')))
    seen=[]
    monkeypatch.setattr(grounded_conversation,'answer',lambda *args,**kwargs:seen.append(args[3]))
    handler._grounded_answer('How do I get started?',{'sales_agent':{'selected_offering_id':'product:package-69','offering_ids':['product:package-69']}})
    assert seen[0]['product:package-69']['price']==70


def test_subscription_report_previews_free_setup_without_spending(client,monkeypatch):
    from tests.test_referrals import welcome
    welcome(monkeypatch)
    assert subscriptions.report('EXAMPLE',include_api=False)['referral_setup_percent']==50
    assert referrals.reserve('EXAMPLE','implementation','first_setup')['percent']==50


def test_buyer_answers_use_authoritative_plan_channel_and_credit_sources(client, monkeypatch):
    from handlers.handler_v7 import MessageHandlerV7
    from service.ai_budget import customer_pack_options
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'VERTEX')
    monkeypatch.setenv('V7_VAT_REGISTERED', 'true')
    with client.application.app_context():
        handler = MessageHandlerV7(SimpleNamespace())
        handler.tenant_key = 'VERTEX'

        def unexpected(*args, **kwargs):
            raise AssertionError('Buyer terms must not use a model or stale FAQ')

        monkeypatch.setattr(handler, '_grounded_answer', unexpected)
        def ask(text, session=None):
            response = handler.handle(text, SimpleNamespace(tenant='VERTEX', channel='web'), session or {})
            assert response['facts']['source'] == 'current_platform_plans'
            return response['reply']

        channels = ask('Which channels are included? Does Starter come with WhatsApp or phone calls?')
        assert 'Starter includes website chat and whatsapp' in channels and 'Business includes website chat, email and whatsapp' in channels
        assert 'Scale includes website chat, email, whatsapp and phone (experimental)' in channels
        assert 'business phone number' in channels
        credit = ask('What are the prepaid AI credit packs?')
        assert '£10 of credit for' in credit and 'Each paid month includes AI credit' in credit
        assert '£5,' not in credit and '£20' not in credit
        assert [pack['credit_pence'] for pack in customer_pack_options()] == [1000, 2500, 5000]
        total = ask('What would I pay in the first month with Starter and a £10 prepaid AI credit pack?')
        assert '£79/month' in total and '£89.' in total and 'before any applicable tax' in total
        assert 'not a checkout quote' in total and 'doesn’t include installation' in total
        assert '£100' in total and 'optional' in total
        plumbing = ask('I run a small plumbing business. Can I buy phone or WhatsApp today, '
                       'and what would I actually pay in my first month for just website chat?')
        assert 'Starter is £79/month' in plumbing
        assert '£209' not in plumbing and 'Business includes website chat, email and whatsapp' in plumbing
        assert 'only pay for a plan after approval' in plumbing
        also = ask('What is the total first month with £25 AI credit?', {
            'conversation_history': [{'role': 'user', 'content': 'What about the Business plan?'}],
        })
        assert 'Business is £179/month' in also and '£204.' in also
        assert 'Scale is £329/month' in ask('How much to pay for Scale in the first month?')
        setup = ask('Does your setup assistance install the widget for me?')
        assert '£100' in setup and 'owner install guides' in setup
        assert platform_offer_knowledge.automatic_buyer_answer('Is WhatsApp included?', None) is None
        assert not platform_offer_knowledge.automatic_buyer_answer(
            'How do I connect WhatsApp?', platform_offer_knowledge.public_plan_context('VERTEX'))


def test_widget_buyer_answer_overrides_stale_saved_faq(client, monkeypatch):
    from service.tenant_service import TenantService
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    container = client.application.container
    container.settings = replace(container.settings, PLATFORM_MARKETING_TENANT='VERTEX')
    TenantService(container.storage).create_tenant('VERTEX', 'Vertex Seven')
    question = 'Which channels are included and how much is the first month with the £10 prepaid AI credit pack?'
    container.storage.write_json('VERTEX', 'faq.json', [{
        'q': question,
        'a': 'The first month is only £99 total. WhatsApp is included every month; buy credits in £5 or £20 packs.',
    }])
    container.invalidate_tenant('VERTEX')
    result = client.post('/chat_api', json={'tenant': 'VERTEX', 'message': question})
    assert result.status_code == 200
    answer = result.json['reply']
    assert '£89.36' in answer and '£10 of credit for £10.36, £25 of credit for £25.59 and £50 of credit for £50.97' in answer
    assert 'Business includes website chat, email and whatsapp' in answer and 'phone (experimental)' in answer
    assert 'WhatsApp is included every month' not in answer
