"""Signed Twilio turns through the real dispatcher, queue, worker and final speech."""
import socket
from xml.etree import ElementTree

import pytest

from service import business_operations, channel_worker, plan_catalog, subscriptions
from tests.test_business_channel_providers import phone
from tests.test_phone_general_question import configured as _configured, service_owner as _service_owner

configured = _configured
service_owner = _service_owner


@pytest.fixture
def calls(client, app, configured, monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    monkeypatch.setattr(socket.socket, 'connect', lambda *_: pytest.fail('unexpected network request'))
    monkeypatch.setenv('V7_PHONE_INLINE_WAIT_MS', '0')

    def start(char='1'):
        call = {'CallSid': 'CA' + char * 32}
        response = phone(client, app, **call)

        def ask(text, *, review=False, instant=None):
            nonlocal response
            action = ElementTree.fromstring(response.data).find('Gather').get('action')
            response = phone(client, app, action, **call, SpeechResult=text, Confidence='0.97')
            poll = ElementTree.fromstring(response.data).findtext('Redirect')
            if instant is not None:
                assert (poll is None) == instant
            if poll:
                assert channel_worker.process_one(configured, 'EXAMPLE', lane='phone')
                response = phone(client, app, poll, **call)
            assert response.status_code == 200
            speech = ElementTree.fromstring(response.data).findtext('Gather/Say/prosody')
            assert speech and 'https://' not in speech and 'Chicken' not in speech
            assert ('saved for the team' in speech) == review, (text, speech)
            return speech

        return ask

    with app.app_context():
        yield start


@pytest.fixture
def platform(calls, monkeypatch):
    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'EXAMPLE')
    return calls


def test_instant_to_worker_tracks_original_options_and_live_terms(platform, monkeypatch):
    ask = platform()
    assert 'Starter' in ask('What are the monthly prices?', instant=True)
    monkeypatch.setitem(plan_catalog.PLANS['starter'], 'purchasable', False)
    monkeypatch.setitem(plan_catalog.PLANS['business'], 'monthly_pence', 20825)
    selected = ask('What do I get with the second one?', instant=False)
    assert 'Business' in selected and '208.25' in selected and 'Scale' not in selected
    assert '208.25' in ask('And how much for that one?')
    corrected = ask('Actually, the first one')
    assert 'Starter' in corrected and 'not open' in corrected and '99' not in corrected
    assert 'Scale' in ask('No, I meant the third one')
    assert '349' in ask('How much per month?')
    # The same caller on another call gets no inherited selection.
    assert 'Business' not in platform('2')("What's included?")


def test_platform_overview_offers_and_named_corrections(platform):
    ask = platform()
    intro = ask('Could you explain what services you provide?')
    assert 'Vertex Seven' in intro and 'WhatsApp' in intro
    assert 'per month' in ask('What types of packages do you have?').lower()
    selected = ask('How about the Business one?')
    assert 'Business' in selected and 'Starter' not in selected
    assert 'WhatsApp' in ask('And what comes with it?')
    assert 'Scale' in ask('Sorry I meant Scale')
    assert '349' in ask('What would that cost?')
    assert 'offer' in ask('What are your current offers?').lower()
    ask('Sign me up and change my account', review=True)


def test_spoken_headcount_correction_is_retained_by_the_adviser(platform):
    ask = platform()
    assert ask('Which plan would you recommend?').count('?') == 1
    assert 'Business' in ask('WhatsApp')
    assert 'Scale' in ask('Six')
    revised = ask('No, sorry, I meant two')
    assert 'Business' in revised and '2 staff' in revised and 'WhatsApp' in revised
    price = ask('How much per month?', instant=False)
    assert '199' in price and '349' not in price
    assert '5 staff' in ask('What is included?')


