"""Signed WhatsApp context and platform eligibility using the synthetic Meta adapter."""
from tests.test_whatsapp_buyer_journey import buyer as _buyer, heating as _heating

buyer = _buyer
heating = _heating


def test_sales_delivery_and_acknowledgements(buyer):
    buyer('Compare plans')
    for word in ('okay', 'y9', 'yh'):
        reply = buyer(word).lower()
        assert not any(s in reply for s in ('http', 'delivery', 'postcode', "catch that"))
    for question in ("we're do you deliver", 'You do delivery for what?', 'Where do you ship to?'):
        reply = buyer(question).lower()
        assert 'software' in reply and 'policy' in reply and 'configured' not in reply


def test_platform_activity_followups(buyer):
    assert 'business' in buyer('Okay do you provide to all companies').lower()
    assert 'main' in buyer('I sell alcohol').lower()
    for text in ('yh', 'yes can you support my alcohol shop', 'Which plan should I get?'):
        answer = buyer(text).lower()
        assert 'alcohol' in answer and 'outside' in answer
        assert not any(word in answer for word in ('£', 'starter', 'http', 'rejected'))
    assert 'outside' not in buyer('Actually we only sell alcohol-free beer').lower()
    assert '£' in buyer('Compare plans')


def test_mixed_and_exempt_activity(buyer):
    reply = buyer('We run a grocery store and also sell alcohol').lower()
    assert 'review' in reply and 'outside' not in reply
    assert 'outside' not in buyer('My shop sells alcohol as well as groceries').lower()
    for message in ('I run a non-alcoholic drinks shop', 'We do not sell alcohol', 'We sell alcohol-free wine'):
        assert 'outside' not in buyer(message).lower()
    assert 'outside' in buyer('Can you work with my liquor store?').lower()
    assert '£' in buyer('Compare plans', sender='447700900124')


def test_client_delivery_and_policy_isolation(heating, buyer, app):
    from dataclasses import replace
    app.container.settings = replace(app.container.settings, WHATSAPP_META_TENANT_MAP={
        'phone-id': 'EXAMPLE', 'heat-id': 'HEATING'})
    assert 'outside' in buyer('I run an off licence').lower()
    reply = heating('Do you deliver?').lower()
    assert 'postcode' in reply or 'delivery' in reply
    assert 'software' not in reply and 'outside' not in heating('I run an off licence').lower()
    delivery = heating('Do you deliver to E7 9QS?').lower()
    assert 'software' not in delivery and 'deliver' in delivery


def test_confirmation_reaches_existing_assistant_and_ack_drops_navigation(app, buyer, monkeypatch):
    from tests.test_channel_sales import _model, _state

    with app.app_context():
        calls = _model(app.container, monkeypatch, [
            dict(kind='answer', answer='Would you like to see the application page?', sources=['business'],
                 agent=_state('discover', stage='discover')),
            dict(kind='answer', answer='You can review the application here.', sources=['business'],
                 navigation=['platform_apply'], agent=_state('discover', stage='discover')),
        ])
        assert 'application page?' in buyer('I am interested in taking the next step')
        assert 'apply=1' in buyer('yh')
        assert 'http' not in buyer('okay')
        assert len(calls) == 2


def test_policy_context_respects_disabled_memory(buyer, monkeypatch):
    from service import conversation_memory
    monkeypatch.setattr(conversation_memory, 'profile', lambda *args, **kwargs: (
        {**conversation_memory.DEFAULTS, 'enabled': False}, 'disabled'))
    assert 'outside' in buyer('I own a wine shop').lower()
    assert '£' in buyer('Compare plans')


def test_trade_correction_and_negative_confirmation(buyer):
    assert 'main' in buyer('We sell alcohol').lower()
    assert 'mixed' in buyer('no').lower()
    buyer('Actually I run a bakery')
    assert '£' in buyer('Compare plans')