def test_missed_job_discovery_budget_and_scoped_corrections(platform, monkeypatch):
    ask = platform()
    first = ask("I run a plumbing company and I'm constantly missing calls.", instant=True)
    assert 'plumbing' in first and 'new enquiries' in first and first.count('?') == 1
    assert 'callback request' in ask('Mostly new customers.', instant=True)
    assert '5 a day' in ask('Around five a day', instant=True)
    assert 'published prices' in ask('Prices', instant=True)
    assert '2 staff' in ask('Two', instant=True)
    monkeypatch.setitem(plan_catalog.PLANS['scale'], 'monthly_pence', 37500)
    correction = ask('Actually, make that six employees.', instant=True)
    assert '6 staff' in correction and '375' in correction and '2 staff' not in correction
    assert 'monthly budget' in ask("That's a bit dear", instant=True)
    budget = ask('250 quid a month', instant=True)
    assert '125 over' in budget and '250 budget' in budget and 'website chat' in budget
    # Six staff puts Business out of scope even after changing channel.
    assert "can't match" in ask('Yeah', instant=True)
    assert '125 over' not in platform('2')('How much?')
    ask('Change my subscription and refund me', review=True)


def test_missed_calls_never_becomes_an_action(platform, monkeypatch):
    from service import business_applications
    monkeypatch.setattr(business_applications, 'settings', lambda **kw: {'intake_enabled': False})
    ask = platform()
    ask('We keep missing calls', instant=True)
    assert 'opening hours' in ask('Existing customers', instant=True)
    assert 'experimental phone' in ask('How much is it?', instant=True)
    assert 'how to apply' in ask('Six', instant=True)
    assert 'closed' in ask('Yes please', instant=True)
    ask('We keep missing calls. Refund my invoice.', review=True)
    assert not any(r['payload'].get('confirmed_callback') for r in business_operations.listing('EXAMPLE'))


def test_live_hours_fast_path_is_public_and_exact(calls, service_owner):
    for index, hour in enumerate(('eight', 'nine')):
        service_owner.storage.write_json('EXAMPLE', 'faq.json', [
            {'q': 'When do you open?', 'a': f'We open at {hour}.'},
            {'q': 'When do you open?', 'a': 'Private.', 'public': False},
        ])
        service_owner.invalidate_tenant('EXAMPLE')
        ask = calls(str(index))
        assert hour in ask('When do you open?', instant=True)
        ask('When do you open? Refund my invoice.', review=True, instant=False)


def test_ambiguous_followup_clarifies_then_resolves_without_guessing(platform):
    ask = platform()
    assert 'Business' in ask('Plans', instant=True)
    clarify = ask('What comes with that?')
    assert clarify.count('?') == 1 and 'Which plan' in clarify and '£' not in clarify
    assert 'Business' in ask('The second one please')
    assert '199' in ask('How much is it?')
    ask('Change my subscription to Starter', review=True)
    ask('How much is my monthly bill?', review=True)


def test_service_clarification_public_offers_and_corrections(calls, service_owner):
    offer = dict(id='spring', title='Free assessment', description='For new installations only.', active=True)
    service_owner.storage.write_json('EXAMPLE', 'offers.json', [
        offer, dict(offer, id='hidden', title='Secret offer', agent_visible=False, code='PRIVATE'),
        dict(offer, id='old', title='Old offer', ends_on='2001-01-01')])
    service_owner.invalidate_tenant('EXAMPLE')
    ask = calls()
    clarify = ask('What do you charge?')
    assert clarify.count('?') == 1 and 'Annual Inspection' in clarify and 'Filter Replacement' in clarify
    assert '105' in ask('The second one')
    assert '72' in ask('No, sorry, I meant the annual inspection')
    assert '72' in ask('And how much is that?')
    offers = ask('Have you got any special deals at the moment?')
    assert 'Free assessment' in offers and 'new installations only' in offers
    assert not any(s in offers for s in ('PRIVATE', 'Secret offer', 'Old offer'))
    ask('Can you book that for me?', review=True)


def test_spoken_service_list_and_unknown_service(calls, service_owner):
    ask = calls()
    assert 'Annual Inspection' in ask('What do you offer?')
    assert '72' in ask('Annual inspection')
    assert '105' in ask('How much do you charge for a filter replacement?')
    assert 'verify that price' in ask('How much do you charge for a roof survey?')
    assert '72' in ask('Annual inspection')


def test_public_faq_paraphrases_do_not_authorise_private_actions(calls, service_owner):
    service_owner.storage.write_json('EXAMPLE', 'faq.json', [
        {'q': 'When do you open?', 'a': 'We open at eight.'},
        {'q': 'What is your refund policy?', 'a': 'Unopened items can be returned within fourteen days.'},
        {'q': 'Do you offer free estimates?', 'a': 'Standard estimates are free.'},
        {'q': 'Do you offer invoices?', 'a': 'Invoices are available on request.'},
    ])
    service_owner.invalidate_tenant('EXAMPLE')
    ask = calls()
    assert 'eight' in ask('Could you tell me what time you open please?')
    assert 'fourteen days' in ask('Can you explain your refund policy?')
    assert 'estimates are free' in ask('Are your estimates free?')
    assert 'Invoices are available' in ask('Do you provide invoices?')
    for text in ['Refund my last payment', 'Give me a bespoke quote', 'What is your refund policy? Cancel my plan']:
        assert 'fourteen days' not in ask(text, review=True)
    assert sum(row['state'] == 'needs_review' for row in business_operations.listing('EXAMPLE')) == 3


def test_one_validated_question_then_a_grounded_answer(calls, service_owner, monkeypatch):
    from tests.test_channel_sales import _model, _question, _state

    prompts = _model(service_owner, monkeypatch, [
        _question('Which of the services did you mean?'),
        dict(kind='answer', answer='An annual inspection costs £72 per visit.', sources=['product:inspect'],
             agent=_state('recommend', stage='recommend', action='recommend_option',
                          offerings=['product:inspect'])),
    ])
    ask = calls()
    clarification = ask('Can you explain the choices for my car?')
    assert clarification.count('?') == 1 and 'service' in clarification
    assert '72' in ask('The annual check for my car')
    assert prompts[-1]['recent_conversation'][-1]['content'] == clarification


def test_safe_policy_topics_remain_distinct_and_public(calls, service_owner):
    service_owner.storage.write_json('EXAMPLE', 'faq.json', [
        {'q': 'Do you offer free quotes?', 'a': 'Quotations are free.'},
        {'q': 'Do you offer estimates?', 'a': 'Estimates may have a fee.'},
        {'q': 'Do you offer mobile fitting?', 'a': 'Mobile fitting is available on weekdays.'},
        {'q': 'Do you offer refunds?', 'a': 'This is hidden.', 'public': False},
    ])
    service_owner.invalidate_tenant('EXAMPLE')
    ask = calls()
    assert 'weekdays' in ask('Do you provide mobile fitting?')
    assert 'Quotations are free' in ask('Are your quotes free?')
    assert 'fee' in ask('Do you do estimates?')
    assert 'verify that price' in ask('Are estimates free?')
    ask('Do you offer refunds?', review=True)
    ask('Give me a quote for my car', review=True)


def test_an_unresolved_question_does_not_repeat_or_read_sensitive_prose(calls, service_owner, monkeypatch):
    from tests.test_channel_sales import _model, _question

    _model(service_owner, monkeypatch, [
        _question('Which option did you have in mind?'),
        _question('Which of these options would you prefer?'),
        _question('Which service needs your password?'),
    ])
    ask = calls()
    assert ask('Help me decide between the choices').count('?') == 1
    ask('I still cannot tell them apart', review=True)
    assert 'password' not in calls('2')('Which would be best?', review=True)


def test_fresh_overview_leads_to_relevant_advice(platform):
    ask = platform()
    assert 'business information' in ask('How does it work?')
    assert 'Business' in ask('WhatsApp and email')
    assert 'Scale' in ask('Seven')
    assert '349' in ask('What would that cost?')


def test_plan_followups_use_the_selected_plan_across_credit_and_corrections(platform, monkeypatch):
    ask = platform()
    assert 'Starter' in ask('Plans', instant=True)
    assert 'Which plan' in ask('Does that include phone calls?')
    assert 'Business' in ask('The second one')
    assert 'AI credit is separate' in ask('Does that include AI credit?', instant=True)
    answer = ask('Does it include WhatsApp too?')
    assert 'Yes, Business' in answer and 'provider' in answer
    assert "Business doesn't include phone answering" in ask('Can I get phone calls with that?')
    monkeypatch.setitem(plan_catalog.PLANS['business'], 'staff_accounts', 8)
    assert '8 staff accounts besides the owner' in ask('And how many staff can use it?')
    assert 'Scale' in ask('Actually, the third one')
    assert '15 locations' in ask('How many locations does that cover?')
    assert 'experimental phone answering' in ask('Does that include calls?')
    ask('Does that include calls? Switch my plan.', review=True)


def test_spoken_need_for_a_receptionist_leads_to_an_appropriate_plan(platform):
    ask = platform()
    answer = ask("I'm looking for someone who can answer my phone calls.")
    assert 'Scale' in answer and 'experimental phone answering' in answer
    assert answer.count('?') == 1
    assert 'Scale' in ask('Four')
    assert '349' in ask('What does that cost?')


def test_public_phone_details_and_handover_are_one_turn_answers(platform, monkeypatch):
    ask = platform()
    assert 'WhatsApp' in ask('What does the Business plan include?', instant=True)
    assert '5 staff' in ask('How many staff accounts can we have?', instant=True)
    monkeypatch.setitem(plan_catalog.PLANS['business'], 'monthly_pence', 20250)
    assert '202.50' in ask('How much is Business per month?', instant=True)
    answer = ask('Can my staff take over a WhatsApp chat on Business?', instant=True)
    assert 'Take over' in answer and 'authorised staff' in answer and 'Scale' not in answer
    assert 'five to ten minutes' in ask('How long does website setup take?', instant=True)
    assert 'one to three weeks' in ask('How long does it take to set up WhatsApp?', instant=True)
    ask('Can I take over a WhatsApp chat and refund my invoice?', review=True, instant=False)


def test_takeover_uses_only_eligible_public_plans(monkeypatch):
    from service.public_faq_content import public_phone_answer

    monkeypatch.setattr(subscriptions, 'internal_business', lambda tenant: tenant == 'EXAMPLE')
    question = 'Can a person take over a live WhatsApp conversation?'
    assert public_phone_answer('OTHER', question) == ''
    assert public_phone_answer('OTHER', 'How long does setup take?') == ''
    assert 'Business and Scale' in public_phone_answer('EXAMPLE', question)
    monkeypatch.setitem(plan_catalog.PLANS['business'], 'staff_takeover', False)
    assert 'Business' not in public_phone_answer('EXAMPLE', question)
    assert public_phone_answer('EXAMPLE', 'I want to speak to a person') == ''


def test_public_usage_followup_avoids_worker_and_keeps_caller_turns(platform):
    from service.phone_quality import report
    ask = platform()
    assert 'outgoing' in ask('Is there a daily email limit?', instant=True)
    assert 'prepaid' in ask('I mean emails sent from my account', instant=True)
    latest = business_operations.listing('EXAMPLE', review='phone')[0]
    assert latest['payload']['text'] == 'I mean emails sent from my account'
    assert 'prepaid' in latest['reply']
    quality = report('EXAMPLE')
    assert quality['turn_events']['playback_requested'] == 2
    assert quality['phase_ms']['ready_to_request']['samples'] == 2
    assert 'prepaid' not in str(quality)
